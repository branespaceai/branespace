"""Exact ordinary conversation intent, including omitted fields and presenter context."""

import json
from dataclasses import asdict, dataclass
from uuid import UUID

from branespace.kernel.domain.agents.presets.composition_presets import (
    validate_preset_id,
    validate_preset_revision,
)
from branespace.kernel.domain.agents.sessions.managed_input_content import ManagedInputCommand
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInputConflict
from branespace.kernel.domain.agents.sessions.session_run_limits import (
    SequentialConversationRunLimits,
    captured_run_limits,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnAttachment,
    validate_agent_session_turn_attachments,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes

_OPTIONAL = (
    "model_id",
    "attachments",
    "attachment_egress_confirmed",
    "sequential_preset_id",
    "sequential_preset_revision",
    "run_defaults",
)


def selected_text_command(command):
    submission = command.get("submission", {})
    return (
        command.get("family") == "ordinary"
        and isinstance(submission, dict)
        and submission.get("sequential_preset_id") is None
        and submission.get("sequential_preset_revision") is None
        and submission.get("run_defaults") is None
        and not submission.get("attachments")
        and not submission.get("attachment_egress_confirmed", False)
    )


def command_kind(command):
    if (
        type(command) is not dict
        or not {"family", "submission"} <= set(command) <= {"family", "submission", "surface"}
        or type(command["submission"]) is not dict
        or type(command.get("surface", {})) is not dict
    ):
        raise PendingInputConflict("Pending command fields are invalid.")
    family = command["family"]
    if type(family) is not str or family not in {"ordinary", "function_tools", "routing"}:
        raise PendingInputConflict("Pending command family is invalid.")
    return "ordinary_text" if selected_text_command(command) else family


@dataclass(frozen=True, slots=True)
class OrdinaryCommand:
    preset_id: str
    preset_revision: str
    text_blocks: tuple[str, ...]
    attachments: tuple[AgentSessionTurnAttachment, ...] = ()
    attachment_egress_confirmed: bool = False
    sequential_preset_id: str | None = None
    sequential_preset_revision: str | None = None
    run_defaults: SequentialConversationRunLimits | None = None
    model_id: str | None = None
    model_id_present: bool = False
    attachments_present: bool = False
    attachment_egress_confirmed_present: bool = False
    sequential_preset_id_present: bool = False
    sequential_preset_revision_present: bool = False
    run_defaults_present: bool = False
    surface_present: bool = False
    authority_scope: str | None = None
    shell_origin: str | None = None
    presenter_session_id: str | None = None

    def __post_init__(self):
        ManagedInputCommand(self.preset_id, self.preset_revision, self.text_blocks)
        if len(self.text_blocks) > 32:
            raise PendingInputConflict("An ordinary command has at most 32 text blocks.")
        for name in (*_OPTIONAL, "surface"):
            if type(getattr(self, name + "_present")) is not bool:
                raise PendingInputConflict("Captured field presence is invalid.")
        for name, limit in (("model_id", 1020), ("authority_scope", 512), ("shell_origin", 2048)):
            value = getattr(self, name)
            if value is not None and (
                type(value) is not str or not value or "\0" in value or len(value.encode()) > limit
            ):
                raise PendingInputConflict("Invalid captured " + name + ".")
        for name in _OPTIONAL:
            value = getattr(self, name)
            if value not in (None, (), False) and not getattr(self, name + "_present"):
                raise PendingInputConflict("Captured optional value is absent.")
        if type(self.attachments) is not tuple:
            raise PendingInputConflict("Captured attachments are invalid.")
        validate_agent_session_turn_attachments(
            self.attachments, attachment_egress_confirmed=self.attachment_egress_confirmed
        )
        if len({item.artifact_version_id for item in self.attachments}) != len(self.attachments):
            raise PendingInputConflict("Captured attachment version is repeated.")
        if (self.sequential_preset_id is None) != (self.sequential_preset_revision is None):
            raise PendingInputConflict("Captured Agent selection is incomplete.")
        if self.sequential_preset_id is not None:
            validate_preset_id(self.sequential_preset_id)
            validate_preset_revision(self.sequential_preset_revision)
        if self.run_defaults is not None and (
            type(self.run_defaults) is not SequentialConversationRunLimits
            or self.sequential_preset_id is None
        ):
            raise PendingInputConflict("Captured Run limits require an Agent selection.")
        if self.model_id is not None and (not self.model_id_present or len(self.model_id) > 255):
            raise PendingInputConflict("Captured model selection is invalid.")
        if not self.surface_present and any(
            value is not None
            for value in (self.authority_scope, self.shell_origin, self.presenter_session_id)
        ):
            raise PendingInputConflict("Captured surface is absent.")
        if self.presenter_session_id is not None:
            try:
                if str(UUID(self.presenter_session_id)) != self.presenter_session_id:
                    raise ValueError
            except ValueError, TypeError, AttributeError:
                raise PendingInputConflict("Captured presenter identity is invalid.") from None

    @classmethod
    def from_payload(cls, value):
        if command_kind(value) not in {"ordinary_text", "ordinary"}:
            raise PendingInputConflict("An ordinary command is required.")
        submission = value["submission"]
        if (
            not {"preset_id", "preset_revision", "goal"}
            <= set(submission)
            <= {"preset_id", "preset_revision", "goal", *_OPTIONAL}
            or type(submission["goal"]) is not list
        ):
            raise PendingInputConflict("Ordinary submission fields are invalid.")
        if any(
            type(block) is not dict or set(block) != {"type", "text"} or block["type"] != "text"
            for block in submission["goal"]
        ):
            raise PendingInputConflict("Ordinary text blocks are invalid.")
        attachments = submission.get("attachments", [])
        if type(attachments) is not list:
            raise PendingInputConflict("Captured attachments are invalid.")
        defaults = submission.get("run_defaults")
        surface = value.get("surface", {})
        if set(surface) - {"authority_scope", "shell_origin", "presenter_session_id"} or any(
            item is None for item in surface.values()
        ):
            raise PendingInputConflict("Captured surface fields are invalid.")
        return cls(
            submission["preset_id"],
            submission["preset_revision"],
            tuple(block["text"] for block in submission["goal"]),
            model_id=submission.get("model_id"),
            attachments=tuple(AgentSessionTurnAttachment(**item) for item in attachments),
            attachment_egress_confirmed=submission.get("attachment_egress_confirmed", False),
            sequential_preset_id=submission.get("sequential_preset_id"),
            sequential_preset_revision=submission.get("sequential_preset_revision"),
            run_defaults=None if defaults is None else captured_run_limits(defaults),
            **{name + "_present": name in submission for name in _OPTIONAL},
            surface_present="surface" in value,
            **surface,
        )

    @classmethod
    def from_bytes(cls, raw):
        try:
            if type(raw) is not bytes or not 1 <= len(raw) <= 131_072:
                raise ValueError
            command = cls.from_payload(json.loads(raw))
            if canonical_json_bytes(command.payload()) != raw:
                raise ValueError
            return command
        except ValueError, TypeError, UnicodeError, RecursionError:
            raise PendingInputConflict("Ordinary command encoding is invalid.") from None

    def payload(self):
        submission = dict(
            preset_id=self.preset_id,
            preset_revision=self.preset_revision,
            goal=[dict(type="text", text=text) for text in self.text_blocks],
        )
        for name in _OPTIONAL:
            if getattr(self, name + "_present"):
                submission[name] = (
                    [asdict(item) for item in self.attachments]
                    if name == "attachments"
                    else self.run_defaults.request_defaults()
                    if name == "run_defaults" and self.run_defaults is not None
                    else getattr(self, name)
                )
        result = dict(family="ordinary", submission=submission)
        if self.surface_present:
            result["surface"] = {
                name: getattr(self, name)
                for name in ("authority_scope", "shell_origin", "presenter_session_id")
                if getattr(self, name) is not None
            }
        return result
