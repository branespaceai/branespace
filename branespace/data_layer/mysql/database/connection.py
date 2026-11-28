"""Explicit, bounded MySQL 8.4/InnoDB connections with verified TLS."""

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
from pathlib import Path

import pymysql
from pymysql.constants import CLIENT

from branespace.data_layer.common.transactions.connections import ConnectionOpenCleanupError
from branespace.data_layer.common.transport.security import certificate_bytes
from branespace.data_layer.mysql.database.statements import execute, row, rows
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

INNODB_LOCK_WAIT_SECONDS = 5
_READ_TIMEOUT_SECONDS = 5
_WRITER_REPLY_MARGIN_SECONDS = 2

_RECORD_FIELD_TABLES = frozenset(
    {
        "plugin_record_field_layouts",
        "plugin_record_field_objects",
        "plugin_record_field_steps",
        "plugin_record_schema_preparations",
        "plugin_record_preparation_layouts",
    }
)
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
        "conversation_intake_heads",
        "operational_failures",
        "operational_failure_observations",
        "operational_failure_projection",
        "operational_failure_requests",
        "mysql_storage_changes",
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
        "relevance_projection_operation_journal",
        "relevance_projection_generations",
        "relevance_projection_retirements",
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
_VECTOR_VIEWS = frozenset(
    {
        "relevance_vector_members",
        "relevance_message_vectors",
        "relevance_record_vectors",
        "relevance_message_lexical_terms",
        "relevance_record_lexical_terms",
    }
)
_VECTOR_ARTIFACT_TABLES = frozenset(
    {
        "relevance_artifact_scopes",
        "relevance_artifact_generations",
        "relevance_base_inheritances",
        "relevance_vector_artifacts",
        "relevance_vector_payloads",
        "relevance_artifact_terms",
        "relevance_vector_memberships",
        "relevance_vector_changes",
        "relevance_vector_batch_completions",
    }
)
_SUBSTRATE_TABLES = (
    _LEGACY_SUBSTRATE_TABLES
    | _STRUCTURED_CONTENT_TABLES
    | _MESSAGE_VECTOR_TABLES
    | _VECTOR_ARTIFACT_TABLES
    | _MEMORY_CORPUS_TABLES
    | _RECORD_FIELD_TABLES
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
        "local_identity_fact_state",
        "scoped_grant_fact_state",
        "settings_fact_state",
        "scheduled_current_events",
        "conversation_turn_heads",
        "worker_wake_state",
        "event_type_heads",
        "turn_projection_changes",
        "input_projection_changes",
        "job_event_heads",
        "agent_relation_targets",
        "agent_job_invocations",
        "scoped_grant_invalid_state",
    }
)


_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_USER = re.compile(r"[a-z][a-z0-9_]{0,31}\Z")
SESSION_SQL_MODE = (
    "ANSI_QUOTES,PIPES_AS_CONCAT,NO_BACKSLASH_ESCAPES,STRICT_ALL_TABLES,ONLY_FULL_GROUP_BY,"
    "NO_ZERO_DATE,NO_ZERO_IN_DATE,ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION"
)


@dataclass(frozen=True, slots=True)
class MySQLDestination:
    host: str
    port: int
    database: str
    user: str
    password: Callable[[], str] = field(repr=False, compare=False)
    account_host: str = "%"
    tls_ca_certificate: str = ""
    tls_root_certificate: Path | None = None
    tls_root_sha256: str | None = None
    local_tcp: bool = False

    def __post_init__(self) -> None:
        if (
            type(self.host) is not str
            or not self.host
            or self.host != self.host.strip()
            or any(ord(c) < 33 for c in self.host)
            or type(self.port) is not int
            or not 1 <= self.port <= 65535
        ):
            raise ValueError("MySQL destination is invalid.")
        if (
            type(self.database) is not str
            or not _NAME.fullmatch(self.database)
            or self.database in ("mysql", "sys", "information_schema", "performance_schema")
            or type(self.user) is not str
            or not _USER.fullmatch(self.user)
            or self.user == "root"
        ):
            raise ValueError("MySQL requires a dedicated database and account.")
        if type(self.account_host) is not str or not re.fullmatch(
            r"[A-Za-z0-9_.:%/-]{1,255}", self.account_host
        ):
            raise ValueError("MySQL account host is invalid.")
        if type(self.local_tcp) is not bool or (
            self.local_tcp and self.host not in ("127.0.0.1", "::1")
        ):
            raise ValueError("Insecure MySQL is restricted to explicit loopback connections.")
        if self.tls_root_sha256 is not None and (
            self.tls_root_certificate is None
            or self.local_tcp
            or type(self.tls_root_sha256) is not str
            or not re.fullmatch(r"[0-9a-f]{64}", self.tls_root_sha256)
        ):
            raise ValueError("MySQL TLS trust is inconsistent.")


