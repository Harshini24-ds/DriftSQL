"""Live Stage 2 preflight with read-only transactions and EXPLAIN, never ANALYZE."""
from dataclasses import dataclass
from src.data.adapters.olist import OlistAdapter
from src.sql_validation.validator import builtin_functions, parse_readonly

@dataclass(frozen=True)
class PostgresValidationEnvironment:
    adapter: OlistAdapter
    principal_id: str
    timeout_ms: int=5000
    def __post_init__(self):
        if not self.principal_id.strip() or not 1<=self.timeout_ms<=30_000: raise ValueError('Invalid preflight identity or timeout')
    @property
    def database_id(self): return self.adapter.database_id
    @property
    def database_role(self): return self.adapter.database_role
    def get_schema_snapshot(self): return self.adapter.get_schema_snapshot()
    def can_select(self,table,column=None): return self.adapter.can_select(table,column)
    def explain_readonly(self,sql):
        safe=builtin_functions(parse_readonly(sql)).sql(dialect='postgres',comments=False)
        with self.adapter._connect(read_only=True) as connection:
            try:
                connection.execute("SELECT set_config('statement_timeout', %s, true)",(f'{self.timeout_ms}ms',))
                connection.execute('EXPLAIN (FORMAT JSON) '+safe)
            finally:
                connection.rollback()
