"""Actual core pipeline with engineering provider/environment fixtures."""
from hashlib import sha256
import json
from pathlib import Path
import pytest
from scripts import month3_demo as flow
from src.execution.models import BackendResult
from src.orchestration import QueryController
from src.orchestration.sources import ApprovedOlistSources
from src.query_intelligence.models import AccessContext, QueryRequest
from src.text_to_sql import GenerationSettings, ModelCompletion

ROOT = Path(__file__).resolve().parents[2]
AVG = 'SELECT AVG(price) AS average_price FROM olist_raw.order_items'
SETTINGS = GenerationSettings(model='fixture', model_revision='fixed')


class Provider:
    def __init__(self, answers): self.answers, self.calls = iter(answers), []
    def complete(self, prompt, schema, settings):
        self.calls.append(prompt)
        answer = next(self.answers)
        if isinstance(answer, Exception): raise answer
        return ModelCompletion(content=json.dumps(dict(sql=answer, selected_tables=[], selected_columns=[], assumptions=[])),
            model=settings.model, model_revision=settings.model_revision, prompt_tokens=1, output_tokens=1, elapsed_ms=0)


class Environment:
    def __init__(self, adapter):
        self.adapter = adapter; self.principal_id = 'test-user'; self.explains = []
        self.database_id = adapter.database_id; self.database_role = adapter.database_role
        self.revoked = False
    def get_schema_snapshot(self): return self.adapter.get_schema_snapshot()
    def can_select(self, table, column=None): return not self.revoked and self.adapter.can_select(table, column)
    def explain_readonly(self, sql): self.explains.append(sql)


class Backend:
    def __init__(self, environment): self.environment, self.calls = environment, []
    def execute_readonly(self, sql, limits):
        self.calls.append(sql)
        return BackendResult(executed_sql_sha256=sha256(sql.encode()).hexdigest(), rows_json='[{"fixture_average":"1.00"}]', elapsed_ms=0)


def setup(tmp_path, *, answers=(AVG,), denied=(), question='What is the average order-item price?'):
    adapter = flow.CatalogAdapter(denied_targets=denied)
    sources = ApprovedOlistSources(adapter, ROOT)
    environment = Environment(adapter)
    provider = Provider(answers)
    backend = Backend(environment)
    controller = QueryController(sources=sources, provider=provider, settings=SETTINGS, trace_root=tmp_path,
        environment=environment, backend=backend)
    request = QueryRequest(database_id=adapter.database_id, question=question,
        access_context=AccessContext(principal_id=environment.principal_id, database_role=adapter.database_role))
    return controller, request, provider, backend


def test_new_question_flows_through_real_stages_and_fixture_execution(tmp_path):
    controller, request, provider, backend = setup(tmp_path)
    result = controller.run(request, execute=True)
    assert result.status == 'EXECUTED', result.model_dump_json()
    assert result.eeva_decision.value == 'GENERATE' and result.sql_model_calls == len(provider.calls) == 1
    assert result.correction.validation.passed and result.execution.validation.passed
    assert len(backend.environment.explains) == 2 and len(backend.calls) == 1
    trace = tmp_path/result.trace_id
    assert {'initial_snapshot.json', 'bundle.json', 'analysis.json', 'join_plan.json', 'sql_call_1_request.json',
        'candidate.json', 'validation.json', 'execution.json', 'result.json'} <= {p.name for p in trace.iterdir()}
    assert json.loads((trace/'result.json').read_text())['request_id'] == request.request_id


def test_execution_requires_explicit_request_even_with_a_valid_query(tmp_path):
    controller, request, _, backend = setup(tmp_path)
    result = controller.run(request)
    assert result.status == 'SQL_READY' and result.correction.validation.passed and not backend.calls


def test_unsupported_query_stops_before_db_qim_model_and_sql_model(tmp_path):
    controller, request, provider, backend = setup(tmp_path, question='Delete orders', answers=())
    result = controller.run(request, execute=True)
    assert result.status == 'REJECTED' and result.decision_stage == 'QIM_PRECHECK'
    assert result.reason_codes == ('UNSUPPORTED_OPERATION',) and result.eeva_decision is None
    assert not provider.calls and not backend.calls and controller.sources.adapter.schema_calls == 0


