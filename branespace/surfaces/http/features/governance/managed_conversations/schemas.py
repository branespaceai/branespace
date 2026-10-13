"""Closed direct turn selectors; caller identities and provider handlers are absent."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from branespace.kernel.domain.agents.presets.composition_presets import (
    validate_preset_id,
    validate_preset_revision,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnAttachment,
    validate_agent_session_turn_attachments,
)
from branespace.kernel.domain.governance.scoped_permissions import validate_scope_digest
from branespace.surfaces.http.features.agents.agent_sessions.schemas import (
    AgentSessionAttachmentRequest,
)


def canonical_uuid(value):
    if type(value) is not str or str(UUID(value)) != value:
        raise ValueError("Invalid identity.")
    return value


class EmptyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class QueryRequest(EmptyRequest):
    limit: Annotated[int, Field(ge=1, le=100)] = 50
    include_archived: bool = False


class CreateRequest(EmptyRequest):
    operation_id: str
    _operation = field_validator("operation_id")(canonical_uuid)


class MetadataInspectionRequest(EmptyRequest):
    action: Literal["create", "rename", "archive", "restore", "delete"]
    conversation_id: str | None

    @model_validator(mode="after")
    def subject(self):
        if (self.action == "create") != (self.conversation_id is None):
            raise ValueError("Invalid receipt subject.")
        if self.conversation_id is not None:
            canonical_uuid(self.conversation_id)
        return self


class HistoryRequest(EmptyRequest):
    before_sequence: Annotated[int, Field(ge=1)] | None = None


class PresetsRequest(EmptyRequest):
    limit: Annotated[int, Field(ge=1, le=100)] = 50
    after_preset_id: Annotated[str, Field(min_length=1, max_length=255)] | None = None


class RenameRequest(CreateRequest):
    title: Annotated[str, Field(min_length=1, max_length=255)]


class SendRequest(CreateRequest):
    preset_id: str
    preset_revision: str
    text_blocks: Annotated[list[str], Field(min_length=1, max_length=16)]
    attachments: list[AgentSessionAttachmentRequest] = Field(default_factory=list, max_length=8)
    attachment_egress_confirmed: bool = False
    attachment_recipient_digest: str | None = None
    _preset = field_validator("preset_id")(validate_preset_id)
    _revision = field_validator("preset_revision")(validate_preset_revision)

    @model_validator(mode="after")
    def material(self):
        values = validate_agent_session_turn_attachments(
            tuple(AgentSessionTurnAttachment(**item.model_dump()) for item in self.attachments),
            attachment_egress_confirmed=self.attachment_egress_confirmed,
        )
        if len({item.artifact_version_id for item in values}) != len(values):
            raise ValueError("Duplicate selected version.")
        if values:
            validate_scope_digest(self.attachment_recipient_digest)
        elif self.attachment_recipient_digest is not None:
            raise ValueError("Recipient requires selected material.")
        return self

    @field_validator("text_blocks")
    @classmethod
    def bounded_text(cls, values):
        if (
            any(not value.strip() for value in values)
            or sum(len(value.encode()) for value in values) > 32768
        ):
            raise ValueError("Text exceeds the direct profile.")
        return values
