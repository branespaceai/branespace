"""Adapter-owned native read admission and acknowledged snapshot cleanup.

Fixed acquisitions accept no callback. Observed snapshots share their native
control commands, retaining transaction identity and mutation witnesses around
the callback interval; they never inherit the fixed acquisition's exemption.
"""

from contextlib import contextmanager, suppress
from threading import get_ident

from branespace.data_layer.common.transactions.admission import (
    current_confirmation_inputs,
    require_current_confirmation,
)
from branespace.data_layer.common.transactions.schema_current.maintenance import decode_head
from branespace.data_layer.sqlserver.database.connection import owned_cursor
from branespace.data_layer.sqlserver.database.locks import _lock_key
from branespace.data_layer.sqlserver.database.statements import identifier, rows
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangesUnavailable,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionRollbackOutcomeUnknownError,
    TransactionScopeError,
)

_BEGIN = (
    "IF @@TRANCOUNT<>0 OR (@@OPTIONS & 2)<>0 "
    # THROW honors XACT_ABORT and could roll back the foreign transaction being
    # refused. RAISERROR preserves it; RETURN prevents the rest of this batch.
    "BEGIN RAISERROR('Private SQL Server read requires an idle explicit session.',16,1); "
    "RETURN; END; "
    "SET TRANSACTION ISOLATION LEVEL SNAPSHOT; BEGIN TRANSACTION;"
)
_END = (
    "IF @@TRANCOUNT<>1 OR XACT_STATE()<>1 "
    "THROW 51000,'Private SQL Server read lost its snapshot.',1; "
    "ROLLBACK TRANSACTION; SET TRANSACTION ISOLATION LEVEL READ COMMITTED;"
)
_ABORT = "IF @@TRANCOUNT>0 ROLLBACK TRANSACTION;"


def _maintenance_controls(connection):
    """One entry and one exit command own both fixed-read maintenance locks."""
    database, namespace = connection.destination.database, connection.destination.namespace
    keys = tuple(_lock_key(namespace, purpose) for purpose in ("initialization", "managed:barrier"))
    prefix = identifier(database) + ".sys."
    start = "SET TRANSACTION ISOLATION LEVEL SNAPSHOT; BEGIN TRANSACTION;"
    acquire, held, release = [], [], []
    for key in keys:
        # Keys are adapter-generated hexadecimal digests, never caller SQL.
        mode = f"APPLOCK_MODE('public','{key}','Session')"
        acquire.extend(
            (
                f"IF {mode}<>'NoLock' BEGIN RAISERROR('Fixed read exclusion already owned.',16,1); RETURN; END; ",
                f"EXEC @result={prefix}sp_getapplock @Resource='{key}',@LockMode='Shared',"
                "@LockOwner='Session',@LockTimeout=0,@DbPrincipal='public'; ",
                "IF @result NOT IN (0,1) BEGIN RAISERROR('Fixed read maintenance is unavailable.',16,1); RETURN; END; ",
            )
        )
        held.append(
            f"IF {mode}<>'Shared' BEGIN RAISERROR('Fixed read exclusion was lost.',16,1); RETURN; END; "
        )
        release.extend(
            (
                f"EXEC @result={prefix}sp_releaseapplock @Resource='{key}',"
                "@LockOwner='Session',@DbPrincipal='public'; ",
                "IF @result<>0 BEGIN RAISERROR('Fixed read exclusion cleanup failed.',16,1); RETURN; END; ",
            )
        )
    begin = _BEGIN.removesuffix(start) + "DECLARE @result int; " + "".join(acquire) + start
    end = "".join(held) + _END + " DECLARE @result int; " + "".join(release)
    abort = _ABORT + " DECLARE @result int; " + "".join(release)
    return begin, end, abort, keys


