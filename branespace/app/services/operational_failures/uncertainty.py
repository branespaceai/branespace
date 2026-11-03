"""Metadata-only observations and exact proof reads for uncertain MCP requests.

The invocation journal remains the owner of execution truth. An inspection
neither calls the provider nor changes its Job, Run, Move, or credential custody.
"""

from branespace.kernel.domain.substrate.branes import RelationTargetType
from branespace.kernel.domain.substrate.operational_failures import (
    FailureEvidence,
    FailureObservation,
    RecoveryAction,
)

TOOL_OUTCOME_OPERATION = "mcp.tool.invoke.v1"
_RECONCILIATION_PAGE_SIZE = 100


def _record(invocation_id, *, journal):
    record = journal.get(invocation_id)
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


def report_unknown_tool(*, home, invocation_id, storage, expected_history, phase=None):
    """Report exact metadata; a supplied phase owns rollback and failure reporting."""
    from branespace.app.services.operational_failures import commands

    try:
        if expected_history is None:
            raise ValueError("operational_tool_storage_invalid")
        if phase is not None:
            from branespace.app.services.agents.runs.function_tools.execution.persistence import (
                RunStoragePhase,
            )

            if (
                type(phase) is not RunStoragePhase
                or phase.session is not storage
                or phase.owner.history != expected_history
                or phase.scope is None
            ):
                raise ValueError("operational_tool_storage_invalid")
            phase.require(scope=phase.scope)
        service, transactions, _ = commands.service_for_session(
            storage, expected_history=expected_history
        )
        if phase is not None:
            scope = phase.scope
            transactions.require_active(scope)
            record = _record(invocation_id, journal=storage.tool_invocations)
            return service.observe_failure(_observation(record), scope=scope)
        with transactions.transaction() as scope:
            record = _record(invocation_id, journal=storage.tool_invocations)
            return service.observe_failure(_observation(record), scope=scope)
    except Exception:
        if phase is not None:
            # Propagate through the callback owner so it cannot commit a partial
            # reporting write. Its caller marks failure after the boundary exits.
            raise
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


def reconcile_existing_tool_failures(*, storage_provider, expected_history=None):
    """Observe retained dispatch uncertainty once before this host starts work.

    A failed/incomplete scan propagates to startup's completeness gate. It must
    not settle the invocation, close credential custody, or enter a provider.
    """
    from .storage import operational_storage

    with operational_storage(provider=storage_provider, expected_history=expected_history) as owner:
        service, transactions, journal = owner.service, owner.transactions, owner.tools
        after = ""
        while True:
            # The journal owns the coherent page read. Release that snapshot
            # before observing, so another owner can finish its settlement.
            records = journal.list_remote_dispatches(
                after_invocation_id=after, limit=_RECONCILIATION_PAGE_SIZE
            )
            with owner.snapshot():
                pass  # Confirm the captured history before using the detached page.
            for record in records:
                if record.settlement is not None:
                    continue
                with transactions.transaction() as scope:
                    # A concurrent owner may have settled after the page read.
                    current = _record(record.reservation.payload["invocation_id"], journal=journal)
                    if current.settlement is None:
                        service.observe_failure(_observation(current), scope=scope)
            if len(records) < _RECONCILIATION_PAGE_SIZE:
                return
            after = records[-1].reservation.payload["invocation_id"]


def _bound_record(*, action, journal):
    record = _record(action.target_id, journal=journal)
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


def tool_recovery_binding(*, action, journal):
    """Return the original activation fences for the command's currentness gate."""
    provider = _bound_record(action=action, journal=journal).reservation.approval.payload[
        "provider"
    ]
    return (
        provider["provider_plugin_id"],
        provider["activated_manifest_digest"],
        provider["runtime_artifact_revision"],
    )


def inspect_tool_outcome(*, failure, action, journal):
    """An exact journal settlement is proof; unrelated availability is never proof."""
    record = _bound_record(action=action, journal=journal)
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
