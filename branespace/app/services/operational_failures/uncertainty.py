"""Metadata-only observations and exact proof reads for uncertain MCP requests.

The invocation journal remains the owner of execution truth. An inspection
neither calls the provider nor changes its Job, Run, Move, or credential custody.
"""

from branespace.data_layer.sqlite.agent_run_delegations.tool_invocations import (
    SQLiteToolInvocationStore,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.branes import RelationTargetType
from branespace.kernel.domain.substrate.operational_failures import (
    FailureEvidence,
    FailureObservation,
    RecoveryAction,
)

TOOL_OUTCOME_OPERATION = "mcp.tool.invoke.v1"
_RECONCILIATION_PAGE_SIZE = 100


def _record(connection, invocation_id):
    record = SQLiteToolInvocationStore(connection, transactions=SQLiteUnitOfWork(connection)).get(
        invocation_id
    )
    if record is None or record.reservation.approval.payload["source_class"] != "remote_mcp":
        raise ValueError("operational_tool_evidence_unavailable")
    return record


def _evidence(record):
    reservation = record.reservation.payload
    approval = record.reservation.approval.payload
    values = (
        FailureEvidence(
            RelationTargetType.BRANE, reservation["invocation_id"], str(record.revision)
        ),
        FailureEvidence(RelationTargetType.JOB, approval["job_id"]),
        FailureEvidence(RelationTargetType.RUN, approval["run_id"]),
        FailureEvidence(RelationTargetType.MOVE, reservation["move_id"]),
        FailureEvidence(RelationTargetType.EVENT, record.reservation_event_id),
    )
    return values + tuple(
        FailureEvidence(RelationTargetType.EVENT, event_id)
        for event_id in (record.dispatch_event_id, record.settlement_event_id)
        if event_id is not None
    )


def report_unknown_tool(*, home, connection, invocation_id):
    """Report a caught uncertain return using only its exact canonical metadata."""
    from branespace.app.services.operational_failures import commands

    try:
        record = _record(connection, invocation_id)
        return commands.record_observation(home, _observation(record), connection=connection)
    except Exception:
        commands.mark_reporting_unavailable(home)
        return None


def _observation(record):
    invocation_id = record.reservation.payload["invocation_id"]
    approval = record.reservation.approval.payload
    plugin_id = approval["provider"]["provider_plugin_id"]
    return FailureObservation(
        problem_key="mcp:" + invocation_id,
        plugin_id=plugin_id,
        operation=TOOL_OUTCOME_OPERATION,
        scope_id=invocation_id,
        diagnostic_code="tool_outcome_unknown",
        evidence=_evidence(record),
        actions=(
            RecoveryAction(
                action_id="check_request_outcome",
                capability_id="operational.recovery.inspect.v1",
                plugin_id=plugin_id,
                binding_id=approval["saved_profile_tool_binding_digest"],
                target_id=invocation_id,
                label_key="check_request_outcome",
                mode="reconcile",
                expected_revision=record.revision,
            ),
        ),
        outcome="outcome_unknown",
    )


def reconcile_existing_tool_failures(home):
    """Observe retained dispatch uncertainty once before this host starts work.

    A failed/incomplete scan propagates to startup's completeness gate. It must
    not settle the invocation, close credential custody, or enter a provider.
    """
    from .commands import operational_connection, service_for_connection

    with operational_connection(home) as connection:
        service, transactions, _ = service_for_connection(connection)
        journal = SQLiteToolInvocationStore(connection, transactions=transactions)
        after = ""
        while True:
            records = journal.list_remote_dispatches(
                after_invocation_id=after, limit=_RECONCILIATION_PAGE_SIZE
            )
            for record in records:
                if record.settlement is not None:
                    continue
                with transactions.transaction() as scope:
                    # A concurrent owner may have settled after the page read.
                    current = _record(connection, record.reservation.payload["invocation_id"])
                    if current.settlement is None:
                        service.observe_failure(_observation(current), scope=scope)
            if len(records) < _RECONCILIATION_PAGE_SIZE:
                return
            after = records[-1].reservation.payload["invocation_id"]


def _bound_record(*, connection, action):
    record = _record(connection, action.target_id)
    approval = record.reservation.approval.payload
    if (
        action.action_id != "check_request_outcome"
        or action.capability_id != "operational.recovery.inspect.v1"
        or action.plugin_id != approval["provider"]["provider_plugin_id"]
        or action.binding_id != approval["saved_profile_tool_binding_digest"]
        or action.expected_revision > record.revision
        or action.mode != "reconcile"
    ):
        raise ValueError("operational_tool_binding_changed")
    return record


def tool_recovery_binding(*, connection, action):
    """Return the original activation fences for the command's currentness gate."""
    provider = _bound_record(connection=connection, action=action).reservation.approval.payload[
        "provider"
    ]
    return (
        provider["provider_plugin_id"],
        provider["activated_manifest_digest"],
        provider["runtime_artifact_revision"],
    )


def inspect_tool_outcome(*, connection, failure, action):
    """An exact journal settlement is proof; unrelated availability is never proof."""
    record = _bound_record(connection=connection, action=action)
    observation = failure.observation
    if (
        observation.problem_key != "mcp:" + action.target_id
        or observation.scope_id != action.target_id
        or observation.plugin_id != action.plugin_id
        or observation.operation != TOOL_OUTCOME_OPERATION
        or action not in observation.actions
    ):
        raise ValueError("operational_tool_evidence_changed")
    return record.settlement is not None, _evidence(record)
