from __future__ import annotations

import base64
import binascii
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, NoReturn

from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_MAX_CONTENT_BYTES,
    IMAGE_GENERATE_MEDIA_TYPES,
    ImageGenerationContractValidationError,
    validate_image_generate_content,
)

from .agent_run_primitives import AgentRunContractValidationError

AGENT_RUN_ARTIFACT_PROVIDER_RESULT_SCHEMA_ID = "agent.run.artifact_provider_result.v1"
AGENT_RUN_ARTIFACT_RESPONSE_SCHEMA_ID = "agent.run.artifact_response.v1"
AGENT_RUN_ARTIFACT_SCHEMA_VERSION = 1
AGENT_RUN_ARTIFACT_MAX_COUNT = 4
AGENT_RUN_ARTIFACT_MAX_BASE64_CHARACTERS = 1_048_576
AGENT_RUN_ARTIFACT_MAX_CONTENT_BYTES = 786_432
AGENT_RUN_ARTIFACT_MAX_AGGREGATE_CONTENT_BYTES = 2 * 1024 * 1024
AGENT_RUN_ARTIFACT_PUBLICATION_MAX_CONTENT_BYTES = IMAGE_GENERATE_MAX_CONTENT_BYTES
AGENT_RUN_ARTIFACT_PUBLICATION_MAX_AGGREGATE_CONTENT_BYTES = 16 * 1024 * 1024
AGENT_RUN_ARTIFACT_MAX_DISPLAY_NAME_BYTES = 255
AGENT_RUN_ARTIFACT_MAX_MEDIA_TYPE_BYTES = 127

_MEDIA_TYPE_PATTERN = re.compile(
    r"^[a-z0-9][a-z0-9!#$&^_.+-]{0,62}/[a-z0-9][a-z0-9!#$&^_.+-]{0,62}$"
)
_PROVIDER_RESULT_FIELDS = frozenset(("schema_version", "output", "artifacts"))
_RESPONSE_FIELDS = frozenset(
    ("schema_version", "job_id", "run_id", "move_id", "output", "artifacts")
)
_ARTIFACT_FIELDS = frozenset(("display_name", "media_type", "content_base64"))


@dataclass(frozen=True, slots=True, repr=False)
class AgentRunArtifactDraft:
    position: int
    display_name: str
    media_type: str
    content: bytes


