"""Stage 2 engineering cases; provider and live environment are controlled fixtures."""
import json
import pytest
from scripts import month3_demo as flow
from src.contracts.generation import make_baseline_bundle, prepare_initial_snapshot, require_validated_bundle
from src.eeva.decision import Decision
from src.join_reasoning import plan_joins
from src.query_intelligence.join_requirements import expand_join_requirements
from src.query_intelligence.models import AccessContext, QueryFilter, QueryIntent
from src.query_intelligence.pipeline import analyze_query_intent
from src.sql_validation import validate_candidate
from src.text_to_sql import generate_sql, GenerationSettings, ModelCompletion

AVG='SELECT AVG(price) FROM olist_raw.order_items;'
def parts(sql=AVG,*,entities=('olist_raw.order_items',),aggregation='avg',measures=('olist_raw.order_items.price',),
          dimensions=(),filters=(),baseline=False):
    intent=QueryIntent(request_id='validator-case',database_id='olist_primary',operation='aggregate',
        entities=entities,aggregation=aggregation,measures=measures,dimensions=dimensions,filters=filters)
    adapter=flow.CatalogAdapter();repo=flow.current_repository()
    analysis=expand_join_requirements(analyze_query_intent(intent,access_context=AccessContext(
        principal_id='validator-user',database_role=flow.ROLE)),adapter.catalog)
    _,snapshot,context=flow.retrieve_snapshot(analysis,adapter,repo)
    prepared=prepare_initial_snapshot(analysis,snapshot,can_read_evidence=lambda _:True,access_policy_version='controlled-test')
    if baseline:
        bundle=make_baseline_bundle(analysis,prepared)
    else:
        session=flow.start_clarification(analysis,prepared.evidence_snapshot(),context,timeout_seconds=3)
        assert session.decision==Decision.GENERATE
        bundle=require_validated_bundle(analysis,session.result)
    plan=plan_joins(intent,bundle)
    class Provider:
        def complete(self,prompt,schema,settings):
            return ModelCompletion(content=json.dumps(dict(sql=sql or ' ',selected_tables=[],selected_columns=[],assumptions=[])),
                model=settings.model,model_revision=settings.model_revision,prompt_tokens=1,output_tokens=1,elapsed_ms=0)
    candidate=generate_sql('Controlled Stage 2 test',intent,bundle,plan,provider=Provider(),
        settings=GenerationSettings(model='fixture',model_revision='fixture'))
    return candidate,intent,bundle,plan

def check(sql=AVG,**kwargs):
    return validate_candidate(*parts(sql,**kwargs))
def codes(result): return {x.code.value for x in result.diagnostics}

@pytest.mark.parametrize('sql',[AVG,'SELECT avg(oi.price) AS mean FROM olist_raw.order_items AS oi',
    'SELECT pg_catalog.avg(price) FROM olist_raw.order_items','SELECT AVG("price") FROM order_items',
    '-- comment\nSELECT AVG(price) FROM olist_raw.order_items;'])
def test_valid_average_has_structural_pass_without_execution_authority(sql):
    result=check(sql)
    assert result.status=='STRUCTURAL_PASS' and not result.passed and result.structural_passed
    assert 'pg_catalog.' in result.normalized_sql and result.normalized_ast_sha256

@pytest.mark.parametrize('sql',[
    'DELETE FROM olist_raw.order_items','UPDATE olist_raw.order_items SET price=0',
    'DROP TABLE olist_raw.order_items','CREATE TABLE surprise(x INT)',
    'COPY olist_raw.order_items TO PROGRAM \'whoami\'','BEGIN',
    AVG+' DELETE FROM olist_raw.order_items;',
    'WITH x AS (DELETE FROM olist_raw.order_items RETURNING price) SELECT AVG(price) FROM x',
    'SELECT price INTO surprise FROM olist_raw.order_items',
    'SELECT AVG(price) FROM olist_raw.order_items FOR UPDATE'])
