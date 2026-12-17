"""At most two SQL repairs, fixed evidence/model settings and full revalidation."""
from typing import Literal
from pydantic import BaseModel, ConfigDict
from src.sql_validation import validate_candidate
from src.sql_validation.models import SQLValidationResult
from src.text_to_sql.gateway import canonical_json, repair_sql
from src.text_to_sql.models import SQLCandidate
from src.text_to_sql.record_count import derive_record_count

class CorrectionAttempt(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True)
    attempt: int
    previous_candidate_id: str
    candidate: SQLCandidate | None=None
    validation: SQLValidationResult | None=None
    error_code: str | None=None
    kind: Literal['MODEL','RECORD_COUNT']='MODEL'

class CorrectionResult(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True)
    status: Literal['VALIDATED','STRUCTURAL_ONLY','FAILED']
    stop_reason: str
    candidate: SQLCandidate
    validation: SQLValidationResult
    attempts: tuple[CorrectionAttempt,...]
    max_attempts: int

def _signature(validation):
    return tuple(sorted((item.code.value,item.message) for item in validation.diagnostics))

def correct_sql(question,intent,bundle,plan,initial,*,provider,settings,environment=None,max_attempts=2):
    if type(max_attempts) is not int or not 0<=max_attempts<=2:
        raise ValueError('SQL correction permits at most two attempts')
    current=initial;validation=validate_candidate(current,intent,bundle,plan,environment=environment);attempts=[]
    def finish(reason):
        status='VALIDATED' if validation.passed else ('STRUCTURAL_ONLY' if validation.structural_passed else 'FAILED')
        if reason in {'NO_PROGRESS','REPEATED_DIAGNOSTIC','PROVIDER_ERROR','UNRECOVERABLE','ATTEMPTS_EXHAUSTED'}:
            status='FAILED'
        return CorrectionResult(status=status,stop_reason=reason,candidate=current,validation=validation,
                                attempts=tuple(attempts),max_attempts=max_attempts)
    if validation.structural_passed: return finish('NO_CORRECTION_NEEDED')
    if (current.model,current.model_revision,current.settings_json)!=(
            settings.model,settings.model_revision,canonical_json(settings.model_dump(mode='json'))):
        return finish('SETTINGS_CHANGED')
    fingerprints={validation.normalized_ast_sha256 or validation.source_sql_sha256}
    signatures={_signature(validation)}
    for index in range(1,max_attempts+1):
        if not validation.diagnostics or any(not d.recoverable for d in validation.diagnostics):
            return finish('UNRECOVERABLE')
        previous=current
        try:
            repaired=(derive_record_count(previous,intent,bundle,plan)
                if all(d.code.value=='COLUMN_NOT_FOUND' for d in validation.diagnostics) else None)
            kind='RECORD_COUNT' if repaired is not None else 'MODEL'
            if repaired is None:
                repaired=repair_sql(question,intent,bundle,plan,previous,validation,provider=provider,settings=settings)
        except (ValueError,OSError,TimeoutError,KeyError,TypeError):
            attempts.append(CorrectionAttempt(attempt=index,previous_candidate_id=previous.candidate_id,error_code='REPAIR_PROVIDER_FAILED'))
            return finish('PROVIDER_ERROR')
        checked=validate_candidate(repaired,intent,bundle,plan,environment=environment)
        attempts.append(CorrectionAttempt(attempt=index,previous_candidate_id=previous.candidate_id,
                                          candidate=repaired,validation=checked,kind=kind))
        current,validation=repaired,checked
        if checked.structural_passed: return finish('REPAIRED')
        fingerprint=checked.normalized_ast_sha256 or checked.source_sql_sha256
        if fingerprint in fingerprints: return finish('NO_PROGRESS')
        if _signature(checked) in signatures: return finish('REPEATED_DIAGNOSTIC')
        fingerprints.add(fingerprint);signatures.add(_signature(checked))
    if validation.diagnostics and any(not d.recoverable for d in validation.diagnostics): return finish('UNRECOVERABLE')
    return finish('ATTEMPTS_EXHAUSTED')
