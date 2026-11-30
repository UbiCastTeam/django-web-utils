from contextlib import contextmanager

from django.db import connection, connections
from django.db.utils import load_backend, OperationalError
import psycopg
import pytest

from django_web_utils.db_utils import is_db_connection_error


@contextmanager
def another_connection(**settings):
    conn = None
    try:
        db_settings = {**connections.databases['default'], **settings}
        backend = load_backend(db_settings['ENGINE'])
        conn = backend.DatabaseWrapper(db_settings)
        yield conn
    finally:
        if conn:
            conn.close()


def get_chained_error(error, cause):
    try:
        raise error from cause
    except Exception as err:
        return err


def get_django_error(driver_error):
    # Reproduce the way Django wraps errors of the database driver
    return get_chained_error(OperationalError(*driver_error.args), driver_error)


@pytest.mark.parametrize('error, expected', [
    pytest.param(None, False, id='None'),
    pytest.param(ValueError('nope'), False, id='ValueError'),
    pytest.param(OperationalError('nope'), False, id='OperationalError-without-cause'),
    pytest.param(type('OperationalError', (Exception,), {})('nope'), False, id='OperationalError-other-driver'),
    pytest.param(psycopg.OperationalError('server closed the connection unexpectedly'), True, id='psycopg-raw'),
    pytest.param(get_chained_error(psycopg.OperationalError('connection socket closed'), OSError(9, 'Bad file')), True,
                 id='psycopg-raw-with-cause'),
    pytest.param(psycopg.errors.AdminShutdown('nope'), True, id='psycopg-raw-AdminShutdown-57P01'),
    pytest.param(psycopg.errors.DeadlockDetected('nope'), False, id='psycopg-raw-DeadlockDetected-40P01'),
    pytest.param(get_django_error(psycopg.OperationalError('SSL SYSCALL error: EOF detected')), True, id='no-sqlstate'),
    pytest.param(get_django_error(psycopg.errors.ConnectionFailure('nope')), True, id='ConnectionFailure-08006'),
    pytest.param(get_django_error(psycopg.errors.AdminShutdown('nope')), True, id='AdminShutdown-57P01'),
    pytest.param(get_django_error(psycopg.errors.CannotConnectNow('nope')), True, id='CannotConnectNow-57P03'),
    pytest.param(get_django_error(psycopg.errors.DatabaseDropped('nope')), True, id='DatabaseDropped-57P04'),
    pytest.param(get_django_error(psycopg.errors.IdleSessionTimeout('nope')), True, id='IdleSessionTimeout-57P05'),
    pytest.param(get_django_error(psycopg.errors.DeadlockDetected('nope')), False, id='DeadlockDetected-40P01'),
    pytest.param(get_django_error(psycopg.errors.LockNotAvailable('nope')), False, id='LockNotAvailable-55P03'),
    pytest.param(get_django_error(psycopg.errors.QueryCanceled('nope')), False, id='QueryCanceled-57014'),
    pytest.param(get_django_error(psycopg.errors.DiskFull('nope')), False, id='DiskFull-53100'),
])
def test_is_db_connection_error(error, expected):
    assert is_db_connection_error(error) is expected


def test_is_db_connection_error__psycopg2_like():
    # psycopg2 errors use the "pgcode" attribute instead of "sqlstate"
    class Psycopg2Error(Exception):
        __module__ = 'psycopg2'
        pgcode = None

    assert is_db_connection_error(get_django_error(Psycopg2Error('could not connect to server'))) is True
    Psycopg2Error.pgcode = '40P01'
    assert is_db_connection_error(get_django_error(Psycopg2Error('deadlock detected'))) is False


def test_is_db_connection_error__other_driver_with_sqlstate():
    # Other drivers can have a "sqlstate" attribute (like mysql-connector), their errors must not be ignored
    class MySQLError(Exception):
        __module__ = 'mysql.connector.errors'
        sqlstate = None

    assert is_db_connection_error(get_django_error(MySQLError('Lock wait timeout exceeded'))) is False


@pytest.mark.django_db
def test_is_db_connection_error__connection_refused():
    with another_connection(PORT=1) as conn:
        with pytest.raises(OperationalError) as exc_info:
            conn.ensure_connection()
    assert is_db_connection_error(exc_info.value) is True


@pytest.mark.django_db
def test_is_db_connection_error__connection_terminated():
    with another_connection() as conn:
        conn.ensure_connection()
        with connection.cursor() as cursor:
            # Wait for the termination of the backend (5 seconds max) to avoid flaky results
            cursor.execute('SELECT pg_terminate_backend(%s, 5000)', [conn.connection.info.backend_pid])
        with pytest.raises(OperationalError) as exc_info:
            with conn.cursor() as cursor:
                cursor.execute('SELECT 1')
    assert is_db_connection_error(exc_info.value) is True


@pytest.mark.django_db
def test_is_db_connection_error__statement_timeout():
    with pytest.raises(OperationalError) as exc_info:
        with connection.cursor() as cursor:
            cursor.execute("SET LOCAL statement_timeout = '10ms'")
            cursor.execute('SELECT pg_sleep(1)')
    assert is_db_connection_error(exc_info.value) is False
