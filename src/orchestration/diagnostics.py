"""Classify dependency failures without persisting raw errors or credentials."""
import re
import psycopg
from pydantic import BaseModel, ConfigDict, Field


class PipelineDiagnostic(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    code: str
    operation: str
    error_type: str
    sqlstate: str | None = Field(default=None, pattern=r'^[A-Z0-9]{5}$')
    message: str
    action: str


class SourceDependencyError(RuntimeError):
    def __init__(self, diagnostic):
        self.diagnostic = diagnostic
        super().__init__(diagnostic.code)


def classify_failure(exc, *, operation):
    if isinstance(exc, SourceDependencyError):
        return exc.diagnostic
    state = getattr(exc, 'sqlstate', None)
    if not isinstance(state, str) or not re.fullmatch(r'[A-Z0-9]{5}', state):
        state = None
    database_error = isinstance(exc, psycopg.Error)
    # Connection failures sometimes have no SQLSTATE. Inspect known markers
    # only to choose a fixed message. Never return/store the exception text.
    text = str(exc).casefold() if database_error else ''
    if database_error and (state in {'28P01', '28000'} or 'password authentication failed' in text
            or 'no password supplied' in text):
        code, message, action = ('DB_AUTHENTICATION_FAILED', 'PostgreSQL rejected the login credentials.',
            'Re-enter the configured login password using --prompt-password. Check DRIFTSQL_TEST_DSN privately if it is set.')
    elif isinstance(exc, PermissionError) or state == '42501':
        code, message, action = ('PERMISSION_DENIED', 'The configured identity or runtime role was denied access.',
            'Verify the configured login can use the runtime role and that the role has the required read access.')
    elif database_error and (state == '3D000' or ('database ' in text and 'does not exist' in text)):
        code, message, action = ('DB_NOT_FOUND', 'The configured PostgreSQL database was not found.',
            'Check --database or the database named in DRIFTSQL_TEST_DSN.')
    elif database_error and state == '42704' and 'role ' in text:
        code, message, action = ('DB_ROLE_NOT_FOUND', 'The configured PostgreSQL runtime role was not found.',
            'Verify the project reader role exists in this database server.')
    elif isinstance(exc, TimeoutError) or state == '57014' or (database_error and
            any(marker in text for marker in ('timeout expired', 'connection timeout', 'timed out'))):
        code, message, action = ('DEPENDENCY_TIMEOUT', 'The dependency did not complete within its time limit.',
            'Check the database/model service and connection settings before retrying.')
    elif isinstance(exc, psycopg.OperationalError):
        code, message, action = ('DB_CONNECTION_FAILED', 'The PostgreSQL connection could not be established or maintained.',
            'Check the PostgreSQL service, host/port, login and database settings. Use --prompt-password to enter fresh credentials.')
    elif isinstance(exc, FileNotFoundError):
        code, message, action = ('SOURCE_NOT_FOUND', 'A required approved source file could not be loaded.',
            'Check the project source files for the reported operation; do not replace them with unapproved evidence.')
    elif isinstance(exc, (ValueError, KeyError, TypeError)):
        code, message, action = ('SOURCE_OR_CONFIGURATION_INVALID', 'Source data or dependency configuration failed validation.',
            'Validate the approved source/configuration associated with the reported operation.')
    else:
        code, message, action = ('STAGE_FAILED', 'The dependency operation failed.',
            'Use the operation and error type in this diagnostic to inspect the configured dependency.')
    error_type = ('PostgreSQLError' if database_error else 'FileNotFoundError' if isinstance(exc, FileNotFoundError)
        else 'PermissionError' if isinstance(exc, PermissionError) else 'TimeoutError' if isinstance(exc, TimeoutError)
        else 'ValueError' if isinstance(exc, ValueError) else 'KeyError' if isinstance(exc, KeyError)
        else 'TypeError' if isinstance(exc, TypeError) else 'Exception')
    return PipelineDiagnostic(code=code, operation=operation, error_type=error_type, sqlstate=state,
        message=message, action=action)


def source_call(operation, function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except Exception as exc:
        raise SourceDependencyError(classify_failure(exc, operation=operation)) from None
