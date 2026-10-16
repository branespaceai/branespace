"""Closed managed command values, independent of their native persistence."""

from dataclasses import asdict, dataclass

from branespace.kernel.domain.agents.presets.composition_presets import (
    validate_preset_id,
    validate_preset_revision,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import (
    MAX_STEERING_BYTES,
    require_pending_input_content,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnAttachment,
    validate_agent_session_turn_attachments,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.governance.scoped_permissions import validate_scope_digest


def require_managed_input_content(record, command):
    if type(command) is not ManagedInputCommand:
        raise ValueError("A validated managed command is required.")
    require_pending_input_content(record, None, canonical_json_bytes(command.payload()))


@dataclass(frozen=True, slots=True)
class ManagedInputCommand:
    preset_id: str
    preset_revision: str
    text_blocks: tuple[str, ...]
    attachments: tuple[AgentSessionTurnAttachment, ...] = ()
    attachment_egress_confirmed: bool = False
    attachment_recipient_digest: str | None = None

    def __post_init__(self):
        validate_preset_id(self.preset_id)
        validate_preset_revision(self.preset_revision)
        if (
            type(self.text_blocks) is not tuple
            or not 1 <= len(self.text_blocks) <= 64
            or any(
                type(text) is not str or not text.strip() or "\0" in text
                for text in self.text_blocks
            )
            or sum(len(text.encode("utf-8")) for text in self.text_blocks) > MAX_STEERING_BYTES
        ):
            raise ValueError("Managed command text is invalid.")
        object.__setattr__(
            self,
            "attachments",
            validate_agent_session_turn_attachments(
                self.attachments, attachment_egress_confirmed=self.attachment_egress_confirmed
            ),
        )
        if len({item.artifact_version_id for item in self.attachments}) != len(self.attachments):
            raise ValueError("Managed command repeats an attachment version.")
        if self.attachments:
            validate_scope_digest(self.attachment_recipient_digest)
        elif self.attachment_recipient_digest is not None or self.attachment_egress_confirmed:
            raise ValueError("Managed command has no attachment recipient.")

    @classmethod
    def from_payload(cls, value):
        if type(value) is not dict:
            raise ValueError("Managed command must be an object.")
        fields = {"preset_id", "preset_revision", "text_blocks"}
        contextual = "attachments" in value
        if contextual:
            fields |= {"attachments", "attachment_egress_confirmed", "attachment_recipient_digest"}
        if set(value) != fields or type(value["text_blocks"]) is not list:
            raise ValueError("Managed command fields are invalid.")
        attachments = value.get("attachments", [])
        if type(attachments) is not list or (contextual and not attachments):
            raise ValueError("Managed command attachments are invalid.")
        return cls(
            value["preset_id"],
            value["preset_revision"],
            tuple(value["text_blocks"]),
            tuple(AgentSessionTurnAttachment(**item) for item in attachments),
            value.get("attachment_egress_confirmed", False),
            value.get("attachment_recipient_digest"),
        )

    def payload(self):
        value = {
            "preset_id": self.preset_id,
            "preset_revision": self.preset_revision,
            "text_blocks": list(self.text_blocks),
        }
        if self.attachments:
            value.update(
                attachments=[asdict(item) for item in self.attachments],
                attachment_egress_confirmed=self.attachment_egress_confirmed,
                attachment_recipient_digest=self.attachment_recipient_digest,
            )
        return value
