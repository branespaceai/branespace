"""Fixed adapter reads own their transport through acknowledged snapshot cleanup.

These operations never release a connection or accept an application callback.
Generic observation phases retain their native identity and mutation guards.
"""

from contextlib import contextmanager, suppress
from functools import partial
from threading import get_ident

from oracledb import Connection

from branespace.data_layer.common.transactions.admission import (
    current_confirmation_inputs,
    require_current_confirmation,
)
from branespace.data_layer.common.transactions.schema_current.maintenance import decode_head
from branespace.data_layer.oracle.database.locks import _lock_id, session_lock
from branespace.data_layer.oracle.database.statements import execute, rows
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangesUnavailable,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionRollbackOutcomeUnknownError,
    TransactionScopeError,
)


def fixed_current_reader(session, reader):
    """Recognize the selected canonical SELECT before joining its native checks."""
    from branespace.data_layer.common.transactions.canonical_commands import (
        command_implementations_current,
    )
    from branespace.data_layer.common.transactions.connections.leased_handles import LeaseConnection
    from branespace.data_layer.common.transactions.fact_readers import fixed_fact_program
    from branespace.data_layer.oracle.agents.composition.session import OracleConversationSession
    from branespace.data_layer.oracle.database.connection import OracleConnectionOwner
    from branespace.data_layer.oracle.runtime import history

    if (
        type(session) is not OracleConversationSession
        or type(reader) is not partial
        or reader.func is not history._CURRENT_ADMISSION_READER
        or history.read_current_admission is not reader.func
    ):
        return False
    connection, transactions = session._connection, session.transactions
    if (
        type(connection) is not LeaseConnection
        or connection.discarded
        or type(connection._lease.connection) is not Connection
        or type(transactions) is not OracleUnitOfWork
        or transactions._connection is not connection
        or len(reader.args) != 2
        or reader.args[0] is not connection
        or reader.args[1] is not transactions
        or type(transactions._structural_profile_owner) is not OracleConnectionOwner
        or not transactions._structural_profile_owner._lifecycle_profile
    ):
        return False
    raw = connection._lease.connection
    if (
        connection._native is not raw
        or connection._lease._owner is not transactions._structural_profile_owner._owner
        or raw.inputtypehandler is not None
        or raw.outputtypehandler is not None
    ):
        return False
    revision, prior = session._expected_revision, session._expected_history
    inputs = reader.keywords
    if (
        revision is None
        or inputs.keys()
        != {"expected_store_id", "expected_identity", "expected_revision", "expected_history"}
        or inputs["expected_store_id"] is not session._expected_store_id
        or inputs["expected_revision"] is not revision
        or inputs["expected_history"] is not prior
        or inputs["expected_identity"] is not revision.identity
        or any(
            name in vars(transactions) or getattr(OracleUnitOfWork, name) is not method
            for name, method in _CURRENT_OWNER_METHODS
        )
    ):
        return False
    return (
        all(globals().get(name) is value for name, value in _FIXED_READ_PROGRAM)
        and command_implementations_current(history._ADMISSION_DEPENDENCIES)
        and fixed_fact_program(getattr(session, "_fact_components", None))
    )


def _profile_observation(connection):
    records = rows(
        connection,
        "SELECT core_schema_current.*,SYS_CONTEXT('USERENV','SESSION_USER') AS profile_principal,"
        "SYS_CONTEXT('USERENV','CURRENT_SCHEMA') AS profile_namespace,"
        "SYS_CONTEXT('USERENV','CURRENT_USER') AS profile_current_user,"
        "(SELECT COUNT(*) FROM session_roles) AS profile_role_count "
        "FROM core_schema_current FETCH FIRST 2 ROWS ONLY",
    )
    contexts = tuple(
        tuple(
            record.pop(name)
            for name in (
                "profile_principal",
                "profile_namespace",
                "profile_current_user",
                "profile_role_count",
            )
        )
        for record in records
    )
    head = decode_head(records)
    principal, namespace, current_user, count = contexts[0]
    if (
        any(type(value) is not str or not value for value in (principal, namespace, current_user))
        or type(count) is not int
        or count < 0
    ):
        raise TransactionScopeError("Fixed Oracle profile has no native context.")
    roles = (
        tuple(
            record["role"]
            for record in rows(connection, "SELECT role FROM session_roles ORDER BY role")
        )
        if count
        else ()
    )
    if len(roles) != count or any(type(role) is not str or not role for role in roles):
        raise TransactionScopeError("Fixed Oracle profile has inconsistent enabled roles.")
    return head, (principal, namespace, current_user, roles)


