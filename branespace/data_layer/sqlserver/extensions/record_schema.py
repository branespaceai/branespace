"""Inert SQL Server record DDL compiled from admitted field declarations."""

import re
from dataclasses import dataclass, replace

from branespace.data_layer.common.domain_record_fields.layout import RecordLayoutUnsupported
from branespace.data_layer.common.domain_record_fields.preparation import build_schema_plan
from branespace.kernel.domain.capabilities.contract_primitives import (
    SIGNED_64_MAX,
    SIGNED_64_MIN,
    UNPADDED_WHITESPACE,
)

_COLLATION = "Latin1_General_100_BIN2_UTF8"
_LENGTH_COLLATION = "Latin1_General_100_CI_AS_SC"
GUARD_REVISION = "substrate/0031_record_guard_atomicity"

GUARD_REVISION_FUNCTIONS = frozenset(
    {
        "core_json_number",
        "core_json_equal",
        "core_json_type",
        "core_json_scalar",
        "core_json_fragment",
        "core_scoped_grant_coordinate",
    }
)

# Exact physical roster immediately before and after revision 0031. Later
# migrations may replace tables; they cannot change this historical preflight.
GUARD_REVISION_TABLES = frozenset(
    (
        "agent_run_function_tool_preset_bindings",
        "agent_run_model_only_composition_preset_default",
        "agent_run_model_only_composition_presets",
        "agent_run_sequential_composition_preset_default",
        "agent_run_sequential_composition_presets",
        "agent_run_sequential_computer_operation_approvals",
        "agent_run_sequential_computer_operations",
        "agent_run_sequential_delegations",
        "agent_run_sequential_move_prefixes",
        "agent_run_sequential_supervised_challenges",
        "agent_tool_operation_approvals",
        "agent_tool_remote_sources",
        "branes",
        "captured_artifact_versions",
        "captured_file_objects",
        "captured_model_profile_revisions",
        "captured_routing_profile_revisions",
        "captured_sequential_profile_revisions",
        "captured_tool_binding_references",
        "command_idempotency",
        "computer_execution_operations",
        "computer_execution_physical_resource_reservations",
        "computer_supervised_authorities",
        "computer_supervised_challenges",
        "connection_defaults",
        "connections",
        "conversation_agent_session_content_deletions",
        "conversation_agent_sessions",
        "conversation_agent_turn_attachments",
        "conversation_agent_turns",
        "conversation_input_controls",
        "conversation_pending_inputs",
        "conversation_relevance_changes",
        "conversation_relevance_messages",
        "conversation_relevance_state",
        "conversation_routing_attempts",
        "core_history_deletion_exclusions",
        "core_initialization_intent",
        "core_schema_migrations",
        "core_schema_current",
        "core_storage_history_receipts",
        "core_storage_identity",
        "core_write_serialization",
        "enrolled_node_credentials",
        "enrolled_nodes",
        "events",
        "external_authorization_registration_selection_slots",
        "external_authorization_registration_slots",
        "feedback_assessments",
        "feedback_command_receipts",
        "jobs",
        "local_identity_bindings",
        "local_identity_fact_state",
        "local_managed_contexts",
        "local_node_bindings",
        "local_shell_browser_bindings",
        "managed_identity_bindings",
        "managed_input_attachments",
        "managed_input_commands",
        "managed_input_text_blocks",
        "managed_memberships",
        "managed_migration_steps",
        "managed_namespace_history",
        "managed_pending_input_origins",
        "memory_corpus_active",
        "memory_corpus_forget_actions",
        "memory_corpus_generations",
        "memory_corpus_items",
        "memory_corpus_observations",
        "memory_corpus_rebuilds",
        "memory_corpus_retentions",
        "memory_corpus_revisions",
        "memory_corpus_scopes",
        "memory_corpus_tombstones",
        "memory_corpus_vectors",
        "memory_corpus_write_fences",
        "memory_revectorization_job_authorizations",
        "model_embedding_target_preset_default",
        "model_embedding_target_presets",
        "moves",
        "native_stat_metrics",
        "native_stat_observations",
        "native_stat_values",
        "notification_attention",
        "notification_projection",
        "notifications",
        "oauth_ceremony_approvals",
        "oauth_ceremony_custody",
        "oauth_ceremony_disconnects",
        "oauth_ceremony_effects",
        "oauth_ceremony_heads",
        "oauth_ceremony_operations",
        "oauth_ceremony_projection_state",
        "oauth_ceremony_quarantines",
        "oauth_ceremony_validations",
        "oauth_recipient_rejections",
        "oauth_resource_use_bindings",
        "oauth_resource_use_current",
        "oauth_resource_use_global",
        "oauth_resource_use_projection_state",
        "operational_failure_observations",
        "operational_failure_projection",
        "operational_failure_requests",
        "operational_failures",
        "origin_attempt_custody",
        "permission_grants",
        "personal_command_attachments",
        "personal_command_kinds",
        "personal_command_response_operators",
        "personal_command_run_defaults",
        "personal_command_text_blocks",
        "personal_execution_controls",
        "personal_execution_read_arguments",
        "personal_execution_read_bindings",
        "personal_execution_read_requests",
        "personal_execution_response_operators",
        "personal_ordinary_commands",
        "personal_router_commands",
        "personal_steering_commands",
        "personal_tool_commands",
        "plugin_domain_record_corpus_events",
        "plugin_domain_record_corpus_revision",
        "plugin_domain_record_current",
        "plugin_lifecycle",
        "plugin_record_field_layouts",
        "plugin_record_field_objects",
        "plugin_record_preparation_layouts",
        "plugin_record_schema_preparations",
        "plugin_registry_source_trusted_keys",
        "plugin_registry_sources",
        "prior_attempt_authorities",
        "private_conversation_deletions",
        "relation_participants",
        "relations",
        "relevance_host_projection_abandonments",
        "relevance_host_projection_coordination",
        "relevance_message_lexical_terms",
        "relevance_message_vectors",
        "relevance_projection_generations",
        "relevance_projection_operation_journal",
        "relevance_projection_retirements",
        "relevance_query_operations",
        "relevance_record_lexical_terms",
        "relevance_record_vectors",
        "relevance_vector_facets",
        "relevance_vector_generation_facets",
        "relevance_vector_generations",
        "relevance_vector_message_versions",
        "relevance_vector_record_versions",
        "relevance_vector_spaces",
        "resource_ownerships",
        "routing_profile_candidates",
        "routing_profile_fallbacks",
        "routing_profile_global",
        "routing_profile_heads",
        "routing_profile_projection_state",
        "routing_profiles",
        "runs",
        "scheduled_conversation_refs",
        "scheduled_definition_metadata",
        "scheduled_occurrences",
        "scheduled_task_definitions",
        "scheduled_tasks",
        "scheduled_turn_refs",
        "scoped_grant_fact_state",
        "scoped_grant_invalid_state",
        "scoped_permission_grants",
        "settings",
        "settings_fact_state",
        "sqlserver_storage_changes",
        "structured_content_objects",
        "structured_content_references",
    )
)
_GUARD_HEADER = " AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON; "
_LEGACY_GUARD_HEADER = " AS BEGIN SET XACT_ABORT OFF; SET NOCOUNT ON; "


