"""Bounded native ODBC custody for one SQL Server 2025 database/schema."""

import logging
import re
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass, field

import pyodbc

from branespace.data_layer.sqlserver.database.statements import row, rows
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.infrastructure.core_storage import StorageSetupProbeFailure

# Pooling can preserve native session locks and SET state across logical closes.
# The adapter always owns and closes one physical session.
pyodbc.pooling = False
_QUERY_TIMEOUT_SECONDS = 5


def native_driver_available():
    """Inspect installed driver registration without opening a database."""
    try:
        return "ODBC Driver 18 for SQL Server" in pyodbc.drivers()
    except pyodbc.Error:
        return False


_LEGACY_SUBSTRATE_TABLES = frozenset(
    [
        "agent_run_function_tool_preset_bindings",
        "agent_run_model_only_composition_presets",
        "agent_run_model_only_composition_preset_default",
        "agent_run_sequential_composition_presets",
        "agent_run_sequential_composition_preset_default",
        "agent_run_sequential_computer_operations",
        "agent_run_sequential_computer_operation_approvals",
        "agent_run_sequential_delegations",
        "agent_run_sequential_move_prefixes",
        "agent_run_sequential_supervised_challenges",
        "agent_tool_operation_approvals",
        "agent_tool_remote_sources",
        "branes",
        "command_idempotency",
        "computer_execution_operations",
        "computer_execution_physical_resource_reservations",
        "computer_supervised_authorities",
        "computer_supervised_challenges",
        "connections",
        "connection_defaults",
        "conversation_agent_sessions",
        "conversation_agent_session_content_deletions",
        "conversation_agent_turns",
        "conversation_agent_turn_attachments",
        "conversation_input_controls",
        "conversation_pending_inputs",
        "conversation_relevance_changes",
        "conversation_relevance_messages",
        "conversation_routing_attempts",
        "core_history_deletion_exclusions",
        "core_initialization_intent",
        "core_schema_migrations",
        "core_storage_history_receipts",
        "core_storage_identity",
        "core_write_serialization",
        "enrolled_nodes",
        "enrolled_node_credentials",
        "events",
        "external_authorization_registration_slots",
        "feedback_assessments",
        "feedback_command_receipts",
        "jobs",
        "local_identity_bindings",
        "local_identity_fact_state",
        "scoped_grant_fact_state",
        "scoped_grant_invalid_state",
        "settings_fact_state",
        "local_managed_contexts",
        "local_node_bindings",
        "local_shell_browser_bindings",
        "managed_identity_bindings",
        "managed_memberships",
        "managed_migration_steps",
        "managed_namespace_history",
        "managed_pending_input_origins",
        "memory_revectorization_job_authorizations",
        "model_embedding_target_presets",
        "model_embedding_target_preset_default",
        "moves",
        "native_stat_metrics",
        "native_stat_observations",
        "native_stat_values",
        "notifications",
        "notification_attention",
        "notification_projection",
        "notification_projection_state",
        "operational_failures",
        "operational_failure_observations",
        "operational_failure_projection",
        "operational_failure_requests",
        "sqlserver_storage_changes",
        "origin_attempt_custody",
        "permission_grants",
        "plugin_domain_record_corpus_events",
        "plugin_domain_record_corpus_revision",
        "plugin_domain_record_current",
        "plugin_lifecycle",
        "plugin_registry_sources",
        "plugin_registry_source_trusted_keys",
        "prior_attempt_authorities",
        "private_conversation_deletions",
        "relations",
        "relation_participants",
        "relevance_host_projection_abandonments",
        "relevance_host_projection_coordination",
        "relevance_query_operations",
        "resource_ownerships",
        "routing_profiles",
        "runs",
        "scheduled_occurrences",
        "scheduled_tasks",
        "scheduled_task_definitions",
        "scheduled_conversation_refs",
        "scheduled_turn_refs",
        "scoped_permission_grants",
        "settings",
    ]
)
# The original cohort stays fixed so installed migration receipts remain a prefix.
_STRUCTURED_CONTENT_TABLES = frozenset(
    (
        "structured_content_objects",
        "structured_content_references",
        "captured_model_profile_revisions",
        "captured_sequential_profile_revisions",
        "captured_tool_binding_references",
        "personal_tool_commands",
        "captured_routing_profile_revisions",
        "personal_execution_controls",
        "personal_router_commands",
        "routing_profile_candidates",
        "routing_profile_fallbacks",
        "personal_execution_read_bindings",
        "personal_execution_read_requests",
        "personal_execution_read_arguments",
        "personal_execution_response_operators",
        "personal_command_run_defaults",
        "personal_command_response_operators",
        "personal_command_attachments",
        "captured_file_objects",
        "captured_artifact_versions",
        "managed_input_commands",
        "personal_steering_commands",
        "personal_command_kinds",
        "personal_ordinary_commands",
        "personal_command_text_blocks",
        "scheduled_definition_metadata",
        "managed_input_text_blocks",
        "managed_input_attachments",
    )
)
_MESSAGE_VECTOR_TABLES = frozenset(
    (
        "relevance_vector_spaces",
        "relevance_vector_generations",
        "relevance_vector_message_versions",
        "relevance_vector_facets",
        "relevance_vector_generation_facets",
        "relevance_vector_record_versions",
        "relevance_artifact_scopes",
        "relevance_artifact_generations",
        "relevance_base_inheritances",
        "relevance_vector_artifacts",
        "relevance_vector_payloads",
        "relevance_artifact_terms",
        "relevance_vector_memberships",
        "relevance_vector_changes",
        "relevance_vector_batch_completions",
        "relevance_projection_operation_journal",
        "relevance_projection_generations",
        "relevance_projection_retirements",
    )
)
_SUBSTRATE_VIEWS = frozenset(
    (
        "relevance_vector_members",
        "relevance_message_vectors",
        "relevance_record_vectors",
        "relevance_message_lexical_terms",
        "relevance_record_lexical_terms",
    )
)
_MEMORY_CORPUS_TABLES = frozenset(
    (
        "memory_corpus_scopes",
        "memory_corpus_observations",
        "memory_corpus_generations",
        "memory_corpus_active",
        "memory_corpus_retentions",
        "memory_corpus_revisions",
        "memory_corpus_items",
        "memory_corpus_vectors",
        "memory_corpus_forget_actions",
        "memory_corpus_tombstones",
        "memory_corpus_write_fences",
        "memory_corpus_rebuilds",
    )
)
_RECORD_PREPARATION_TABLES = frozenset(
    (
        "plugin_record_field_layouts",
        "plugin_record_field_objects",
        "plugin_record_schema_preparations",
        "plugin_record_preparation_layouts",
    )
)
_SUBSTRATE_TABLES = (
    _LEGACY_SUBSTRATE_TABLES
    | _STRUCTURED_CONTENT_TABLES
    | _MESSAGE_VECTOR_TABLES
    | _MEMORY_CORPUS_TABLES
    | _RECORD_PREPARATION_TABLES
    | {"external_authorization_registration_selection_slots", "oauth_recipient_rejections"}
    | {
        "oauth_ceremony_approvals",
        "oauth_ceremony_custody",
        "oauth_ceremony_disconnects",
        "oauth_ceremony_effects",
        "oauth_ceremony_heads",
        "oauth_ceremony_operations",
        "oauth_ceremony_projection_state",
        "oauth_ceremony_quarantines",
        "oauth_ceremony_validations",
        "oauth_resource_use_current",
        "oauth_resource_use_bindings",
        "oauth_resource_use_projection_state",
        "oauth_resource_use_global",
        "routing_profile_heads",
        "routing_profile_projection_state",
        "routing_profile_global",
        "core_schema_current",
        "conversation_relevance_state",
        "scheduled_current_events",
        "conversation_turn_heads",
        "worker_wake_state",
        "event_type_heads",
        "turn_projection_changes",
        "input_projection_changes",
        "job_event_heads",
        "agent_relation_targets",
        "agent_job_invocations",
        "conversation_intake_heads",
    }
)

