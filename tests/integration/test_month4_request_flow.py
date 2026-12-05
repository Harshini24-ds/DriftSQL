"""Recovery and hybrid-QIM integration. All model/DB I/O are labelled fixtures."""
import json
from pathlib import Path
from scripts import month3_demo as flow
from src.contracts.evidence import EvidenceType
from src.orchestration import QueryController
from src.orchestration.sources import ApprovedOlistSources
from src.query_intelligence.models import AccessContext, QueryRequest
from src.text_to_sql import GenerationSettings, ModelCompletion

ROOT = Path(__file__).resolve().parents[2]


class Provider:
    def __init__(self, sql): self.sql, self.calls = sql, 0
    def complete(self, prompt, schema, settings):
        self.calls += 1
        return ModelCompletion(content=json.dumps(dict(sql=self.sql, selected_tables=[], selected_columns=[], assumptions=[])),
            model=settings.model, model_revision=settings.model_revision, prompt_tokens=1, output_tokens=1, elapsed_ms=0)


class MissingMetadataSource(ApprovedOlistSources):
    def __init__(self, adapter, root, *, always=False):
        super().__init__(adapter, root)
        self.attempts, self.always = 0, always
    def retrieve(self, analysis, repository):
        self.attempts += 1
        if self.always or self.attempts == 1:
            repository = tuple(item for item in repository if item.type != EvidenceType.METADATA)
        return super().retrieve(analysis, repository)


def setup(tmp_path, *, always=False, question='What is the average order-item price?', sql=None, sources_type=MissingMetadataSource):
    sources = sources_type(flow.CatalogAdapter(), ROOT, **({'always': always} if sources_type == MissingMetadataSource else {}))
    provider = Provider(sql or 'SELECT AVG(price) FROM olist_raw.order_items')
    controller = QueryController(sources=sources, provider=provider,
        settings=GenerationSettings(model='fixture', model_revision='fixed'), trace_root=tmp_path)
    request = QueryRequest(database_id='olist_primary', question=question,
        access_context=AccessContext(principal_id='fixture-user', database_role='driftsql_olist_reader'))
    return controller, request, provider


def test_missing_retrieval_recovers_through_real_eeva_before_sql_generation(tmp_path):
    controller, request, provider = setup(tmp_path)
    result = controller.run(request)
    assert result.status == 'SQL_READY' and result.clarification_cycles == 1 and provider.calls == 1
    trace = tmp_path/result.trace_id
    assert json.loads((trace/'eeva_0.json').read_text())['decision'] == 'CLARIFY'
    assert json.loads((trace/'eeva_1.json').read_text())['decision'] == 'GENERATE'
    events = [json.loads(line) for line in (trace/'events.jsonl').read_text().splitlines()]
    approve = next(i for i, e in enumerate(events) if e['stage'] == 'EEVA' and e['outcome'] == 'GENERATE')
    model = next(i for i, e in enumerate(events) if e['stage'] == 'SQL_MODEL')
    assert approve < model


def test_unchanged_recovery_exhausts_without_calling_sql_model(tmp_path):
    controller, request, provider = setup(tmp_path, always=True)
    result = controller.run(request)
    assert result.status == 'REJECTED' and provider.calls == 0
    assert 'RECOVERY_EXHAUSTED' in result.reason_codes and result.clarification_cycles <= 2
    assert controller.sources.attempts <= 3


def test_automatic_recovery_can_be_disabled_for_initial_decision_inspection(tmp_path):
    controller, request, provider = setup(tmp_path)
    result = controller.run(request, auto_recover=False)
    assert result.status == 'NEEDS_CLARIFICATION' and result.clarification_cycles == 0 and provider.calls == 0


def test_unresolved_intent_is_not_sent_to_sql_generation(tmp_path):
    controller, request, provider = setup(tmp_path, question='Count orders from Sao Paulo', sources_type=ApprovedOlistSources)
    result = controller.run(request)
    assert result.decision.value != 'GENERATE' and provider.calls == 0


