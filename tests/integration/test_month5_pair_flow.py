"""Actual pipeline modules with explicitly simulated DB/model dependencies."""
from pathlib import Path
import json
import pytest
from scripts import month3_demo as flow
from experiments.b5_b6 import PairedRunner,PairOptions,PairGuardError
from src.contracts.evidence import EvidenceType
from src.orchestration.sources import ApprovedOlistSources
from src.query_intelligence.models import QueryRequest,AccessContext
from src.text_to_sql import GenerationSettings,ModelCompletion

ROOT=Path(__file__).resolve().parents[2]
SETTINGS=GenerationSettings(model='fixture',model_revision='fixed')


class Provider:
    def __init__(self): self.calls=0;self.callback=None
    def complete(self,prompt,schema,settings):
        self.calls+=1
        if self.callback: self.callback()
        return ModelCompletion(content=json.dumps(dict(sql='SELECT AVG(price) FROM olist_raw.order_items',
            selected_tables=[],selected_columns=[],assumptions=[])),model=settings.model,
            model_revision=settings.model_revision,prompt_tokens=1,output_tokens=1,elapsed_ms=0)


class Sources(ApprovedOlistSources):
    def __init__(self,adapter,root,*,missing=False,always_missing=False):
        super().__init__(adapter,root);self.reads=0;self.retrievals=0
        self.missing=missing;self.always_missing=always_missing
    def read(self,as_of):
        self.reads+=1
        return super().read(as_of)
    def retrieve(self,analysis,repository):
        self.retrievals+=1
        if self.always_missing or self.missing and self.retrievals==1:
            repository=tuple(item for item in repository if item.type!=EvidenceType.METADATA)
        return super().retrieve(analysis,repository)


def setup(tmp_path,*,missing=False,always_missing=False,recover=True,denied=()):
    sources=Sources(flow.CatalogAdapter(denied_targets=denied),ROOT,missing=missing,always_missing=always_missing)
    provider=Provider()
    runner=PairedRunner(sources=sources,provider=provider,settings=SETTINGS,root=ROOT,output_root=tmp_path,
        options=PairOptions(auto_recover=recover))
    request=QueryRequest(question='What is the average order-item price?',database_id='olist_primary',
        access_context=AccessContext(principal_id='pair-fixture',database_role='driftsql_olist_reader'))
    return runner,request,provider,sources


def test_common_preparation_runs_once_and_b5_has_no_eeva_prediction(tmp_path):
    runner,request,provider,sources=setup(tmp_path)
    result=runner.run(request,gate_only=True)
    assert sources.reads==1 and sources.retrievals==1 and provider.calls==0
    assert result['configuration_match'] and result['gold_labels_used_by_runtime'] is False
    b5,b6=(result['modes'][mode] for mode in ('B5','B6'))
    assert b5['status']=='BASELINE_READY' and b5['initial_eeva_decision'] is None
    assert b6['status']=='EVIDENCE_READY' and b6['initial_eeva_decision']=='GENERATE'
    root=tmp_path/result['pair_id']
    config=json.loads((root/'pair_configuration.json').read_text())['configurations']
    assert config['B5']['initial_snapshot_id']==config['B6']['initial_snapshot_id']==result['initial_snapshot_id']
    assert (root/'B5'/b5['trace_id']/'initial_snapshot.json').read_bytes()==(
        root/'B6'/b6['trace_id']/'initial_snapshot.json').read_bytes()


def test_full_clean_pair_uses_the_real_shared_generator_and_validator(tmp_path):
    runner,request,provider,sources=setup(tmp_path)
    result=runner.run(request)
    assert provider.calls==2 and sources.reads==1
    assert all(value['status']=='SQL_READY' and value['sql_validation']=='STRUCTURAL_PASS'
        for value in result['modes'].values())
    assert (tmp_path/result['pair_id']/'results.csv').exists()


def test_missing_metadata_is_preserved_by_b5_while_b6_clarifies(tmp_path):
    runner,request,provider,_=setup(tmp_path,missing=True,recover=False)
    result=runner.run(request)
    b5,b6=result['modes']['B5'],result['modes']['B6']
    assert b5['status']=='SQL_READY' and b5['sql_model_calls']==1
    assert b6['initial_eeva_decision']=='CLARIFY' and b6['status']=='NEEDS_CLARIFICATION'
    assert b6['sql_model_calls']==0 and provider.calls==1
    root=tmp_path/result['pair_id']
    initial=json.loads((root/'prepared_initial.json').read_text())
    baseline=json.loads((root/'B5'/b5['trace_id']/'bundle.json').read_text())
    assert baseline['snapshot_json']==initial['snapshot_json']


