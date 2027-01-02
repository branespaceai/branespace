"""Explicit PostgreSQL destinations; credential values never form stored DSNs."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import stat
import tempfile
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path

import psycopg
from psycopg import Connection, sql
from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row

from branespace.data_layer.common.transactions.connections import (
    ConnectionOpenCleanupError,
    ConnectionOwner,
)
from branespace.data_layer.common.transactions.connections.leased_handles import (
    LeaseConnection,
    LeaseHandleCleanupError,
)
from branespace.data_layer.common.transport.security import certificate_bytes
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
    TransactionScopeError,
)

_NAMESPACE = re.compile(r"[a-z][a-z0-9_]{0,62}\Z")


def require_server_version(connection):
    """Check new storage and recovery without fencing ordinary opens."""
    from branespace.kernel.ports.infrastructure.core_storage import StorageSetupProbeFailure

    version = connection.execute("SHOW server_version_num").fetchone()["server_version_num"]
    if int(version) // 10000 != 17:
        raise StorageSetupProbeFailure("postgresql_version_unsupported")


@dataclass(frozen=True, slots=True)
class PostgreSQLDestination:
    host: str
    port: int
    database: str
    user: str
    namespace: str
    password: Callable[[], str] = field(repr=False, compare=False)
    tls_ca_certificate: str = ""
    tls_root_certificate: Path | None = None
    local_tcp: bool = False
    tls_root_sha256: str | None = None

    def __post_init__(self) -> None:
        for value in (self.host, self.database, self.user):
            if type(value) is not str or not value or value != value.strip() or "\x00" in value:
                raise ValueError("PostgreSQL destination is invalid.")
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise ValueError("PostgreSQL destination port is invalid.")
        if (
            not _NAMESPACE.fullmatch(self.namespace)
            or self.namespace in ("public", "information_schema")
            or self.namespace.startswith("pg_")
        ):
            raise ValueError("A dedicated PostgreSQL namespace is required.")
        if self.local_tcp and self.host not in ("127.0.0.1", "::1"):
            raise ValueError("Insecure PostgreSQL is restricted to explicit loopback connections.")


@dataclass(slots=True)
class PostgreSQLCleanupReceipt:
    """Optional native evidence; ordinary cleanup diagnostics retain their semantics."""

    confirmed: bool = False
    opened: bool = False
    disposal_confirmed: bool = False
    retirement: Callable[[], bool] | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class RefreshNamespacePin:
    """Exact transport destination checked by every fixed refresh acquisition."""

    database: str
    namespace: str

    def __post_init__(self):
        if (
            type(self.database) is not str
            or not self.database
            or self.database != self.database.strip()
            or "\x00" in self.database
            or type(self.namespace) is not str
            or not _NAMESPACE.fullmatch(self.namespace)
            or self.namespace in ("public", "information_schema")
            or self.namespace.startswith("pg_")
        ):
            raise ConversationStorageError("Selected PostgreSQL namespace is unavailable.")


def _report_custody_failure():
    # Diagnostic sinks cannot replace an operation's observed outcome.
    with suppress(BaseException):
        logging.getLogger(__name__).warning(
            "PostgreSQL connection custody cleanup could not be confirmed."
        )


def _discard_after_custody_failure(connection, *, primary=None):
    """Discard a failed-lock connection without rewriting its operation outcome."""
    try:
        connection.close()
    except BaseException as error:
        if primary is None and not isinstance(error, Exception):
            raise
    if primary is not None:
        primary.add_note("PostgreSQL connection custody cleanup could not be confirmed.")
    else:
        _report_custody_failure()


def _verified_tls_root(destination, custody):
    """Keep verified CA bytes private for the caller-owned native lifetime."""
    tls_root = (
        str(destination.tls_root_certificate)
        if destination.tls_root_certificate
        else (None if destination.local_tcp else "system")
    )
    if destination.tls_ca_certificate:
        content = certificate_bytes(destination.tls_ca_certificate)
        directory = Path(custody.enter_context(tempfile.TemporaryDirectory(prefix="brane-pg-ca-")))
        snapshot = directory / "root.crt"
        snapshot.write_bytes(content)
        snapshot.chmod(0o600)
        return str(snapshot)
    if destination.tls_root_sha256 is not None:
        if destination.tls_root_certificate is None or destination.local_tcp:
            raise ConversationStorageError("PostgreSQL TLS trust is inconsistent.")
        descriptor = None
        try:
            descriptor = os.open(
                destination.tls_root_certificate, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            )
            facts = os.fstat(descriptor)
            if not stat.S_ISREG(facts.st_mode) or not 0 < facts.st_size <= 1024 * 1024:
                raise ValueError
            content = os.read(descriptor, 1024 * 1024 + 1)
            if hashlib.sha256(content).hexdigest() != destination.tls_root_sha256:
                raise ValueError
            # libpq reads sslrootcert itself. Give it only these verified
            # bytes, never reopen the mutable configured path after vault
            # resolution. Private snapshot custody lasts through connection
            # cleanup; concurrent rotation of the source cannot retarget TLS.
            directory = custody.enter_context(
                tempfile.TemporaryDirectory(prefix="branespace-pg-trust-")
            )
            snapshot = Path(directory) / "root.pem"
            with os.fdopen(
                os.open(snapshot, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400), "wb"
            ) as stream:
                stream.write(content)
            tls_root = str(snapshot)
        except OSError, ValueError:
            raise ConversationStorageError(
                "PostgreSQL TLS trust differs from its binding."
            ) from None
        finally:
            if descriptor is not None:
                os.close(descriptor)
    return tls_root


def _resolved_tls_root(binding, custody):
    """Use the acquisition's admitted bytes, without rereading a mutable path."""
    if binding.certificate is None:
        return None if binding.destination.local_tcp else "system"
    directory = Path(custody.enter_context(tempfile.TemporaryDirectory(prefix="brane-pg-ca-")))
    snapshot = directory / "root.crt"
    snapshot.write_bytes(binding.certificate)
    snapshot.chmod(0o600)
    return str(snapshot)


