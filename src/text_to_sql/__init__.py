"""Bundle-only SQL generation; all returned candidates await Stage 2 validation."""
from .gateway import generate_sql
from .models import GenerationSettings, ModelCompletion, SQLCandidate, SQLModelProvider

__all__ = ['generate_sql', 'GenerationSettings', 'ModelCompletion', 'SQLCandidate', 'SQLModelProvider']
