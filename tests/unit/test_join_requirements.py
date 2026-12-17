"""Route-obligation engineering tests, separate from research evaluation."""
from copy import deepcopy

import pytest

from src.contracts.evidence import EvidenceType
from src.evidence.schema import load_schema_snapshot
from src.query_intelligence.join_requirements import expand_join_requirements
from src.query_intelligence.models import AccessContext, QueryIntent
from src.query_intelligence.pipeline import analyze_query_intent


def analysis(entities=('olist_raw.order_items', 'olist_raw.customers')):
    return analyze_query_intent(QueryIntent(request_id='route-test', database_id='olist_primary',
        operation='aggregate', entities=entities, measures=('count',), aggregation='count'),
        access_context=AccessContext(principal_id='route-user', database_role='driftsql_olist_reader'))


def test_unique_multihop_requires_intermediate_table_and_every_key():
    original = analysis()
    expanded = expand_join_requirements(original, load_schema_snapshot())
    by_type = {kind: {r.target for r in expanded.required_evidence_obligations if r.evidence_type == kind}
               for kind in EvidenceType}
    assert expanded.intent == original.intent
    assert 'olist_raw.orders' in by_type[EvidenceType.SCHEMA]
    assert 'olist_raw.orders' in by_type[EvidenceType.PERMISSION]
    for target in ['olist_raw.order_items.order_id', 'olist_raw.orders.order_id',
                   'olist_raw.orders.customer_id', 'olist_raw.customers.customer_id']:
        assert target in by_type[EvidenceType.SCHEMA] and target in by_type[EvidenceType.PERMISSION]
    relations = by_type[EvidenceType.RELATIONSHIP]
    assert relations == {'olist_raw.order_items -> olist_raw.orders', 'olist_raw.orders -> olist_raw.customers'}
    assert all(r.mandatory for r in expanded.required_evidence_obligations)
    assert len({r.requirement_id for r in expanded.required_evidence_obligations}) == len(expanded.required_evidence_obligations)


def test_three_entities_do_not_require_an_impossible_direct_pair():
    expanded = expand_join_requirements(analysis(('olist_raw.order_items', 'olist_raw.orders', 'olist_raw.customers')),
                                        load_schema_snapshot())
    assert len([r for r in expanded.required_evidence_obligations if r.evidence_type == EvidenceType.RELATIONSHIP]) == 2


def test_direct_join_also_requires_key_schema_facts():
    expanded = expand_join_requirements(analysis(('olist_raw.orders', 'olist_raw.customers')), load_schema_snapshot())
    assert any(r.evidence_type == EvidenceType.SCHEMA and r.target == 'olist_raw.orders.customer_id'
               for r in expanded.required_evidence_obligations)


def catalog(edges):
    return {'schema': 's', 'strict_relationships': [dict(child_table=a, parent_table=b,
        child_columns=[key], parent_columns=['id']) for a, b, key in edges], 'non_strict_lookups': []}


def test_equal_shortest_routes_remain_unresolved():
    original = analysis(('s.a', 's.d'))
    expanded = expand_join_requirements(original, catalog([('a','b','b_id'),('b','d','d_id'),('a','c','c_id'),('c','d','d_id')]))
    assert any(x.startswith('join_route_ambiguous:') for x in expanded.intent.unresolved_terms)
    assert expanded.required_evidence_obligations == original.required_evidence_obligations


def test_missing_route_is_not_invented():
    expanded = expand_join_requirements(analysis(('s.a', 's.d')), catalog([('a','b','b_id')]))
    assert any(x.startswith('join_route_missing:') for x in expanded.intent.unresolved_terms)


def test_search_limit_leaves_intent_unresolved():
    expanded = expand_join_requirements(analysis(('s.a','s.d')),
        catalog([('a','b','b_id'),('b','d','d_id'),('a','c','c_id')]), max_search_steps=1)
    assert any(x.startswith('join_route_search_limit:') for x in expanded.intent.unresolved_terms)


def test_repeated_catalog_fact_does_not_create_false_ambiguity():
    data = catalog([('a','b','b_id'),('b','c','c_id')])
    data['strict_relationships'] *= 2
    assert not expand_join_requirements(analysis(('s.a','s.c')), data).intent.unresolved_terms


def test_relationship_discovery_does_not_mutate_catalog_or_original_analysis():
    original = analysis()
    data = load_schema_snapshot()
    before = deepcopy(data)
    assert expand_join_requirements(original, data) == expand_join_requirements(original, data)
    assert data == before
    assert len([x for x in original.required_evidence_obligations if x.evidence_type == EvidenceType.RELATIONSHIP]) == 1


def test_non_strict_lookup_is_not_used_as_a_multihop_bridge():
    data = catalog([('a','b','b_id')])
    data['non_strict_lookups'] = [dict(child_table='b', parent_table='c', child_columns=['zip'], parent_columns=['zip'])]
    expanded = expand_join_requirements(analysis(('s.a','s.c')), data)
    assert any(x.startswith('join_route_missing:') for x in expanded.intent.unresolved_terms)


def test_unsupported_intent_does_not_inspect_catalog():
    original = analysis()
    blocked = analyze_query_intent(original.intent.model_copy(update={'operation': 'delete'}), access_context=original.access_context)
    assert expand_join_requirements(blocked, {}) is blocked


@pytest.mark.parametrize('change', [{'child_columns': []}, {'parent_columns': ['a','b']},
                                   {'parent_table': 'bad;DROP'}, {'child_columns': ['id','id'], 'parent_columns': ['x','y']}])
def test_malformed_candidate_schema_stops_expansion(change):
    data = catalog([('a','b','b_id')])
    data['strict_relationships'][0].update(change)
    with pytest.raises(ValueError):
        expand_join_requirements(analysis(('s.a','s.b')), data)
