"""Operator-owned lifecycle journal, separate from application schema history."""

import hashlib
import sqlite3

SCHEMA = """
CREATE TABLE managed_namespace_history (
    revision INTEGER PRIMARY KEY,
    store_id TEXT NOT NULL,
    history_id TEXT NOT NULL,
    generation INTEGER NOT NULL CHECK (generation >= 0),
    phase TEXT NOT NULL CHECK (phase IN ('ready','draining','migrating','recovery')),
    schema_checksum TEXT NOT NULL
);
CREATE TABLE managed_migration_steps (
    revision INTEGER PRIMARY KEY,
    step_id TEXT NOT NULL,
    checksum TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('started','applied'))
);
CREATE TRIGGER managed_history_no_update BEFORE UPDATE ON managed_namespace_history
BEGIN SELECT RAISE(ABORT, 'managed history is append-only'); END;
CREATE TRIGGER managed_history_no_delete BEFORE DELETE ON managed_namespace_history
BEGIN SELECT RAISE(ABORT, 'managed history is append-only'); END;
CREATE TRIGGER managed_steps_no_update BEFORE UPDATE ON managed_migration_steps
BEGIN SELECT RAISE(ABORT, 'managed steps are append-only'); END;
CREATE TRIGGER managed_steps_no_delete BEFORE DELETE ON managed_migration_steps
BEGIN SELECT RAISE(ABORT, 'managed steps are append-only'); END;
"""
SCHEMA_CHECKSUM = hashlib.sha256(SCHEMA.encode()).hexdigest()

_DDL = frozenset(
    getattr(sqlite3, name)
    for name in (
        "SQLITE_CREATE_INDEX",
        "SQLITE_CREATE_TABLE",
        "SQLITE_CREATE_TEMP_INDEX",
        "SQLITE_CREATE_TEMP_TABLE",
        "SQLITE_CREATE_TEMP_TRIGGER",
        "SQLITE_CREATE_TEMP_VIEW",
        "SQLITE_CREATE_TRIGGER",
        "SQLITE_CREATE_VIEW",
        "SQLITE_DROP_INDEX",
        "SQLITE_DROP_TABLE",
        "SQLITE_DROP_TEMP_INDEX",
        "SQLITE_DROP_TEMP_TABLE",
        "SQLITE_DROP_TEMP_TRIGGER",
        "SQLITE_DROP_TEMP_VIEW",
        "SQLITE_DROP_TRIGGER",
        "SQLITE_DROP_VIEW",
        "SQLITE_ALTER_TABLE",
        "SQLITE_REINDEX",
        "SQLITE_ANALYZE",
        "SQLITE_CREATE_VTABLE",
        "SQLITE_DROP_VTABLE",
        "SQLITE_ATTACH",
        "SQLITE_DETACH",
    )
)


_FACT_WRITERS = {
    "local_identity_fact_state": frozenset(
        f"identity_fact_{source}_{operation}"
        for source in ("binding", "brane", "relation", "participant")
        for operation in ("insert", "update", "delete")
    )
    | {"identity_fact_event_insert"},
    "scoped_grant_fact_state": frozenset(
        {
            "scoped_grant_fact_insert",
            "scoped_grant_fact_update",
            "scoped_grant_fact_delete",
            "scoped_grant_fact_event_insert",
        }
    ),
    "scoped_grant_invalid_state": frozenset({"scoped_grant_fact_invalid_insert"}),
    "notification_projection_state": frozenset(
        {
            "notification_state_notice_insert",
            "notification_state_notice_delete",
            "notification_state_attention_insert",
            "notification_state_attention_update",
            "notification_state_attention_delete",
        }
    ),
    "settings_fact_state": frozenset(
        {
            "settings_fact_insert",
            "settings_fact_update",
            "settings_fact_delete",
        }
    ),
}


