"""Live, exact-command consent for one Web presenter and one Run."""

import hmac
from dataclasses import dataclass
from secrets import token_bytes

from branespace.app.services.governance.local_access.web_shell_presenter import (
    WebShellPresenterSessionBinding,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalState,
    validate_sequential_computer_operation_approval_plan_delegation,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.events import Event

REQUEST_TARGET = "computer_operation_for_request"
_CONSENT_EVENT = "kernel.sequential_computer.request_approval"


@dataclass(frozen=True, slots=True, repr=False)
class CommandConsent:
    presenter: WebShellPresenterSessionBinding
    event: Event


class RequestCommandConsents:
    def __init__(self):
        self._key = token_bytes(32)
        self._choices: dict[bytes, CommandConsent] = {}

    def _identity(self, packet):
        plan = packet.plan.payload
        request = plan["request"]
        value = {
            key: plan[key]
            for key in (
                "invocation_id",
                "job_id",
                "run_id",
                "worker_generation_id",
                "delegation_id",
                "predicate_ordinal",
                "resource_reference",
                "principal_class",
                "computer_output_flow_id",
                "presenter_session_id",
            )
        }
        value.update(
            contract=packet.plan.contract_id,
            executable=request["executable"],
            arguments=list(request["arguments"]),
            cwd=request["cwd"],
        )
        return hmac.digest(self._key, canonical_json_bytes(value), "sha256")

    def remember(self, packet, *, presenter, event):
        self._choices[self._identity(packet)] = CommandConsent(presenter, event)

    def find(self, packet, *, presenter):
        if self._choices:
            consent = self._choices.get(self._identity(packet))
            if consent is not None and consent.presenter == presenter:
                return consent
        return None

    def clear(self):
        self._choices.clear()


def require_consumed_consent(storage, consent, packet, *, plan_presenter_expiry):
    event = consent.event
    source = storage.sequential_computer_approvals.get_by_id(event.payload["approval_id"])
    plan = packet.plan.payload
    delegation = storage.sequential_delegations.get(plan["delegation_id"])
    validate_sequential_computer_operation_approval_plan_delegation(
        packet.plan,
        delegation=delegation,
        presenter_session_expires_at=plan_presenter_expiry,
    )
    if (
        storage.events.get_event(event.id) != event
        or source is None
        or source.state is not SequentialComputerOperationApprovalState.CONSUMED
        or source.payload["approval_plan_commitment"] != event.payload["approval_plan_commitment"]
        or source.approval_id == plan["approval_id"]
        or source.payload["callback_ordinal"] >= plan["callback_ordinal"]
        or any(
            source.payload[key] != plan[key]
            for key in (
                "run_id",
                "job_id",
                "invocation_id",
                "worker_generation_id",
                "presenter_session_id",
                "delegation_id",
                "predicate_ordinal",
            )
        )
    ):
        raise ValueError("The original command approval could not be confirmed.")


def append_command_consent(storage, scope, packet, *, presenter, source=None):
    plan = packet.plan.payload
    return storage.events.append_in_current_transaction(
        scope=scope,
        event_type=_CONSENT_EVENT,
        actor_id=presenter.actor_id,
        source="kernel.sequential_computer",
        payload={
            "schema_version": 1,
            "run_id": plan["run_id"],
            "approval_id": plan["approval_id"],
            "approval_plan_commitment": packet.approval_plan_commitment,
            "presenter_session_id": presenter.presenter_session_id,
            "decision": "remember" if source is None else "reuse",
            "source_event_id": None if source is None else source.event.id,
        },
    )