def allow_migration_statements(connection):
    """Permit long statements on a dedicated migration handle; lock deadlines remain in force."""
    connection.execute(
        "SELECT set_config('statement_timeout','0',false), "
        "set_config('idle_in_transaction_session_timeout','0',false)"
    ).close()


@contextmanager
def open_connection(
    destination: PostgreSQLDestination,
    *,
    namespace_required: bool = True,
    readonly: bool = False,
    wait_for_locks: bool = True,
    migration_statements: bool = False,
    cleanup_receipt: PostgreSQLCleanupReceipt | None = None,
) -> Iterator[Connection]:
    with _open_connection(
        destination,
        namespace_required=namespace_required,
        readonly=readonly,
        wait_for_locks=wait_for_locks,
        migration_statements=migration_statements,
        cleanup_receipt=cleanup_receipt,
    ) as connection:
        yield connection


@contextmanager
def open_refresh_connection(
    destination, *, readonly=False, wait_for_locks=True, cleanup_receipt=None
):
    """Open only for a closed owner whose mandatory query checks this exact pin.

    This connection is never released through a generic storage owner. Writer
    admission uses the qualified namespace before that first facts acquisition.
    """
    if type(destination) is not PostgreSQLDestination:
        raise ConversationStorageError("Selected PostgreSQL namespace is unavailable.")
    pin = RefreshNamespacePin(destination.database, destination.namespace)
    with _open_connection(
        destination,
        readonly=readonly,
        wait_for_locks=wait_for_locks,
        cleanup_receipt=cleanup_receipt,
        namespace_pin=pin,
    ) as connection:
        yield connection, pin