def acquire_currentness_probe(session, components):
    with currentness_snapshot(session, components) as (observation, clock, _):
        return observation, clock


@contextmanager
def _maintenance_pair(session, namespace, *, native):
    from branespace.data_layer.common.transactions.connections.leased_handles import LeaseConnection
    from branespace.data_layer.oracle.database.connection import OracleConnectionOwner

    transactions, connection = session.transactions, session._connection
    owner = transactions._structural_profile_owner
    if not (
        native
        and type(transactions) is OracleUnitOfWork
        and type(owner) is OracleConnectionOwner
        and owner._lifecycle_profile
        and type(connection) is LeaseConnection
        and transactions._connection is connection
        and transactions._read_exclusion is None
    ):
        with (
            session_lock(connection, namespace, "initialization", shared=True),
            session_lock(connection, namespace, "managed:barrier", shared=True),
        ):
            yield None
        return
    connection._require_live()
    lease = connection._lease
    state = owner._preparation.get(lease)
    keys = tuple(_lock_id(namespace, purpose) for purpose in ("initialization", "managed:barrier"))
    if (
        state is None
        or state["keys"] != keys
        or state["joined"]
        or not state["active"]
        or namespace != owner.destination.namespace
        or state["lease"] is not lease
        or state["native"] is not connection.native_for_validation()
        or state["thread"] != get_ident()
    ):
        raise TransactionScopeError("Fixed Oracle read lost its maintenance custody.")
    state["joined"].update(keys)
    try:
        yield keys
    finally:
        if (
            state["joined"] != set(keys)
            or owner._preparation.get(lease) is not state
            or not state["active"]
            or state["thread"] != get_ident()
            or state["native"] is not connection.native_for_validation()
        ):
            lease.cleanup_failed()
            raise TransactionScopeError("Fixed Oracle maintenance joins changed.")
        state["joined"].difference_update(keys)


@contextmanager
def read_boundary(session, *, namespace):
    """Prove both existing maintenance locks with one native call before the read."""
    with (
        _maintenance_pair(session, namespace, native=True) as keys,
        _snapshot(session.transactions, locks=keys),
    ):
        yield


@contextmanager
def _currentness_entry(session, namespace, *, fixed):
    transactions = session.transactions
    with (
        _maintenance_pair(session, namespace, native=fixed) as keys,
        _snapshot(transactions, observe=keys is not None) as initial,
    ):
        if keys is None and getattr(
            transactions._structural_profile_owner, "_lifecycle_profile", False
        ):
            initial = transactions._native_witness()
        if keys is not None and initial is None:
            raise TransactionScopeError("Fixed Oracle read lost its native entry.")
        yield initial


@contextmanager
def currentness_snapshot(session, components):
    """Keep maintenance exclusion around one callback-free native read program."""
    from branespace.data_layer.common.transactions.fact_readers import (
        _current_clock,
        _FixedReadEntry,
        fixed_fact_program,
    )
    from branespace.data_layer.common.transactions.observations import retained_clock_profile

    transactions, connection = session.transactions, session._connection
    namespace = transactions._structural_profile_owner.destination.namespace
    try:
        fixed = (
            fixed_fact_program(components)
            and all(globals().get(name) is value for name, value in _FIXED_READ_PROGRAM)
            and getattr(transactions._native_witness, "__self__", None) is transactions
            and getattr(transactions._native_witness, "__func__", None) is _NATIVE_WITNESS
        )
        with _currentness_entry(session, namespace, fixed=fixed) as initial:
            owner = transactions._structural_profile_owner
            if getattr(owner, "_lifecycle_profile", False):
                if initial is None:
                    raise TransactionScopeError("Fixed Oracle profile lost its native context.")
                eligible = owner._physical_profile(connection) is True
            else:
                head, context = _profile_observation(connection)
                eligible = retained_clock_profile(transactions, components, head, context)
            observation, clock = _current_clock(session, components, eligible=eligible)
            witness = transactions._native_witness
            if (
                fixed
                and initial is not None
                and fixed_fact_program(components)
                and all(globals().get(name) is value for name, value in _FIXED_READ_PROGRAM)
            ):
                witness = _FixedReadEntry(transactions, components, witness, initial)
            yield observation, clock, witness
    except BaseException:
        transactions._structural_profile_candidate = None
        transactions._retire_observation()
        raise


