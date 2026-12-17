"""Provider-fixture tests for generation boundaries, not live model accuracy."""
import json

import pytest
from pydantic import ValidationError

from scripts import month3_demo as flow
from src.contracts.generation import GenerationBoundaryError, make_baseline_bundle, prepare_initial_snapshot, require_validated_bundle
from src.join_reasoning import JoinStatus, plan_joins
from src.query_intelligence.join_requirements import expand_join_requirements
from src.text_to_sql.gateway import generate_sql, generation_context
from src.text_to_sql.models import GenerationSettings, ModelCompletion


@pytest.fixture
def request_parts():
    repo = flow.current_repository()
    adapter = flow.CatalogAdapter()
    analysis = expand_join_requirements(flow.make_analysis('What is the average order-item price?', repo), adapter.catalog)
    _, snapshot, context = flow.retrieve_snapshot(analysis, adapter, repo)
    session = flow.start_clarification(analysis, snapshot, context, timeout_seconds=3)
    bundle = require_validated_bundle(session.analysis, session.result)
    return analysis, bundle, plan_joins(analysis.intent, bundle)


SETTINGS = GenerationSettings(model='fixture-provider', model_revision='fixture-version')
VALID = dict(sql='SELECT AVG(price) FROM olist_raw.order_items;', selected_tables=['olist_raw.order_items'],
             selected_columns=['olist_raw.order_items.price'], assumptions=[])


@pytest.mark.parametrize('budget', [512,1024])
def test_generation_budget_must_leave_prompt_space(budget):
    with pytest.raises(ValueError, match='leave room'):
        GenerationSettings(model='fixture-provider',model_revision='fixture-version',
                           max_output_tokens=budget,context_tokens=512)


class Provider:
    def __init__(self, value=None, **identity):
        self.value = VALID if value is None else value
        self.identity = identity
        self.calls = []

    def complete(self, prompt, schema, settings):
        self.calls.append((prompt, schema, settings))
        content = self.value if isinstance(self.value, str) else json.dumps(self.value)
        return ModelCompletion(content=content, model=self.identity.get('model', settings.model),
            model_revision=self.identity.get('revision', settings.model_revision), prompt_tokens=100,
            output_tokens=30, elapsed_ms=1)


def test_candidate_is_recorded_with_bound_identity_and_pending_validation(request_parts):
    analysis, bundle, plan = request_parts
    provider = Provider()
    candidate = generate_sql('What is the average order-item price?', analysis.intent, bundle, plan,
                             provider=provider, settings=SETTINGS)
    assert len(provider.calls) == 1
    assert candidate.sql == VALID['sql'] and candidate.validation_status == 'PENDING'
    assert candidate.bundle_id == bundle.bundle_id and candidate.join_plan_id == plan.plan_id
    assert candidate.model_revision == SETTINGS.model_revision
    assert len(candidate.prompt_sha256) == len(candidate.context_sha256) == 64
    assert 'numeric(14,2)' in provider.calls[0][0]
    assert json.loads(candidate.settings_json)['seed'] == 42


@pytest.mark.parametrize('change', [dict(status=JoinStatus.NO_PATH), dict(status=JoinStatus.AMBIGUOUS),
    dict(bundle_id='other'), dict(snapshot_id='other'), dict(intent_sha256='other')])
def test_invalid_plan_never_calls_provider(request_parts, change):
    analysis, bundle, plan = request_parts
    provider = Provider()
    with pytest.raises(GenerationBoundaryError):
        generate_sql('question', analysis.intent, bundle, plan.model_copy(update=change), provider=provider, settings=SETTINGS)
    assert provider.calls == []


def test_changed_intent_is_not_reused_with_old_plan(request_parts):
    analysis, bundle, plan = request_parts
    provider = Provider()
    with pytest.raises(GenerationBoundaryError):
        generate_sql('question', analysis.intent.model_copy(update={'aggregation':'sum'}), bundle, plan,
                     provider=provider, settings=SETTINGS)
    assert not provider.calls


def test_unsupported_intent_never_calls_model(request_parts):
    analysis, bundle, plan = request_parts
    provider = Provider()
    with pytest.raises(GenerationBoundaryError, match='Unsupported'):
        generate_sql('Delete orders', analysis.intent.model_copy(update={'operation':'delete'}), bundle, plan,
                     provider=provider, settings=SETTINGS)
    assert not provider.calls


@pytest.mark.parametrize('answer', ['not json', {**VALID,'extra':'forbidden'}, {**VALID,'sql':''},
    {**VALID,'selected_tables':['secret.table']}, {**VALID,'selected_columns':['olist_raw.order_items.secret']}])
def test_bad_provider_output_stops_without_retry(request_parts, answer):
    analysis, bundle, plan = request_parts
    provider = Provider(answer)
    with pytest.raises((ValueError, ValidationError)):
        generate_sql('question', analysis.intent, bundle, plan, provider=provider, settings=SETTINGS)
    assert len(provider.calls) == 1


