"""One event-backed host setting; no Run, grant or plugin-setting ownership."""

from contextlib import nullcontext

from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore, event_from_row
from branespace.data_layer.sqlite.substrate.settings.store import SQLiteSettingsStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.settings import SETTING_EVENT_SOURCE, SETTING_EVENT_TYPE

_COORDINATE = {"scope_type": "app", "scope_id": "agentic_engine", "key": "run_defaults.v1"}
_ACTOR = "local.node.operator"
_MAX_REVISION = 2**53 - 1


class AgentRunDefaultsRevisionConflict(ValueError):
    """The exact saved defaults changed; no write was performed."""


class SQLiteAgentRunDefaultsStore:
    def __init__(self, database):
        self._db = database
        self._settings = SQLiteSettingsStore(database)

    def get_current(self):
        """Require the projection and latest canonical setting fact to agree."""
        with nullcontext() if self._db.in_transaction else sqlite_read_snapshot(self._db):
            setting = self._settings.get(**_COORDINATE)
            row = self._db.execute(
                "SELECT * FROM events WHERE event_type = ? "
                "AND json_extract(payload_json, '$.scope_type') = ? "
                "AND json_extract(payload_json, '$.scope_id') = ? "
                "AND json_extract(payload_json, '$.key') = ? ORDER BY sequence DESC LIMIT 1",
                (SETTING_EVENT_TYPE, *_COORDINATE.values()),
            ).fetchone()
            if row is None and setting is None:
                return None, None
            if row is None or setting is None:
                raise ValueError("agent_run_defaults_projection_unavailable")
            event = event_from_row(row)
            if (
                event.source != SETTING_EVENT_SOURCE
                or event.actor_id != _ACTOR
                or not 1 <= event.sequence <= _MAX_REVISION
                or event.payload != _COORDINATE | {"value": to_json_compatible(setting.value)}
            ):
                raise ValueError("agent_run_defaults_projection_unavailable")
            return setting, event.sequence

    def replace(self, *, expected_revision, value, require_valid_current):
        if expected_revision is not None and (
            type(expected_revision) is not int or not 1 <= expected_revision <= _MAX_REVISION
        ):
            raise ValueError("agent_run_defaults_revision_invalid")
        with SQLiteUnitOfWork(self._db).transaction():
            current, revision = self.get_current()
            if revision != expected_revision:
                raise AgentRunDefaultsRevisionConflict("agent_run_defaults_revision_conflict")
            if current is not None:
                require_valid_current(current.value)
            if current is not None and to_json_compatible(current.value) == value:
                return current, revision
            SQLiteEventStore(self._db).append(
                event_type=SETTING_EVENT_TYPE,
                source=SETTING_EVENT_SOURCE,
                actor_id=_ACTOR,
                payload=_COORDINATE | {"value": value},
            )
            self._settings.set_value(**_COORDINATE, value=value)
            result = self.get_current()
            if to_json_compatible(result[0].value) != value:
                raise ValueError("agent_run_defaults_readback_unavailable")
            return result