@contextmanager
def _open_connection(
    destination,
    *,
    namespace_required=True,
    readonly=False,
    wait_for_locks=True,
    cleanup_receipt=None,
    namespace_pin=None,
    resolved_binding=None,
    migration_statements=False,
):
    if type(migration_statements) is not bool or (
        migration_statements and (resolved_binding is not None or not namespace_required)
    ):
        raise ConversationStorageError("PostgreSQL migration session selection is invalid.")
    if namespace_pin is not None and (
        type(namespace_pin) is not RefreshNamespacePin
        or (namespace_pin.database, namespace_pin.namespace)
        != (destination.database, destination.namespace)
    ):
        raise ConversationStorageError("Selected PostgreSQL namespace is unavailable.")
    if cleanup_receipt is not None:
        cleanup_receipt.confirmed = False
    connection = None
    custody = ExitStack()
    primary = None
    try:
        tls_root = (
            _verified_tls_root(destination, custody)
            if resolved_binding is None
            else _resolved_tls_root(resolved_binding, custody)
        )
        password = destination.password() if resolved_binding is None else resolved_binding.password
        if type(password) is not str or not password or "\x00" in password:
            raise ConversationStorageError("PostgreSQL credential is unavailable.")
        connection = psycopg.connect(
            host=destination.host,
            port=destination.port,
            dbname=destination.database,
            user=destination.user,
            password=password,
            autocommit=True,
            row_factory=dict_row,
            connect_timeout=5,
            # Runtime returns DISCARD ALL to the server after each lease. Avoid
            # retaining psycopg prepared names across that reset; automatic
            # preparation remains unchanged for one-shot operator utilities.
            **({"prepare_threshold": None} if resolved_binding is not None else {}),
            sslmode=("disable" if destination.local_tcp else "verify-full"),
            sslrootcert=tls_root,
            options=(
                # PostgreSQL zero disables lock_timeout. Its minimum positive
                # bound covers opening/schema reads as well as writer admission.
                "-c statement_timeout=5000 "
                f"-c lock_timeout={5000 if wait_for_locks else 1} "
                "-c idle_in_transaction_session_timeout=10000 "
                "-c standard_conforming_strings=on"
            ),
        )
        if cleanup_receipt is not None:
            cleanup_receipt.opened = True
        if migration_statements:
            allow_migration_statements(connection)
        if namespace_required and namespace_pin is None:
            with connection.execute(
                "SELECT oid FROM pg_namespace WHERE nspname = %s", (destination.namespace,)
            ) as cursor:
                row = cursor.fetchone()
            if row is None:
                raise ConversationStorageError("Selected PostgreSQL namespace is unavailable.")
        connection.execute(
            sql.SQL("SET search_path TO {}, pg_catalog, pg_temp").format(
                sql.Identifier(destination.namespace)
            )
        ).close()
        if readonly:
            connection.execute("SET default_transaction_read_only = on").close()
        yield connection
    except TransactionCommitOutcomeUnknownError:
        primary = TransactionCommitOutcomeUnknownError(
            "PostgreSQL commit outcome could not be confirmed."
        )
        raise primary from None
    except TransactionRollbackOutcomeUnknownError:
        primary = TransactionRollbackOutcomeUnknownError(
            "PostgreSQL rollback outcome could not be confirmed."
        )
        raise primary from None
    except psycopg.Error:
        # Native errors can contain destinations, credentials or row contents.
        primary = ConversationStorageError("PostgreSQL conversation storage is unavailable.")
        raise primary from None
    except BaseException as error:
        primary = error
        raise
    finally:
        cleanup_error = None
        cleanup_interrupt = None
        for cleanup in (() if connection is None else (connection.close,)) + (custody.close,):
            try:
                cleanup()
            except BaseException as error:
                cleanup_error = error
                if not isinstance(error, Exception) and cleanup_interrupt is None:
                    cleanup_interrupt = error
                if primary is not None:
                    primary.add_note(
                        "PostgreSQL connection custody cleanup could not be confirmed."
                    )
        if primary is None and cleanup_interrupt is not None:
            raise cleanup_interrupt
        if primary is None and cleanup_error is not None:
            # An acknowledged COMMIT remains acknowledged if later cleanup fails.
            _report_custody_failure()
        if cleanup_receipt is not None:
            cleanup_receipt.disposal_confirmed = cleanup_error is None and connection is not None
            cleanup_receipt.confirmed = (
                primary is None and cleanup_error is None and connection is not None
            )


