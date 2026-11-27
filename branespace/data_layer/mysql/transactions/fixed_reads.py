"""Fixed adapter reads own their transport through acknowledged snapshot cleanup.

These operations never release a connection or accept an application callback.
Generic observation phases retain their native identity and mutation guards.
"""

from contextlib import contextmanager
from threading import get_ident

from pymysql.constants.SERVER_STATUS import SERVER_STATUS_IN_TRANS

from branespace.data_layer.common.transactions.admission import (
    current_confirmation_inputs,
    require_current_confirmation,
)
from branespace.data_layer.common.transactions.schema_current.maintenance import decode_head
from branespace.data_layer.mysql.database.statements import execute, rows
from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangesUnavailable,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionRollbackOutcomeUnknownError,
    TransactionScopeError,
)


def _profile_observation(connection):
    records = rows(
        connection,
        "SELECT core_schema_current.*,DATABASE() AS profile_database,"
        "CURRENT_USER() AS profile_principal,CURRENT_ROLE() AS profile_roles "
        "FROM core_schema_current LIMIT 2",
    )
    contexts = tuple(
        tuple(
            record.pop(name)
            for name in (
                "profile_database",
                "profile_principal",
                "profile_roles",
            )
        )
        for record in records
    )
    head = decode_head(records)
    context = contexts[0]
    if any(type(value) is not str or not value for value in context):
        raise TransactionScopeError("Fixed MySQL profile has no native context.")
    return head, context


def _physical_profile(transactions):
    from branespace.data_layer.mysql.transactions.connections import MySQLRuntimeConnections

    owner = transactions._structural_profile_owner
    if type(owner) is MySQLRuntimeConnections and owner._revision is not None:
        return owner.clock_profile(transactions._connection)
    return None


def _native_profile_observation(connection, *, completed=False):
    """Fresh context, plus the post-rollback revision needed without read locks."""
    records = rows(
        connection,
        "SELECT "
        + ("revision,complete," if completed else "")
        + "DATABASE() AS profile_database,CURRENT_USER() AS profile_principal,"
        "CURRENT_ROLE() AS profile_roles"
        + (" FROM core_schema_current WHERE singleton=1 LIMIT 2" if completed else ""),
    )
    if len(records) != 1:
        raise TransactionScopeError("Fixed MySQL native profile is ambiguous.")
    record = records[0]
    context = tuple(
        record[name]
        for name in (
            "profile_database",
            "profile_principal",
            "profile_roles",
        )
    )
    if any(type(value) is not str or not value for value in context):
        raise TransactionScopeError("Fixed MySQL profile has no native context.")
    revision = record.get("revision") if completed else None
    if completed and (
        type(revision) is not int
        or not 1 <= revision < 2**63 - 1
        or type(record["complete"]) is not int
        or record["complete"] != 1
    ):
        raise TransactionScopeError("Fixed MySQL schema revision is unavailable.")
    return revision, context


def acquire_currentness_probe(session, components):
    with currentness_snapshot(session, components) as (observation, clock, _):
        return observation, clock


@contextmanager
def read_boundary(session):
    """Closed reads confirm maintenance generation after native cleanup.

    MySQL user locks have no shared mode. The fresh autocommit observation
    detects supported maintenance even when it restores equivalent data.
    This owner accepts no callback or native handle from its caller.
    """
    transactions, connection = session.transactions, session._connection
    try:
        physical = _physical_profile(transactions)
        with _snapshot(transactions):
            profile = (
                _profile_observation(connection)
                if physical is None
                else _native_profile_observation(connection)
            )
            if physical is not None and profile[1] != physical.context:
                raise TransactionScopeError("Fixed MySQL native profile changed.")
            yield profile
        if physical is None:
            if _profile_observation(connection) != profile:
                raise TransactionScopeError("MySQL structural profile changed during fixed read.")
        else:
            revision, context = _native_profile_observation(connection, completed=True)
            transactions._require_structure_revision(revision)
            if context != profile[1]:
                raise TransactionScopeError("MySQL native profile changed during fixed read.")
    except BaseException:
        transactions._structural_profile_candidate = None
        transactions._retire_observation()
        raise