class AgentRunNativeImageArtifactDrafts(tuple[AgentRunArtifactDraft, ...]):
    """Validated Core-retained native-image bytes with explicit provenance."""

    def __new__(
        cls,
        value: Sequence[AgentRunArtifactDraft] = (),
    ) -> AgentRunNativeImageArtifactDrafts:
        return tuple.__new__(cls, validate_agent_run_native_image_artifact_drafts(value))

    def __repr__(self) -> str:
        return f"AgentRunNativeImageArtifactDrafts(count={len(self)}, content=<redacted>)"

    def __reduce__(self) -> NoReturn:
        raise TypeError("native image artifact drafts are nonserializable.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("native image artifact drafts are nonserializable.")


@dataclass(frozen=True, slots=True, repr=False)
class AgentRunArtifactPublication:
    """Source-validated mixed output ready for one durable publication."""

    generic_artifacts: tuple[AgentRunArtifactDraft, ...]
    native_image_artifacts: AgentRunNativeImageArtifactDrafts
    artifacts: tuple[AgentRunArtifactDraft, ...] = field(
        init=False,
        default=(),
        repr=False,
    )

    def __post_init__(self) -> None:
        generic = validate_agent_run_artifact_drafts(self.generic_artifacts)
        native = self.native_image_artifacts
        if type(native) is not AgentRunNativeImageArtifactDrafts:
            raise AgentRunContractValidationError("native image artifact provenance is invalid.")
        native = AgentRunNativeImageArtifactDrafts(native)
        combined = tuple(
            AgentRunArtifactDraft(
                position=position,
                display_name=draft.display_name,
                media_type=draft.media_type,
                content=draft.content,
            )
            for position, draft in enumerate((*generic, *native), start=1)
        )
        published = _validate_agent_run_artifact_publication_drafts(combined)
        object.__setattr__(self, "generic_artifacts", generic)
        object.__setattr__(self, "native_image_artifacts", native)
        object.__setattr__(self, "artifacts", published)

    def __iter__(self):
        return iter(self.artifacts)

    def __len__(self) -> int:
        return len(self.artifacts)

    def __getitem__(self, position: int) -> AgentRunArtifactDraft:
        return self.artifacts[position]

    def __repr__(self) -> str:
        return f"AgentRunArtifactPublication(count={len(self)}, content=<redacted>)"

    def __reduce__(self) -> NoReturn:
        raise TypeError("agent artifact publications are nonserializable.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("agent artifact publications are nonserializable.")


@dataclass(frozen=True)
class AgentRunArtifactProviderResult:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_agent_run_artifact_provider_result_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> AgentRunArtifactProviderResult:
        return cls(payload)

    @property
    def text_outputs(self) -> tuple[str, ...]:
        return tuple(block["text"] for block in self.payload["output"])

    @property
    def artifacts(self) -> tuple[AgentRunArtifactDraft, ...]:
        return decode_agent_run_artifact_drafts(self.payload["artifacts"])


@dataclass(frozen=True)
class AgentRunArtifactResponse:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_agent_run_artifact_response_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> AgentRunArtifactResponse:
        return cls(payload)

    @classmethod
    def from_result(
        cls,
        *,
        job_id: str,
        run_id: str,
        move_id: str,
        provider_result: AgentRunArtifactProviderResult,
    ) -> AgentRunArtifactResponse:
        if type(provider_result) is not AgentRunArtifactProviderResult:
            raise AgentRunContractValidationError(
                "provider_result must be an AgentRunArtifactProviderResult."
            )
        return cls(
            {
                "schema_version": AGENT_RUN_ARTIFACT_SCHEMA_VERSION,
                "job_id": job_id,
                "run_id": run_id,
                "move_id": move_id,
                "output": provider_result.payload["output"],
                "artifacts": provider_result.payload["artifacts"],
            }
        )

    @property
    def text_outputs(self) -> tuple[str, ...]:
        return tuple(block["text"] for block in self.payload["output"])

    @property
    def artifacts(self) -> tuple[AgentRunArtifactDraft, ...]:
        return decode_agent_run_artifact_drafts(self.payload["artifacts"])


def validate_agent_run_artifact_provider_result_payload(
    payload: Any,
) -> Mapping[str, Any]:
    value = _exact_mapping(payload, _PROVIDER_RESULT_FIELDS, "artifact provider result")
    _schema_version(value.get("schema_version"), "artifact provider result")
    _text_blocks(value.get("output"), "artifact provider output")
    decode_agent_run_artifact_drafts(value.get("artifacts"))
    return freeze_json_like(value)


def validate_agent_run_artifact_response_payload(payload: Any) -> Mapping[str, Any]:
    value = _exact_mapping(payload, _RESPONSE_FIELDS, "artifact response")
    _schema_version(value.get("schema_version"), "artifact response")
    for field_name in ("job_id", "run_id", "move_id"):
        field = value.get(field_name)
        if type(field) is not str or not field:
            raise AgentRunContractValidationError(f"{field_name} must be non-empty text.")
    _text_blocks(value.get("output"), "artifact response output")
    decode_agent_run_artifact_drafts(value.get("artifacts"))
    return freeze_json_like(value)


def decode_agent_run_artifact_drafts(value: Any) -> tuple[AgentRunArtifactDraft, ...]:
    if (
        not isinstance(value, Sequence)
        or isinstance(value, (str, bytes, bytearray))
        or len(value) > AGENT_RUN_ARTIFACT_MAX_COUNT
    ):
        raise AgentRunContractValidationError("agent artifact drafts are invalid.")
    decoded: list[AgentRunArtifactDraft] = []
    for position, item in enumerate(value, start=1):
        artifact = _exact_mapping(item, _ARTIFACT_FIELDS, "agent artifact draft")
        display_name = _display_name(artifact.get("display_name"))
        media_type = _media_type(artifact.get("media_type"))
        encoded = artifact.get("content_base64")
        if (
            type(encoded) is not str
            or len(encoded) > AGENT_RUN_ARTIFACT_MAX_BASE64_CHARACTERS
            or any(ord(character) > 0x7F for character in encoded)
        ):
            raise AgentRunContractValidationError("agent artifact content is invalid.")
        try:
            content = base64.b64decode(encoded, validate=True)
        except binascii.Error, ValueError:
            raise AgentRunContractValidationError("agent artifact content is invalid.") from None
        if base64.b64encode(content).decode("ascii") != encoded:
            raise AgentRunContractValidationError("agent artifact content is not canonical base64.")
        decoded.append(
            AgentRunArtifactDraft(
                position=position,
                display_name=display_name,
                media_type=media_type,
                content=content,
            )
        )
    return validate_agent_run_artifact_drafts(decoded)


def validate_agent_run_artifact_drafts(
    value: Sequence[AgentRunArtifactDraft],
) -> tuple[AgentRunArtifactDraft, ...]:
    """Validate one in-process artifact batch under the public output bounds."""

    return _validate_agent_run_artifact_drafts(
        value,
        maximum_content_bytes=AGENT_RUN_ARTIFACT_MAX_CONTENT_BYTES,
        maximum_aggregate_bytes=AGENT_RUN_ARTIFACT_MAX_AGGREGATE_CONTENT_BYTES,
    )


def validate_agent_run_native_image_artifact_drafts(
    value: Sequence[AgentRunArtifactDraft],
) -> tuple[AgentRunArtifactDraft, ...]:
    """Validate Core-retained native images without widening generic artifacts."""

    validated = _validate_agent_run_artifact_drafts(
        value,
        minimum_content_bytes=1,
        maximum_content_bytes=AGENT_RUN_ARTIFACT_PUBLICATION_MAX_CONTENT_BYTES,
        maximum_aggregate_bytes=AGENT_RUN_ARTIFACT_PUBLICATION_MAX_AGGREGATE_CONTENT_BYTES,
        allowed_media_types=IMAGE_GENERATE_MEDIA_TYPES,
    )
    for draft in validated:
        try:
            validate_image_generate_content(
                display_name=draft.display_name,
                media_type=draft.media_type,
                content=draft.content,
            )
        except ImageGenerationContractValidationError as exc:
            raise AgentRunContractValidationError(
                "native image artifact content is invalid."
            ) from exc
    return validated


def _validate_agent_run_artifact_publication_drafts(
    value: Sequence[AgentRunArtifactDraft],
) -> tuple[AgentRunArtifactDraft, ...]:
    """Validate the final batch only after each source lane proves its own bounds."""

    return _validate_agent_run_artifact_drafts(
        value,
        maximum_content_bytes=AGENT_RUN_ARTIFACT_PUBLICATION_MAX_CONTENT_BYTES,
        maximum_aggregate_bytes=AGENT_RUN_ARTIFACT_PUBLICATION_MAX_AGGREGATE_CONTENT_BYTES,
    )


def _validate_agent_run_artifact_drafts(
    value: Sequence[AgentRunArtifactDraft],
    *,
    minimum_content_bytes: int = 0,
    maximum_content_bytes: int,
    maximum_aggregate_bytes: int,
    allowed_media_types: frozenset[str] | None = None,
) -> tuple[AgentRunArtifactDraft, ...]:

    if (
        not isinstance(value, Sequence)
        or isinstance(value, (str, bytes, bytearray))
        or len(value) > AGENT_RUN_ARTIFACT_MAX_COUNT
    ):
        raise AgentRunContractValidationError("agent artifact drafts are invalid.")
    validated: list[AgentRunArtifactDraft] = []
    seen_names: set[str] = set()
    aggregate = 0
    for position, item in enumerate(value, start=1):
        if (
            type(item) is not AgentRunArtifactDraft
            or type(item.position) is not int
            or item.position != position
        ):
            raise AgentRunContractValidationError("agent artifact draft positions are invalid.")
        display_name = _display_name(item.display_name)
        if display_name in seen_names:
            raise AgentRunContractValidationError("agent artifact display names must be unique.")
        seen_names.add(display_name)
        media_type = _media_type(item.media_type)
        if allowed_media_types is not None and media_type not in allowed_media_types:
            raise AgentRunContractValidationError("agent artifact media type is invalid.")
        content = item.content
        if type(content) is not bytes:
            raise AgentRunContractValidationError("agent artifact content is invalid.")
        if not minimum_content_bytes <= len(content) <= maximum_content_bytes:
            raise AgentRunContractValidationError("agent artifact content exceeds its limit.")
        aggregate += len(content)
        if aggregate > maximum_aggregate_bytes:
            raise AgentRunContractValidationError(
                "agent artifact content exceeds its aggregate limit."
            )
        validated.append(
            AgentRunArtifactDraft(
                position=position,
                display_name=display_name,
                media_type=media_type,
                content=content,
            )
        )
    return tuple(validated)


def _exact_mapping(value: Any, fields: frozenset[str], label: str) -> dict[str, Any]:
    if not isinstance(value, Mapping) or any(type(key) is not str for key in value):
        raise AgentRunContractValidationError(f"{label} must be an object.")
    copied = dict(value)
    if frozenset(copied) != fields:
        raise AgentRunContractValidationError(f"{label} fields are invalid.")
    return copied


def _schema_version(value: Any, label: str) -> None:
    if type(value) is not int or value != AGENT_RUN_ARTIFACT_SCHEMA_VERSION:
        raise AgentRunContractValidationError(f"{label} schema version is invalid.")


def _text_blocks(value: Any, label: str) -> None:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)) or not value:
        raise AgentRunContractValidationError(f"{label} is invalid.")
    for block in value:
        if (
            not isinstance(block, Mapping)
            or frozenset(block) != {"type", "text"}
            or block.get("type") != "text"
            or type(block.get("text")) is not str
            or not block["text"]
        ):
            raise AgentRunContractValidationError(f"{label} is invalid.")


