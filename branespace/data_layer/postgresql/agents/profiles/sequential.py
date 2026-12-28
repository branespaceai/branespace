"""Native saved sequential profile configuration; this adapter grants no execution authority."""

from contextlib import contextmanager

from branespace.data_layer.common.sequential.preset_fields import (
    DOCUMENT_COLUMNS as _DOCUMENT_COLUMNS,
)
from branespace.data_layer.common.sequential.preset_records import (
    _active,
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
from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetDefault,
    validate_preset_id,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
    SequentialAgentRunCompositionPresetValidationError,
    SequentialAgentRunFunctionToolPresetDocument,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes

_DOCUMENT_TYPES = document_types()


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
        return projection_from_row(self, row, _DOCUMENT_TYPES, binding_rows)

    def _required(self, preset_id):
        return required_projection(self, preset_id)

    def _bindings(self, row, *, binding_rows=None):
        rows = binding_rows
        if rows is None:
            rows = self._connection.execute(
                "SELECT * FROM agent_run_function_tool_preset_bindings WHERE preset_id=%s ORDER BY ordinal LIMIT 33",
                (row["preset_id"],),
            ).fetchall()
        return binding_set(row, rows)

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
            require_same_family(current, document)
            return self._replace(current, document, revision, timestamp)

    def replace_family(self, *, preset_id, expected_revision, document, revision, timestamp):
        with self._write():
            current = self._required(preset_id)
            require_family_change(current, expected_revision, document)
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
            record = deleted_record(preset_id, current, revision, timestamp)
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
        require_default_record(preset, preset_revision)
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


def _document_values(document):
    values = document_values(document)
    return tuple(values.get(name) for name in _DOCUMENT_COLUMNS)
