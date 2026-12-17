"""Independent graph examples for Month 4 planning; not benchmark metrics."""
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from src.contracts.evidence import EvidenceItem, EvidenceSnapshot, EvidenceType
from src.contracts.generation import GenerationBoundaryError, make_baseline_bundle, prepare_initial_snapshot
from src.join_reasoning import JoinStatus, plan_joins
from src.query_intelligence.models import AccessContext, QueryIntent
from src.query_intelligence.pipeline import analyze_query_intent


def relationship(left, right, *, key='id', parent_key='id', authority=90, kind='STRICT_VERIFIED', evidence_id=None):
    value = dict(child_table=left, parent_table=right, child_columns=[key], parent_columns=[parent_key],
                 relationship_type=kind)
    return EvidenceItem(
        evidence_id=evidence_id or f'{left}-{right}', database_id='olist_primary', type=EvidenceType.RELATIONSHIP,
        key=f'{left}:{key}->{right}:{parent_key}', value=value, source='graph-fixture', source_version='graph-v1',
        retrieved_at=datetime(2026, 12, 3, tzinfo=timezone.utc), authority_level=authority,
        access_label='internal', scope='s', provenance_id='fixture-prov', content_hash='fixture-hash')


def inputs(tables, records=()):
    intent = QueryIntent(request_id='join-test', database_id='olist_primary', operation='aggregate',
                         entities=tuple('s.' + t for t in tables), measures=('count',), aggregation='count')
    analysis = analyze_query_intent(intent, access_context=AccessContext(
        principal_id='test-user', database_role='driftsql_olist_reader'))
    snapshot = EvidenceSnapshot(snapshot_id='graph-snapshot', request_id=intent.request_id,
        database_id=intent.database_id, evidence_items=tuple(records), schema_hash='graph-schema',
        freshness_policy_version='graph-policy', created_at=datetime(2026, 12, 3, tzinfo=timezone.utc))
    prepared = prepare_initial_snapshot(analysis, snapshot, can_read_evidence=lambda _: True,
                                         access_policy_version='fixture-access-v1')
    return intent, make_baseline_bundle(analysis, prepared)


def test_single_table_needs_no_relationship():
    intent, bundle = inputs(['orders'])
    plan = plan_joins(intent, bundle)
    assert plan.status == JoinStatus.READY
    assert plan.tables == ('s.orders',) and plan.edges == ()


def test_direct_fk_preserves_direction_key_and_provenance():
    edge = relationship('orders', 'customers', key='customer_id', parent_key='customer_id')
    intent, bundle = inputs(['customers', 'orders'], [edge])
    plan = plan_joins(intent, bundle)
    assert plan.ready and len(plan.edges) == 1
    assert plan.edges[0].column_pairs == (('s.orders.customer_id', 's.customers.customer_id'),)
    assert plan.edges[0].references[0].source_version == 'graph-v1'
    assert edge.evidence_id in plan.explanation
    assert plan.bundle_id == bundle.bundle_id


def test_multihop_uses_only_supplied_intermediate_edges():
    intent, bundle = inputs(['items', 'customers'], [relationship('items', 'orders'), relationship('orders', 'customers')])
    plan = plan_joins(intent, bundle)
    assert plan.ready and len(plan.edges) == 2
    assert plan.tables == ('s.customers', 's.items', 's.orders')


def test_three_requested_tables_form_one_tree_without_pairwise_edges():
    intent, bundle = inputs(['a', 'b', 'c'], [relationship('a', 'b'), relationship('b', 'c')])
    plan = plan_joins(intent, bundle)
    assert plan.ready and len(plan.edges) == 2


def test_undirected_traversal_retains_original_fk_orientation():
    intent, bundle = inputs(['c', 'a'], [relationship('a', 'b'), relationship('b', 'c')])
    plan = plan_joins(intent, bundle)
    assert {(e.child_table, e.parent_table) for e in plan.edges} == {('s.a', 's.b'), ('s.b', 's.c')}


def test_composite_keys_stay_paired_and_equivalent_duplicates_are_merged():
    one = relationship('a', 'b', evidence_id='first')
    one = one.model_copy(update={'value': {**one.value, 'child_columns': ['tenant_id', 'account_id'],
                                                       'parent_columns': ['tenant', 'account']}})
    two = one.model_copy(update={'evidence_id': 'second', 'source': 'another-source',
                                  'value': {**one.value, 'child_columns': ['account_id', 'tenant_id'],
                                                       'parent_columns': ['account', 'tenant']}})
    intent, bundle = inputs(['a', 'b'], [two, one])
    plan = plan_joins(intent, bundle)
    assert plan.ready and len(plan.edges) == 1
    assert plan.edges[0].column_pairs == (('s.a.account_id', 's.b.account'), ('s.a.tenant_id', 's.b.tenant'))
    assert {ref.evidence_id for ref in plan.edges[0].references} == {'first', 'second'}


def test_equal_best_paths_are_ambiguous():
    records = [relationship('a', 'b'), relationship('b', 'd'), relationship('a', 'c'), relationship('c', 'd')]
    intent, bundle = inputs(['a', 'd'], records)
    plan = plan_joins(intent, bundle)
    assert plan.status == JoinStatus.AMBIGUOUS
    assert len(plan.alternatives) == 2 and plan.edges == ()


def test_authority_metadata_ranks_equal_length_paths_without_an_authority_gate():
    records = [relationship('a', 'b', authority=-10), relationship('b', 'd', authority=-10),
               relationship('a', 'c', authority=0), relationship('c', 'd', authority=0)]
    intent, bundle = inputs(['a', 'd'], records)
    plan = plan_joins(intent, bundle)
    assert plan.ready
    assert plan.tables == ('s.a', 's.c', 's.d')