def runtime_authorizer(action, first, second, database, source):
    """Trusted same-user connection restriction, not an OS security boundary."""
    if first in {"event_type_heads", "job_event_heads"} and action in (
        sqlite3.SQLITE_INSERT,
        sqlite3.SQLITE_UPDATE,
        sqlite3.SQLITE_DELETE,
    ):
        writers = (
            {"corpus_event_insert"}
            if first == "event_type_heads"
            else {
                "corpus_event_insert",
                "corpus_job_insert",
                "corpus_job_update",
                "corpus_job_delete",
            }
        )
        return (
            sqlite3.SQLITE_OK if database == "main" and source in writers else sqlite3.SQLITE_DENY
        )
    if first == "agent_job_invocations" and action in (
        sqlite3.SQLITE_INSERT,
        sqlite3.SQLITE_UPDATE,
        sqlite3.SQLITE_DELETE,
    ):
        writers = {
            "agent_job_invocation_insert",
            "agent_job_invocation_update",
            "agent_job_invocation_delete",
        }
        return (
            sqlite3.SQLITE_OK
            if database == "main" and source in writers and action != sqlite3.SQLITE_UPDATE
            else sqlite3.SQLITE_DENY
        )
    if first == "agent_relation_targets" and action in (
        sqlite3.SQLITE_INSERT,
        sqlite3.SQLITE_UPDATE,
        sqlite3.SQLITE_DELETE,
    ):
        return (
            sqlite3.SQLITE_OK
            if database == "main"
            and source == "agent_relation_target_insert"
            and action == sqlite3.SQLITE_INSERT
            else sqlite3.SQLITE_DENY
        )
    if first == "context_summary_candidates" and action in (
        sqlite3.SQLITE_INSERT,
        sqlite3.SQLITE_UPDATE,
        sqlite3.SQLITE_DELETE,
    ):
        return (
            sqlite3.SQLITE_OK
            if database == "main"
            and source == "context_summary_candidate_insert"
            and action == sqlite3.SQLITE_INSERT
            else sqlite3.SQLITE_DENY
        )
    if first == "worker_wake_state" and action in (
        sqlite3.SQLITE_INSERT,
        sqlite3.SQLITE_UPDATE,
        sqlite3.SQLITE_DELETE,
    ):
        writers = {
            "worker_wake_event_insert",
            "turn_projection_changed_i",
            "turn_projection_changed_u",
            "turn_projection_changed_d",
            "input_projection_changed_i",
            "input_projection_changed_u",
            "input_projection_changed_d",
        }
        return (
            sqlite3.SQLITE_OK
            if database == "main" and source in writers and action == sqlite3.SQLITE_UPDATE
            else sqlite3.SQLITE_DENY
        )
    if first in {"turn_projection_changes", "input_projection_changes"} and action in (
        sqlite3.SQLITE_INSERT,
        sqlite3.SQLITE_UPDATE,
        sqlite3.SQLITE_DELETE,
    ):
        prefix = first.removesuffix("changes") + "changed_"
        return (
            sqlite3.SQLITE_OK
            if database == "main"
            and source in {prefix + operation for operation in ("i", "u", "d")}
            and action in (sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE)
            else sqlite3.SQLITE_DENY
        )
    if first == "conversation_turn_heads" and action in (
        sqlite3.SQLITE_INSERT,
        sqlite3.SQLITE_UPDATE,
        sqlite3.SQLITE_DELETE,
    ):
        return (
            sqlite3.SQLITE_OK
            if database == "main"
            and source == "turn_head_event_insert"
            and action in (sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE)
            else sqlite3.SQLITE_DENY
        )
    if first == "core_storage_changes" and action in (
        sqlite3.SQLITE_INSERT,
        sqlite3.SQLITE_UPDATE,
        sqlite3.SQLITE_DELETE,
    ):
        from branespace.data_layer.sqlite.transactions.change_tracking import authorized_trigger

        return (
            sqlite3.SQLITE_OK
            if action == sqlite3.SQLITE_UPDATE
            and second == "revision"
            and database == "main"
            and authorized_trigger(source)
            else sqlite3.SQLITE_DENY
        )
    if first == "conversation_intake_heads" and action in (
        sqlite3.SQLITE_INSERT,
        sqlite3.SQLITE_UPDATE,
        sqlite3.SQLITE_DELETE,
    ):
        return (
            sqlite3.SQLITE_OK
            if database == "main"
            and source
            in {
                "intake_routing_event_insert",
                "intake_pending_event_insert",
                "intake_occurrence_event_insert",
            }
            and action in (sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE)
            else sqlite3.SQLITE_DENY
        )
    if first == "scheduled_current_events" and action in (
        sqlite3.SQLITE_INSERT,
        sqlite3.SQLITE_UPDATE,
        sqlite3.SQLITE_DELETE,
    ):
        return (
            sqlite3.SQLITE_OK
            if database == "main"
            and source
            in {"scheduled_current_schedule_insert", "scheduled_current_occurrence_insert"}
            and action in (sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE)
            else sqlite3.SQLITE_DENY
        )
    if first in _FACT_WRITERS and action in (
        sqlite3.SQLITE_INSERT,
        sqlite3.SQLITE_UPDATE,
        sqlite3.SQLITE_DELETE,
    ):
        return (
            sqlite3.SQLITE_OK
            if database == "main"
            and source in _FACT_WRITERS[first]
            and (
                action == sqlite3.SQLITE_UPDATE
                or first in {"scoped_grant_fact_state", "settings_fact_state"}
                and action == sqlite3.SQLITE_INSERT
            )
            else sqlite3.SQLITE_DENY
        )
    if first == "conversation_relevance_state" and action in (
        sqlite3.SQLITE_INSERT,
        sqlite3.SQLITE_UPDATE,
        sqlite3.SQLITE_DELETE,
    ):
        return (
            sqlite3.SQLITE_OK
            if action == sqlite3.SQLITE_UPDATE
            and source
            in {
                "message_source_state_insert",
                "message_source_state_update",
                "message_source_state_delete",
            }
            and database == "main"
            else sqlite3.SQLITE_DENY
        )
    if action in _DDL:
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_PRAGMA and not (
        first in ("busy_timeout", "database_list")
        or (first in ("schema_version", "data_version") and second is None)
    ):
        return sqlite3.SQLITE_DENY
    if action in (
        sqlite3.SQLITE_INSERT,
        sqlite3.SQLITE_UPDATE,
        sqlite3.SQLITE_DELETE,
    ) and first in (
        "managed_namespace_history",
        "managed_migration_steps",
        "kernel_migrations",
        "oauth_ceremony_projection_state",
        "oauth_resource_use_projection_state",
        "routing_profile_projection_state",
        "core_schema_current",
    ):
        return sqlite3.SQLITE_DENY
    if first in {"oauth_resource_use_global", "routing_profile_global"} and action in (
        sqlite3.SQLITE_INSERT,
        sqlite3.SQLITE_DELETE,
    ):
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK
