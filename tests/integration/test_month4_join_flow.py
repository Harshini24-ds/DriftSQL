"""Actual Month 3 modules -> Month 4 boundary/planner, controlled catalog only."""
import pytest

from scripts import month3_demo as flow
from src.contracts.evidence import EvidenceType
from src.contracts.generation import (
    GenerationBoundaryError, GenerationEvidenceBundle, make_baseline_bundle,
    prepare_initial_snapshot, require_validated_bundle,
)
from src.eeva.decision import Decision
from src.join_reasoning import JoinStatus, plan_joins
from src.query_intelligence.models import AccessContext, QueryIntent
from src.query_intelligence.pipeline import analyze_query_intent


def prepare_flow(question='How many orders are there for each customer?', adapter=None):
    repository = flow.current_repository()
    analysis = flow.make_analysis(question, repository)
    _, snapshot, context = flow.retrieve_snapshot(analysis, adapter or flow.CatalogAdapter(), repository)
    prepared = prepare_initial_snapshot(analysis, snapshot, can_read_evidence=lambda _: True,
                                         access_policy_version='controlled-demo-policy-v1')
    session = flow.start_clarification(analysis, prepared.evidence_snapshot(), context, timeout_seconds=3.0)
    return analysis, prepared, context, session


def test_real_eeva_generate_hands_approved_relationship_to_planner():
    analysis, prepared, _, session = prepare_flow()
    assert session.decision == Decision.GENERATE
    bundle = require_validated_bundle(session.analysis, session.result)
    assert isinstance(bundle, GenerationEvidenceBundle)
    plan = plan_joins(analysis.intent, bundle)
    assert plan.ready and len(plan.edges) == 1
    assert plan.edges[0].column_pairs == (('olist_raw.orders.customer_id', 'olist_raw.customers.customer_id'),)
    assert plan.snapshot_id == prepared.snapshot_id


def test_b5_b6_share_initial_snapshot_and_same_join_implementation():
    analysis, prepared, _, session = prepare_flow()
    b5 = make_baseline_bundle(analysis, prepared)
    b6 = require_validated_bundle(session.analysis, session.result)
    assert b5.snapshot_id == b6.snapshot_id == prepared.snapshot_id
    assert b5.snapshot_json == prepared.snapshot_json
    baseline, production = plan_joins(analysis.intent, b5), plan_joins(analysis.intent, b6)
    assert baseline.ready and production.ready
    assert baseline.edges == production.edges
    assert baseline.planner_version == production.planner_version


def test_actual_permission_denial_has_no_production_bundle():
    _, _, _, session = prepare_flow(adapter=flow.CatalogAdapter(denied_targets=('olist_raw.orders',)))
    assert session.decision == Decision.REJECT
    with pytest.raises(GenerationBoundaryError, match='did not approve'):
        require_validated_bundle(session.analysis, session.result)


def test_actual_missing_relationship_clarifies_and_cannot_reach_planner():
    analysis, prepared, context, _ = prepare_flow()
    snapshot = prepared.evidence_snapshot()
    snapshot = snapshot.model_copy(update={'evidence_items': tuple(
        item for item in snapshot.evidence_items if item.type != EvidenceType.RELATIONSHIP)})
    session = flow.start_clarification(analysis, snapshot, context, timeout_seconds=3.0)
    assert session.decision == Decision.CLARIFY
    with pytest.raises(GenerationBoundaryError, match='did not approve'):
        require_validated_bundle(session.analysis, session.result)


def test_b5_preserves_missing_relationship_without_calling_eeva_again():
    analysis, prepared, _, _ = prepare_flow()
    snapshot = prepared.evidence_snapshot()
    snapshot = snapshot.model_copy(update={'evidence_items': tuple(
        item for item in snapshot.evidence_items if item.type != EvidenceType.RELATIONSHIP)})
    prepared = prepare_initial_snapshot(analysis, snapshot, can_read_evidence=lambda _: True,
                                         access_policy_version='controlled-demo-policy-v1')
    assert plan_joins(analysis.intent, make_baseline_bundle(analysis, prepared)).status == JoinStatus.NO_PATH


def test_b6_rejects_another_principal_using_actual_approved_bundle():
    analysis, _, _, session = prepare_flow()
    other = analysis.model_copy(update={'access_context': analysis.access_context.model_copy(update={'principal_id': 'other-user'})})
    with pytest.raises(GenerationBoundaryError, match='access context mismatch'):
        require_validated_bundle(other, session.result)


def test_b6_rejects_changed_requirements_using_actual_approved_bundle():
    analysis, _, _, session = prepare_flow()
    changed = analysis.model_copy(update={'required_evidence_obligations': analysis.required_evidence_obligations[:-1]})
    with pytest.raises(GenerationBoundaryError, match='requirements differ'):
        require_validated_bundle(changed, session.result)


def test_existing_upstream_multihop_gap_stops_before_production_planning():
    # The graph planner handles supplied multi-hop edges in its unit tests.
    # Existing R(q), however, asks for a DIRECT items/customers relationship.
    # Keep this boundary visible until the upstream route-obligation work lands.
    intent = QueryIntent(request_id='multihop-gap', database_id='olist_primary', operation='aggregate',
        entities=('olist_raw.order_items', 'olist_raw.customers'), measures=('count',), aggregation='count')
    analysis = analyze_query_intent(intent, access_context=AccessContext(
        principal_id='demo-user', database_role=flow.ROLE))
    repository = flow.current_repository()
    _, snapshot, context = flow.retrieve_snapshot(analysis, flow.CatalogAdapter(), repository)
    session = flow.start_clarification(analysis, snapshot, context, timeout_seconds=3.0)
    assert session.decision == Decision.CLARIFY
    with pytest.raises(GenerationBoundaryError, match='did not approve'):
        require_validated_bundle(session.analysis, session.result)