def test_denial_stops_before_sql_model_and_exposes_no_protected_evidence(tmp_path):
    controller, request, provider, backend = setup(tmp_path, denied=('olist_raw.order_items.price',), answers=())
    result = controller.run(request, execute=True)
    assert result.status == 'REJECTED' and result.eeva_decision.value == 'REJECT'
    assert not provider.calls and not backend.calls
    snapshot = json.loads((tmp_path/result.trace_id/'initial_snapshot.json').read_text())
    assert snapshot['evidence_items'] == []


def test_unsafe_generated_sql_is_not_repaired_or_executed(tmp_path):
    controller, request, provider, backend = setup(tmp_path, answers=('DELETE FROM olist_raw.order_items',))
    result = controller.run(request, execute=True)
    assert result.status == 'REJECTED' and result.decision_stage == 'SQL_VALIDATION'
    assert len(provider.calls) == 1 and not backend.calls and result.correction.attempts == ()


def test_one_repair_preserves_bundle_and_returns_validated_sql(tmp_path):
    controller, request, provider, backend = setup(tmp_path, answers=(AVG.replace('AVG', 'SUM'), AVG))
    result = controller.run(request, execute=True)
    assert result.status == 'EXECUTED' and result.sql_model_calls == 2
    assert len(result.correction.attempts) == 1 and len(backend.calls) == 1


def test_db_failure_is_fail_closed_without_secret_error_text(tmp_path):
    controller, request, provider, backend = setup(tmp_path, answers=())
    def unavailable(): raise RuntimeError('password=do-not-persist')
    controller.sources.adapter.get_schema_snapshot = unavailable
    result = controller.run(request, execute=True)
    assert result.status == 'FAILED' and result.decision_stage == 'RETRIEVAL'
    assert not provider.calls and not backend.calls
    assert 'do-not-persist' not in ''.join(p.read_text() for p in (tmp_path/result.trace_id).glob('*.json'))


def test_sql_model_failure_never_executes_and_is_traceable(tmp_path):
    controller, request, provider, backend = setup(tmp_path, answers=(TimeoutError('private-token'),))
    result = controller.run(request, execute=True)
    assert result.status == 'FAILED' and result.decision_stage == 'SQL_GENERATION'
    assert result.sql_model_calls == 1 and not backend.calls
    assert 'private-token' not in result.model_dump_json()


def test_request_identity_cannot_override_server_role_or_principal(tmp_path):
    controller, request, provider, backend = setup(tmp_path, answers=())
    changed = request.model_copy(update={'access_context': AccessContext(principal_id='other-user', database_role='driftsql_olist_reader')})
    result = controller.run(changed, execute=True)
    assert result.reason_codes == ('REQUEST_CONTEXT_MISMATCH',)
    assert not provider.calls and controller.sources.adapter.schema_calls == 0


def test_row_query_without_projection_asks_before_sql_generation(tmp_path):
    controller, request, provider, backend = setup(tmp_path, question='Show orders where order status is delivered', answers=())
    result = controller.run(request, execute=True)
    assert result.status == 'NEEDS_CLARIFICATION' and result.decision_stage == 'EEVA'
    assert result.clarification.projections_required and result.clarification.selectable_columns
    assert not provider.calls and not backend.calls


def test_mixed_backend_cannot_validate_on_one_environment_and_execute_on_another(tmp_path):
    controller, _, _, backend = setup(tmp_path)
    with pytest.raises(ValueError):
        QueryController(sources=controller.sources, provider=controller.provider, settings=SETTINGS, trace_root=tmp_path,
            environment=Environment(controller.sources.adapter), backend=backend)


def test_missing_relationship_evidence_stops_before_join_sql_and_execution(tmp_path):
    from src.contracts.evidence import EvidenceType
    controller, request, provider, backend = setup(tmp_path, answers=(), question='How many orders are there for each customer?')
    original = controller.sources.retrieve
    def without_relationships(analysis, repository):
        return original(analysis, tuple(x for x in repository if x.type != EvidenceType.RELATIONSHIP))
    controller.sources.retrieve = without_relationships
    result = controller.run(request, execute=True)
    assert result.decision_stage == 'EEVA' and result.eeva_decision.value != 'GENERATE'
    assert not provider.calls and not backend.calls


def test_live_catalog_auth_failure_has_safe_error_and_operation(tmp_path):
    import psycopg
    controller, request, provider, backend = setup(tmp_path, answers=())
    def fail(): raise psycopg.errors.InvalidPassword('password=private-secret')
    controller.sources.adapter.get_schema_snapshot = fail
    result = controller.run(request, execute=True)
    assert result.status == 'FAILED' and result.reason_codes == ('DB_AUTHENTICATION_FAILED',)
    assert result.diagnostic.operation == 'LIVE_CATALOG' and result.diagnostic.sqlstate == '28P01'
    assert provider.calls == [] and backend.calls == []
    assert (tmp_path/result.trace_id/'error.json').exists()
    assert 'private-secret' not in ''.join(p.read_text() for p in (tmp_path/result.trace_id).glob('*.json'))


