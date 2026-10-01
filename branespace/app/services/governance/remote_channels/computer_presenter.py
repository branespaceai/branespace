"""Phone ceremony for the original computer approval CAS, never a caller Boolean."""

from contextlib import closing
from datetime import UTC, datetime

from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.approval import (
    _SequentialComputerOperationApprovalClassificationRequired,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.errors import (
    SequentialComputerOperationApprovalOutcomeUnknown,
    SequentialComputerOperationApprovalUnavailable,
)
from branespace.app.services.computer_executions.approvals.rendering import (
    quote_trusted_presenter_value,
)
from branespace.data_layer.sqlite.agents.delegations.computer_operation_approvals import (
    SQLiteSequentialComputerOperationApprovalStore,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalPacket,
    approve_sequential_computer_operation_approval,
    deny_sequential_computer_operation_approval,
    validate_sequential_computer_operation_approval_packet_record,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
)
from branespace.kernel.domain.governance.remote_channels import (
    RemoteActionBinding,
    RemoteChannelUnavailable,
    text_commitment,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

from .queries import _channel_authority
from .run import _RemoteTurnAuthority


class _RemoteComputerPresenter:
    def __init__(self, computer, identity):
        from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.resource_profile import (
            SequentialRunComputerResourcePreparation,
        )

        if type(computer) is not SequentialRunComputerResourcePreparation:
            raise RemoteChannelUnavailable("remote_computer_presenter_unavailable")
        remote = computer._remote_presenter_context_for_operation_approval()
        if (
            type(remote) is not _RemoteTurnAuthority
            or remote.presenter is None
            or remote.presenter.run_id != identity.run_id
        ):
            raise RemoteChannelUnavailable("remote_computer_presenter_unavailable")
        self.remote, self.identity = remote, identity

    @property
    def presenter_session_id(self):
        return self.remote.session.presenter_session_id

    def present(self, packet):
        remote, identity = self.remote, self.identity
        remote.require_current()
        plan = packet.plan.payload
        if plan.get("remote_channel") != remote.context or any(
            plan[key] != getattr(identity, key)
            for key in (
                "invocation_id",
                "job_id",
                "run_id",
                "delegation_id",
                "worker_generation_id",
            )
        ):
            raise SequentialComputerOperationApprovalUnavailable("remote computer review changed")
        review = _computer_review(packet)
        action = RemoteActionBinding(
            remote.route,
            remote.claimed.turn_id,
            identity.run_id,
            packet.plan.approval_id,
            text_commitment(review),
        )
        committed = False
        try:
            with closing(connect_existing_database(database_path(remote.home))) as connection:
                tx = SQLiteUnitOfWork(connection)
                approvals = SQLiteSequentialComputerOperationApprovalStore(
                    connection, transactions=tx
                )
                with tx.transaction() as scope:
                    remote.require_in_connection(connection)
                    current = approvals.get_by_id(packet.plan.approval_id)
                    if current is None or current.state.value != "prepared":
                        raise ValueError
                    validate_sequential_computer_operation_approval_packet_record(
                        current, packet=packet
                    )
                    event = _channel_authority(connection, tx).record_review(
                        action,
                        source_event_id=remote.claimed.accepted_event_id,
                        scope=scope,
                    )
                decision = remote.presenter.present(
                    operation_id=packet.plan.approval_id,
                    review=review,
                    deadline=plan["expires_at"],
                    source_event_id=event.id,
                )
                with tx.transaction() as scope:
                    remote.require_in_connection(connection)
                    current = approvals.access_by_id(
                        scope=scope,
                        approval_id=packet.plan.approval_id,
                        observed_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    )
                    if current is None or current.state.value != "prepared":
                        raise ValueError
                    proof = remote.presenter.computer_decision_proof(
                        connection,
                        tx,
                        scope,
                        approval=current,
                        packet=packet,
                        review=review,
                    )
                    transition = (
                        approve_sequential_computer_operation_approval
                        if decision.decision == "approve"
                        else deny_sequential_computer_operation_approval
                    )
                    replacement = transition(
                        current,
                        approval_id=current.approval_id,
                        approval_plan_commitment=packet.approval_plan_commitment,
                        presenter_nonce=plan["presenter_nonce"],
                        transitioned_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        _remote_proof=proof,
                    )
                    if (
                        approvals.compare_and_set(
                            scope=scope, expected=current, replacement=replacement
                        )
                        != replacement
                    ):
                        raise ValueError
                committed = True
                if approvals.get_by_id(current.approval_id) != replacement:
                    raise ValueError
        except TransactionOutcomeUnknownError:
            raise SequentialComputerOperationApprovalOutcomeUnknown(
                "remote computer decision outcome unknown"
            ) from None
        except Exception:
            error = (
                SequentialComputerOperationApprovalOutcomeUnknown
                if committed
                else SequentialComputerOperationApprovalUnavailable
            )
            raise error("remote computer decision unavailable") from None
        # The original ceremony re-reads/classifies the original CAS and mints
        # one-use T1 custody. It never receives an approval Boolean from here.
        raise _SequentialComputerOperationApprovalClassificationRequired


def _computer_review(packet):
    """The phone-sized review of the exact request (ADR-123/170), ASCII-escaped.

    Identities, nonces and commitments stay bound by the validated packet, the
    durable approval and the one-use code. The fixed text describes only the
    trusted-host contracts running as the current user, with output returned to
    the Agent's model; anything else is refused.
    """
    if (
        type(packet) is not SequentialComputerOperationApprovalPacket
        or SequentialComputerOperationApprovalPacket.from_payload(
            packet.payload, contract_id=packet.plan.contract_id
        )
        != packet
    ):
        raise SequentialComputerOperationApprovalUnavailable("remote computer review changed")
    plan, request = packet.plan.payload, packet.plan.request
    if (
        plan["principal_class"] != "current_user"
        or plan["computer_output_flow_id"] != SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID
        or request.contract_id
        not in (
            COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
        )
    ):
        raise SequentialComputerOperationApprovalUnavailable("remote computer review unavailable")

    def quoted(value):
        return quote_trusted_presenter_value(value).decode("ascii")

    return "\n".join(
        (
            "Approve this command?",
            "It runs as you on this computer without a sandbox. It can read, change or delete "
            "files and use the network, and its effects may not stop. Its output goes to the "
            "Agent's model.",
            "Command: " + quoted(request.executable),
            "Arguments: [" + ", ".join(quoted(item) for item in request.arguments) + "]",
            "Folder: " + quoted(request.cwd),
        )
    )


def require_remote_computer_approval(computer, *, transactions, scope, approval, packet):
    from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.resource_profile import (
        SequentialRunComputerResourcePreparation,
    )

    if (
        type(computer) is not SequentialRunComputerResourcePreparation
        or type(transactions) is not SQLiteUnitOfWork
    ):
        raise RemoteChannelUnavailable("remote_computer_approval_unavailable")
    remote = computer._remote_presenter_context_for_operation_approval()
    if type(remote) is not _RemoteTurnAuthority or remote.presenter is None:
        raise RemoteChannelUnavailable("remote_computer_approval_unavailable")
    remote.require_in_connection(transactions._connection)
    remote.presenter.computer_decision_proof(
        transactions._connection,
        transactions,
        scope,
        approval=approval,
        packet=packet,
        review=_computer_review(packet),
    )