def identifier(value):
    if type(value) is not str or re.fullmatch(r"[a-z][a-z0-9_]{0,127}", value) is None:
        raise RecordLayoutUnsupported("Invalid generated SQL Server record identifier.")
    return "[" + value + "]"


def qualified(value):
    return "[__core__]." + identifier(value)


def literal(value):
    # Encoding also keeps declaration text out of SQL syntax. Binary comparisons
    # below deliberately retain trailing spaces, NULs and exact Unicode values.
    return "CONVERT(nvarchar(max),0x" + value.encode("utf-16le").hex() + ")"


def unicode_length_sql(value):
    # BIN2 counts UTF-16 units even with its UTF8 suffix on nvarchar. SC counts
    # supplementary characters once; the sentinel preserves trailing spaces.
    return f"(LEN(({value} COLLATE {_LENGTH_COLLATION})+N'#')-1)"


@dataclass(frozen=True, slots=True)
class NativeRecordObject:
    name: str
    kind: str
    sql: str
    table: str
    columns: tuple = ()
    constraints: tuple = ()


class _Table:
    def __init__(self, name):
        self.name = name
        self.parts, self.columns, self.constraints = [], [], []

    def column(self, name, native, *, required=False):
        self.parts.append(identifier(name) + " " + native + (" NOT NULL" if required else " NULL"))
        self.columns.append((name, native, required))

    def constraint(self, kind, columns=(), *, target=None, target_columns=(), check=None):
        name = self.name + "_c" + str(len(self.constraints))
        keys = "(" + ",".join(map(identifier, columns)) + ")"
        if kind in {"P", "U"}:
            clause = ("PRIMARY KEY" if kind == "P" else "UNIQUE") + " NONCLUSTERED " + keys
        elif kind == "R":
            clause = (
                "FOREIGN KEY "
                + keys
                + " REFERENCES "
                + qualified(target)
                + "("
                + ",".join(map(identifier, target_columns))
                + ")"
            )
        else:
            assert kind == "C"
            # Native CHECK ordinarily accepts UNKNOWN. Every declared field
            # must satisfy its complete presence/value rule, including NULLs.
            clause = "CHECK (CASE WHEN (" + check + ") THEN 1 ELSE 0 END=1)"
        self.parts.append("CONSTRAINT " + identifier(name) + " " + clause)
        self.constraints.append((name, kind, tuple(columns), target, tuple(target_columns), check))

    def finish(self):
        return NativeRecordObject(
            self.name,
            "table",
            "CREATE TABLE " + qualified(self.name) + " (" + ",".join(self.parts) + ")",
            self.name,
            tuple(self.columns),
            tuple(self.constraints),
        )