def _tls_context(destination: MySQLDestination) -> ssl.SSLContext | None:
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
            if (
                destination.tls_root_sha256 is not None
                and hashlib.sha256(content).hexdigest() != destination.tls_root_sha256
            ):
                raise ValueError
            context.load_verify_locations(cadata=content.decode("ascii"))
        except OSError, UnicodeError, ValueError:
            raise ConversationStorageError(
                "MySQL TLS trust is unavailable or differs from its binding."
            ) from None
        finally:
            if descriptor is not None:
                os.close(descriptor)
    return context


@dataclass(slots=True)
class MySQLCleanupReceipt:
    confirmed: bool = False


@dataclass(frozen=True, slots=True, repr=False)
class MySQLRuntimeBinding:
    """Fresh private custody inputs, compared only inside the resource owner."""

    password: str
    trust: tuple
    context: ssl.SSLContext | None = field(compare=False)


def resolve_runtime_binding(destination):
    context = _tls_context(destination)
    password = destination.password()
    if type(password) is not str or not password or "\x00" in password:
        raise ConversationStorageError("MySQL credential is unavailable.")
    trust = (
        ()
        if context is None
        else (
            context.verify_mode,
            context.verify_flags,
            context.check_hostname,
            context.minimum_version,
            context.maximum_version,
            tuple(sorted(context.get_ca_certs(binary_form=True))),
        )
    )
    return MySQLRuntimeBinding(password, trust, context)


def allow_migration_statements(connection):
    """Permit long statements on a dedicated migration handle; lock deadlines remain in force."""
    # PyMySQL reapplies this value to its socket on every response read.
    connection._read_timeout = None
    execute(connection, "SET SESSION max_execution_time = 0")


@contextmanager
def writer_row_timeout(connection, *, wait_for_locks):
    """Receive the server's row-lock refusal before PyMySQL closes the socket."""
    from branespace.data_layer.common.transactions.connections.leased_handles import LeaseConnection

    if type(connection) is LeaseConnection:
        connection._require_live()
        native = connection._lease.connection
    else:
        native = connection
    if (
        not wait_for_locks
        or type(native) is not pymysql.Connection
        or native._read_timeout != _READ_TIMEOUT_SECONDS
    ):
        yield
        return
    # PyMySQL applies its read deadline per packet. Only the waiting lock
    # statement needs room for the server's deadline check and reply.
    previous = native._read_timeout
    native._read_timeout = max(previous, INNODB_LOCK_WAIT_SECONDS + _WRITER_REPLY_MARGIN_SECONDS)
    try:
        yield
    finally:
        native._read_timeout = previous