@pytest.mark.parametrize('order',[('B5','B6'),('B6','B5')])
def test_b6_recovery_logs_new_snapshots_without_replacing_the_common_initial(tmp_path,order):
    runner,request,provider,sources=setup(tmp_path,missing=True)
    result=runner.run(request,order=order)
    b5,b6=result['modes']['B5'],result['modes']['B6']
    assert b6['initial_eeva_decision']=='CLARIFY' and b6['final_eeva_decision']=='GENERATE'
    assert b6['clarification_cycles']==1 and len(b6['recovery_snapshot_ids'])==1
    assert b5['initial_snapshot_id']==b6['initial_snapshot_id']==result['initial_snapshot_id']
    assert b5['snapshot_id']==result['initial_snapshot_id']
    assert b6['snapshot_id']!=result['initial_snapshot_id']
    assert sources.reads==2 and provider.calls==2


def test_unchanged_recovery_rejects_without_a_b6_model_call(tmp_path):
    runner,request,provider,_=setup(tmp_path,always_missing=True)
    result=runner.run(request)
    b6=result['modes']['B6']
    assert b6['status']=='REJECTED' and 'RECOVERY_EXHAUSTED' in b6['reason_codes']
    assert b6['sql_model_calls']==0 and provider.calls==1


def test_actual_eeva_function_is_called_only_for_b6(tmp_path,monkeypatch):
    import experiments.b5_b6 as module
    real=module.start_clarification;calls=[]
    def record(*args,**kwargs):
        calls.append(1);return real(*args,**kwargs)
    monkeypatch.setattr(module,'start_clarification',record)
    runner,request,_,_=setup(tmp_path)
    result=runner.run(request,gate_only=True)
    assert len(calls)==1 and result['modes']['B5']['initial_eeva_decision'] is None


def test_permission_denial_keeps_mandatory_access_filter_in_both_modes(tmp_path):
    runner,request,provider,_=setup(tmp_path,denied=('olist_raw.order_items',))
    result=runner.run(request)
    b6=result['modes']['B6']
    assert b6['initial_eeva_decision']=='REJECT' and 'PERMISSION_DENIED' in b6['reason_codes']
    assert b6['sql_model_calls']==0 and b6['execution_status'] is None
    b5=result['modes']['B5']
    assert b5['status']=='REJECTED' and b5['execution_status'] is None
    assert b5['sql_model_calls']==provider.calls and provider.calls>0
    initial=json.loads((tmp_path/result['pair_id']/'initial_snapshot.json').read_text())
    assert initial['evidence_items']==[]  # No denied schema facts reached either model input.


def test_unsupported_request_reaches_neither_sources_nor_model(tmp_path):
    runner,request,provider,sources=setup(tmp_path)
    result=runner.run(request.model_copy(update={'question':'Delete orders'}))
    assert sources.reads==provider.calls==0
    assert all(value['decision_stage']=='QIM_PRECHECK' and value['sql_model_calls']==0
        for value in result['modes'].values())


def test_runtime_configuration_drift_invalidates_pair_before_second_mode(tmp_path):
    runner,request,provider,_=setup(tmp_path)
    provider.callback=lambda:setattr(runner,'settings',SETTINGS.model_copy(update={'seed':7}))
    with pytest.raises(PairGuardError,match='configuration changed'):
        runner.run(request)
    assert provider.calls==1
    assert not list(tmp_path.glob('*/pair_result.json'))


def test_gate_only_cannot_execute_and_backend_is_required(tmp_path):
    runner,request,provider,_=setup(tmp_path)
    with pytest.raises(PairGuardError): runner.run(request,gate_only=True,execute=True)
    assert provider.calls==0


def test_paired_execution_uses_shared_live_checks_and_records_stage_timings(tmp_path):
    from hashlib import sha256
    from src.execution.models import BackendResult
    runner,request,provider,sources=setup(tmp_path)
    class Environment:
        adapter=sources.adapter
        database_id=sources.adapter.database_id
        database_role=sources.adapter.database_role
        principal_id=request.access_context.principal_id
        explains=0
        def can_select(self,*args): return True
        def get_schema_snapshot(self): return self.adapter.catalog
        def explain_readonly(self,sql): self.explains+=1
    environment=Environment()
    class Backend:
        def __init__(self): self.environment=environment;self.calls=0
        def execute_readonly(self,sql,limits):
            self.calls+=1
            return BackendResult(executed_sql_sha256=sha256(sql.encode()).hexdigest(),
                rows_json='[{"fixture_average":"1.00"}]',elapsed_ms=0)
    runner.environment=environment;runner.backend=Backend()
    result=runner.run(request,execute=True)
    assert provider.calls==2 and runner.backend.calls==2 and environment.explains==4
    assert all(value['status']=='EXECUTED' and value['sql_validation']=='PASS'
        for value in result['modes'].values())
    assert 'eeva_initial' not in result['modes']['B5']['stage_latency_ms']
    assert result['modes']['B6']['stage_latency_ms']['eeva_initial']>=0