@contextmanager
def _snapshot(transactions, *, locks=None, observe=False):
    """Private native lifetime used only by the fixed operations below."""
    if type(transactions) is not OracleUnitOfWork or transactions._storage_phase is not None:
        raise TransactionScopeError("Fixed Oracle read requires an idle native owner.")
    transactions._require_idle()
    connection, thread = transactions._connection, get_ident()
    transactions.observations.clear()
    try:
        initial = None
        if observe:
            initial = transactions._native_witness(begin_read=True)
        elif locks is not None:
            try:
                with connection.cursor() as cursor:
                    first, second = cursor.var(int), cursor.var(int)
                    cursor.execute(
                        "BEGIN SET TRANSACTION READ ONLY; "
                        ":first := SYS.DBMS_LOCK.CONVERT(id=>:a,lockmode=>4,timeout=>0); "
                        ":second := SYS.DBMS_LOCK.CONVERT(id=>:b,lockmode=>4,timeout=>0); END;",
                        first=first,
                        second=second,
                        a=locks[0],
                        b=locks[1],
                    )
                    if (first.getvalue(), second.getvalue()) != (0, 0):
                        raise TransactionScopeError("Fixed Oracle maintenance custody was lost.")
            except BaseException:
                connection._lease.cleanup_failed()
                raise
        else:
            execute(connection, "SET TRANSACTION READ ONLY")
        transactions._reading, transactions._read_thread = True, thread
        yield initial
        if (
            transactions._connection is not connection
            or transactions._uncertain
            or transactions._observation_retired
            or not transactions._reading
            or transactions._read_thread != get_ident()
            or get_ident() != thread
            or transactions._scope is not None
            or transactions._storage_phase is not None
            or connection.autocommit
            or not connection.transaction_in_progress
        ):
            raise TransactionScopeError("Fixed Oracle read lost its owned snapshot.")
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
                "Oracle refresh snapshot rollback could not be confirmed."
            ) from None
        finally:
            transactions._reading, transactions._read_thread = False, None
            transactions._read_token = None
            transactions.observations.clear()


def confirm_admission(owner, *, cursor=None, frontier_runtime_only=None):
    """Read fresh admission on a transport dedicated to this fixed operation."""
    from branespace.data_layer.oracle.extensions.preparation_changes import (
        OracleProfilePreparationChangeReader,
    )
    from branespace.data_layer.oracle.runtime.history import _read_current_admission

    if type(owner) is not OracleProfilePreparationChangeReader:
        raise ProfilePreparationChangesUnavailable("profile_preparation_changes_unavailable")
    with owner._lock:
        try:
            if owner._closed or owner._oauth_confirmation_only:
                raise ValueError
            owner._used = True
            inputs = current_confirmation_inputs(owner, cursor=cursor)
            with (
                owner._borrow(confirmation=True, require_cleanup=True) as transactions,
                _snapshot(transactions),
            ):
                if frontier_runtime_only is None:
                    observation = _read_current_admission(owner._connection, **inputs)
                else:
                    from branespace.data_layer.common.transactions.admission_rows import (
                        read_current_preparation_frontier,
                    )

                    observation, changes = read_current_preparation_frontier(
                        owner._connection,
                        dialect="oracle",
                        runtime_only=frontier_runtime_only,
                        **inputs,
                    )
                require_current_confirmation(
                    observation,
                    **(inputs if frontier_runtime_only is None else dict(inputs, cursor=None)),
                )
            return observation if frontier_runtime_only is None else changes
        except TransactionAdmissionBusy:
            raise
        except BaseException as error:
            with suppress(BaseException):
                owner._discard()
            if not isinstance(error, Exception):
                raise
            raise ProfilePreparationChangesUnavailable(
                "profile_preparation_changes_unavailable"
            ) from None


_NATIVE_WITNESS = OracleUnitOfWork._native_witness
_CURRENT_OWNER_METHODS = tuple(
    (name, getattr(OracleUnitOfWork, name))
    for name in (
        "require_readable",
        "require_active",
        "_require_owned",
        "_require_read_snapshot",
        "_native_witness",
    )
)
_FIXED_READ_PROGRAM = tuple(
    (name, value) for name, value in tuple(globals().items()) if callable(value)
)