def test_mutating_or_multiple_statements_are_never_approved(sql):
    result=check(sql)
    assert result.status=='FAIL' and 'STATEMENT_NOT_ALLOWED' in codes(result)

@pytest.mark.parametrize('function',["pg_sleep(1)","pg_read_file('/etc/passwd')","lo_import('/x')",
    "set_config('search_path','public',false)","nextval('sequence')","dblink('x','x')",'random()',
    'public.avg(price)','pg_catalog.pg_sleep(1)'])
def test_nonallowlisted_and_custom_functions_are_rejected(function):
    result=check('SELECT '+function+' FROM olist_raw.order_items')
    assert result.status=='FAIL' and 'FUNCTION_NOT_ALLOWED' in codes(result)

@pytest.mark.parametrize('sql',['SELECT AVG(missing) FROM olist_raw.order_items',
    'SELECT AVG("PRICE") FROM olist_raw.order_items','SELECT AVG(price) FROM secret.private_table',
    'SELECT AVG(price) FROM otherdb.olist_raw.order_items','SELECT * FROM olist_raw.order_items'])
def test_unbound_identifiers_and_projection_wildcards_fail(sql):
    assert check(sql).status=='FAIL'

@pytest.mark.parametrize('sql',['SELECT AVG(','SELECT AVG(price) FROM',
    'SELECT AVG(price) FROM olist_raw.order_items UNION SELECT AVG(price) FROM olist_raw.order_items',
    'SELECT AVG(price) FROM olist_raw.order_items LIMIT 10',
    'SELECT AVG(price) OVER () FROM olist_raw.order_items',
    "SELECT CAST(price AS regclass) FROM olist_raw.order_items"])
def test_bad_or_unsupported_sql_has_diagnostics(sql):
    result=check(sql)
    assert result.status=='FAIL' and result.diagnostics

@pytest.mark.parametrize('sql',['SELECT SUM(price) FROM olist_raw.order_items',
    'SELECT AVG(price)+1 FROM olist_raw.order_items',
    'SELECT AVG(CAST(price AS INT)) FROM olist_raw.order_items',
    'SELECT AVG(price),price FROM olist_raw.order_items GROUP BY price',
    'SELECT AVG(price) FROM olist_raw.order_items HAVING AVG(price)>0'])
def test_aggregation_and_projection_must_match_intent(sql):
    assert 'AGGREGATION_MISMATCH' in codes(check(sql))

def count_parts(sql,**kwargs):
    return parts(sql,entities=('olist_raw.orders',),aggregation='count',measures=('count',),**kwargs)

def test_count_star_works_without_invented_column_evidence():
    result=validate_candidate(*count_parts('SELECT COUNT(*) FROM olist_raw.orders'))
    assert result.status=='STRUCTURAL_PASS' and not result.referenced_columns

def test_count_one_is_equivalent_to_count_star_without_fanout():
    assert validate_candidate(*count_parts('SELECT COUNT(1) FROM olist_raw.orders')).structural_passed

@pytest.mark.parametrize('predicate',["order_status='delivered'","'delivered'=order_status"])
def test_equivalent_status_filter_is_accepted(predicate):
    args=count_parts('SELECT COUNT(*) FROM olist_raw.orders WHERE '+predicate,
        filters=(QueryFilter(field='olist_raw.orders.order_status',operator='=',value='delivered'),))
    assert validate_candidate(*args).structural_passed

@pytest.mark.parametrize('predicate',[''," WHERE order_status='shipped'", " WHERE order_status='delivered' OR 1=1",
    " WHERE order_status='delivered' AND order_status!='canceled'"])
def test_dropped_changed_extra_and_or_filters_fail(predicate):
    args=count_parts('SELECT COUNT(*) FROM olist_raw.orders'+predicate,
        filters=(QueryFilter(field='olist_raw.orders.order_status',operator='=',value='delivered'),))
    assert 'FILTER_MISMATCH' in codes(validate_candidate(*args))

