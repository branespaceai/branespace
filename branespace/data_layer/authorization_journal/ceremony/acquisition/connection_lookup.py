"""Canonical OAuth reservation coordinates shared by discovery and catalog reads."""

from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
    OPERATION_EVENT_SOURCE,
    OPERATION_RESERVED_EVENT,
    replay_operation_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    parse_protocol_json,
)


def reservation_sql(dialect, kind, connection, nested_connection, *, ids_only=False):
    def field(nested):
        path = "$.operation_record.connection_id" if nested else "$.connection_id"
        if dialect == "sqlite":
            return f"json_extract(payload_json, '{path}')"
        if dialect == "postgresql":
            operator = "#>>'{operation_record,connection_id}'" if nested else "->>'connection_id'"
            return f'(payload_json::jsonb{operator}) COLLATE "C"'
        if dialect == "oracle":
            return f"JSON_VALUE(payload_json, '{path}.stringOnly()' RETURNING VARCHAR2(4000))"
        if dialect == "mysql":
            member = f"JSON_EXTRACT(payload_json, '{path}')"
            string = (
                f"CASE WHEN (JSON_TYPE({member}) COLLATE utf8mb4_0900_bin)='STRING' "
                f"THEN (JSON_UNQUOTE({member}) COLLATE utf8mb4_0900_bin) END"
            )
            return f"(CASE WHEN CHAR_LENGTH({string})<=4000 THEN {string} END)"
        if dialect == "sqlserver":
            parent = "$.operation_record" if nested else "$"
            string = (
                f"([__core__].core_json_scalar(payload_json,N'{parent}',N'connection_id',N'1') "
                "COLLATE Latin1_General_100_BIN2_UTF8)"
            )
            return f"(CASE WHEN LEN(({string})+N'#')-1<=4000 THEN {string} END)"
        raise ValueError("Unsupported authorization storage dialect.")

    columns = "id" if ids_only else "*"
    return (
        f"SELECT {columns} FROM events WHERE event_type={kind} AND "
        f"({field(False)}={connection} OR {field(True)}={nested_connection})"
    )


def authorization_coordinate(rows, profile_id, event):
    selected = None
    for row in rows:
        fact = event(row)
        actor = (
            "ai.branespace.core.connections"
            if fact.payload.get("operation_kind") == "refresh"
            else "local.node.operator"
        )
        if (fact.event_type, fact.source, fact.actor_id) != (
            OPERATION_RESERVED_EVENT,
            OPERATION_EVENT_SOURCE,
            actor,
        ):
            raise AuthorizationCeremonyUnavailable
        operation = replay_operation_event(
            None,
            OPERATION_RESERVED_EVENT,
            parse_protocol_json(row["payload_json"].encode(), maximum_bytes=16384),
        ).record.payload
        if operation["authorization_profile_id"] == profile_id:
            if selected is not None and selected != operation["authorization_id"]:
                raise AuthorizationCeremonyUnavailable
            selected = operation["authorization_id"]
    return selected
