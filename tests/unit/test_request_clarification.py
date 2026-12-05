"""Server-owned resume cursors with real EEVA; DB/model I/O are fixtures."""
import json
from pathlib import Path
import pytest
from scripts import month3_demo as flow
from src.orchestration import QueryController, ClarificationAnswer
from src.orchestration.sources import ApprovedOlistSources
from src.query_intelligence.models import QueryRequest, AccessContext
from src.text_to_sql import GenerationSettings, ModelCompletion
from src.sql_validation.validator import parse_readonly

ROOT=Path(__file__).resolve().parents[2]
QUESTION='Show orders where order status is delivered'
SQL="SELECT order_id,order_status FROM olist_raw.orders WHERE order_status='delivered'"


class Provider:
    def __init__(self,sql=SQL): self.sql,self.calls=sql,[]
    def complete(self,prompt,schema,settings):
        self.calls.append(prompt)
        return ModelCompletion(content=json.dumps(dict(sql=self.sql,selected_tables=[],selected_columns=[],assumptions=[])),
            model=settings.model,model_revision=settings.model_revision,prompt_tokens=1,output_tokens=1,elapsed_ms=0)


class Environment:
    def __init__(self,adapter):
        self.adapter=adapter;self.principal_id='test-user';self.database_id=adapter.database_id
        self.database_role=adapter.database_role;self.explains=[]
    def get_schema_snapshot(self): return self.adapter.get_schema_snapshot()
    def can_select(self,*args): return self.adapter.can_select(*args)
    def explain_readonly(self,sql): parse_readonly(sql);self.explains.append(sql)


def setup(tmp_path,*,question=QUESTION,denied=(),sql=SQL):
    adapter=flow.CatalogAdapter(denied_targets=denied);provider=Provider(sql)
    sources=ApprovedOlistSources(adapter,ROOT);environment=Environment(adapter)
    controller=QueryController(sources=sources,provider=provider,
        settings=GenerationSettings(model='fixture',model_revision='fixed'),trace_root=tmp_path,environment=environment)
    request=QueryRequest(question=question,database_id=adapter.database_id,
        access_context=AccessContext(principal_id='test-user',database_role=adapter.database_role))
    return controller,request,provider


def test_column_answer_reruns_retrieval_and_eeva_before_sql_and_preserves_filters(tmp_path):
    controller,request,provider=setup(tmp_path)
    initial=controller.run(request)
    assert initial.status=='NEEDS_CLARIFICATION' and initial.clarification.projections_required
    assert provider.calls==[] and initial.clarification.cycles_remaining==2
    resumed=controller.clarify(initial.trace_id,ClarificationAnswer(projections=('order_id','order_status')),
        access_context=request.access_context)
    assert resumed.status=='SQL_READY',resumed.model_dump_json()
    assert resumed.analysis.intent.filters==initial.analysis.intent.filters
    assert resumed.analysis.intent.projections==('olist_raw.orders.order_id','olist_raw.orders.order_status')
    assert resumed.analysis.intent.request_id==request.request_id and resumed.clarification_cycles==1
    assert resumed.parent_trace_id==initial.trace_id and resumed.root_trace_id==initial.root_trace_id
    assert len(provider.calls)==1 and resumed.correction.validation.passed
    trace=tmp_path/resumed.trace_id
    events=[json.loads(line) for line in (trace/'events.jsonl').read_text().splitlines()]
    approved=next(i for i,e in enumerate(events) if e['stage']=='EEVA' and e['outcome']=='GENERATE')
    called=next(i for i,e in enumerate(events) if e['stage']=='SQL_MODEL')
    assert approved<called and (trace/'initial_snapshot.json').exists()
    assert json.loads((trace/'request.json').read_text())['submitted_at']==request.submitted_at.isoformat().replace('+00:00','Z')


def test_explicit_column_selection_can_run_a_row_request_without_a_question_cycle(tmp_path):
    controller,request,provider=setup(tmp_path)
    result=controller.run(request,columns=('order_id','order_status'))
    assert result.status=='SQL_READY' and result.clarification_cycles==0 and len(provider.calls)==1


def test_clarification_cursor_is_single_use_and_immutable_results_are_not_sessions(tmp_path):
    controller,request,provider=setup(tmp_path)
    initial=controller.run(request)
    answer=ClarificationAnswer(projections=('order_id','order_status'))
    controller.clarify(initial.trace_id,answer,access_context=request.access_context)
    with pytest.raises(ValueError): controller.clarify(initial.trace_id,answer,access_context=request.access_context)
    assert len(provider.calls)==1


@pytest.mark.parametrize('identity',[AccessContext(principal_id='other-user',database_role='driftsql_olist_reader'),
    AccessContext(principal_id='test-user',database_role='driftsql_orders_limited')])
def test_another_identity_cannot_resume_or_consume_the_owner_cursor(tmp_path,identity):
    controller,request,provider=setup(tmp_path)
    initial=controller.run(request)
    with pytest.raises(PermissionError): controller.clarify(initial.trace_id,
        ClarificationAnswer(projections=('order_id','order_status')),access_context=identity)
    assert controller.can_clarify(initial.trace_id,access_context=request.access_context) and provider.calls==[]


@pytest.mark.parametrize('column',['*','unknown','olist_raw.customers.customer_city'])
def test_bad_projection_answer_is_rejected_without_resetting_or_consuming_a_valid_cursor(tmp_path,column):
    controller,request,provider=setup(tmp_path)
    initial=controller.run(request)
    with pytest.raises(ValueError): controller.clarify(initial.trace_id,ClarificationAnswer(projections=(column,)),
        access_context=request.access_context)
    assert controller.can_clarify(initial.trace_id,access_context=request.access_context) and provider.calls==[]
    assert controller._pending[initial.trace_id].session.completed_cycles==0


