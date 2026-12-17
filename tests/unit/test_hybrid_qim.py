"""Boundary tests use fixture model responses, never fake EEVA decisions."""
from datetime import datetime, timezone
import json
from types import SimpleNamespace

import pytest

from src.query_intelligence.hybrid import interpret_query
from src.query_intelligence.models import AccessContext, QueryRequest
from src.query_intelligence.ollama import OllamaInterpreter
from src.query_intelligence.pipeline import analyze_query_intent
from src.contracts.evidence import EvidenceType


def request(question, **kwargs):
    return QueryRequest(request_id='hybrid-test', database_id='olist_primary', question=question,
                        access_context=AccessContext(principal_id='test', database_role='driftsql_olist_reader'),
                        submitted_at=kwargs.get('submitted_at', datetime(2026, 12, 2, tzinfo=timezone.utc)))


def provider(proposal):
    complete = dict(dimensions=[], filters=[], temporal_conditions=[], unresolved_terms=[],
                    aggregation=None, measures=[])
    complete.update(proposal)
    return SimpleNamespace(model='fixture-model', complete=lambda messages, schema: (json.dumps(complete), 'fixture-digest'))


def price_proposal(value=100, **kwargs):
    return dict(operation='aggregate', entities=['olist_raw.order_items'], measures=['olist_raw.order_items.price'],
                aggregation='avg', filters=[dict(field='olist_raw.order_items.price', operator='>', value=value,
                                                source_text=kwargs.get('source_text', 'price above 100'))])


@pytest.mark.parametrize('question', ['Delete orders', 'Grant access to orders', 'How many orders are recorded?',
                                     'Show the top 5 sellers by price', 'Count distinct orders'])
def test_fastpath_and_unsupported_scope_do_not_call_model(question):
    def fail(*args):
        raise AssertionError('unexpected model call')
    result = interpret_query(request(question), model=SimpleNamespace(model='test', complete=fail))
    assert not result.model_called


def test_numeric_filter_is_interpreted_and_rebuilds_type_obligations():
    result = interpret_query(request('What is the average order-item price above 100?'), model=provider(price_proposal()))
    assert result.method == 'model'
    assert result.intent.unresolved_terms == ()
    assert result.intent.filters[0].value == 100
    obligations = analyze_query_intent(result.intent).required_evidence_obligations
    assert not any(item.evidence_type == EvidenceType.VALUE for item in obligations)
    assert any(item.evidence_type == EvidenceType.METADATA for item in obligations)
    assert result.model_digest == 'fixture-digest'


@pytest.mark.parametrize('change', ['unknown_column','unknown_table','permission','identity','sql','wrong_type','invented_value','dropped_status'])
def test_model_cannot_invent_fields_facts_or_drop_known_conditions(change):
    proposal = price_proposal()
    question = 'What is the average order-item price above 100?'
    if change == 'unknown_column': proposal['filters'][0]['field'] = 'olist_raw.order_items.secret'
    if change == 'unknown_table': proposal['entities'] = ['olist_raw.secrets']
    if change == 'permission': proposal['permissions'] = 'ALLOW'
    if change == 'identity': proposal['request_id'] = 'other-user'
    if change == 'sql': proposal['sql'] = 'SELECT * FROM orders'
    if change == 'wrong_type': proposal['filters'][0]['value'] = 'one hundred'
    if change == 'invented_value': proposal['filters'][0]['value'] = 200
    if change == 'dropped_status':
        question = 'How many delivered orders belong to customer abc?'
        proposal = dict(operation='aggregate', entities=['olist_raw.orders'], measures=['count'], aggregation='count')
    result = interpret_query(request(question), model=provider(proposal))
    assert result.method == 'fallback'
    assert result.intent.unresolved_terms


@pytest.mark.parametrize('period,source,start,end', [
    ('last_month','last month','2026-11-01','2026-12-01'),
    ('this_month','this month','2026-12-01','2027-01-01'),
    ('last_year','last year','2025-01-01','2026-01-01'),
    ('today','today','2026-12-02','2026-12-03'),
    ('yesterday','yesterday','2026-12-01','2026-12-02'),
    ('on_date','on 2024-02-29','2024-02-29','2024-03-01'),
])
def test_calendar_periods_are_normalized_by_server(period, source, start, end):
    temporal = dict(field='olist_raw.orders.order_purchase_timestamp', period=period, source_text=source)
    if period == 'on_date': temporal['date_value'] = '2024-02-29'
    proposal = dict(operation='aggregate', entities=['olist_raw.orders'], measures=['count'], aggregation='count',
                    temporal_conditions=[temporal])
    result = interpret_query(request('How many orders were placed ' + source + '?'), model=provider(proposal))
    assert result.method == 'model'
    assert [(item.operator, item.value) for item in result.intent.filters] == [('>=', start), ('<', end)]
    assert not result.intent.unresolved_terms