_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")


@dataclass(frozen=True, slots=True)
class SQLServerDestination:
    host: str
    port: int
    database: str
    namespace: str
    user: str
    password: object = field(repr=False, compare=False)
    tls_trust: str = "system"
    tls_server_name: str = ""
    local_tcp: bool = False
    backup_media: object = None

    def __post_init__(self):
        if (
            type(self.host) is not str
            or re.fullmatch(r"[A-Za-z0-9.:-]{1,253}", self.host) is None
            or type(self.port) is not int
            or not 1 <= self.port <= 65535
            or any(
                type(value) is not str or not _NAME.fullmatch(value)
                for value in (self.database, self.namespace, self.user)
            )
            or self.database in {"master", "tempdb", "model", "msdb"}
            or self.namespace != "dbo"
            or self.user in {"sa", "dbo", "guest"}
            or not callable(self.password)
            or self.tls_trust != "system"
            or type(self.tls_server_name) is not str
            or (
                self.tls_server_name
                and re.fullmatch(r"[A-Za-z0-9.-]{1,253}", self.tls_server_name) is None
            )
            or type(self.local_tcp) is not bool
            or (self.local_tcp and self.host not in {"127.0.0.1", "::1"})
        ):
            raise ValueError(
                "SQL Server requires an exact dedicated database, schema and principal."
            )


