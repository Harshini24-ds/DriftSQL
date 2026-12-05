"""Common B5/B6 data-boundary checks, not research evaluation cases."""
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from src.contracts.evidence import EvidenceItem, EvidenceSnapshot, EvidenceType
from src.contracts.generation import (
    GenerationBoundaryError, GenerationEvidenceBundle, generation_snapshot,
    make_baseline_bundle, prepare_initial_snapshot,
)
from src.query_intelligence.models import AccessContext, QueryIntent
from src.query_intelligence.pipeline import analyze_query_intent


def inputs():
    intent = QueryIntent(request_id='request-1', database_id='olist_primary', operation='aggregate',
                         entities=('olist_raw.orders',), measures=('count',), aggregation='count')
    analysis = analyze_query_intent(intent, access_context=AccessContext(
        principal_id='alice', database_role='driftsql_olist_reader'))
    item = EvidenceItem(
        evidence_id='one', database_id=intent.database_id, type=EvidenceType.METADATA,
        key='olist_raw.orders', value={'nested': ['old fact']}, source='test-source', source_version='old',
        retrieved_at=datetime(2020, 1, 1, tzinfo=timezone.utc), authority_level=1,
        access_label='internal', scope='olist_raw', provenance_id='test-prov', content_hash='test-hash')
    snapshot = EvidenceSnapshot(
        snapshot_id='initial-1', request_id=intent.request_id, database_id=intent.database_id,
        evidence_items=(item,), schema_hash='test-schema', retrieval_metadata={'nested': {'k': 'v'}},
        freshness_policy_version='test-policy', created_at=datetime(2026, 12, 3, tzinfo=timezone.utc))
    return analysis, snapshot


def prepare(analysis, snapshot, **kwargs):
    return prepare_initial_snapshot(analysis, snapshot, can_read_evidence=kwargs.get('check', lambda _: True),
                                    access_policy_version='test-environment-v1')


def test_baseline_preserves_complete_initial_payload_without_eeva_gate(monkeypatch):
    analysis, snapshot = inputs()
    def unexpected(*args, **kwargs):
        raise AssertionError('B5 must not invoke EEVA')
    monkeypatch.setattr('src.eeva.decision.evaluate_evidence', unexpected)
    monkeypatch.setattr('src.eeva.validation.validate_obligations', unexpected)
    prepared = prepare(analysis, snapshot)
    bundle = make_baseline_bundle(analysis, prepared)
    assert isinstance(bundle, GenerationEvidenceBundle)
    assert bundle.snapshot_json == prepared.snapshot_json
    assert bundle.evidence_snapshot() == snapshot
    assert bundle.snapshot_id == snapshot.snapshot_id
    assert bundle.evidence_snapshot().evidence_items[0].source_version == 'old'
    assert generation_snapshot(bundle, analysis.intent) == snapshot


def test_prepared_and_baseline_freeze_nested_values_and_diagnostics():
    analysis, snapshot = inputs()
    prepared = prepare(analysis, snapshot)
    bundle = make_baseline_bundle(analysis, prepared)
    snapshot.evidence_items[0].value['nested'].append('mutation')
    snapshot.retrieval_metadata['nested']['k'] = 'changed'
    copy = bundle.evidence_snapshot()
    copy.evidence_items[0].value['nested'].append('another mutation')
    assert prepared.evidence_snapshot().evidence_items[0].value['nested'] == ['old fact']
    assert bundle.evidence_snapshot().retrieval_metadata['nested']['k'] == 'v'
    assert bundle.evidence_snapshot().evidence_items[0].value['nested'] == ['old fact']
    with pytest.raises(ValidationError):
        bundle.snapshot_json = '{}'


def test_access_filter_runs_before_split_and_changed_payload_gets_new_id():
    analysis, snapshot = inputs()
    prepared = prepare(analysis, snapshot, check=lambda _: False)
    assert prepared.source_snapshot_id == snapshot.snapshot_id
    assert prepared.snapshot_id != snapshot.snapshot_id
    assert prepared.evidence_snapshot().evidence_items == ()
    assert make_baseline_bundle(analysis, prepared).snapshot_id == prepared.snapshot_id
    assert len(snapshot.evidence_items) == 1
    assert prepared == prepare(analysis, snapshot, check=lambda _: False)


