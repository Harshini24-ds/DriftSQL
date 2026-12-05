"""Execution gate tests: live environment and rows are fixtures, not DB results."""
from hashlib import sha256
import json
import pytest
from scripts import month3_demo as flow
from src.contracts.generation import require_validated_bundle
from src.execution import execute_candidate,ExecutionLimits
from src.execution.models import BackendResult
from src.join_reasoning import plan_joins
from src.text_to_sql import generate_sql,GenerationSettings,ModelCompletion

def inputs(sql='SELECT AVG(price) FROM olist_raw.order_items'):
    session,_,_=flow.start_flow('What is the average order-item price?',flow.current_repository())
    bundle=require_validated_bundle(session.analysis,session.result);plan=plan_joins(session.analysis.intent,bundle)
    class Provider:
        def complete(self,prompt,schema,settings):
            return ModelCompletion(content=json.dumps(dict(sql=sql,selected_tables=[],selected_columns=[],assumptions=[])),
                model=settings.model,model_revision=settings.model_revision,prompt_tokens=1,output_tokens=1,elapsed_ms=0)
    candidate=generate_sql('question',session.analysis.intent,bundle,plan,provider=Provider(),
        settings=GenerationSettings(model='fixture',model_revision='fixture'))
    return candidate,session.analysis.intent,bundle,plan

class Environment:
    def __init__(self,bundle,denied=False):
        self.database_id=bundle.database_id;self.database_role=bundle.database_role;self.principal_id=bundle.principal_id
        self.denied=denied;self.calls=[]
    def can_select(self,table,column=None): self.calls.append('permission');return not self.denied
    def get_schema_snapshot(self): self.calls.append('catalog');return flow.CatalogAdapter().catalog
    def explain_readonly(self,sql): self.calls.append('preflight')

class Backend:
    def __init__(self,bundle,*,denied=False,error=None,rows='[{"average_price":"123.45"}]',wrong_hash=False):
        self.environment=Environment(bundle,denied);self.error=error;self.rows_json=rows;self.calls=[];self.wrong_hash=wrong_hash
    def execute_readonly(self,sql,limits):
        self.calls.append((sql,limits))
        if self.error: raise self.error
        return BackendResult(executed_sql_sha256='wrong' if self.wrong_hash else sha256(sql.encode()).hexdigest(),
            rows_json=self.rows_json,elapsed_ms=1)

def test_executor_freshly_validates_before_fetching_rows():
    args=inputs();backend=Backend(args[2]);result=execute_candidate(*args,backend=backend)
    assert result.status=='EXECUTED' and result.validation.passed
    assert backend.environment.calls[-1]=='preflight' and len(backend.calls)==1
    assert result.rows[0]['average_price']=='123.45' and result.row_count==1
    copy=result.rows;copy[0]['average_price']='changed'
    assert result.rows[0]['average_price']=='123.45'

def test_no_backend_cannot_turn_structural_pass_into_execution():
    assert execute_candidate(*inputs()).status=='REJECTED'

def test_missing_live_environment_is_rejected_without_execution():
    args=inputs();backend=Backend(args[2]);backend.environment=None
    result=execute_candidate(*args,backend=backend)
    assert result.status=='REJECTED' and not backend.calls

def test_unsafe_candidate_never_reaches_database_execution():
    args=inputs('DELETE FROM olist_raw.order_items');backend=Backend(args[2])
    result=execute_candidate(*args,backend=backend)
    assert result.status=='REJECTED' and not backend.calls and not backend.environment.calls

def test_current_permission_denial_stops_execution():
    args=inputs();backend=Backend(args[2],denied=True);result=execute_candidate(*args,backend=backend)
    assert result.status=='PERMISSION_DENIED' and not backend.calls

@pytest.mark.parametrize('error,status',[(PermissionError('secret'),'PERMISSION_DENIED'),
    (TimeoutError('secret'),'TIMED_OUT'),(RuntimeError('secret'),'ERROR')])
def test_execution_failure_has_safe_error_and_no_retry(error,status):
    args=inputs();backend=Backend(args[2],error=error);result=execute_candidate(*args,backend=backend)
    assert result.status==status and len(backend.calls)==1
    assert 'secret' not in result.message and result.rows_json=='[]'

def test_backend_cannot_return_unbound_sql_results():
    args=inputs();backend=Backend(args[2],wrong_hash=True)
    result=execute_candidate(*args,backend=backend)
    assert result.status=='ERROR' and result.error_code=='BACKEND_CONTRACT_FAILURE' and result.row_count==0

@pytest.mark.parametrize('rows,limits',[('[{"x":1},{"x":2}]',ExecutionLimits(max_rows=1)),
    (json.dumps([{'x':'a'*300}]),ExecutionLimits(max_bytes=256))])
def test_executor_checks_backend_output_limits_independently(rows,limits):
    args=inputs();backend=Backend(args[2],rows=rows)
    assert execute_candidate(*args,backend=backend,limits=limits).status=='ERROR'

def test_changed_candidate_does_not_reach_execution():
    candidate,intent,bundle,plan=inputs();backend=Backend(bundle)
    result=execute_candidate(candidate.model_copy(update={'join_plan_id':'another'}),intent,bundle,plan,backend=backend)
    assert result.status=='REJECTED' and not backend.calls

@pytest.mark.parametrize('limits',[{'max_rows':0},{'timeout_ms':0},{'max_bytes':10},{'timeout_ms':30001}])
def test_invalid_execution_limits_are_rejected(limits):
    with pytest.raises(ValueError): ExecutionLimits(**limits)
