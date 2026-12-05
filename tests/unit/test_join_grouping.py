"""Candidate route/identity grammar checks, not measured language accuracy."""
from copy import deepcopy
import pytest
from src.evidence.schema import load_schema_snapshot
from src.query_intelligence.models import AccessContext,QueryRequest
from src.query_intelligence.qim import build_query_intent,_strict_join_dimension,_grouped_entity


def intent(question):
    return build_query_intent(QueryRequest(question=question,database_id='olist_primary',
        access_context=AccessContext(principal_id='grouping-test',database_role='driftsql_olist_reader')))


@pytest.mark.parametrize('question',[
    'How many order items are associated with each customer?',
    'How many order items per customer?',
    'Count order items for each customer',
    'Per customer, how many order items are recorded?',
    'How many reviews are associated with each customer?'])
def test_unique_strict_multihop_grouping_binds_the_parent_identity(question):
    result=intent(question)
    assert result.entities[0] in {'olist_raw.order_items','olist_raw.order_reviews'}
    assert result.dimensions==('olist_raw.customers.customer_id',) and result.unresolved_terms==()


@pytest.mark.parametrize('question',[
    'How many customers per order?',
    'How many customers are associated with each order item?',
    'How many orders per geolocation?',
    'How many order items per region?'])
def test_unproven_child_identity_or_lookup_strategy_does_not_become_a_group_key(question):
    assert intent(question).unresolved_terms


@pytest.mark.parametrize('suffix',['in SP','above 100','and status is delivered','except canceled','for customer abc'])
def test_grouping_support_does_not_discard_additional_clauses(suffix):
    assert intent('How many order items are associated with each customer '+suffix+'?').unresolved_terms


def test_longest_per_entity_phrase_does_not_confuse_order_item_with_order():
    catalog=load_schema_snapshot()
    assert _grouped_entity('Count customers per order item',
        ('olist_raw.customers','olist_raw.orders','olist_raw.order_items'),catalog)=='olist_raw.order_items'


def test_equal_shortest_routes_are_not_selected_by_record_order():
    catalog=deepcopy(load_schema_snapshot())
    catalog['strict_relationships'].extend([
        dict(child_table='order_items',parent_table='sellers',child_columns=['seller_id'],parent_columns=['seller_id']),
        dict(child_table='sellers',parent_table='customers',child_columns=['seller_id'],parent_columns=['customer_id'])])
    assert _strict_join_dimension('Count order items per customer',
        ('olist_raw.order_items','olist_raw.customers'),catalog=catalog)==()


def test_non_strict_edge_cannot_bridge_per_entity_grouping():
    catalog=deepcopy(load_schema_snapshot())
    relation=next(x for x in catalog['strict_relationships'] if x['child_table']=='orders' and x['parent_table']=='customers')
    catalog['strict_relationships'].remove(relation)
    catalog['non_strict_lookups'].append(relation)
    assert _strict_join_dimension('Count order items per customer',
        ('olist_raw.order_items','olist_raw.customers'),catalog=catalog)==()


def test_leading_group_phrase_preserves_the_counted_entity():
    result=intent('Per customer, how many orders are recorded?')
    assert result.entities==('olist_raw.orders','olist_raw.customers')
    assert result.dimensions==('olist_raw.customers.customer_id',) and not result.unresolved_terms


def test_multiple_bare_count_nouns_remain_unresolved():
    assert 'counted_entity' in intent('How many orders and customers are recorded?').unresolved_terms
