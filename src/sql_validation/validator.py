"""Conservative PostgreSQL AST checks followed by optional trusted live checks.

No EEVA authority/freshness/conflict rules run here. Parsing alone is insufficient:
identifiers, key joins, scalar filters, aggregation/grain and live access matter.
"""
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import sqlglot
from sqlglot import exp
from sqlglot.errors import OptimizeError, ParseError, SchemaError, TokenError
from sqlglot.optimizer.normalize_identifiers import normalize_identifiers
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import Scope, traverse_scope
from sqlglot.schema import MappingSchema
from src.contracts.evidence import EvidenceType
from src.contracts.generation import generation_snapshot
from src.sql_validation.models import DiagnosticCode as Code, SQLDiagnostic, SQLValidationResult
from src.text_to_sql.record_count import response_matches_candidate

VALIDATOR_VERSION='postgres-ast-validator-v4'
_FUNCTIONS={'COUNT','SUM','AVG','MIN','MAX','CAST','COALESCE','NULLIF','ABS','ROUND','LOWER','UPPER','TRIM'}
_SYNTAX={'CAST','COALESCE','NULLIF','TRIM'}
_NODES={'select','with','cte','from','table','tablealias','identifier','column','alias','join','where',
    'and','or','having','paren','eq','neq','gt','gte','lt','lte','literal','null','boolean','not','is','between',
    'group','order','ordered','star','distinct','add','sub','mul','div','mod','neg','datatype','datatypeparam','var','dot','tuple'}
_CAST_TYPES={'SMALLINT','INT','BIGINT','DECIMAL','FLOAT','DOUBLE','BOOLEAN','TEXT','VARCHAR','CHAR','DATE','TIMESTAMP','TIMESTAMPTZ'}
def _json(value): return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False)
def _hash(value): return sha256(value.encode('utf-8')).hexdigest()
def _function(node):
    if node.key in _NODES: return None
    if isinstance(node,exp.Anonymous): return node.name.upper()
    return node.sql_name().upper() if isinstance(node,exp.Func) else None

class SQLProfileError(ValueError):
    def __init__(self,code,message,recoverable=False):
        self.diagnostic=SQLDiagnostic(code=code,message=message,recoverable=recoverable)
        super().__init__(message)

def parse_readonly(sql):
    if not isinstance(sql,str) or not sql.strip() or len(sql)>65536:
        raise SQLProfileError(Code.PARSE_ERROR,'SQL must contain one bounded statement.',True)
    try:
        statements=[x for x in sqlglot.parse(sql,read='postgres',error_level=sqlglot.ErrorLevel.RAISE) if x is not None]
    except (ParseError,TokenError,RecursionError,ValueError) as exc:
        raise SQLProfileError(Code.PARSE_ERROR,'PostgreSQL parse failed: '+str(exc)[:300],True) from exc
    if len(statements)!=1 or not isinstance(statements[0],exp.Select):
        raise SQLProfileError(Code.STATEMENT_NOT_ALLOWED,'Exactly one SELECT or non-recursive WITH...SELECT is required.')
    tree=statements[0]; nodes=list(tree.walk())
    if len(nodes)>4096 or any(x.depth>64 for x in nodes):
        raise SQLProfileError(Code.UNSUPPORTED_SQL_PROFILE,'SQL exceeds the AST complexity bound.')
    for node in nodes:
        if isinstance(node,exp.Select) and (not node.expressions or node.args.get('into') or node.args.get('locks')):
            raise SQLProfileError(Code.STATEMENT_NOT_ALLOWED,'Empty SELECT, INTO and row locks are forbidden.')
        if isinstance(node,exp.With) and node.args.get('recursive'):
            raise SQLProfileError(Code.UNSUPPORTED_SQL_PROFILE,'Recursive CTEs are unsupported.')
        if isinstance(node,exp.Func) and node.key not in _NODES:
            if _function(node) not in _FUNCTIONS:
                raise SQLProfileError(Code.FUNCTION_NOT_ALLOWED,'Function is not allowlisted: '+str(_function(node)))
        elif node.key not in _NODES:
            code=Code.STATEMENT_NOT_ALLOWED if isinstance(node,(exp.DDL,exp.DML)) else Code.UNSUPPORTED_SQL_PROFILE
            raise SQLProfileError(code,'Unsupported SQL construct: '+node.key)
        if isinstance(node,exp.Dot) and not (isinstance(node.this,exp.Identifier) and node.this.name=='pg_catalog'
                and isinstance(node.expression,exp.Func) and _function(node.expression) in _FUNCTIONS-_SYNTAX):
            raise SQLProfileError(Code.FUNCTION_NOT_ALLOWED,'Only allowlisted pg_catalog function qualification is supported.')
        if isinstance(node,exp.Cast) and getattr(node.args['to'].this,'value',None) not in _CAST_TYPES:
            raise SQLProfileError(Code.UNSUPPORTED_SQL_PROFILE,'Unsupported cast target.')
        if isinstance(node,exp.Star):
            parent=node.parent
            # SQLGlot parses COUNT(*) as Count, but pg_catalog.COUNT(*) as
            # Dot(pg_catalog, Anonymous(COUNT)). Both must round-trip through
            # the preflight/executor parser. Only the sole direct COUNT operand
            # may be a star; projection/table stars and other functions stay blocked.
            count_star=(isinstance(parent,exp.Count) and parent.this is node and not parent.expressions) or (
                isinstance(parent,exp.Anonymous) and _function(parent)=='COUNT'
                and len(parent.expressions)==1 and parent.expressions[0] is node)
            if not count_star:
                raise SQLProfileError(Code.COLUMN_NOT_FOUND,'Use explicit approved columns; only COUNT(*) may use a wildcard.',True)
    for select in tree.find_all(exp.Select):
        if select.args.get('limit') or select.args.get('offset'):
            raise SQLProfileError(Code.UNSUPPORTED_SQL_PROFILE,'LIMIT/OFFSET requires an explicit intent contract.')
        if select.args.get('having') or select.args.get('distinct'):
            raise SQLProfileError(Code.AGGREGATION_MISMATCH,'Unrequested DISTINCT/HAVING changes query meaning.',True)
    return normalize_identifiers(tree,dialect='postgres')

