"""Fresh live validation is mandatory; saved PASS artifacts are not grants."""
from hashlib import sha256
from time import perf_counter
from src.execution.models import ExecutionLimits, ExecutionResult
from src.sql_validation import validate_candidate

def execute_candidate(candidate,intent,bundle,plan,*,backend=None,limits=None):
    limits=limits or ExecutionLimits();start=perf_counter();validation=None
    def result(status,message,**extra):
        return ExecutionResult(status=status,message=message,request_id=intent.request_id,database_id=intent.database_id,
            candidate_id=candidate.candidate_id,bundle_id=bundle.bundle_id,join_plan_id=plan.plan_id,
            validation=validation,elapsed_ms=(perf_counter()-start)*1000,**extra)
    if backend is None:
        return result('REJECTED','A trusted live backend is required.',error_code='LIVE_BACKEND_REQUIRED')
    try:
        environment=backend.environment
    except AttributeError:
        return result('REJECTED','The backend has no trusted validation environment.',error_code='LIVE_BACKEND_REQUIRED')
    if environment is None:
        return result('REJECTED','A trusted live validation environment is required.',error_code='LIVE_BACKEND_REQUIRED')
    validation=validate_candidate(candidate,intent,bundle,plan,environment=environment)
    if not validation.passed or not validation.live_checks_performed or not validation.normalized_sql:
        denied=any(d.code.value=='PERMISSION_FAILURE' for d in validation.diagnostics)
        return result('PERMISSION_DENIED' if denied else 'REJECTED',
                      'Fresh live SQL validation did not pass.',error_code='VALIDATION_NOT_PASS')
    sql=validation.normalized_sql;fingerprint=sha256(sql.encode('utf-8')).hexdigest()
    try:
        raw=backend.execute_readonly(sql,limits)
        if (raw.executed_sql_sha256!=fingerprint or len(raw.rows)>limits.max_rows
                or len(raw.rows_json.encode('utf-8'))>limits.max_bytes):
            return result('ERROR','The backend result violated its binding or size limit.',error_code='BACKEND_CONTRACT_FAILURE')
        return result('EXECUTED','Read-only query completed.',sql_sha256=fingerprint,rows_json=raw.rows_json,
            row_count=len(raw.rows),truncated=raw.truncated,truncation_reason=raw.truncation_reason,execution_ms=raw.elapsed_ms)
    except Exception as exc:
        state=getattr(exc,'sqlstate',None)
        if isinstance(exc,PermissionError) or state=='42501':
            return result('PERMISSION_DENIED','Database permission denied; no retry was attempted.',error_code='PERMISSION_DENIED')
        if isinstance(exc,TimeoutError) or state=='57014':
            return result('TIMED_OUT','The read-only query exceeded its time limit; no retry was attempted.',error_code='QUERY_TIMEOUT')
        return result('ERROR','The read-only query failed; no retry was attempted.',error_code='DATABASE_EXECUTION_FAILED')
