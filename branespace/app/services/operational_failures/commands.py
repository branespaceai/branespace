"""Small transaction adapters for host-authored operational observations."""

from contextlib import contextmanager
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    SQLiteDatabaseSessionFactory,
    database_path,
)
from branespace.data_layer.sqlite.operational_failures.store import SQLiteOperationalFailureStore
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.services.status.operational import OperationalFailureService


def service_for_connection(connection):
    transactions = SQLiteUnitOfWork(connection)
    store = SQLiteOperationalFailureStore(connection)
    service = OperationalFailureService(
        store=store,
        events=SQLiteEventStore(connection),
        branes=SQLiteBraneStore(connection),
        relations=SQLiteRelationStore(connection),
        transactions=transactions,
    )
    return service, transactions, store


@contextmanager
def operational_connection(home: Path, connection=None, *, readonly=False):
    if connection is not None:
        yield connection
    else:
        sessions = SQLiteDatabaseSessionFactory(database_path(home))
        with sessions.readonly() if readonly else sessions.existing() as opened:
            yield opened


def record_observation(home, observation, connection=None):
    """Report a known boundary failure without replacing its original outcome."""
    try:
        with operational_connection(home, connection) as opened:
            service, transactions, _ = service_for_connection(opened)
            with transactions.transaction() as scope:
                return service.observe_failure(observation, scope=scope)
    except Exception:
        mark_reporting_unavailable(home)
        return None


def read_active_failure(home, problem_key, connection=None):
    """Capture an optional prior revision; None supplies no resolution proof."""
    try:
        with operational_connection(home, connection, readonly=True) as opened:
            return SQLiteOperationalFailureStore(opened).get_active(problem_key)
    except Exception:
        # A lookup loses no new observation. Skip conditional resolution; later
        # failures still publish independently and status validates its own read.
        return None


def read_failure_history(connection, failure_id, *, limit=100, after=0):
    """Read canonical episode history on the caller's existing snapshot."""
    return SQLiteOperationalFailureStore(connection).history(failure_id, limit=limit, after=after)


def list_active_failures(connection, *, limit=100, after=""):
    """Read the bounded active projection on the caller's existing snapshot."""
    return SQLiteOperationalFailureStore(connection).list_active(limit=limit, after=after)


def resolve_observation(home, failure_id, expected_revision, evidence, connection=None):
    from branespace.kernel.domain.substrate.operational_failures import OperationalFailureConflict

    try:
        with operational_connection(home, connection) as opened:
            service, transactions, _ = service_for_connection(opened)
            with transactions.transaction() as scope:
                return service.resolve_failure(
                    failure_id=failure_id,
                    expected_revision=expected_revision,
                    evidence=evidence,
                    scope=scope,
                )
    except OperationalFailureConflict:
        return None
    except Exception:
        mark_reporting_unavailable(home)
        return None


def mark_reporting_unavailable(home):
    import logging

    from branespace.data_layer.sqlite.operational_failures.reporting_health import (
        mark_reporting_unavailable as mark,
    )

    try:
        mark(home)
    except OSError:
        # No storage guarantee is possible when both the ledger and local
        # completeness marker are unwritable. Never expose the exception/path.
        logging.getLogger(__name__).error("operational_reporting_unavailable")
