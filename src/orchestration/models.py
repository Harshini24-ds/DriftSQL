"""Final request outcome; EEVA approval and downstream outcomes stay explicit."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator
from src.eeva.decision import Decision
from src.execution.models import ExecutionResult
from src.join_reasoning import JoinPlan
from src.query_intelligence.pipeline import QueryAnalysisResult
from src.self_correction import CorrectionResult
from src.orchestration.diagnostics import PipelineDiagnostic


class ClarificationAnswer(BaseModel):
    """User intent only. No source, permission, role, policy or session fields."""
    model_config = ConfigDict(extra='forbid', frozen=True, str_strip_whitespace=True)
    revised_question: str | None = Field(default=None, min_length=1, max_length=20000)
    projections: tuple[str, ...] | None = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode='after')
    def has_answer(self):
        if self.revised_question is None and self.projections is None:
            raise ValueError('Clarify the question or select output columns')
        return self


class ClarificationPrompt(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    instruction: str
    unresolved_terms: tuple[str, ...]
    projections_required: bool = False
    selectable_columns: tuple[str, ...] = ()
    cycles_remaining: int = Field(ge=0, le=2)


class PipelineResult(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    trace_id: str
    request_id: str
    database_id: str
    decision: Decision
    decision_stage: str
    status: Literal['REJECTED', 'NEEDS_CLARIFICATION', 'BLOCKED', 'EVIDENCE_READY', 'SQL_READY', 'EXECUTED', 'FAILED']
    reason_codes: tuple[str, ...]
    explanation: str
    root_trace_id: str | None = None
    parent_trace_id: str | None = None
    clarification: ClarificationPrompt | None = None
    diagnostic: PipelineDiagnostic | None = None
    eeva_decision: Decision | None = None
    analysis: QueryAnalysisResult | None = None
    join_plan: JoinPlan | None = None
    correction: CorrectionResult | None = None
    execution: ExecutionResult | None = None
    clarification_cycles: int = 0
    sql_model_calls: int = 0
    elapsed_ms: float