@pytest.mark.parametrize('identity', [dict(model='another-model'), dict(revision='another-version')])
def test_unfrozen_model_identity_is_rejected(request_parts, identity):
    analysis, bundle, plan = request_parts
    with pytest.raises(GenerationBoundaryError, match='Model identity'):
        generate_sql('question', analysis.intent, bundle, plan, provider=Provider(**identity), settings=SETTINGS)


def test_generation_does_not_claim_sql_safety_or_execute_candidate(request_parts):
    analysis, bundle, plan = request_parts
    provider = Provider({**VALID,'sql':'DELETE FROM olist_raw.order_items;'})
    candidate = generate_sql('question', analysis.intent, bundle, plan, provider=provider, settings=SETTINGS)
    assert candidate.validation_status == 'PENDING'
    # No execution API exists in this gateway. Stage 2 must reject this SQL.
    assert candidate.sql.startswith('DELETE')


def test_b5_context_preserves_stale_evidence_without_source_gate(request_parts):
    analysis, bundle, _ = request_parts
    snapshot = bundle.evidence_snapshot()
    stale = snapshot.evidence_items[0].model_copy(update={'source_version':'controlled-old-source'})
    snapshot = snapshot.model_copy(update={'evidence_items': (stale,*snapshot.evidence_items[1:])})
    prepared = prepare_initial_snapshot(analysis, snapshot, can_read_evidence=lambda _: True, access_policy_version='test')
    baseline = make_baseline_bundle(analysis, prepared)
    context, _, _ = generation_context('question', analysis.intent, baseline, plan_joins(analysis.intent, baseline))
    assert context['evidence'][0]['source_version'] == 'controlled-old-source'


def test_compact_prompt_keeps_every_record_value_and_source_version(request_parts):
    analysis, bundle, plan = request_parts
    context, _, _ = generation_context('question', analysis.intent, bundle, plan)
    original = bundle.evidence_snapshot().evidence_items
    assert {item['evidence_id'] for item in context['evidence']} == {item.evidence_id for item in original}
    by_id = {item['evidence_id']:item for item in context['evidence']}
    for item in original:
        assert by_id[item.evidence_id]['value'] == item.value
        assert by_id[item.evidence_id]['source_version'] == item.source_version
        assert by_id[item.evidence_id]['authority_level'] == item.authority_level
    assert all('content_hash' not in item for item in context['evidence'])
    assert all(item.content_hash for item in original)


def test_generator_never_loads_extra_catalog(request_parts, monkeypatch):
    analysis, bundle, plan = request_parts
    def unexpected(*args, **kwargs):
        raise AssertionError('Generator fetched evidence outside its bundle')
    monkeypatch.setattr('src.evidence.schema.load_schema_snapshot', unexpected)
    generate_sql('question', analysis.intent, bundle, plan, provider=Provider(), settings=SETTINGS)


def count_parts(question):
    repository = flow.current_repository()
    adapter = flow.CatalogAdapter()
    analysis = expand_join_requirements(flow.make_analysis(question, repository), adapter.catalog)
    _, snapshot, context = flow.retrieve_snapshot(analysis, adapter, repository)
    session = flow.start_clarification(analysis, snapshot, context, timeout_seconds=3)
    bundle = require_validated_bundle(session.analysis, session.result)
    return session.analysis, bundle, plan_joins(session.analysis.intent, bundle)


@pytest.mark.parametrize('question', ['How many orders are recorded?',
    'How many customer records are in the dataset?', 'How many geolocation records are stored?'])
def test_table_only_record_counts_supply_no_guessed_columns(question):
    from src.sql_validation import validate_candidate
    analysis, bundle, plan = count_parts(question)
    context, _, fields = generation_context(question, analysis.intent, bundle, plan)
    assert fields == set() and all(not columns for columns in context['supplied_columns'].values())
    assert context['record_count']['required_expression'] == 'COUNT(*)'
    assert 'CREATE TABLE' not in context['schema_ddl']
    table = analysis.intent.entities[0]
    provider = Provider(dict(sql=f'SELECT COUNT(*) FROM {table}', selected_tables=[table], selected_columns=[], assumptions=[]))
    candidate = generate_sql(question, analysis.intent, bundle, plan, provider=provider, settings=SETTINGS)
    assert provider.calls[0][1]['properties']['selected_columns']['maxItems'] == 0
    assert candidate.prompt_version == 'sql-generation-v4'
    assert validate_candidate(candidate, analysis.intent, bundle, plan).structural_passed


