"""Shared Month 4 evidence boundary for production/B6 and experimental B5.

Factories take server-owned analyses, snapshots and access checks, never client
assertions about permissions or EEVA decisions. This module does not generate SQL.
"""
from __future__ import annotations

from collections.abc import Callable
from hashlib import sha256
import json
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.contracts.evidence import EvidenceItem, EvidenceSnapshot
from src.eeva.decision import Decision, EEVAResult, ValidatedEvidenceBundle
from src.query_intelligence.models import QueryIntent
from src.query_intelligence.pipeline import QueryAnalysisResult
from src.query_intelligence.precheck import PrecheckDecision, precheck_query_intent


class GenerationBoundaryError(ValueError):
    """The caller cannot safely hand this object to downstream generation."""


def _json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


@runtime_checkable
class GenerationEvidenceBundle(Protocol):
    """Structural interface already satisfied by Month 3's validated bundle."""

    bundle_id: str
    snapshot_id: str
    request_id: str
    database_id: str
    principal_id: str
    database_role: str
    requirement_ids: tuple[str, ...]
    snapshot_json: str

    def evidence_snapshot(self) -> EvidenceSnapshot: ...


class PreparedGenerationSnapshot(BaseModel):
    """Immutable common INITIAL snapshot, after the server's access filter.

    Feed evidence_snapshot() to BOTH B5 and B6. A B6 recovery snapshot is a later
    treatment output; it does not replace this recorded initial snapshot.
    """

    model_config = ConfigDict(extra='forbid', frozen=True)
    source_snapshot_id: str = Field(min_length=1)
    snapshot_id: str = Field(min_length=1)
    request_id: str = Field(min_length=1)
    database_id: str = Field(min_length=1)
    principal_id: str = Field(min_length=1)
    database_role: str = Field(min_length=1)
    access_policy_version: str = Field(min_length=1)
    snapshot_json: str

    @model_validator(mode='after')
    def check_identity(self):
        snapshot = self.evidence_snapshot()
        if (snapshot.snapshot_id, snapshot.request_id, snapshot.database_id) != (
                self.snapshot_id, self.request_id, self.database_id):
            raise ValueError('Prepared snapshot identity mismatch')
        return self

    def evidence_snapshot(self) -> EvidenceSnapshot:
        return EvidenceSnapshot.model_validate_json(self.snapshot_json)


class BaselineGenerationBundle(BaseModel):
    """B5 data container. Its existence is NOT an EEVA approval."""

    model_config = ConfigDict(extra='forbid', frozen=True)
    bundle_id: str = Field(min_length=1)
    snapshot_id: str = Field(min_length=1)
    request_id: str = Field(min_length=1)
    database_id: str = Field(min_length=1)
    principal_id: str = Field(min_length=1)
    database_role: str = Field(min_length=1)
    requirement_ids: tuple[str, ...]
    snapshot_json: str
    access_policy_version: str = Field(min_length=1)

    @model_validator(mode='after')
    def check_identity(self):
        snapshot = self.evidence_snapshot()
        if (snapshot.snapshot_id, snapshot.request_id, snapshot.database_id) != (
                self.snapshot_id, self.request_id, self.database_id):
            raise ValueError('Baseline snapshot identity mismatch')
        return self

    def evidence_snapshot(self) -> EvidenceSnapshot:
        return EvidenceSnapshot.model_validate_json(self.snapshot_json)


def _check_analysis(analysis: QueryAnalysisResult) -> None:
    if (analysis.precheck.decision != PrecheckDecision.ACCEPT
            or precheck_query_intent(analysis.intent).decision != PrecheckDecision.ACCEPT):
        raise GenerationBoundaryError('Unsupported requests cannot enter generation in either mode')
    if analysis.access_context is None:
        raise GenerationBoundaryError('Trusted access context is required')


def prepare_initial_snapshot(
    analysis: QueryAnalysisResult,
    snapshot: EvidenceSnapshot,
    *,
    can_read_evidence: Callable[[EvidenceItem], bool],
    access_policy_version: str,
) -> PreparedGenerationSnapshot:
    """Apply the SAME trusted environment filter before the B5/B6 split.

    The callback must consult server-owned access policy, not trust an item's
    claimed ALLOW value. It authorizes exposure of each evidence record; safe
    permission-denial facts can remain visible. No authority/freshness/conflict/
    coverage/recovery checks are run here. A changed payload gets a new ID.
    """
    _check_analysis(analysis)
    if (snapshot.request_id, snapshot.database_id) != (analysis.intent.request_id, analysis.intent.database_id):
        raise GenerationBoundaryError('Analysis/snapshot identity mismatch')
    if not access_policy_version.strip():
        raise GenerationBoundaryError('Access policy version is required')
    if len(set(snapshot.evidence_item_ids)) != len(snapshot.evidence_item_ids):
        raise GenerationBoundaryError('Duplicate evidence IDs')
    kept = []
    for item in snapshot.evidence_items:
        allowed = can_read_evidence(item)
        if type(allowed) is not bool:
            raise GenerationBoundaryError('Access check must return an explicit boolean')
        if allowed:
            kept.append(item)
    data = snapshot.model_dump(mode='json')
    access = analysis.access_context
    if len(kept) != len(snapshot.evidence_items):
        digest = sha256(_json({'source': data, 'allowed_ids': [x.evidence_id for x in kept],
                              'principal_id': access.principal_id, 'database_role': access.database_role,
                              'access_policy_version': access_policy_version}).encode()).hexdigest()
        data['snapshot_id'] = 'ACCESS-' + digest
        data['evidence_items'] = [x.model_dump(mode='json') for x in kept]
    frozen = EvidenceSnapshot.model_validate(data)
    return PreparedGenerationSnapshot(
        source_snapshot_id=snapshot.snapshot_id, snapshot_id=frozen.snapshot_id,
        request_id=frozen.request_id, database_id=frozen.database_id,
        principal_id=access.principal_id, database_role=access.database_role,
        access_policy_version=access_policy_version, snapshot_json=_json(frozen.model_dump(mode='json')))


