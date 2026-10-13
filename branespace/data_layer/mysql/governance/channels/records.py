from __future__ import annotations

from branespace.data_layer.mysql.database.statements import row as native_row
from branespace.data_layer.mysql.database.statements import rows as native_rows
from branespace.data_layer.mysql.substrate.events import MySQLEventStore, _event
from branespace.kernel.domain.governance.remote_channels import (
    CHANNEL_EVENT_SOURCE,
    require_identity,
)


class MySQLRemoteChannelRecords:
    def __init__(self, connection, transactions):
        self._connection = connection
        self._transactions = transactions

    def latest(self, record_id):
        require_identity(record_id)
        row = native_row(
            self._connection,
            (
                "SELECT * FROM events WHERE source=%(1)s AND ((CASE WHEN CHAR_LENGTH(CASE "
                "WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$.record_id')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.record_id')) COLLATE utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.record_id')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.record_id')) COLLATE utf8mb4_0900_bin) END END))=%(2)s ORDER BY "
                "sequence DESC LIMIT 1"
            ),
            (CHANNEL_EVENT_SOURCE, record_id),
        )
        return None if row is None else _event(row)

    def event(self, event_id):
        return MySQLEventStore(self._connection, self._transactions).get_event(event_id)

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
            (
                "SELECT * FROM events WHERE source=%(1)s AND event_type IN "
                "(%(2)s,%(3)s,%(4)s) AND ((CASE WHEN CHAR_LENGTH(CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.preset_id')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.preset_id')) COLLATE utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.preset_id')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.preset_id')) COLLATE utf8mb4_0900_bin) END END))=%(5)s ORDER BY "
                "sequence DESC LIMIT 1"
            ),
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
            (
                "SELECT e.* FROM events e WHERE e.source=%(1)s AND ((CASE WHEN "
                "CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.kind')) "
                "COLLATE utf8mb4_0900_bin)='STRING' THEN "
                "(JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.kind')) COLLATE "
                "utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.kind')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,"
                " '$.kind')) COLLATE utf8mb4_0900_bin) END END))='route' AND ((CASE WHEN "
                "CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, "
                "'$.value.state')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
                "(JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.value.state')) COLLATE "
                "utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.value.state')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,"
                " '$.value.state')) COLLATE utf8mb4_0900_bin) END END))='enabled' AND "
                "((CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, "
                "'$.value.configuration.plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' "
                "THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, "
                "'$.value.configuration.plugin_id')) COLLATE utf8mb4_0900_bin) END)<=4000 "
                "THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, "
                "'$.value.configuration.plugin_id')) COLLATE utf8mb4_0900_bin)='STRING' "
                "THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, "
                "'$.value.configuration.plugin_id')) COLLATE utf8mb4_0900_bin) END "
                "END))=%(2)s AND ((CASE WHEN CHAR_LENGTH(CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(e.payload_json, "
                "'$.value.configuration.account_id')) COLLATE utf8mb4_0900_bin)='STRING' "
                "THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, "
                "'$.value.configuration.account_id')) COLLATE utf8mb4_0900_bin) END)<=4000 "
                "THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, "
                "'$.value.configuration.account_id')) COLLATE utf8mb4_0900_bin)='STRING' "
                "THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, "
                "'$.value.configuration.account_id')) COLLATE utf8mb4_0900_bin) END "
                "END))=%(3)s AND ((CASE WHEN CHAR_LENGTH(CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.value.configuration.chat_id')) "
                "COLLATE utf8mb4_0900_bin)='STRING' THEN "
                "(JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, "
                "'$.value.configuration.chat_id')) COLLATE utf8mb4_0900_bin) END)<=4000 "
                "THEN CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, "
                "'$.value.configuration.chat_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
                "(JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, "
                "'$.value.configuration.chat_id')) COLLATE utf8mb4_0900_bin) END "
                "END))=%(4)s AND NOT EXISTS (SELECT 1 FROM events later WHERE "
                "later.source=e.source AND ((CASE WHEN CHAR_LENGTH(CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(later.payload_json, '$.record_id')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(later.payload_j"
                "son, '$.record_id')) COLLATE utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(later.payload_json, '$.record_id')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(later.payload_j"
                "son, '$.record_id')) COLLATE utf8mb4_0900_bin) END END))=((CASE WHEN "
                "CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, "
                "'$.record_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
                "(JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.record_id')) COLLATE "
                "utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.record_id')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,"
                " '$.record_id')) COLLATE utf8mb4_0900_bin) END END)) AND "
                "later.sequence>e.sequence) LIMIT 2"
            ),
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
            (
                "SELECT e.* FROM events e WHERE e.source=%(1)s AND ((CASE WHEN "
                "CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.kind')) "
                "COLLATE utf8mb4_0900_bin)='STRING' THEN "
                "(JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.kind')) COLLATE "
                "utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.kind')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,"
                " '$.kind')) COLLATE utf8mb4_0900_bin) END END))='route' AND (%(2)s IS "
                "NULL OR e.sequence < %(3)s) AND NOT EXISTS (SELECT 1 FROM events later "
                "WHERE later.source=e.source AND ((CASE WHEN CHAR_LENGTH(CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(later.payload_json, '$.record_id')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(later.payload_j"
                "son, '$.record_id')) COLLATE utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(later.payload_json, '$.record_id')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(later.payload_j"
                "son, '$.record_id')) COLLATE utf8mb4_0900_bin) END END))=((CASE WHEN "
                "CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(e.payload_json, "
                "'$.record_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
                "(JSON_UNQUOTE(JSON_EXTRACT(e.payload_json, '$.record_id')) COLLATE "
                "utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(e.payload_json, '$.record_id')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,"
                " '$.record_id')) COLLATE utf8mb4_0900_bin) END END)) AND "
                "later.sequence>e.sequence) ORDER BY e.sequence DESC LIMIT %(4)s"
            ),
            (CHANNEL_EVENT_SOURCE, before, before, limit),
        )
        return tuple(_event(row) for row in rows)
