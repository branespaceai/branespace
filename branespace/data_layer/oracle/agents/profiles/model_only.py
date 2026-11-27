"""Native saved model-only Agent profiles in the caller's writer transaction."""

from contextlib import contextmanager
from dataclasses import asdict

from branespace.data_layer.oracle.database.statements import execute, row, rows
from branespace.data_layer.oracle.substrate.events import _event
from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    AGENT_RUN_COMPOSITION_PRESET_DELETED_EVENT_TYPE,
    AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
    AgentRunCompositionPresetDefault,
    AgentRunCompositionPresetDocument,
    AgentRunCompositionPresetRecord,
    AgentRunCompositionPresetStatus,
    AgentRunCompositionPresetValidationError,
    validate_preset_id,
    validate_preset_revision,
    validate_timestamp,
)

_TABLE = "agent_run_model_only_composition_presets"
_DEFAULT = "agent_run_model_only_composition_preset_default"
_COLUMNS = tuple(AgentRunCompositionPresetDocument.__dataclass_fields__)
_KINDS = {
    "created": AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    "replaced": AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
    "deleted": AGENT_RUN_COMPOSITION_PRESET_DELETED_EVENT_TYPE,
}
_IDENTITY = "JSON_VALUE(payload_json, '$.preset_id' RETURNING VARCHAR2(39) NULL ON ERROR)"
_KEY = (
    "CASE WHEN JSON_EXISTS(payload_json, '$?(@.preset_id.type() == \"string\")') "
    f"AND REGEXP_LIKE({_IDENTITY}, '^preset_[0-9a-f]{{32}}$', 'c') THEN {_IDENTITY} END"
)


