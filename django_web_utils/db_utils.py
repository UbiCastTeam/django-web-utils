"""
Database utility functions.

This module must not import Django or any database driver because it is used in contexts where they are not available.
"""

# PostgreSQL error codes (SQLSTATE) related to the availability of the database server.
# The class "08" (connection exception) is also considered as a connection error.
# https://www.postgresql.org/docs/current/errcodes-appendix.html
DB_CONNECTION_SQLSTATES = {
    '57P01',  # admin_shutdown: terminating connection due to administrator command
    '57P02',  # crash_shutdown: terminating connection because of crash of another server process
    '57P03',  # cannot_connect_now: the database system is starting up
    '57P04',  # database_dropped: terminating connection because the database was dropped
    '57P05',  # idle_session_timeout: terminating connection due to idle-session timeout
}

# Root modules of the supported database drivers
PSYCOPG_MODULES = {'psycopg', 'psycopg2'}


def _is_operational_error(error: BaseException) -> bool:
    # Classes are checked by name to avoid importing Django or database drivers.
    # The parent classes are checked because drivers use subclasses (like "psycopg.errors.AdminShutdown").
    return any(cls.__name__ == 'OperationalError' for cls in type(error).__mro__)


def _get_psycopg_error(error: BaseException) -> BaseException | None:
    # Django wraps the errors of the database driver, the original error is available in "__cause__".
    # The error itself is checked first because psycopg errors can also have a cause (like an "OSError").
    for err in (error, error.__cause__):
        if err is not None and type(err).__module__.split('.')[0] in PSYCOPG_MODULES:
            return err
    return None


def is_db_connection_error(error: BaseException | None) -> bool:
    """
    Check if the given error is an "OperationalError" caused by a database connection problem.
    Like:
        OperationalError: could not connect to server: Connection refused
        OperationalError: server closed the connection unexpectedly
        OperationalError: SSL SYSCALL error: EOF detected
        OperationalError: terminating connection due to administrator command
    Other operational errors (deadlock, lock timeout, statement timeout, etc.) are not considered as connection errors.

    Only PostgreSQL drivers (psycopg and psycopg2) are supported. Errors from other drivers (like MySQL or SQLite)
    are never considered as connection errors.
    """
    if error is None or not _is_operational_error(error):
        return False
    psycopg_error = _get_psycopg_error(error)
    if psycopg_error is None:
        # Unsupported database driver
        return False
    # The SQLSTATE code is in "sqlstate" for psycopg and in "pgcode" for psycopg2
    sqlstate = getattr(psycopg_error, 'sqlstate', None) or getattr(psycopg_error, 'pgcode', None)
    if not sqlstate:
        # Errors without SQLSTATE code are raised by the client library (libpq),
        # it happens when the connection to the server failed or was lost.
        return True
    return sqlstate.startswith('08') or sqlstate in DB_CONNECTION_SQLSTATES