def _display_name(value: Any) -> str:
    if type(value) is not str:
        raise AgentRunContractValidationError("agent artifact display name is invalid.")
    normalized = unicodedata.normalize("NFC", value)
    if (
        not normalized
        or normalized != normalized.strip()
        or normalized in {".", ".."}
        or "/" in normalized
        or "\\" in normalized
        or any(not character.isprintable() for character in normalized)
    ):
        raise AgentRunContractValidationError("agent artifact display name is invalid.")
    try:
        encoded = normalized.encode("utf-8", errors="strict")
    except UnicodeEncodeError:
        raise AgentRunContractValidationError("agent artifact display name is invalid.") from None
    if len(encoded) > AGENT_RUN_ARTIFACT_MAX_DISPLAY_NAME_BYTES:
        raise AgentRunContractValidationError("agent artifact display name is too long.")
    return normalized


def _media_type(value: Any) -> str:
    if type(value) is not str or value != value.lower():
        raise AgentRunContractValidationError("agent artifact media type is invalid.")
    try:
        encoded = value.encode("ascii", errors="strict")
    except UnicodeEncodeError:
        raise AgentRunContractValidationError("agent artifact media type is invalid.") from None
    if (
        len(encoded) > AGENT_RUN_ARTIFACT_MAX_MEDIA_TYPE_BYTES
        or _MEDIA_TYPE_PATTERN.fullmatch(value) is None
    ):
        raise AgentRunContractValidationError("agent artifact media type is invalid.")
    return value


