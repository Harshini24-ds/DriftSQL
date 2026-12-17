"""Integration checks with fixture model/live environment/rows; no live DB claims."""
from hashlib import sha256
from pathlib import Path
import json
import pytest
from scripts import month3_demo as flow
from src.contracts.generation import require_validated_bundle
from src.execution import execute_candidate
from src.execution.models import BackendResult
from src.join_reasoning import plan_joins
from src.self_correction import correct_sql
from src.text_to_sql import generate_sql, GenerationSettings, ModelCompletion

QUESTION = 'What is the average order-item price?'
SETTINGS = GenerationSettings(model='fixture', model_revision='fixed')


class Provider:
    def __init__(self): self.calls = []
    def complete(self, prompt, schema, settings):
        self.calls.append((prompt, settings))
        sql = 'SELECT '+('SUM' if len(self.calls) == 1 else 'AVG')+'(price) FROM olist_raw.order_items'
        return ModelCompletion(content=json.dumps(dict(sql=sql, selected_tables=[], selected_columns=[], assumptions=[])),
            model=settings.model, model_revision=settings.model_revision, prompt_tokens=1, output_tokens=1, elapsed_ms=0)


class Environment:
    def __init__(self, bundle):
        self.database_id, self.database_role, self.principal_id = bundle.database_id, bundle.database_role, bundle.principal_id
        self.denied = False
        self.explains = []
    def can_select(self, table, column=None): return not self.denied
    def get_schema_snapshot(self): return flow.CatalogAdapter().catalog
    def explain_readonly(self, sql): self.explains.append(sql)


class Backend:
    def __init__(self, environment): self.environment, self.calls = environment, []
    def execute_readonly(self, sql, limits):
        self.calls.append(sql)
        return BackendResult(executed_sql_sha256=sha256(sql.encode()).hexdigest(),
            rows_json='[{"fixture_average":"1.00"}]', elapsed_ms=0)


def repaired_flow():
    session, _, _ = flow.start_flow(QUESTION, flow.current_repository())
    bundle = require_validated_bundle(session.analysis, session.result)
    intent = session.analysis.intent
    plan = plan_joins(intent, bundle)
    provider = Provider()
    candidate = generate_sql(QUESTION, intent, bundle, plan, provider=provider, settings=SETTINGS)
    environment = Environment(bundle)
    correction = correct_sql(QUESTION, intent, bundle, plan, candidate,
        provider=provider, settings=SETTINGS, environment=environment)
    return correction, intent, bundle, plan, provider, environment


def test_repair_then_execution_refreshes_all_live_checks_again():
    correction, intent, bundle, plan, provider, environment = repaired_flow()
    assert correction.status == 'VALIDATED' and len(correction.attempts) == 1
    assert len(environment.explains) == 1
    backend = Backend(environment)
    result = execute_candidate(correction.candidate, intent, bundle, plan, backend=backend)
    assert result.status == 'EXECUTED' and len(environment.explains) == 2 and len(backend.calls) == 1
    # IDs are content hashes; equal outcomes can share an ID after a fresh run.
    assert result.validation is not correction.validation
    assert all(settings == SETTINGS for _, settings in provider.calls)
    assert correction.candidate.bundle_id == result.bundle_id == bundle.bundle_id


def test_permission_revocation_after_repair_prevents_execution():
    correction, intent, bundle, plan, _, environment = repaired_flow()
    environment.denied = True
    backend = Backend(environment)
    result = execute_candidate(correction.candidate, intent, bundle, plan, backend=backend)
    assert result.status == 'PERMISSION_DENIED' and backend.calls == []


def test_eeva_denial_cannot_supply_a_production_generation_bundle():
    session, _, _ = flow.start_flow(QUESTION, flow.current_repository(),
        adapter=flow.CatalogAdapter(denied_targets=('olist_raw.order_items',)))
    with pytest.raises(ValueError): require_validated_bundle(session.analysis, session.result)


def test_saved_runner_offline_preserves_original_candidate_and_never_executes(tmp_path, capsys):
    from scripts.month4_run_saved import main
    session, _, _ = flow.start_flow(QUESTION, flow.current_repository())
    bundle = require_validated_bundle(session.analysis, session.result)
    plan = plan_joins(session.analysis.intent, bundle)
    provider = Provider()
    provider.calls.append(('skip the wrong first fixture answer', SETTINGS))
    candidate = generate_sql(QUESTION, session.analysis.intent, bundle, plan, provider=provider, settings=SETTINGS)
    source = tmp_path/'source'; source.mkdir()
    for name, obj in [('candidate.json', candidate), ('analysis.json', session.analysis),
                      ('bundle.json', bundle), ('join_plan.json', plan)]:
        (source/name).write_text(obj.model_dump_json(), encoding='utf-8')
    original = (source/'candidate.json').read_bytes()
    assert main([str(source), '--repair', '--question', QUESTION, '--output-root', str(tmp_path/'output')]) == 0
    assert (source/'candidate.json').read_bytes() == original
    assert 'STRUCTURAL_PASS' in capsys.readouterr().out
    summary = json.loads(next((tmp_path/'output').glob('*/summary.json')).read_text())
    assert summary['model_calls'] == 0 and summary['execution_status'] == 'NOT_PERFORMED'


