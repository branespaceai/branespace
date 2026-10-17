"""Captured function-tool intent; values select work but confer no execution authority."""

import json
from dataclasses import asdict, dataclass
from uuid import UUID

from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AgentRunSequentialResponseConstructionSelection,
)
from branespace.kernel.domain.agents.inputs.ordinary import command_kind
from branespace.kernel.domain.agents.sessions.managed_input_content import ManagedInputCommand
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInputConflict
from branespace.kernel.domain.agents.sessions.session_run_limits import (
    SequentialConversationRunLimits,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnAttachment,
    validate_agent_session_turn_attachments,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes


@dataclass(frozen=True, slots=True)
class CapturedReadRequest:
    binding_id: str
    maximum_call_count: int
    arguments: tuple[bytes, ...]

    def __post_init__(self):
        if type(self.binding_id) is not str or str(UUID(self.binding_id)) != self.binding_id:
            raise PendingInputConflict("Captured binding identity is invalid.")
        if type(self.maximum_call_count) is not int or not 1 <= self.maximum_call_count <= 32:
            raise PendingInputConflict("Captured read call limit is invalid.")
        if type(self.arguments) is not tuple or not 1 <= len(self.arguments) <= 32:
            raise PendingInputConflict("Captured read arguments are invalid.")
        for raw in self.arguments:
            if type(raw) is not bytes or not 1 <= len(raw) <= 131_072:
                raise PendingInputConflict("Captured arguments exceed their bound.")
            value = json.loads(raw)
            if type(value) is not dict or canonical_json_bytes(value) != raw:
                raise PendingInputConflict("Captured arguments are not a canonical object.")

    @classmethod
    def from_payload(cls, value):
        if (
            type(value) is not dict
            or set(value) != {"binding_id", "maximum_call_count", "arguments"}
            or type(value["arguments"]) is not list
        ):
            raise PendingInputConflict("Captured read fields are invalid.")
        return cls(
            value["binding_id"],
            value["maximum_call_count"],
            tuple(canonical_json_bytes(v) for v in value["arguments"]),
        )

    def payload(self):
        return dict(
            binding_id=self.binding_id,
            maximum_call_count=self.maximum_call_count,
            arguments=[json.loads(raw) for raw in self.arguments],
        )


_OPTIONAL = ("attachments", "attachment_egress_confirmed", "read_requests", "response_construction")
_REQUIRED = {
    "preset_id",
    "expected_revision",
    "goal",
    "computer_allowance",
    "delegation_lifetime_seconds",
}


@dataclass(frozen=True, slots=True)
class FunctionToolCommand:
    preset_id: str
    expected_revision: str
    text_blocks: tuple[str, ...]
    computer_allowance: int
    delegation_lifetime_seconds: int
    attachments: tuple[AgentSessionTurnAttachment, ...] = ()
    attachment_egress_confirmed: bool = False
    read_requests: tuple[CapturedReadRequest, ...] = ()
    response_construction: AgentRunSequentialResponseConstructionSelection | None = None
    attachments_present: bool = False
    attachment_egress_confirmed_present: bool = False
    read_requests_present: bool = False
    response_construction_present: bool = False
    surface_present: bool = False
    authority_scope: str | None = None
    shell_origin: str | None = None
    presenter_session_id: str | None = None

    def __post_init__(self):
        ManagedInputCommand(self.preset_id, self.expected_revision, self.text_blocks)
        if len(self.text_blocks) > 32:
            raise PendingInputConflict("A captured command has at most 32 text blocks.")
        SequentialConversationRunLimits(self.computer_allowance, self.delegation_lifetime_seconds)
        if type(self.attachments) is not tuple:
            raise PendingInputConflict("Captured attachments are invalid.")
        validate_agent_session_turn_attachments(
            self.attachments, attachment_egress_confirmed=self.attachment_egress_confirmed
        )
        if len({v.artifact_version_id for v in self.attachments}) != len(self.attachments):
            raise PendingInputConflict("Captured attachment version is repeated.")
        for name in (*_OPTIONAL, "surface"):
            if type(getattr(self, name + "_present")) is not bool:
                raise PendingInputConflict("Captured field presence is invalid.")
        for name in _OPTIONAL:
            if getattr(self, name) not in (None, (), False) and not getattr(
                self, name + "_present"
            ):
                raise PendingInputConflict("Captured optional value is absent.")
        if (
            type(self.read_requests) is not tuple
            or len(self.read_requests) > 32
            or any(type(v) is not CapturedReadRequest for v in self.read_requests)
        ):
            raise PendingInputConflict("Captured read requests are invalid.")
        if (
            sum(v.maximum_call_count for v in self.read_requests) > 32
            or sum(len(v.arguments) for v in self.read_requests) > 32
            or len(canonical_json_bytes([v.payload() for v in self.read_requests])) > 131_072
        ):
            raise PendingInputConflict("Captured read requests exceed their aggregate bound.")
        if (
            self.response_construction is not None
            and type(self.response_construction)
            is not AgentRunSequentialResponseConstructionSelection
        ):
            raise PendingInputConflict("Captured response selection is invalid.")
        for name, limit in (("authority_scope", 512), ("shell_origin", 2048)):
            value = getattr(self, name)
            if value is not None and (
                type(value) is not str or not value or "\0" in value or len(value.encode()) > limit
            ):
                raise PendingInputConflict("Captured surface value is invalid.")
        if self.presenter_session_id is not None and (
            type(self.presenter_session_id) is not str
            or str(UUID(self.presenter_session_id)) != self.presenter_session_id
        ):
            raise PendingInputConflict("Captured presenter identity is invalid.")
        if not self.surface_present and any(
            v is not None
            for v in (self.authority_scope, self.shell_origin, self.presenter_session_id)
        ):
            raise PendingInputConflict("Captured surface is absent.")

    @classmethod
    def from_payload(cls, value):
        if command_kind(value) != "function_tools":
            raise PendingInputConflict("A function-tool command is required.")
        body = value["submission"]
        if (
            not _REQUIRED <= set(body) <= _REQUIRED | set(_OPTIONAL)
            or type(body["goal"]) is not list
        ):
            raise PendingInputConflict("Function-tool submission fields are invalid.")
        if any(
            type(v) is not dict or set(v) != {"type", "text"} or v["type"] != "text"
            for v in body["goal"]
        ):
            raise PendingInputConflict("Captured text blocks are invalid.")
        if (
            type(body.get("attachments", [])) is not list
            or type(body.get("read_requests", [])) is not list
        ):
            raise PendingInputConflict("Captured collections are invalid.")
        surface = value.get("surface", {})
        if set(surface) - {"authority_scope", "shell_origin", "presenter_session_id"} or any(
            v is None for v in surface.values()
        ):
            raise PendingInputConflict("Captured surface fields are invalid.")
        selection = body.get("response_construction")
        return cls(
            body["preset_id"],
            body["expected_revision"],
            tuple(v["text"] for v in body["goal"]),
            body["computer_allowance"],
            body["delegation_lifetime_seconds"],
            attachments=tuple(AgentSessionTurnAttachment(**v) for v in body.get("attachments", [])),
            attachment_egress_confirmed=body.get("attachment_egress_confirmed", False),
            read_requests=tuple(
                CapturedReadRequest.from_payload(v) for v in body.get("read_requests", [])
            ),
            response_construction=None
            if selection is None
            else AgentRunSequentialResponseConstructionSelection(selection),
            **{name + "_present": name in body for name in _OPTIONAL},
            surface_present="surface" in value,
            **surface,
        )

    @classmethod
    def from_bytes(cls, raw):
        try:
            if type(raw) is not bytes or not 1 <= len(raw) <= 2_000_000:
                raise ValueError
            command = cls.from_payload(json.loads(raw))
            if canonical_json_bytes(command.payload()) != raw:
                raise ValueError
            return command
        except ValueError, TypeError, UnicodeError, RecursionError:
            raise PendingInputConflict("Function-tool command encoding is invalid.") from None

    def payload(self):
        body = dict(
            preset_id=self.preset_id,
            expected_revision=self.expected_revision,
            goal=[dict(type="text", text=text) for text in self.text_blocks],
            computer_allowance=self.computer_allowance,
            delegation_lifetime_seconds=self.delegation_lifetime_seconds,
        )
        if self.attachments_present:
            body["attachments"] = [asdict(v) for v in self.attachments]
        if self.attachment_egress_confirmed_present:
            body["attachment_egress_confirmed"] = self.attachment_egress_confirmed
        if self.read_requests_present:
            body["read_requests"] = [v.payload() for v in self.read_requests]
        if self.response_construction_present:
            body["response_construction"] = (
                None
                if self.response_construction is None
                else dict(self.response_construction.payload)
            )
        result = dict(family="function_tools", submission=body)
        if self.surface_present:
            result["surface"] = {
                name: getattr(self, name)
                for name in ("authority_scope", "shell_origin", "presenter_session_id")
                if getattr(self, name) is not None
            }
        return result
