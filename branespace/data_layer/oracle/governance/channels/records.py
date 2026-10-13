from __future__ import annotations

from branespace.data_layer.oracle.database.statements import row as native_row
from branespace.data_layer.oracle.database.statements import rows as native_rows
from branespace.data_layer.oracle.substrate.events import OracleEventStore, _event
from branespace.kernel.domain.governance.remote_channels import (
    CHANNEL_EVENT_SOURCE,
    require_identity,
)


class OracleRemoteChannelRecords:
    def __init__(self, connection, transactions):
        self._connection = connection
        self._transactions = transactions

    def latest(self, record_id):
        require_identity(record_id)
        row = native_row(
            self._connection,
            "SELECT * FROM events WHERE source=:1 AND (JSON_VALUE(payload_json, '$.record_id.stringOnly()' "
            "RETURNING VARCHAR2(4000)))=:2 ORDER BY sequence DESC FETCH FIRST 1 ROWS ONLY",
            (CHANNEL_EVENT_SOURCE, record_id),
        )
        return None if row is None else _event(row)

    def event(self, event_id):
        return OracleEventStore(self._connection, self._transactions).get_event(event_id)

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
        row = native_row(
            self._connection,
            "SELECT * FROM events WHERE source=:1 AND event_type IN (:2,:3,:4) AND "
            "(JSON_VALUE(payload_json, '$.preset_id.stringOnly()' RETURNING VARCHAR2(4000)))=:5 ORDER BY "
            "sequence DESC FETCH FIRST 1 ROWS ONLY",
            (source, created, replaced, deleted, profile_id),
        )
        event = None if row is None else _event(row)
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
        rows = native_rows(
            self._connection,
            "SELECT e.* FROM events e WHERE e.source=:1 AND (JSON_VALUE(e.payload_json, "
            "'$.kind.stringOnly()' RETURNING VARCHAR2(4000)))='route' AND (JSON_VALUE(e.payload_json, "
            "'$.value.state.stringOnly()' RETURNING VARCHAR2(4000)))='enabled' AND "
            "(JSON_VALUE(e.payload_json, '$.value.configuration.plugin_id.stringOnly()' RETURNING "
            "VARCHAR2(4000)))=:2 AND (JSON_VALUE(e.payload_json, "
            "'$.value.configuration.account_id.stringOnly()' RETURNING VARCHAR2(4000)))=:3 AND "
            "(JSON_VALUE(e.payload_json, '$.value.configuration.chat_id.stringOnly()' RETURNING "
            "VARCHAR2(4000)))=:4 AND NOT EXISTS (SELECT 1 FROM events later WHERE later.source=e.source AND"
            " (JSON_VALUE(later.payload_json, '$.record_id.stringOnly()' RETURNING "
            "VARCHAR2(4000)))=(JSON_VALUE(e.payload_json, '$.record_id.stringOnly()' RETURNING "
            "VARCHAR2(4000))) AND later.sequence>e.sequence) FETCH FIRST 2 ROWS ONLY",
            (CHANNEL_EVENT_SOURCE, plugin_id, account_id, chat_id),
        )
        if len(rows) > 1:
            raise ValueError("channel_destination_ambiguous")
        return None if not rows else _event(rows[0])

    def route_events(self, *, limit=50, before=None):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("invalid_channel_page_limit")
        if before is not None and (type(before) is not int or before < 1):
            raise ValueError("invalid_channel_page_cursor")
        rows = native_rows(
            self._connection,
            "SELECT e.* FROM events e WHERE e.source=:1 AND (JSON_VALUE(e.payload_json, "
            "'$.kind.stringOnly()' RETURNING VARCHAR2(4000)))='route' AND (:2 IS NULL OR e.sequence < :3) "
            "AND NOT EXISTS (SELECT 1 FROM events later WHERE later.source=e.source AND "
            "(JSON_VALUE(later.payload_json, '$.record_id.stringOnly()' RETURNING "
            "VARCHAR2(4000)))=(JSON_VALUE(e.payload_json, '$.record_id.stringOnly()' RETURNING "
            "VARCHAR2(4000))) AND later.sequence>e.sequence) ORDER BY e.sequence DESC FETCH FIRST :4 ROWS "
            "ONLY",
            (CHANNEL_EVENT_SOURCE, before, before, limit),
        )
        return tuple(_event(row) for row in rows)
