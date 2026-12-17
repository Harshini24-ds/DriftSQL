"""Bounded SQL-level correction; never changes the EEVA evidence decision."""
from .controller import CorrectionAttempt, CorrectionResult, correct_sql
__all__=['CorrectionAttempt','CorrectionResult','correct_sql']
