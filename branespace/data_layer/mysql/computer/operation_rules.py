"""Native operation projection coherence; canonical domain transitions own meaning."""

from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SequentialRunComputerOperationRecord,
    validate_sequential_run_computer_operation_record_payload,
)
from branespace.kernel.ports.agents.sequential_computer_executions import (
    ComputerExecutionPhysicalResourceReservation,
    SequentialRunComputerExecutionPersistenceError,
)


def unavailable():
    raise SequentialRunComputerExecutionPersistenceError("Computer operation is unavailable.")


def revalidate(value):
    if type(value) is not SequentialRunComputerOperationRecord:
        unavailable()
    try:
        exact = SequentialRunComputerOperationRecord(
            validate_sequential_run_computer_operation_record_payload(value.payload)
        )
    except TypeError, ValueError:
        unavailable()
    if exact != value:
        unavailable()
    return exact


def reservation_for(operation):
    value = operation.payload
    return ComputerExecutionPhysicalResourceReservation(
        value["physical_resource_lock_id"],
        value["schema_id"],
        value["operation_id"],
        value["created_at"],
    )


def require_live_parents(operation, *, delegation, job, run, move, intent_event):
    if any(value is None for value in (delegation, job, run, move)):
        unavailable()
    value, authority = (operation.payload, delegation.scope.payload)
    if (
        delegation.state.value not in {"active", "exhausted"}
        or delegation.active_operation_id != operation.operation_id
        or delegation.allowance_reserved != value["allowance_ordinal"]
        or (delegation.next_allowance_ordinal != value["allowance_ordinal"] + 1)
        or (delegation.delegation_scope_digest != value["delegation_scope_digest"])
        or any(
            value[key] != authority[key]
            for key in (
                "invocation_id",
                "job_id",
                "run_id",
                "delegation_id",
                "physical_resource_lock_id",
                "policy_digest",
                "limits_digest",
                "plan_commitment",
            )
        )
        or (value["binding_digest"] != authority["computer_binding_digest"])
        or (job.id != value["job_id"])
        or (job.job_type != "agent.run.v1")
        or (job.state.value != "running")
        or (run.job_id != job.id)
        or (run.id != value["run_id"])
        or (run.state.value != "running")
        or (move.id != value["move_id"])
        or (move.run_id != run.id)
        or (move.sequence != value["move_sequence"])
        or (move.move_type != "agent.run.computer_execution.v1")
        or (move.state.value != "running")
        or (intent_event.actor_id != job.payload.get("agent_provider_plugin_id"))
    ):
        unavailable()
