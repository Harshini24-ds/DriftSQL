"""Bounded, immutable query results and server-owned execution interfaces."""
import json
from typing import Literal, Protocol
from pydantic import BaseModel, ConfigDict, Field, model_validator
from src.sql_validation.models import LiveValidationEnvironment, SQLValidationResult

class ExecutionLimits(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True)
    timeout_ms: int=Field(default=5000,ge=1,le=30000)
    max_rows: int=Field(default=500,ge=1,le=10000)
    max_bytes: int=Field(default=1000000,ge=256,le=10000000)

class BackendResult(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True)
    executed_sql_sha256: str
    rows_json: str
    truncated: bool=False
    truncation_reason: str | None=None
    elapsed_ms: float=Field(ge=0)
    @model_validator(mode='after')
    def check_rows(self):
        def bad_constant(value): raise ValueError('Nonfinite JSON is unsupported')
        rows=json.loads(self.rows_json,parse_constant=bad_constant)
        if not isinstance(rows,list) or not all(isinstance(row,dict) for row in rows):
            raise ValueError('Rows must be a JSON array of objects')
        return self
    @property
    def rows(self): return tuple(json.loads(self.rows_json))

class ReadonlyBackend(Protocol):
    environment: LiveValidationEnvironment
    def execute_readonly(self,sql:str,limits:ExecutionLimits)->BackendResult: ...

class ExecutionResult(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True)
    status: Literal['EXECUTED','REJECTED','PERMISSION_DENIED','TIMED_OUT','ERROR']
    request_id: str
    database_id: str
    candidate_id: str
    bundle_id: str
    join_plan_id: str
    validation: SQLValidationResult | None=None
    sql_sha256: str | None=None
    rows_json: str='[]'
    row_count: int=0
    truncated: bool=False
    truncation_reason: str | None=None
    error_code: str | None=None
    message: str
    elapsed_ms: float
    execution_ms: float=0
    @property
    def rows(self): return tuple(json.loads(self.rows_json))