@pytest.mark.parametrize('predicate',['price>100','100<price'])
def test_numeric_threshold_direction_is_preserved(predicate):
    assert check('SELECT AVG(price) FROM olist_raw.order_items WHERE '+predicate,
        filters=(QueryFilter(field='olist_raw.order_items.price',operator='>',value=100),)).structural_passed

def test_two_intended_conjunctive_filters_remain_boolean_operators():
    result=check('SELECT AVG(price) FROM olist_raw.order_items WHERE price>100 AND price<200',filters=(
        QueryFilter(field='olist_raw.order_items.price',operator='>',value=100),
        QueryFilter(field='olist_raw.order_items.price',operator='<',value=200)))
    assert result.structural_passed and ' AND ' in result.normalized_sql
    assert 'pg_catalog.AND' not in result.normalized_sql

def test_keywords_and_semicolons_inside_a_literal_are_data():
    value='delivered; DROP TABLE orders'
    args=count_parts("SELECT COUNT(*) FROM olist_raw.orders WHERE order_status='"+value+"'",
        filters=(QueryFilter(field='olist_raw.orders.order_status',operator='=',value=value),),baseline=True)
    assert validate_candidate(*args).structural_passed

def test_date_literal_cast_matches_normalized_date_filter():
    args=count_parts("SELECT COUNT(*) FROM olist_raw.orders WHERE order_purchase_timestamp >= DATE '2026-11-01'",
        filters=(QueryFilter(field='olist_raw.orders.order_purchase_timestamp',operator='>=',value='2026-11-01'),),baseline=True)
    assert validate_candidate(*args).structural_passed

def test_invalid_ordered_null_intent_cannot_be_reinterpreted_as_is_not_null():
    args=count_parts('SELECT COUNT(*) FROM olist_raw.orders WHERE order_status IS NOT NULL',
        filters=(QueryFilter(field='olist_raw.orders.order_status',operator='>',value=None),),baseline=True)
    assert 'FILTER_MISMATCH' in codes(validate_candidate(*args))

def test_failed_aggregate_keeps_a_stable_ast_fingerprint_for_correction():
    first=check('SELECT SUM(price) FROM olist_raw.order_items')
    second=check('SELECT  SUM(price)  FROM olist_raw.order_items -- formatting only')
    assert first.status==second.status=='FAIL'
    assert first.normalized_ast_sha256 and first.normalized_ast_sha256==second.normalized_ast_sha256

def test_transparent_cte_keeps_physical_column_lineage():
    result=check('WITH p AS (SELECT price AS amount FROM olist_raw.order_items) SELECT AVG(amount) FROM p')
    assert result.structural_passed and result.referenced_columns==('olist_raw.order_items.price',)

@pytest.mark.parametrize('sql',[
    'WITH p AS (SELECT AVG(price) AS amount FROM olist_raw.order_items) SELECT AVG(amount) FROM p',
    'WITH p AS (SELECT price*2 AS amount FROM olist_raw.order_items) SELECT AVG(amount) FROM p',
    'WITH unused AS (SELECT price FROM olist_raw.order_items) SELECT AVG(price) FROM olist_raw.order_items'])
def test_preaggregated_computed_and_unused_ctes_are_not_transparent(sql):
    assert check(sql).status=='FAIL'

def joined(sql):
    return parts(sql,entities=('olist_raw.order_items','olist_raw.customers'),aggregation='count',measures=('count',),
                 dimensions=('olist_raw.customers.customer_id',))
JOINED='SELECT c.customer_id,COUNT(oi.order_id) FROM olist_raw.customers c JOIN olist_raw.orders o ON c.customer_id=o.customer_id JOIN olist_raw.order_items oi ON o.order_id=oi.order_id GROUP BY c.customer_id'

def test_actual_multihop_query_shape_passes():
    assert validate_candidate(*joined(JOINED)).structural_passed

def test_duplicate_output_names_cannot_hide_a_grouping_field():
    sql=JOINED.replace('c.customer_id,COUNT(oi.order_id)',
                       'c.customer_id AS same,COUNT(oi.order_id) AS same')
    assert 'AGGREGATION_MISMATCH' in codes(validate_candidate(*joined(sql)))