def test_evidence_only_success_never_generates_sql_or_uses_intent_model(tmp_path):
    controller, request, provider, backend = setup(tmp_path, answers=())
    class ForbiddenModel:
        model = 'forbidden-fixture-model'
        def complete(self, *args): raise AssertionError('Evidence check called the model')
    controller.intent_model = ForbiddenModel()
    result = controller.run(request, evidence_only=True)
    assert result.status == 'EVIDENCE_READY' and result.decision_stage == 'EEVA'
    assert result.eeva_decision.value == 'GENERATE' and result.correction is None
    assert not provider.calls and not backend.calls and result.sql_model_calls == 0
    assert not (tmp_path/result.trace_id/'initial_candidate.json').exists()


def test_evidence_only_and_execution_cannot_be_combined(tmp_path):
    controller, request, provider, backend = setup(tmp_path, answers=())
    result = controller.run(request, evidence_only=True, execute=True)
    assert result.reason_codes == ('INVALID_REQUEST_FLAGS',) and not provider.calls and not backend.calls


def test_cli_fresh_password_check_ignores_environment_dsn_without_leaking_secrets(tmp_path, monkeypatch, capsys):
    import sys
    from types import SimpleNamespace
    from scripts import month4_query as cli
    from src.data.adapters.olist import OlistAdapter
    from src.text_to_sql.ollama import OllamaSQLProvider
    from src.query_intelligence.ollama import OllamaInterpreter
    seen = {}; catalog = flow.CatalogAdapter().catalog
    monkeypatch.setenv('DRIFTSQL_TEST_DSN', 'private-stale-dsn')
    monkeypatch.setattr(sys, 'stdin', SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(sys, 'argv', ['month4_query.py', '--question', 'How many orders are recorded?',
        '--check-only', '--prompt-password', '--output-root', str(tmp_path)])
    def password(prompt): seen['prompted'] = True; return 'private-fresh-password'
    monkeypatch.setattr(cli, 'getpass', password)
    def snapshot(self): seen['dsn'] = self._dsn; return catalog
    monkeypatch.setattr(OlistAdapter, 'get_schema_snapshot', snapshot)
    monkeypatch.setattr(OlistAdapter, 'can_select', lambda *args: True)
    def forbidden(*args): raise AssertionError('Unexpected model access')
    monkeypatch.setattr(OllamaSQLProvider, 'complete', forbidden)
    monkeypatch.setattr(OllamaInterpreter, 'from_config', forbidden)
    assert cli.main() == 0
    assert seen['prompted'] and 'private-fresh-password' in seen['dsn'] and 'private-stale-dsn' not in seen['dsn']
    output = capsys.readouterr().out
    assert 'EVIDENCE_READY' in output and 'private password prompt' in output
    assert 'private-fresh-password' not in output and 'private-stale-dsn' not in output
    serialized = ''.join(p.read_text() for p in tmp_path.glob('*/*.json'))
    assert 'private-fresh-password' not in serialized and 'private-stale-dsn' not in serialized


def test_cli_evidence_check_can_use_private_environment_dsn_without_a_password_prompt(tmp_path, monkeypatch, capsys):
    import sys
    from scripts import month4_query as cli
    from src.data.adapters.olist import OlistAdapter
    catalog = flow.CatalogAdapter().catalog
    monkeypatch.setenv('DRIFTSQL_TEST_DSN', 'private-test-dsn')
    monkeypatch.setattr(sys, 'argv', ['month4_query.py', '--question', 'How many orders are recorded?',
        '--check-only', '--output-root', str(tmp_path)])
    def forbidden(prompt): raise AssertionError('Unexpected password prompt')
    monkeypatch.setattr(cli, 'getpass', forbidden)
    monkeypatch.setattr(OlistAdapter, 'get_schema_snapshot', lambda self: catalog)
    monkeypatch.setattr(OlistAdapter, 'can_select', lambda *args: True)
    assert cli.main() == 0
    output = capsys.readouterr().out
    assert 'DRIFTSQL_TEST_DSN environment variable' in output and 'private-test-dsn' not in output
