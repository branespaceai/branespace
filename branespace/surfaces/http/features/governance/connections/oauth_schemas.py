"""Closed metadata-only authorization status for the trusted connection surface."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from branespace.kernel.domain.substrate.connections import validate_connection_id

from .remote_tool_schemas import ConnectionId, SourceId

Revision = Annotated[int, Field(ge=0, lt=2**63)]
Positive = Annotated[int, Field(gt=0, lt=2**63)]
Identity = Annotated[
    str, Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
]


class OAuthAuthorizationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: Literal[1]
    connection_id: str
    authorization_id: Identity | None
    lifecycle_state: Literal[
        "absent",
        "authorizing",
        "ready",
        "refreshing",
        "action_required",
        "disconnected",
        "revoked",
        "outcome_unknown",
    ]
    authorization_revision: Revision
    lease_generation: Revision
    operation_id: Identity | None
    operation_deadline_epoch_ms: Positive | None
    operation_stage: (
        Literal[
            "reserved",
            "discovery_approval",
            "discovering",
            "ceremony_approval",
            "pending_callback",
            "exchanging",
            "refreshing",
            "reconciling",
            "disconnecting",
            "settled",
            "awaiting_writer",
        ]
        | None
    )
    outcome: Literal["no_effect", "succeeded", "action_required", "outcome_unknown"] | None
    diagnostic_code: (
        Literal[
            "scope_changed", "token_rejected", "exchange_outcome_unknown", "refresh_outcome_unknown"
        ]
        | None
    ) = None
    disconnect_pending: bool
    generation: Positive | None
    credential_revision: Positive | None
    expires_at_epoch_ms: Positive | None
    refresh_available: bool

    @model_validator(mode="after")
    def require_coherent_metadata(self):
        validate_connection_id(self.connection_id)
        if (
            (self.generation is None) != (self.credential_revision is None)
            or (self.credential_revision is None) != (self.expires_at_epoch_ms is None)
            or (self.credential_revision is None and self.refresh_available)
            or (self.operation_id is None) != (self.operation_stage is None)
            or (self.operation_id is None) != (self.operation_deadline_epoch_ms is None)
            or (
                self.diagnostic_code is not None
                and (
                    self.operation_stage != "settled"
                    or self.disconnect_pending
                    or self.outcome not in ("action_required", "outcome_unknown")
                )
            )
            or self.authorization_id is None
            and (
                self.lifecycle_state != "absent"
                or self.authorization_revision != 0
                or self.lease_generation != 0
                or self.operation_id is not None
                or self.credential_revision is not None
                or self.disconnect_pending
            )
        ):
            raise ValueError("oauth_status_invalid")
        return self


class _ClosedOAuth(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class OAuthPresenterIdentity(_ClosedOAuth):
    presenter_session_id: Identity
    host_generation_id: Identity


class OAuthInspectSetupRequest(_ClosedOAuth):
    presenter: OAuthPresenterIdentity


class OAuthPrepareSetupRequest(OAuthInspectSetupRequest):
    source_id: SourceId
    expected_source_revision: Positive | None
    replace_existing: bool
    configure_client: bool = False
    consumer_class: Literal["remote_mcp", "typed_capability"] = "remote_mcp"

    @model_validator(mode="after")
    def coherent_consumer(self):
        if self.consumer_class == "typed_capability" and self.expected_source_revision is not None:
            raise ValueError("oauth_request_invalid")
        return self


class OAuthSelectSetupRequest(OAuthInspectSetupRequest):
    request_id: Identity
    option_id: Identity
    allow_refresh: bool
    client_setup_input: dict | None = None
    expected_client_setup_id: Identity | None = None


class OAuthDecideSetupRequest(_ClosedOAuth):
    request_id: Identity
    proof: dict


class OAuthDisconnectRequest(_ClosedOAuth):
    authorization_id: Identity
    expected_authorization_revision: Revision
    expected_lease_generation: Revision


class OAuthOperationActionRequest(_ClosedOAuth):
    operation_id: Identity


Digest = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]


class OAuthReviewResponse(_ClosedOAuth):
    phase: Literal["metadata_discovery", "browser_ceremony"]
    approval_id: Identity
    operation_id: Identity
    authorization_id: Identity
    challenge_id: Identity
    approval_record_digest: Digest
    trusted_rendering_digest: Digest
    options_snapshot_id: Identity
    options_snapshot_digest: Digest
    presenter_session_id: Identity
    nonce: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    issued_at_epoch_ms: Positive
    expires_at_epoch_ms: Positive
    fingerprint: Annotated[str, Field(pattern=r"^[0-9a-f]{16}$")]
    rendering_schema_id: Literal[
        "connection.authorization.oauth.metadata_discovery_terminal.v1",
        "connection.authorization.oauth.ceremony_terminal.v1",
    ]
    display_text: Annotated[str, Field(min_length=1, max_length=65_536)]

    @model_validator(mode="after")
    def exact_rendering(self):
        expected = (
            "connection.authorization.oauth.metadata_discovery_terminal.v1"
            if self.phase == "metadata_discovery"
            else "connection.authorization.oauth.ceremony_terminal.v1"
        )
        if (
            self.rendering_schema_id != expected
            or not self.display_text.isascii()
            or self.fingerprint != self.trusted_rendering_digest.removeprefix("sha256:")[:16]
            or not 0 < self.expires_at_epoch_ms - self.issued_at_epoch_ms <= 120_000
        ):
            raise ValueError("oauth_review_invalid")
        return self


class OAuthAdapterOption(_ClosedOAuth):
    option_id: Identity
    adapter_id: Annotated[str, Field(min_length=1, max_length=255)]


class OAuthAdapterOptions(_ClosedOAuth):
    expires_at_epoch_ms: Positive
    items: Annotated[list[OAuthAdapterOption], Field(min_length=1, max_length=64)]


class OAuthRegistrationOption(_ClosedOAuth):
    option_id: Identity
    registration_id: Identity
    client_id: Annotated[str, Field(min_length=1, max_length=1024)]
    issuer: Annotated[str, Field(min_length=1, max_length=2048)]
    protected_resource: Annotated[str, Field(min_length=1, max_length=2048)]


class OAuthRegistrationOptions(_ClosedOAuth):
    expires_at_epoch_ms: Positive
    items: Annotated[list[OAuthRegistrationOption], Field(min_length=1, max_length=64)]


class OAuthClientSetupAdapter(_ClosedOAuth):
    adapter_id: Annotated[str, Field(min_length=1, max_length=255)]
    release_digest: Digest


class OAuthClientConfiguration(_ClosedOAuth):
    adapters: list[OAuthClientSetupAdapter] = Field(default_factory=list, max_length=64)
    issuers: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=2048)]], Field(max_length=16)
    ]
    issuer: Annotated[str, Field(min_length=1, max_length=2048)] | None
    methods: Annotated[list[Literal["metadata_document", "dynamic", "manual"]], Field(max_length=3)]
    metadata_uri: Annotated[str, Field(min_length=1, max_length=2048)]
    scopes: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=128)]], Field(max_length=64)
    ]


class OAuthClientSetupView(_ClosedOAuth):
    operation_id: Identity
    record_digest: Digest
    state: Literal[
        "metadata_review",
        "reading_metadata",
        "issuer_selection",
        "client_configuration",
        "registration_review",
        "registering",
        "ready",
        "declined",
        "failed_no_effect",
        "outcome_unknown",
    ]
    display_text: str = Field(max_length=16_384)
    rendering_digest: Digest
    configuration: OAuthClientConfiguration | None = None
    presenter_session_id: Identity
    host_generation_id: Identity
    nonce: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    issued_at_epoch_ms: Positive
    expires_at_epoch_ms: Positive
    reason: (
        Literal[
            "declined",
            "expired",
            "source_changed",
            "unsupported_metadata",
            "client_metadata_unavailable",
            "network_unavailable",
            "registration_unconfirmed",
        ]
        | None
    )


class OAuthSetupResponse(_ClosedOAuth):
    schema_version: Literal[1]
    connection_id: ConnectionId
    request_id: Identity | None
    step: Literal[
        "idle", "registration_required", "client_setup", "registration", "options", "review"
    ]
    options: OAuthAdapterOptions | None
    review: OAuthReviewResponse | None
    registrations: OAuthRegistrationOptions | None = None
    client_setup: OAuthClientSetupView | None = None

    @model_validator(mode="after")
    def coherent_step(self):
        if (
            (self.step in ("idle", "registration_required")) != (self.request_id is None)
            or (self.step == "options") != (self.options is not None)
            or (self.step == "review") != (self.review is not None)
            or (self.step == "registration") != (self.registrations is not None)
            or (self.step == "client_setup") != (self.client_setup is not None)
            or self.client_setup is not None
            and self.client_setup.operation_id != self.request_id
        ):
            raise ValueError("oauth_setup_invalid")
        return self
