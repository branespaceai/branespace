"""Closed Web Shell controls for one activated workspace and its private port."""

from typing import Annotated, Literal

from pydantic import Field, field_validator

from branespace.surfaces.http.features.agents.agent_sessions.function_tool_schemas import (
    PresetId,
    PresetRevision,
    StrictSchema,
)

Identifier = Annotated[str, Field(min_length=1, max_length=256)]
Correlation = Annotated[
    str, Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
]


class Coordinate(StrictSchema):
    declaring_plugin_id: Identifier
    plugin_version: Identifier
    view_type_id: Identifier
    declaration_digest: Identifier
    manifest_digest: Identifier
    activation_lifecycle_revision: Annotated[int, Field(gt=0, le=9007199254740991)]
    runtime_artifact_revision: Identifier


class Document(StrictSchema):
    label: Annotated[
        str,
        Field(
            min_length=1,
            max_length=128,
            pattern=r"^[^\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]+$",
        ),
    ]
    mount: Correlation
    epoch: Annotated[int, Field(ge=1, le=9007199254740991)]
    coordinate: Coordinate

    @field_validator("label")
    @classmethod
    def require_document_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("The document needs a name.")
        return value


class Window(StrictSchema):
    document: Document


class Review(StrictSchema):
    document: Document | None = None
    preset_id: PresetId
    expected_revision: PresetRevision
    computer_allowance: Annotated[int, Field(gt=0, le=9007199254740991)]
    delegation_lifetime_seconds: Annotated[int, Field(gt=0, le=9007199254740991)]


class Accept(StrictSchema):
    review_id: Correlation
    signature: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class Grant(StrictSchema):
    grant: Correlation


class ReplyValue(StrictSchema):
    status: Literal["described", "previewed", "invalid", "stale", "unavailable", "outcome_unknown"]
    payload: Annotated[str, Field(max_length=65536)] | None = None
    revision: Annotated[str, Field(max_length=128)] | None = None
    preview_id: Correlation | None = None
    reason: Annotated[str, Field(max_length=512)] | None = None


class Reply(Grant):
    call_id: Correlation
    reply: ReplyValue


ACTIONS = {
    "retire": Window,
    "review": Review,
    "accept": Accept,
    "poll": Grant,
    "reply": Reply,
    "close": Grant,
}