@pytest.mark.parametrize('sql',[JOINED.replace('o.order_id=oi.order_id','o.customer_id=oi.order_id'),
    JOINED.replace('JOIN olist_raw.orders o ON c.customer_id=o.customer_id','CROSS JOIN olist_raw.orders o'),
    JOINED.replace('o.order_id=oi.order_id','o.order_id=oi.order_id OR 1=1'),
    JOINED.replace('GROUP BY c.customer_id','')])
def test_wrong_join_or_group_is_rejected(sql):
    assert validate_candidate(*joined(sql)).status=='FAIL'

def test_count_parent_rows_requires_distinct_key_after_fanout():
    def request(sql):
        return parts(sql,entities=('olist_raw.customers','olist_raw.orders'),aggregation='count',measures=('count',))
    prefix=' FROM olist_raw.customers c JOIN olist_raw.orders o ON c.customer_id=o.customer_id'
    assert 'FANOUT_RISK' in codes(validate_candidate(*request('SELECT COUNT(*)'+prefix)))
    assert validate_candidate(*request('SELECT COUNT(DISTINCT c.customer_id)'+prefix)).structural_passed

def test_left_join_does_not_count_a_phantom_order_row():
    prefix=' FROM olist_raw.customers c LEFT JOIN olist_raw.orders o ON c.customer_id=o.customer_id GROUP BY c.customer_id'
    args=parts('SELECT c.customer_id,COUNT(*)'+prefix,entities=('olist_raw.orders','olist_raw.customers'),
               aggregation='count',measures=('count',),dimensions=('olist_raw.customers.customer_id',))
    assert 'FANOUT_RISK' in codes(validate_candidate(*args))

class Environment:
    def __init__(self,bundle,denied=(),error=None):
        self.database_id=bundle.database_id;self.database_role=bundle.database_role;self.principal_id=bundle.principal_id
        self.denied=set(denied);self.error=error;self.calls=[];self.catalog=flow.CatalogAdapter().catalog
    def can_select(self,table,column=None):
        self.calls.append(('permission',table,column));return (table+'.'+column if column else table) not in self.denied
    def get_schema_snapshot(self): self.calls.append(('catalog',));return self.catalog
    def explain_readonly(self,sql):
        self.calls.append(('explain',sql))
        if self.error: raise self.error

def test_only_live_permissions_catalog_and_explain_can_yield_full_pass():
    args=parts();env=Environment(args[2]);result=validate_candidate(*args,environment=env)
    assert result.passed and result.live_checks_performed
    assert env.calls[-1][0]=='explain' and 'pg_catalog.' in env.calls[-1][1]

@pytest.mark.parametrize('denied',['olist_raw.order_items','olist_raw.order_items.price'])
def test_current_permission_denial_stops_before_preflight(denied):
    args=parts();env=Environment(args[2],denied=(denied,));result=validate_candidate(*args,environment=env)
    assert 'PERMISSION_FAILURE' in codes(result) and not any(x[0]=='explain' for x in env.calls)

def test_missing_live_column_stops_before_preflight():
    args=parts();env=Environment(args[2]);env.catalog=json.loads(json.dumps(env.catalog))
    for table in env.catalog['tables']:
        if table['table_name']=='order_items': table['columns']=[c for c in table['columns'] if c['column_name']!='price']
    assert 'COLUMN_NOT_FOUND' in codes(validate_candidate(*args,environment=env))
    assert not any(x[0]=='explain' for x in env.calls)

def test_preflight_failure_cannot_yield_pass():
    args=parts();env=Environment(args[2],error=TimeoutError('preflight timeout'))
    result=validate_candidate(*args,environment=env)
    assert 'PREFLIGHT_FAILURE' in codes(result) and not result.passed and result.live_checks_performed

def test_wrong_live_principal_stops_before_callbacks():
    args=parts();env=Environment(args[2]);env.principal_id='another-user'
    assert 'PERMISSION_FAILURE' in codes(validate_candidate(*args,environment=env))
    assert env.calls==[]