def test_permission_denial_fact_can_be_retained_as_safe_metadata():
    analysis, snapshot = inputs()
    denial = snapshot.evidence_items[0].model_copy(update={
        'type': EvidenceType.PERMISSION, 'value': {'decision': 'DENY'}})
    snapshot = snapshot.model_copy(update={'evidence_items': (denial,)})
    prepared = prepare(analysis, snapshot)
    assert make_baseline_bundle(analysis, prepared).evidence_snapshot().evidence_items[0].value == {'decision': 'DENY'}


@pytest.mark.parametrize('answer', [None, 1, 'ALLOW'])
def test_filter_requires_explicit_boolean(answer):
    analysis, snapshot = inputs()
    with pytest.raises(GenerationBoundaryError, match='explicit boolean'):
        prepare(analysis, snapshot, check=lambda _: answer)


def test_access_check_failure_does_not_create_a_bundle():
    analysis, snapshot = inputs()
    def unavailable(_):
        raise TimeoutError('policy unavailable')
    with pytest.raises(TimeoutError):
        prepare(analysis, snapshot, check=unavailable)


@pytest.mark.parametrize('change', [{'request_id': 'other'}, {'database_id': 'other'}])
def test_snapshot_identity_mismatch_is_rejected(change):
    analysis, snapshot = inputs()
    with pytest.raises(GenerationBoundaryError, match='identity'):
        prepare(analysis, snapshot.model_copy(update=change))


def test_duplicate_evidence_ids_are_rejected():
    analysis, snapshot = inputs()
    with pytest.raises(GenerationBoundaryError, match='Duplicate'):
        prepare(analysis, snapshot.model_copy(update={'evidence_items': snapshot.evidence_items * 2}))


def test_missing_access_context_is_rejected():
    analysis, snapshot = inputs()
    with pytest.raises(GenerationBoundaryError, match='access context'):
        prepare(analysis.model_copy(update={'access_context': None}), snapshot)


def test_baseline_cannot_rebind_prepared_snapshot_to_another_principal():
    analysis, snapshot = inputs()
    prepared = prepare(analysis, snapshot)
    other = analysis.model_copy(update={'access_context': analysis.access_context.model_copy(update={'principal_id': 'bob'})})
    with pytest.raises(GenerationBoundaryError, match='another request or principal'):
        make_baseline_bundle(other, prepared)


def test_unsupported_request_stops_before_filter():
    analysis, snapshot = inputs()
    unsupported = analyze_query_intent(analysis.intent.model_copy(update={'operation': 'delete'}),
                                      access_context=analysis.access_context)
    def unexpected(_):
        raise AssertionError('Unsupported request reached access filtering')
    with pytest.raises(GenerationBoundaryError, match='Unsupported'):
        prepare(unsupported, snapshot, check=unexpected)


def test_common_contract_rejects_another_request():
    analysis, snapshot = inputs()
    bundle = make_baseline_bundle(analysis, prepare(analysis, snapshot))
    with pytest.raises(GenerationBoundaryError, match='Intent/bundle'):
        generation_snapshot(bundle, analysis.intent.model_copy(update={'request_id': 'another'}))


def test_reused_bundle_cannot_admit_unsupported_intent():
    analysis, snapshot = inputs()
    bundle = make_baseline_bundle(analysis, prepare(analysis, snapshot))
    with pytest.raises(GenerationBoundaryError, match='Unsupported'):
        generation_snapshot(bundle, analysis.intent.model_copy(update={'operation': 'delete'}))


def test_baseline_bundle_id_changes_with_access_policy_version():
    analysis, snapshot = inputs()
    one = prepare(analysis, snapshot)
    two = prepare_initial_snapshot(analysis, snapshot, can_read_evidence=lambda _: True,
                                   access_policy_version='another-policy')
    assert make_baseline_bundle(analysis, one).bundle_id != make_baseline_bundle(analysis, two).bundle_id
