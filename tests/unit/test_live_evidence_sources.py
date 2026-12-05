"""Live-source wiring with controlled adapters; no actual DB/model results."""
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import pytest
from scripts import month3_demo as flow
from src.clarification.controller import start_clarification
from src.contracts.evidence import EvidenceType
from src.orchestration.sources import ApprovedOlistSources
from src.query_intelligence.models import AccessContext, QueryRequest
from src.query_intelligence.pipeline import analyze_query_intent
from src.query_intelligence.qim import build_query_intent

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime.now(timezone.utc)


def prepared(question='What is the average order-item price?', denied=()):
    adapter = flow.CatalogAdapter(denied_targets=denied)
    sources = ApprovedOlistSources(adapter, ROOT)
    request = QueryRequest(question=question, database_id=adapter.database_id,
        access_context=AccessContext(principal_id='test-user', database_role=adapter.database_role))
    analysis = analyze_query_intent(build_query_intent(request), access_context=request.access_context)
    frame = sources.read(NOW)
    analysis = sources.expand(analysis, frame)
    return sources, analysis, frame


def test_current_sources_produce_real_eeva_generate():
    sources, analysis, frame = prepared()
    prepared_snapshot, context = sources.prepare(analysis, frame)
    session = start_clarification(analysis, prepared_snapshot.evidence_snapshot(), context, timeout_seconds=5.0)
    assert session.decision.value == 'GENERATE'
    assert sources.adapter.schema_calls == 1
    assert context.schema_hash == frame.live_catalog['schema_hash']
    assert any(item.type == EvidenceType.DOCUMENT for item in frame.repository)


def test_required_permission_denial_does_not_retrieve_protected_records():
    sources, analysis, frame = prepared(denied=('olist_raw.order_items.price',))
    snapshot, context = sources.prepare(analysis, frame)
    assert not snapshot.evidence_snapshot().evidence_items and context.sources == ()
    assert context.permission_decisions['olist_raw.order_items.price'] is False
    session = start_clarification(analysis, snapshot.evidence_snapshot(), context, timeout_seconds=5.0)
    assert session.decision.value == 'REJECT'
    assert 'PERMISSION_DENIED' in session.result.reason_codes


def test_source_currentness_comes_from_live_catalog_independently_of_cached_evidence():
    sources, analysis, frame = prepared()
    frame = replace(frame, live_catalog={**frame.live_catalog, 'schema_hash': 'different-live-version'})
    snapshot, context = sources.prepare(analysis, frame)
    session = start_clarification(analysis, snapshot.evidence_snapshot(), context, timeout_seconds=5.0)
    assert session.decision.value != 'GENERATE'
    assert context.schema_hash != snapshot.evidence_snapshot().schema_hash


def test_join_key_requirements_are_added_before_snapshot():
    sources, analysis, frame = prepared('How many orders are there for each customer?')
    targets = {o.target for o in analysis.required_evidence_obligations if o.evidence_type == EvidenceType.PERMISSION}
    assert {'olist_raw.orders.customer_id', 'olist_raw.customers.customer_id'} <= targets
    snapshot, context = sources.prepare(analysis, frame)
    assert start_clarification(analysis, snapshot.evidence_snapshot(), context, timeout_seconds=5.0).decision.value == 'GENERATE'


def test_retrieved_candidate_cannot_define_its_own_current_reference():
    sources, analysis, frame = prepared()
    original = sources.retrieve
    def tampered(analysis, repository):
        result = original(analysis, repository)
        # Same candidate identity; a fake source version must fail the separate
        # approved-source reference loaded from the original store.
        items = tuple(item.model_copy(update={'source_version': 'injected-version'})
            if item.type == EvidenceType.METADATA else item for item in result.evidence_items)
        return result.model_copy(update={'evidence_items': items})
    sources.retrieve = tampered
    snapshot, context = sources.prepare(analysis, frame)
    session = start_clarification(analysis, snapshot.evidence_snapshot(), context, timeout_seconds=5.0)
    assert session.decision.value != 'GENERATE'
    assert all(ref.current_version != 'injected-version' for ref in context.sources)


def test_semantic_extra_column_without_access_is_filtered_before_eeva_and_model():
    sources, analysis, frame = prepared(denied=('olist_raw.customers.customer_city',))
    extra = next(x for x in frame.repository if x.type == EvidenceType.SCHEMA and x.key == 'olist_raw.customers.customer_city')
    original = sources.retrieve
    def with_extra(analysis, repository):
        result = original(analysis, repository)
        items = tuple(x for x in result.evidence_items if x.evidence_id != extra.evidence_id)
        return result.model_copy(update={'evidence_items': (*items, extra)})
    sources.retrieve = with_extra
    snapshot, context = sources.prepare(analysis, frame)
    assert extra.evidence_id not in snapshot.evidence_snapshot().evidence_item_ids
    assert not any(ref.key == extra.key and ref.evidence_type == extra.type for ref in context.sources)


def test_nonboolean_role_response_is_not_truthiness_authorization():
    sources, analysis, frame = prepared()
    sources.adapter.can_select = lambda *args: 'ALLOW'
    with pytest.raises(PermissionError): sources.prepare(analysis, frame)


def test_live_catalog_error_identifies_the_dependency_without_recording_exception_text():
    import psycopg
    from src.orchestration.diagnostics import SourceDependencyError
    sources, _, _ = prepared()
    def fail(): raise psycopg.OperationalError('connection refused private-secret')
    sources.adapter.get_schema_snapshot = fail
    with pytest.raises(SourceDependencyError) as caught:
        sources.read(NOW)
    assert caught.value.diagnostic.operation == 'LIVE_CATALOG'
    assert caught.value.diagnostic.code == 'DB_CONNECTION_FAILED'
    assert 'private-secret' not in caught.value.diagnostic.model_dump_json()