def builtin_functions(tree):
    """Force callable builtins into pg_catalog, avoiding user-defined overloads."""
    tree=tree.copy()
    for node in list(tree.find_all(exp.Func)):
        if _function(node) in _FUNCTIONS-_SYNTAX and not isinstance(node.parent,exp.Dot):
            node.replace(exp.Dot(this=exp.to_identifier('pg_catalog'),expression=node.copy()))
    return tree

def _unwrap(node):
    while isinstance(node,(exp.Alias,exp.Paren)): node=node.this
    return node
def _operand(node):
    if isinstance(node,exp.Anonymous):
        if len(node.expressions)!=1: raise ValueError('Aggregate needs exactly one operand')
        return node.expressions[0]
    if node.expressions: raise ValueError('Aggregate needs exactly one operand')
    return node.this
def _and_terms(node):
    node=_unwrap(node)
    return _and_terms(node.this)+_and_terms(node.expression) if isinstance(node,exp.And) else [node]
def _resolve(scope,column):
    column=_unwrap(column)
    if not isinstance(column,exp.Column) or not column.table: raise ValueError('Expected a resolved physical column')
    source=scope.sources.get(column.table)
    if isinstance(source,exp.Table): return f'{source.db}.{source.name}.{column.name}'
    if isinstance(source,Scope):
        matches=[x for x in source.expression.selects if x.alias_or_name==column.name]
        if len(matches)==1: return _resolve(source,_unwrap(matches[0]))
    raise ValueError('Column lineage is outside the transparent CTE profile')
def _literal(node):
    node=_unwrap(node)
    if isinstance(node,exp.Cast):
        if getattr(node.args['to'].this,'value',None) not in {'DATE','TIMESTAMP','TIMESTAMPTZ'}: raise ValueError('Unsupported filter literal cast')
        return _literal(node.this)
    if isinstance(node,exp.Literal): return ('text',node.this) if node.is_string else ('number',Decimal(node.this))
    if isinstance(node,exp.Neg):
        kind,value=_literal(node.this)
        if kind!='number': raise ValueError('Invalid negative literal')
        return kind,-value
    if isinstance(node,exp.Boolean): return 'boolean',node.this
    if isinstance(node,exp.Null): return 'null',None
    raise ValueError('Filter operand must be a scalar literal')