def test_minimum_edge_count_precedes_authority_tiebreak():
    records = [relationship('a', 'd', authority=1), relationship('a', 'b'), relationship('b', 'd')]
    intent, bundle = inputs(['a', 'd'], records)
    plan = plan_joins(intent, bundle)
    assert plan.ready and len(plan.edges) == 1
    assert plan.edges[0].authority_rank == 1


def test_identical_key_names_never_create_an_invented_join():
    intent, bundle = inputs(['a', 'd'], [relationship('a', 'b'), relationship('c', 'd')])
    assert plan_joins(intent, bundle).status == JoinStatus.NO_PATH


def test_lookup_does_not_become_a_strict_fk_automatically():
    intent, bundle = inputs(['a', 'b'], [relationship('a', 'b', kind='NON_STRICT_LOOKUP')])
    plan = plan_joins(intent, bundle)
    assert plan.status == JoinStatus.LOOKUP_REQUIRES_STRATEGY and not plan.ready


def test_strict_route_can_be_used_without_a_non_strict_shortcut():
    records = [relationship('a', 'b'), relationship('b', 'c'),
               relationship('a', 'c', kind='NON_STRICT_LOOKUP')]
    intent, bundle = inputs(['a', 'c'], records)
    assert len(plan_joins(intent, bundle).edges) == 2


@pytest.mark.parametrize('change', [
    {'child_columns': []}, {'parent_columns': ['one', 'two']}, {'child_columns': ['id; DROP TABLE a']},
    {'parent_table': 'b; DELETE FROM a'}, {'relationship_type': 'GUESS'}, {'child_table': 'b'},
    {'parent_columns': 'id'}, {'child_columns': ['id', 'id'], 'parent_columns': ['a', 'b']},
])
def test_malformed_relationship_stops_planning(change):
    record = relationship('a', 'b')
    record = record.model_copy(update={'value': {**record.value, **change}})
    intent, bundle = inputs(['a', 'b'], [record])
    assert plan_joins(intent, bundle).status == JoinStatus.INVALID_RELATIONSHIP


def test_search_budget_does_not_select_an_unproven_first_candidate():
    records = [relationship('a', 'b'), relationship('b', 'd'), relationship('a', 'c'), relationship('c', 'd')]
    intent, bundle = inputs(['a', 'd'], records)
    plan = plan_joins(intent, bundle, max_candidates=2)
    assert plan.status == JoinStatus.SEARCH_LIMIT and plan.edges == ()
    assert plan.candidates_examined == 2


def test_graph_size_bound_is_explicit():
    records = [relationship('a', 'b'), relationship('b', 'd'), relationship('a', 'c'), relationship('c', 'd')]
    intent, bundle = inputs(['a', 'd'], records)
    assert plan_joins(intent, bundle, max_relationships=3).status == JoinStatus.SEARCH_LIMIT


def test_irrelevant_leaf_branches_are_pruned_before_budget_check():
    records = [relationship('a', 'b'), relationship('b', 'c'), relationship('b', 'leaf')]
    intent, bundle = inputs(['a', 'c'], records)
    plan = plan_joins(intent, bundle, max_relationships=2)
    assert plan.ready and plan.tables == ('s.a', 's.b', 's.c')


def test_planner_does_not_refresh_catalog_or_reapply_freshness_rules(monkeypatch):
    record = relationship('a', 'b').model_copy(update={
        'source_version': 'controlled-old-version', 'retrieved_at': datetime(2000, 1, 1, tzinfo=timezone.utc)})
    intent, bundle = inputs(['a', 'b'], [record])
    def unexpected(*args, **kwargs):
        raise AssertionError('Planner must use only its supplied bundle')
    monkeypatch.setattr('src.evidence.schema.load_schema_snapshot', unexpected)
    monkeypatch.setattr('src.query_intelligence.obligations.load_schema_snapshot', unexpected)
    monkeypatch.setattr('src.eeva.decision.evaluate_evidence', unexpected)
    plan = plan_joins(intent, bundle)
    assert plan.ready and plan.edges[0].references[0].source_version == 'controlled-old-version'


def test_plan_is_repeatable_frozen_and_bound_to_full_intent():
    intent, bundle = inputs(['a', 'b'], [relationship('a', 'b')])
    plan = plan_joins(intent, bundle)
    assert plan == plan_joins(intent, bundle)
    with pytest.raises(ValidationError):
        plan.tables = ()
    changed = intent.model_copy(update={'aggregation': 'sum'})
    assert plan.intent_sha256 != plan_joins(changed, bundle).intent_sha256


def test_wrong_request_cannot_consume_bundle():
    intent, bundle = inputs(['a', 'b'], [relationship('a', 'b')])
    with pytest.raises(GenerationBoundaryError, match='Intent/bundle'):
        plan_joins(intent.model_copy(update={'request_id': 'other'}), bundle)


@pytest.mark.parametrize('entities', [(), ('orders',), ('s.a;DROP',)])
def test_invalid_or_empty_entity_binding_has_no_ready_plan(entities):
    intent, bundle = inputs(['a'])
    plan = plan_joins(intent.model_copy(update={'entities': entities}), bundle)
    assert plan.status == JoinStatus.INVALID_INTENT


@pytest.mark.parametrize('kwargs', [{'max_candidates': 0}, {'max_relationships': 0}, {'max_relationships': 25}])
def test_invalid_search_configuration_is_rejected(kwargs):
    intent, bundle = inputs(['a'])
    with pytest.raises(ValueError, match='budget'):
        plan_joins(intent, bundle, **kwargs)