def test_unlisted_count_column_remains_rejected_by_the_unchanged_validator():
    from src.sql_validation import validate_candidate
    analysis, bundle, plan = count_parts('How many orders are recorded?')
    candidate = generate_sql('How many orders are recorded?', analysis.intent, bundle, plan,
        provider=Provider(dict(sql='SELECT COUNT(o.order_id) FROM olist_raw.orders o',
            selected_tables=['olist_raw.orders'], selected_columns=[], assumptions=[])), settings=SETTINGS)
    result = validate_candidate(candidate, analysis.intent, bundle, plan)
    assert result.status == 'FAIL' and any(d.code.value == 'COLUMN_NOT_FOUND' for d in result.diagnostics)
    assert not result.live_checks_performed


def test_count_repair_gets_explicit_record_semantics_and_the_same_empty_column_list():
    from src.sql_validation import validate_candidate
    from src.text_to_sql.gateway import repair_sql
    analysis, bundle, plan = count_parts('How many orders are recorded?')
    wrong = Provider(dict(sql='SELECT COUNT(order_id) FROM olist_raw.orders',
        selected_tables=['olist_raw.orders'], selected_columns=[], assumptions=[]))
    candidate = generate_sql('How many orders are recorded?', analysis.intent, bundle, plan, provider=wrong, settings=SETTINGS)
    validation = validate_candidate(candidate, analysis.intent, bundle, plan)
    provider = Provider(dict(sql='SELECT COUNT(*) FROM olist_raw.orders',
        selected_tables=['olist_raw.orders'], selected_columns=[], assumptions=[]))
    repaired = repair_sql('How many orders are recorded?', analysis.intent, bundle, plan, candidate, validation,
        provider=provider, settings=SETTINGS)
    assert '"required_expression":"COUNT(*)"' in provider.calls[0][0]
    assert 'COLUMN_NOT_FOUND' in provider.calls[0][0]
    assert repaired.bundle_id == candidate.bundle_id and repaired.prompt_version == 'sql-repair-v3'
    assert validate_candidate(repaired, analysis.intent, bundle, plan).structural_passed


def test_joined_counts_do_not_receive_a_blanket_count_star_instruction_in_context():
    analysis, bundle, plan = count_parts('How many orders are there for each customer?')
    context, _, _ = generation_context('question', analysis.intent, bundle, plan)
    assert plan.edges and context['record_count']['required_expression'] is None


@pytest.mark.parametrize('question', ['How many orders are recorded?',
    'How many orders are there for each customer?'])
def test_b5_and_b6_share_record_count_semantics_without_filtering_baseline_columns(question):
    analysis, bundle, plan = count_parts(question)
    snapshot = bundle.evidence_snapshot()
    prepared = prepare_initial_snapshot(analysis, snapshot, can_read_evidence=lambda _: True, access_policy_version='fixture')
    baseline = make_baseline_bundle(analysis, prepared)
    baseline_context, _, _ = generation_context('question', analysis.intent, baseline, plan_joins(analysis.intent, baseline))
    treatment_context, _, _ = generation_context('question', analysis.intent, bundle, plan)
    assert baseline_context['record_count'] == treatment_context['record_count']
    assert baseline_context['supplied_columns'] == treatment_context['supplied_columns']


def test_joined_count_hint_uses_supplied_keys_without_inventing_an_order_id():
    analysis, bundle, plan = count_parts('How many orders are there for each customer?')
    context, _, fields = generation_context('question', analysis.intent, bundle, plan)
    count = context['record_count']
    assert count['inner_join_expression'] == 'COUNT(*)'
    assert count['supplied_counted_entity_columns'] == ['olist_raw.orders.customer_id']
    assert 'olist_raw.orders.order_id' not in fields
    assert 'outer joins' in count['inner_join_expression_requires']
    provider = Provider(dict(sql='SELECT c.customer_id,COUNT(*) FROM olist_raw.orders o '
        'JOIN olist_raw.customers c ON o.customer_id=c.customer_id GROUP BY c.customer_id',
        selected_tables=[], selected_columns=[], assumptions=[]))
    candidate = generate_sql('question', analysis.intent, bundle, plan, provider=provider, settings=SETTINGS)
    assert candidate.prompt_version == 'sql-join-count-generation-v2'
    from src.sql_validation import validate_candidate
    assert validate_candidate(candidate, analysis.intent, bundle, plan).structural_passed


def test_parent_count_with_child_fanout_gets_no_count_star_hint():
    analysis, bundle, _ = count_parts('How many orders are there for each customer?')
    intent = analysis.intent.model_copy(update={'entities': tuple(reversed(analysis.intent.entities))})
    analysis = analysis.model_copy(update={'intent': intent})
    prepared = prepare_initial_snapshot(analysis, bundle.evidence_snapshot(),
        can_read_evidence=lambda _: True, access_policy_version='fixture')
    baseline = make_baseline_bundle(analysis, prepared)
    context, _, _ = generation_context('question', intent, baseline, plan_joins(intent, baseline))
    assert context['record_count']['inner_join_expression'] is None