class SQLServerConnection:
    """Native handle plus immutable composition provenance, entirely adapter-owned."""

    def __init__(self, native, destination):
        self._transport, self.destination = native, destination
        self._runtime_owned = self._borrowed = self._raw_exposed = False
        self._borrow_thread = None
        self._cursor_count = 0
        self._cursor_failed = False
        self._execution_failures = 0
        self._native_activity = 0
        self._fixed_read_origin = self._fixed_read_return = None
        self._units = []
        self._session_locks = set()
        self._principal = None
        self._native_identity = None

    def _require_borrower(self):
        from threading import get_ident

        if self._runtime_owned and (not self._borrowed or self._borrow_thread != get_ident()):
            raise ConversationStorageError("SQL Server transport has no current borrower.")

    @property
    def _native(self):
        self._require_borrower()
        self._raw_exposed = True
        return self._transport

    @property
    def autocommit(self):
        self._require_borrower()
        return self._transport.autocommit

    def cursor(self):
        self._require_borrower()
        self._raw_exposed = True
        return self._transport.cursor()

    @contextmanager
    def _cursor(self):
        self._require_borrower()
        # A cursor can execute multiple statements. Observations are reusable
        # only with no open cursor and no activity since its acknowledged close.
        self._native_activity += 1
        try:
            cursor = self._transport.cursor()
        except BaseException:
            self._execution_failures += 1
            raise
        self._cursor_count += 1
        try:
            yield cursor
            # ODBC may deliver a batch failure only after its first result.
            # Consume all completions before releasing owned statement custody.
            while cursor.nextset():
                pass
        except BaseException:
            # A reported failure can abort the native transaction while the
            # caller catches the exception. Its owner must revalidate before
            # another operation; successful statements need no status poll.
            self._execution_failures += 1
            raise
        finally:
            try:
                cursor.close()
            except BaseException:
                self._cursor_failed = True
                self._execution_failures += 1
                raise
            finally:
                self._cursor_count -= 1
                self._native_activity += 1

    def close(self):
        self._raw_exposed = True
        self._transport.close()


def owned_cursor(connection):
    """Keep unchanged native cursors inside acknowledged adapter custody."""
    from branespace.data_layer.common.transactions.connections.leased_handles import LeaseConnection

    if type(connection) is LeaseConnection:
        connection = connection.native_for_validation()
    if type(connection) is SQLServerConnection:
        return connection._cursor()
    return closing(connection.cursor())


@dataclass(slots=True)
class SQLServerCleanupReceipt:
    confirmed: bool = False


def _value(value):
    return "{" + value.replace("}", "}}") + "}"


def _configure_session(connection):
    """Apply this fixed session profile in one dispatch and consume every result."""
    statements = (
        "SET ANSI_NULLS ON",
        "SET ANSI_PADDING ON",
        "SET ANSI_WARNINGS ON",
        "SET ARITHABORT ON",
        "SET CONCAT_NULL_YIELDS_NULL ON",
        "SET QUOTED_IDENTIFIER ON",
        "SET NUMERIC_ROUNDABORT OFF",
        "SET XACT_ABORT OFF",
        "SET IMPLICIT_TRANSACTIONS OFF",
        "SET NOCOUNT OFF",
        "SET LOCK_TIMEOUT 5000",
        "SET CONTEXT_INFO 0x0000000000000000",
        "SET TRANSACTION ISOLATION LEVEL READ COMMITTED",
        "SET ROWCOUNT 0",
    )
    with owned_cursor(connection) as cursor:
        cursor.execute("; ".join(statements))
        while True:
            if cursor.description is not None:
                raise ConversationStorageError("SQL Server session setup returned unexpected rows.")
            if not cursor.nextset():
                break


