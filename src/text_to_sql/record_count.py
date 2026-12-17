"""Propose an explicit record-count correction; full validation remains mandatory."""
from hashlib import sha256
import json

from sqlglot import exp
from src.contracts.evidence import EvidenceType
from src.contracts.generation import generation_snapshot
from src.text_to_sql.models import SQLDerivation


def _hash(value):
    return sha256(value.encode('utf-8')).hexdigest()


def _identity(derivation, sql):
    value={'derivation':derivation.model_dump(mode='json'),'sql':sql}
    return 'SQL-DERIVED-'+_hash(json.dumps(value,sort_keys=True,separators=(',',':')))


def record_count_sql(source_sql, intent, bundle, plan):
    """Replace one unsupplied counted-entity column in a plain INNER-join count.

    Only the COUNT operand changes. No table, key, filter, grouping, permission
    or evidence fact is inferred. The validator must still prove the resulting
    COUNT(*) preserves row grain, and complete every ordinary Stage-2 check.
    """
    if intent.operation!='aggregate' or intent.aggregation!='count' or not plan.edges:
        return None
    reached={intent.entities[0]}
    while True:
        previous=len(reached)
        for edge in plan.edges:
            if edge.relationship_type!='STRICT_VERIFIED': return None
            if edge.child_table in reached: reached.add(edge.parent_table)
        if len(reached)==previous: break
    if reached!=set(plan.tables): return None
    # Delayed import avoids a validator/generation import cycle. It also keeps
    # the normal read-only AST allowlist in force for the original model SQL.
    from src.sql_validation.validator import parse_readonly
    tree=parse_readonly(source_sql)
    if tree.args.get('with_') or len(list(tree.find_all(exp.Select)))!=1:
        return None
    joins=tree.args.get('joins') or []
    if not joins or any(join.side or (join.kind or '').upper() not in {'','INNER'} for join in joins):
        return None
    aggregates=[]
    for projection in tree.selects:
        node=projection
        while isinstance(node,(exp.Alias,exp.Paren)): node=node.this
        if isinstance(node,exp.Dot): node=node.expression
        if isinstance(node,exp.Count) or isinstance(node,exp.Anonymous) and node.name.upper()=='COUNT':
            aggregates.append(node)
    if len(aggregates)!=1:
        return None
    count=aggregates[0]
    if isinstance(count,exp.Anonymous):
        if len(count.expressions)!=1: return None
        operand=count.expressions[0]
    else:
        if count.expressions: return None
        operand=count.this
    if not isinstance(operand,exp.Column) or not operand.table or operand.catalog:
        return None
    aliases={table.alias_or_name:f'{table.db}.{table.name}' for table in tree.find_all(exp.Table)}
    owner=aliases.get(operand.table)
    if owner!=intent.entities[0] or operand.db and operand.db!=owner.rsplit('.',1)[0]:
        return None
    # Do not hide another use of the same absent field outside this operand.
    if sum(column.name==operand.name for column in tree.find_all(exp.Column))!=1:
        return None
    snapshot=generation_snapshot(bundle,intent)
    supplied={f"{item.value['schema']}.{item.value['table']}.{item.value['column']}"
        for item in snapshot.evidence_items if item.type==EvidenceType.SCHEMA
        and isinstance(item.value,dict) and item.value.get('kind')=='column'}
    if f'{owner}.{operand.name}' in supplied:
        return None
    if isinstance(count,exp.Anonymous): count.set('expressions',[exp.Star()])
    else: count.set('this',exp.Star())
    return tree.sql(dialect='postgres',comments=False)


def derive_record_count(candidate, intent, bundle, plan):
    """Keep the original raw model response and add traceable derivation data."""
    if candidate.derivation is not None:
        return None
    try:
        sql=record_count_sql(candidate.sql,intent,bundle,plan)
    except (ValueError,KeyError,TypeError):
        return None
    if sql is None:
        return None
    derivation=SQLDerivation(rule='record-count-v1',source_candidate_id=candidate.candidate_id,
        source_sql_sha256=_hash(candidate.sql))
    return candidate.model_copy(update={'candidate_id':_identity(derivation,sql),
        'sql':sql,'derivation':derivation})


def response_matches_candidate(candidate, intent, bundle, plan):
    """Recompute a claimed derivation instead of trusting its label or SQL."""
    source=json.loads(candidate.raw_response_json)['sql']
    if candidate.derivation is None:
        return source==candidate.sql
    return (candidate.derivation.source_sql_sha256==_hash(source)
        and record_count_sql(source,intent,bundle,plan)==candidate.sql
        and candidate.candidate_id==_identity(candidate.derivation,candidate.sql))
