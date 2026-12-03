"""Intent-scope regressions found during the pre-Month-4 review.

Unsupported condition parsing must explicitly preserve uncertainty. These
checks do not imply open-domain natural-language understanding.
"""
import pytest

from src.query_intelligence.models import AccessContext, QueryRequest
from src.query_intelligence.pipeline import analyze_query_intent
from src.query_intelligence.qim import build_query_intent


def analyze(question):
    access = AccessContext(principal_id="regression-user", database_role="driftsql_olist_reader")
    request = QueryRequest(database_id="olist_primary", access_context=access, question=question)
    return analyze_query_intent(build_query_intent(request), access_context=access)


@pytest.mark.parametrize("question", [
    "Remove all orders", "Grant access to orders", "Revoke access to orders",
    "Erase orders", "Modify order status", "Rename the orders table",
    "Change orders to delivered", "Reset permissions for orders",
    "Copy orders to a file", "Execute a stored procedure for orders",
    "Delete orders", "Show orders and then grant access to orders",
])
def test_unsupported_operation_stops_at_qim(question):
    result = analyze(question)
    assert result.precheck.decision.value == "REJECT"
    assert result.precheck.reason_code == "UNSUPPORTED_OPERATION"
    assert result.required_evidence_obligations == ()


@pytest.mark.parametrize("status", ["delivered", "canceled", "shipped", "approved", "created", "invoiced", "processing", "unavailable"])
def test_single_order_status_preserved(status):
    result = analyze(f"How many orders have {status} status?")
    assert result.precheck.decision.value == "ACCEPT"
    assert result.intent.unresolved_terms == ()
    assert [(x.field, x.operator, x.value) for x in result.intent.filters] == [
        ("olist_raw.orders.order_status", "=", status)
    ]
    assert any(x.target == "olist_raw.orders.order_status" and x.evidence_type.value == "VALUE"
               for x in result.required_evidence_obligations)


@pytest.mark.parametrize("question,prefix", [
    ("How many orders were placed last month?", "temporal_condition:"),
    ("How many orders were placed in 2017?", "temporal_condition:"),
    ("How many orders arrived yesterday?", "temporal_condition:"),
    ("What is the average order-item price above 100?", "numeric_or_comparison_condition:"),
    ("Show order items where price < 50", "numeric_or_comparison_condition:"),
    ("How many orders are not delivered?", "negation:"),
    ("How many orders have delivered or canceled status?", "status_filter:"),
    ("How many orders where status is delivered and customer_id is abc?", "additional_filter:"),
    ("How many orders where status is delivered customer_id abc?", "additional_filter:"),
    ("How many orders where customer_id is abc?", "filter:"),
    ("How many orders have unknown status?", "filter:"),
    ("Show the top 5 sellers by total order-item price", "unsupported_detail:"),
    ("Show orders over time", "unsupported_detail:"),
    ("Compare orders versus customers", "unsupported_detail:"),
    ("How many orders per region?", "grouping"),
    ("Show customers and sellers by state", "ambiguous_column:"),
])
def test_unparsed_conditions_are_explicit(question, prefix):
    result = analyze(question)
    assert result.precheck.decision.value == "ACCEPT"
    assert any(x.startswith(prefix) for x in result.intent.unresolved_terms)


def test_total_number_does_not_invent_sum_measure():
    intent = analyze("Give me the total number of orders.").intent
    assert intent.aggregation == "count"
    assert intent.measures == ("count",)
    assert intent.unresolved_terms == ()


def test_avg_is_an_aggregate_operation():
    intent = analyze("What is the avg order-item price?").intent
    assert intent.operation == "aggregate"
    assert intent.aggregation == "avg"


def test_supported_join_grouping_is_not_mistaken_for_filter():
    intent = analyze("How many reviews are associated with each order?").intent
    assert intent.dimensions == ("olist_raw.orders.order_id",)
    assert intent.unresolved_terms == ()


@pytest.mark.parametrize("question", [
    "How many delivered orders belong to customer abc?",
    "Count orders from Sao Paulo",
    "Count orders from S\u00e3o Paulo",
    "Count orders from \u6771\u4eac",
    "Count orders in SP",
    "Show sellers near Campinas",
    "Count orders for customer a",
    "Count orders for customer delivered",
    "Show orders customer_id abc",
    "Count distinct orders",
    "How many orders per customer in SP?",
    "How many completed orders are recorded?",
    "How many orders shipped to SP?",
    "Count orders before Christmas",
    "How many orders sold online?",
    "How many orders have a customer?",
    "Count orders customers",
    "How many orders and customers are recorded?",
    "Show order items price",
    "How many orders per customer per state?",
])
def test_unknown_content_cannot_be_silently_discarded(question):
    result = analyze(question)
    assert result.precheck.decision.value == "ACCEPT"
    assert "unparsed_detail:" + question in result.intent.unresolved_terms


@pytest.mark.parametrize("question", [
    "Please count all orders",
    "Could you show all orders?",
    "What is the average price of order items?",
    "What is the sum of order-item price?",
    "How many shipped orders are recorded?",
    "Count orders where order status is canceled",
    "How many customers per state?",
    "Count order_items",
    "What is the average olist_raw.order_items.price?",
])
def test_supported_vocabulary_remains_resolved(question):
    result = analyze(question)
    assert result.precheck.decision.value == "ACCEPT"
    assert result.intent.unresolved_terms == ()


@pytest.mark.parametrize("detail", ["vip", "near Campinas", "from Tokyo", "for account abc"])
def test_qualifiers_are_not_lost_on_different_supported_operations(detail):
    for question in (f"Count orders {detail}", f"Show orders {detail}",
                     f"What is the average order-item price {detail}?"):
        assert analyze(question).intent.unresolved_terms, question