def _expected(value):
    if value is None: return 'null',None
    if isinstance(value,bool): return 'boolean',value
    if isinstance(value,(int,float,Decimal)): return 'number',Decimal(str(value))
    if isinstance(value,str): return 'text',value
    raise ValueError('Unsupported intent filter value')
def _predicates(scope,node):
    node=_unwrap(node)
    if isinstance(node,exp.Between):
        return {(_resolve(scope,node.this),'>=',_literal(node.args['low'])),(_resolve(scope,node.this),'<=',_literal(node.args['high']))}
    inverted=isinstance(node,exp.Not)
    if inverted: node=_unwrap(node.this)
    op={exp.EQ:'=',exp.NEQ:'!=',exp.GT:'>',exp.GTE:'>=',exp.LT:'<',exp.LTE:'<=',exp.Is:'is'}.get(type(node))
    if op is None: raise ValueError('Only conjunctive scalar comparisons are supported')
    left,right=_unwrap(node.this),_unwrap(node.expression)
    if not isinstance(left,exp.Column):
        left,right=right,left;op={'<':'>','<=':'>=','>':'<','>=':'<='}.get(op,op)
    value=_literal(right)
    if op=='is' and value[0]!='null': raise ValueError('Only IS NULL is supported')
    if inverted: op={'=':'!=','!=':'=','>':'<=','>=':'<','<':'>=','<=':'>','is':'is not'}[op]
    return {(_resolve(scope,left),op,value)}

