"""One B6 request through real Month 3/4 stages with fail-closed boundaries."""
from datetime import datetime, timezone
from dataclasses import dataclass
from threading import RLock
from time import perf_counter, monotonic
from src.audit.trace import RequestTrace, TracedSQLProvider
from src.clarification.controller import start_clarification, advance_clarification, RecoveryUpdate, ClarificationSession
from src.contracts.generation import require_validated_bundle
from src.eeva.decision import Decision
from src.execution import ExecutionLimits, execute_candidate
from src.join_reasoning import plan_joins
from src.orchestration.models import PipelineResult, ClarificationAnswer, ClarificationPrompt
from src.orchestration.sources import RELOAD_ACTIONS
from src.orchestration.diagnostics import classify_failure
from src.query_intelligence.hybrid import interpret_query
from src.query_intelligence.pipeline import analyze_query_intent
from src.query_intelligence.precheck import PrecheckDecision
from src.query_intelligence.models import QueryRequest, AccessContext
from src.evidence.schema import load_schema_snapshot
from src.query_intelligence.projections import bind_row_projections, normalize_projection_selection, PROJECTION_REQUIRED, ROW_OPERATIONS
from src.self_correction import correct_sql
from src.text_to_sql import generate_sql


@dataclass(frozen=True)
class _PendingRequest:
    request: QueryRequest
    session: ClarificationSession
    root_trace_id: str
    execute: bool
    auto_recover: bool
    evidence_only: bool
    expires_at: float


