"""Bounded queue consumer; the human session owner retains its own token."""

import re
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator

from branespace.kernel.domain.agents.presets.composition_presets import (
    validate_preset_id,
    validate_preset_revision,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnAttachment,
    validate_agent_session_turn_attachments,
)
from branespace.kernel.domain.governance.scoped_permissions import validate_scope_digest
from branespace.kernel.domain.models.model_inference_authority import ModelInferenceAuthorityScope

from .client import ManagedClientError, _Response, _uuid

Revision = Annotated[int, Field(ge=1, le=2**63 - 1)]


class InputRecipient(_Response):
    conversation_id: str
    preset_id: str
    preset_revision: str
    model_authority_scope: dict
    recipient_digest: str

    _id = field_validator("conversation_id")(_uuid)
    _preset = field_validator("preset_id")(validate_preset_id)
    _revision = field_validator("preset_revision")(validate_preset_revision)

    @model_validator(mode="after")
    def coherent(self):
        scope = ModelInferenceAuthorityScope.from_payload(self.model_authority_scope)
        if self.recipient_digest != scope.digest:
            raise ValueError("Invalid displayed recipient.")
        return self


class InputMetadata(_Response):
    input_id: str
    conversation_id: str
    revision: Revision
    state: Literal["pending", "dispatching", "running", "held", "removed", "completed"]
    position: Revision
    turn_id: str | None
    reason: (
        Literal[
            "turn_failed",
            "turn_cancelled",
            "turn_outcome_unknown",
            "prepared_refused",
            "acceptance_unknown",
        ]
        | None
    )
    node_id: str
    enrollment_event_id: str

    _ids = field_validator("input_id", "conversation_id", "node_id", "enrollment_event_id")(_uuid)

    @field_validator("turn_id")
    @classmethod
    def turn(cls, value):
        return None if value is None else _uuid(value)


class InputControl(_Response):
    conversation_id: str
    revision: Annotated[int, Field(ge=0, le=2**63 - 1)]
    paused: bool
    reviewed_turn_id: str | None

    _id = field_validator("conversation_id")(_uuid)

    @field_validator("reviewed_turn_id")
    @classmethod
    def turn(cls, value):
        return None if value is None else _uuid(value)


class InputPage(_Response):
    control: InputControl
    inputs: Annotated[list[InputMetadata], Field(max_length=16)]
    active_turn_id: str | None

    @field_validator("active_turn_id")
    @classmethod
    def active(cls, value):
        return None if value is None else _uuid(value)

    @model_validator(mode="after")
    def coherent(self):
        if len({item.input_id for item in self.inputs}) != len(self.inputs) or any(
            item.conversation_id != self.control.conversation_id for item in self.inputs
        ):
            raise ValueError("Invalid queue metadata.")
        return self


class InputCommand(_Response):
    preset_id: str
    preset_revision: str
    text_blocks: Annotated[list[str], Field(min_length=1, max_length=64)]
    attachments: list[dict] = Field(default_factory=list, max_length=8, exclude_if=lambda v: not v)
    attachment_egress_confirmed: bool = Field(default=False, exclude_if=lambda v: not v)
    attachment_recipient_digest: str | None = Field(default=None, exclude_if=lambda v: v is None)

    def attachment_selections(self):
        values = validate_agent_session_turn_attachments(
            tuple(AgentSessionTurnAttachment(**item) for item in self.attachments),
            attachment_egress_confirmed=self.attachment_egress_confirmed,
        )
        if len({item.artifact_version_id for item in values}) != len(values):
            raise ValueError("Duplicate attachment version.")
        if values:
            validate_scope_digest(self.attachment_recipient_digest)
        elif self.attachment_recipient_digest is not None:
            raise ValueError("Recipient requires selected material.")
        return values

    @model_validator(mode="after")
    def exact_material(self):
        self.attachment_selections()
        return self

    _preset = field_validator("preset_id")(validate_preset_id)
    _revision = field_validator("preset_revision")(validate_preset_revision)

    @field_validator("text_blocks")
    @classmethod
    def texts(cls, value):
        if (
            any(not text.strip() for text in value)
            or sum(len(text.encode("utf-8")) for text in value) > 16_384
        ):
            raise ValueError("Invalid text size.")
        return value


