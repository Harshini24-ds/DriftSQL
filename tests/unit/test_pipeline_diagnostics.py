"""Fixed error classifications; driver text and credentials never serialize."""
import pytest
import psycopg
from src.orchestration.diagnostics import classify_failure, source_call, SourceDependencyError


@pytest.mark.parametrize('error,code', [
    (psycopg.errors.InvalidPassword('private-secret'), 'DB_AUTHENTICATION_FAILED'),
    (psycopg.OperationalError('password authentication failed password=private-secret'), 'DB_AUTHENTICATION_FAILED'),
    (psycopg.OperationalError('fe_sendauth: no password supplied private-secret'), 'DB_AUTHENTICATION_FAILED'),
    (psycopg.errors.InvalidCatalogName('private-secret'), 'DB_NOT_FOUND'),
    (psycopg.errors.UndefinedObject('role "private-secret" does not exist'), 'DB_ROLE_NOT_FOUND'),
    (psycopg.errors.InsufficientPrivilege('private-secret'), 'PERMISSION_DENIED'),
    (psycopg.errors.QueryCanceled('private-secret'), 'DEPENDENCY_TIMEOUT'),
    (psycopg.OperationalError('timeout expired private-secret'), 'DEPENDENCY_TIMEOUT'),
    (psycopg.OperationalError('connection refused password=private-secret'), 'DB_CONNECTION_FAILED'),
    (FileNotFoundError('private-secret'), 'SOURCE_NOT_FOUND'),
    (ValueError('private-secret'), 'SOURCE_OR_CONFIGURATION_INVALID'),
    (KeyError('private-secret'), 'SOURCE_OR_CONFIGURATION_INVALID'),
    (TypeError('private-secret'), 'SOURCE_OR_CONFIGURATION_INVALID'),
    (PermissionError('private-secret'), 'PERMISSION_DENIED'),
    (TimeoutError('private-secret'), 'DEPENDENCY_TIMEOUT'),
    (RuntimeError('private-secret'), 'STAGE_FAILED'),
])
def test_failures_have_actionable_codes_without_private_error_text(error, code):
    diagnostic = classify_failure(error, operation='LIVE_CATALOG')
    assert diagnostic.code == code and diagnostic.operation == 'LIVE_CATALOG'
    assert diagnostic.action and 'private-secret' not in diagnostic.model_dump_json()


def test_invalid_sqlstate_is_not_copied_into_diagnostic():
    class Error(Exception): sqlstate = 'private-secret'
    assert classify_failure(Error(), operation='LIVE_CATALOG').sqlstate is None


def test_source_wrapper_retains_the_exact_dependency_operation_only():
    def fail(): raise psycopg.errors.InvalidPassword('password=private-secret')
    with pytest.raises(SourceDependencyError) as caught:
        source_call('LIVE_CATALOG', fail)
    diagnostic = classify_failure(caught.value, operation='READ_APPROVED_SOURCES')
    assert diagnostic.operation == 'LIVE_CATALOG' and diagnostic.sqlstate == '28P01'
    assert 'private-secret' not in str(caught.value)


def test_successful_source_call_returns_data_without_modification():
    expected = {'schema_hash': 'example'}
    assert source_call('LIVE_CATALOG', lambda: expected) is expected