def _profile_observation(connection, *, structural=True):
    from branespace.data_layer.sqlserver.transactions.unit_of_work import _native_context

    records = rows(
        connection,
        "SELECT TOP (2) "
        + ("core_schema_current.*," if structural else "")
        + "DB_ID() AS profile_database_id,"
        "USER_ID() AS profile_user_id,SUSER_SID() AS profile_login_sid,"
        "SCHEMA_NAME() AS profile_namespace,(SELECT TOP(1) phase "
        "FROM managed_namespace_history ORDER BY revision DESC) AS profile_phase "
        + ("FROM core_schema_current" if structural else ""),
    )
    contexts = tuple(
        {
            name: record.pop("profile_" + name)
            for name in (
                "database_id",
                "user_id",
                "login_sid",
                "namespace",
                "phase",
            )
        }
        for record in records
    )
    if len(contexts) != 1:
        raise TransactionScopeError("Fixed SQL Server native profile is ambiguous.")
    head = decode_head(records) if structural else None
    context = _native_context(contexts[0])
    if context is None or contexts[0]["phase"] not in (None, "ready"):
        raise TransactionScopeError("Fixed SQL Server profile is unavailable.")
    return head, context


def acquire_currentness_probe(session, components):
    with currentness_snapshot(session, components) as (observation, clock, _):
        return observation, clock


@contextmanager
def read_boundary(session):
    """Closed programs own native controls; no callback witness is needed."""
    with _snapshot(session.transactions, maintenance=True):
        yield


@contextmanager
def currentness_snapshot(session, components):
    """Keep maintenance exclusion around one callback-free native read program."""
    from branespace.data_layer.common.transactions.fact_readers import _current_clock
    from branespace.data_layer.common.transactions.observations import retained_clock_profile

    transactions, connection = session.transactions, session._connection
    try:
        with read_boundary(session):
            physical = transactions._physical_clock_profile()
            head, context = _profile_observation(connection, structural=physical is None)
            eligible = (
                transactions._physical_clock_profile(context)
                if physical is not None
                else retained_clock_profile(transactions, components, head, context)
            )
            observation, clock = _current_clock(session, components, eligible=eligible)
            yield observation, clock, transactions._native_read_state if eligible else None
    except BaseException:
        transactions._structural_profile_candidate = None
        transactions._retire_read()
        raise


def _control(connection, statement):
    """Consume the entire fixed batch, including delayed native errors."""
    with owned_cursor(connection) as cursor:
        cursor.execute(statement)
        while True:
            if cursor.description is not None:
                raise TransactionScopeError("Private snapshot control returned unexpected rows.")
            if not cursor.nextset():
                break


def _initial_read_observation(transactions):
    """Acquire native identity and protected profile facts at one visibility cut.

    Both maintenance barriers already belong to the snapshot owner. No callback
    separates these facts, and no permission decision is retained. An unmatched
    generation still requires the existing complete privilege/trigger audit.
    """
    from branespace.data_layer.sqlserver.transactions.unit_of_work import (
        _READ_STATE_SQL,
        change_tracking_eligible,
    )

    connection = transactions._connection
    physical = transactions._physical_clock_profile()
    head_columns = "core_schema_current.*," if physical is None else ""
    head_join = " CROSS JOIN core_schema_current" if physical is None else ""
    records = rows(
        connection,
        "SELECT TOP (2) " + head_columns + _READ_STATE_SQL + ","
        "APPLOCK_MODE('public',%(initialization)s,'Session') AS initialization_mode,"
        "APPLOCK_MODE('public',%(barrier)s,'Session') AS barrier_mode,"
        "(SELECT TOP(1) phase FROM managed_namespace_history ORDER BY revision DESC) AS profile_phase "
        "FROM sys.dm_exec_sessions s" + head_join + " WHERE s.session_id=@@SPID",
        dict(zip(("initialization", "barrier"), transactions._read_exclusion, strict=True)),
    )
    native = tuple(
        {
            name: record.pop(name)
            for name in (
                "transaction_id",
                "nesting",
                "state",
                "isolation",
                "writes",
                "database_id",
                "user_id",
                "login_sid",
                "namespace",
                "initialization_mode",
                "barrier_mode",
                "profile_phase",
            )
        }
        for record in records
    )
    if len(native) != 1:
        raise TransactionScopeError("SQL Server snapshot admission is ambiguous.")
    head = decode_head(records) if physical is None else None
    state = transactions._remember_native_read_state(native[0])
    if state is None or native[0]["profile_phase"] not in (None, "ready"):
        raise TransactionScopeError("SQL Server snapshot admission is unavailable.")
    if physical is not None:
        transactions._read_profile = transactions._physical_clock_profile(state[4:8])
        return state
    owner = transactions._structural_profile_owner
    key = owner._revision, owner._history, state[4:-1], tuple(sorted(head.items()))
    eligible = head["complete"] == 1 and (
        owner._structural_profile == key or change_tracking_eligible(connection)
    )
    transactions._read_profile = eligible
    if eligible:
        transactions._structural_profile_candidate = key
    return state