class InputCapture(_Response):
    input_id: str
    session_id: str
    store_id: str
    history_id: str
    context_id: Annotated[str, Field(min_length=1, max_length=128)]
    principal_id: str
    private_space_id: str
    node_id: str
    enrollment_event_id: str
    source_event_id: str
    source_event_sequence: Revision

    _ids = field_validator(
        "input_id",
        "session_id",
        "store_id",
        "history_id",
        "principal_id",
        "private_space_id",
        "node_id",
        "enrollment_event_id",
        "source_event_id",
    )(_uuid)


class InputDetail(_Response):
    input: InputMetadata
    command: InputCommand
    command_object_id: str
    request_digest: str
    event_id: str
    event_sequence: Revision
    capture: InputCapture

    _id = field_validator("event_id")(_uuid)

    @field_validator("command_object_id", "request_digest")
    @classmethod
    def digest(cls, value):
        if re.fullmatch(r"[a-f0-9]{64}", value) is None:
            raise ValueError("Invalid object digest.")
        return value

    @model_validator(mode="after")
    def coherent(self):
        if (
            self.input.input_id != self.capture.input_id
            or self.input.conversation_id != self.capture.session_id
            or self.input.node_id != self.capture.node_id
            or self.input.enrollment_event_id != self.capture.enrollment_event_id
        ):
            raise ValueError("Invalid captured input.")
        return self


class InputChanged(_Response):
    input: InputMetadata


class InputEnqueued(InputChanged):
    duplicate: bool


class InputNode(_Response):
    node_id: str
    node_revision: Revision
    enrollment_event_id: str

    _ids = field_validator("node_id", "enrollment_event_id")(_uuid)


class InputControlled(_Response):
    control: InputControl
    node: InputNode | None

    @model_validator(mode="after")
    def coherent(self):
        if (self.node is None) != self.control.paused:
            raise ValueError("Invalid queue control.")
        return self


class InputPromoted(_Response):
    input: InputMetadata
    # Exact assignment decoding belongs to ManagedExecutionClient's owner.
    accepted: dict


