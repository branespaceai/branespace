"""Native saved model-only Agent profiles in the caller's writer transaction."""

from contextlib import contextmanager
from dataclasses import asdict

from branespace.data_layer.mysql.database.statements import execute, row, rows
from branespace.data_layer.mysql.substrate.events import _event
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
_IDENTITY = (
    "(CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, "
    "'$.preset_id')) COLLATE utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN "
    "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.preset_id')) COLLATE utf8mb4_0900_bin) "
    "END)<=39 THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.preset_id')) COLLATE "
    "utf8mb4_0900_bin) NOT IN ('NULL','ARRAY','OBJECT') THEN "
    "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.preset_id')) COLLATE utf8mb4_0900_bin) "
    "END END)"
)
_KEY = (
    f"CASE WHEN ((CASE (JSON_TYPE(JSON_EXTRACT(payload_json, '$.preset_id')) COLLATE "
    f"utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN 'number' WHEN "
    f"'DECIMAL' THEN 'number' ELSE LOWER((JSON_TYPE(JSON_EXTRACT(payload_json, "
    f"'$.preset_id')) COLLATE utf8mb4_0900_bin)) END)='string') AND REGEXP_LIKE("
    f"{_IDENTITY}"
    f", '^preset_[0-9a-f]{{32}}$', 'c') THEN "
    f"{_IDENTITY}"
    f" END"
)


class MySQLAgentRunCompositionPresetStore:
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
            (
                f"INSERT INTO "
                f"{_TABLE}"
                f" (preset_id,"
                f"{','.join(_COLUMNS)}"
                f",revision,status,created_at,updated_at,deleted_at) VALUES (%(preset_id)s,"
                f"{','.join('%(' + name + ')s' for name in _COLUMNS)}"
                f",%(revision)s,'active',%(timestamp)s,%(timestamp)s,NULL)"
            ),
            values,
        )
        return self._required(record.preset_id)

    def replace(self, *, preset_id, document, revision, timestamp):
        self._transactions.require_writable(self._connection)
        previous = self._required(preset_id)
        record = _active(preset_id, document, revision, previous.created_at, timestamp)
        changed = execute(
            self._connection,
            (
                f"UPDATE "
                f"{_TABLE}"
                f" SET "
                f"{','.join(f'{name}=%({name})s' for name in _COLUMNS)}"
                f",revision=%(revision)s,updated_at=%(timestamp)s WHERE preset_id=%(preset_id)s "
                f"AND status='active'"
            ),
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
            (
                f"UPDATE "
                f"{_TABLE}"
                f" SET revision=%(revision)s,status='deleted',updated_at=%(timestamp)s,deleted_a"
                f"t=%(timestamp)s WHERE preset_id=%(preset_id)s AND status='active'"
            ),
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
                f"SELECT * FROM {_TABLE} WHERE preset_id=%(preset_id)s",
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
                dialect="mysql",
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
                (_LATEST_PRESET_EVENT),
                _KINDS | {"preset_id": validate_preset_id(preset_id)},
            )
            return None if value is None else _event(value)

    def list_latest_events(self, *, limit, after_preset_id):
        with self._snapshot():
            _limit(limit)
            after = None if after_preset_id is None else validate_preset_id(after_preset_id)
            values = rows(
                self._connection,
                (
                    f"SELECT * FROM (SELECT e.*, "
                    f"{_KEY}"
                    f" AS preset_key, ROW_NUMBER() OVER (PARTITION BY "
                    f"{_KEY}"
                    f" ORDER BY sequence DESC) AS head_position FROM events e WHERE event_type "
                    f"IN (%(created)s,%(replaced)s,%(deleted)s)) ranked WHERE head_position=1 "
                    f"AND (%(after_id)s IS NULL OR preset_key COLLATE "
                    f"utf8mb4_0900_bin>%(after_id)s OR preset_key IS NULL) ORDER BY preset_key "
                    f"COLLATE utf8mb4_0900_bin LIMIT %(limit)s"
                ),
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
                (
                    f"SELECT * FROM "
                    f"{_TABLE}"
                    f" WHERE (%(after_id)s IS NULL OR preset_id COLLATE "
                    f"utf8mb4_0900_bin>%(after_id)s) "
                    f"""{("" if include_deleted else "AND status='active' ")}"""
                    f"ORDER BY preset_id COLLATE utf8mb4_0900_bin LIMIT %(limit)s"
                ),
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
    MySQLAgentRunCompositionPresetStore.get,
    MySQLAgentRunCompositionPresetStore.latest_event,
)
_LATEST_PRESET_EVENT = (
    "SELECT * FROM events WHERE event_type IN "
    "(%(created)s,%(replaced)s,%(deleted)s) AND ((CASE "
    "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.preset_id')) COLLATE "
    "utf8mb4_0900_bin) WHEN 'INTEGER' THEN 'number' WHEN 'DOUBLE' THEN "
    "'number' WHEN 'DECIMAL' THEN 'number' ELSE "
    "LOWER((JSON_TYPE(JSON_EXTRACT(payload_json, '$.preset_id')) COLLATE "
    "utf8mb4_0900_bin)) END)='string' AND "
    "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.preset_id')) COLLATE "
    "utf8mb4_0900_bin) COLLATE utf8mb4_0900_bin = %(preset_id)s) ORDER BY "
    "sequence DESC LIMIT 1"
)