def test_ambiguous_location_cannot_be_silently_guessed():
    proposal = dict(operation='aggregate', entities=['olist_raw.orders','olist_raw.customers'], measures=['count'],
                    aggregation='count', filters=[dict(field='olist_raw.customers.customer_city', operator='=',
                    value='Sao Paulo', source_text='from Sao Paulo')])
    result = interpret_query(request('Count orders from Sao Paulo'), model=provider(proposal))
    assert 'clarify_customer_or_seller_location' in result.intent.unresolved_terms


def test_dropped_second_condition_is_not_approved():
    result = interpret_query(request('What is the average order-item price above 100 and freight below 10?'),
                             model=provider(price_proposal()))
    assert result.intent.unresolved_terms


def test_provider_failure_retains_unresolved_intent():
    def fail(*args): raise TimeoutError('local model timeout')
    result = interpret_query(request('Count orders from Sao Paulo'), model=SimpleNamespace(model='test', complete=fail))
    assert result.method == 'fallback'
    assert result.error_code == 'TimeoutError'


@pytest.mark.parametrize('question,entities,dimensions',[
    ('How many order items are associated with each customer in SP?',
        ['olist_raw.order_items','olist_raw.customers'],['olist_raw.customers.customer_id']),
    ('How many orders for each customer in SP?',
        ['olist_raw.orders','olist_raw.customers'],['olist_raw.customers.customer_id'])])
def test_grouped_location_literal_cannot_disappear_without_a_filter(question,entities,dimensions):
    result=interpret_query(request(question),model=provider(dict(operation='aggregate',entities=entities,
        measures=['count'],aggregation='count',dimensions=dimensions)))
    assert result.intent.unresolved_terms
    assert any('not_represented' in term for term in result.intent.unresolved_terms)


def test_model_cannot_turn_a_child_foreign_key_into_the_entity_identity():
    result=interpret_query(request('How many customers per order?'),model=provider(dict(operation='aggregate',
        entities=['olist_raw.customers','olist_raw.orders'],measures=['count'],aggregation='count',
        dimensions=['olist_raw.orders.customer_id'])))
    assert result.intent.unresolved_terms
    assert any(term.startswith('grouping_identity_not_represented:') for term in result.intent.unresolved_terms)


def test_model_cannot_reverse_the_counted_entity_while_representing_a_literal_filter():
    result=interpret_query(request('How many order items per customer with price above 100?'),model=provider(dict(
        operation='aggregate',entities=['olist_raw.customers','olist_raw.order_items'],measures=['count'],aggregation='count',
        dimensions=['olist_raw.customers.customer_id'],filters=[dict(field='olist_raw.order_items.price',operator='>',
            value=100,source_text='price above 100')])))
    assert any(term.startswith('counted_entity_not_represented:') for term in result.intent.unresolved_terms)
    assert result.intent.unresolved_terms


def test_model_cannot_keep_status_and_drop_customer_literal():
    proposal = dict(operation='aggregate', entities=['olist_raw.orders'], measures=['count'], aggregation='count',
                    filters=[dict(field='olist_raw.orders.order_status',operator='=',value='delivered',source_text='delivered')])
    result = interpret_query(request('How many delivered orders belong to customer abc?'), model=provider(proposal))
    assert result.method == 'model'
    assert result.intent.unresolved_terms


def test_numeric_strings_are_narrowly_normalized_against_schema():
    result = interpret_query(request('What is the average order-item price above 100?'), model=provider(price_proposal('100')))
    assert result.method == 'model'
    assert result.intent.filters[0].value == 100
    assert type(result.intent.filters[0].value) is int


def test_model_cannot_reverse_explicit_numeric_comparison():
    proposal = price_proposal()
    proposal['filters'][0]['operator'] = '<'
    result = interpret_query(request('What is the average order-item price above 100?'), model=provider(proposal))
    assert result.method == 'fallback'


