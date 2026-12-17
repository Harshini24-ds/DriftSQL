"""Engineering tests with real validation and controlled provider responses."""
import json
import pytest
from scripts import month3_demo as flow
from src.contracts.generation import require_validated_bundle
from src.join_reasoning import plan_joins
from src.self_correction import correct_sql
from src.text_to_sql import generate_sql, GenerationSettings, ModelCompletion

SETTINGS=GenerationSettings(model='fixture',model_revision='fixed-test-version')
AVG='SELECT AVG(price) FROM olist_raw.order_items'
SUM='SELECT SUM(price) FROM olist_raw.order_items'

class Provider:
    def __init__(self,answers): self.answers=iter(answers);self.calls=[]
    def complete(self,prompt,schema,settings):
        self.calls.append((prompt,settings))
        sql=next(self.answers)
        if isinstance(sql,Exception): raise sql
        return ModelCompletion(content=json.dumps(dict(sql=sql,selected_tables=[],selected_columns=[],assumptions=[])),
            model=settings.model,model_revision=settings.model_revision,prompt_tokens=1,output_tokens=1,elapsed_ms=0)

def inputs(sql=SUM):
    session,_,_=flow.start_flow('What is the average order-item price?',flow.current_repository())
    bundle=require_validated_bundle(session.analysis,session.result);intent=session.analysis.intent
    plan=plan_joins(intent,bundle)
    candidate=generate_sql('What is the average order-item price?',intent,bundle,plan,
        provider=Provider([sql]),settings=SETTINGS)
    return candidate,intent,bundle,plan

def run(sql,answers,**kwargs):
    candidate,intent,bundle,plan=inputs(sql);provider=Provider(answers)
    result=correct_sql('What is the average order-item price?',intent,bundle,plan,candidate,
        provider=provider,settings=kwargs.pop('settings',SETTINGS),**kwargs)
    return result,provider

def test_one_sql_repair_revalidates_same_bundle_plan_and_model():
    result,provider=run(SUM,[AVG])
    assert result.status=='STRUCTURAL_ONLY' and result.stop_reason=='REPAIRED'
    assert len(result.attempts)==len(provider.calls)==1
    assert result.candidate.bundle_id==result.validation.bundle_id
    assert result.candidate.join_plan_id==result.validation.join_plan_id
    assert result.candidate.prompt_version=='sql-repair-v3'
    prompt,settings=provider.calls[0]
    assert 'AGGREGATION_MISMATCH' in prompt and SUM in prompt and settings==SETTINGS

def test_two_distinct_sql_defects_can_be_repaired_within_bound():
    result,provider=run('SELECT AVG(prcie) FROM olist_raw.order_items',[SUM,AVG])
    assert result.status=='STRUCTURAL_ONLY' and len(result.attempts)==len(provider.calls)==2
    assert result.attempts[0].validation.status=='FAIL'
    assert result.attempts[1].validation.status=='STRUCTURAL_PASS'

def test_exhaustion_never_attempts_a_third_call():
    result,provider=run('SELECT AVG(prcie) FROM olist_raw.order_items',[SUM,'SELECT AVG(other_missing) FROM olist_raw.order_items',AVG])
    assert result.status=='FAILED' and result.stop_reason=='ATTEMPTS_EXHAUSTED'
    assert len(result.attempts)==len(provider.calls)==2

def test_unchanged_ast_stops_after_one_unhelpful_repair():
    result,provider=run(SUM,['SELECT  SUM(price) FROM olist_raw.order_items -- cosmetic'])
    assert result.status=='FAILED' and result.stop_reason=='NO_PROGRESS'
    assert len(provider.calls)==1

def test_repeated_diagnostic_stops_even_when_ast_changes():
    result,provider=run(SUM,['SELECT MAX(price) FROM olist_raw.order_items',AVG])
    assert result.stop_reason=='REPEATED_DIAGNOSTIC' and len(provider.calls)==1

@pytest.mark.parametrize('sql',['DELETE FROM olist_raw.order_items','SELECT pg_sleep(1) FROM olist_raw.order_items',
                               'SELECT AVG(price) FROM secret.private_table'])
def test_unsafe_output_does_not_reach_repair_provider(sql):
    result,provider=run(sql,[AVG])
    assert result.status=='FAILED' and result.stop_reason=='UNRECOVERABLE'
    assert provider.calls==[]

def test_valid_offline_sql_waits_for_live_checks_without_a_repair_call():
    result,provider=run(AVG,[])
    assert result.status=='STRUCTURAL_ONLY' and result.stop_reason=='NO_CORRECTION_NEEDED'
    assert result.attempts==() and provider.calls==[]

def test_provider_error_is_recorded_without_a_retry_or_secret_error_text():
    result,provider=run(SUM,[TimeoutError('private-token-secret')])
    assert result.stop_reason=='PROVIDER_ERROR' and len(provider.calls)==1
    assert 'private-token-secret' not in result.model_dump_json()

def test_model_settings_cannot_change_during_correction():
    result,provider=run(SUM,[AVG],settings=SETTINGS.model_copy(update={'seed':7}))
    assert result.stop_reason=='SETTINGS_CHANGED' and provider.calls==[]

@pytest.mark.parametrize('maximum',[-1,3,True])
def test_invalid_attempt_limits_fail_before_provider_call(maximum):
    with pytest.raises(ValueError): run(SUM,[AVG],max_attempts=maximum)

def test_zero_budget_does_not_call_provider():
    result,provider=run(SUM,[AVG],max_attempts=0)
    assert result.stop_reason=='ATTEMPTS_EXHAUSTED' and provider.calls==[]

class LiveEnvironment:
    def __init__(self,bundle,denied=False,error=None):
        self.database_id=bundle.database_id;self.database_role=bundle.database_role;self.principal_id=bundle.principal_id
        self.denied=denied;self.error=error;self.explains=[]
    def can_select(self,table,column=None): return not self.denied
    def get_schema_snapshot(self): return flow.CatalogAdapter().catalog
    def explain_readonly(self,sql):
        self.explains.append(sql)
        if self.error: raise self.error

def test_repaired_sql_gets_full_live_validation_again():
    candidate,intent,bundle,plan=inputs();provider=Provider([AVG]);environment=LiveEnvironment(bundle)
    result=correct_sql('question',intent,bundle,plan,candidate,provider=provider,settings=SETTINGS,environment=environment)
    assert result.status=='VALIDATED' and result.validation.passed and len(environment.explains)==1

@pytest.mark.parametrize('kind',['denied','timeout'])
def test_permission_or_infrastructure_failure_never_calls_model(kind):
    candidate,intent,bundle,plan=inputs(AVG);provider=Provider([AVG])
    environment=LiveEnvironment(bundle,denied=kind=='denied',error=TimeoutError('unavailable') if kind=='timeout' else None)
    result=correct_sql('question',intent,bundle,plan,candidate,provider=provider,settings=SETTINGS,environment=environment)
    assert result.stop_reason=='UNRECOVERABLE' and provider.calls==[]
