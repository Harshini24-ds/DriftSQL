"""PostgreSQL server-side cursor, read-only transaction, timeout and hard output limits."""
from dataclasses import dataclass
from datetime import date,datetime,time
from decimal import Decimal
from hashlib import sha256
import json
from time import perf_counter
from uuid import UUID,uuid4
from src.execution.models import BackendResult
from src.sql_validation.postgres import PostgresValidationEnvironment
from src.sql_validation.validator import builtin_functions,parse_readonly

def _encode(value):
    if isinstance(value,Decimal): return str(value)
    if isinstance(value,(date,datetime,time)): return value.isoformat()
    if isinstance(value,UUID): return str(value)
    raise TypeError('Unsupported result value type')

def _row_json(row):
    return json.dumps(row,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False,default=_encode)

@dataclass(frozen=True)
class PostgresReadonlyBackend:
    environment: PostgresValidationEnvironment

    def execute_readonly(self,sql,limits):
        started=perf_counter()
        deadline=started+limits.timeout_ms/1000
        canonical=builtin_functions(parse_readonly(sql)).sql(dialect='postgres',comments=False)
        if canonical!=sql:
            raise ValueError('Executor accepts only the canonical SQL returned by Stage 2')
        encoded=[];used=2;truncated=False;reason=None
        adapter=self.environment.adapter
        with adapter._connect(read_only=True) as connection:
            try:
                connection.execute("SELECT set_config('statement_timeout', %s, true)",(f'{limits.timeout_ms}ms',))
                connection.execute("SELECT set_config('lock_timeout', %s, true)",(f'{min(limits.timeout_ms,1000)}ms',))
                with connection.cursor(name='driftsql_'+uuid4().hex) as cursor:
                    cursor.execute(sql)
                    stop=False
                    while not stop:
                        remaining=int((deadline-perf_counter())*1000)
                        if remaining<=0: raise TimeoutError('Execution deadline exceeded')
                        connection.execute("SELECT set_config('statement_timeout', %s, true)",(f'{remaining}ms',))
                        batch=cursor.fetchmany(min(64,limits.max_rows+1-len(encoded)))
                        if perf_counter()>=deadline: raise TimeoutError('Execution deadline exceeded')
                        if not batch: break
                        for row in batch:
                            if perf_counter()>=deadline: raise TimeoutError('Execution deadline exceeded')
                            if len(encoded)>=limits.max_rows:
                                truncated=True;reason='ROW_LIMIT';stop=True;break
                            if not isinstance(row,dict): raise TypeError('Expected dictionary rows')
                            # Avoid encoding a single obviously oversized text
                            # cell. The hard limit covers returned JSON bytes;
                            # one driver-fetched row can still be larger.
                            if any(isinstance(v,(str,bytes)) and len(v)>limits.max_bytes for v in row.values()):
                                truncated=True;reason='BYTE_LIMIT';stop=True;break
                            payload=_row_json(row)
                            needed=len(payload.encode('utf-8'))+(1 if encoded else 0)
                            if used+needed>limits.max_bytes:
                                truncated=True;reason='BYTE_LIMIT';stop=True;break
                            encoded.append(payload);used+=needed
            finally:
                connection.rollback()
        return BackendResult(executed_sql_sha256=sha256(sql.encode('utf-8')).hexdigest(),
            rows_json='['+','.join(encoded)+']',truncated=truncated,truncation_reason=reason,
            elapsed_ms=(perf_counter()-started)*1000)
