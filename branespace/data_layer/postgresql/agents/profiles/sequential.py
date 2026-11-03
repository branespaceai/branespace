"""Native saved sequential profile configuration; this adapter grants no execution authority."""

from contextlib import contextmanager
from dataclasses import fields

from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetDefault,
    AgentRunCompositionPresetStatus,
    validate_preset_id,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V2,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V3,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
    SequentialAgentRunCompositionPresetDocument,
    SequentialAgentRunCompositionPresetDocumentV2,
    SequentialAgentRunCompositionPresetDocumentV3,
    SequentialAgentRunCompositionPresetDocumentV4,
    SequentialAgentRunCompositionPresetDocumentV5,
    SequentialAgentRunCompositionPresetRecord,
    SequentialAgentRunCompositionPresetValidationError,
    SequentialAgentRunFunctionToolPresetDocument,
    sequential_preset_family,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.computer.resources.resource_selections import ComputerSelectionId
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json

_DOCUMENT_COLUMNS = (
    "family",
    "display_name",
    "agent_provider_id",
    "agent_provider_plugin_id",
    "model_provider_id",
    "model_provider_plugin_id",
    "model_id",
    "compaction_provider_id",
    "compaction_provider_plugin_id",
    "memory_mode",
    "memory_plugin_id",
    "memory_recall_provider_id",
    "memory_observe_provider_id",
    "memory_scope_id",
    "computer_resource_reference",
    "computer_selection_id",
    "image_generation_provider_id",
    "image_generation_provider_plugin_id",
    "image_generation_model_id",
    "web_search_provider_id",
    "web_search_provider_plugin_id",
    "web_search_model_id",
    "function_tool_binding_set_digest",
    "function_tool_execution_profile",
)
_DOCUMENT_TYPES = {
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY: SequentialAgentRunCompositionPresetDocument,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V2: SequentialAgentRunCompositionPresetDocumentV2,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V3: SequentialAgentRunCompositionPresetDocumentV3,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4: SequentialAgentRunCompositionPresetDocumentV4,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5: SequentialAgentRunCompositionPresetDocumentV5,
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY: SequentialAgentRunFunctionToolPresetDocument,
}