@dataclass(frozen=True, slots=True, repr=False)
class _RuntimeBinding:
    destination: PostgreSQLDestination
    password: str
    certificate: bytes | None
    selection: tuple


def _runtime_binding(destination, selection):
    """Resolve exactly once per acquisition; no secret-derived cache identity."""
    try:
        password = destination.password()
        if type(password) is not str or not password or "\x00" in password:
            raise ValueError
        content = None
        if destination.tls_ca_certificate:
            content = certificate_bytes(destination.tls_ca_certificate)
        elif destination.tls_root_certificate is not None:
            descriptor = os.open(
                destination.tls_root_certificate, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            )
            try:
                facts = os.fstat(descriptor)
                if not stat.S_ISREG(facts.st_mode) or not 0 < facts.st_size <= 1024 * 1024:
                    raise ValueError
                content = os.read(descriptor, 1024 * 1024 + 1)
            finally:
                os.close(descriptor)
            if destination.tls_root_sha256 is not None and (
                destination.local_tcp
                or hashlib.sha256(content).hexdigest() != destination.tls_root_sha256
            ):
                raise ValueError
        elif destination.tls_root_sha256 is not None:
            raise ValueError
        return _RuntimeBinding(destination, password, content, selection)
    except Exception:
        raise ConversationStorageError(
            "PostgreSQL runtime credential or trust is unavailable."
        ) from None


