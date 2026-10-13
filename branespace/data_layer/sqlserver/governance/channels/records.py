from __future__ import annotations

from branespace.data_layer.sqlserver.database.statements import row as native_row
from branespace.data_layer.sqlserver.database.statements import rows as native_rows
from branespace.data_layer.sqlserver.substrate.events import SQLServerEventStore, _event
from branespace.kernel.domain.governance.remote_channels import (
    CHANNEL_EVENT_SOURCE,
    require_identity,
)


class SQLServerRemoteChannelRecords:
    def __init__(self, connection, transactions):
        self._connection = connection
        self._transactions = transactions

    def latest(self, record_id):
        require_identity(record_id)
        row = native_row(
            self._connection,
            (
                "SELECT * FROM events WHERE source=%(1)s AND (CASE WHEN "
                "(LEN((([__core__].core_json_scalar(payload_json,N'$',N'record_id',N'1') "
                "COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=4000 THEN "
                "([__core__].core_json_scalar(payload_json,N'$',N'record_id',N'1') COLLATE "
                "Latin1_General_100_BIN2_UTF8) END)=%(2)s ORDER BY sequence DESC OFFSET 0 ROWS "
                "FETCH NEXT 1 ROWS ONLY"
            ),
            (CHANNEL_EVENT_SOURCE, record_id),
        )
        return None if row is None else _event(row)

    def event(self, event_id):
        return SQLServerEventStore(self._connection, self._transactions).get_event(event_id)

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
                "SELECT * FROM events WHERE source=%(1)s AND event_type IN (%(2)s,%(3)s,%(4)s) "
                "AND (CASE WHEN (LEN((([__core__].core_json_scalar(payload_json,N'$',N'preset_i"
                "d',N'1') COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=4000 THEN "
                "([__core__].core_json_scalar(payload_json,N'$',N'preset_id',N'1') COLLATE "
                "Latin1_General_100_BIN2_UTF8) END)=%(5)s ORDER BY sequence DESC OFFSET 0 ROWS "
                "FETCH NEXT 1 ROWS ONLY"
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
                "SELECT TOP (2) e.* FROM events e WHERE e.source=%(1)s AND (CASE WHEN "
                "(LEN((([__core__].core_json_scalar(e.payload_json,N'$',N'kind',N'1') COLLATE "
                "Latin1_General_100_BIN2_UTF8))+N'#')-1)<=4000 THEN "
                "([__core__].core_json_scalar(e.payload_json,N'$',N'kind',N'1') COLLATE "
                "Latin1_General_100_BIN2_UTF8) END)='route' AND (CASE WHEN "
                "(LEN((([__core__].core_json_scalar(e.payload_json,N'$.value',N'state',N'1') "
                "COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=4000 THEN "
                "([__core__].core_json_scalar(e.payload_json,N'$.value',N'state',N'1') COLLATE "
                "Latin1_General_100_BIN2_UTF8) END)='enabled' AND (CASE WHEN "
                "(LEN((([__core__].core_json_scalar(e.payload_json,N'$.value.configuration',N'p"
                "lugin_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=4000 THEN "
                "([__core__].core_json_scalar(e.payload_json,N'$.value.configuration',N'plugin_"
                "id',N'1') COLLATE Latin1_General_100_BIN2_UTF8) END)=%(2)s AND (CASE WHEN "
                "(LEN((([__core__].core_json_scalar(e.payload_json,N'$.value.configuration',N'a"
                "ccount_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=4000 THEN "
                "([__core__].core_json_scalar(e.payload_json,N'$.value.configuration',N'account"
                "_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8) END)=%(3)s AND (CASE WHEN "
                "(LEN((([__core__].core_json_scalar(e.payload_json,N'$.value.configuration',N'c"
                "hat_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=4000 THEN "
                "([__core__].core_json_scalar(e.payload_json,N'$.value.configuration',N'chat_id"
                "',N'1') COLLATE Latin1_General_100_BIN2_UTF8) END)=%(4)s AND NOT EXISTS "
                "(SELECT 1 FROM events later WHERE later.source=e.source AND (CASE WHEN "
                "(LEN((([__core__].core_json_scalar(later.payload_json,N'$',N'record_id',N'1') "
                "COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=4000 THEN "
                "([__core__].core_json_scalar(later.payload_json,N'$',N'record_id',N'1') "
                "COLLATE Latin1_General_100_BIN2_UTF8) END)=(CASE WHEN "
                "(LEN((([__core__].core_json_scalar(e.payload_json,N'$',N'record_id',N'1') "
                "COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=4000 THEN "
                "([__core__].core_json_scalar(e.payload_json,N'$',N'record_id',N'1') COLLATE "
                "Latin1_General_100_BIN2_UTF8) END) AND later.sequence>e.sequence) "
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
                "SELECT e.* FROM events e WHERE e.source=%(1)s AND (CASE WHEN "
                "(LEN((([__core__].core_json_scalar(e.payload_json,N'$',N'kind',N'1') COLLATE "
                "Latin1_General_100_BIN2_UTF8))+N'#')-1)<=4000 THEN "
                "([__core__].core_json_scalar(e.payload_json,N'$',N'kind',N'1') COLLATE "
                "Latin1_General_100_BIN2_UTF8) END)='route' AND (%(2)s IS NULL OR e.sequence < "
                "%(3)s) AND NOT EXISTS (SELECT 1 FROM events later WHERE later.source=e.source "
                "AND (CASE WHEN (LEN((([__core__].core_json_scalar(later.payload_json,N'$',N're"
                "cord_id',N'1') COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=4000 THEN "
                "([__core__].core_json_scalar(later.payload_json,N'$',N'record_id',N'1') "
                "COLLATE Latin1_General_100_BIN2_UTF8) END)=(CASE WHEN "
                "(LEN((([__core__].core_json_scalar(e.payload_json,N'$',N'record_id',N'1') "
                "COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=4000 THEN "
                "([__core__].core_json_scalar(e.payload_json,N'$',N'record_id',N'1') COLLATE "
                "Latin1_General_100_BIN2_UTF8) END) AND later.sequence>e.sequence) ORDER BY "
                "e.sequence DESC OFFSET 0 ROWS FETCH NEXT %(4)s ROWS ONLY"
            ),
            (CHANNEL_EVENT_SOURCE, before, before, limit),
        )
        return tuple(_event(row) for row in rows)