__all__ = [
    "AGENT_RUN_ARTIFACT_MAX_AGGREGATE_CONTENT_BYTES",
    "AGENT_RUN_ARTIFACT_MAX_BASE64_CHARACTERS",
    "AGENT_RUN_ARTIFACT_MAX_CONTENT_BYTES",
    "AGENT_RUN_ARTIFACT_MAX_COUNT",
    "AGENT_RUN_ARTIFACT_PUBLICATION_MAX_AGGREGATE_CONTENT_BYTES",
    "AGENT_RUN_ARTIFACT_PUBLICATION_MAX_CONTENT_BYTES",
    "AGENT_RUN_ARTIFACT_PROVIDER_RESULT_SCHEMA_ID",
    "AGENT_RUN_ARTIFACT_RESPONSE_SCHEMA_ID",
    "AgentRunArtifactDraft",
    "AgentRunArtifactPublication",
    "AgentRunArtifactProviderResult",
    "AgentRunArtifactResponse",
    "AgentRunNativeImageArtifactDrafts",
    "decode_agent_run_artifact_drafts",
    "validate_agent_run_artifact_drafts",
    "validate_agent_run_artifact_provider_result_payload",
    "validate_agent_run_artifact_response_payload",
    "validate_agent_run_native_image_artifact_drafts",
]