class PostgreSQLConnectionOwner:
    """One lazy resource owner for one selected ordinary-runtime binding."""

    def __init__(self, destination, *, expected_revision=None, expected_history=None):
        self.destination = destination
        self._revision, self._history = expected_revision, expected_history
        self._clock_profiles = {}
        selection = (expected_revision, expected_history)
        self._resources = ConnectionOwner(
            binding=lambda: _runtime_binding(destination, selection),
            opener=self._open,
            writer_root_limit=2,
            storage_identity=(
                getattr(expected_revision, "identity", None)
                or getattr(expected_history, "identity", None)
            ),
        )
        self.fact_retention = self._resources.fact_retention
        self.changes = self._resources.changes
        self._resources._physical_profile_owner = self

    @contextmanager
    def _open(self, profile, binding):
        readonly, wait_for_locks, refresh, _closed_read = profile
        destination = binding.destination
        receipt = PostgreSQLCleanupReceipt()
        yielded = False
        try:
            with _open_connection(
                destination,
                readonly=readonly,
                wait_for_locks=wait_for_locks,
                cleanup_receipt=receipt,
                resolved_binding=binding,
                namespace_pin=(
                    RefreshNamespacePin(destination.database, destination.namespace)
                    if refresh
                    else None
                ),
            ) as connection:
                if self._revision is not None:
                    from branespace.data_layer.postgresql.database.schema import (
                        _custody_lock,
                        _initialization_lock,
                    )
                    from branespace.data_layer.postgresql.transactions.change_tracking import (
                        require_physical_mutation_profile,
                    )

                    with (
                        _initialization_lock(connection, destination.namespace, shared=True),
                        _custody_lock(
                            connection,
                            "branespace.managed:" + destination.namespace + ":barrier",
                            shared=True,
                        ),
                    ):
                        schema_revision = require_physical_mutation_profile(connection, destination)
                    self._clock_profiles[id(connection)] = (
                        connection,
                        self._revision,
                        self._history,
                        schema_revision,
                    )
                yielded = True
                try:
                    yield connection
                finally:
                    self._clock_profiles.pop(id(connection), None)
        except BaseException:
            if receipt.opened and not receipt.disposal_confirmed and not yielded:
                raise ConnectionOpenCleanupError(
                    "PostgreSQL failed connection opening could not be cleaned up."
                ) from None
            raise
        if not receipt.disposal_confirmed:
            raise ConversationStorageError("PostgreSQL physical connection closure is unavailable.")

    def require_structure_revision(self, connection, revision):
        if self._revision is None:
            return
        if (
            type(connection) is not LeaseConnection
            or connection._lease._owner is not self._resources
        ):
            raise TransactionScopeError(
                "PostgreSQL mutation profile belongs to another connection."
            )
        native = connection._lease.connection
        entry = self._clock_profiles.get(id(native))
        if (
            connection._lease._transport.structure_generation != self.changes.structure_generation
            or entry is None
            or entry[:3] != (native, self._revision, self._history)
            or type(revision) is not int
            or entry[3] != revision
        ):
            connection._lease.discard()
            self.changes.invalidate_structure()
            raise TransactionScopeError(
                "PostgreSQL schema changed after the physical mutation audit."
            )

    def close(self):
        self._resources.close()

    def state(self):
        return self._resources.state()

    def require_selection(self, destination, revision, history):
        if (
            destination is not self.destination
            or self._revision is not None
            and revision != self._revision
            or self._history is not None
            and history != self._history
        ):
            raise ConversationStorageError("PostgreSQL runtime owner binding differs.")

    def connection(
        self,
        *,
        readonly=False,
        wait_for_locks=True,
        confirmation=False,
        refresh=False,
        cleanup_receipt=None,
    ):
        return self._connection(
            readonly=readonly,
            wait_for_locks=wait_for_locks,
            confirmation=confirmation,
            refresh=refresh,
            cleanup_receipt=cleanup_receipt,
            closed_read=False,
        )

    def _closed_read_connection(self, *, cleanup_receipt, confirmation=False):
        """Private fixed host reads; ordinary SQL/callback borrowers cannot select it."""
        return self._connection(
            readonly=True,
            cleanup_receipt=cleanup_receipt,
            closed_read=True,
            confirmation=confirmation,
        )

    @contextmanager
    def _connection(
        self,
        *,
        readonly=False,
        wait_for_locks=True,
        confirmation=False,
        refresh=False,
        cleanup_receipt=None,
        closed_read,
    ):
        receipt = cleanup_receipt or PostgreSQLCleanupReceipt()
        receipt.confirmed = False
        confirm_disposal = False
        profile = (readonly, wait_for_locks, refresh, closed_read)
        with self._resources.lease(
            profile, readonly=readonly, confirmation=confirmation, nonblocking=not wait_for_locks
        ) as lease:
            native = lease.connection
            scoped = LeaseConnection(
                lease,
                resettable_attributes=("row_factory",),
                escape_methods=(
                    "pipeline",
                    "transaction",
                    "notifies",
                    "cancel",
                    "cancel_safe",
                    "set_autocommit",
                    "set_isolation_level",
                    "set_read_only",
                    "set_deferrable",
                    "add_notice_handler",
                    "remove_notice_handler",
                    "add_notify_handler",
                    "remove_notify_handler",
                ),
            )
            primary = None
            try:
                yield scoped
            except BaseException as error:
                primary = error
                raise
            finally:
                try:
                    try:
                        settled = receipt.retirement is None or receipt.retirement()
                    finally:
                        scoped.retire()
                    settled_idle = (
                        primary is None
                        and settled
                        and not native.closed
                        and (
                            native.autocommit
                            and native.info.transaction_status == TransactionStatus.IDLE
                        )
                        and (not closed_read or receipt.retirement is not None)
                    )
                    if settled_idle and not scoped.discarded:
                        # DISCARD ALL releases session state and psycopg's matching
                        # prepared cache. Ordinary runtime owns no history/session lock.
                        if not closed_read:
                            native.execute("DISCARD ALL").close()
                        native.row_factory = dict_row
                        # One dispatch restores the fixed adapter settings. DISCARD
                        # must be separate because it forbids transaction blocks.
                        if not closed_read:
                            native.execute(
                                sql.SQL(
                                    "SET search_path TO {}, pg_catalog, pg_temp; "
                                    "SET default_transaction_read_only = {}; "
                                    "SET statement_timeout = 5000; SET lock_timeout = {}; "
                                    "SET idle_in_transaction_session_timeout = 10000; "
                                    "SET standard_conforming_strings = on"
                                ).format(
                                    sql.Identifier(self.destination.namespace),
                                    sql.SQL("on" if readonly else "off"),
                                    sql.SQL("5000" if wait_for_locks else "1"),
                                )
                            ).close()
                        elif (
                            native.info.dbname != self.destination.database
                            or native.info.user != self.destination.user
                            or native.info.parameter_status("standard_conforming_strings") != "on"
                            or native.prepare_threshold is not None
                        ):
                            raise ConversationStorageError("Fixed read connection context changed.")
                        if native.info.transaction_status != TransactionStatus.IDLE:
                            raise ConversationStorageError("PostgreSQL cleanup did not settle.")
                        lease.mark_reusable()
                        receipt.confirmed = True
                    else:
                        lease.discard()
                        # Driver-state escape forbids reuse, but a settled UOW
                        # may still complete after its strict physical close.
                        confirm_disposal = settled_idle and receipt.retirement is not None
                except LeaseHandleCleanupError:
                    # The facade already latched this failed native cursor close.
                    _report_custody_failure()
                except BaseException:
                    lease.cleanup_failed()
                    _report_custody_failure()
        # The physical owner closes discarded transports on lease exit. Its
        # opener verifies both native close and private trust-file disposal;
        # any failure remains latched, even when the driver reports closed.
        state = self._resources.state()
        if state.failed_closures or state.cleanup_failures:
            receipt.confirmed = False
        elif confirm_disposal:
            receipt.confirmed = native.closed
        # A read cannot release facts after failed cleanup. Writers preserve
        # acknowledged commits and expose this unconfirmed completion receipt.
        if readonly and not receipt.confirmed:
            raise ConversationStorageError("PostgreSQL read cleanup is unavailable.") from None