@contextmanager
def observed_snapshot(transactions):
    """One native owner acquires both barriers and begins before yielding.

    Unlike a fixed acquisition, the body may invoke admitted participants. Its
    original transaction, mutation counter and both lock modes remain guarded
    by the ordinary UOW witnesses, including a final check before cleanup.
    """
    native = transactions._owned_connection
    if (
        type(transactions) is not SQLServerUnitOfWork
        or not transactions._owns_native_transport()
        or transactions._structural_profile_owner is None
        or native._session_locks
        or transactions._storage_phase is not None
        or transactions._read_token is not None
        or transactions._read_exclusion is not None
        or transactions._read_thread is not None
    ):
        raise TransactionScopeError("Observed SQL Server read requires its exact idle owner.")
    transactions._require_idle_local()
    connection = transactions._connection
    begin, end, abort, keys = _maintenance_controls(connection)
    transactions.observations.clear()
    begun, original, primary = False, False, None
    try:
        try:
            _control(connection, begin)
        except BaseException:
            # A failed BEGIN reply establishes neither snapshot nor lock
            # custody. Dispose the transport; do not roll back a foreign owner.
            transactions._uncertain = True
            transactions._retire_read()
            raise
        begun = True
        native._session_locks.update(keys)
        transactions._read_exclusion = keys
        transactions._reading, transactions._read_thread = True, get_ident()
        try:
            state = _initial_read_observation(transactions)
        except BaseException:
            transactions._retire_read()
            raise
        transactions._read_token = object(), state
        yield
    except BaseException as error:
        primary = error
        raise
    finally:
        try:
            try:
                if transactions._read_token is not None:
                    try:
                        transactions._require_read_snapshot()
                        original = True
                    except BaseException:
                        if primary is None:
                            raise
                        primary.add_note("SQLServer read observation could not be retained.")
            finally:
                if begun:
                    try:
                        _control(connection, end if original else abort)
                        native._session_locks.difference_update(keys)
                    except BaseException:
                        transactions._uncertain = True
                        transactions._retire_read()
                        raise TransactionRollbackOutcomeUnknownError(
                            "SQLServer observed snapshot cleanup could not be confirmed."
                        ) from None
        finally:
            transactions._reading, transactions._read_thread = False, None
            transactions._read_token = None
            transactions._read_exclusion = transactions._read_profile = None
            transactions.observations.clear()