def test_changed_candidate_binding_stops_before_live_callbacks():
    candidate,intent,bundle,plan=parts();env=Environment(bundle)
    changed=candidate.model_copy(update={'bundle_id':'other'})
    assert 'CONTEXT_MISMATCH' in codes(validate_candidate(changed,intent,bundle,plan,environment=env))
    assert not env.calls

def test_model_selected_lists_do_not_hide_unknown_ast_columns():
    args=parts('SELECT AVG(secret) FROM olist_raw.order_items')
    assert not args[0].selected_columns
    assert 'COLUMN_NOT_FOUND' in codes(validate_candidate(*args))


def test_outside_plan_table_is_not_a_repairable_identifier_typo():
    result = check('SELECT AVG(price) FROM secret.private_table')
    assert result.status == 'FAIL' and any(not d.recoverable for d in result.diagnostics)


def test_preflight_timeout_is_not_sent_to_sql_repair():
    args = parts(); env = Environment(args[2], error=TimeoutError('timeout'))
    result = validate_candidate(*args, environment=env)
    assert all(not d.recoverable for d in result.diagnostics if d.code.value == 'PREFLIGHT_FAILURE')


def test_postgres_syntax_error_is_repairable_after_preflight():
    class SyntaxFailure(Exception): sqlstate = '42601'
    args = parts(); env = Environment(args[2], error=SyntaxFailure())
    result = validate_candidate(*args, environment=env)
    assert any(d.recoverable for d in result.diagnostics if d.code.value == 'PREFLIGHT_FAILURE')


def test_live_exception_details_cannot_leak_private_connection_information():
    args = parts(); env = Environment(args[2], error=RuntimeError('password=private-secret'))
    result = validate_candidate(*args, environment=env)
    assert result.status == 'FAIL' and 'private-secret' not in result.model_dump_json()


@pytest.mark.parametrize('sql',['SELECT COUNT(*) FROM olist_raw.orders',
    'SELECT pg_catalog.COUNT(*) FROM olist_raw.orders',
    'SELECT COUNT(*) AS n FROM olist_raw.orders WHERE order_status=\'delivered\''])
def test_count_star_canonical_ast_is_stable_across_reparsing(sql):
    from src.sql_validation.validator import parse_readonly,builtin_functions
    canonical=builtin_functions(parse_readonly(sql)).sql(dialect='postgres',comments=False)
    again=builtin_functions(parse_readonly(canonical)).sql(dialect='postgres',comments=False)
    assert again==canonical


def test_count_validation_uses_real_postgres_preflight_code_with_fixture_transport():
    from src.sql_validation.postgres import PostgresValidationEnvironment
    args=count_parts('SELECT COUNT(*) FROM olist_raw.orders')
    class Connection:
        def __init__(self): self.calls=[];self.rolled_back=False
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def execute(self,sql,params=None): self.calls.append(sql)
        def rollback(self): self.rolled_back=True
    class Adapter:
        database_id=args[2].database_id;database_role=args[2].database_role
        def __init__(self): self.connection=Connection()
        def can_select(self,*args): return True
        def get_schema_snapshot(self): return flow.CatalogAdapter().catalog
        def _connect(self,*,read_only): assert read_only;return self.connection
    adapter=Adapter()
    result=validate_candidate(*args,environment=PostgresValidationEnvironment(adapter,args[2].principal_id))
    assert result.passed and 'READONLY_EXPLAIN' in result.checks_completed
    assert adapter.connection.rolled_back and adapter.connection.calls[-1].startswith('EXPLAIN (FORMAT JSON)')


def test_canonical_profile_error_is_not_reported_as_a_database_connection_failure():
    from src.sql_validation.validator import SQLProfileError
    from src.sql_validation.models import DiagnosticCode
    args=parts();env=Environment(args[2],error=SQLProfileError(DiagnosticCode.COLUMN_NOT_FOUND,'Canonical profile mismatch',True))
    result=validate_candidate(*args,environment=env)
    assert result.status=='FAIL' and codes(result)=={'COLUMN_NOT_FOUND'}
    assert result.diagnostics[0].message=='Canonical profile mismatch' and not result.diagnostics[0].recoverable


