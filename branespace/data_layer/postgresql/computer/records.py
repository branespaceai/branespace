from __future__ import annotations

from collections.abc import Mapping

from branespace.data_layer.common.agent_custody.computer import execution_records
from branespace.data_layer.common.agent_custody.computer.execution_records import (
    _AUTHORITY_COLUMNS,
    _CHALLENGE_COLUMNS,
    _OPERATION_COLUMNS,
    _RUN_OPERATION_COLUMNS,
    _authority_from_row,
    _challenge_from_row,
    _require_uuid,
)
from branespace.data_layer.common.agent_custody.computer.execution_records import (
    _operation_from_row as _operation_from_row,
)
from branespace.data_layer.common.agent_custody.computer.execution_records import (
    _require_timestamp as _require_timestamp,
)
from branespace.data_layer.postgresql.substrate.events import _event
from branespace.kernel.domain.substrate.events import Event

# Keep the native store imports stable.
_payload_values = execution_records._payload_values
_revalidate_challenge = execution_records._revalidate_challenge
_revalidate_authority = execution_records._revalidate_authority
_revalidate_operation = execution_records._revalidate_operation
_require_sha256 = execution_records._require_sha256

_CHALLENGE_COLUMNS_SQL = ",\n                ".join(_CHALLENGE_COLUMNS)
_AUTHORITY_COLUMNS_SQL = ",\n                ".join(_AUTHORITY_COLUMNS)
_OPERATION_COLUMNS_SQL = ",\n                ".join(_OPERATION_COLUMNS)


class PostgreSQLComputerAdmissionReader:
    def __init__(self, connection):
        self._connection = connection

    def get_challenge(self, challenge_id):
        row = self._connection.execute(
            "SELECT "
            + _CHALLENGE_COLUMNS_SQL
            + " FROM computer_supervised_challenges WHERE challenge_id = %s",
            (_require_uuid("challenge_id", challenge_id),),
        ).fetchone()
        return None if row is None else _challenge_from_row(row)

    def get_authority(self, authority_id):
        row = self._connection.execute(
            "SELECT "
            + _AUTHORITY_COLUMNS_SQL
            + " FROM computer_supervised_authorities WHERE authority_id = %s",
            (_require_uuid("authority_id", authority_id),),
        ).fetchone()
        return None if row is None else _authority_from_row(row)


_EVENT_COLUMNS_SQL = "sequence, id, event_type, actor_id, source, payload_json, created_at"


_RUN_OPERATION_COLUMNS_SQL = ", ".join(_RUN_OPERATION_COLUMNS)

decode_json = execution_records.decode_json
encode_canonical_json = execution_records.encode_canonical_json
_challenge_from_required_row = execution_records._challenge_from_required_row
_authority_from_required_row = execution_records._authority_from_required_row
_operation_from_required_row = execution_records._operation_from_required_row
_timestamp_value = execution_records._timestamp_value


def _canonical_event_from_row(
    row: Mapping[str, object],
    *,
    expected_event_id: str | None,
    expected_type: str,
    expected_actor_id: str | None,
    expected_source: str,
) -> Event:
    return execution_records._canonical_event_from_parsed(
        row,
        parse_event=_event,
        expected_event_id=expected_event_id,
        expected_type=expected_type,
        expected_actor_id=expected_actor_id,
        expected_source=expected_source,
    )


def _placeholders(columns: tuple[str, ...]) -> str:
    return ", ".join("%s" for _ in columns)
