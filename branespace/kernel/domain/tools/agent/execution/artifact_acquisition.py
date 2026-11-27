"""Agent file capture requests and bounded receipts for conversation or model use."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from branespace.kernel.domain.computer.resources.artifact_acquisition import (
    ComputerArtifactAcquisitionRequest,
)
from branespace.kernel.domain.models.model_inference_contextual import (
    MAX_CONTEXTUAL_ARTIFACT_BYTES,
    MAX_CONTEXTUAL_DISPLAY_NAME_BYTES,
    MAX_CONTEXTUAL_MEDIA_TYPE_BYTES,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.domain.tools.agent.authority.scopes import UNIFIED_FUNCTION_TOOLS_PROFILE
from branespace.kernel.domain.tools.agent.values.json_values import bounded_json_value
from branespace.kernel.domain.tools.agent.values.primitives import (
    AgentToolContractValidationError,
    require_correlation_id,
)

_ARTIFACT_FIELDS = frozenset(
    {"artifact_id", "version_id", "display_name", "media_type", "content_size_bytes"}
)
_MEDIA_TYPE = re.compile(r"[a-z0-9][a-z0-9!#$&^_.+-]*/[a-z0-9][a-z0-9!#$&^_.+-]*\Z")
COMPUTER_ARTIFACT_CALLBACK_ERROR_SCHEMA_ID = (
    "agent.run.computer_artifact_acquisition.callback_error.v1"
)


@dataclass(frozen=True, slots=True, repr=False)
class AgentComputerArtifactRequest:
    """An agent selects the use of a capture. The computer receives only the exact read."""

    payload: Mapping[str, Any]
    read_request: ComputerArtifactAcquisitionRequest = field(init=False)

    def __post_init__(self) -> None:
        value = self.payload
        if not isinstance(value, Mapping) or type(value.get("schema_version")) is not int:
            raise AgentToolContractValidationError("computer_artifact_request_invalid")
        if value["schema_version"] == 2:
            if (
                set(value) != {"schema_version", "path", "purpose"}
                or type(value["purpose"]) is not str
                or value["purpose"] not in ("preview", "inspect")
            ):
                raise AgentToolContractValidationError("computer_artifact_request_invalid")
            read = ComputerArtifactAcquisitionRequest({"schema_version": 1, "path": value["path"]})
        else:
            read = ComputerArtifactAcquisitionRequest(value)
        object.__setattr__(self, "read_request", read)
        object.__setattr__(self, "payload", freeze_json_like(dict(value)))

    @classmethod
    def from_payload(cls, value: Any) -> AgentComputerArtifactRequest:
        return cls(value)

    @property
    def path(self) -> str:
        return self.read_request.path

    @property
    def preview_only(self) -> bool:
        return self.payload.get("purpose") == "preview"

    def require_profile(self, profile: str) -> None:
        if self.payload["schema_version"] == 2 and profile != UNIFIED_FUNCTION_TOOLS_PROFILE:
            raise AgentToolContractValidationError("computer_artifact_request_invalid")

    def result(self, state: str, *, artifact=None) -> Mapping[str, Any]:
        value = {"schema_version": self.payload["schema_version"], "state": state}
        if artifact is not None:
            value["artifact"] = artifact
        return ComputerArtifactAcquisitionResult.for_request(self, value).payload


@dataclass(frozen=True, slots=True, repr=False)
class ComputerArtifactAcquisitionCallbackError:
    """Additive failed callback frame; no historical error identity is widened."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        value = bounded_json_value(self.payload, maximum_bytes=4096)
        if (
            not isinstance(value, Mapping)
            or set(value) != {"schema_id", "schema_version", "role", "reason"}
            or value["schema_id"] != COMPUTER_ARTIFACT_CALLBACK_ERROR_SCHEMA_ID
            or type(value["schema_version"]) is not int
            or value["schema_version"] != 1
            or value["role"] != "computer_artifact_acquisition"
            or type(value["reason"]) is not str
            or value["reason"]
            not in {
                "cancelled",
                "authority_denied",
                "binding_changed",
                "unavailable",
                "provider_failed",
                "response_invalid",
                "outcome_unknown",
                "protocol_invalid",
            }
        ):
            raise AgentToolContractValidationError("computer_artifact_callback_error_invalid")
        object.__setattr__(self, "payload", value)


@dataclass(frozen=True, slots=True, repr=False)
class ComputerArtifactAcquisitionResult:
    """No bytes, paths, storage handles or permission can be returned to the Engine."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        value = bounded_json_value(self.payload, maximum_bytes=4096)
        if not isinstance(value, Mapping):
            raise AgentToolContractValidationError("computer_artifact_result_invalid")
        state = value.get("state")
        version = value.get("schema_version")
        states = ("admitted", "denied", "unavailable")
        if version == 2:
            states += ("attached_to_conversation",)
        has_artifact = state in ("admitted", "attached_to_conversation")
        if (
            type(version) is not int
            or version not in (1, 2)
            or type(state) is not str
            or state not in states
            or set(value) != {"schema_version", "state"} | ({"artifact"} if has_artifact else set())
        ):
            raise AgentToolContractValidationError("computer_artifact_result_invalid")
        if has_artifact:
            artifact = value["artifact"]
            if not isinstance(artifact, Mapping) or set(artifact) != _ARTIFACT_FIELDS:
                raise AgentToolContractValidationError("computer_artifact_result_invalid")
            require_correlation_id(artifact["artifact_id"])
            require_correlation_id(artifact["version_id"])
            name = artifact["display_name"]
            media_type = artifact["media_type"]
            size = artifact["content_size_bytes"]
            if (
                type(name) is not str
                or not name
                or name != name.strip()
                or name != unicodedata.normalize("NFC", name)
                or name in {".", ".."}
                or "/" in name
                or "\\" in name
                or not name.isprintable()
                or len(name.encode("utf-8")) > MAX_CONTEXTUAL_DISPLAY_NAME_BYTES
                or type(media_type) is not str
                or _MEDIA_TYPE.fullmatch(media_type) is None
                or len(media_type.encode("utf-8")) > MAX_CONTEXTUAL_MEDIA_TYPE_BYTES
                or type(size) is not int
                or not 0 <= size <= MAX_CONTEXTUAL_ARTIFACT_BYTES
            ):
                raise AgentToolContractValidationError("computer_artifact_result_invalid")
        object.__setattr__(self, "payload", value)

    @classmethod
    def for_request(
        cls, request: AgentComputerArtifactRequest, value: Any
    ) -> ComputerArtifactAcquisitionResult:
        result = cls(value)
        success = "attached_to_conversation" if request.preview_only else "admitted"
        if result.payload["schema_version"] != request.payload["schema_version"] or result.payload[
            "state"
        ] not in ("denied", "unavailable", success):
            raise AgentToolContractValidationError("computer_artifact_result_invalid")
        return result