@contextmanager
def writer_row_timeout(connection, *, wait_for_locks):
    """Let the server acknowledge its five-second lock timeout before ODBC cancels the query."""
    from branespace.data_layer.common.transactions.connections.leased_handles import LeaseConnection

    if not wait_for_locks:
        yield
        return
    lease = connection._lease if type(connection) is LeaseConnection else None
    if lease is not None:
        connection._require_live()
    native = connection if lease is None else lease.connection
    if type(native) is SQLServerConnection:
        native._require_borrower()
        transport = native._transport
    else:
        transport = native
    if type(transport) is not pyodbc.Connection or transport.timeout != _QUERY_TIMEOUT_SECONDS:
        yield
        return
    try:
        transport.timeout = _QUERY_TIMEOUT_SECONDS + 2
        yield
    finally:
        try:
            transport.timeout = _QUERY_TIMEOUT_SECONDS
        except BaseException:
            if lease is not None:
                lease.cleanup_failed()
            raise


def allow_migration_statements(connection):
    """Permit long statements on a dedicated migration handle; lock deadlines remain in force."""
    if connection._runtime_owned:
        raise ConversationStorageError(
            "Migration statements require a dedicated SQL Server connection."
        )
    connection._transport.timeout = 0


def _connection_identity(facts, destination, setup_role):
    identity = tuple(
        facts.get(key) for key in ("database_id", "user_id", "login_sid", "session_id")
    )
    if (
        any(type(identity[index]) is not int or identity[index] <= 0 for index in (0, 1, 3))
        or type(identity[2]) is not bytes
        or not identity[2]
    ):
        raise ConversationStorageError("SQL Server native connection identity is unavailable.")
    owner = facts["owns_database"]
    version, snapshots = facts.get("version"), facts.get("snapshots")
    if facts != {
        "version": version if setup_role else 17,
        "db": destination.database,
        "principal": "dbo" if owner == 1 else destination.user,
        "namespace": destination.namespace,
        "login": destination.user,
        "owns_database": owner,
        "snapshots": snapshots if setup_role else 1,
        "database_id": identity[0],
        "user_id": identity[1],
        "login_sid": identity[2],
        "session_id": identity[3],
    }:
        raise ConversationStorageError(
            "SQL Server requires its exact 2025 database and snapshot profile."
        )
    if setup_role:
        # Diagnose only a complete native row for the requested login and database.
        if (
            type(version) is not int
            or version <= 0
            or type(snapshots) is not int
            or snapshots not in range(4)
            or type(owner) is not int
            or owner not in (0, 1)
        ):
            raise ConversationStorageError("SQL Server setup facts are unavailable.")
        if version != 17:
            raise StorageSetupProbeFailure("sqlserver_version_unsupported")
        if snapshots != 1:
            raise StorageSetupProbeFailure("sqlserver_snapshot_isolation_required")
        if setup_role == "operator" and not owner:
            raise StorageSetupProbeFailure("operator_permissions_required")
        if setup_role == "runtime" and owner:
            raise StorageSetupProbeFailure("runtime_permissions_excessive")
    return identity