def _text(size="max"):
    return f"NVARCHAR({size}) COLLATE {_COLLATION}"


def _binary(value):
    return "CONVERT(varbinary(max)," + value + ")"


def _exact_text(value, other):
    # A byte comparison alone must not equate a shorter value with zero padding.
    return (
        "(DATALENGTH("
        + value
        + ")=DATALENGTH("
        + other
        + ") AND "
        + _binary(value)
        + "="
        + _binary(other)
        + ")"
    )


def _scalar(table, field, *, reference):
    schema, value = field.schema, identifier(field.column)
    kind = schema["type"]
    native = (
        _text(512 if reference else "max")
        if kind == "string"
        else ("BIGINT" if kind == "integer" else "TINYINT")
    )
    table.column(field.column, native)
    if kind == "string":
        maximum = schema.get("maxLength")
        if maximum is None:
            maximum = max(map(len, schema.get("enum", (schema.get("const", ""),))))
        valid = (
            f"{value} IS NOT NULL AND {unicode_length_sql(value)} "
            f"BETWEEN {schema.get('minLength', 0)} AND {maximum}"
        )
        if "enum" in schema:
            valid += (
                " AND (" + " OR ".join(_exact_text(value, literal(v)) for v in schema["enum"]) + ")"
            )
        if "const" in schema:
            valid += " AND " + _exact_text(value, literal(schema["const"]))
        if schema.get("unpadded"):
            whitespace = ",".join(_binary(literal(char)) for char in UNPADDED_WHITESPACE)
            for edge in ("LEFT", "RIGHT"):
                valid += " AND " + _binary(f"{edge}({value} COLLATE {_LENGTH_COLLATION},1)")
                valid += " NOT IN (" + whitespace + ")"
    elif kind == "null":
        valid = value + " IS NULL"
    else:
        valid = (
            value
            + " IS NOT NULL AND "
            + (
                f"{value} BETWEEN {schema.get('minimum', SIGNED_64_MIN)} AND {schema.get('maximum', SIGNED_64_MAX)}"
                if kind == "integer"
                else f"{value} IN (0,1)"
            )
        )
        if "const" in schema:
            valid += f" AND {value}={int(schema['const'])}"
    if field.presence_column:
        present = identifier(field.presence_column)
        valid = f"({present}=0 AND {value} IS NULL) OR ({present}=1 AND ({valid}))"
    table.constraint("C", check=valid)


