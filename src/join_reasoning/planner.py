"""Bounded relationship-graph planning using only the supplied evidence bundle.

The same implementation serves B5 and B6. EEVA remains responsible for source
authority validation, currentness, conflicts, coverage and permissions. Authority
numbers here only rank otherwise structurally usable paths, identically in B5/B6.
"""
from __future__ import annotations

from enum import Enum
from hashlib import sha256
from itertools import combinations
import json
import re

from pydantic import BaseModel, ConfigDict, Field

from src.contracts.evidence import EvidenceItem, EvidenceType
from src.contracts.generation import GenerationEvidenceBundle, generation_snapshot
from src.query_intelligence.models import QueryIntent

PLANNER_VERSION = 'join-planner-v1'
_IDENTIFIER = re.compile(r'[A-Za-z_][A-Za-z0-9_$]*\Z')


class JoinStatus(str, Enum):
    READY = 'READY'
    NO_PATH = 'NO_PATH'
    AMBIGUOUS = 'AMBIGUOUS'
    INVALID_RELATIONSHIP = 'INVALID_RELATIONSHIP'
    INVALID_INTENT = 'INVALID_INTENT'
    LOOKUP_REQUIRES_STRATEGY = 'LOOKUP_REQUIRES_STRATEGY'
    SEARCH_LIMIT = 'SEARCH_LIMIT'


