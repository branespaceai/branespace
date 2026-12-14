"""Direct execution evidence over SQLServer canonical events and reservations."""

from __future__ import annotations

from branespace.data_layer.common.agent_custody.computer.direct_evidence import (
    list_quarantining_operations as _list_quarantining_operations,
)
from branespace.data_layer.common.agent_custody.computer.direct_evidence import (
    physical_resource_is_quarantined_for_preparation as _is_quarantined_for_preparation,
)
from branespace.data_layer.common.agent_custody.computer.direct_evidence import (
    quarantining_operation_for_physical_resource_lock as _quarantining_operation_for_lock,
)
from branespace.data_layer.common.agent_custody.computer.direct_evidence import (
    run_delegated_physical_resource_is_quarantined as _run_delegated_is_quarantined,
)
from branespace.data_layer.common.agent_custody.computer.direct_evidence import (
    validated_intent_fact as _validated_intent_fact,
)
from branespace.data_layer.sqlserver.computer.quarantine import SQLServerComputerQuarantineReader
from branespace.data_layer.sqlserver.database.statements import row as native_row
from branespace.kernel.domain.computer.executions.execution_operations import (
    ComputerExecutionOperationRecord,
)

_COMMON_RESERVATION_TABLE = "computer_execution_physical_resource_reservations"


class SQLServerDirectComputerEvidence(SQLServerComputerQuarantineReader):
    list_quarantining_operations = _list_quarantining_operations
    physical_resource_is_quarantined_for_preparation = _is_quarantined_for_preparation
    run_delegated_physical_resource_is_quarantined = _run_delegated_is_quarantined

    def physical_resource_has_operational_reservation(
        self, physical_resource_lock_id: str, *, excluded_operation_id: str | None = None
    ) -> bool:
        """Read the authoritative cross-profile operational reservation."""
        row = native_row(
            self._connection,
            (
                "SELECT operation_id FROM computer_execution_physical_resource_reservations "
                "WHERE physical_resource_lock_id = %(1)s"
            ),
            (physical_resource_lock_id,),
        )
        return row is not None and row["operation_id"] != excluded_operation_id

    def quarantining_operation_for_physical_resource_lock(
        self, physical_resource_lock_id: str, *, excluded_intent_event_id: str | None
    ) -> ComputerExecutionOperationRecord | None:
        def fetch_operation_row(intent_event_id: str):
            operation_row = native_row(
                self._connection,
                (
                    "SELECT schema_id, operation_id, profile_id, state, actor_id, "
                    "command_name, command_origin, authority_scope, challenge_id, "
                    "authority_id, authority_digest, binding_digest, policy_digest, "
                    "limits_digest, plan_commitment, physical_resource_lock_id, "
                    "request_schema_id, warning_id, http_idempotency_request_digest, "
                    "intent_event_id, terminal_event_id, provider_outcome, created_at, "
                    "updated_at FROM computer_execution_operations WHERE intent_event_id = "
                    "%(1)s"
                ),
                (intent_event_id,),
            )
            return operation_row

        return _quarantining_operation_for_lock(
            self,
            physical_resource_lock_id,
            excluded_intent_event_id=excluded_intent_event_id,
            fetch_operation_row=fetch_operation_row,
        )

    validated_intent_fact = _validated_intent_fact
