"""Native saved sequential Agent profiles; configuration grants no execution authority."""

from contextlib import contextmanager
from dataclasses import fields

from branespace.data_layer.sqlserver.database.statements import execute, row, rows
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

_TABLE = "agent_run_sequential_composition_presets"
_DEFAULT = "agent_run_sequential_composition_preset_default"
_BINDINGS = "agent_run_function_tool_preset_bindings"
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


class SQLServerSequentialAgentRunCompositionPresetStore:
    def __init__(self, connection, transactions, *, legacy_only=False):
        self._connection, self._transactions, self._legacy_only = (
            connection,
            transactions,
            legacy_only,
        )

    @contextmanager
    def _snapshot(self):
        with self._transactions.coherent_read():
            self._transactions.require_readable(self._connection)
            yield

    @contextmanager
    def _write(self):
        self._transactions.require_writable(self._connection)
        with self._transactions.savepoint():
            yield

    def _get_projection(self, preset_id):
        value = row(
            self._connection,
            f"SELECT * FROM {_TABLE} WHERE preset_id=%(preset_id)s",
            {"preset_id": validate_preset_id(preset_id)},
        )
        if value is None:
            return None
        return self._projection_from_row(value)

    def _projection_from_row(self, value, *, binding_rows=None):
        constructor = _DOCUMENT_TYPES.get(value["family"])
        if constructor is None:
            raise SequentialAgentRunCompositionPresetValidationError(
                "Stored sequential preset family is invalid."
            )
        values = {
            field.name: value[field.name]
            for field in fields(constructor)
            if field.name
            not in {"computer_selection_id", "function_tool_bindings", "execution_profile"}
        }
        if constructor in {
            SequentialAgentRunCompositionPresetDocumentV5,
            SequentialAgentRunFunctionToolPresetDocument,
        }:
            values["computer_selection_id"] = ComputerSelectionId(value["computer_selection_id"])
        if constructor is SequentialAgentRunFunctionToolPresetDocument:
            values["function_tool_bindings"] = self._bindings(value, binding_rows=binding_rows)
            values["execution_profile"] = value["function_tool_execution_profile"]
        return SequentialAgentRunCompositionPresetRecord(
            preset_id=value["preset_id"],
            document=constructor(**values),
            revision=value["revision"],
            status=value["status"],
            created_at=value["created_at"],
            updated_at=value["updated_at"],
            deleted_at=value["deleted_at"],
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

    def _bindings(self, value, *, binding_rows=None):
        if binding_rows is None:
            binding_rows = rows(
                self._connection,
                (
                    f"SELECT * FROM "
                    f"{_BINDINGS}"
                    f" WHERE preset_id=%(preset_id)s ORDER BY ordinal OFFSET 0 ROWS FETCH NEXT 33 "
                    f"ROWS ONLY"
                ),
                {"preset_id": value["preset_id"]},
            )
        bindings = []
        for child in binding_rows:
            binding = SavedToolBinding(
                parse_bounded_json(
                    child["binding_json"], maximum_bytes=65_536, require_canonical=True
                )
            )
            if (
                child["preset_revision"] != value["revision"]
                or child["preset_family"] != value["family"]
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
        result = SavedToolBindingSet(tuple(bindings))
        if result.digest != value["function_tool_binding_set_digest"]:
            raise SequentialAgentRunCompositionPresetValidationError(
                "Stored function tool binding set is invalid."
            )
        return result

    def _clear_bindings(self, preset_id):
        execute(
            self._connection,
            f"DELETE FROM {_BINDINGS} WHERE preset_id=%(preset_id)s",
            {"preset_id": preset_id},
        )

    def _insert_bindings(self, record):
        if type(record.document) is not SequentialAgentRunFunctionToolPresetDocument:
            return
        for binding in record.document.function_tool_bindings.bindings:
            execute(
                self._connection,
                (
                    f"INSERT INTO "
                    f"{_BINDINGS}"
                    f" (preset_id,preset_revision,preset_family,ordinal,binding_id,source_class,"
                    f"binding_digest,binding_json) VALUES (%(preset_id)s,%(preset_revision)s,%(p"
                    f"reset_family)s,%(ordinal)s,%(binding_id)s,%(source_class)s,%(binding_diges"
                    f"t)s,%(binding_json)s)"
                ),
                {
                    "preset_id": record.preset_id,
                    "preset_revision": record.revision,
                    "preset_family": SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
                    **{
                        key: binding.payload[key]
                        for key in ("ordinal", "binding_id", "source_class")
                    },
                    "binding_digest": binding.digest,
                    "binding_json": canonical_json_bytes(binding.payload).decode("utf-8"),
                },
            )

    def create(self, *, preset_id, document, revision, timestamp):
        with self._write():
            record = _active(preset_id, document, revision, timestamp, timestamp)
            execute(
                self._connection,
                (
                    f"INSERT INTO "
                    f"{_TABLE}"
                    f" (preset_id,"
                    f"{','.join(_DOCUMENT_COLUMNS)}"
                    f",revision,status,created_at,updated_at,deleted_at) VALUES (%(preset_id)s,"
                    f"{','.join('%(' + name + ')s' for name in _DOCUMENT_COLUMNS)}"
                    f",%(revision)s,'active',%(created_at)s,%(updated_at)s,NULL)"
                ),
                _document_values(document)
                | {
                    "preset_id": record.preset_id,
                    "revision": record.revision,
                    "created_at": record.created_at,
                    "updated_at": record.updated_at,
                },
            )
            self._insert_bindings(record)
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
        # SQLServer has no ON UPDATE CASCADE. Keep the exact revision/family FK and
        # replace its children atomically with the parent inside our savepoint.
        self._clear_bindings(record.preset_id)
        changed = execute(
            self._connection,
            (
                f"UPDATE "
                f"{_TABLE}"
                f" SET "
                f"{','.join(name + '=%(' + name + ')s' for name in _DOCUMENT_COLUMNS)}"
                f",revision=%(revision)s,updated_at=%(updated_at)s WHERE "
                f"preset_id=%(preset_id)s AND revision=%(previous_revision)s AND status='active'"
            ),
            _document_values(document)
            | {
                "revision": record.revision,
                "updated_at": record.updated_at,
                "preset_id": record.preset_id,
                "previous_revision": current.revision,
            },
        )
        if changed != 1:
            raise SequentialAgentRunCompositionPresetValidationError(
                "Active sequential preset was not replaced."
            )
        self._insert_bindings(record)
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
            self._clear_bindings(record.preset_id)
            changed = execute(
                self._connection,
                (
                    f"UPDATE "
                    f"{_TABLE}"
                    f" SET revision=%(revision)s,status='deleted',updated_at=%(timestamp)s,delet"
                    f"ed_at=%(timestamp)s WHERE preset_id=%(preset_id)s AND "
                    f"revision=%(previous_revision)s AND status='active'"
                ),
                {
                    "revision": record.revision,
                    "timestamp": record.updated_at,
                    "preset_id": record.preset_id,
                    "previous_revision": current.revision,
                },
            )
            if changed != 1:
                raise SequentialAgentRunCompositionPresetValidationError(
                    "Active sequential preset was not deleted."
                )
            self._insert_bindings(record)
            return self._required(record.preset_id)

    def _get_default_projection(self):
        value = row(
            self._connection,
            f"SELECT preset_id,preset_revision,set_at FROM {_DEFAULT} WHERE singleton=1",
        )
        return None if value is None else AgentRunCompositionPresetDefault(**value)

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
        values = {
            "preset_id": value.preset_id,
            "preset_revision": value.preset_revision,
            "set_at": value.set_at,
        }
        if (
            execute(
                self._connection,
                (
                    f"UPDATE "
                    f"{_DEFAULT}"
                    f" SET preset_id=%(preset_id)s,preset_revision=%(preset_revision)s,set_at=%("
                    f"set_at)s WHERE singleton=1"
                ),
                values,
            )
            == 0
        ):
            execute(
                self._connection,
                (
                    f"INSERT INTO "
                    f"{_DEFAULT}"
                    f" (singleton,preset_id,preset_revision,set_at) VALUES "
                    f"(1,%(preset_id)s,%(preset_revision)s,%(set_at)s)"
                ),
                values,
            )
        return self._get_default_projection()

    def clear_default(self):
        self._transactions.require_writable(self._connection)
        execute(self._connection, f"DELETE FROM {_DEFAULT} WHERE singleton=1")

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
    return {name: values.get(name) for name in _DOCUMENT_COLUMNS}
