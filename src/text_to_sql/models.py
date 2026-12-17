"""Typed, provider-independent generation contracts. Candidates are unvalidated."""
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator


class GenerationSettings(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    model: str = Field(min_length=1)
    model_revision: str = Field(min_length=1)
    temperature: float = Field(default=0, ge=0, le=2)
    seed: int = 42
    max_output_tokens: int = Field(default=512, ge=64, le=4096)
    context_tokens: int = Field(default=8192, ge=512, le=32768)

    @model_validator(mode='after')
    def reserve_prompt_space(self):
        if self.max_output_tokens >= self.context_tokens:
            raise ValueError('Output budget must leave room for the input context')
        return self


class ModelCompletion(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    content: str
    model: str
    model_revision: str
    prompt_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    elapsed_ms: float = Field(ge=0)
    load_ms: float = Field(default=0, ge=0)


class SQLModelProvider(Protocol):
    def complete(self, prompt: str, schema: dict, settings: GenerationSettings) -> ModelCompletion: ...


class SQLProposal(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)
    sql: str = Field(min_length=1, max_length=65536)
    selected_tables: list[str]
    selected_columns: list[str]
    assumptions: list[str]


class SQLDerivation(BaseModel):
    """Explicit transformation of recorded model SQL, never a new model response."""
    model_config = ConfigDict(extra='forbid', frozen=True)
    rule: Literal['record-count-v1']
    source_candidate_id: str
    source_sql_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')


class SQLCandidate(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    candidate_id: str
    request_id: str
    database_id: str
    bundle_id: str
    snapshot_id: str
    join_plan_id: str
    intent_sha256: str
    sql: str
    selected_tables: tuple[str, ...]
    selected_columns: tuple[str, ...]
    assumptions: tuple[str, ...]
    model: str
    model_revision: str
    prompt_version: str
    prompt_sha256: str
    context_sha256: str
    settings_json: str
    raw_response_json: str
    prompt_tokens: int
    output_tokens: int
    elapsed_ms: float
    load_ms: float
    validation_status: Literal['PENDING'] = 'PENDING'
    derivation: SQLDerivation | None = Field(default=None, exclude_if=lambda value: value is None)