@contextmanager
def open_connection(
    destination: MySQLDestination,
    *,
    cleanup_receipt: MySQLCleanupReceipt | None = None,
    namespace_required: bool = True,
    maintenance: bool = False,
    migration_statements: bool = False,
    select_database: bool = True,
    runtime_binding: MySQLRuntimeBinding | None = None,
    strict_cleanup: bool = False,
) -> Iterator[pymysql.Connection]:
    if (
        type(namespace_required) is not bool
        or type(maintenance) is not bool
        or type(migration_statements) is not bool
        or ((maintenance or migration_statements) and not namespace_required)
        or (migration_statements and runtime_binding is not None)
    ):
        raise ConversationStorageError("MySQL maintenance namespace option is invalid.")
    # Maintenance must read the owned original substrate before applying its
    # exact pending migrations; candidate-only tables do not exist yet.
    required_tables = _LEGACY_SUBSTRATE_TABLES if maintenance else _SUBSTRATE_TABLES
    if type(select_database) is not bool or (not select_database and namespace_required):
        raise ConversationStorageError(
            "Unselected MySQL sessions are restricted to credential probing."
        )
    connection = None
    yielded = False
    primary = None
    if cleanup_receipt is not None:
        cleanup_receipt.confirmed = False
    try:
        binding = runtime_binding or resolve_runtime_binding(destination)
        context, password = binding.context, binding.password
        connection = pymysql.connect(
            host=destination.host,
            port=destination.port,
            database=destination.database if select_database else None,
            user=destination.user,
            password=password,
            charset="utf8mb4",
            collation="utf8mb4_0900_bin",
            autocommit=True,
            local_infile=False,
            client_flag=CLIENT.FOUND_ROWS,
            connect_timeout=5,
            read_timeout=_READ_TIMEOUT_SECONDS,
            write_timeout=5,
            ssl=context,
            ssl_disabled=destination.local_tcp,
            sql_mode=SESSION_SQL_MODE,
        )
        # FOUND_ROWS makes UPDATE counts describe matched rows, including exact
        # idempotent readback. INSERT/upsert callers must not equate it to changed rows.
        execute(connection, "SET SESSION time_zone = '+00:00'")
        execute(connection, "SET SESSION transaction_isolation = 'REPEATABLE-READ'")
        execute(connection, f"SET SESSION innodb_lock_wait_timeout = {INNODB_LOCK_WAIT_SECONDS}")
        execute(connection, "SET SESSION lock_wait_timeout = 5")
        execute(connection, "SET SESSION max_execution_time = 5000")
        facts = row(
            connection,
            (
                "SELECT VERSION() AS version, DATABASE() AS db, CURRENT_USER() AS principal, "
                "@@default_storage_engine AS engine"
            ),
        )
        if (
            not facts["version"].startswith("8.4.")
            or "mariadb" in facts["version"].lower()
            or facts["db"] != (destination.database if select_database else None)
            or facts["engine"].lower() != "innodb"
            or facts["principal"] != destination.user + "@" + destination.account_host
        ):
            raise ConversationStorageError("MySQL requires the selected 8.4 InnoDB database.")
        if context is not None:
            cipher = row(connection, "SHOW SESSION STATUS LIKE 'Ssl_cipher'")
            if cipher is None or not cipher["Value"]:
                raise ConversationStorageError("MySQL TLS was not established.")
        execute(connection, "SET @branespace_mutation_count = 0")
        if namespace_required:
            present = {
                r["name"]
                for r in rows(
                    connection,
                    (
                        "SELECT TABLE_NAME AS name FROM information_schema.TABLES WHERE "
                        "TABLE_SCHEMA=DATABASE() AND TABLE_TYPE='BASE TABLE' AND "
                        "ENGINE='InnoDB'"
                    ),
                )
            }
            if not present >= required_tables:
                raise ConversationStorageError("Selected MySQL substrate is incomplete.")
        if migration_statements:
            allow_migration_statements(connection)
        yielded = True
        yield connection
    except pymysql.Error:
        primary = ConversationStorageError("MySQL storage is unavailable.")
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
                if strict_cleanup:
                    if not yielded:
                        raise ConnectionOpenCleanupError(
                            "MySQL failed-open cleanup could not be confirmed."
                        ) from None
                    raise ConversationStorageError(
                        "MySQL connection cleanup could not be confirmed."
                    ) from None
                if primary is not None:
                    primary.add_note("MySQL connection cleanup could not be confirmed.")
                else:
                    if not isinstance(error, Exception):
                        raise
                    with suppress(BaseException):
                        logging.getLogger(__name__).warning(
                            "MySQL connection cleanup could not be confirmed."
                        )
