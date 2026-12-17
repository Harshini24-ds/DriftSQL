"""Read-only PostgreSQL transport fixture tests; no live database connection."""
import pytest
from src.sql_validation.postgres import PostgresValidationEnvironment

class Connection:
    def __init__(self,error=None): self.calls=[];self.error=error;self.rolled_back=False
    def __enter__(self): return self
    def __exit__(self,*args): pass
    def execute(self,sql,params=None):
        self.calls.append((sql,params))
        if sql.startswith('EXPLAIN') and self.error: raise self.error
    def rollback(self): self.rolled_back=True
class Adapter:
    database_id='olist_primary';database_role='driftsql_olist_reader'
    def __init__(self,error=None): self.connection=Connection(error);self.read_only=None
    def _connect(self,*,read_only): self.read_only=read_only;return self.connection

def test_preflight_uses_readonly_timeout_explain_and_rollback():
    adapter=Adapter();env=PostgresValidationEnvironment(adapter,'test-user')
    env.explain_readonly('SELECT AVG(price) FROM olist_raw.order_items')
    assert adapter.read_only is True and adapter.connection.rolled_back
    timeout,explain=adapter.connection.calls
    assert timeout[1]==('5000ms',)
    assert explain[0].startswith('EXPLAIN (FORMAT JSON) SELECT pg_catalog.')
    assert 'ANALYZE' not in explain[0]

def test_preflight_rolls_back_on_database_error():
    adapter=Adapter(TimeoutError('timeout'));env=PostgresValidationEnvironment(adapter,'test-user')
    with pytest.raises(TimeoutError): env.explain_readonly('SELECT COUNT(*) FROM olist_raw.orders')
    assert adapter.connection.rolled_back

def test_trim_stays_postgresql_special_syntax():
    adapter=Adapter();env=PostgresValidationEnvironment(adapter,'test-user')
    env.explain_readonly("SELECT TRIM(' text ')")
    assert 'pg_catalog.TRIM' not in adapter.connection.calls[-1][0]

@pytest.mark.parametrize('sql',['DELETE FROM t','SELECT pg_sleep(1)','SELECT 1; DELETE FROM t'])
def test_bad_sql_never_opens_preflight_connection(sql):
    adapter=Adapter();env=PostgresValidationEnvironment(adapter,'test-user')
    with pytest.raises(ValueError): env.explain_readonly(sql)
    assert adapter.read_only is None


@pytest.mark.parametrize('expression',['COUNT(*)','pg_catalog.COUNT(*)','pg_catalog.count(*)'])
def test_count_star_roundtrips_from_the_validator_to_readonly_preflight(expression):
    adapter=Adapter();env=PostgresValidationEnvironment(adapter,'test-user')
    env.explain_readonly('SELECT '+expression+' AS n FROM olist_raw.orders AS orders')
    assert adapter.read_only and adapter.connection.rolled_back
    assert adapter.connection.calls[-1][0].startswith('EXPLAIN (FORMAT JSON) SELECT pg_catalog.')
    assert '(*) AS n' in adapter.connection.calls[-1][0]


@pytest.mark.parametrize('sql',['SELECT * FROM olist_raw.orders','SELECT orders.* FROM olist_raw.orders AS orders',
    'SELECT SUM(*) FROM olist_raw.orders','SELECT pg_catalog.SUM(*) FROM olist_raw.orders',
    'SELECT public.COUNT(*) FROM olist_raw.orders','SELECT pg_catalog.COUNT(orders.*) FROM olist_raw.orders AS orders'])
def test_qualified_count_support_does_not_admit_other_wildcards_or_custom_functions(sql):
    adapter=Adapter();env=PostgresValidationEnvironment(adapter,'test-user')
    with pytest.raises(ValueError): env.explain_readonly(sql)
    assert adapter.read_only is None