class ManagedQueueClient:
    def __init__(
        self,
        human,
        *,
        node_authorization=None,
        node_id=None,
        node_revision=None,
        new_work_guard=None,
        contextual=False,
    ):
        self._human = human
        self._node_authorization = node_authorization
        self._node_id, self._node_revision = node_id, node_revision
        self._new_work_guard = new_work_guard
        self._contextual = contextual

    def _node(self):
        if not callable(self._node_authorization):
            raise ManagedClientError("authentication_required")
        return self._node_authorization()

    def _node_fields(self):
        try:
            _uuid(self._node_id)
            if type(self._node_revision) is not int or not 1 <= self._node_revision < 2**63:
                raise ValueError
        except Exception:
            raise ManagedClientError("authentication_required") from None
        return {"node_id": self._node_id, "node_revision": self._node_revision}

    async def _request(
        self,
        method,
        conversation_id,
        response,
        *,
        input_id=None,
        action=None,
        body=None,
        node=False,
    ):
        try:
            _uuid(conversation_id)
            if input_id is not None:
                _uuid(input_id)
        except Exception:
            raise ManagedClientError("invalid_request") from None
        path = "/conversations/" + conversation_id + "/inputs"
        if input_id is not None:
            path += "/" + input_id
        if action is not None:
            path += "/" + action
        value = await self._human._queue_authenticated(
            method,
            path,
            response,
            body=body,
            node_authorization=self._node if node else None,
            new_work_guard=self._new_work_guard if action == "promote" else None,
            contextual=self._contextual,
        )
        observed = (
            value.conversation_id
            if isinstance(value, InputRecipient)
            else (
                value.control.conversation_id
                if isinstance(value, (InputPage, InputControlled))
                else value.input.conversation_id
            )
        )
        if observed != conversation_id or (
            input_id is not None and value.input.input_id != input_id
        ):
            raise ManagedClientError("outcome_unknown" if method == "POST" else "unavailable")
        return value

    async def list(self, conversation_id):
        return await self._request("GET", conversation_id, InputPage)

    async def recipient(self, conversation_id, *, preset_id, preset_revision):
        try:
            validate_preset_id(preset_id)
            validate_preset_revision(preset_revision)
            if not self._contextual:
                raise ValueError
        except Exception:
            raise ManagedClientError("invalid_request") from None
        result = await self._request(
            "GET",
            conversation_id,
            InputRecipient,
            action=f"recipient/{preset_id}/{preset_revision}",
        )
        if (result.preset_id, result.preset_revision) != (preset_id, preset_revision):
            raise ManagedClientError("unavailable")
        return result

    async def detail(self, conversation_id, input_id):
        result = await self._request("GET", conversation_id, InputDetail, input_id=input_id)
        configuration = self._human.configuration
        if (result.capture.store_id, result.capture.history_id) != (
            configuration.store_id,
            configuration.history_id,
        ):
            raise ManagedClientError("workspace_changed")
        return result

    async def enqueue(
        self,
        conversation_id,
        *,
        input_id,
        preset_id,
        preset_revision,
        text_blocks,
        attachments=(),
        attachment_egress_confirmed=False,
        attachment_recipient_digest=None,
    ):
        try:
            _uuid(input_id)
            command = InputCommand(
                preset_id=preset_id,
                preset_revision=preset_revision,
                text_blocks=list(text_blocks),
                attachments=list(attachments),
                attachment_egress_confirmed=attachment_egress_confirmed,
                attachment_recipient_digest=attachment_recipient_digest,
            )
            if command.attachments and not self._contextual:
                raise ValueError("Contextual queue contract is required.")
        except Exception:
            raise ManagedClientError("invalid_request") from None
        result = await self._request(
            "POST",
            conversation_id,
            InputEnqueued,
            body={
                "input_id": input_id,
                **self._node_fields(),
                **command.model_dump(),
            },
            node=True,
        )
        if result.input.input_id != input_id or result.input.node_id != self._node_id:
            raise ManagedClientError("outcome_unknown")
        return result

    async def edit(self, conversation_id, input_id, *, expected_revision, text_blocks):
        return await self._request(
            "POST",
            conversation_id,
            InputChanged,
            input_id=input_id,
            action="edit",
            body={"expected_revision": expected_revision, "text_blocks": list(text_blocks)},
        )

    async def reorder(self, conversation_id, input_id, *, expected_revision, direction):
        return await self._request(
            "POST",
            conversation_id,
            InputChanged,
            input_id=input_id,
            action="reorder",
            body={"expected_revision": expected_revision, "direction": direction},
        )

    async def remove(self, conversation_id, input_id, *, expected_revision):
        return await self._request(
            "POST",
            conversation_id,
            InputChanged,
            input_id=input_id,
            action="remove",
            body={"expected_revision": expected_revision},
        )

    async def control(self, conversation_id, *, expected_revision, paused):
        body = {"expected_revision": expected_revision, "paused": paused}
        if paused is False:
            body.update(self._node_fields())
        result = await self._request(
            "POST",
            conversation_id,
            InputControlled,
            action="control",
            body=body,
            node=paused is False,
        )
        if result.control.paused != paused or (
            not paused
            and (
                result.node.node_id != self._node_id
                or result.node.node_revision != self._node_revision
            )
        ):
            raise ManagedClientError("outcome_unknown")
        return result

    async def hold(self, conversation_id, input_id, *, expected_revision, reason):
        return await self._request(
            "POST",
            conversation_id,
            InputChanged,
            input_id=input_id,
            action="hold",
            body={"expected_revision": expected_revision, "reason": reason, **self._node_fields()},
            node=True,
        )

    async def promote(self, conversation_id, input_id, *, payload):
        return await self._request(
            "POST",
            conversation_id,
            InputPromoted,
            input_id=input_id,
            action="promote",
            body={**payload, **self._node_fields()},
            node=True,
        )