def test_denied_column_is_not_offered_and_forged_selection_cannot_override_access(tmp_path):
    controller,request,provider=setup(tmp_path,denied=('olist_raw.orders.order_id',))
    initial=controller.run(request)
    assert 'olist_raw.orders.order_id' not in initial.clarification.selectable_columns
    result=controller.clarify(initial.trace_id,ClarificationAnswer(projections=('order_id','order_status')),
        access_context=request.access_context)
    assert result.eeva_decision.value=='REJECT' and 'PERMISSION_DENIED' in result.reason_codes
    assert provider.calls==[] and result.clarification is None


def test_permission_revocation_after_offering_columns_is_checked_again(tmp_path):
    controller,request,provider=setup(tmp_path)
    initial=controller.run(request)
    assert 'olist_raw.orders.order_id' in initial.clarification.selectable_columns
    controller.sources.adapter.denied_targets=frozenset({'olist_raw.orders.order_id'})
    result=controller.clarify(initial.trace_id,ClarificationAnswer(projections=('order_id',)),access_context=request.access_context)
    assert result.eeva_decision.value=='REJECT' and provider.calls==[]


def test_unchanged_question_stops_with_no_progress_without_sql_generation(tmp_path):
    controller,request,provider=setup(tmp_path)
    initial=controller.run(request)
    result=controller.clarify(initial.trace_id,ClarificationAnswer(revised_question=QUESTION),access_context=request.access_context)
    assert result.decision.value=='REJECT' and 'RECOVERY_NO_PROGRESS' in result.reason_codes
    assert result.clarification_cycles<=2 and provider.calls==[]


def test_progressive_but_unresolved_answers_cannot_reset_the_two_cycle_limit(tmp_path):
    controller,request,provider=setup(tmp_path)
    initial=controller.run(request)
    first=controller.clarify(initial.trace_id,ClarificationAnswer(revised_question='Show orders'),access_context=request.access_context)
    assert first.status=='NEEDS_CLARIFICATION' and first.clarification_cycles==1
    second=controller.clarify(first.trace_id,ClarificationAnswer(revised_question='Show customer records'),access_context=request.access_context)
    assert second.status=='REJECTED' and second.clarification_cycles==2 and 'RECOVERY_EXHAUSTED' in second.reason_codes
    assert not controller.can_clarify(second.trace_id,access_context=request.access_context) and provider.calls==[]


def test_revised_write_request_is_stopped_before_fresh_retrieval_or_sql(tmp_path):
    controller,request,provider=setup(tmp_path)
    initial=controller.run(request);before=controller.sources.adapter.schema_calls
    result=controller.clarify(initial.trace_id,ClarificationAnswer(revised_question='Delete orders'),access_context=request.access_context)
    assert result.decision_stage=='QIM_PRECHECK' and result.reason_codes==('UNSUPPORTED_OPERATION',)
    assert controller.sources.adapter.schema_calls==before and provider.calls==[]


def test_expired_or_restarted_sessions_cannot_be_reconstructed_from_client_answers(tmp_path,monkeypatch):
    import importlib
    module=importlib.import_module('src.orchestration.controller')
    controller,request,provider=setup(tmp_path)
    initial=controller.run(request)
    deadline=controller._pending[initial.trace_id].expires_at
    monkeypatch.setattr(module,'monotonic',lambda:deadline+1)
    with pytest.raises(ValueError): controller.clarify(initial.trace_id,
        ClarificationAnswer(projections=('order_id',)),access_context=request.access_context)
    assert provider.calls==[]


def test_revised_join_request_retains_route_key_schema_obligations(tmp_path):
    sql=('SELECT c.customer_id,COUNT(o.customer_id) FROM olist_raw.orders o '
        'JOIN olist_raw.customers c ON o.customer_id=c.customer_id GROUP BY c.customer_id')
    controller,request,provider=setup(tmp_path,question='Count orders from Sao Paulo',sql=sql)
    initial=controller.run(request)
    assert initial.clarification is not None
    result=controller.clarify(initial.trace_id,
        ClarificationAnswer(revised_question='How many orders are there for each customer?'),access_context=request.access_context)
    assert result.status=='SQL_READY',result.model_dump_json()
    schema={o.target for o in result.analysis.required_evidence_obligations if o.evidence_type.value=='SCHEMA'}
    assert {'olist_raw.orders.customer_id','olist_raw.customers.customer_id'}<=schema and len(provider.calls)==1


def test_trusted_expansion_hook_cannot_drop_non_relationship_requirements(tmp_path):
    from src.clarification.controller import advance_clarification,RecoveryUpdate
    controller,request,_=setup(tmp_path)
    initial=controller.run(request);session=controller._pending[initial.trace_id].session
    update=RecoveryUpdate(snapshot=session.snapshot,context=session.context,clarified_intent=session.analysis.intent)
    with pytest.raises(ValueError,match='cannot drop'):
        advance_clarification(session,update,analysis_expander=lambda analysis:
            analysis.model_copy(update={'required_evidence_obligations':()}))


def test_client_answer_cannot_inject_source_authority_or_recovery_counters(tmp_path):
    controller,request,provider=setup(tmp_path)
    initial=controller.run(request)
    for key in ('permission_decisions','completed_cycles','sources','analysis_expander'):
        with pytest.raises(ValueError): controller.clarify(initial.trace_id,
            {'projections':['order_id'],key:'injected'},access_context=request.access_context)
    assert controller.can_clarify(initial.trace_id,access_context=request.access_context) and provider.calls==[]
