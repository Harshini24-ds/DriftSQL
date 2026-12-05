"""Stage 2 diagnostics; offline validation never authorizes execution."""
from enum import Enum
from typing import Literal, Protocol
from pydantic import BaseModel, ConfigDict

class DiagnosticCode(str, Enum):
    PARSE_ERROR='PARSE_ERROR'
    STATEMENT_NOT_ALLOWED='STATEMENT_NOT_ALLOWED'
    FUNCTION_NOT_ALLOWED='FUNCTION_NOT_ALLOWED'
    UNSUPPORTED_SQL_PROFILE='UNSUPPORTED_SQL_PROFILE'
    CONTEXT_MISMATCH='CONTEXT_MISMATCH'
    TABLE_NOT_FOUND='TABLE_NOT_FOUND'
    COLUMN_NOT_FOUND='COLUMN_NOT_FOUND'
    JOIN_MISMATCH='JOIN_MISMATCH'
    AGGREGATION_MISMATCH='AGGREGATION_MISMATCH'
    PROJECTION_MISMATCH='PROJECTION_MISMATCH'
    FILTER_MISMATCH='FILTER_MISMATCH'
    FANOUT_RISK='FANOUT_RISK'
    PERMISSION_FAILURE='PERMISSION_FAILURE'
    PREFLIGHT_FAILURE='PREFLIGHT_FAILURE'

class SQLDiagnostic(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True)
    code: DiagnosticCode
    message: str
    recoverable: bool=True

class SQLValidationResult(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True)
    validation_id: str
    validator_version: str
    status: Literal['FAIL','STRUCTURAL_PASS','PASS']
    candidate_id: str
    request_id: str
    database_id: str
    bundle_id: str
    join_plan_id: str
    source_sql_sha256: str
    normalized_ast_sha256: str | None=None
    normalized_sql: str | None=None
    diagnostics: tuple[SQLDiagnostic,...]
    referenced_tables: tuple[str,...]=()
    referenced_columns: tuple[str,...]=()
    checks_completed: tuple[str,...]
    live_checks_performed: bool

    @property
    def passed(self): return self.status=='PASS'
    @property
    def structural_passed(self): return self.status in {'STRUCTURAL_PASS','PASS'}

class LiveValidationEnvironment(Protocol):
    database_id: str
    database_role: str
    principal_id: str
    def get_schema_snapshot(self)->dict: ...
    def can_select(self,table:str,column:str|None=None)->bool: ...
    def explain_readonly(self,sql:str)->None: ...