def validate_candidate(candidate,intent,bundle,plan,*,environment=None):
    diagnostics=[];checks=[];tables=set();columns=set();normalized=None;live=False;live_attempted=False
    def fail(code,message,recoverable=True): diagnostics.append(SQLDiagnostic(code=code,message=message,recoverable=recoverable))
    def result():
        data=dict(validator_version=VALIDATOR_VERSION,status='FAIL' if diagnostics else ('PASS' if live else 'STRUCTURAL_PASS'),
            candidate_id=candidate.candidate_id,request_id=intent.request_id,database_id=intent.database_id,bundle_id=bundle.bundle_id,
            join_plan_id=plan.plan_id,source_sql_sha256=_hash(candidate.sql),normalized_ast_sha256=_hash(normalized) if normalized else None,
            normalized_sql=normalized,diagnostics=tuple(diagnostics),referenced_tables=tuple(sorted(tables)),
            referenced_columns=tuple(sorted(columns)),checks_completed=tuple(checks),live_checks_performed=live_attempted)
        identity={**data,'diagnostics':[x.model_dump(mode='json') for x in diagnostics]}
        return SQLValidationResult(validation_id='VAL-'+_hash(_json(identity)),**data)
    try:
        snapshot=generation_snapshot(bundle,intent)
        intent_hash=_hash(_json(intent.model_dump(mode='json')))
        expected=(intent.request_id,intent.database_id,bundle.bundle_id,bundle.snapshot_id,plan.plan_id,intent_hash)
        actual=(candidate.request_id,candidate.database_id,candidate.bundle_id,candidate.snapshot_id,candidate.join_plan_id,candidate.intent_sha256)
        if (actual!=expected or not plan.ready or plan.bundle_id!=bundle.bundle_id or plan.intent_sha256!=intent_hash
                or plan.snapshot_id!=bundle.snapshot_id or not response_matches_candidate(candidate,intent,bundle,plan)):
            raise ValueError('Candidate, plan, intent or recorded model response does not match')
        checks.append('CONTEXT_BINDING')
        if candidate.derivation is not None:
            checks.append('RECORD_COUNT_DERIVATION')
    except (ValueError,KeyError,TypeError) as exc:
        fail(Code.CONTEXT_MISMATCH,str(exc)[:300],False);return result()
    try:
        tree=parse_readonly(candidate.sql);checks.append('READONLY_AST_PROFILE')
        normalized=builtin_functions(tree).sql(dialect='postgres',comments=False)
    except SQLProfileError as exc:
        diagnostics.append(exc.diagnostic);return result()
    fields={};nullable={};schema={}
    for item in snapshot.evidence_items:
        if item.type!=EvidenceType.SCHEMA or not isinstance(item.value,dict): continue
        value=item.value
        if value.get('kind') not in {'table','column'}: continue
        namespace=schema.setdefault(value['schema'],{}).setdefault(value['table'],{})
        if value['kind']=='column':
            target=f"{value['schema']}.{value['table']}.{value['column']}"
            fields[target]=value['data_type'];nullable[target]=value.get('is_nullable');namespace[value['column']]='UNKNOWN'
    for namespace in schema.values():
        for name,cols in namespace.items():
            if not cols: namespace[name]={'__driftsql_no_columns__':'UNKNOWN'}
    ctes={cte.alias for cte in tree.find_all(exp.CTE)}
    for table in tree.find_all(exp.Table):
        if not isinstance(table.this,exp.Identifier) or table.catalog:
            fail(Code.TABLE_NOT_FOUND,'Only bound physical tables and transparent CTEs are supported.',False);return result()
        if not table.db and table.name in ctes: continue
        if not table.db:
            matches=[name for name in plan.tables if name.rsplit('.',1)[1]==table.name]
            if len(matches)!=1:
                fail(Code.TABLE_NOT_FOUND,'Unqualified table is not unique in the join plan.');return result()
            table.set('db',exp.to_identifier(matches[0].rsplit('.',1)[0]))
        if f'{table.db}.{table.name}' not in plan.tables:
            fail(Code.TABLE_NOT_FOUND,'Table is outside the bound join plan.',False);return result()
    try:
        tree=qualify(tree,dialect='postgres',schema=MappingSchema(schema,dialect='postgres',normalize=False),
                     quote_identifiers=False,identify=False,expand_stars=False)
        normalized=builtin_functions(tree).sql(dialect='postgres',comments=False)
        scopes=list(traverse_scope(tree));root=scopes[-1];reachable=set()
        def visit(scope):
            if id(scope) in reachable: return
            reachable.add(id(scope))
            for _,source in scope.selected_sources.values():
                if isinstance(source,Scope): visit(source)
        visit(root)
        if any(id(scope) not in reachable for scope in scopes): raise ValueError('Unused CTEs are unsupported')
        for scope in scopes:
            if scope is root:
                names=[x.alias_or_name for x in scope.expression.selects]
                if len(set(names))!=len(names):
                    fail(Code.AGGREGATION_MISMATCH,'Duplicate output column names would lose fields in dictionary results.');return result()
            if scope is not root:
                if scope.expression.args.get('group') or any(isinstance(x,exp.AggFunc) for x in scope.expression.walk()):
                    raise ValueError('CTEs cannot preaggregate the requested rows')
                if not all(isinstance(_unwrap(x),exp.Column) for x in scope.expression.selects):
                    raise ValueError('CTEs must expose physical columns directly')
            for _,source in scope.selected_sources.values():
                if isinstance(source,exp.Table): tables.add(f'{source.db}.{source.name}')
            for column in scope.columns:
                target=_resolve(scope,column)
                if target not in fields:
                    fail(Code.COLUMN_NOT_FOUND,'Column is not supplied by the bundle: '+target);return result()
                columns.add(target)
        if tables!=set(plan.tables):
            fail(Code.TABLE_NOT_FOUND,'SQL tables differ from the supplied join plan.');return result()
        checks.append('IDENTIFIERS_AND_CTE_LINEAGE')
    except (OptimizeError,SchemaError,ValueError,KeyError,IndexError) as exc:
        fail(Code.COLUMN_NOT_FOUND,'Column/scope resolution failed: '+str(exc)[:300]);return result()
    expected_edges={frozenset(frozenset(pair) for pair in edge.column_pairs) for edge in plan.edges}
    observed=[];inner_keys=set();left_nullable=set();has_outer=False
    try:
        for scope in scopes:
            for join in scope.expression.args.get('joins',[]):
                side=(join.side or '').upper();kind=(join.kind or '').upper()
                if side not in {'','LEFT'} or kind not in {'','INNER','OUTER'} or join.args.get('method'):
                    raise ValueError('Only explicit INNER/LEFT key joins are supported')
                if kind=='OUTER' and side!='LEFT': raise ValueError('Unsupported outer join')
                on=join.args.get('on')
                if on is None or join.args.get('using'): raise ValueError('Every join needs explicit ON key equalities')
                pairs=[]
                for term in _and_terms(on):
                    term=_unwrap(term)
                    if not isinstance(term,exp.EQ): raise ValueError('ON must contain only key equalities')
                    pairs.append(frozenset((_resolve(scope,term.this),_resolve(scope,term.expression))))
                edge=frozenset(pairs)
                if len(edge)!=len(pairs) or edge not in expected_edges: raise ValueError('Join keys differ from the supplied plan')
                observed.append(edge)
                if side=='LEFT':
                    has_outer=True;source=scope.sources.get(join.this.alias_or_name)
                    if not isinstance(source,exp.Table): raise ValueError('LEFT JOIN through CTEs is unsupported')
                    left_nullable.add(f'{source.db}.{source.name}')
                else: inner_keys.update(target for pair in pairs for target in pair)
        if set(observed)!=expected_edges or len(observed)!=len(expected_edges): raise ValueError('Missing, duplicated or extra join edges')
        if has_outer and any(scope is not root and scope.expression.args.get('where') for scope in scopes):
            raise ValueError('Filtered CTEs with outer joins require a richer semantic contract')
        checks.append('JOIN_KEYS')
    except (ValueError,KeyError) as exc:
        fail(Code.JOIN_MISMATCH,str(exc));return result()
    try:
        actual_filters=set()
        for scope in scopes:
            where=scope.expression.args.get('where')
            if where:
                for term in _and_terms(where.this): actual_filters.update(_predicates(scope,term))
        expected_filters=set()
        for query_filter in intent.filters:
            op={'<>':'!=','==':'='}.get(query_filter.operator,query_filter.operator)
            if op not in {'=','!=','>','>=','<','<='}: raise ValueError('Unsupported intent filter operator')
            value=_expected(query_filter.value)
            if value[0]=='null':
                if op not in {'=','!='}: raise ValueError('NULL is supported only with equality or inequality intent filters')
                op='is' if op=='=' else 'is not'
            expected_filters.add((query_filter.field,op,value))
        if actual_filters!=expected_filters: raise ValueError('SQL drops, adds or changes an intent filter')
        checks.append('FILTERS')
    except (ValueError,KeyError,InvalidOperation) as exc:
        fail(Code.FILTER_MISMATCH,str(exc));return result()
    try:
        aggregate_nodes=[n for n in root.expression.walk() if isinstance(n,exp.Func) and _function(n) in {'COUNT','SUM','AVG','MIN','MAX'}]
        if intent.operation=='aggregate':
            group=root.expression.args.get('group')
            grouped={_resolve(root,x) for x in group.expressions} if group else set()
            if grouped!=set(intent.dimensions): raise ValueError('GROUP BY differs from the requested dimensions')
            wanted=intent.aggregation.upper() if intent.aggregation else '';projected=set();measures=[];count_arg=None
            for projection in root.expression.selects:
                node=_unwrap(projection)
                if isinstance(node,exp.Dot): node=node.expression
                if isinstance(node,exp.Column): projected.add(_resolve(root,node));continue
                if not isinstance(node,exp.Func) or _function(node)!=wanted:
                    raise ValueError('Projection is not the requested aggregate or grouping column')
                if wanted=='COUNT':
                    if count_arg is not None: raise ValueError('Duplicate count aggregate')
                    count_arg=_operand(node);measures.append('count')
                else: measures.append(_resolve(root,_operand(node)))
            expected_measures=['count'] if wanted=='COUNT' else list(intent.measures)
            if projected!=set(intent.dimensions) or sorted(measures)!=sorted(expected_measures) or len(aggregate_nodes)!=len(expected_measures):
                raise ValueError('Aggregate function, measure or grouping projection differs from the intent')
            base=intent.entities[0];reached={base};fanout=False
            while True:
                old=len(reached)
                for edge in plan.edges:
                    if edge.child_table in reached: reached.add(edge.parent_table)
                    elif edge.parent_table in reached: reached.add(edge.child_table);fanout=True
                if len(reached)==old: break
            if wanted=='COUNT':
                if isinstance(count_arg,(exp.Star,exp.Literal,exp.Boolean)):
                    if fanout or base in left_nullable: raise SQLProfileError(Code.FANOUT_RISK,'COUNT(*) does not preserve the requested row grain.',True)
                elif isinstance(count_arg,exp.Distinct):
                    values=count_arg.expressions
                    if len(values)==1 and isinstance(values[0],exp.Tuple): values=values[0].expressions
                    targets=tuple(sorted(_resolve(root,x) for x in values))
                    keys=[tuple(sorted(f'{edge.parent_table}.{x}' for x in edge.parent_columns)) for edge in plan.edges if edge.parent_table==base]
                    if targets not in keys: raise SQLProfileError(Code.FANOUT_RISK,'Distinct count requires an explicit unique key for the counted entity.',True)
                else:
                    target=_resolve(root,count_arg)
                    if fanout or target.rsplit('.',1)[0]!=base or (target not in inner_keys and nullable.get(target)!='NO'):
                        raise SQLProfileError(Code.FANOUT_RISK,'Counted column is not proven to preserve the requested rows.',True)
            elif fanout: raise SQLProfileError(Code.FANOUT_RISK,'Join fanout can duplicate the requested measure.',False)
        elif aggregate_nodes or root.expression.args.get('group'): raise ValueError('Unrequested aggregation')
        checks.append('AGGREGATION_AND_GRAIN')
    except SQLProfileError as exc:
        diagnostics.append(exc.diagnostic);return result()
    except (ValueError,KeyError,AttributeError) as exc:
        fail(Code.AGGREGATION_MISMATCH,str(exc));return result()
    if intent.operation != 'aggregate':
        try:
            if intent.operation not in {'select','filter','lookup'} or not intent.projections:
                raise ValueError('The row-query intent requires explicit output columns')
            projections=[]
            for item in root.expression.selects:
                column=_unwrap(item)
                if not isinstance(column,exp.Column):
                    raise ValueError('Row projections must be explicit physical columns')
                projections.append(_resolve(root,column))
            if tuple(projections)!=intent.projections:
                raise ValueError('SQL drops, adds, reorders or changes a requested output column')
            checks.append('REQUESTED_PROJECTIONS')
        except (ValueError,KeyError) as exc:
            fail(Code.PROJECTION_MISMATCH,str(exc));return result()
    normalized=builtin_functions(tree).sql(dialect='postgres',comments=False)
    if environment is None: return result()
    try:
        if (environment.database_id,environment.database_role,environment.principal_id)!=(bundle.database_id,bundle.database_role,bundle.principal_id):
            raise PermissionError('Live identity differs from the bundle')
        live_attempted=True
        for table in sorted(tables):
            if environment.can_select(table) is not True: raise PermissionError('Current table access denied: '+table)
        for target in sorted(columns):
            table,column=target.rsplit('.',1)
            if environment.can_select(table,column) is not True: raise PermissionError('Current column access denied: '+target)
        checks.append('LIVE_PERMISSIONS');current=environment.get_schema_snapshot()
        current_tables={f"{current['schema']}.{t['table_name']}":{x['column_name'] for x in t['columns']} for t in current['tables']}
        for table in tables:
            if table not in current_tables: fail(Code.TABLE_NOT_FOUND,'Table is absent from the current catalog.',False);return result()
        for target in columns:
            table,column=target.rsplit('.',1)
            if column not in current_tables[table]: fail(Code.COLUMN_NOT_FOUND,'Column is absent from the current catalog.',False);return result()
        checks.append('LIVE_CATALOG');environment.explain_readonly(normalized);checks.append('READONLY_EXPLAIN');live=True
    except SQLProfileError as exc:
        # Canonical SQL is reparsed before transport. A local profile mismatch
        # is an implementation/profile failure, not a DB connection diagnostic
        # or a reason to spend another model repair attempt.
        diagnostics.append(exc.diagnostic.model_copy(update={'recoverable':False}))
    except Exception as exc:
        permission=isinstance(exc,PermissionError) or getattr(exc,'sqlstate',None)=='42501'
        repairable_states={'42601','42703','42P01','42803','42804','42883','22007','22P02'}
        repairable=not permission and getattr(exc,'sqlstate',None) in repairable_states
        if permission:
            message='Current database access or validation identity was denied.'
        elif isinstance(exc,TimeoutError) or getattr(exc,'sqlstate',None)=='57014':
            message='Live database validation timed out.'
        elif repairable:
            message='Live database SQL/schema/type check failed (SQLSTATE '+exc.sqlstate+').'
        else:
            message='Live catalog, access or EXPLAIN check failed; verify the database connection and runtime role.'
        # Driver exception strings can contain private connection information.
        fail(Code.PERMISSION_FAILURE if permission else Code.PREFLIGHT_FAILURE,message,repairable)
    return result()
