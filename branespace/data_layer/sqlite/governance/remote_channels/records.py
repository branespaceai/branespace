from __future__ import annotations

from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore, event_from_row
from branespace.kernel.domain.governance.remote_channels import (
    CHANNEL_EVENT_SOURCE,
    require_identity,
)


class SQLiteRemoteChannelRecords:
    def __init__(self, connection, transactions=None):
        self._connection = connection
        self._transactions = transactions

    def latest(self, record_id):
        require_identity(record_id)
        row = self._connection.execute(
            "SELECT * FROM events WHERE source=? "
            "AND json_extract(payload_json,'$.record_id')=? ORDER BY sequence DESC LIMIT 1",
            (CHANNEL_EVENT_SOURCE, record_id),
        ).fetchone()
        return None if row is None else event_from_row(row)

    def event(self, event_id):
        return SQLiteEventStore(self._connection).get_event(event_id)

    def profile_event(self, profile_id, revision):
        """Saved Profiles are canonical event identities, not separate branes."""
        from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
            SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE as created,
        )
        from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
            SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_DELETED_EVENT_TYPE as deleted,
        )
        from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
            SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE as source,
        )
        from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
            SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE as replaced,
        )

        require_identity(profile_id)
        require_identity(revision)
        row = self._connection.execute(
            "SELECT * FROM events WHERE source=? AND event_type IN (?,?,?) "
            "AND json_extract(payload_json,'$.preset_id')=? ORDER BY sequence DESC LIMIT 1",
            (source, created, replaced, deleted, profile_id),
        ).fetchone()
        event = None if row is None else event_from_row(row)
        if (
            event is None
            or event.payload.get("revision") != revision
            or event.payload.get("status") != "active"
        ):
            return None
        return event

    def enabled_destination(self, plugin_id, account_id, chat_id):
        for value in (plugin_id, account_id, chat_id):
            require_identity(value)
        rows = self._connection.execute(
            "SELECT e.* FROM events e WHERE e.source=? "
            "AND json_extract(e.payload_json,'$.kind')='route' "
            "AND json_extract(e.payload_json,'$.value.state')='enabled' "
            "AND json_extract(e.payload_json,'$.value.configuration.plugin_id')=? "
            "AND json_extract(e.payload_json,'$.value.configuration.account_id')=? "
            "AND json_extract(e.payload_json,'$.value.configuration.chat_id')=? "
            "AND NOT EXISTS (SELECT 1 FROM events later WHERE later.source=e.source "
            "AND json_extract(later.payload_json,'$.record_id')="
            "json_extract(e.payload_json,'$.record_id') AND later.sequence>e.sequence) "
            "LIMIT 2",
            (CHANNEL_EVENT_SOURCE, plugin_id, account_id, chat_id),
        ).fetchall()
        if len(rows) > 1:
            raise ValueError("channel_destination_ambiguous")
        return None if not rows else event_from_row(rows[0])

    def route_events(self, *, limit=50, before=None):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("invalid_channel_page_limit")
        if before is not None and (type(before) is not int or before < 1):
            raise ValueError("invalid_channel_page_cursor")
        rows = self._connection.execute(
            "SELECT e.* FROM events e WHERE e.source=? "
            "AND json_extract(e.payload_json,'$.kind')='route' "
            "AND (? IS NULL OR e.sequence < ?) "
            "AND NOT EXISTS (SELECT 1 FROM events later WHERE later.source=e.source "
            "AND json_extract(later.payload_json,'$.record_id')="
            "json_extract(e.payload_json,'$.record_id') AND later.sequence>e.sequence) "
            "ORDER BY e.sequence DESC LIMIT ?",
            (CHANNEL_EVENT_SOURCE, before, before, limit),
        ).fetchall()
        return tuple(event_from_row(row) for row in rows)
