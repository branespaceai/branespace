from typing import Annotated, Literal

from pydantic import Field, field_validator

from branespace.kernel.domain.agents.presets.composition_presets import (
    validate_preset_id,
    validate_preset_revision,
)
from branespace.surfaces.http.features.agents.agent_sessions.schemas import (
    AgentSessionAttachmentRequest,
)
from branespace.surfaces.http.features.governance.managed_conversations.schemas import (
    EmptyRequest,
    canonical_uuid,
)


class TextRequest(EmptyRequest):
    text_blocks: Annotated[list[str], Field(min_length=1, max_length=64)]

    @field_validator("text_blocks")
    @classmethod
    def bounded(cls, values):
        if (
            any(not value.strip() for value in values)
            or sum(len(value.encode("utf-8")) for value in values) > 16_384
        ):
            raise ValueError("Queue text exceeds its bound.")
        return values


class EnqueueRequest(TextRequest):
    input_id: str
    preset_id: str
    preset_revision: str
    attachments: list[AgentSessionAttachmentRequest] = Field(default_factory=list, max_length=8)
    attachment_egress_confirmed: bool = False
    attachment_recipient_digest: str | None = Field(default=None, pattern=r"^sha256:[0-9a-f]{64}$")
    _input = field_validator("input_id")(canonical_uuid)
    _preset = field_validator("preset_id")(validate_preset_id)
    _revision = field_validator("preset_revision")(validate_preset_revision)


class RecipientRequest(EmptyRequest):
    preset_id: str
    preset_revision: str
    _preset = field_validator("preset_id")(validate_preset_id)
    _revision = field_validator("preset_revision")(validate_preset_revision)


class RevisionRequest(EmptyRequest):
    expected_revision: Annotated[int, Field(ge=1, le=2**63 - 1)]


class EditRequest(TextRequest, RevisionRequest):
    pass


class ReorderRequest(RevisionRequest):
    direction: Literal["earlier", "later"]


class ControlRequest(EmptyRequest):
    expected_revision: Annotated[int, Field(ge=0, le=2**63 - 1)]
    paused: bool