class PostgreSQLSequentialAgentRunCompositionPresetStore:
    def __init__(self, connection, transactions, *, legacy_only=False):
        self._connection, self._transactions, self._legacy_only = (
            connection,
            transactions,
            legacy_only,
        )

    @contextmanager
    def _write(self):
        self._transactions.require_writable(self._connection)
        self._connection.execute("SAVEPOINT sequential_preset_write")
        try:
            yield
            self._connection.execute("RELEASE SAVEPOINT sequential_preset_write")
        except BaseException:
            self._connection.execute("ROLLBACK TO SAVEPOINT sequential_preset_write")
            self._connection.execute("RELEASE SAVEPOINT sequential_preset_write")
            raise

    def _get_projection(self, preset_id):
        row = self._connection.execute(
            "SELECT * FROM agent_run_sequential_composition_presets WHERE preset_id=%s",
            (validate_preset_id(preset_id),),
        ).fetchone()
        if row is None:
            return None
        return self._projection_from_row(row)

    def _projection_from_row(self, row, *, binding_rows=None):
        constructor = _DOCUMENT_TYPES.get(row["family"])
        if constructor is None:
            raise SequentialAgentRunCompositionPresetValidationError(
                "Stored sequential preset family is invalid."
            )
        values = {
            field.name: row[field.name]
            for field in fields(constructor)
            if field.name
            not in {"computer_selection_id", "function_tool_bindings", "execution_profile"}
        }
        if constructor in {
            SequentialAgentRunCompositionPresetDocumentV5,
            SequentialAgentRunFunctionToolPresetDocument,
        }:
            values["computer_selection_id"] = ComputerSelectionId(row["computer_selection_id"])
        if constructor is SequentialAgentRunFunctionToolPresetDocument:
            values["function_tool_bindings"] = self._bindings(row, binding_rows=binding_rows)
            values["execution_profile"] = row["function_tool_execution_profile"]
        return SequentialAgentRunCompositionPresetRecord(
            preset_id=row["preset_id"],
            document=constructor(**values),
            revision=row["revision"],
            status=row["status"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            deleted_at=row["deleted_at"],
        )

    def _required(self, preset_id):
        record = self._get_projection(preset_id)
        if record is None or (
            self._legacy_only
            and sequential_preset_family(record.document)
            == SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY
        ):
            raise SequentialAgentRunCompositionPresetValidationError(
                "Sequential preset projection is unavailable in this view."
            )
        return record

    def _bindings(self, row, *, binding_rows=None):
        rows = binding_rows
        if rows is None:
            rows = self._connection.execute(
                "SELECT * FROM agent_run_function_tool_preset_bindings WHERE preset_id=%s ORDER BY ordinal LIMIT 33",
                (row["preset_id"],),
            ).fetchall()
        bindings = []
        for child in rows:
            binding = SavedToolBinding(
                parse_bounded_json(
                    child["binding_json"], maximum_bytes=65_536, require_canonical=True
                )
            )
            if (
                child["preset_revision"] != row["revision"]
                or child["preset_family"] != row["family"]
                or child["binding_digest"] != binding.digest
                or any(
                    child[key] != binding.payload[key]
                    for key in ("ordinal", "binding_id", "source_class")
                )
            ):
                raise SequentialAgentRunCompositionPresetValidationError(
                    "Stored function tool binding is invalid."
                )
            bindings.append(binding)
        value = SavedToolBindingSet(tuple(bindings))
        if value.digest != row["function_tool_binding_set_digest"]:
            raise SequentialAgentRunCompositionPresetValidationError(
                "Stored function tool binding set is invalid."
            )
        return value

    def _write_bindings(self, record):
        self._connection.execute(
            "DELETE FROM agent_run_function_tool_preset_bindings WHERE preset_id=%s",
            (record.preset_id,),
        )
        if type(record.document) is not SequentialAgentRunFunctionToolPresetDocument:
            return
        for binding in record.document.function_tool_bindings.bindings:
            self._connection.execute(
                "INSERT INTO agent_run_function_tool_preset_bindings (preset_id,preset_revision,preset_family,"
                "ordinal,binding_id,source_class,binding_digest,binding_json) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    record.preset_id,
                    record.revision,
                    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
                    binding.payload["ordinal"],
                    binding.payload["binding_id"],
                    binding.payload["source_class"],
                    binding.digest,
                    canonical_json_bytes(binding.payload).decode("utf-8"),
                ),
            )

    def create(self, *, preset_id, document, revision, timestamp):
        with self._write():
            record = _active(preset_id, document, revision, timestamp, timestamp)
            self._connection.execute(
                "INSERT INTO agent_run_sequential_composition_presets (preset_id,"
                + ",".join(_DOCUMENT_COLUMNS)
                + ",revision,status,created_at,updated_at,deleted_at) VALUES ("
                + ",".join(["%s"] * (len(_DOCUMENT_COLUMNS) + 2))
                + ",'active',%s,%s,NULL)",
                (
                    record.preset_id,
                    *_document_values(document),
                    record.revision,
                    record.created_at,
                    record.updated_at,
                ),
            )
            self._write_bindings(record)
            return self._required(record.preset_id)

    def replace(self, *, preset_id, document, revision, timestamp):
        with self._write():
            current = self._required(preset_id)
            if sequential_preset_family(current.document) != sequential_preset_family(document):
                raise SequentialAgentRunCompositionPresetValidationError(
                    "Sequential preset family cannot change during replace."
                )
            return self._replace(current, document, revision, timestamp)

    def replace_family(self, *, preset_id, expected_revision, document, revision, timestamp):
        with self._write():
            current = self._required(preset_id)
            if current.revision != expected_revision or sequential_preset_family(
                current.document
            ) == sequential_preset_family(document):
                raise SequentialAgentRunCompositionPresetValidationError(
                    "Sequential preset family revision changed."
                )
            return self._replace(current, document, revision, timestamp)

    def _replace(self, current, document, revision, timestamp):
        record = _active(current.preset_id, document, revision, current.created_at, timestamp)
        cursor = self._connection.execute(
            "UPDATE agent_run_sequential_composition_presets SET "
            + ",".join(name + "=%s" for name in _DOCUMENT_COLUMNS)
            + ",revision=%s,updated_at=%s WHERE preset_id=%s AND revision=%s AND status='active'",
            (
                *_document_values(document),
                record.revision,
                record.updated_at,
                record.preset_id,
                current.revision,
            ),
        )
        if cursor.rowcount != 1:
            raise SequentialAgentRunCompositionPresetValidationError(
                "Active sequential preset was not replaced."
            )
        self._write_bindings(record)
        return self._required(record.preset_id)

    def mark_deleted(self, *, preset_id, revision, timestamp):
        with self._write():
            current = self._required(preset_id)
            record = SequentialAgentRunCompositionPresetRecord(
                preset_id,
                current.document,
                revision,
                AgentRunCompositionPresetStatus.DELETED,
                current.created_at,
                timestamp,
                timestamp,
            )
            cursor = self._connection.execute(
                "UPDATE agent_run_sequential_composition_presets SET revision=%s,status='deleted',"
                "updated_at=%s,deleted_at=%s "
                "WHERE preset_id=%s AND status='active'",
                (record.revision, record.updated_at, record.deleted_at, record.preset_id),
            )
            if cursor.rowcount != 1:
                raise SequentialAgentRunCompositionPresetValidationError(
                    "Active sequential preset was not deleted."
                )
            return self._required(record.preset_id)

    def _get_default_projection(self):
        row = self._connection.execute(
            "SELECT preset_id,preset_revision,set_at "
            "FROM agent_run_sequential_composition_preset_default WHERE singleton=1"
        ).fetchone()
        return None if row is None else AgentRunCompositionPresetDefault(**row)

    def set_default(self, *, preset_id, preset_revision, timestamp):
        self._transactions.require_writable(self._connection)
        value = AgentRunCompositionPresetDefault(preset_id, preset_revision, timestamp)
        preset = self._required(preset_id)
        if (
            preset.status is not AgentRunCompositionPresetStatus.ACTIVE
            or preset.revision != preset_revision
        ):
            raise SequentialAgentRunCompositionPresetValidationError(
                "Default sequential preset is not current and active."
            )
        self._connection.execute(
            "INSERT INTO agent_run_sequential_composition_preset_default (singleton,preset_id,preset_revision,set_at) "
            "VALUES (1,%s,%s,%s) ON CONFLICT(singleton) DO UPDATE SET preset_id=excluded.preset_id,"
            "preset_revision=excluded.preset_revision,set_at=excluded.set_at",
            (value.preset_id, value.preset_revision, value.set_at),
        )
        return self._get_default_projection()

    def clear_default(self):
        self._transactions.require_writable(self._connection)
        self._connection.execute(
            "DELETE FROM agent_run_sequential_composition_preset_default WHERE singleton=1"
        )

    def get(self, preset_id):
        from .reads import get_current

        return get_current(self, preset_id)

    def list_records(self, *, limit, after_preset_id, include_deleted, function_tools_only=False):
        from .reads import list_current

        return list_current(
            self,
            limit=limit,
            after_preset_id=after_preset_id,
            include_deleted=include_deleted,
            function_tools_only=function_tools_only,
        )

    def get_default(self):
        from .reads import get_current_default

        return get_current_default(self)


def _active(preset_id, document, revision, created_at, updated_at):
    return SequentialAgentRunCompositionPresetRecord(
        preset_id,
        document,
        revision,
        AgentRunCompositionPresetStatus.ACTIVE,
        created_at,
        updated_at,
    )


def _document_values(document):
    values = {field.name: getattr(document, field.name) for field in fields(document)}
    values["family"] = sequential_preset_family(document)
    values["memory_mode"] = document.memory_mode.value
    if "computer_selection_id" in values:
        values["computer_selection_id"] = values["computer_selection_id"].value
    if type(document) is SequentialAgentRunFunctionToolPresetDocument:
        values["function_tool_binding_set_digest"] = document.function_tool_bindings.digest
        values["function_tool_execution_profile"] = document.execution_profile
    return tuple(values.get(name) for name in _DOCUMENT_COLUMNS)