def make_baseline_bundle(
    analysis: QueryAnalysisResult, prepared: PreparedGenerationSnapshot,
) -> BaselineGenerationBundle:
    """B5 factory; preserve the complete prepared INITIAL payload exactly."""
    _check_analysis(analysis)
    access = analysis.access_context
    if (prepared.request_id, prepared.database_id, prepared.principal_id, prepared.database_role) != (
            analysis.intent.request_id, analysis.intent.database_id, access.principal_id, access.database_role):
        raise GenerationBoundaryError('Prepared snapshot is bound to another request or principal')
    requirement_ids = tuple(x.requirement_id for x in analysis.required_evidence_obligations)
    identity = {'snapshot_json': prepared.snapshot_json, 'principal_id': prepared.principal_id,
                'database_role': prepared.database_role, 'requirement_ids': requirement_ids,
                'access_policy_version': prepared.access_policy_version}
    return BaselineGenerationBundle(
        bundle_id='B5-' + sha256(_json(identity).encode()).hexdigest(),
        snapshot_id=prepared.snapshot_id, request_id=prepared.request_id, database_id=prepared.database_id,
        principal_id=prepared.principal_id, database_role=prepared.database_role,
        requirement_ids=requirement_ids, snapshot_json=prepared.snapshot_json,
        access_policy_version=prepared.access_policy_version)


def require_validated_bundle(
    analysis: QueryAnalysisResult, result: EEVAResult,
) -> ValidatedEvidenceBundle:
    """Production/B6 admission using the actual server-owned EEVA result.

    Call with analysis and result from the SAME clarification session. These are
    trusted internal objects, not an authentication mechanism for client JSON.
    """
    _check_analysis(analysis)
    bundle = result.validated_evidence_bundle
    if result.decision != Decision.GENERATE or bundle is None:
        raise GenerationBoundaryError('EEVA did not approve generation')
    snapshot = generation_snapshot(bundle, analysis.intent)
    access = analysis.access_context
    if (bundle.principal_id, bundle.database_role) != (access.principal_id, access.database_role):
        raise GenerationBoundaryError('Validated bundle access context mismatch')
    if (result.snapshot_id, result.request_id, result.database_id) != (
            snapshot.snapshot_id, snapshot.request_id, snapshot.database_id):
        raise GenerationBoundaryError('EEVA result/bundle identity mismatch')
    if bundle.requirement_ids != tuple(x.requirement_id for x in analysis.required_evidence_obligations):
        raise GenerationBoundaryError('Validated bundle requirements differ from the analysis')
    return bundle


def generation_snapshot(bundle: GenerationEvidenceBundle, intent: QueryIntent) -> EvidenceSnapshot:
    """Common format/identity checks, not a second EEVA evidence gate."""
    if precheck_query_intent(intent).decision != PrecheckDecision.ACCEPT:
        raise GenerationBoundaryError('Unsupported requests cannot enter generation in either mode')
    if not isinstance(bundle, GenerationEvidenceBundle):
        raise GenerationBoundaryError('Object does not implement the generation bundle interface')
    if not all(isinstance(getattr(bundle, field), str) and getattr(bundle, field).strip() for field in (
            'bundle_id', 'snapshot_id', 'request_id', 'database_id', 'principal_id', 'database_role')):
        raise GenerationBoundaryError('Generation bundle identity is incomplete')
    snapshot = bundle.evidence_snapshot()
    if not isinstance(snapshot, EvidenceSnapshot):
        raise GenerationBoundaryError('Bundle must return a typed evidence snapshot')
    if (bundle.request_id, bundle.database_id) != (intent.request_id, intent.database_id):
        raise GenerationBoundaryError('Intent/bundle identity mismatch')
    if (snapshot.snapshot_id, snapshot.request_id, snapshot.database_id) != (
            bundle.snapshot_id, bundle.request_id, bundle.database_id):
        raise GenerationBoundaryError('Bundle/snapshot identity mismatch')
    if len(set(snapshot.evidence_item_ids)) != len(snapshot.evidence_item_ids):
        raise GenerationBoundaryError('Duplicate evidence IDs')
    return snapshot
