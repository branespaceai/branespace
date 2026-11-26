"""An exact local queue handoff, confined to trusted application composition."""

from collections.abc import Callable
from dataclasses import dataclass, field, replace

from branespace.app.services.agents.routing.request import routing_request
from branespace.app.services.agents.sessions.contracts.dtos import AgentSessionTurnSubmissionResult
from branespace.kernel.domain.agents.inputs.ordinary import selected_text_command
from branespace.kernel.domain.agents.inputs.tools import FunctionToolCommand
from branespace.kernel.domain.agents.routing.attempts import RoutingAttempt
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    PendingInput,
    PendingInputConflict,
)


class _LinkedSubmission(AgentSessionTurnSubmissionResult):
    """Host-only queue receipt; the wire result still contains just turn and duplicate."""

    __slots__ = ("_claim", "_route")

    def __init__(self, result, claim, route):
        super().__init__(turn=result.turn, duplicate=result.duplicate)
        object.__setattr__(
            self,
            "_claim",
            None
            if claim is None
            else (claim.session_id, claim.input_id, claim.revision, result.turn.turn_id),
        )
        object.__setattr__(self, "_route", route)

    def running_input_for(self, turn):
        """The accepting writer acknowledged exactly this dispatching-to-running revision."""
        if self._claim is not None:
            conversation, identity, previous_revision, turn_id = self._claim
            if (conversation, turn_id) == (turn.conversation_id, turn.turn_id):
                return identity, previous_revision + 1
        return None


def accepted_submission(result, claim, linked, *, route=None):
    if not (
        type(route) is RoutingAttempt
        and route.state == "submitted"
        and route.turn_id == result.turn.turn_id
        and route.session_id == result.turn.session_id
    ):
        route = None
    if (
        claim is None
        or linked is None
        or linked.state != "running"
        or linked.session_id != claim.session_id
        or linked.input_id != claim.input_id
        or linked.turn_id != result.turn.turn_id
        or linked.revision != claim.revision + 1
    ):
        claim = None
    return result if claim is None and route is None else _LinkedSubmission(result, claim, route)


def link_accepted_turn(store, record, turn):
    link = getattr(store, "link_accepted_turn", None)
    if callable(link):
        return link(record, turn)
    return store.advance(record, state="running", turn_id=turn.turn_id)


def _claim_command(store, expected):
    composed = getattr(store, "claim_command", None)
    if callable(composed):
        return composed(expected)
    current = store.require_claim(expected)
    return current, store.command(current)


@dataclass(frozen=True, slots=True)
class PersonalPendingInputAdmission:
    """Expected intent and live presenter callback, never standalone authority."""

    execution: object = field(repr=False, compare=False)
    record: PendingInput
    require_presenter: Callable[[object], object] = field(repr=False, compare=False)

    def require_routing(self, execution, context, *, request, idempotency_key):
        """Bind the queued command before reserving a router's disclosure."""
        if (
            self.execution is not execution
            or self.record.session_id != request["session_id"]
            or idempotency_key != "pending-input-" + self.record.input_id
        ):
            raise PendingInputConflict("Pending routing input differs from its owner.")
        verified = self.require_presenter(context.session)
        store = context.session.personal_inputs.bound(context.principal_scope, context.scope)
        record, command = _claim_command(store, self.record)
        if command["family"] != "routing":
            raise PendingInputConflict("Pending routing input has another command family.")
        body = dict(command["submission"])
        blocks = tuple(item["text"] for item in body.pop("goal"))
        if routing_request(
            session_id=record.session_id, text_blocks=blocks, **body
        ) != request or any(
            command["surface"].get(key) != verified.get(key)
            for key in ("authority_scope", "shell_origin")
        ):
            raise PendingInputConflict("Pending routing input differs from captured intent.")
        return store, record

    def require_submission_presenter(
        self,
        service,
        context,
        *,
        session_id,
        idempotency_key,
        origin,
        attachments,
        attachment_egress_confirmed,
    ):
        if (
            self.execution is not service._execution
            or self.record.session_id != session_id
            or origin != "local.http"
            or idempotency_key != "pending-input-" + self.record.input_id
            or attachments
            or attachment_egress_confirmed
        ):
            raise PendingInputConflict("Pending input admission differs from its owner.")
        # The accepting writer owns the current durable pairing read as well
        # as presenter liveness. A preliminary route observation cannot admit it.
        return self.require_presenter(context.session)

    def require_submission_claim(
        self,
        context,
        verified,
        *,
        preset_id,
        preset_revision,
        model_id,
        text_blocks,
        authority_scope,
    ):
        store = context.session.personal_inputs.bound(context.principal_scope, context.scope)
        record, command = _claim_command(store, self.record)
        captured = command["submission"]
        if (
            not selected_text_command(command)
            or captured.get("preset_id") != preset_id
            or captured.get("preset_revision") != preset_revision
            or captured.get("model_id") != model_id
            or captured.get("goal") != [{"type": "text", "text": text} for text in text_blocks]
            or command["surface"].get("authority_scope") != authority_scope
            or any(
                command["surface"].get(key) != verified.get(key)
                for key in ("authority_scope", "shell_origin")
            )
        ):
            raise PendingInputConflict("Pending input admission differs from its captured intent.")
        return store, record


def require_function_tool_input(
    context,
    *,
    request,
    roles,
    session_id,
    text_blocks,
    attachments,
    attachment_egress_confirmed,
    idempotency_key,
):
    """Bind a hosted worker's complete request to its canonical claimed input.

    The request is inert intent, not authority. Live Web roles and the selected
    accepting writer still own all permission and lifetime checks.
    """
    if type(request) is not FunctionToolCommand or roles is None:
        raise PendingInputConflict("Pending Agent request is invalid.")
    if (
        not idempotency_key.startswith("pending-input-")
        or request.preset_id != roles.profile.record.preset_id
        or request.expected_revision != roles.profile.record.revision
        or request.text_blocks != tuple(text_blocks)
        or request.attachments != attachments
        or request.attachment_egress_confirmed != attachment_egress_confirmed
        or request.computer_allowance != roles.computer.policy.payload["computer_allowance"]
        or request.delegation_lifetime_seconds
        != roles.computer.policy.payload["delegation_lifetime_seconds"]
        or request.authority_scope != roles._surface.authority_scope
        or request.shell_origin != roles._surface.shell_origin
        or request.presenter_session_id != roles._surface.presenter_session_id
    ):
        raise PendingInputConflict("Pending Agent request differs from its prepared owner.")
    store = context.session.personal_inputs.bound(context.principal_scope, context.scope)
    record = store.get(idempotency_key.removeprefix("pending-input-"))
    if record is None or record.session_id != session_id or record.mode != "queue":
        raise PendingInputConflict("Pending Agent input is unavailable.")
    record, command = _claim_command(store, record)
    captured = FunctionToolCommand.from_payload(command)

    def intent(command):
        # The endpoint supplies defaults for omitted optional fields. Presenter
        # rotation changes live proof, never the captured request or recipients.
        return replace(
            command,
            attachments_present=True,
            attachment_egress_confirmed_present=True,
            read_requests_present=True,
            response_construction_present=True,
            surface_present=True,
            presenter_session_id=None,
        )

    if intent(captured) != intent(request):
        raise PendingInputConflict("Pending Agent request differs from captured intent.")
    return store, record
