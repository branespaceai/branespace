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
from branespace.data_layer.sqlserver.database.statements import row as native_row
from branespace.data_layer.sqlserver.substrate.events import _event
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


class SQLServerComputerAdmissionReader:
    def __init__(self, connection):
        self._connection = connection

    def get_challenge(self, challenge_id):
        row = native_row(
            self._connection,
            (
                "SELECT schema_id, challenge_id, profile_id, state, actor_id, command_name, "
                "command_origin, authority_scope, presenter_id, approval_method, "
                "host_generation_id, resource_reference, physical_resource_lock_id, "
                "binding_digest, policy_digest, limits_digest, plan_commitment, fingerprint, "
                "request_schema_id, warning_id, issued_at, expires_at, state_changed_at, "
                "approved_at, consumed_at, authority_id, operation_id, invalidation_code FROM "
                "computer_supervised_challenges WHERE challenge_id = %(1)s"
            ),
            (_require_uuid("challenge_id", challenge_id),),
        )
        return None if row is None else _challenge_from_row(row)

    def get_authority(self, authority_id):
        row = native_row(
            self._connection,
            (
                "SELECT schema_id, authority_id, authority_form, actor_id, command_origin, "
                "authority_scope, presenter_id, approval_method, challenge_id, operation_id, "
                "host_generation_id, binding_digest, policy_digest, limits_digest, "
                "plan_commitment, approved_at, consumed_at, expires_at, authority_digest FROM "
                "computer_supervised_authorities WHERE authority_id = %(1)s"
            ),
            (_require_uuid("authority_id", authority_id),),
        )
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
