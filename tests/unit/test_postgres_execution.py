"""Server-side cursor/limit/rollback engineering tests; no live PostgreSQL."""
from datetime import date
from decimal import Decimal
from uuid import UUID
import pytest
import src.execution.postgres as postgres
from src.execution import ExecutionLimits
from src.execution.postgres import PostgresReadonlyBackend
from src.sql_validation.postgres import PostgresValidationEnvironment

class Cursor:
    def __init__(self,rows,error=None,clock=None): self.rows=list(rows);self.error=error;self.clock=clock;self.sql=None;self.closed=False
    def __enter__(self): return self
    def __exit__(self,*args): self.closed=True
    def execute(self,sql): self.sql=sql
    def fetchmany(self,size):
        if self.error: raise self.error
        if self.clock: self.clock[0]+=1
        result=self.rows[:size];self.rows=self.rows[size:];return result
class Connection:
    def __init__(self,rows,error=None,clock=None): self.cursor_object=Cursor(rows,error,clock);self.calls=[];self.rolled_back=False;self.cursor_name=None
    def __enter__(self): return self
    def __exit__(self,*args): pass
    def execute(self,sql,params=None): self.calls.append((sql,params))
    def cursor(self,*,name): self.cursor_name=name;return self.cursor_object
    def rollback(self): self.rolled_back=True
class Adapter:
    database_id='olist_primary';database_role='driftsql_olist_reader'
    def __init__(self,rows,error=None,clock=None): self.connection=Connection(rows,error,clock);self.read_only=None
    def _connect(self,*,read_only): self.read_only=read_only;return self.connection

def backend(rows,**kwargs):
    adapter=Adapter(rows,**kwargs)
    return PostgresReadonlyBackend(PostgresValidationEnvironment(adapter,'test-user')),adapter

SQL='SELECT 1 AS n'
def test_named_cursor_readonly_timeout_and_rollback():
    instance,adapter=backend([{'n':1}]);result=instance.execute_readonly(SQL,ExecutionLimits())
    assert result.rows==({'n':1},) and not result.truncated
    assert adapter.read_only and adapter.connection.rolled_back and adapter.connection.cursor_object.closed
    assert adapter.connection.cursor_name.startswith('driftsql_')
    assert adapter.connection.calls[0][1]==('5000ms',)

def test_row_cap_reads_only_one_extra_row_for_truncation():
    instance,adapter=backend([{'n':i} for i in range(10)])
    result=instance.execute_readonly(SQL,ExecutionLimits(max_rows=2))
    assert len(result.rows)==2 and result.truncated and result.truncation_reason=='ROW_LIMIT'
    assert len(adapter.connection.cursor_object.rows)==7

def test_exact_row_count_at_cap_is_not_marked_truncated():
    instance,_=backend([{'n':1},{'n':2}])
    assert not instance.execute_readonly(SQL,ExecutionLimits(max_rows=2)).truncated

def test_byte_cap_uses_utf8_bytes():
    instance,_=backend([{'n':'\U0001f600'*100}])
    result=instance.execute_readonly(SQL,ExecutionLimits(max_bytes=256))
    assert result.rows==() and result.truncated and result.truncation_reason=='BYTE_LIMIT'
    assert len(result.rows_json.encode())<=256

def test_oversized_text_is_not_returned():
    instance,_=backend([{'n':'a'*1000}])
    result=instance.execute_readonly(SQL,ExecutionLimits(max_bytes=256))
    assert result.rows==() and result.truncated

def test_decimal_date_and_uuid_are_serialized_without_float_rounding():
    instance,_=backend([{'n':Decimal('1.2300'),'d':date(2026,12,3),'id':UUID(int=1)}])
    result=instance.execute_readonly(SQL,ExecutionLimits())
    assert result.rows[0]['n']=='1.2300' and result.rows[0]['d']=='2026-12-03'

def test_empty_result_is_a_valid_empty_array():
    instance,_=backend([])
    assert instance.execute_readonly(SQL,ExecutionLimits()).rows_json=='[]'

def test_error_always_closes_cursor_and_rolls_back():
    instance,adapter=backend([],error=TimeoutError('timeout'))
    with pytest.raises(TimeoutError): instance.execute_readonly(SQL,ExecutionLimits())
    assert adapter.connection.rolled_back and adapter.connection.cursor_object.closed

def test_total_deadline_is_checked_without_sleeping(monkeypatch):
    clock=[0.0];monkeypatch.setattr(postgres,'perf_counter',lambda:clock[0])
    instance,adapter=backend([{'n':1}],clock=clock)
    with pytest.raises(TimeoutError): instance.execute_readonly(SQL,ExecutionLimits(timeout_ms=1))
    assert adapter.connection.rolled_back

@pytest.mark.parametrize('sql',['DELETE FROM t','SELECT pg_sleep(1)','SELECT 1;DELETE FROM t','SELECT 1;'])
def test_unsafe_or_noncanonical_sql_never_opens_connection(sql):
    instance,adapter=backend([])
    with pytest.raises(ValueError): instance.execute_readonly(sql,ExecutionLimits())
    assert adapter.read_only is None


def test_canonical_count_star_is_accepted_by_the_same_executor_parser():
    sql='SELECT pg_catalog.COUNT(*) AS _col_0 FROM olist_raw.orders AS orders'
    instance,adapter=backend([{'_col_0':7}])  # Synthetic fixture rows, not Olist results.
    result=instance.execute_readonly(sql,ExecutionLimits())
    assert result.rows==({'_col_0':7},)
    assert adapter.connection.cursor_object.sql==sql
    assert adapter.read_only and adapter.connection.rolled_back