@contextmanager
def open_connection(
    destination,
    *,
    cleanup_receipt=None,
    namespace_required=True,
    maintenance=False,
    migration_statements=False,
    strict_cleanup=False,
    setup_role=None,
):
    if (
        type(namespace_required) is not bool
        or type(maintenance) is not bool
        or type(migration_statements) is not bool
        or type(strict_cleanup) is not bool
        or (
            setup_role is not None
            and (
                type(setup_role) is not str
                or setup_role not in ("operator", "runtime")
                or namespace_required
            )
        )
        or ((maintenance or migration_statements) and not namespace_required)
    ):
        raise ConversationStorageError("SQL Server maintenance namespace option is invalid.")
    # Maintenance must read the owned original substrate before applying its
    # exact pending migrations; candidate-only tables do not exist yet.
    required_tables = _LEGACY_SUBSTRATE_TABLES if maintenance else _SUBSTRATE_TABLES
    connection = native = None
    exposed = False
    primary = None
    if cleanup_receipt is not None:
        cleanup_receipt.confirmed = False
    try:
        password = destination.password()
        if type(password) is not str or not password or "\x00" in password:
            raise ConversationStorageError("SQL Server credential is unavailable.")
        fields = {
            "DRIVER": "ODBC Driver 18 for SQL Server",
            "SERVER": f"tcp:{destination.host},{destination.port}",
            "DATABASE": destination.database,
            "UID": destination.user,
            "PWD": password,
            "Encrypt": "no" if destination.local_tcp else "strict",
            "TrustServerCertificate": "no",
            "ConnectRetryCount": "0",
            "MARS_Connection": "no",
            "APP": "branespace-core-storage",
            "LongAsMax": "yes",
        }
        if destination.tls_server_name:
            fields["HostnameInCertificate"] = destination.tls_server_name
        # The operating environment owns its CA trust store. Strict encryption
        # retains normal chain, expiry and hostname validation; no trust bypass or
        # exact-leaf option silently disables those native checks.
        native = pyodbc.connect(
            ";".join(key + "=" + _value(value) for key, value in fields.items()),
            autocommit=True,
            timeout=5,
        )
        native.timeout = _QUERY_TIMEOUT_SECONDS
        version = native.getinfo(pyodbc.SQL_DRIVER_VER)
        if tuple(int(part) for part in version.split(".")[:2]) < (18, 1):
            raise ConversationStorageError(
                "SQL Server requires Microsoft ODBC Driver 18.1 or later."
            )
        connection = SQLServerConnection(native, destination)
        _configure_session(connection)
        facts = row(
            connection,
            "SELECT CONVERT(int,SERVERPROPERTY('ProductMajorVersion')) AS version,"
            "DB_NAME() AS db,USER_NAME() AS principal,SCHEMA_NAME() AS namespace,"
            "ORIGINAL_LOGIN() AS login,CASE WHEN SUSER_SID()=(SELECT owner_sid FROM "
            "sys.databases WHERE database_id=DB_ID()) THEN 1 ELSE 0 END AS owns_database,"
            "(SELECT snapshot_isolation_state FROM sys.databases WHERE database_id=DB_ID()) AS snapshots,"
            "DB_ID() AS database_id,USER_ID() AS user_id,SUSER_SID() AS login_sid,@@SPID AS session_id",
        )
        identity = _connection_identity(facts, destination, setup_role)
        connection._principal = facts["principal"]
        connection._native_identity = identity
        if namespace_required:
            present = {
                r["name"]
                for r in rows(connection, "SELECT name FROM sys.tables WHERE schema_id=SCHEMA_ID()")
            }
            if not present >= required_tables:
                raise ConversationStorageError("Selected SQL Server substrate is incomplete.")
        if migration_statements:
            allow_migration_statements(connection)
        exposed = True
        yield connection
    except pyodbc.Error, OSError:
        primary = ConversationStorageError("SQL Server storage is unavailable.")
        raise primary from None
    except BaseException as error:
        primary = error
        raise
    finally:
        if native is not None:
            try:
                native.close()
                if cleanup_receipt is not None:
                    cleanup_receipt.confirmed = True
            except BaseException as error:
                if strict_cleanup or setup_role is not None:
                    if not exposed:
                        from branespace.data_layer.common.transactions.connections import (
                            ConnectionOpenCleanupError,
                        )

                        raise ConnectionOpenCleanupError(
                            "SQL Server failed-open cleanup could not be confirmed."
                        ) from None
                    raise ConversationStorageError(
                        "SQL Server connection cleanup could not be confirmed."
                    ) from None
                if primary is not None:
                    primary.add_note("SQL Server connection cleanup could not be confirmed.")
                elif not isinstance(error, Exception):
                    raise
                else:
                    with suppress(BaseException):
                        logging.getLogger(__name__).warning(
                            "SQL Server connection cleanup could not be confirmed."
                        )