@contextmanager
def currentness_snapshot(session, components):
    """Only fixed SELECTs run between acknowledged native transaction controls."""
    from branespace.data_layer.common.transactions.fact_readers import _current_clock
    from branespace.data_layer.common.transactions.observations import retained_clock_profile
    from branespace.data_layer.mysql.transactions.observations import begin_custody, observe

    transactions, connection = session.transactions, session._connection
    initialized = False

    def witness():
        nonlocal initialized
        value = observe(connection) if initialized else begin_custody(connection)
        initialized = True
        if value is None or not value.readonly or value.isolation != "REPEATABLE-READ":
            raise TransactionScopeError("Fixed MySQL facts lost their native read-only owner.")
        return value

    with read_boundary(session) as (head, context):
        eligible = (
            True
            if head is None
            else retained_clock_profile(transactions, components, head, context)
        )
        observation, clock = _current_clock(session, components, eligible=eligible)
        yield observation, clock, witness


@contextmanager
def _snapshot(transactions):
    """Private native lifetime used only by the fixed operations below."""
    if type(transactions) is not MySQLUnitOfWork or transactions._storage_phase is not None:
        raise TransactionScopeError("Fixed MySQL read requires an idle native owner.")
    transactions._require_idle()
    connection, thread = transactions._connection, get_ident()
    transactions.observations.clear()
    try:
        execute(connection, "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        execute(connection, "START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
        transactions._reading, transactions._read_thread = True, thread
        yield
        if (
            transactions._connection is not connection
            or transactions._uncertain
            or transactions._observation_retired
            or not transactions._reading
            or transactions._read_thread != get_ident()
            or get_ident() != thread
            or transactions._scope is not None
            or transactions._storage_phase is not None
            or not connection.get_autocommit()
            or not connection.server_status & SERVER_STATUS_IN_TRANS
            or not connection.server_status & 8192  # Native IN_TRANS_READONLY flag.
        ):
            raise TransactionScopeError("Fixed MySQL read lost its owned snapshot.")
    except BaseException:
        transactions._retire_observation()
        raise
    finally:
        try:
            transactions._rollback(require_active=False)
        except BaseException:
            transactions._uncertain = True
            transactions._retire_observation()
            raise TransactionRollbackOutcomeUnknownError(
                "MySQL refresh snapshot rollback could not be confirmed."
            ) from None
        finally:
            transactions._reading, transactions._read_thread = False, None
            transactions._read_token = None
            transactions.observations.clear()


def confirm_admission(owner, *, cursor=None, frontier_runtime_only=None):
    """Read fresh admission on a transport dedicated to this fixed operation."""
    from branespace.data_layer.mysql.extensions.preparation_changes import (
        MySQLProfilePreparationChangeReader,
    )
    from branespace.data_layer.mysql.runtime.history import _read_current_admission

    if type(owner) is not MySQLProfilePreparationChangeReader:
        raise ProfilePreparationChangesUnavailable("profile_preparation_changes_unavailable")
    with owner._lock:
        try:
            if owner._closed or owner._oauth_confirmation_only:
                raise ValueError
            owner._used = True
            inputs = current_confirmation_inputs(owner, cursor=cursor)
            with owner._open(require_cleanup=True) as transactions, _snapshot(transactions):
                if frontier_runtime_only is None:
                    observation = _read_current_admission(owner._connection, **inputs)
                else:
                    from branespace.data_layer.common.transactions.admission_rows import (
                        read_current_preparation_frontier,
                    )

                    observation, changes = read_current_preparation_frontier(
                        owner._connection,
                        dialect="mysql",
                        runtime_only=frontier_runtime_only,
                        **inputs,
                    )
                require_current_confirmation(
                    observation,
                    **(inputs if frontier_runtime_only is None else dict(inputs, cursor=None)),
                )
            return observation if frontier_runtime_only is None else changes
        except BaseException as error:
            if not isinstance(error, Exception):
                raise
            raise ProfilePreparationChangesUnavailable(
                "profile_preparation_changes_unavailable"
            ) from None
