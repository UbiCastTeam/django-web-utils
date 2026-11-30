import logging

from django.core import mail
import psycopg
import pytest

from django_web_utils.logging_utils import IgnoreDatabaseErrors, ThrottledAdminEmailHandler

from .test_db_utils import get_django_error


def test_limit(settings):
    handler = ThrottledAdminEmailHandler()
    for _i in range(15):
        record = logging.LogRecord(
            name='app.test', level=logging.INFO, pathname='app/test.py',
            lineno=10, msg='The message', args={}, exc_info=None
        )
        handler.emit(record)
    mailinbox = [m.to[0] for m in mail.outbox]
    assert mailinbox == 10 * [settings.MANAGERS[0]]


@pytest.mark.parametrize('error, expected', [
    pytest.param(None, True, id='no-error'),
    pytest.param(ValueError('nope'), True, id='ValueError'),
    pytest.param(
        get_django_error(psycopg.OperationalError('server closed the connection unexpectedly')), False,
        id='OperationalError-connection'
    ),
    pytest.param(
        get_django_error(psycopg.errors.DeadlockDetected('deadlock detected')), True,
        id='OperationalError-deadlock'
    ),
])
def test_ignore_database_errors(error, expected):
    record = logging.LogRecord(
        name='app.test', level=logging.ERROR, pathname='app/test.py', lineno=10, msg='The message', args={},
        exc_info=(type(error), error, None) if error is not None else None
    )
    assert IgnoreDatabaseErrors().filter(record) is expected
