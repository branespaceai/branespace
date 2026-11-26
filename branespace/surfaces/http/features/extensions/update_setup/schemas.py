from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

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


class PermissionReviewRequest(Closed):
    updated_plugin_ids: list[str] = Field(default_factory=list)
    affected_profile_ids: list[Annotated[str, Field(pattern=r"^preset_[0-9a-f]{32}$")]] = Field(
        default_factory=list, max_length=256
    )
    computer_allowance: int | None = Field(default=None, ge=0)
    delegation_lifetime_seconds: int | None = Field(default=None, ge=1)
    focus_session_id: str | None = None
    focus_turn_id: str | None = None

    @model_validator(mode="after")
    def consistent_context(self):
        if (
            (self.computer_allowance is None) != (self.delegation_lifetime_seconds is None)
            or len(self.affected_profile_ids) != len(set(self.affected_profile_ids))
            or self.affected_profile_ids
            and not self.updated_plugin_ids
            or self.focus_turn_id is not None
            and self.focus_session_id is None
            or len(self.updated_plugin_ids) != len(set(self.updated_plugin_ids))
            or any(
                not value or value.strip() != value or len(value) > 255
                for value in self.updated_plugin_ids
            )
        ):
            raise ValueError("Invalid review context")
        return self


class PermissionRequirement(Closed):
    key: str
    label: str
    capability_name: str
    caller_plugin_id: str
    recipient: str
    data_egress_class: str | None
    authority_scope_digest: str
    grant_status: Literal["missing", "active", "revoked"]
    risk_class: str
    effect_class: str | None
    disclosures: list[str]


class RoutingDestination(Closed):
    family: str
    profile_id: str
    profile_revision: str


class PermissionEntry(Closed):
    owner_key: str
    owner_kind: OwnerKind
    display_name: str
    state: Literal["eligible", "ready", "needs_attention"]
    reason_code: str | None
    target: Target
    requirements: list[PermissionRequirement]
    routing_destinations: list[RoutingDestination] = Field(default_factory=list)


class PermissionReview(Closed):
    review_id: str
    expires_in_seconds: int = Field(ge=1)
    entries: list[PermissionEntry]
    setup_complete: bool = False


class RenewedDestination(Closed):
    profile_id: str = Field(min_length=1, max_length=255)
    previous_revision: str = Field(min_length=1, max_length=255)
    revision: str = Field(min_length=1, max_length=255)


class PermissionAuthorizeRequest(Closed):
    review_id: str = Field(min_length=1, max_length=255)
    owner_key: str = Field(min_length=1, max_length=1024)
    idempotency_key: str = Field(min_length=1, max_length=255)
    renewed_destinations: list[RenewedDestination] = Field(default_factory=list, max_length=32)


class PermissionAuthorization(Closed):
    owner_key: str
    state: Literal["authorized", "already_active"]
