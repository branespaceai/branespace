"""Native saved sequential Agent profiles; configuration grants no execution authority."""

from contextlib import contextmanager

from branespace.data_layer.common.sequential.preset_fields import (
    DOCUMENT_COLUMNS as _DOCUMENT_COLUMNS,
)
from branespace.data_layer.common.sequential.preset_fields import (
    creation_parameters,
    default_parameters,
    deletion_parameters,
    replacement_parameters,
)
from branespace.data_layer.common.sequential.preset_records import (
    _active,
    binding_parameters,
    binding_set,
    deleted_record,
    document_types,
    document_values,
    projection_from_row,
    require_default_record,
    require_family_change,
    require_same_family,
    required_projection,
)
from branespace.data_layer.oracle.database.statements import execute, row, rows
from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetDefault,
    validate_preset_id,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunCompositionPresetValidationError,
    SequentialAgentRunFunctionToolPresetDocument,
)

_TABLE = "agent_run_sequential_composition_presets"
_DEFAULT = "agent_run_sequential_composition_preset_default"
_BINDINGS = "agent_run_function_tool_preset_bindings"
_DOCUMENT_TYPES = document_types()


class OracleSequentialAgentRunCompositionPresetStore:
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
            f"SELECT * FROM {_TABLE} WHERE preset_id=:preset_id",
            {"preset_id": validate_preset_id(preset_id)},
        )
        if value is None:
            return None
        return self._projection_from_row(value)

    def _projection_from_row(self, value, *, binding_rows=None):
        return projection_from_row(self, value, _DOCUMENT_TYPES, binding_rows)

    def _required(self, preset_id):
        return required_projection(self, preset_id)

    def _bindings(self, value, *, binding_rows=None):
        if binding_rows is None:
            binding_rows = rows(
                self._connection,
                f"SELECT * FROM {_BINDINGS} WHERE preset_id=:preset_id ORDER BY ordinal FETCH FIRST 33 ROWS ONLY",
                {"preset_id": value["preset_id"]},
            )
        return binding_set(value, binding_rows)

    def _clear_bindings(self, preset_id):
        execute(
            self._connection,
            f"DELETE FROM {_BINDINGS} WHERE preset_id=:preset_id",
            {"preset_id": preset_id},
        )

    def _insert_bindings(self, record):
        if type(record.document) is not SequentialAgentRunFunctionToolPresetDocument:
            return
        for binding in record.document.function_tool_bindings.bindings:
            execute(
                self._connection,
                f"INSERT INTO {_BINDINGS} (preset_id,preset_revision,preset_family,ordinal,binding_id,"
                "source_class,binding_digest,binding_json) "
                "VALUES (:preset_id,:preset_revision,:preset_family,:ordinal,:binding_id,"
                ":source_class,:binding_digest,:binding_json)",
                binding_parameters(record, binding),
            )

    def create(self, *, preset_id, document, revision, timestamp):
        with self._write():
            record = _active(preset_id, document, revision, timestamp, timestamp)
            execute(
                self._connection,
                f"INSERT INTO {_TABLE} (preset_id,"
                + ",".join(_DOCUMENT_COLUMNS)
                + ",revision,status,created_at,updated_at,deleted_at) "
                "VALUES (:preset_id,"
                + ",".join(":" + name for name in _DOCUMENT_COLUMNS)
                + ",:revision,'active',:created_at,:updated_at,NULL)",
                creation_parameters(_document_values(document), record),
            )
            self._insert_bindings(record)
            return self._required(record.preset_id)

    def replace(self, *, preset_id, document, revision, timestamp):
        with self._write():
            current = self._required(preset_id)
            require_same_family(current, document)
            return self._replace(current, document, revision, timestamp)

    def replace_family(self, *, preset_id, expected_revision, document, revision, timestamp):
        with self._write():
            current = self._required(preset_id)
            require_family_change(current, expected_revision, document)
            return self._replace(current, document, revision, timestamp)

    def _replace(self, current, document, revision, timestamp):
        record = _active(current.preset_id, document, revision, current.created_at, timestamp)
        # Oracle has no ON UPDATE CASCADE. Keep the exact revision/family FK and
        # replace its children atomically with the parent inside our savepoint.
        self._clear_bindings(record.preset_id)
        changed = execute(
            self._connection,
            f"UPDATE {_TABLE} SET "
            + ",".join(name + "=:" + name for name in _DOCUMENT_COLUMNS)
            + ",revision=:revision,updated_at=:updated_at "
            "WHERE preset_id=:preset_id AND revision=:previous_revision AND status='active'",
            replacement_parameters(_document_values(document), record, current),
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
            record = deleted_record(preset_id, current, revision, timestamp)
            self._clear_bindings(record.preset_id)
            changed = execute(
                self._connection,
                f"UPDATE {_TABLE} SET revision=:revision,status='deleted',updated_at=:timestamp,deleted_at=:timestamp "
                "WHERE preset_id=:preset_id AND revision=:previous_revision AND status='active'",
                deletion_parameters(record, current),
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
        require_default_record(preset, preset_revision)
        values = default_parameters(value)
        if (
            execute(
                self._connection,
                f"UPDATE {_DEFAULT} SET preset_id=:preset_id,preset_revision=:preset_revision,set_at=:set_at "
                "WHERE singleton=1",
                values,
            )
            == 0
        ):
            execute(
                self._connection,
                f"INSERT INTO {_DEFAULT} (singleton,preset_id,preset_revision,set_at) "
                "VALUES (1,:preset_id,:preset_revision,:set_at)",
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


def _document_values(document):
    values = document_values(document)
    return {name: values.get(name) for name in _DOCUMENT_COLUMNS}