def _deny_rows(predicate, message):
    return (
        "IF EXISTS (SELECT 1 FROM inserted n WHERE CASE WHEN ("
        + predicate
        + ") THEN 1 ELSE 0 END=0) THROW 50071,'"
        + message
        + "',1; "
    )


def _guard(table, checks):
    name = table + "_g"
    body = (
        _GUARD_HEADER
        + "IF EXISTS (SELECT 1 FROM deleted) THROW 50071,'Native record versions are immutable',1; "
        "IF NOT EXISTS (SELECT 1 FROM inserted) RETURN; "
        + checks
        + "UPDATE [__core__].[sqlserver_storage_changes] SET revision=revision+1 WHERE singleton=1; "
        "IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; "
        "DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; "
        "DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END"
    )
    return NativeRecordObject(
        name,
        "trigger",
        "CREATE TRIGGER "
        + qualified(name)
        + " ON "
        + qualified(table)
        + " AFTER INSERT,UPDATE,DELETE"
        + body,
        table,
    )


def record_schema_objects(layout, *, declarations):
    by_type = {item.declaration.record_type_id: item for item in declarations}
    if layout not in declarations or any(
        item.plugin_id != layout.plugin_id for item in declarations
    ):
        raise RecordLayoutUnsupported("Native record declaration set is invalid.")
    identity = layout.root.name + "_id"
    stable = _Table(identity)
    stable.column("record_id", _text(512), required=True)
    stable.constraint("P", ("record_id",))
    stable.constraint(
        "R", ("record_id",), target="resource_ownerships", target_columns=("resource_id",)
    )
    stable_guard = _deny_rows(
        "EXISTS (SELECT 1 FROM [__core__].[branes] b WHERE b.id=n.record_id AND "
        + _exact_text("b.brane_type", literal(layout.declaration.stable_brane_type))
        + ")",
        "Native record type differs",
    )
    objects = [stable.finish(), _guard(identity, stable_guard)]
    tables = {table.name: table for table in layout.tables}
    for table in layout.tables:
        built, checks = _Table(table.name), ""
        for key in table.keys:
            built.column(key, _text(512) if key == "version_id" else "BIGINT", required=True)
            if key != "version_id":
                built.constraint("C", check=identifier(key) + ">=0")
        built.constraint("P", table.keys)
        if table is layout.root:
            for col, native in (
                ("record_id", _text(512)),
                ("revision", "BIGINT"),
                ("content_object_id", _text(64)),
                ("lifecycle_event_id", _text(512)),
            ):
                built.column(col, native, required=True)
            built.constraint("C", check="revision>0")
            built.constraint("U", ("record_id", "revision"))
            built.constraint("R", ("record_id",), target=identity, target_columns=("record_id",))
            built.constraint("R", ("version_id",), target="branes", target_columns=("id",))
            built.constraint(
                "R",
                ("version_id", "content_object_id"),
                target="structured_content_references",
                target_columns=("brane_id", "object_id"),
            )
            built.constraint("R", ("lifecycle_event_id",), target="events", target_columns=("id",))
            checks += _deny_rows(
                "EXISTS (SELECT 1 FROM [__core__].[branes] b WHERE b.id=n.version_id AND "
                + _exact_text("b.brane_type", literal(layout.declaration.version_brane_type))
                + ")",
                "Native record version type differs",
            )
        else:
            parent = tables[table.parent]
            built.constraint("R", parent.keys, target=parent.name, target_columns=parent.keys)
            extra = None
            if parent.kind == "array":
                extra = f"n.{identifier(table.keys[-1])}<p.item_count"
            else:
                field = next(field for field in parent.fields if field.child is table)
                if field.presence_column:
                    extra = f"p.{identifier(field.presence_column)}=1"
            if extra:
                match = " AND ".join(
                    f"p.{identifier(key)}=n.{identifier(key)}" for key in parent.keys
                )
                checks += _deny_rows(
                    f"EXISTS (SELECT 1 FROM {qualified(parent.name)} p WHERE {match} AND {extra})",
                    "Native record child membership differs",
                )
        for ref in layout.references:
            if ref.table != table.name:
                continue
            target = by_type[ref.target_record_type_id].root.name
            columns_to_target, target_columns = (ref.column,), ("record_id",)
            if ref.revision_column is None:
                target += "_id"
            else:
                columns_to_target += (ref.revision_column,)
                target_columns += ("revision",)
            built.constraint("R", columns_to_target, target=target, target_columns=target_columns)
            owner_record = (
                "n.record_id"
                if table is layout.root
                else f"(SELECT record_id FROM {qualified(layout.root.name)} WHERE version_id=n.version_id)"
            )
            value = "n." + identifier(ref.column)
            checks += _deny_rows(
                f"{value} IS NULL OR EXISTS (SELECT 1 FROM [__core__].[resource_ownerships] source "
                "JOIN [__core__].[resource_ownerships] target ON target.principal_id=source.principal_id "
                "AND target.private_space_id=source.private_space_id "
                f"WHERE source.resource_id={owner_record} AND target.resource_id={value})",
                "Native record private reference differs",
            )
        if table.kind == "array":
            built.column("item_count", "BIGINT", required=True)
            built.constraint(
                "C",
                check=f"item_count BETWEEN {table.schema.get('minItems', 0)} AND {table.schema['maxItems']}",
            )
        else:
            for field in table.fields:
                if field.presence_column:
                    built.column(field.presence_column, "TINYINT", required=True)
                    built.constraint("C", check=identifier(field.presence_column) + " IN (0,1)")
                if field.child is None:
                    reference = any(
                        ref.table == table.name and ref.column == field.column
                        for ref in layout.references
                    )
                    _scalar(built, field, reference=reference)
        objects.extend((built.finish(), _guard(table.name, checks)))
    return tuple(objects)


def schema_plan(request):
    return build_schema_plan(request, record_schema_objects)


def historical_guard_objects(objects):
    """Original compiler facts remain immutable after physical guard revision 1.

    These objects are receipt identities only. Maintenance never executes their
    predecessor SQL; existing settled tables retain their rows and names.
    """
    return tuple(
        replace(obj, sql=obj.sql.replace(_GUARD_HEADER, _LEGACY_GUARD_HEADER, 1))
        if obj.kind == "trigger"
        else obj
        for obj in objects
    )


def historical_guard_definition(program):
    """Recognize exactly the current generated guard, never arbitrary SQL edits."""
    from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable

    definition = program["definition"]
    prefix = (
        "CREATE TRIGGER "
        + qualified(program["name"])
        + " ON "
        + qualified(program["table_name"])
        + " AFTER INSERT,UPDATE,DELETE"
        + _GUARD_HEADER
    )
    if (
        type(definition) is not str
        or not definition.startswith(prefix)
        or definition.count(_GUARD_HEADER) != 1
        or _LEGACY_GUARD_HEADER in definition
    ):
        raise RecordSchemaUnavailable("Native record guard revision is unavailable.")
    return definition.replace(_GUARD_HEADER, _LEGACY_GUARD_HEADER, 1)
