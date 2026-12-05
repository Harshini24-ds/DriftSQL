"""Explicit output selection is intent, never an authority or access assertion."""
import json
from hashlib import sha256
import pytest
from src.evidence.schema import load_schema_snapshot
from src.query_intelligence.models import QueryIntent
from src.query_intelligence.obligations import build_required_evidence_obligations
from src.query_intelligence.projections import bind_row_projections, normalize_projection_selection, PROJECTION_REQUIRED
from src.orchestration.models import ClarificationAnswer


def intent(**updates):
    return QueryIntent(request_id='row-contract', database_id='olist_primary', operation='select',
        entities=('olist_raw.orders',), **updates)


def test_empty_projection_extension_preserves_legacy_serialization_and_intent_hash():
    old = dict(request_id='legacy', database_id='olist_primary', operation='aggregate',
        entities=['olist_raw.orders'], measures=['count'], aggregation='count', dimensions=[], filters=[], unresolved_terms=[])
    loaded = QueryIntent.model_validate(old)
    assert loaded.projections == () and loaded.model_dump(mode='json') == old
    canonical = lambda data: json.dumps(data, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    assert sha256(canonical(loaded.model_dump(mode='json')).encode()).hexdigest() == sha256(canonical(old).encode()).hexdigest()


def test_explicit_projection_requires_schema_and_role_evidence_for_every_column():
    value = intent(projections=('olist_raw.orders.order_id', 'olist_raw.orders.order_status'))
    obligations = build_required_evidence_obligations(value)
    for field in value.projections:
        kinds = {o.evidence_type.value for o in obligations if o.target == field}
        assert {'SCHEMA', 'PERMISSION'} <= kinds
    assert all(o.request_id == value.request_id for o in obligations)


def test_column_choice_canonicalizes_unique_short_names_without_clearing_other_ambiguity():
    value = intent(unresolved_terms=('other_ambiguity', PROJECTION_REQUIRED))
    bound = bind_row_projections(value, ['order_id', 'orders.order_status'], load_schema_snapshot())
    assert bound.projections == ('olist_raw.orders.order_id', 'olist_raw.orders.order_status')
    assert bound.unresolved_terms == ('other_ambiguity',)
    assert QueryIntent.model_validate_json(bound.model_dump_json()) == bound


def test_missing_output_selection_remains_an_explicit_intent_question():
    assert PROJECTION_REQUIRED in bind_row_projections(intent(), None, load_schema_snapshot()).unresolved_terms


@pytest.mark.parametrize('columns', [['*'], ['orders.*'], ['missing'], ['customer_city'],
    ['olist_raw.customers.customer_city'], ['order_id', 'olist_raw.orders.order_id']])
def test_wildcards_unknown_outside_scope_and_duplicate_columns_are_rejected(columns):
    with pytest.raises(ValueError): bind_row_projections(intent(), columns, load_schema_snapshot())


def test_short_column_names_must_be_unique_across_requested_entities():
    with pytest.raises(ValueError):
        normalize_projection_selection(['customer_id'], load_schema_snapshot(),
            entities=('olist_raw.orders', 'olist_raw.customers'))


def test_aggregate_contract_does_not_accept_row_projection_fields():
    with pytest.raises(ValueError): QueryIntent(request_id='x', database_id='olist_primary', operation='aggregate',
        projections=('olist_raw.orders.order_id',))


@pytest.mark.parametrize('field', ['database_role', 'permission_decisions', 'snapshot', 'sources', 'completed_cycles', 'analysis_expander'])
def test_client_clarification_answer_cannot_submit_trust_or_reset_fields(field):
    with pytest.raises(ValueError): ClarificationAnswer.model_validate({'revised_question': 'Show orders', field: 'injected'})


def test_empty_clarification_answer_is_not_an_accepted_cycle():
    with pytest.raises(ValueError): ClarificationAnswer()
