"""Explicit Oracle destinations and bounded native connection ownership."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import ssl
import stat
import sys
import weakref
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock

import oracledb

from branespace.data_layer.oracle.database.statements import execute, row, rows
from branespace.data_layer.transport.security import certificate_bytes
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

_NAME = re.compile(r"[A-Z][A-Z0-9_]{0,127}\Z")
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
        "RELEVANCE_NATIVE_VECTOR_STEPS",
        "RELEVANCE_NATIVE_VECTOR_LAYOUTS",
        "RELEVANCE_VECTOR_SPACES",
        "RELEVANCE_VECTOR_GENERATIONS",
        "RELEVANCE_VECTOR_MESSAGE_VERSIONS",
        "RELEVANCE_MESSAGE_VECTORS",
        "RELEVANCE_VECTOR_FACETS",
        "RELEVANCE_VECTOR_GENERATION_FACETS",
        "RELEVANCE_VECTOR_RECORD_VERSIONS",
        "RELEVANCE_RECORD_VECTORS",
        "RELEVANCE_RECORD_LEXICAL_TERMS",
        "RELEVANCE_MESSAGE_LEXICAL_TERMS",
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
    | _MEMORY_CORPUS_TABLES
) | _RECORD_FIELD_TABLES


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


class _ReadPoolConnection(oracledb.Connection):
    """Only the adapter may release a clean lease; close always discards it.

    In particular, failed DBMS_LOCK cleanup must terminate the native session,
    not return its surviving session lock to another caller.
    """

    def __init__(self, *args, pool=None, **kwargs):
        super().__init__(*args, pool=pool, **kwargs)
        self._owner_pool = pool
        self._lease_ended = False

    def close(self):
        if not self._lease_ended:
            self._owner_pool.drop(self)
            self._lease_ended = True


def _close_orphaned_read_pool(pool):
    try:
        pool.close(force=True)
    except BaseException:
        # Finalizer failures cannot expose native connection details or claim
        # that cleanup succeeded. Explicit owner close remains inspectable.
        with suppress(BaseException):
            logging.getLogger(__name__).warning(
                "Oracle idle read pool cleanup could not be confirmed."
            )


class OracleReadConnectionPool:
    """Lazy, provider-owned read connections; no process-global cache or I/O at construction.

    Every acquisition resolves credentials and validates TLS inputs again. A
    changed credential/trust binding replaces an idle pool, never an active lease.
    Source, history and permission checks are performed by the ordinary adapter
    session after acquisition. A pool is never an admission decision.
    """

    def __init__(self):
        self._lock = Lock()
        self._pool = self._key = self._finalizer = None
        self._leased = 0
        self._closed = self._failed = False

    def acquire(self, parameters):
        context = parameters["ssl_context"]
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
                        hashlib.sha256(cert).digest()
                        for cert in context.get_ca_certs(binary_form=True)
                    )
                ),
            )
        )
        key = (
            tuple(
                sorted(
                    (name, value)
                    for name, value in parameters.items()
                    if name not in ("password", "ssl_context")
                )
            ),
            hashlib.sha256(parameters["password"].encode("utf-8")).digest(),
            trust,
        )
        with self._lock:
            if self._closed or self._failed:
                raise ConversationStorageError("Oracle read connection owner is unavailable.")
            if self._pool is not None and key != self._key:
                if self._leased:
                    raise ConversationStorageError("Oracle connection binding changed during use.")
                self._pool.close()
                self._finalizer.detach()
                self._pool = self._key = self._finalizer = None
            if self._pool is None:
                self._pool = oracledb.create_pool(
                    **parameters,
                    min=0,
                    max=4,
                    increment=1,
                    getmode=oracledb.POOL_GETMODE_TIMEDWAIT,
                    wait_timeout=2000,
                    timeout=60,
                    max_lifetime_session=300,
                    ping_interval=30,
                    connectiontype=_ReadPoolConnection,
                )
                self._key = key
                # A live session retains its provider and this owner. Finalization
                # only closes abandoned idle ownership; explicit close is preferred.
                self._finalizer = weakref.finalize(self, _close_orphaned_read_pool, self._pool)
            pool = self._pool
            self._leased += 1
        try:
            return pool.acquire()
        except BaseException:
            with self._lock:
                self._leased -= 1
            raise

    def finish(self, connection, *, reuse):
        try:
            if connection._owner_pool is not self._pool:
                raise ConversationStorageError("Oracle read lease belongs to another owner.")
            if not connection._lease_ended:
                if (
                    reuse
                    and not connection.autocommit
                    and not connection.transaction_in_progress
                    and connection.is_healthy()
                ):
                    # ConnectionPool.release calls connection.close. Our close
                    # deliberately discards, so invoke the public base method
                    # only after this clean-lease proof to return it to its pool.
                    oracledb.Connection.close(connection)
                    connection._lease_ended = True
                else:
                    connection.close()
        except BaseException:
            with self._lock:
                self._failed = True
            raise
        finally:
            with self._lock:
                self._leased -= 1

    def close(self):
        with self._lock:
            if self._leased:
                raise ConversationStorageError("Oracle read sessions are still active.")
            if self._pool is not None:
                self._pool.close()
                self._finalizer.detach()
                self._pool = self._key = self._finalizer = None
            self._closed = True


@dataclass(slots=True)
class OracleCleanupReceipt:
    confirmed: bool = False
    reusable: bool = False


@contextmanager
def open_connection(
    destination: OracleDestination,
    *,
    cleanup_receipt: OracleCleanupReceipt | None = None,
    namespace_required: bool = True,
    maintenance: bool = False,
    read_pool: OracleReadConnectionPool | None = None,
) -> Iterator[oracledb.Connection]:
    if (
        type(namespace_required) is not bool
        or type(maintenance) is not bool
        or (maintenance and not namespace_required)
    ):
        raise ConversationStorageError("Oracle maintenance namespace option is invalid.")
    # Maintenance must read the owned original substrate before applying its
    # exact pending migrations; candidate-only tables do not exist yet.
    required_tables = _LEGACY_SUBSTRATE_TABLES if maintenance else _SUBSTRATE_TABLES
    if read_pool is not None and (
        type(read_pool) is not OracleReadConnectionPool
        or destination.user == destination.namespace
        or not namespace_required
        or maintenance
        or cleanup_receipt is None
    ):
        raise ConversationStorageError("Oracle read pooling requires an exact runtime lease.")
    if cleanup_receipt is not None:
        cleanup_receipt.confirmed = cleanup_receipt.reusable = False
    connection = None
    try:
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
        connection = (
            oracledb.connect(**parameters) if read_pool is None else read_pool.acquire(parameters)
        )
        connection.call_timeout = 5000
        if destination.proxy_user and row(
            connection,
            "SELECT SYS_CONTEXT('USERENV','SESSION_USER') AS principal, "
            "SYS_CONTEXT('USERENV','PROXY_USER') AS proxy FROM dual",
        ) != {"principal": destination.user, "proxy": destination.proxy_user}:
            raise ConversationStorageError("Oracle recovery proxy identity differs.")
        connection.autocommit = False
        # No driver-global defaults, current-schema discovery or string DSNs.
        # Reset and verify these settings for every acquired native lease.
        execute(connection, "ALTER SESSION SET NLS_COMP=BINARY")
        execute(connection, "ALTER SESSION SET NLS_SORT=BINARY")
        execute(connection, "ALTER SESSION SET NLS_NUMERIC_CHARACTERS='.,'")
        execute(connection, f'ALTER SESSION SET CURRENT_SCHEMA="{destination.namespace}"')
        selected = row(
            connection, "SELECT SYS_CONTEXT('USERENV', 'CURRENT_SCHEMA') AS name FROM dual"
        )
        if selected["name"] != destination.namespace:
            raise ConversationStorageError("Selected Oracle namespace is unavailable.")
        present = {
            record["table_name"]
            for record in rows(
                connection,
                "SELECT table_name FROM all_tables WHERE owner=:owner",
                {"owner": destination.namespace},
            )
        }
        # CURRENT_SCHEMA alone also permits public-synonym resolution. Require
        # actual owned tables before any unqualified store query can execute.
        if namespace_required and not present >= required_tables:
            raise ConversationStorageError("Selected Oracle substrate is incomplete.")
        yield connection
    except oracledb.Error:
        raise ConversationStorageError("Oracle storage is unavailable.") from None
    finally:
        primary = sys.exception()
        if connection is not None:
            try:
                if read_pool is None:
                    connection.close()
                else:
                    read_pool.finish(
                        connection,
                        reuse=primary is None and cleanup_receipt.reusable,
                    )
                if cleanup_receipt is not None:
                    cleanup_receipt.confirmed = True
            except BaseException as error:
                if primary is not None:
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