class OracleAgentRunCompositionPresetStore:
    def __init__(self, connection, transactions):
        self._connection, self._transactions = connection, transactions

    @contextmanager
    def _snapshot(self):
        with self._transactions.coherent_read():
            self._transactions.require_readable(self._connection)
            yield

    def create(self, *, preset_id, document, revision, timestamp):
        self._transactions.require_writable(self._connection)
        record = _active(preset_id, document, revision, timestamp, timestamp)
        values = asdict(record.document) | {
            "preset_id": record.preset_id,
            "revision": record.revision,
            "timestamp": timestamp,
        }
        execute(
            self._connection,
            f"INSERT INTO {_TABLE} (preset_id,"
            + ",".join(_COLUMNS)
            + ",revision,status,created_at,updated_at,deleted_at) VALUES (:preset_id,"
            + ",".join(":" + name for name in _COLUMNS)
            + ",:revision,'active',:timestamp,:timestamp,NULL)",
            values,
        )
        return self._required(record.preset_id)

    def replace(self, *, preset_id, document, revision, timestamp):
        self._transactions.require_writable(self._connection)
        previous = self._required(preset_id)
        record = _active(preset_id, document, revision, previous.created_at, timestamp)
        changed = execute(
            self._connection,
            f"UPDATE {_TABLE} SET "
            + ",".join(f"{name}=:{name}" for name in _COLUMNS)
            + ",revision=:revision,updated_at=:timestamp WHERE preset_id=:preset_id AND status='active'",
            asdict(record.document)
            | {
                "preset_id": record.preset_id,
                "revision": record.revision,
                "timestamp": record.updated_at,
            },
        )
        if changed != 1:
            raise AgentRunCompositionPresetValidationError(
                "Active composition preset was not replaced."
            )
        return self._required(record.preset_id)

    def mark_deleted(self, *, preset_id, revision, timestamp):
        self._transactions.require_writable(self._connection)
        values = {
            "preset_id": validate_preset_id(preset_id),
            "revision": validate_preset_revision(revision),
            "timestamp": validate_timestamp(timestamp),
        }
        changed = execute(
            self._connection,
            f"UPDATE {_TABLE} SET revision=:revision,status='deleted',updated_at=:timestamp,deleted_at=:timestamp "
            "WHERE preset_id=:preset_id AND status='active'",
            values,
        )
        if changed != 1:
            raise AgentRunCompositionPresetValidationError(
                "Active composition preset was not deleted."
            )
        return self._required(preset_id)

    def get(self, preset_id):
        with self._snapshot():
            from branespace.data_layer.common.agent_custody.currentness.profiles import (
                admitted_preset_projection,
            )

            preset_id = validate_preset_id(preset_id)
            observed = admitted_preset_projection(self, preset_id, _record)
            if observed is not NotImplemented:
                return observed
            value = row(
                self._connection,
                f"SELECT * FROM {_TABLE} WHERE preset_id=:preset_id",
                {"preset_id": preset_id},
            )
            return None if value is None else _record(value)

    def get_with_latest_event(self, preset_id):
        from branespace.data_layer.common.agent_custody.currentness.profiles import (
            model_preset_with_event,
        )

        with self._snapshot():
            return model_preset_with_event(
                self,
                preset_id,
                dialect="oracle",
                head=_LATEST_PRESET_EVENT,
                kinds=(_KINDS["created"], _KINDS["replaced"], _KINDS["deleted"]),
                projection=_record,
                event=_event,
                readers=_MODEL_PRESET_READERS,
            )

    def latest_event(self, preset_id):
        with self._snapshot():
            value = row(
                self._connection,
                _LATEST_PRESET_EVENT,
                _KINDS | {"preset_id": validate_preset_id(preset_id)},
            )
            return None if value is None else _event(value)

    def list_latest_events(self, *, limit, after_preset_id):
        with self._snapshot():
            _limit(limit)
            after = None if after_preset_id is None else validate_preset_id(after_preset_id)
            values = rows(
                self._connection,
                f"SELECT * FROM (SELECT e.*, {_KEY} AS preset_key, ROW_NUMBER() OVER ("
                f"PARTITION BY {_KEY} ORDER BY sequence DESC) AS head_position FROM events e "
                "WHERE event_type IN (:created,:replaced,:deleted)) WHERE head_position=1 "
                "AND (:after_id IS NULL OR preset_key COLLATE BINARY>:after_id OR preset_key IS NULL) "
                "ORDER BY preset_key COLLATE BINARY NULLS FIRST FETCH FIRST :limit ROWS ONLY",
                _KINDS | {"after_id": after, "limit": limit},
            )
            return tuple(_event(value) for value in values)

    def list_records(self, *, limit, after_preset_id, include_deleted):
        with self._snapshot():
            _limit(limit)
            if type(include_deleted) is not bool:
                raise AgentRunCompositionPresetValidationError("include_deleted is invalid.")
            after = None if after_preset_id is None else validate_preset_id(after_preset_id)
            values = rows(
                self._connection,
                f"SELECT * FROM {_TABLE} WHERE (:after_id IS NULL OR preset_id COLLATE BINARY>:after_id) "
                + ("" if include_deleted else "AND status='active' ")
                + "ORDER BY preset_id COLLATE BINARY FETCH FIRST :limit ROWS ONLY",
                {"after_id": after, "limit": limit},
            )
            return tuple(_record(value) for value in values)

    def set_default(self, *, preset_id, preset_revision, timestamp):
        self._transactions.require_writable(self._connection)
        value = AgentRunCompositionPresetDefault(preset_id, preset_revision, timestamp)
        current = self._required(value.preset_id)
        if (
            current.status is not AgentRunCompositionPresetStatus.ACTIVE
            or current.revision != value.preset_revision
        ):
            raise AgentRunCompositionPresetValidationError(
                "Default composition preset is not current and active."
            )
        values = asdict(value)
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
        return self.get_default()

    def get_default(self):
        with self._snapshot():
            value = row(
                self._connection,
                f"SELECT preset_id,preset_revision,set_at FROM {_DEFAULT} WHERE singleton=1",
            )
            if value is None:
                return None
            result = AgentRunCompositionPresetDefault(**value)
            if (
                self._required(result.preset_id).status
                is not AgentRunCompositionPresetStatus.ACTIVE
            ):
                raise AgentRunCompositionPresetValidationError(
                    "Default references a deleted preset."
                )
            return result

    def clear_default(self):
        self._transactions.require_writable(self._connection)
        execute(self._connection, f"DELETE FROM {_DEFAULT} WHERE singleton=1")

    def _required(self, preset_id):
        value = self.get(preset_id)
        if value is None:
            raise AgentRunCompositionPresetValidationError("Composition preset was not persisted.")
        return value


def _active(preset_id, document, revision, created_at, updated_at):
    return AgentRunCompositionPresetRecord(
        preset_id,
        document,
        revision,
        AgentRunCompositionPresetStatus.ACTIVE,
        created_at,
        updated_at,
    )


def _record(value):
    return AgentRunCompositionPresetRecord(
        **{
            name: value[name]
            for name in (
                "preset_id",
                "revision",
                "status",
                "created_at",
                "updated_at",
                "deleted_at",
            )
        },
        document=AgentRunCompositionPresetDocument(**{name: value[name] for name in _COLUMNS}),
    )


def _limit(value):
    if type(value) is not int or not 1 <= value <= 101:
        raise AgentRunCompositionPresetValidationError("Limit must be between 1 and 101.")


_MODEL_PRESET_READERS = (
    OracleAgentRunCompositionPresetStore.get,
    OracleAgentRunCompositionPresetStore.latest_event,
)
_LATEST_PRESET_EVENT = (
    "SELECT * FROM events WHERE event_type IN (:created,:replaced,:deleted) "
    "AND JSON_EXISTS(payload_json, '$?(@.preset_id.type() == \"string\" && @.preset_id == $identity)' "
    'PASSING :preset_id AS "identity") ORDER BY sequence DESC FETCH FIRST 1 ROW ONLY'
)
