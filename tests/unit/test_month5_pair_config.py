"""Configuration and nonce isolation checks, not experimental performance."""
from copy import deepcopy
import json
import pytest
from scripts import month3_demo as flow
from experiments.b5_b6 import PairGuardError,PairOptions,assert_pair_config
from src.contracts.generation import make_baseline_bundle,prepare_initial_snapshot,require_validated_bundle
from src.join_reasoning import plan_joins
from src.text_to_sql import generate_sql,GenerationSettings,ModelCompletion
from src.text_to_sql.gateway import model_context


@pytest.mark.parametrize('key',['question','database_id','initial_snapshot_id','runtime','execute_requested',
    'database_role','access_policy_version','analysis_sha256'])
def test_pair_guard_rejects_any_difference_besides_eeva_enabled(key):
    left={'eeva_enabled':False,'question':'q','database_id':'db','initial_snapshot_id':'same',
        'runtime':{'seed':42},'execute_requested':False,'database_role':'reader',
        'access_policy_version':'v1','analysis_sha256':'hash'}
    right={**deepcopy(left),'eeva_enabled':True,key:'different'}
    with pytest.raises(PairGuardError): assert_pair_config(left,right)


def test_pair_guard_accepts_only_the_intended_treatment_flag():
    assert_pair_config({'eeva_enabled':False,'shared':{'seed':42}},
        {'eeva_enabled':True,'shared':{'seed':42}})
    with pytest.raises(PairGuardError): assert_pair_config({'eeva_enabled':True},{'eeva_enabled':True})
    with pytest.raises(PairGuardError):
        assert_pair_config({'eeva_enabled':False,'missing_value':None},{'eeva_enabled':True})


@pytest.mark.parametrize('count',[-1,3,True])
def test_pair_options_cannot_raise_the_production_correction_bound(count):
    with pytest.raises(ValueError): PairOptions(max_sql_repairs=count)


def test_prompt_projection_removes_only_audit_fields_and_keeps_every_evidence_record():
    context={'bundle_id':'B5-private-id','snapshot_id':'snapshot-id','schema_ddl':'ddl',
        'intent':{'request_id':'case-label-missing','entities':['table']},
        'evidence':[{'value':'The literal request_id is business data','source_version':'old'}],
        'sql_repair':{'previous_candidate_id':'old-id','previous_sql':'SELECT COUNT(*)','diagnostics':[{'code':'x'}]}}
    before=deepcopy(context);first=model_context(context)
    other=deepcopy(context);other['bundle_id']='EEVA-other';other['intent']['request_id']='case-label-clean'
    other['sql_repair']['previous_candidate_id']='another-id';other['snapshot_id']='newer-id'
    assert model_context(other)==first and context==before
    assert first['evidence']==context['evidence']
    assert 'request_id' not in first['intent'] and 'previous_candidate_id' not in first['sql_repair']


def test_identical_evidence_gets_identical_b5_b6_model_prompts_but_distinct_audit_bindings():
    question='What is the average order-item price?'
    session,_,_=flow.start_flow(question,flow.current_repository())
    approved=require_validated_bundle(session.analysis,session.result)
    prepared=prepare_initial_snapshot(session.analysis,approved.evidence_snapshot(),
        can_read_evidence=lambda _:True,access_policy_version='fixture')
    baseline=make_baseline_bundle(session.analysis,prepared)
    again=flow.start_clarification(session.analysis,prepared.evidence_snapshot(),session.context,timeout_seconds=3)
    treatment=require_validated_bundle(again.analysis,again.result)
    prompts=[]
    class Provider:
        def complete(self,prompt,schema,settings):
            prompts.append((prompt,schema))
            return ModelCompletion(content=json.dumps(dict(sql='SELECT AVG(price) FROM olist_raw.order_items',
                selected_tables=[],selected_columns=[],assumptions=[])),model=settings.model,
                model_revision=settings.model_revision,prompt_tokens=1,output_tokens=1,elapsed_ms=0)
    candidates=[];settings=GenerationSettings(model='fixture',model_revision='fixed')
    for bundle in (baseline,treatment):
        candidates.append(generate_sql(question,session.analysis.intent,bundle,plan_joins(session.analysis.intent,bundle),
            provider=Provider(),settings=settings))
    assert prompts[0]==prompts[1] and candidates[0].prompt_sha256==candidates[1].prompt_sha256
    assert candidates[0].bundle_id!=candidates[1].bundle_id
    assert candidates[0].context_sha256!=candidates[1].context_sha256