class RelationshipReference(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    evidence_id: str
    source: str
    source_version: str
    provenance_id: str
    authority_level: int


class JoinEdge(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    edge_id: str
    child_table: str
    child_columns: tuple[str, ...]
    parent_table: str
    parent_columns: tuple[str, ...]
    relationship_type: str
    references: tuple[RelationshipReference, ...]

    @property
    def authority_rank(self) -> int:
        return max(x.authority_level for x in self.references)

    @property
    def column_pairs(self) -> tuple[tuple[str, str], ...]:
        return tuple((f'{self.child_table}.{left}', f'{self.parent_table}.{right}')
                     for left, right in zip(self.child_columns, self.parent_columns, strict=True))


class JoinPlan(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    plan_id: str
    planner_version: str = PLANNER_VERSION
    status: JoinStatus
    bundle_id: str
    snapshot_id: str
    request_id: str
    database_id: str
    intent_sha256: str
    requested_tables: tuple[str, ...]
    tables: tuple[str, ...]
    edges: tuple[JoinEdge, ...] = ()
    alternatives: tuple[tuple[str, ...], ...] = ()
    candidates_examined: int = Field(ge=0)
    explanation: str

    @property
    def ready(self) -> bool:
        return self.status == JoinStatus.READY


def _encoded(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


def _table(name, scope):
    if not isinstance(name, str):
        raise ValueError('Table name is not text')
    parts = name.split('.') if '.' in name else [scope, name]
    if len(parts) != 2 or not all(isinstance(x, str) and _IDENTIFIER.fullmatch(x) for x in parts):
        raise ValueError('Expected a schema-qualified table identifier')
    return '.'.join(parts)


def _edge(item: EvidenceItem) -> JoinEdge:
    value = item.value
    if not isinstance(value, dict):
        raise ValueError('Relationship value is not an object')
    child, parent = (_table(value[name], item.scope) for name in ('child_table', 'parent_table'))
    if child == parent:
        raise ValueError('Self joins require an explicit alias contract')
    columns = []
    for key in ('child_columns', 'parent_columns'):
        names = value[key]
        if (not isinstance(names, (list, tuple)) or not names
                or not all(isinstance(x, str) and _IDENTIFIER.fullmatch(x) for x in names)
                or len(set(names)) != len(names)):
            raise ValueError('Invalid relationship columns')
        columns.append(tuple(names))
    if len(columns[0]) != len(columns[1]):
        raise ValueError('Composite relationship key lengths differ')
    kind = value['relationship_type']
    if kind not in {'STRICT_VERIFIED', 'NON_STRICT_LOOKUP'}:
        raise ValueError('Unknown relationship type')
    # Canonicalize the order of composite predicate pairs, not FK direction.
    pairs = sorted(zip(*columns, strict=True))
    identity = {'child_table': child, 'parent_table': parent,
                'child_columns': tuple(x[0] for x in pairs),
                'parent_columns': tuple(x[1] for x in pairs), 'relationship_type': kind}
    return JoinEdge(
        edge_id='EDGE-' + sha256(_encoded(identity).encode()).hexdigest(), **identity,
        references=(RelationshipReference(evidence_id=item.evidence_id, source=item.source,
                    source_version=item.source_version, provenance_id=item.provenance_id,
                    authority_level=item.authority_level),))


def _component(start: str, edges: tuple[JoinEdge, ...]) -> set[str]:
    reached = {start}
    while True:
        old_size = len(reached)
        for edge in edges:
            if edge.child_table in reached or edge.parent_table in reached:
                reached.update((edge.child_table, edge.parent_table))
        if len(reached) == old_size:
            return reached


def _is_tree(edges: tuple[JoinEdge, ...], requested: tuple[str, ...]) -> bool:
    parents = {table: table for table in requested}

    def find(table):
        parents.setdefault(table, table)
        while parents[table] != table:
            table = parents[table]
        return table

    for edge in edges:
        left, right = find(edge.child_table), find(edge.parent_table)
        if left == right:
            return False
        parents[left] = right
    return len({find(table) for table in parents}) == 1


def plan_joins(
    intent: QueryIntent,
    bundle: GenerationEvidenceBundle,
    *,
    max_relationships: int = 16,
    max_candidates: int = 20_000,
) -> JoinPlan:
    """Find the smallest connecting tree, then rank by edge authority metadata.

    Equal best trees produce AMBIGUOUS, never an arbitrary selected path. A
    budget-limited search cannot claim an optimal path. Non-strict lookups need
    an explicit cardinality/coverage strategy, so this version does not use them.
    A READY plan describes key equalities, not INNER/LEFT semantics or executable
    SQL. Intermediate tables must have been included in upstream R(q)/EEVA.
    """
    if not 1 <= max_relationships <= 24 or not 1 <= max_candidates <= 1_000_000:
        raise ValueError('Invalid join search budget')
    snapshot = generation_snapshot(bundle, intent)
    requested = tuple(sorted(set(intent.entities)))
    intent_hash = sha256(_encoded(intent.model_dump(mode='json')).encode()).hexdigest()
    examined = 0

    def result(status, explanation, *, edges=(), alternatives=()):
        tables = tuple(sorted(set(requested) | {table for edge in edges
                                               for table in (edge.child_table, edge.parent_table)}))
        data = dict(status=status, bundle_id=bundle.bundle_id, snapshot_id=snapshot.snapshot_id,
                    request_id=intent.request_id, database_id=intent.database_id, intent_sha256=intent_hash,
                    requested_tables=requested, tables=tables, edges=edges, alternatives=alternatives,
                    candidates_examined=examined, explanation=explanation, planner_version=PLANNER_VERSION)
        identity = {**data, 'status': status.value,
                    'edges': [edge.model_dump(mode='json') for edge in edges]}
        return JoinPlan(plan_id='JOIN-' + sha256(_encoded(identity).encode()).hexdigest(), **data)

    if not requested:
        return result(JoinStatus.INVALID_INTENT, 'No requested tables are bound to this intent.')
    try:
        for table in requested:
            if _table(table, '') != table:
                raise ValueError('Requested table is not fully qualified')
    except ValueError:
        return result(JoinStatus.INVALID_INTENT, 'Requested tables must be schema-qualified identifiers.')
    if len(requested) == 1:
        return result(JoinStatus.READY, f'Single table {requested[0]}; no relationship edge is required.')

    by_id: dict[str, JoinEdge] = {}
    for item in sorted(snapshot.evidence_items, key=lambda x: x.evidence_id):
        if item.type != EvidenceType.RELATIONSHIP:
            continue
        try:
            edge = _edge(item)
        except (KeyError, TypeError, ValueError):
            return result(JoinStatus.INVALID_RELATIONSHIP,
                          f'Relationship {item.evidence_id} cannot be represented as explicit key equalities.')
        if edge.edge_id in by_id:
            existing = by_id[edge.edge_id]
            edge = existing.model_copy(update={'references': existing.references + edge.references})
        by_id[edge.edge_id] = edge
    all_edges = tuple(by_id[key] for key in sorted(by_id))
    strict = tuple(x for x in all_edges if x.relationship_type == 'STRICT_VERIFIED')
    component = _component(requested[0], strict)
    if not set(requested) <= component:
        if set(requested) <= _component(requested[0], all_edges):
            return result(JoinStatus.LOOKUP_REQUIRES_STRATEGY,
                          'Connecting these tables requires a non-strict lookup and an explicit cardinality/coverage strategy.')
        return result(JoinStatus.NO_PATH, 'The supplied relationship evidence does not connect the requested tables.')
    edges = tuple(x for x in strict if x.child_table in component)
    # Prune irrelevant leaf branches without changing any possible minimum tree.
    while True:
        degree = {}
        for edge in edges:
            for table in (edge.child_table, edge.parent_table):
                degree[table] = degree.get(table, 0) + 1
        leaves = {t for t, count in degree.items() if count == 1 and t not in requested}
        if not leaves:
            break
        edges = tuple(x for x in edges if x.child_table not in leaves and x.parent_table not in leaves)
    if len(edges) > max_relationships:
        return result(JoinStatus.SEARCH_LIMIT, 'Relationship graph exceeds the configured exact-search bound.')

    for size in range(len(requested) - 1, min(len(edges), len(component) - 1) + 1):
        best_rank, best = None, []
        for candidate in combinations(edges, size):
            if examined >= max_candidates:
                return result(JoinStatus.SEARCH_LIMIT, 'Join candidate budget exhausted; no path was selected.')
            examined += 1
            if not _is_tree(candidate, requested):
                continue
            rank = (-min(x.authority_rank for x in candidate), -sum(x.authority_rank for x in candidate))
            if best_rank is None or rank < best_rank:
                best_rank, best = rank, [candidate]
            elif rank == best_rank:
                # Two equal best trees suffice to establish ambiguity. Search
                # still continues, because a later tree may have a better rank.
                if len(best) < 2:
                    best.append(candidate)
        if best:
            if len(best) > 1:
                alternatives = tuple(tuple(x.edge_id for x in candidate) for candidate in best)
                return result(JoinStatus.AMBIGUOUS, 'Multiple equal-ranked minimum join trees require disambiguation.',
                              alternatives=alternatives)
            chosen = best[0]
            parts = [' AND '.join(f'{left} = {right}' for left, right in edge.column_pairs)
                     + ' [' + ', '.join(f'{ref.evidence_id}@{ref.source_version}' for ref in edge.references) + ']'
                     for edge in chosen]
            return result(JoinStatus.READY, 'Relationship path: ' + '; '.join(parts), edges=chosen)
    return result(JoinStatus.NO_PATH, 'No connecting tree was found in the supplied relationship evidence.')
