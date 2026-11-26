"""Closed routing configuration/review shapes; no caller-supplied authority keys."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

Text = Annotated[str, Field(min_length=1, max_length=255)]
PresetId = Annotated[str, Field(pattern=r"^preset_[0-9a-f]{32}$")]
Revision = Annotated[str, Field(pattern=r"^rev_[0-9a-f]{32}$")]
Family = Literal[
    "agent.run.composition_preset.model_only.v1",
    "agent.run.composition_preset.sequential_function_tools_trusted_host.v1",
    "agent.run.composition_preset.sequential_trusted_host.v5",
]


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Candidate(Closed):
    alias: Annotated[str, Field(min_length=1, max_length=64)]
    family: Family
    preset_id: PresetId
    preset_revision: Revision
    description: Annotated[str, Field(max_length=4096)]


class CreateProfile(Closed):
    display_name: Annotated[str, Field(min_length=1, max_length=128)]
    router_provider_id: Text
    candidates: Annotated[list[Candidate], Field(min_length=1, max_length=32)]
    fallback_alias: Text | None
    idempotency_key: Annotated[str, Field(min_length=1, max_length=128)]
    compaction_provider_id: Text | None = None
    compaction_provider_plugin_id: Text | None = None
    context_strategy: Literal["compact", "recent"] = "compact"
    recent_context_tokens: Annotated[int, Field(ge=1)] = 20_000
    preparation_timeout_seconds: Annotated[int, Field(ge=1, le=3600)] = 300


class ReplaceProfile(CreateProfile):
    expected_revision: Revision


class DeleteProfile(Closed):
    expected_revision: Revision
    idempotency_key: Annotated[str, Field(min_length=1, max_length=128)]


class AuthorizeProfile(DeleteProfile):
    review_id: Text


class Profile(Closed):
    family: Literal["profile.routing.preset.v1"]
    profile_id: PresetId
    revision: Revision
    status: Literal["active", "deleted"]
    display_name: Text
    router_provider_id: Text
    router_plugin_id: Text
    router_manifest_digest: Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
    router_runtime_artifact_revision: Text
    router_settings_revision: Text | None
    candidates: list[Candidate]
    fallback_alias: Text | None
    compaction_provider_id: Text | None
    compaction_provider_plugin_id: Text | None
    context_strategy: Literal["compact", "recent"]
    recent_context_tokens: Annotated[int, Field(ge=1)]
    preparation_timeout_seconds: Annotated[int, Field(ge=1, le=3600)]
    created_at: Text
    updated_at: Text
    deleted_at: Text | None


class ProfilePage(Closed):
    profiles: list[Profile]
    limit: Annotated[int, Field(ge=1, le=100)]
    returned_count: Annotated[int, Field(ge=0, le=100)]
    next_after_profile_id: PresetId | None


class ProfileMutation(Closed):
    profile: Profile
    changed: bool


class ProfileAvailability(Closed):
    profile_id: PresetId
    revision: Revision
    state: Literal[
        "available",
        "needs_permission",
        "configuration_changed",
        "destination_tools_changed",
        "unavailable",
    ]


class DestinationToolAvailability(ProfileAvailability):
    state: Literal["destination_tools_changed"]
    affected_destinations: Annotated[list[Text], Field(min_length=1, max_length=32)]
    repair_plugin_ids: Annotated[list[Text], Field(min_length=1, max_length=32)]


class Classifier(Closed):
    provider_id: Text
    provider_plugin_id: Text
    model_id: Text
    data_egress_class: Text


class Router(Closed):
    router_provider_id: Text
    router_plugin_id: Text
    display_name: Text
    router_manifest_digest: Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
    router_runtime_artifact_revision: Text
    router_settings_revision: Text | None
    classifier: Classifier | None


class Destination(Closed):
    family: Family
    preset_id: PresetId
    preset_revision: Revision
    display_name: Text
    model_id: Text


class CompactionProvider(Closed):
    provider_id: Text
    provider_plugin_id: Text


class Choices(Closed):
    compaction_providers: list[CompactionProvider]
    routers: list[Router]
    destinations: list[Destination]


class Requirement(Closed):
    profile_id: PresetId
    profile_display_name: Text
    role: Literal[
        "routing_disclosure", "classifier_model", "context_compaction", "compaction_summary"
    ]
    caller_plugin_id: Text
    capability_name: Text
    risk_class: Literal["high"]
    authority_scope_schema_id: Text
    authority_scope_digest: Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
    grant_status: Literal["missing", "active", "revoked"]
    grant_revision: Annotated[int, Field(ge=1)] | None
    destination: Annotated[str, Field(min_length=1, max_length=512)]
    data_egress_class: Text


class DestinationReview(Closed):
    alias: Text
    family: Family
    preset_id: PresetId
    preset_revision: Revision
    display_name: Text
    state: Literal["current", "unavailable"]
    reason: Text | None
    permission_review_path: Text


class ProfileReview(Closed):
    profile: Profile
    review_id: Text
    expires_in_seconds: Annotated[int, Field(ge=1, le=60)]
    requirements: list[Requirement]
    destinations: list[DestinationReview]


class Authorization(Closed):
    profile_id: PresetId
    revision: Revision
    authorized: Literal[True]
    duplicate: bool