class QueryController:
    """Server-owned dependencies; this class does not accept client trust objects.

    Caller supplies an authenticated QueryRequest. In the local CLI the configured
    principal/role is trusted local configuration. Hosted authentication is separate.
    """
    def __init__(self, *, sources, provider, settings, trace_root, environment=None, backend=None,
                 intent_model=None, limits=None, calendar_timezone='Asia/Kolkata', on_event=None):
        self.sources, self.provider, self.settings = sources, provider, settings
        self.trace_root, self.environment, self.backend = trace_root, environment, backend
        self.intent_model, self.limits = intent_model, limits or ExecutionLimits()
        self.calendar_timezone = calendar_timezone
        self.on_event = on_event
        self._pending = {}
        self._pending_lock = RLock()
        if backend is not None and backend.environment is not environment:
            raise ValueError('Validation and execution must share the same trusted live environment')
        if environment is not None:
            adapter = sources.adapter
            if (environment.database_id, environment.database_role) != (adapter.database_id, adapter.database_role):
                raise ValueError('Source and validation environments must share database and role')
            if hasattr(environment, 'adapter') and environment.adapter is not adapter:
                raise ValueError('Source and validation must share the configured database adapter')

    def _prune_pending(self):
        for key, state in list(self._pending.items()):
            if state.expires_at <= monotonic():
                del self._pending[key]

    def run(self, request, *, execute=False, auto_recover=True, evidence_only=False, columns=None):
        return self._run(request, execute=execute, auto_recover=auto_recover,
            evidence_only=evidence_only, columns=columns)

    def can_clarify(self, trace_id, *, access_context):
        with self._pending_lock:
            self._prune_pending()
            state = self._pending.get(trace_id)
            return state is not None and state.request.access_context == access_context

    def clarify(self, trace_id, answer, *, access_context):
        """Resume one server-owned cursor. Never deserialize a client session."""
        answer = ClarificationAnswer.model_validate(answer)
        access_context = AccessContext.model_validate(access_context)
        with self._pending_lock:
            self._prune_pending()
            state = self._pending.get(trace_id)
            if state is None:
                raise ValueError('The clarification is unavailable, consumed or expired')
            if access_context != state.request.access_context:
                raise PermissionError('This identity cannot resume the clarification')
        if answer.projections is not None:
            # Reject malformed/unknown selections before consuming a live cursor.
            normalize_projection_selection(answer.projections, load_schema_snapshot(),
                entities=state.session.analysis.intent.entities if answer.revised_question is None else None)
        with self._pending_lock:
            if self._pending.get(trace_id) is not state or state.expires_at <= monotonic():
                self._pending.pop(trace_id, None)
                raise ValueError('The clarification is unavailable, consumed or expired')
            del self._pending[trace_id]
        request = state.request.model_copy(update={'question': answer.revised_question or state.request.question}, deep=True)
        return self._run(request, execute=state.execute, auto_recover=state.auto_recover,
            evidence_only=state.evidence_only, columns=answer.projections, previous=state,
            previous_trace_id=trace_id, answer=answer)

    def _run(self, request, *, execute, auto_recover, evidence_only, columns=None,
             previous=None, previous_trace_id=None, answer=None):
        started = perf_counter()
        trace = RequestTrace(self.trace_root, on_event=self.on_event)
        traced_provider = TracedSQLProvider(self.provider, trace)
        analysis = plan = correction = execution = session = None
        diagnostic = None
        clarification = None
        stage = 'REQUEST'
        operation = 'REQUEST'
        root_trace_id = previous.root_trace_id if previous else trace.trace_id

        def finish(decision, status, reasons, explanation):
            result = PipelineResult(trace_id=trace.trace_id, request_id=request.request_id,
                database_id=request.database_id, decision=decision, decision_stage=stage, status=status,
                reason_codes=tuple(reasons), explanation=explanation,
                diagnostic=diagnostic,
                root_trace_id=root_trace_id, parent_trace_id=previous_trace_id, clarification=clarification,
                eeva_decision=session.decision if session else None, analysis=analysis, join_plan=plan,
                correction=correction, execution=execution, clarification_cycles=session.completed_cycles if session
                    else previous.session.completed_cycles if previous else 0,
                sql_model_calls=traced_provider.calls, elapsed_ms=(perf_counter()-started)*1000)
            trace.event(stage, status, elapsed_ms=result.elapsed_ms)
            trace.save('result.json', result)
            return result

        def save_session(index):
            trace.save('eeva_'+str(index)+'.json', session.result)
            trace.save('conflicts_'+str(index)+'.json', session.conflict_report)
            if session.pending_plan:
                trace.save('recovery_plan_'+str(index)+'.json', session.pending_plan)
            trace.event('EEVA', session.decision.value)

        try:
            adapter = self.sources.adapter
            if execute and evidence_only:
                return finish(Decision.REJECT, 'REJECTED', ['INVALID_REQUEST_FLAGS'],
                    'Evidence-only checking cannot request SQL execution.')
            if ((request.database_id, request.access_context.database_role) != (adapter.database_id, adapter.database_role)
                    or request.submitted_at.utcoffset() is None
                    or (self.environment is not None and self.environment.principal_id != request.access_context.principal_id)):
                return finish(Decision.REJECT, 'REJECTED', ['REQUEST_CONTEXT_MISMATCH'],
                    'The request does not match the configured database identity or time context.')
            trace.save('request.json', request)
            if previous:
                trace.save('clarification_answer.json', answer)
                trace.save('continuation.json', {'root_trace_id': root_trace_id,
                    'parent_trace_id': previous_trace_id, 'previous_cycles': previous.session.completed_cycles})
            trace.save('configuration.json', {'model': self.settings.model_dump(mode='json'),
                'execution_limits': self.limits.model_dump(), 'max_sql_repairs': 2,
                'eeva_enabled': True, 'calendar_timezone': self.calendar_timezone,
                'execute_requested': execute, 'auto_recover': auto_recover, 'evidence_only': evidence_only})
            stage = 'QIM_PRECHECK'
            operation = 'INTERPRET_INTENT'
            if previous and answer.revised_question is None:
                intent = previous.session.analysis.intent
                interpretation_ms = 0.0
                trace.save('interpretation.json', {'method': 'server_projection_selection',
                    'intent': intent.model_dump(mode='json'), 'model_called': False})
            else:
                interpretation = interpret_query(request, model=None if evidence_only else self.intent_model,
                    calendar_timezone=self.calendar_timezone)
                intent, interpretation_ms = interpretation.intent, interpretation.elapsed_ms
                trace.save('interpretation.json', interpretation)
            analysis = analyze_query_intent(intent, access_context=request.access_context)
            trace.event(stage, analysis.precheck.decision.value, elapsed_ms=interpretation_ms)
            if analysis.precheck.decision == PrecheckDecision.REJECT:
                trace.save('analysis.json', analysis)
                return finish(Decision.REJECT, 'REJECTED', ['UNSUPPORTED_OPERATION'],
                    'The request asks for an unsupported write, administrative or other operation.')
            if (previous and columns is None and intent.operation in ROW_OPERATIONS
                    and set(intent.entities) == set(previous.session.analysis.intent.entities)):
                columns = previous.session.analysis.intent.projections or None
            intent = bind_row_projections(intent, columns, load_schema_snapshot())
            analysis = analyze_query_intent(intent, access_context=request.access_context)
            if columns is not None:
                trace.save('projection_selection.json', {'submitted_columns': list(columns),
                    'canonical_columns': list(intent.projections)})
            if not analysis.required_evidence_obligations:
                trace.save('analysis.json', analysis)
                return finish(Decision.CLARIFY, 'NEEDS_CLARIFICATION', ['INTENT_INCOMPLETE'],
                    'State the entity and the measure or condition you want to query.')
            stage = 'RETRIEVAL'
            operation = 'READ_APPROVED_SOURCES'
            frame = self.sources.read(datetime.now(timezone.utc))
            operation = 'EXPAND_OBLIGATIONS'
            analysis = self.sources.expand(analysis, frame)
            trace.save('analysis_initial.json', analysis)
            operation = 'PREPARE_SNAPSHOT_AND_PRIVILEGES'
            prepared, context = self.sources.prepare(analysis, frame)
            trace.save('initial_snapshot.json', prepared.evidence_snapshot())
            trace.event(stage, 'INITIAL_SNAPSHOT_PREPARED')
            stage = 'EEVA'
            operation = 'EVALUATE_EVIDENCE'
            if previous:
                session = advance_clarification(previous.session, RecoveryUpdate(snapshot=prepared.evidence_snapshot(),
                    context=context, clarified_intent=analysis.intent),
                    analysis_expander=lambda base: self.sources.expand(base, frame))
            else:
                session = start_clarification(analysis, prepared.evidence_snapshot(), context, timeout_seconds=5.0)
            save_session(0)
            if auto_recover:
                # All attempts pass the existing bounded controller. An unchanged
                # reload can exhaust recovery; no success is inferred from a read.
                for index in range(1, 3):
                    if session.decision != Decision.CLARIFY or not session.pending_plan:
                        break
                    actions = tuple(a for a in session.pending_plan.actions if a.type.value in RELOAD_ACTIONS)
                    if not actions:
                        break
                    recovery_started = perf_counter()
                    operation = 'RELOAD_APPROVED_SOURCES'
                    refreshed = self.sources.read(datetime.now(timezone.utc))
                    operation = 'PREPARE_RECOVERY_SNAPSHOT'
                    next_prepared, next_context = self.sources.prepare(session.analysis, refreshed)
                    next_snapshot = next_prepared.evidence_snapshot()
                    if perf_counter()-recovery_started > min(a.timeout_seconds for a in actions):
                        # A late result is not an approved recovery. DB calls
                        # retain their own statement/connect timeouts as well.
                        trace.event('RECOVERY', 'TIME_LIMIT_EXCEEDED')
                        next_snapshot, next_context = session.snapshot, session.context
                    trace.save('recovery_snapshot_'+str(index)+'.json', next_snapshot)
                    session = advance_clarification(session, RecoveryUpdate(snapshot=next_snapshot,
                        context=next_context, attempted_action_ids=tuple(a.action_id for a in actions)))
                    save_session(index)
            analysis = session.analysis
            trace.save('analysis.json', analysis)
            if session.decision != Decision.GENERATE:
                if session.decision == Decision.CLARIFY and session.awaiting_user_input:
                    operation = 'BUILD_CLARIFICATION_PROMPT'
                    needs_projection = PROJECTION_REQUIRED in analysis.intent.unresolved_terms
                    selectable = self.sources.projectable_columns(analysis, frame) if needs_projection else ()
                    clarification = ClarificationPrompt(
                        instruction='Choose the columns to display.' if needs_projection else
                            'Restate the question with the intended entity, measure or filter.',
                        unresolved_terms=tuple(term for term in analysis.intent.unresolved_terms if term != PROJECTION_REQUIRED),
                        projections_required=needs_projection, selectable_columns=selectable,
                        cycles_remaining=2-session.completed_cycles)
                    trace.save('clarification_prompt.json', clarification)
                    with self._pending_lock:
                        self._prune_pending()
                        while len(self._pending) >= 128:
                            del self._pending[next(iter(self._pending))]
                        self._pending[trace.trace_id] = _PendingRequest(request.model_copy(deep=True),
                            session.model_copy(deep=True), root_trace_id, execute, auto_recover,
                            evidence_only, monotonic()+1800)
                explanation = ('Clarify the unresolved intent or repair the approved evidence sources.'
                    if session.decision == Decision.CLARIFY else 'Evidence validation rejected this request; SQL generation stopped.')
                return finish(session.decision, 'NEEDS_CLARIFICATION' if session.decision == Decision.CLARIFY else 'REJECTED',
                    [code.value for code in session.result.reason_codes], explanation)
            bundle = require_validated_bundle(analysis, session.result)
            trace.save('bundle.json', bundle)
            if evidence_only:
                return finish(Decision.GENERATE, 'EVIDENCE_READY', ['EVIDENCE_APPROVED'],
                    'Live evidence checks passed. No model call, SQL generation or query execution was requested.')
            stage = 'JOIN_PLANNING'
            operation = 'PLAN_JOINS'
            plan = plan_joins(analysis.intent, bundle)
            trace.save('join_plan.json', plan)
            trace.event(stage, plan.status.value)
            if not plan.ready:
                return finish(Decision.REJECT, 'BLOCKED', ['JOIN_'+plan.status.value], plan.explanation)
            if analysis.intent.operation not in {'aggregate','select','filter','lookup'}:
                stage = 'QUERY_PROFILE'
                return finish(Decision.CLARIFY, 'BLOCKED', ['QUERY_PROFILE_NOT_IMPLEMENTED'],
                    'This analytical query profile needs an explicit supported intent contract.')
            stage = 'SQL_GENERATION'
            operation = 'GENERATE_SQL'
            candidate = generate_sql(request.question, analysis.intent, bundle, plan,
                provider=traced_provider, settings=self.settings)
            trace.save('initial_candidate.json', candidate)
            trace.event(stage, 'CANDIDATE_CREATED')
            stage = 'SQL_VALIDATION'
            operation = 'VALIDATE_AND_REPAIR_SQL'
            correction = correct_sql(request.question, analysis.intent, bundle, plan, candidate,
                provider=traced_provider, settings=self.settings, environment=self.environment)
            trace.save('correction.json', correction)
            trace.save('candidate.json', correction.candidate)
            trace.save('validation.json', correction.validation)
            trace.event(stage, correction.validation.status)
            if correction.status == 'FAILED':
                return finish(Decision.REJECT, 'REJECTED', ['SQL_'+correction.stop_reason],
                    'SQL validation/correction did not produce an approved query.')
            if not execute:
                return finish(Decision.GENERATE, 'SQL_READY', ['SQL_'+correction.validation.status],
                    'SQL is validated for the configured checks. Database query execution was not requested.')
            stage = 'EXECUTION'
            operation = 'EXECUTE_READONLY'
            execution = execute_candidate(correction.candidate, analysis.intent, bundle, plan,
                backend=self.backend, limits=self.limits)
            trace.save('execution.json', execution)
            if execution.status != 'EXECUTED':
                return finish(Decision.REJECT, 'FAILED', [execution.error_code or execution.status], execution.message)
            return finish(Decision.GENERATE, 'EXECUTED', ['READONLY_QUERY_COMPLETED'],
                'Evidence and SQL checks passed, and the read-only query returned bounded results.')
        except Exception as exc:
            diagnostic = classify_failure(exc, operation=operation)
            trace.save('error.json', diagnostic)
            trace.event(stage, diagnostic.code)
            return finish(Decision.REJECT, 'FAILED', [diagnostic.code], diagnostic.message)
