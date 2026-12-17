"""Paired Month 5 orchestration using the real shared Month 3/4 modules.

No gold annotations are accepted by runtime entry points. Raw outcomes are
observations, not accuracy metrics. B5 bypasses EEVA; both modes retain Stage 2.
"""
from datetime import datetime,timezone
from hashlib import sha256
import csv
import importlib.metadata
import json
from pathlib import Path
import platform
from time import perf_counter

from pydantic import BaseModel,ConfigDict,Field

from src.audit.trace import RequestTrace,TracedSQLProvider
from src.clarification.controller import MAX_CLARIFICATION_CYCLES,RecoveryUpdate,advance_clarification,start_clarification
from src.contracts.generation import make_baseline_bundle,require_validated_bundle
from src.eeva.decision import Decision
from src.execution import ExecutionLimits,execute_candidate
from src.join_reasoning import plan_joins
from src.orchestration.diagnostics import classify_failure
from src.orchestration.sources import RELOAD_ACTIONS
from src.query_intelligence.hybrid import interpret_query
from src.query_intelligence.pipeline import analyze_query_intent
from src.query_intelligence.precheck import PrecheckDecision
from src.query_intelligence.projections import bind_row_projections
from src.evidence.schema import load_schema_snapshot
from src.self_correction import correct_sql
from src.text_to_sql import generate_sql
from src.text_to_sql import gateway
from src.text_to_sql.ollama import OllamaSQLProvider


RUNNER_VERSION='paired-pipeline-v1'


def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False)


def digest(value):
    return sha256(canonical(value).encode()).hexdigest()


class PairGuardError(ValueError):
    pass


class PairOptions(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True)
    max_sql_repairs: int=Field(default=2,ge=0,le=2,strict=True)
    clarification_timeout_seconds: float=Field(default=5.0,gt=0,le=30,allow_inf_nan=False)
    auto_recover: bool=True
    calendar_timezone: str='Asia/Kolkata'


def assert_pair_config(baseline,treatment):
    """Only the initial eeva_enabled flag may differ between frozen configs."""
    if baseline.get('eeva_enabled') is not False or treatment.get('eeva_enabled') is not True:
        raise PairGuardError('Expected one B5 bypass and one B6 EEVA configuration')
    left={key:value for key,value in baseline.items() if key!='eeva_enabled'}
    right={key:value for key,value in treatment.items() if key!='eeva_enabled'}
    different=sorted(key for key in set(left)|set(right)
        if key not in left or key not in right or left[key]!=right[key])
    if different:
        raise PairGuardError('Paired configuration differs: '+', '.join(different))


def runtime_fingerprint(root,provider,settings,limits,options,intent_model=None):
    """Hash actual code/configuration without serializing connection objects."""
    root=Path(root)
    files=[*root.joinpath('src').rglob('*.py'),Path(__file__),
        root/'artifacts/schema_snapshot.json',*root.joinpath('evidence').rglob('*.json'),
        *root.joinpath('evidence').rglob('*.md'),
        root/'src/text_to_sql/sqlcoder_config.json',root/'src/query_intelligence/hybrid_config.json']
    hashes={path.relative_to(root).as_posix():sha256(path.read_bytes()).hexdigest()
        for path in sorted(set(files)) if path.is_file()}
    provider_description={'type':type(provider).__module__+'.'+type(provider).__qualname__}
    if isinstance(provider,OllamaSQLProvider):
        provider_description['configuration']=provider.config.model_dump(mode='json')
        if provider.config.settings!=settings:
            raise PairGuardError('Provider settings differ from the shared generation settings')
    interpreter=None
    if intent_model is not None:
        interpreter={'type':type(intent_model).__module__+'.'+type(intent_model).__qualname__,
            **{key:getattr(intent_model,key,None) for key in ('model','expected_digest','timeout_seconds')}}
    versions={name:importlib.metadata.version(name) for name in ('pydantic','psycopg','sqlglot')}
    return dict(runner_version=RUNNER_VERSION,python_version=platform.python_version(),packages=versions,
        generation=settings.model_dump(mode='json'),provider=provider_description,
        execution_limits=limits.model_dump(mode='json'),options=options.model_dump(mode='json'),
        qim_model=interpreter,max_clarification_cycles=MAX_CLARIFICATION_CYCLES,
        prompt_versions={name:getattr(gateway,name) for name in ('PROMPT_VERSION','REPAIR_PROMPT_VERSION',
            'ROW_PROMPT_VERSION','ROW_REPAIR_PROMPT_VERSION','JOIN_COUNT_PROMPT_VERSION','JOIN_COUNT_REPAIR_PROMPT_VERSION')},
        input_sha256=hashes)