def row_parts(sql, *, projections=('olist_raw.orders.order_id','olist_raw.orders.order_status')):
    intent=QueryIntent(request_id='row-validator',database_id='olist_primary',operation='filter',
        entities=('olist_raw.orders',),projections=projections,
        filters=(QueryFilter(field='olist_raw.orders.order_status',operator='=',value='delivered'),))
    access=AccessContext(principal_id='validator-user',database_role=flow.ROLE)
    analysis=analyze_query_intent(intent,access_context=access)
    repo=flow.current_repository();adapter=flow.CatalogAdapter()
    _,snapshot,context=flow.retrieve_snapshot(analysis,adapter,repo)
    session=flow.start_clarification(analysis,snapshot,context,timeout_seconds=3)
    assert session.decision==Decision.GENERATE
    bundle=require_validated_bundle(session.analysis,session.result);plan=plan_joins(intent,bundle)
    class Provider:
        def complete(self,prompt,schema,settings):
            return ModelCompletion(content=json.dumps(dict(sql=sql,selected_tables=[],selected_columns=[],assumptions=[])),
                model=settings.model,model_revision=settings.model_revision,prompt_tokens=1,output_tokens=1,elapsed_ms=0)
    candidate=generate_sql('Show orders where order status is delivered',intent,bundle,plan,provider=Provider(),
        settings=GenerationSettings(model='fixture',model_revision='fixed'))
    return candidate,intent,bundle,plan


@pytest.mark.parametrize('sql',[
    "SELECT order_id,order_status FROM olist_raw.orders WHERE order_status='delivered'",
    "SELECT o.order_id AS id,o.order_status AS status FROM olist_raw.orders o WHERE o.order_status='delivered'",
    "WITH x AS (SELECT order_id,order_status FROM olist_raw.orders WHERE order_status='delivered') SELECT order_id,order_status FROM x"])
def test_requested_row_projection_and_filter_pass(sql):
    args=row_parts(sql);result=validate_candidate(*args)
    assert result.structural_passed and 'REQUESTED_PROJECTIONS' in result.checks_completed
    assert args[0].prompt_version=='sql-row-generation-v2'


@pytest.mark.parametrize('projection',['order_status','order_status,order_id',
    'order_id,UPPER(order_status)','order_id,1'])
def test_dropped_reordered_or_transformed_output_columns_fail(projection):
    result=validate_candidate(*row_parts("SELECT "+projection+" FROM olist_raw.orders WHERE order_status='delivered'"))
    assert 'PROJECTION_MISMATCH' in codes(result)


def test_extra_authorized_filter_column_is_not_implicitly_an_output_column():
    result=validate_candidate(*row_parts("SELECT order_id,order_status FROM olist_raw.orders WHERE order_status='delivered'",
        projections=('olist_raw.orders.order_id',)))
    assert 'PROJECTION_MISMATCH' in codes(result)


@pytest.mark.parametrize('sql',[
    'SELECT order_id,order_status FROM olist_raw.orders',
    "SELECT order_id,order_status FROM olist_raw.orders WHERE order_status='canceled'"])
def test_row_selection_does_not_drop_or_change_the_requested_filter(sql):
    assert 'FILTER_MISMATCH' in codes(validate_candidate(*row_parts(sql)))


def test_row_request_cannot_be_replaced_by_an_aggregate():
    assert 'AGGREGATION_MISMATCH' in codes(validate_candidate(*row_parts(
        "SELECT COUNT(*) FROM olist_raw.orders WHERE order_status='delivered'")))


def test_row_projection_wildcard_remains_forbidden():
    assert 'COLUMN_NOT_FOUND' in codes(validate_candidate(*row_parts(
        "SELECT * FROM olist_raw.orders WHERE order_status='delivered'")))
