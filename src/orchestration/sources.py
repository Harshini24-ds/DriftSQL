"""Approved local evidence plus current live catalog/role facts for Stage 1.

The source store is server configuration. Neither user input nor retrieved
candidate records can manufacture the independent current-source references.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from src.contracts.evidence import EvidenceType
from src.contracts.generation import prepare_initial_snapshot
from src.eeva.validation import SourceReference, ValidationContext
from src.evidence.documents import build_document_evidence
from src.evidence.glossary import build_glossary_evidence
from src.evidence.metadata import build_metadata_evidence
from src.evidence.permissions import build_verified_permission_evidence
from src.evidence.schema import build_schema_evidence, load_schema_snapshot
from src.evidence.value_facts import build_value_evidence
from src.query_intelligence.aliases import resolve_alias, AliasResolutionStatus
from src.query_intelligence.join_requirements import expand_join_requirements
from src.retrieval.direct import retrieve_direct_evidence
from src.retrieval.semantic import retrieve_semantic_evidence
from src.retrieval.snapshot import build_validation_snapshot
from src.orchestration.diagnostics import source_call

POLICY_VERSION = 'olist-approved-live-v1'
ACCESS_POLICY = 'olist-role-and-internal-evidence-v1'
SOURCE_TYPES = {
    EvidenceType.SCHEMA: 'current_schema_snapshot',
    EvidenceType.RELATIONSHIP: 'approved_relationship_evidence',
    EvidenceType.METADATA: 'approved_metadata_catalog',
    EvidenceType.GLOSSARY: 'approved_business_glossary',
    EvidenceType.DOCUMENT: 'approved_documentation',
    EvidenceType.VALUE: 'approved_value_profile',
    EvidenceType.PERMISSION: 'active_postgresql_role',
}
# These actions reread approved stores/check the active role. They never create
# source facts, approve drafts, rewrite catalogs or probe production values.
RELOAD_ACTIONS = frozenset({'retrieve_approved_metadata', 'retrieve_approved_glossary',
    'retrieve_approved_documentation', 'retrieve_approved_value_profile', 'refresh_active_role_policy'})


@dataclass(frozen=True)
class SourceFrame:
    cached_catalog: dict
    live_catalog: dict
    repository: tuple


class ApprovedOlistSources:
    def __init__(self, adapter, root):
        self.adapter, self.root = adapter, Path(root).resolve()
        self.schema_path = self.root/'artifacts/schema_snapshot.json'

    def read(self, as_of):
        cached = source_call('CACHED_SCHEMA', load_schema_snapshot, self.schema_path)
        live = source_call('LIVE_CATALOG', self.adapter.get_schema_snapshot)
        if (live['database_id'], live['schema']) != (self.adapter.database_id, self.adapter.schema):
            raise PermissionError('Catalog identity mismatch')
        metadata = self.root/'evidence/metadata.json'
        glossary = self.root/'evidence/glossary.json'
        documents = self.root/'evidence/documents'
        values = self.root/'evidence/value_profiles.json'
        repository = list(source_call('SCHEMA_EVIDENCE', build_schema_evidence, self.schema_path))
        if metadata.exists():
            repository.extend(source_call('APPROVED_METADATA', build_metadata_evidence, metadata, self.schema_path))
            if glossary.exists():
                repository.extend(source_call('APPROVED_GLOSSARY', build_glossary_evidence,
                    glossary, metadata, self.schema_path, as_of=as_of.date()))
        if documents.exists():
            repository.extend(source_call('APPROVED_DOCUMENTATION', build_document_evidence, documents, as_of=as_of))
        if values.exists():
            repository.extend(source_call('APPROVED_VALUE_PROFILE', build_value_evidence,
                values, schema_snapshot_path=self.schema_path))
        return SourceFrame(cached, live, tuple(repository))

    def expand(self, analysis, frame):
        # Preserve genuine ambiguity for EEVA instead of choosing a candidate.
        obligations = []
        for obligation in analysis.required_evidence_obligations:
            if obligation.evidence_type in {EvidenceType.SCHEMA, EvidenceType.METADATA,
                                           EvidenceType.GLOSSARY, EvidenceType.PERMISSION}:
                resolution = resolve_alias(obligation.target, frame.repository)
                if resolution.status == AliasResolutionStatus.MATCHED:
                    obligation = obligation.model_copy(update={'target': resolution.candidates[0].target})
            obligations.append(obligation)
        expanded = analysis.model_copy(update={'required_evidence_obligations': tuple(obligations)})
        return expand_join_requirements(expanded, frame.live_catalog)

    def retrieve(self, analysis, repository):
        """Actual direct + bounded semantic retrieval, overridable by server adapters."""
        result = retrieve_direct_evidence(analysis.required_evidence_obligations, repository)
        if not result.complete:
            return result
        query = ' '.join((*analysis.intent.entities, *analysis.intent.measures, *analysis.intent.dimensions, *analysis.intent.projections,
            *(str(f.value) for f in analysis.intent.filters)))
        by_id = {item.evidence_id: item for item in result.evidence_items}
        for match in retrieve_semantic_evidence(query, repository, database_id=analysis.intent.database_id, top_k=5):
            by_id.setdefault(match.evidence_item.evidence_id, match.evidence_item)
        return result.model_copy(update={'evidence_items': tuple(by_id.values())})

    def projectable_columns(self, analysis, frame):
        """Offer only currently readable columns, not permission assertions."""
        selected = []
        for table in frame.cached_catalog['tables']:
            owner = f"{frame.cached_catalog['schema']}.{table['table_name']}"
            if owner not in analysis.intent.entities or self.adapter.can_select(owner) is not True:
                continue
            for column in table['columns']:
                if self.adapter.can_select(owner, column['column_name']) is True:
                    selected.append(owner+'.'+column['column_name'])
        return tuple(selected)

    def prepare(self, analysis, frame):
        adapter = self.adapter
        if (analysis.intent.database_id, analysis.access_context.database_role) != (adapter.database_id, adapter.database_role):
            raise PermissionError('Request/adapter identity mismatch')
        checked = {}

        def allowed_target(target):
            if target not in checked:
                parts = target.split('.')
                if len(parts) not in {2, 3} or parts[0] != adapter.schema:
                    checked[target] = False
                else:
                    value = adapter.can_select('.'.join(parts[:2]), parts[2] if len(parts) == 3 else None)
                    if type(value) is not bool:
                        raise PermissionError('Privilege checks require explicit boolean decisions')
                    checked[target] = value
            return checked[target]

        decisions = {o.target: allowed_target(o.target) for o in analysis.required_evidence_obligations
                     if o.evidence_type == EvidenceType.PERMISSION}
        permission_items = build_verified_permission_evidence(tuple(o for o in analysis.required_evidence_obligations
            if o.evidence_type == EvidenceType.PERMISSION and decisions[o.target]),
            database_id=adapter.database_id, database_role=adapter.database_role)
        approved = (*frame.repository, *permission_items)
        # Required denial reaches EEVA without retrieving or exposing protected facts.
        retrieved = self.retrieve(analysis, () if any(v is False for v in decisions.values()) else approved)
        snapshot = build_validation_snapshot(analysis, retrieved, freshness_policy_version=POLICY_VERSION,
            schema_snapshot_path=self.schema_path)

        def can_read(item):
            if item.database_id != adapter.database_id or item.access_label != 'internal':
                return False
            value = item.value if isinstance(item.value, dict) else {}
            if item.type == EvidenceType.RELATIONSHIP:
                for side in ('child', 'parent'):
                    table = value.get(side+'_table', '')
                    table = table if '.' in table else adapter.schema+'.'+table
                    if not allowed_target(table): return False
                    if any(not allowed_target(table+'.'+column) for column in value.get(side+'_columns', ())):
                        return False
                return True
            target = value.get('target', item.scope)
            if item.type == EvidenceType.SCHEMA:
                target = item.key
            # Dataset documentation is covered by the server's internal-evidence policy.
            if item.type == EvidenceType.DOCUMENT and target == adapter.schema:
                return True
            return isinstance(target, str) and allowed_target(target)

        prepared = prepare_initial_snapshot(analysis, snapshot, can_read_evidence=can_read,
            access_policy_version=ACCESS_POLICY)
        visible = prepared.evidence_snapshot()
        identities = {(item.source, item.provenance_id, item.type, item.key) for item in visible.evidence_items}
        references = tuple(SourceReference(source=item.source, provenance_id=item.provenance_id,
            evidence_type=item.type, key=item.key, source_type=SOURCE_TYPES[item.type],
            current_version=item.source_version, current_content_hash=item.content_hash,
            scope=item.scope, access_label=item.access_label, authority_level=item.authority_level,
            effective_from=item.effective_from, effective_to=item.effective_to,
            schema_hash=None if item.type in {EvidenceType.DOCUMENT, EvidenceType.PERMISSION}
                        else frame.cached_catalog['schema_hash'])
            for item in approved if (item.source, item.provenance_id, item.type, item.key) in identities)
        context = ValidationContext(request_id=analysis.intent.request_id, database_id=adapter.database_id,
            database_role=adapter.database_role, schema_hash=frame.live_catalog['schema_hash'],
            freshness_policy_version=POLICY_VERSION, evaluated_at=datetime.now(timezone.utc),
            sources=references, permission_decisions=decisions, allowed_access_labels=frozenset({'internal'}),
            available_recovery_actions=RELOAD_ACTIONS)
        return prepared, context
