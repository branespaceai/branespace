from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

OwnerKind = Literal[
    "connection",
    "plugin_settings",
    "basic_profile",
    "agent_profile",
    "routing_profile",
    "semantic_indexing",
    "conversation_relevance",
]


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Target(Closed):
    kind: OwnerKind
    plugin_id: str | None
    profile_id: str | None
    profile_revision: str | None
    family: str | None
    source_plugin_id: str | None
    focus_session_id: str | None
    focus_turn_id: str | None
    connection_id: str | None
    connection_type_id: str | None


class Item(Closed):
    owner_kind: OwnerKind
    owner_id: str = Field(min_length=1, max_length=255)
    display_name: str = Field(min_length=1, max_length=255)
    state: Literal[
        "ready",
        "settings_review",
        "connection_review",
        "profile_review",
        "permissions",
        "unavailable",
    ]
    reason_codes: list[str]
    dependency_plugin_ids: list[str]
    target: Target


class Snapshot(Closed):
    complete: bool
    checked_owner_count: int = Field(ge=0)
    items: list[Item]