def test_controlled_fault_is_labelled_and_does_not_modify_original_candidate():
    from scripts.month4_run_saved import controlled_aggregate_fault
    correction, _, _, _, _, _ = repaired_flow()
    original = correction.candidate
    faulty = controlled_aggregate_fault(original)
    assert faulty.candidate_id.startswith('FAULT-') and 'SUM' in faulty.sql
    assert 'AVG' in original.sql and original.candidate_id != faulty.candidate_id
    assert json.loads(faulty.raw_response_json)['sql'] == faulty.sql


def test_joined_count_repairs_an_absent_id_using_the_same_approved_bundle():
    from src.sql_validation import validate_candidate
    from src.query_intelligence.join_requirements import expand_join_requirements
    question = 'How many orders are there for each customer?'
    repository = flow.current_repository()
    adapter = flow.CatalogAdapter()
    analysis = expand_join_requirements(flow.make_analysis(question, repository), adapter.catalog)
    _, snapshot, context = flow.retrieve_snapshot(analysis, adapter, repository)
    session = flow.start_clarification(analysis, snapshot, context, timeout_seconds=3)
    bundle = require_validated_bundle(session.analysis, session.result)
    intent = session.analysis.intent
    plan = plan_joins(intent, bundle)
    prefix = 'SELECT c.customer_id,COUNT('
    suffix = ') AS order_count FROM olist_raw.customers c JOIN olist_raw.orders o '
    suffix += 'ON c.customer_id=o.customer_id GROUP BY c.customer_id ORDER BY order_count DESC NULLS LAST'

    class CountProvider:
        def __init__(self): self.calls = []
        def complete(self, prompt, schema, settings):
            self.calls.append((prompt, settings))
            sql = prefix + 'o.order_id' + suffix
            return ModelCompletion(content=json.dumps(dict(sql=sql, selected_tables=[],
                selected_columns=[], assumptions=[])), model=settings.model,
                model_revision=settings.model_revision, prompt_tokens=1, output_tokens=1, elapsed_ms=0)

    provider = CountProvider()
    candidate = generate_sql(question, intent, bundle, plan, provider=provider, settings=SETTINGS)
    failed = validate_candidate(candidate, intent, bundle, plan)
    assert failed.status == 'FAIL' and failed.diagnostics[0].code.value == 'COLUMN_NOT_FOUND'
    environment = Environment(bundle)
    correction = correct_sql(question, intent, bundle, plan, candidate,
        provider=provider, settings=SETTINGS, environment=environment)
    assert correction.status == 'VALIDATED' and len(correction.attempts) == 1
    assert correction.attempts[0].kind == 'RECORD_COUNT'
    assert correction.candidate.derivation.rule == 'record-count-v1'
    assert correction.candidate.raw_response_json == candidate.raw_response_json
    assert correction.candidate.bundle_id == candidate.bundle_id == bundle.bundle_id
    assert correction.candidate.join_plan_id == candidate.join_plan_id == plan.plan_id
    assert correction.candidate.settings_json == candidate.settings_json
    assert len(environment.explains) == 1 and len(provider.calls) == 1
    assert 'COUNT(*)' in correction.candidate.sql


def test_request_controller_records_the_count_repair_without_a_second_model_call(tmp_path):
    from src.orchestration import QueryController
    from src.orchestration.sources import ApprovedOlistSources
    from src.query_intelligence.models import AccessContext,QueryRequest
    class CountProvider:
        def __init__(self): self.calls=0
        def complete(self,prompt,schema,settings):
            self.calls+=1
            sql=('SELECT c.customer_id,COUNT(o.order_id) AS order_count '
                'FROM olist_raw.customers c JOIN olist_raw.orders o '
                'ON c.customer_id=o.customer_id GROUP BY c.customer_id')
            return ModelCompletion(content=json.dumps(dict(sql=sql,selected_tables=[],
                selected_columns=[],assumptions=[])),model=settings.model,
                model_revision=settings.model_revision,prompt_tokens=1,output_tokens=1,elapsed_ms=0)
    provider=CountProvider()
    root=Path(__file__).resolve().parents[2]
    controller=QueryController(sources=ApprovedOlistSources(flow.CatalogAdapter(),root),
        provider=provider,settings=SETTINGS,trace_root=tmp_path)
    request=QueryRequest(question='How many orders are there for each customer?',database_id='olist_primary',
        access_context=AccessContext(principal_id='count-fixture',database_role='driftsql_olist_reader'))
    result=controller.run(request)
    assert result.status=='SQL_READY' and result.eeva_decision.value=='GENERATE'
    assert provider.calls==result.sql_model_calls==1
    assert result.correction.attempts[0].kind=='RECORD_COUNT'
    original=json.loads((tmp_path/result.trace_id/'initial_candidate.json').read_text())
    final=json.loads((tmp_path/result.trace_id/'candidate.json').read_text())
    assert 'o.order_id' in original['sql'] and 'COUNT(*)' in final['sql']
    assert original['raw_response_json']==final['raw_response_json']
    assert final['derivation']['source_candidate_id']==original['candidate_id']
