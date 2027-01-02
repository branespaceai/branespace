"""Explicit Oracle destinations and bounded native connection ownership."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import ssl
import stat
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from inspect import getattr_static
from pathlib import Path
from threading import get_ident

import oracledb

from branespace.data_layer.common.transactions.connections.leased_handles import (
    LeaseConnection,
    LeaseHandleCleanupError,
)
from branespace.data_layer.common.transport.security import certificate_bytes
from branespace.data_layer.oracle.database.statements import execute, row
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

_NATIVE_CALL_TIMEOUT_MS = 5_000
_WRITER_ROW_REPLY_MARGIN_MS = 2_000
_NAME = re.compile(r"[A-Z][A-Z0-9_]{0,127}\Z")
_DRIVER_CODE = re.compile(r"(?:ORA-[0-9]{5}|(?:DPY|DPI)-[0-9]{4})\Z")
_RECORD_FIELD_TABLES = frozenset(
    (
        "PLUGIN_RECORD_FIELD_LAYOUTS",
        "PLUGIN_RECORD_FIELD_OBJECTS",
        "PLUGIN_RECORD_FIELD_STEPS",
        "PLUGIN_RECORD_SCHEMA_PREPARATIONS",
        "PLUGIN_RECORD_PREPARATION_LAYOUTS",
    )
)
_LEGACY_SUBSTRATE_TABLES = frozenset(
    {
        "CORE_WRITE_SERIALIZATION",
        "LOCAL_SHELL_BROWSER_BINDINGS",
        "CORE_INITIALIZATION_INTENT",
        "CORE_SCHEMA_MIGRATIONS",
        "MANAGED_NAMESPACE_HISTORY",
        "MANAGED_MIGRATION_STEPS",
        "NATIVE_STAT_METRICS",
        "NATIVE_STAT_OBSERVATIONS",
        "NATIVE_STAT_VALUES",
        "ORACLE_STORAGE_CHANGES",
        "MEMORY_REVECTORIZATION_JOB_AUTHORIZATIONS",
        "RELEVANCE_HOST_PROJECTION_COORDINATION",
        "RELEVANCE_HOST_PROJECTION_ABANDONMENTS",
        "PLUGIN_REGISTRY_SOURCES",
        "PLUGIN_REGISTRY_SOURCE_TRUSTED_KEYS",
        "PLUGIN_DOMAIN_RECORD_CURRENT",
        "PLUGIN_DOMAIN_RECORD_CORPUS_REVISION",
        "PLUGIN_DOMAIN_RECORD_CORPUS_EVENTS",
        "RELEVANCE_QUERY_OPERATIONS",
        "CONVERSATION_RELEVANCE_MESSAGES",
        "CONVERSATION_RELEVANCE_CHANGES",
        "FEEDBACK_ASSESSMENTS",
        "FEEDBACK_COMMAND_RECEIPTS",
        "COMMAND_IDEMPOTENCY",
        "EVENTS",
        "BRANES",
        "RELATIONS",
        "RELATION_PARTICIPANTS",
        "CORE_STORAGE_IDENTITY",
        "CORE_STORAGE_HISTORY_RECEIPTS",
        "CORE_HISTORY_DELETION_EXCLUSIONS",
        "LOCAL_IDENTITY_BINDINGS",
        "ORIGIN_ATTEMPT_CUSTODY",
        "CONVERSATION_PENDING_INPUTS",
        "MANAGED_PENDING_INPUT_ORIGINS",
        "CONVERSATION_INPUT_CONTROLS",
        "CONVERSATION_ROUTING_ATTEMPTS",
        "SCHEDULED_TASK_DEFINITIONS",
        "SCHEDULED_CONVERSATION_REFS",
        "SCHEDULED_TURN_REFS",
        "SCHEDULED_OCCURRENCES",
        "SCHEDULED_TASKS",
        "PRIVATE_CONVERSATION_DELETIONS",
        "CONVERSATION_AGENT_SESSION_CONTENT_DELETIONS",
        "ROUTING_PROFILES",
        "OPERATIONAL_FAILURES",
        "OPERATIONAL_FAILURE_OBSERVATIONS",
        "OPERATIONAL_FAILURE_REQUESTS",
        "OPERATIONAL_FAILURE_PROJECTION",
        "NOTIFICATIONS",
        "NOTIFICATION_ATTENTION",
        "NOTIFICATION_PROJECTION",
        "LOCAL_MANAGED_CONTEXTS",
        "LOCAL_NODE_BINDINGS",
        "ENROLLED_NODES",
        "ENROLLED_NODE_CREDENTIALS",
        "PRIOR_ATTEMPT_AUTHORITIES",
        "RESOURCE_OWNERSHIPS",
        "MANAGED_MEMBERSHIPS",
        "MANAGED_IDENTITY_BINDINGS",
        "PERMISSION_GRANTS",
        "SCOPED_PERMISSION_GRANTS",
        "COMPUTER_SUPERVISED_CHALLENGES",
        "COMPUTER_SUPERVISED_AUTHORITIES",
        "COMPUTER_EXECUTION_OPERATIONS",
        "AGENT_RUN_SEQUENTIAL_COMPUTER_OPERATIONS",
        "COMPUTER_EXECUTION_PHYSICAL_RESOURCE_RESERVATIONS",
        "AGENT_RUN_SEQUENTIAL_DELEGATIONS",
        "AGENT_RUN_SEQUENTIAL_MOVE_PREFIXES",
        "AGENT_RUN_SEQUENTIAL_SUPERVISED_CHALLENGES",
        "AGENT_RUN_SEQUENTIAL_COMPUTER_OPERATION_APPROVALS",
        "EXTERNAL_AUTHORIZATION_REGISTRATION_SLOTS",
        "AGENT_TOOL_OPERATION_APPROVALS",
        "AGENT_TOOL_REMOTE_SOURCES",
        "CONNECTIONS",
        "CONNECTION_DEFAULTS",
        "JOBS",
        "RUNS",
        "MOVES",
        "PLUGIN_LIFECYCLE",
        "SETTINGS",
        "CONVERSATION_AGENT_SESSIONS",
        "CONVERSATION_AGENT_TURNS",
        "CONVERSATION_AGENT_TURN_ATTACHMENTS",
        "AGENT_RUN_MODEL_ONLY_COMPOSITION_PRESETS",
        "AGENT_RUN_MODEL_ONLY_COMPOSITION_PRESET_DEFAULT",
        "MODEL_EMBEDDING_TARGET_PRESETS",
        "MODEL_EMBEDDING_TARGET_PRESET_DEFAULT",
        "AGENT_RUN_SEQUENTIAL_COMPOSITION_PRESETS",
        "AGENT_RUN_SEQUENTIAL_COMPOSITION_PRESET_DEFAULT",
        "AGENT_RUN_FUNCTION_TOOL_PRESET_BINDINGS",
    }
)
# The original cohort stays fixed so installed migration receipts remain a prefix.
_STRUCTURED_CONTENT_TABLES = frozenset(
    (
        "STRUCTURED_CONTENT_OBJECTS",
        "STRUCTURED_CONTENT_REFERENCES",
        "CAPTURED_MODEL_PROFILE_REVISIONS",
        "CAPTURED_SEQUENTIAL_PROFILE_REVISIONS",
        "CAPTURED_TOOL_BINDING_REFERENCES",
        "PERSONAL_TOOL_COMMANDS",
        "CAPTURED_ROUTING_PROFILE_REVISIONS",
        "PERSONAL_EXECUTION_CONTROLS",
        "PERSONAL_ROUTER_COMMANDS",
        "ROUTING_PROFILE_CANDIDATES",
        "ROUTING_PROFILE_FALLBACKS",
        "PERSONAL_EXECUTION_READ_BINDINGS",
        "PERSONAL_EXECUTION_READ_REQUESTS",
        "PERSONAL_EXECUTION_READ_ARGUMENTS",
        "PERSONAL_EXECUTION_RESPONSE_OPERATORS",
        "PERSONAL_COMMAND_RUN_DEFAULTS",
        "PERSONAL_COMMAND_RESPONSE_OPERATORS",
        "PERSONAL_COMMAND_ATTACHMENTS",
        "CAPTURED_FILE_OBJECTS",
        "CAPTURED_ARTIFACT_VERSIONS",
        "MANAGED_INPUT_COMMANDS",
        "PERSONAL_STEERING_COMMANDS",
        "PERSONAL_COMMAND_KINDS",
        "PERSONAL_ORDINARY_COMMANDS",
        "PERSONAL_COMMAND_TEXT_BLOCKS",
        "SCHEDULED_DEFINITION_METADATA",
        "MANAGED_INPUT_TEXT_BLOCKS",
        "MANAGED_INPUT_ATTACHMENTS",
    )
)
_MESSAGE_VECTOR_TABLES = frozenset(
    (
        "RELEVANCE_ARTIFACT_SCOPES",
        "RELEVANCE_ARTIFACT_GENERATIONS",
        "RELEVANCE_BASE_INHERITANCES",
        "RELEVANCE_VECTOR_ARTIFACTS",
        "RELEVANCE_VECTOR_PAYLOADS",
        "RELEVANCE_ARTIFACT_TERMS",
        "RELEVANCE_VECTOR_MEMBERSHIPS",
        "RELEVANCE_VECTOR_CHANGES",
        "RELEVANCE_VECTOR_BATCH_COMPLETIONS",
        "RELEVANCE_NATIVE_VECTOR_SLOTS",
        "RELEVANCE_NATIVE_VECTOR_SLOT_STATE",
        "RELEVANCE_NATIVE_VECTOR_BINDINGS",
        "RELEVANCE_NATIVE_BINDING_RETIREMENTS",
        "RELEVANCE_NATIVE_VECTOR_STEPS",
        "RELEVANCE_NATIVE_VECTOR_LAYOUTS",
        "RELEVANCE_VECTOR_SPACES",
        "RELEVANCE_VECTOR_GENERATIONS",
        "RELEVANCE_VECTOR_MESSAGE_VERSIONS",
        "RELEVANCE_VECTOR_FACETS",
        "RELEVANCE_VECTOR_GENERATION_FACETS",
        "RELEVANCE_VECTOR_RECORD_VERSIONS",
        "RELEVANCE_PROJECTION_OPERATION_JOURNAL",
        "RELEVANCE_PROJECTION_GENERATIONS",
        "RELEVANCE_PROJECTION_RETIREMENTS",
    )
)
_MEMORY_CORPUS_TABLES = frozenset(
    (
        "MEMORY_CORPUS_SCOPES",
        "MEMORY_CORPUS_OBSERVATIONS",
        "MEMORY_CORPUS_GENERATIONS",
        "MEMORY_CORPUS_ACTIVE",
        "MEMORY_CORPUS_RETENTIONS",
        "MEMORY_CORPUS_REVISIONS",
        "MEMORY_CORPUS_ITEMS",
        "MEMORY_CORPUS_VECTORS",
        "MEMORY_CORPUS_FORGET_ACTIONS",
        "MEMORY_CORPUS_TOMBSTONES",
        "MEMORY_CORPUS_WRITE_FENCES",
        "MEMORY_CORPUS_REBUILDS",
        "MEMORY_NATIVE_VECTOR_LAYOUTS",
        "MEMORY_NATIVE_VECTOR_STEPS",
        "MEMORY_INITIAL_VECTOR_ORIGINS",
        "MEMORY_INITIAL_VECTOR_LAYOUTS",
        "MEMORY_INITIAL_VECTOR_STEPS",
    )
)
_SUBSTRATE_TABLES = (
    _LEGACY_SUBSTRATE_TABLES
    | _STRUCTURED_CONTENT_TABLES
    | _MESSAGE_VECTOR_TABLES
    | {"MESSAGE_EMBEDDING_SPACES", "MESSAGE_EMBEDDING_SLOT_UPGRADES"}
    | _MEMORY_CORPUS_TABLES
    | _RECORD_FIELD_TABLES
    | {"EXTERNAL_AUTHORIZATION_REGISTRATION_SELECTION_SLOTS", "OAUTH_RECIPIENT_REJECTIONS"}
    | {
        "OAUTH_CEREMONY_APPROVALS",
        "OAUTH_CEREMONY_CUSTODY",
        "OAUTH_CEREMONY_DISCONNECTS",
        "OAUTH_CEREMONY_EFFECTS",
        "OAUTH_CEREMONY_HEADS",
        "OAUTH_CEREMONY_OPERATIONS",
        "OAUTH_CEREMONY_PROJECTION_STATE",
        "OAUTH_CEREMONY_QUARANTINES",
        "OAUTH_CEREMONY_VALIDATIONS",
        "OAUTH_RESOURCE_USE_CURRENT",
        "OAUTH_RESOURCE_USE_BINDINGS",
        "OAUTH_RESOURCE_USE_PROJECTION_STATE",
        "OAUTH_RESOURCE_USE_GLOBAL",
        "ROUTING_PROFILE_HEADS",
        "ROUTING_PROFILE_PROJECTION_STATE",
        "ROUTING_PROFILE_GLOBAL",
        "CORE_SCHEMA_CURRENT",
        "CONVERSATION_RELEVANCE_STATE",
        "LOCAL_IDENTITY_FACT_STATE",
        "SCOPED_GRANT_FACT_STATE",
        "SCOPED_GRANT_INVALID_STATE",
        "SETTINGS_FACT_STATE",
        "SCHEDULED_CURRENT_EVENTS",
        "CONVERSATION_INTAKE_HEADS",
        "CONVERSATION_TURN_HEADS",
        "WORKER_WAKE_STATE",
        "EVENT_TYPE_HEADS",
        "TURN_PROJECTION_CHANGES",
        "INPUT_PROJECTION_CHANGES",
        "JOB_EVENT_HEADS",
        "AGENT_RELATION_TARGETS",
        "AGENT_JOB_INVOCATIONS",
        "NOTIFICATION_PROJECTION_STATE",
    }
)


def require_server_version(connection):
    """Check new storage and recovery without fencing ordinary opens."""
    from branespace.kernel.ports.infrastructure.core_storage import StorageSetupProbeFailure

    if connection.version.split(".", 1)[0] != "23":
        raise StorageSetupProbeFailure("oracle_version_unsupported")


@dataclass(frozen=True, slots=True)
class OracleDestination:
    host: str
    port: int
    service_name: str
    user: str
    namespace: str
    password: Callable[[], str] = field(repr=False, compare=False)
    tls_ca_certificate: str = ""
    tls_root_certificate: Path | None = None
    tls_root_sha256: str | None = None
    local_tcp: bool = False
    sid: str = ""
    backup_directory: str = ""
    proxy_user: str = ""

    def __post_init__(self) -> None:
        if (
            type(self.service_name) is not str
            or type(self.sid) is not str
            or bool(self.service_name) == bool(self.sid)
        ):
            raise ValueError("Select exactly one Oracle service name or SID.")
        for value in (self.host, self.service_name or self.sid):
            if type(value) is not str or not value or value != value.strip() or "\x00" in value:
                raise ValueError("Oracle destination is invalid.")
        for value in (self.user, self.namespace, *((self.proxy_user,) if self.proxy_user else ())):
            if type(value) is not str or not _NAME.fullmatch(value) or value in ("SYS", "SYSTEM"):
                raise ValueError("A dedicated Oracle user and namespace are required.")
        if type(self.proxy_user) is not str or (
            self.proxy_user and (self.user != self.namespace or self.proxy_user == self.user)
        ):
            raise ValueError("Oracle recovery proxy must use a separate exact schema.")
        if type(self.backup_directory) is not str or (
            self.backup_directory and not _NAME.fullmatch(self.backup_directory)
        ):
            raise ValueError("Oracle backup directory name is invalid.")
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise ValueError("Oracle destination port is invalid.")
        if self.local_tcp and self.host not in ("127.0.0.1", "::1"):
            raise ValueError("Insecure Oracle is restricted to explicit loopback connections.")
        if self.tls_root_sha256 is not None and (
            self.tls_root_certificate is None
            or self.local_tcp
            or not re.fullmatch(r"[0-9a-f]{64}", self.tls_root_sha256)
        ):
            raise ValueError("Oracle TLS trust is inconsistent.")


def _tls_context(destination: OracleDestination) -> ssl.SSLContext | None:
    if destination.local_tcp:
        return None
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    if destination.tls_ca_certificate:
        context.load_verify_locations(
            cadata=certificate_bytes(destination.tls_ca_certificate).decode("ascii")
        )
    if destination.tls_root_certificate is not None:
        descriptor = None
        try:
            descriptor = os.open(
                destination.tls_root_certificate, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            )
            facts = os.fstat(descriptor)
            if not stat.S_ISREG(facts.st_mode) or not 0 < facts.st_size <= 1024 * 1024:
                raise ValueError
            content = os.read(descriptor, 1024 * 1024 + 1)
            if not 0 < len(content) <= 1024 * 1024:
                raise ValueError
            if destination.tls_root_sha256 is not None and (
                hashlib.sha256(content).hexdigest() != destination.tls_root_sha256
            ):
                raise ValueError
            context.load_verify_locations(cadata=content.decode("ascii"))
        except OSError, UnicodeError, ValueError:
            raise ConversationStorageError(
                "Oracle TLS trust is unavailable or differs from its binding."
            ) from None
        finally:
            if descriptor is not None:
                os.close(descriptor)
    return context


@dataclass(frozen=True, slots=True, repr=False)
class _OracleBinding:
    key: tuple
    parameters: dict = field(compare=False)


def _resolve_binding(destination, selection=()):
    context = _tls_context(destination)
    password = destination.password()
    if type(password) is not str or not password or "\x00" in password:
        raise ConversationStorageError("Oracle credential is unavailable.")
    parameters = dict(
        host=destination.host,
        port=destination.port,
        service_name=destination.service_name or None,
        sid=destination.sid or None,
        user=(destination.proxy_user + "[" + destination.user + "]")
        if destination.proxy_user
        else destination.user,
        password=password,
        protocol="tcp" if destination.local_tcp else "tcps",
        ssl_context=context,
        ssl_server_dn_match=True,
        tcp_connect_timeout=5,
        retry_count=0,
    )
    trust = (
        None
        if context is None
        else (
            context.minimum_version,
            context.maximum_version,
            context.verify_mode,
            context.check_hostname,
            tuple(
                sorted(
                    hashlib.sha256(cert).digest() for cert in context.get_ca_certs(binary_form=True)
                )
            ),
        )
    )
    key = (
        destination.namespace,
        selection,
        tuple(
            sorted(
                (name, value)
                for name, value in parameters.items()
                if name not in ("password", "ssl_context")
            )
        ),
        hashlib.sha256(password.encode("utf-8")).digest(),
        trust,
    )
    return _OracleBinding(key, parameters)


def _log_driver_code(error):
    """Keep only inert driver codes; diagnostics cannot replace the original failure."""
    with suppress(BaseException):
        arguments = BaseException.args.__get__(error)
        if not arguments:
            return
        code = getattr_static(arguments[0], "full_code", None)
        if type(code) is not str or len(code) not in (8, 9) or not _DRIVER_CODE.fullmatch(code):
            return
        logging.getLogger(__name__).warning(
            "Oracle storage driver failure: %s", code, exc_info=False, stack_info=False
        )


def _log_admission_timeout(operation, role, wait_ms, holders):
    logging.getLogger(__name__).warning(
        "oracle_connection_admission_timeout operation=%s role=%s wait_ms=%d holders=[%s]",
        operation,
        role,
        wait_ms,
        ", ".join(
            f"(role={holder_role} operation={site} held_ms={held_ms})"
            for holder_role, site, held_ms in holders
        ),
    )


@contextmanager
def writer_row_timeout(connection, *, wait_for_locks):
    """Allow Oracle to acknowledge its five-second row wait before the driver cancels it."""
    lease = connection._lease if type(connection) is LeaseConnection else None
    if lease is not None:
        connection._require_live()
    native = connection if lease is None else lease.connection
    if (
        not wait_for_locks
        or type(native) is not oracledb.Connection
        or native.call_timeout != _NATIVE_CALL_TIMEOUT_MS
    ):
        yield
        return
    try:
        native.call_timeout = _NATIVE_CALL_TIMEOUT_MS + _WRITER_ROW_REPLY_MARGIN_MS
        yield
    finally:
        try:
            native.call_timeout = _NATIVE_CALL_TIMEOUT_MS
        except BaseException:
            if lease is not None:
                lease.cleanup_failed()
            raise


class OracleConnectionOwner:
    """One lazy selected-runtime owner; every borrower renews private binding and guards."""

    def __init__(self, destination, *, expected_revision=None, expected_history=None):
        from branespace.data_layer.common.transactions.connections import ConnectionOwner
        from branespace.data_layer.oracle.database.locks import OracleWriterAdmission

        if type(destination) is not OracleDestination:
            raise TypeError("Oracle physical resources require an exact destination.")
        self.destination = destination
        self._revision, self._history = expected_revision, expected_history
        self._profile = (
            "oracle.operator" if destination.user == destination.namespace else "oracle.runtime"
        )
        self._closed_natives = set()
        self.writer_admission = OracleWriterAdmission(
            service_seconds=_NATIVE_CALL_TIMEOUT_MS / 1000
        )
        self._owner = ConnectionOwner(
            binding=lambda: _resolve_binding(destination, (expected_revision, expected_history)),
            opener=self._open_transport,
            root_capacity=4,
            writer_root_limit=2,
            root_service_timeout=_NATIVE_CALL_TIMEOUT_MS / 1000,
            on_admission_timeout=_log_admission_timeout,
            storage_identity=(
                getattr(expected_revision, "identity", None)
                or getattr(expected_history, "identity", None)
            ),
        )
        self.fact_retention = self._owner.fact_retention
        self.changes = self._owner.changes
        self._structural_profile = None
        self._preparation = {}
        self._physical_profiles = {}
        self._lifecycle_profile = (
            expected_revision is not None
            and not destination.proxy_user
            and destination.user != destination.namespace
        )
        self._owner._structural_profile_owner = self
        if self._lifecycle_profile:
            self._owner._physical_profile_owner = self

    def require_selection(self, destination, revision, history):
        if (
            destination is not self.destination
            or self._revision is not None
            and revision != self._revision
            or self._history is not None
            and history != self._history
        ):
            raise ConversationStorageError("Oracle physical resources belong to another binding.")

    @contextmanager
    def _open_transport(self, profile, binding):
        try:
            connection = oracledb.connect(**binding.parameters)
        except oracledb.Error as error:
            _log_driver_code(error)
            raise ConversationStorageError("Oracle storage is unavailable.") from None
        try:
            if self._lifecycle_profile:
                # The prompt uses several hundred distinct fixed statements.
                # Reserve at least half the instance cursor budget for active
                # cursors, triggers and recursive SQL on this physical session.
                limit = getattr(connection, "max_open_cursors", None)
                if type(limit) is int and connection.stmtcachesize < min(256, limit // 2):
                    connection.stmtcachesize = min(256, limit // 2)
                self._audit_transport(connection)
            yield connection
        finally:
            self._physical_profiles.pop(id(connection), None)
            if id(connection) in self._closed_natives:
                self._closed_natives.remove(id(connection))
            else:
                connection.close()

    def _close_native(self, native):
        native.close()
        self._physical_profiles.pop(id(native), None)
        self._closed_natives.add(id(native))

    def _audit_transport(self, connection):
        """Verify immutable runtime structure once for this physical connection."""
        from branespace.data_layer.oracle.database.change_tracking import physical_runtime_profile
        from branespace.data_layer.oracle.database.locks import _lock_id
        from branespace.data_layer.oracle.transactions.fixed_reads import _snapshot
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork

        generation = self.changes.structure_generation
        connection.call_timeout = _NATIVE_CALL_TIMEOUT_MS
        connection.autocommit = False
        keys = tuple(
            _lock_id(self.destination.namespace, purpose)
            for purpose in ("initialization", "managed:barrier")
        )
        _acquire_preparation(connection, self.destination, keys)
        try:
            # This private physical connection has no session or callback yet.
            # Inspect table presence, history and guards in one read-only cut.
            with _snapshot(OracleUnitOfWork(connection)):
                eligible, schema_revision = physical_runtime_profile(
                    connection,
                    self.destination,
                    self._revision,
                    self._history,
                )
        finally:
            _release_preparation(connection, keys)
        if generation != self.changes.structure_generation:
            raise ConversationStorageError("Oracle structure changed while opening a transport.")
        self._physical_profiles[id(connection)] = connection, generation, eligible, schema_revision

    def _physical_profile(self, connection):
        """Local custody only; ordinary data currentness comes from visit counters."""
        if type(connection) is LeaseConnection:
            connection._require_live()
        native = connection._lease.connection if type(connection) is LeaseConnection else connection
        profile = self._physical_profiles.get(id(native))
        if (
            profile is None
            or profile[0] is not native
            or profile[1] != self.changes.structure_generation
        ):
            return None
        return profile[2]

    def require_structure_revision(self, connection, revision):
        # Ordinary admission also serves audited transports without change tracking.
        self._require_structure_revision(connection, revision, require_clock=False)

    def _require_structure_revision(self, connection, revision, *, require_clock=True):
        """A supported foreign maintenance commit retires this audited transport."""
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        if type(connection) is LeaseConnection:
            connection._require_live()
        native = connection._lease.connection if type(connection) is LeaseConnection else connection
        profile = self._physical_profiles.get(id(native))
        if (
            profile is None
            or profile[0] is not native
            or profile[1] != self.changes.structure_generation
            or (require_clock and not profile[2])
            or type(revision) is not int
            or profile[3] != revision
        ):
            if type(connection) is LeaseConnection:
                connection._lease.discard()
            self.changes.invalidate_structure()
            raise TransactionScopeError(
                "Oracle structural admission changed; reopen the physical connection."
            )

    @contextmanager
    def lease(self, *, readonly, confirmation=False, nonblocking=False):
        try:
            with self._owner.lease(
                self._profile, readonly=readonly, confirmation=confirmation, nonblocking=nonblocking
            ) as lease:
                state = self._prepare_owned(lease)
                if state is None:
                    _prepare_connection(
                        lease.connection, self.destination, required_tables=_SUBSTRATE_TABLES
                    )
                try:
                    yield lease
                finally:
                    if state is not None:
                        state["active"] = False
                        self._preparation.pop(lease)
                        closed = id(state["native"]) in self._closed_natives
                        try:
                            if not closed:
                                _release_preparation(state["native"], state["keys"])
                            if state["joined"]:
                                raise ConversationStorageError(
                                    "Oracle preparation join escaped its owner."
                                )
                        except BaseException:
                            # Preserve any acknowledged writer result. The existing
                            # provider cleanup receipt withholds successful release.
                            self._structural_profile = None
                            lease.cleanup_failed()
        except oracledb.Error as error:
            self._structural_profile = None
            _log_driver_code(error)
            raise ConversationStorageError("Oracle storage is unavailable.") from None
        except BaseException:
            self._structural_profile = None
            raise

    def finish(self, lease, transactions):
        """Attest only an acknowledged clean UOW; caught uncertain outcomes discard."""
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork

        previous, self._structural_profile = self._structural_profile, None
        if type(transactions) is not OracleUnitOfWork:
            lease.cleanup_failed()
            return False
        observed = transactions._connection
        if observed is not lease.connection and not (
            type(observed) is LeaseConnection and observed._lease is lease
        ):
            lease.cleanup_failed()
            return False
        discarded = type(observed) is LeaseConnection and observed.discarded
        if id(lease.connection) in self._closed_natives:
            # An explicit borrower close cannot attest its prior transaction state.
            return False
        if transactions._uncertain or transactions._observation_retired:
            lease.discard()
            return False
        try:
            connection = lease.connection
            if (
                transactions._scope is not None
                or transactions._reading
                or transactions._storage_phase is not None
                or connection.autocommit
                or connection.transaction_in_progress
                or not connection.is_healthy()
            ):
                lease.cleanup_failed()
                return False
            if discarded:
                # Temporary native resources forbid reuse, but a settled transaction
                # and acknowledged physical close still certify complete cleanup.
                self._close_native(connection)
                return True
            lease.mark_reusable()
            self._structural_profile = transactions._structural_profile_candidate or previous
            return True
        except BaseException:
            # A reset/health failure cannot rewrite an acknowledged COMMIT.
            lease.cleanup_failed()
            return False

    def state(self):
        return self._owner.state()

    def close(self):
        self._structural_profile = None
        self._owner.close()

    def _prepare_owned(self, lease):
        """Borrow current maintenance custody; structure was audited at physical open."""
        from branespace.data_layer.oracle.database.locks import _lock_id

        destination, connection = self.destination, lease.connection
        if not self._lifecycle_profile:
            return None
        if self._physical_profile(connection) is None:
            raise ConversationStorageError("Oracle physical structure profile is unavailable.")
        if connection.transaction_in_progress:
            raise ConversationStorageError("Oracle preparation requires an idle native connection.")
        connection.call_timeout = _NATIVE_CALL_TIMEOUT_MS
        connection.autocommit = False
        keys = tuple(
            _lock_id(destination.namespace, purpose)
            for purpose in ("initialization", "managed:barrier")
        )
        held = ()
        try:
            _acquire_preparation(connection, destination, keys)
            held = keys
            state = dict(
                lease=lease,
                native=connection,
                thread=get_ident(),
                keys=keys,
                active=True,
                joined=set(),
            )
            self._preparation[lease] = state
            return state
        except BaseException:
            try:
                _release_preparation(connection, held)
            except BaseException:
                lease.cleanup_failed()
            lease.discard()
            raise


def require_connection_owner(owner, destination, revision=None, history=None):
    if type(owner) is not OracleConnectionOwner:
        raise ConversationStorageError("Oracle physical resources belong to another binding.")
    owner.require_selection(destination, revision, history)
    return owner


def _prepare_connection(connection, destination, *, required_tables):
    connection.call_timeout = _NATIVE_CALL_TIMEOUT_MS
    connection.autocommit = False
    execute(
        connection,
        "ALTER SESSION SET NLS_COMP=BINARY NLS_SORT=BINARY "
        "NLS_NUMERIC_CHARACTERS='.,' "
        f'CURRENT_SCHEMA="{destination.namespace}"',
    )
    _verify_namespace(connection, destination, required_tables=required_tables)


def _verify_namespace(connection, destination, *, required_tables):
    if destination.proxy_user and row(
        connection,
        "SELECT SYS_CONTEXT('USERENV','SESSION_USER') AS principal, "
        "SYS_CONTEXT('USERENV','PROXY_USER') AS proxy FROM dual",
    ) != {"principal": destination.user, "proxy": destination.proxy_user}:
        raise ConversationStorageError("Oracle recovery proxy identity differs.")
    presence, parameters = _table_presence(required_tables, destination.namespace)
    selected = row(
        connection,
        "SELECT SYS_CONTEXT('USERENV','CURRENT_SCHEMA') AS name,"
        + presence
        + " AS present FROM dual",
        parameters,
    )
    _require_namespace(
        destination.namespace, selected["name"], len(required_tables or ()), selected["present"]
    )


def _table_presence(required_tables, namespace):
    if not required_tables:
        return "0", {}
    binds = {f"t{i}": table for i, table in enumerate(sorted(required_tables))}
    return (
        "(SELECT COUNT(*) FROM all_tables WHERE owner=:owner AND table_name IN ("
        + ",".join(":" + key for key in binds)
        + "))",
        binds | {"owner": namespace},
    )


def _require_namespace(expected, actual, count, present):
    if actual != expected:
        raise ConversationStorageError("Selected Oracle namespace is unavailable.")
    if present != count:
        raise ConversationStorageError("Selected Oracle substrate is incomplete.")


@dataclass(slots=True)
class OracleCleanupReceipt:
    confirmed: bool = False
    transactions: object = None


def allow_migration_statements(connection):
    """Permit long statements on a dedicated migration handle; lock deadlines remain in force."""
    connection.call_timeout = 0


@contextmanager
def open_connection(
    destination: OracleDestination,
    *,
    cleanup_receipt: OracleCleanupReceipt | None = None,
    namespace_required: bool = True,
    maintenance: bool = False,
    migration_statements: bool = False,
    connection_owner: OracleConnectionOwner | None = None,
    readonly: bool = False,
    confirmation: bool = False,
    nonblocking: bool = False,
    expected_revision=None,
    expected_history=None,
) -> Iterator[oracledb.Connection]:
    if (
        type(namespace_required) is not bool
        or type(maintenance) is not bool
        or type(migration_statements) is not bool
        or ((maintenance or migration_statements) and not namespace_required)
    ):
        raise ConversationStorageError("Oracle maintenance namespace option is invalid.")
    if connection_owner is not None:
        owner = require_connection_owner(
            connection_owner, destination, expected_revision, expected_history
        )
        if not namespace_required or maintenance or migration_statements or cleanup_receipt is None:
            raise ConversationStorageError("Oracle ordinary lease requires cleanup custody.")
        cleanup_receipt.confirmed = False
        cleanup_receipt.transactions = None
        refusal = None
        with owner.lease(
            readonly=readonly, confirmation=confirmation, nonblocking=nonblocking
        ) as lease:
            borrowed = LeaseConnection(
                lease, on_close=owner._close_native, escape_methods=("createlob", "gettype")
            )
            # An already handled caller exception is not a failure of this
            # borrower; only completion of this yield can attest its cleanup.
            completed = False
            try:
                yield borrowed
                completed = True
            except BaseException as error:
                from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork

                transactions = cleanup_receipt.transactions
                if (
                    type(transactions) is not OracleUnitOfWork
                    or transactions._connection is not borrowed
                    or getattr(transactions, "_unstarted_refusal", None) is not error
                ):
                    raise
                transactions._unstarted_refusal = None
                completed, refusal = True, error
            finally:
                try:
                    borrowed.retire()
                except LeaseHandleCleanupError:
                    pass  # Cursor cleanup has already latched the physical owner failure.
                except BaseException:
                    lease.cleanup_failed()
                transactions = cleanup_receipt.transactions
                if transactions is not None:
                    if completed:
                        cleanup_receipt.confirmed = owner.finish(lease, transactions)
                    transactions._retire_observation()
        if owner.state().cleanup_failures:
            cleanup_receipt.confirmed = False
        if refusal is not None:
            if cleanup_receipt.confirmed is not True:
                raise TransactionOutcomeUnknownError(
                    "Oracle writer admission cleanup is unconfirmed."
                )
            raise refusal
        return
    # Maintenance must read the owned original substrate before applying its
    # exact pending migrations; candidate-only tables do not exist yet.
    required_tables = _LEGACY_SUBSTRATE_TABLES if maintenance else _SUBSTRATE_TABLES
    if cleanup_receipt is not None:
        cleanup_receipt.confirmed = False
        cleanup_receipt.transactions = None
    connection = None
    primary = None
    try:
        binding = _resolve_binding(destination)
        connection = oracledb.connect(**binding.parameters)
        _prepare_connection(
            connection,
            destination,
            required_tables=required_tables if namespace_required else None,
        )
        if migration_statements:
            allow_migration_statements(connection)
        yield connection
    except oracledb.Error as error:
        primary = ConversationStorageError("Oracle storage is unavailable.")
        _log_driver_code(error)
        raise primary from None
    except BaseException as error:
        primary = error
        raise
    finally:
        if connection is not None:
            try:
                connection.close()
                if cleanup_receipt is not None:
                    cleanup_receipt.confirmed = True
            except BaseException as error:
                if primary is not None:
                    if (
                        cleanup_receipt is not None
                        and getattr(cleanup_receipt.transactions, "_unstarted_refusal", None)
                        is primary
                    ):
                        raise TransactionOutcomeUnknownError(
                            "Oracle writer admission cleanup is unconfirmed."
                        ) from None
                    primary.add_note("Oracle connection cleanup could not be confirmed.")
                else:
                    # Cleanup cannot change an already acknowledged commit into
                    # an uncertain mutation outcome.
                    if not isinstance(error, Exception):
                        raise
                    with suppress(BaseException):
                        logging.getLogger(__name__).warning(
                            "Oracle connection cleanup could not be confirmed."
                        )


def _acquire_preparation(connection, destination, keys):
    held = ()
    try:
        with connection.cursor() as cursor:
            status = {name: cursor.var(int) for name in ("init_status", "managed_status")}
            sql = (
                "BEGIN EXECUTE IMMEDIATE 'ALTER SESSION SET NLS_COMP=BINARY NLS_SORT=BINARY "
                "NLS_NUMERIC_CHARACTERS=''.,'' CURRENT_SCHEMA=\"" + destination.namespace + "\"'; "
                ":init_status:=SYS.DBMS_LOCK.REQUEST(id=>:init_key,lockmode=>4,"
                "timeout=>0,release_on_commit=>FALSE); "
                "IF :init_status=0 THEN :managed_status:=SYS.DBMS_LOCK.REQUEST(id=>:managed_key,"
                "lockmode=>4,timeout=>0,release_on_commit=>FALSE); "
                "ELSE :managed_status:=-1; END IF; END;"
            )
            try:
                cursor.execute(sql, status | {"init_key": keys[0], "managed_key": keys[1]})
            finally:
                held = tuple(
                    key
                    for name, key in zip(status, keys, strict=True)
                    if status[name].getvalue() == 0
                )
            if held != keys:
                raise ConversationStorageError("Oracle preparation exclusion is unavailable.")
    except BaseException:
        _release_preparation(connection, held)
        raise


def _release_preparation(connection, keys):
    """Acknowledge each release, with one submission and original reverse order."""
    if not keys:
        return
    with connection.cursor() as cursor:
        outputs = {f"r{index}": cursor.var(int) for index in range(len(keys))}
        cursor.execute(
            "BEGIN "
            + "".join(
                f":r{index}:=SYS.DBMS_LOCK.RELEASE(id=>:k{index});" for index in range(len(keys))
            )
            + " END;",
            outputs | {f"k{index}": key for index, key in enumerate(reversed(keys))},
        )
        if any(value.getvalue() != 0 for value in outputs.values()):
            raise ConversationStorageError("Oracle preparation release is unconfirmed.")
