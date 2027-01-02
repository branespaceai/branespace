from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Profile = Literal["personal-core.v1", "managed-core.model-only.v1"]
Identifier = Annotated[str, Field(pattern=r"^[a-z0-9_.-]{1,128}$")]
FieldKey = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
UUIDText = Annotated[str, Field(pattern=r"^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$")]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
PositiveRevision = Annotated[int, Field(ge=1, le=9_007_199_254_740_991)]
Text = Annotated[str, Field(min_length=1, max_length=255)]
CredentialState = Literal["unentered", "write_entered", "verified", "delete_entered", "deleted"]
ErrorCode = Literal[
    "setup_busy",
    "setup_conflict",
    "setup_recovery_required",
    "credential_unavailable",
    "credential_outcome_unknown",
    "credential_ownership_conflict",
    "target_unavailable",
    "postgresql_version_unsupported",
    "oracle_version_unsupported",
    "sqlserver_version_unsupported",
    "sqlserver_snapshot_isolation_required",
    "operator_permissions_required",
    "runtime_permissions_required",
    "runtime_permissions_excessive",
    "namespace_not_empty",
    "storage_outcome_unknown",
    "maintenance_required",
    "setup_capacity",
]


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class EmptyRequest(ClosedModel):
    pass


class HandoffRequest(ClosedModel):
    handoff_code: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{43}$")]


def _plain(value):
    return value.strip() == value and not any(
        ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in value
    )


def _destination(value):
    if value is not None and any(
        key in {"schema", "runtime_secret_ref", "operator_secret_ref"}
        or (isinstance(item, str) and not _plain(item))
        for key, item in value.items()
    ):
        raise ValueError("Invalid destination input.")
    return value


Destination = Annotated[
    dict[
        FieldKey,
        Annotated[str, Field(max_length=24576)] | Annotated[int, Field(ge=0, le=2**31 - 1)],
    ],
    Field(min_length=1, max_length=16),
]


class PrepareRequest(ClosedModel):
    profile: Profile
    provider_id: Identifier
    artifact_digest: Digest
    destination: Destination | None

    _validate_destination = field_validator("destination")(_destination)


class IntentRequest(ClosedModel):
    intent_id: UUIDText
    expected_revision: PositiveRevision


class PasswordInput(ClosedModel):
    passwords: dict[Literal["runtime", "operator"], str]

    @field_validator("passwords")
    @classmethod
    def bounded_passwords(cls, values):
        valid = True
        for value in values.values():
            try:
                valid = (
                    valid
                    and bool(value)
                    and "\0" not in value
                    and len(value.encode("utf-8")) <= 4096
                )
            except UnicodeEncodeError:
                valid = False
        if not valid:
            raise ValueError("Invalid credential input.")
        return values


class CreateRequest(IntentRequest, PasswordInput):
    pass


class TestConnectionRequest(PrepareRequest, PasswordInput):
    test_id: UUIDText
    destination: Destination

    @field_validator("passwords")
    @classmethod
    def both_roles(cls, values):
        if set(values) != {"runtime", "operator"}:
            raise ValueError("Both database accounts are required.")
        return values


class MaintenanceRequest(ClosedModel):
    expected_binding_digest: Digest


ContinueRequest = IntentRequest | MaintenanceRequest


class Intent(ClosedModel):
    intent_id: UUIDText
    revision: PositiveRevision
    profile: Profile
    engine: Identifier
    provider_id: Identifier
    artifact_digest: Digest
    state: Literal[
        "planned", "writing", "credentials_verified", "storage_entered", "published", "abandoned"
    ]
    credentials: dict[Literal["runtime", "operator"], CredentialState]
    destination: Destination | None
    _validate_destination = field_validator("destination")(_destination)

    @model_validator(mode="after")
    def profile_shape(self) -> Self:
        local = self.destination is None
        if (local and self.credentials) or (
            not local and set(self.credentials) != {"runtime", "operator"}
        ):
            raise ValueError("Invalid credential roles.")
        return self


class SetupFieldGuidance(ClosedModel):
    help: Annotated[str, Field(max_length=1024)] = ""
    section: Literal["connection", "accounts", "security"] = "connection"
    optional: bool = False
    when: (
        dict[Literal["key", "value"], Annotated[str, Field(min_length=1, max_length=64)]] | None
    ) = None

    @field_validator("help")
    @classmethod
    def plain_help(cls, value):
        if not _plain(value):
            raise ValueError("Invalid setup field help.")
        return value


class TextSetupField(SetupFieldGuidance):
    key: FieldKey
    label: Annotated[str, Field(min_length=1, max_length=160)]
    kind: Literal["text"]
    default: Annotated[str, Field(max_length=1024)]
    limit: Annotated[int, Field(ge=1, le=1024)]

    @model_validator(mode="after")
    def bounded_default(self) -> Self:
        if len(self.default) > self.limit or not _plain(self.default) or not _plain(self.label):
            raise ValueError("Invalid setup field.")
        return self