def test_guessed_model_dates_are_replaced_by_server_calendar_bounds():
    field = 'olist_raw.orders.order_purchase_timestamp'
    proposal = dict(operation='aggregate',entities=['olist_raw.orders'],measures=['count'],aggregation='count',
                    filters=[dict(field=field,operator='>=',value='2099-10-07',source_text='last month')],
                    temporal_conditions=[dict(field=field,period='last_month',source_text='last month')],
                    unresolved_terms=['last month'])
    result = interpret_query(request('How many orders were placed last month?'), model=provider(proposal))
    assert result.method == 'model'
    assert [item.value for item in result.intent.filters] == ['2026-11-01','2026-12-01']
    assert result.intent.unresolved_terms == ()


def test_explicit_owner_and_city_phrase_normalize_conflicting_model_field():
    proposal = dict(operation='aggregate',entities=['olist_raw.orders'],measures=['count'],aggregation='count',
                    filters=[dict(field='olist_raw.orders.customer_id',operator='>',value='Campinas',
                                  source_text='customers whose city is Campinas')], unresolved_terms=['city is Campinas'])
    result = interpret_query(request('Count orders for customers whose city is Campinas'), model=provider(proposal))
    assert result.method == 'model'
    assert result.intent.filters[0].field == 'olist_raw.customers.customer_city'
    assert result.intent.filters[0].operator == '='
    assert 'olist_raw.customers' in result.intent.entities
    assert result.intent.unresolved_terms == ()


def test_invalid_model_output_gets_one_attempt_and_retains_uncertainty():
    calls = []
    def invalid(*args):
        calls.append(True)
        return 'not JSON', 'fixture-digest'
    result = interpret_query(request('Count orders from Sao Paulo'), model=SimpleNamespace(model='fixture', complete=invalid))
    assert result.method == 'fallback'
    assert len(calls) == 1
    assert result.intent.unresolved_terms


@pytest.mark.parametrize('anchor,zone,start,end', [
    (datetime(2026,1,1,tzinfo=timezone.utc),'UTC','2025-12-01','2026-01-01'),
    (datetime(2026,11,30,23,30,tzinfo=timezone.utc),'Asia/Kolkata','2026-11-01','2026-12-01'),
])
def test_relative_calendar_respects_year_boundary_and_server_timezone(anchor,zone,start,end):
    proposal = dict(operation='aggregate',entities=['olist_raw.orders'],measures=['count'],aggregation='count',
                    temporal_conditions=[dict(field='olist_raw.orders.order_purchase_timestamp',period='last_month',source_text='last month')])
    result=interpret_query(request('Count orders placed last month',submitted_at=anchor),model=provider(proposal),calendar_timezone=zone)
    assert [item.value for item in result.intent.filters] == [start,end]


def test_ambiguous_model_output_keeps_only_the_known_partial_intent():
    proposal = dict(operation='aggregate',entities=['olist_raw.orders'],measures=['count'],aggregation='count',
                    filters=[dict(field='olist_raw.orders.customer_id',operator='!=',value='Sao Paulo',source_text='Sao Paulo')],
                    unresolved_terms=['Which location do you mean?'])
    result = interpret_query(request('Count orders from Sao Paulo'), model=provider(proposal))
    assert result.intent.unresolved_terms
    assert result.intent.filters == ()


def test_explicit_status_inequality_can_replace_the_partial_positive_filter():
    proposal = dict(operation='aggregate',entities=['olist_raw.orders'],measures=['count'],aggregation='count',
                    filters=[dict(field='olist_raw.orders.order_status',operator='!=',value='delivered',
                                  source_text='order_status != delivered')])
    result = interpret_query(request('Count orders where order_status != delivered'), model=provider(proposal))
    assert result.method == 'model'
    assert result.intent.filters[0].operator == '!='


@pytest.mark.parametrize('endpoint', ['https://example.com', 'http://example.com', 'http://user:password@localhost:11434',
                                     'http://localhost:11434/path', 'http://localhost:11434?secret=x'])
def test_local_provider_does_not_send_questions_to_other_origins(endpoint):
    with pytest.raises(ValueError): OllamaInterpreter(endpoint=endpoint)


def test_default_config_pins_installed_model_digest():
    model = OllamaInterpreter.from_config()
    assert model.model == 'qwen3:4b-instruct'
    assert len(model.expected_digest) == 64