class PairedRunner:
    """Server-owned sources/dependencies; not an endpoint for trust-object JSON."""
    def __init__(self,*,sources,provider,settings,output_root,root,environment=None,backend=None,
                 intent_model=None,limits=None,options=None,on_event=None):
        self.sources,self.provider,self.settings=sources,provider,settings
        self.output_root,self.root=Path(output_root),Path(root).resolve()
        self.environment,self.backend=environment,backend
        self.intent_model=intent_model
        self.limits,self.options=limits or ExecutionLimits(),options or PairOptions()
        self.on_event=on_event
        self._check_environment()

    def _check_environment(self,request=None):
        if self.backend is not None and self.backend.environment is not self.environment:
            raise PairGuardError('Both modes must share the validation/execution environment')
        if self.environment is not None:
            adapter=self.sources.adapter
            if (adapter.database_id,adapter.database_role)!=(self.environment.database_id,self.environment.database_role):
                raise PairGuardError('Sources and validation must use the same database and role')
            if hasattr(self.environment,'adapter') and self.environment.adapter is not adapter:
                raise PairGuardError('Sources and validation must share the actual adapter instance')
        if request is not None:
            if (request.database_id,request.access_context.database_role)!=(self.sources.adapter.database_id,self.sources.adapter.database_role):
                raise PairGuardError('Request and source identity differ')
            if self.environment is not None and self.environment.principal_id!=request.access_context.principal_id:
                raise PairGuardError('Validation principal differs from the request')

    def _fingerprint(self):
        self._check_environment()
        return runtime_fingerprint(self.root,self.provider,self.settings,self.limits,self.options,self.intent_model)

    def run(self,request,*,execute=False,gate_only=False,columns=None,order=('B5','B6')):
        """One actual QIM/retrieval pass; no labels or reference SQL enter here."""
        self._check_environment(request)
        trace=RequestTrace(self.output_root)
        start=perf_counter()
        interpretation=interpret_query(request,model=self.intent_model,
            calendar_timezone=self.options.calendar_timezone)
        trace.save('request.json',request);trace.save('interpretation.json',interpretation)
        analysis=analyze_query_intent(interpretation.intent,access_context=request.access_context)
        if analysis.precheck.decision==PrecheckDecision.REJECT:
            return self._early(request,analysis,trace,'QIM_PRECHECK','REJECTED',['UNSUPPORTED_OPERATION'])
        intent=bind_row_projections(analysis.intent,columns,load_schema_snapshot())
        analysis=analyze_query_intent(intent,access_context=request.access_context)
        if not analysis.required_evidence_obligations:
            return self._early(request,analysis,trace,'QIM','NEEDS_CLARIFICATION',['INTENT_INCOMPLETE'])
        try:
            frame=self.sources.read(datetime.now(timezone.utc))
            analysis=self.sources.expand(analysis,frame)
            prepared,context=self.sources.prepare(analysis,frame)
        except Exception as exc:
            diagnostic=classify_failure(exc,operation='PREPARE_INITIAL_PAIR')
            trace.save('error.json',diagnostic)
            return self._early(request,analysis,trace,'RETRIEVAL','FAILED',[diagnostic.code])
        return self._paired(request,analysis,prepared,context,trace,execute=execute,
            gate_only=gate_only,order=order,common_ms=(perf_counter()-start)*1000)

    def run_prepared(self,request,analysis,prepared,context,*,execute=False,gate_only=False,order=('B5','B6')):
        """Controlled experiments may supply already server-prepared initial inputs.

        Caller must have run common format/access handling. This is not a loader
        for client snapshots, gold intents or labels. CLI always uses run().
        """
        self._check_environment(request)
        return self._paired(request,analysis,prepared,context,RequestTrace(self.output_root),
            execute=execute,gate_only=gate_only,order=order,common_ms=None)

    def _early(self,request,analysis,trace,stage,status,reasons):
        trace.save('analysis_initial.json',analysis)
        modes={mode:dict(mode=mode,status=status,decision_stage=stage,reason_codes=reasons,
            eeva_enabled=mode=='B6',initial_eeva_decision=None,final_eeva_decision=None,
            sql_model_calls=0,execution_status=None,clarification_cycles=0,sql_repairs=0) for mode in ('B5','B6')}
        result=dict(pair_id=trace.trace_id,request_id=request.request_id,initial_snapshot_id=None,
            status='STOPPED_BEFORE_PAIR',modes=modes,research_metrics='not_computed')
        trace.save('pair_result.json',result)
        return result

    def _paired(self,request,analysis,prepared,context,trace,*,execute,gate_only,order,common_ms):
        if tuple(sorted(order))!=('B5','B6') or len(order)!=2:
            raise PairGuardError('Pair order must contain B5 and B6 exactly once')
        if execute and (gate_only or self.backend is None or self.environment is None):
            raise PairGuardError('Execution needs the shared live backend and cannot be gate-only')
        # Strings freeze nested dictionaries too; every mode receives a new copy.
        request_json=request.model_dump_json()
        analysis_json=analysis.model_dump_json()
        prepared_json=prepared.model_dump_json()
        context_json=context.model_dump_json()
        if (request.request_id,request.database_id)!=(analysis.intent.request_id,analysis.intent.database_id):
            raise PairGuardError('Initial analysis differs from the original request')
        if analysis.access_context!=request.access_context:
            raise PairGuardError('Initial analysis has a different access identity')
        make_baseline_bundle(analysis,prepared)  # Common identity checks, no EEVA.
        if (context.request_id,context.database_id,context.database_role)!=(request.request_id,
                request.database_id,request.access_context.database_role):
            raise PairGuardError('Initial validation context identity differs')
        shared=dict(runtime=self._fingerprint(),question=request.question,database_id=request.database_id,
            request_sha256=digest(json.loads(request_json)),analysis_sha256=digest(json.loads(analysis_json)),
            initial_snapshot_id=prepared.snapshot_id,initial_snapshot_sha256=digest(json.loads(prepared.snapshot_json)),
            context_sha256=digest(json.loads(context_json)),execute_requested=execute,gate_only=gate_only,
            principal_id=request.access_context.principal_id,database_role=request.access_context.database_role,
            access_policy_version=prepared.access_policy_version,freshness_policy_version=context.freshness_policy_version)
        configs={mode:{**shared,'eeva_enabled':mode=='B6'} for mode in ('B5','B6')}
        assert_pair_config(configs['B5'],configs['B6'])
        trace.save('request.json',request) if not (trace.directory/'request.json').exists() else None
        trace.save('analysis_initial.json',analysis);trace.save('prepared_initial.json',prepared)
        trace.save('initial_snapshot.json',prepared.evidence_snapshot());trace.save('validation_context_initial.json',context)
        trace.save('pair_configuration.json',dict(configurations=configs,execution_order=list(order),shared_preparation_ms=common_ms))
        outcomes={}
        for mode in order:
            if self._fingerprint()!=shared['runtime']:
                raise PairGuardError('Runtime code/configuration changed before '+mode)
            fresh_analysis=type(analysis).model_validate_json(analysis_json)
            fresh_prepared=type(prepared).model_validate_json(prepared_json)
            fresh_context=type(context).model_validate_json(context_json)
            outcome=self._mode(mode,request,fresh_analysis,fresh_prepared,fresh_context,
                RequestTrace(trace.directory/mode,on_event=self.on_event),execute=execute,gate_only=gate_only)
            if self._fingerprint()!=shared['runtime']:
                raise PairGuardError('Runtime code/configuration changed during '+mode)
            outcomes[mode]=outcome
        assert_pair_config(configs['B5'],configs['B6'])
        assert prepared.model_dump_json()==prepared_json and context.model_dump_json()==context_json
        result=dict(pair_id=trace.trace_id,request_id=request.request_id,initial_snapshot_id=prepared.snapshot_id,
            initial_snapshot_sha256=shared['initial_snapshot_sha256'],status='PAIR_RECORDED',
            configuration_match=True,execution_order=list(order),shared_preparation_ms=common_ms,
            modes=outcomes,research_metrics='not_computed',gold_labels_used_by_runtime=False)
        trace.save('pair_result.json',result)
        fields=('mode','status','decision_stage','initial_eeva_decision','final_eeva_decision',
            'sql_model_calls','clarification_cycles','sql_repairs','sql_validation','execution_status',
            'row_count','query_execution_ms','elapsed_ms','stage_latency_ms','normalized_sql')
        with (trace.directory/'results.csv').open('x',newline='',encoding='utf-8') as handle:
            writer=csv.DictWriter(handle,fieldnames=fields);writer.writeheader()
            for mode in ('B5','B6'):
                row={key:outcomes[mode].get(key) for key in fields}
                writer.writerow({key:canonical(value) if isinstance(value,(dict,list,tuple)) else value
                    for key,value in row.items()})
        return result

    def _mode(self,mode,request,analysis,prepared,context,trace,*,execute,gate_only):
        started=perf_counter();stage='EVIDENCE_BOUNDARY';session=plan=correction=execution=None
        bundle=None;initial_decision=None;recovery_ids=[]
        latencies={}
        provider=TracedSQLProvider(self.provider,trace)
        def timed(name,function,*args,**kwargs):
            start=perf_counter()
            try: return function(*args,**kwargs)
            finally: latencies[name]=latencies.get(name,0.0)+(perf_counter()-start)*1000
        def finish(status,reasons):
            result=dict(mode=mode,trace_id=trace.trace_id,eeva_enabled=mode=='B6',status=status,
                decision_stage=stage,reason_codes=list(reasons),initial_snapshot_id=prepared.snapshot_id,
                initial_eeva_decision=initial_decision,final_eeva_decision=session.decision.value if session else None,
                bundle_id=bundle.bundle_id if bundle else None,snapshot_id=bundle.snapshot_id if bundle else None,
                recovery_snapshot_ids=recovery_ids,clarification_cycles=session.completed_cycles if session else 0,
                sql_model_calls=provider.calls,sql_repairs=len(correction.attempts) if correction else 0,
                sql_validation=correction.validation.status if correction else None,
                normalized_sql=correction.validation.normalized_sql if correction else None,
                execution_status=execution.status if execution else None,row_count=execution.row_count if execution else None,
                query_execution_ms=execution.execution_ms if execution else None,
                truncated=execution.truncated if execution else None,stage_latency_ms=dict(latencies),
                elapsed_ms=(perf_counter()-started)*1000)
            trace.save('result.json',result)
            return result
        try:
            trace.event('PAIR_MODE',mode)
            trace.save('analysis_initial.json',analysis)
            trace.save('initial_snapshot.json',prepared.evidence_snapshot())
            if mode=='B5':
                bundle=timed('baseline_boundary',make_baseline_bundle,analysis,prepared)
                assert bundle.snapshot_json==prepared.snapshot_json
                trace.event('EEVA','BYPASSED')
            else:
                stage='EEVA'
                session=timed('eeva_initial',start_clarification,analysis,prepared.evidence_snapshot(),context,
                    timeout_seconds=self.options.clarification_timeout_seconds)
                initial_decision=session.decision.value
                def save_session(index):
                    trace.save('eeva_'+str(index)+'.json',session.result)
                    trace.save('conflicts_'+str(index)+'.json',session.conflict_report)
                    if session.pending_plan: trace.save('recovery_plan_'+str(index)+'.json',session.pending_plan)
                    trace.event('EEVA',session.decision.value)
                save_session(0)
                if self.options.auto_recover:
                    for index in range(1,MAX_CLARIFICATION_CYCLES+1):
                        if session.decision!=Decision.CLARIFY or not session.pending_plan: break
                        actions=tuple(action for action in session.pending_plan.actions if action.type.value in RELOAD_ACTIONS)
                        if not actions: break
                        recovery_started=perf_counter()
                        frame=timed('approved_source_recovery',self.sources.read,datetime.now(timezone.utc))
                        next_prepared,next_context=timed('approved_source_recovery',self.sources.prepare,session.analysis,frame)
                        snapshot=next_prepared.evidence_snapshot()
                        if perf_counter()-recovery_started>min(action.timeout_seconds for action in actions):
                            trace.event('RECOVERY','TIME_LIMIT_EXCEEDED')
                            snapshot,next_context=session.snapshot,session.context
                        trace.save('recovery_snapshot_'+str(index)+'.json',snapshot)
                        recovery_ids.append(snapshot.snapshot_id)
                        session=timed('eeva_recovery',advance_clarification,session,RecoveryUpdate(snapshot=snapshot,context=next_context,
                            attempted_action_ids=tuple(action.action_id for action in actions)))
                        save_session(index)
                analysis=session.analysis
                if session.decision!=Decision.GENERATE:
                    trace.save('analysis.json',analysis)
                    return finish('NEEDS_CLARIFICATION' if session.decision==Decision.CLARIFY else 'REJECTED',
                        [reason.value for reason in session.result.reason_codes])
                bundle=require_validated_bundle(analysis,session.result)
            trace.save('analysis.json',analysis);trace.save('bundle.json',bundle)
            stage='JOIN_PLANNING';plan=timed('join_planning',plan_joins,analysis.intent,bundle)
            trace.save('join_plan.json',plan);trace.event(stage,plan.status.value)
            if not plan.ready: return finish('BLOCKED',['JOIN_'+plan.status.value])
            if gate_only: return finish('BASELINE_READY' if mode=='B5' else 'EVIDENCE_READY',
                ['EEVA_BYPASSED' if mode=='B5' else 'EVIDENCE_APPROVED'])
            if analysis.intent.operation not in {'aggregate','select','filter','lookup'}:
                stage='QUERY_PROFILE';return finish('BLOCKED',['QUERY_PROFILE_NOT_IMPLEMENTED'])
            stage='SQL_GENERATION'
            candidate=timed('sql_generation',generate_sql,request.question,analysis.intent,bundle,plan,
                provider=provider,settings=self.settings)
            trace.save('initial_candidate.json',candidate)
            stage='SQL_VALIDATION'
            correction=timed('validation_and_repairs',correct_sql,request.question,analysis.intent,bundle,plan,candidate,
                provider=provider,settings=self.settings,environment=self.environment,max_attempts=self.options.max_sql_repairs)
            trace.save('correction.json',correction);trace.save('candidate.json',correction.candidate)
            trace.save('validation.json',correction.validation)
            if correction.status=='FAILED': return finish('REJECTED',['SQL_'+correction.stop_reason])
            if not execute: return finish('SQL_READY',['SQL_'+correction.validation.status])
            stage='EXECUTION'
            execution=timed('execution_with_fresh_validation',execute_candidate,correction.candidate,
                analysis.intent,bundle,plan,backend=self.backend,limits=self.limits)
            trace.save('execution.json',execution)
            return finish('EXECUTED' if execution.status=='EXECUTED' else 'FAILED',[execution.error_code or execution.status])
        except Exception as exc:
            diagnostic=classify_failure(exc,operation=stage)
            trace.save('error.json',diagnostic)
            return finish('FAILED',[diagnostic.code])