class IntegerSetupField(SetupFieldGuidance):
    key: FieldKey
    label: Annotated[str, Field(min_length=1, max_length=160)]
    kind: Literal["integer"]
    default: Annotated[int, Field(ge=0, le=2**31 - 1)]
    minimum: Annotated[int, Field(ge=0, le=2**31 - 1)]
    maximum: Annotated[int, Field(ge=0, le=2**31 - 1)]

    @model_validator(mode="after")
    def bounded_default(self) -> Self:
        if not self.minimum <= self.default <= self.maximum or not _plain(self.label):
            raise ValueError("Invalid setup field.")
        return self


class CertificateSetupField(SetupFieldGuidance):
    key: FieldKey
    label: Annotated[str, Field(min_length=1, max_length=160)]
    kind: Literal["certificate"]
    default: Literal[""]
    limit: Annotated[int, Field(ge=1, le=24576)]


class FieldChoice(ClosedModel):
    value: Annotated[str, Field(min_length=1, max_length=64)]
    label: Annotated[str, Field(min_length=1, max_length=160)]


class ChoiceSetupField(SetupFieldGuidance):
    key: FieldKey
    label: Annotated[str, Field(min_length=1, max_length=160)]
    kind: Literal["choice"]
    default: Annotated[str, Field(min_length=1, max_length=64)]
    choices: Annotated[list[FieldChoice], Field(min_length=1, max_length=8)]


SetupField = Annotated[
    TextSetupField | IntegerSetupField | CertificateSetupField | ChoiceSetupField,
    Field(discriminator="kind"),
]


class ProfileDescription(ClosedModel):
    id: Profile
    label: Annotated[str, Field(min_length=1, max_length=160)]
    engine: Identifier
    provider_id: Identifier
    artifact_digest: Digest
    destination_kind: Literal["local-path", "coordinates"]
    fields: Annotated[list[SetupField], Field(max_length=16)]
    available: bool
    unavailable_reason: Annotated[str, Field(min_length=1, max_length=240)] | None = None
    is_default: bool

    @model_validator(mode="after")
    def valid_inputs(self) -> Self:
        if (
            len({field.key for field in self.fields}) != len(self.fields)
            or any(
                field.key in {"schema", "runtime_secret_ref", "operator_secret_ref"}
                for field in self.fields
            )
            or (self.available and ((self.destination_kind == "local-path") != (not self.fields)))
            or (
                self.is_default
                and (
                    not self.available
                    or self.id != "personal-core.v1"
                    or self.destination_kind != "local-path"
                )
            )
            or not _plain(self.label)
            or (
                self.unavailable_reason is not None
                and (self.available or not _plain(self.unavailable_reason))
            )
        ):
            raise ValueError("Invalid setup input declaration.")
        return self


class NativeIndexFact(ClosedModel):
    state: Literal["ready", "configuration_required", "unavailable"]
    guidance: Literal["oracle_vector_pool"]


class Operation(ClosedModel):
    state: Literal["idle", "running", "completed", "unavailable", "outcome_unknown"]
    error_code: ErrorCode | None
    connection_test_id: UUIDText | None = None
    native_index: NativeIndexFact | None = None

    @model_validator(mode="after")
    def settled_fact(self) -> Self:
        if self.native_index is not None and (
            self.state != "completed" or self.error_code is not None
        ):
            raise ValueError("Unsettled setup cannot release a native-index fact.")
        return self


class Recovery(ClosedModel):
    profile: Profile
    engine: Identifier
    provider_id: Identifier
    artifact_digest: Digest
    binding_digest: Digest


class Snapshot(ClosedModel):
    schema_: Literal["branespace.storage_setup.snapshot.v1"] = Field(alias="schema")
    generation_id: UUIDText
    state: Literal["blank", "setup", "personal_ready", "managed_storage_ready", "recovery_required"]
    profiles: Annotated[list[ProfileDescription], Field(min_length=1, max_length=19)]
    intent: Intent | None
    retained_intents: Annotated[list[Intent], Field(max_length=8)]
    operation: Operation
    recovery: Recovery | None

    @model_validator(mode="after")
    def closed_inventory(self) -> Self:
        ids = [(profile.id, profile.provider_id) for profile in self.profiles]
        intents = [*self.retained_intents, *([self.intent] if self.intent else [])]
        if (
            sum(profile.is_default for profile in self.profiles) != 1
            or len(set(ids)) != len(ids)
            or len(intents) > 8
            or len({intent.intent_id for intent in intents}) != len(intents)
            or any(intent.state != "abandoned" for intent in self.retained_intents)
        ):
            raise ValueError("Invalid setup inventory.")
        return self


class ContinueResponse(ClosedModel):
    schema_: Literal["branespace.storage_setup.continue.v1"] = Field(alias="schema")
    generation_id: UUIDText
    state: Literal["personal_handoff_requested"]
