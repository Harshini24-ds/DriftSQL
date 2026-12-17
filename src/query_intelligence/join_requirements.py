"""Discover route obligations before retrieval; EEVA still validates every fact.

This is a common QIM/R(q) step for B5 and B6, not generation-time join approval.
Only unique shortest strict routes are expanded. Ambiguity stays unresolved.
"""
from hashlib import sha256
from itertools import combinations

from src.contracts.evidence import EvidenceType
from src.query_intelligence.obligations import EvidenceObligation, EXPECTED_SOURCE_TYPES, RECOVERY_ACTIONS
from src.query_intelligence.pipeline import QueryAnalysisResult
from src.query_intelligence.precheck import PrecheckDecision
from src.query_intelligence.routes import candidate_relationships as _relations, unique_shortest_route as _unique_route


def expand_join_requirements(analysis: QueryAnalysisResult, catalog: dict, *, max_search_steps: int = 4096) -> QueryAnalysisResult:
    """Require intermediate tables, key schemas and key access before EEVA.

    catalog is a server-owned candidate catalog, not a client assertion or a
    substitute for source validation. No permission/authority/freshness decision
    is made here. The original requested intent entities are preserved.
    """
    if analysis.precheck.decision != PrecheckDecision.ACCEPT or len(set(analysis.intent.entities)) < 2:
        return analysis
    if not 1 <= max_search_steps <= 100_000:
        raise ValueError('Invalid route search budget')
    relationships = _relations(catalog)
    strict = tuple(x for x in relationships if x[3] == 'STRICT_VERIFIED')
    obligations = {(x.evidence_type, x.target): x for x in analysis.required_evidence_obligations}
    selected, unresolved = set(), list(analysis.intent.unresolved_terms)
    for left, right in combinations(analysis.intent.entities, 2):
        direct = tuple(x for x in relationships if set(x[:2]) == {left, right})
        if direct:
            selected.update(direct)
            continue
        route, problem = _unique_route(left, right, strict, max_search_steps)
        if route is None:
            unresolved.append(f'join_route_{problem}:{left}->{right}')
            continue
        selected.update(route)
        # Replace the impossible direct-pair obligation with actual path edges.
        for key in list(obligations):
            if key[0] == EvidenceType.RELATIONSHIP and set(key[1].split(' -> ')) == {left, right}:
                del obligations[key]

    def add(kind, target, constraint, reason):
        key = (kind, target)
        if key in obligations:
            old = obligations[key]
            if kind == EvidenceType.PERMISSION and constraint == 'role_allows_join_key_read':
                obligations[key] = old.model_copy(update={'constraint_type': constraint, 'reason': reason})
            return
        digest = sha256(f'{kind.value}:{target}'.encode()).hexdigest()[:12]
        obligations[key] = EvidenceObligation(
            requirement_id=f'REQ-{analysis.intent.request_id}-{kind.value}-{digest}',
            request_id=analysis.intent.request_id, database_id=analysis.intent.database_id,
            evidence_type=kind, target=target, mandatory=True, expected_source_types=EXPECTED_SOURCE_TYPES[kind],
            constraint_type=constraint, recovery_actions=RECOVERY_ACTIONS[kind], reason=reason)

    for child, parent, pairs, kind in sorted(selected):
        for table in (child, parent):
            add(EvidenceType.SCHEMA, table, 'entity_exists', 'Confirm this requested or intermediate route table exists.')
            add(EvidenceType.PERMISSION, table, 'role_allows_access', 'Confirm access to this route table.')
            add(EvidenceType.DOCUMENT, table.rsplit('.', 1)[0], 'applicable_dataset_rules', 'Check rules for the route dataset.')
        for left_key, right_key in pairs:
            for table, column in ((child, left_key), (parent, right_key)):
                target = f'{table}.{column}'
                add(EvidenceType.SCHEMA, target, 'field_exists', 'Confirm the route key exists with a known type.')
                add(EvidenceType.PERMISSION, target, 'role_allows_join_key_read', 'Confirm access to this route key.')
        if not any(key[0] == EvidenceType.RELATIONSHIP and set(key[1].split(' -> ')) == {child, parent}
                   for key in obligations):
            add(EvidenceType.RELATIONSHIP, f'{child} -> {parent}',
                'join_relationship' if kind == 'STRICT_VERIFIED' else 'non_strict_lookup_relationship',
                'Require this explicit edge of the candidate route to pass EEVA.')
    return analysis.model_copy(update={
        'intent': analysis.intent.model_copy(update={'unresolved_terms': tuple(dict.fromkeys(unresolved))}),
        'required_evidence_obligations': tuple(obligations.values())})