def test_hybrid_qim_and_intermediate_route_obligations_reach_same_sql_validator(tmp_path):
    sql = ('SELECT c.customer_id,COUNT(oi.order_id) FROM olist_raw.order_items oi '
        'JOIN olist_raw.orders o ON oi.order_id=o.order_id '
        'JOIN olist_raw.customers c ON o.customer_id=c.customer_id GROUP BY c.customer_id')
    controller, request, provider = setup(tmp_path, question='Count order items for each customer',
        sql=sql, sources_type=ApprovedOlistSources)
    class IntentModel:
        model = 'fixture-intent-model'
        def complete(self, messages, schema):
            return json.dumps(dict(operation='aggregate', entities=['olist_raw.order_items', 'olist_raw.customers'],
                measures=['count'], aggregation='count', dimensions=['olist_raw.customers.customer_id'],
                filters=[], temporal_conditions=[], unresolved_terms=[])), 'fixture-digest'
    controller.intent_model = IntentModel()
    result = controller.run(request)
    assert result.status == 'SQL_READY', result.model_dump_json()
    assert result.join_plan.ready and len(result.join_plan.edges) == 2
    assert provider.calls == 1
    required = {o.target for o in result.analysis.required_evidence_obligations if o.evidence_type == EvidenceType.PERMISSION}
    assert {'olist_raw.orders', 'olist_raw.orders.order_id', 'olist_raw.orders.customer_id'} <= required


def test_association_with_unrepresented_qualifier_cannot_be_overridden_by_a_confident_model(tmp_path):
    controller, request, provider = setup(tmp_path, question='How many order items are associated with each customer in SP?',
        sources_type=ApprovedOlistSources)
    class IntentModel:
        model = 'fixture-intent-model'
        def complete(self, messages, schema):
            return json.dumps(dict(operation='aggregate', entities=['olist_raw.order_items', 'olist_raw.customers'],
                measures=['count'], aggregation='count', dimensions=['olist_raw.customers.customer_id'],
                filters=[], temporal_conditions=[], unresolved_terms=[])), 'fixture-digest'
    controller.intent_model = IntentModel()
    result = controller.run(request)
    assert result.status == 'NEEDS_CLARIFICATION' and provider.calls == 0
    assert result.analysis.intent.unresolved_terms


def test_unique_multihop_association_uses_the_real_controller_and_expanded_evidence(tmp_path):
    sql=('SELECT c.customer_id,COUNT(oi.order_id) FROM olist_raw.order_items oi '
        'JOIN olist_raw.orders o ON oi.order_id=o.order_id JOIN olist_raw.customers c '
        'ON o.customer_id=c.customer_id GROUP BY c.customer_id')
    controller,request,provider=setup(tmp_path,question='How many order items are associated with each customer?',
        sources_type=ApprovedOlistSources,sql=sql)
    result=controller.run(request)
    assert result.status=='SQL_READY' and result.join_plan.ready and len(result.join_plan.edges)==2
    assert provider.calls==1 and result.eeva_decision.value=='GENERATE'
    assert any(o.target=='olist_raw.orders.order_id' and o.evidence_type.value=='SCHEMA'
        for o in result.analysis.required_evidence_obligations)


def test_expired_automated_recovery_is_discarded_before_sql_generation(tmp_path, monkeypatch):
    import importlib
    module = importlib.import_module('src.orchestration.controller')
    controller, request, provider = setup(tmp_path)
    # Monotonic fixture clock: no real delay or database/model I/O.
    times = iter([0, 0, 10, 10])
    monkeypatch.setattr(module, 'perf_counter', lambda: next(times))
    result = controller.run(request)
    assert result.status == 'REJECTED' and provider.calls == 0
    events = (tmp_path/result.trace_id/'events.jsonl').read_text()
    assert 'TIME_LIMIT_EXCEEDED' in events and 'RECOVERY_EXHAUSTED' in result.reason_codes


def test_single_table_count_works_with_only_the_required_table_evidence(tmp_path):
    controller, request, provider = setup(tmp_path, question='How many orders are recorded?',
        sql='SELECT COUNT(*) AS order_count FROM olist_raw.orders', sources_type=ApprovedOlistSources)
    result = controller.run(request)
    assert result.status == 'SQL_READY' and result.eeva_decision.value == 'GENERATE'
    assert provider.calls == 1 and result.correction.attempts == ()
    assert result.correction.validation.structural_passed
    bundle = json.loads((tmp_path/result.trace_id/'bundle.json').read_text())
    schema = [item for item in json.loads(bundle['snapshot_json'])['evidence_items'] if item['type'] == 'SCHEMA']
    assert len(schema) == 1 and schema[0]['value']['kind'] == 'table'