@contextmanager
def _snapshot(transactions, *, maintenance=False):
    """Private lifetime for the fixed operations below; never a generic reader.

    A previously unexposed connection runs only the adapter's fixed SELECTs.
    There is no application participant, USE, impersonation, transaction control,
    reconnect or DML between the acknowledged BEGIN and cleanup commands. The
    generic snapshot's repeated transaction-id/counter queries protect callbacks
    that this owner cannot accept. Native nesting/state are asserted with the
    final rollback, and every batch result is consumed before facts can escape.
    """
    if (
        type(transactions) is not SQLServerUnitOfWork
        or type(maintenance) is not bool
        or not transactions._readonly
        or transactions._storage_phase is not None
        or transactions._read_token is not None
        or transactions._read_exclusion is not None
        or transactions._read_thread is not None
    ):
        raise TransactionScopeError("Fixed SQL Server read requires its private idle owner.")
    # Native idle admission and BEGIN share one fixed command. A failed or lost
    # BEGIN acknowledgement cannot establish custody: in that case no rollback
    # may be sent, since a pre-existing transaction could belong to someone else.
    transactions._require_idle_local()
    connection, thread = transactions._connection, get_ident()
    begin, end, abort, keys = (
        _maintenance_controls(connection) if maintenance else (_BEGIN, _END, _ABORT, ())
    )
    native = transactions._owned_connection
    if maintenance and (native is None or native._raw_exposed or native._session_locks):
        raise TransactionScopeError("Fixed maintenance read requires an unexposed idle transport.")
    # This private SELECT program changes only isolation. If it starts at the
    # original pool borrow, acknowledged END restores that setting and proves
    # native idle. Carry that fact to return instead of querying it again.
    returnable = (
        native is not None
        and native._runtime_owned
        and (
            native._fixed_read_origin == (native._native_activity, native._execution_failures)
            and not native._raw_exposed
            and not native._cursor_count
            and not native._cursor_failed
            and not native._session_locks
        )
    )
    failures = None if native is None else native._execution_failures
    if native is not None:
        native._fixed_read_return = None
    transactions.observations.clear()
    begun = completed = False
    try:
        try:
            _control(connection, begin)
        except BaseException as error:
            transactions._uncertain = True
            if not isinstance(error, Exception):
                raise
            raise TransactionScopeError(
                "SQL Server fixed snapshot admission could not be confirmed."
            ) from None
        begun = True
        if keys:
            native._session_locks.update(keys)
        transactions._reading, transactions._read_thread = True, thread
        yield
        if (
            transactions._connection is not connection
            or transactions._uncertain
            or transactions._read_retired
            or not transactions._reading
            or transactions._read_thread != thread
            or get_ident() != thread
            or transactions._scope is not None
            or transactions._storage_phase is not None
            or not connection.autocommit
        ):
            raise TransactionScopeError("Fixed SQL Server read lost its owned snapshot.")
        completed = True
    except BaseException:
        transactions._retire_read()
        raise
    finally:
        try:
            # An unrelated exception may still be handled by our caller. Only
            # this snapshot's completion determines which cleanup must succeed.
            if begun:
                _control(connection, end if completed else abort)
                if keys:
                    native._session_locks.difference_update(keys)
                if completed and returnable and native._execution_failures == failures:
                    native._fixed_read_return = native._native_activity, native._execution_failures
        except BaseException:
            transactions._uncertain = True
            transactions._retire_read()
            raise TransactionRollbackOutcomeUnknownError(
                "SQL Server fixed snapshot rollback could not be confirmed."
            ) from None
        finally:
            transactions._reading, transactions._read_thread = False, None
            transactions._read_token = None
            transactions.observations.clear()


def confirm_admission(owner, *, cursor=None, frontier_runtime_only=None):
    """Read fresh admission on a transport dedicated to this fixed operation."""
    from branespace.data_layer.sqlserver.extensions.preparation_changes import (
        SQLServerProfilePreparationChangeReader,
    )
    from branespace.data_layer.sqlserver.runtime.history import _read_current_admission

    if type(owner) is not SQLServerProfilePreparationChangeReader:
        raise ProfilePreparationChangesUnavailable("profile_preparation_changes_unavailable")
    with owner._lock:
        try:
            if owner._closed or owner._oauth_confirmation_only:
                raise ValueError
            owner._used = True
            inputs = current_confirmation_inputs(owner, cursor=cursor)
            with (
                owner._open(require_cleanup=True),
                _snapshot(SQLServerUnitOfWork(owner._connection, readonly=True)),
            ):
                if frontier_runtime_only is None:
                    observation = _read_current_admission(owner._connection, **inputs)
                else:
                    from branespace.data_layer.common.transactions.admission_rows import (
                        read_current_preparation_frontier,
                    )

                    observation, changes = read_current_preparation_frontier(
                        owner._connection,
                        dialect="sqlserver",
                        runtime_only=frontier_runtime_only,
                        **inputs,
                    )
                require_current_confirmation(
                    observation,
                    **(inputs if frontier_runtime_only is None else dict(inputs, cursor=None)),
                )
            return observation if frontier_runtime_only is None else changes
        except BaseException as error:
            with suppress(BaseException):
                owner._discard()
            if not isinstance(error, Exception):
                raise
            raise ProfilePreparationChangesUnavailable(
                "profile_preparation_changes_unavailable"
            ) from None