@contextmanager
def runtime_connection(
    destination,
    *,
    connection_owner=None,
    readonly=False,
    wait_for_locks=True,
    confirmation=False,
    refresh=False,
    cleanup_receipt=None,
    expected_revision=None,
    expected_history=None,
):
    """Selected ordinary consumers share custody; standalone utilities remain one-shot."""
    receipt = cleanup_receipt or PostgreSQLCleanupReceipt()
    if connection_owner is not None:
        connection_owner.require_selection(destination, expected_revision, expected_history)
        try:
            with connection_owner.connection(
                readonly=readonly,
                wait_for_locks=wait_for_locks,
                confirmation=confirmation,
                refresh=refresh,
                cleanup_receipt=receipt,
            ) as connection:
                yield connection
        except TransactionCommitOutcomeUnknownError:
            raise TransactionCommitOutcomeUnknownError(
                "PostgreSQL commit outcome could not be confirmed."
            ) from None
        except TransactionRollbackOutcomeUnknownError:
            raise TransactionRollbackOutcomeUnknownError(
                "PostgreSQL rollback outcome could not be confirmed."
            ) from None
        except psycopg.Error:
            raise ConversationStorageError(
                "PostgreSQL conversation storage is unavailable."
            ) from None
        return
    retired = True
    with _open_connection(
        destination,
        readonly=readonly,
        wait_for_locks=wait_for_locks,
        cleanup_receipt=receipt,
        namespace_pin=RefreshNamespacePin(destination.database, destination.namespace)
        if refresh
        else None,
    ) as connection:
        primary = None
        try:
            yield connection
        except BaseException as error:
            primary = error
            raise
        finally:
            try:
                if receipt.retirement is not None:
                    retired = receipt.retirement()
            except BaseException:
                retired = False
                if primary is not None:
                    primary.add_note("PostgreSQL logical owner cleanup could not be confirmed.")
                else:
                    _report_custody_failure()
    receipt.confirmed = receipt.confirmed and retired
    if readonly and not receipt.confirmed:
        raise ConversationStorageError("PostgreSQL read cleanup is unavailable.") from None
