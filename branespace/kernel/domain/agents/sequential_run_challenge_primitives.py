"""Shared primitives for the ADR-123 sequential Run challenge contract."""

from __future__ import annotations

import base64
import binascii
import hmac
import re
import secrets
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, final

from branespace.kernel.domain.agents.agent_run_contracts import (
    AgentRunContextualRequest,
    AgentRunContractValidationError,
    validate_agent_run_request_payload,
)
from branespace.kernel.domain.agents.sequential_computer_execution_authority import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
    SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
)
from branespace.kernel.domain.agents.sequential_contract_primitives import (
    AgentRunSequentialContractValidationError,
    canonical_limit,
    free_text,
    optional_uuid,
    strict_json_snapshot,
    text,
    timestamp,
    uuid,
)
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    ComputerResourceDescriptor,
    parse_computer_resource_descriptor,
    revalidate_computer_resource_descriptor,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    ComputerResourceBindingValidationError,
)
from branespace.kernel.domain.models.model_inference_authority import (
    ModelInferenceAuthorityScope,
    ModelInferenceAuthorityValidationError,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like

__all__ = (
    "SEQUENTIAL_RUN_ACTOR_ID",
    "SEQUENTIAL_RUN_AGENT_WORKER_CONTAINMENT",
    "SEQUENTIAL_RUN_AGENT_WORKER_TRUST_CLASS",
    "SEQUENTIAL_RUN_APPROVAL_DECISION_RESULT_SCHEMA_ID",
    "SEQUENTIAL_RUN_APPROVAL_DECISION_SCHEMA_ID",
    "SEQUENTIAL_RUN_CHALLENGE_LIFETIME_SECONDS",
    "SEQUENTIAL_RUN_CHALLENGE_PACKET_SCHEMA_ID",
    "SEQUENTIAL_RUN_CHALLENGE_TOKEN_BYTES",
    "SEQUENTIAL_RUN_CHALLENGE_TOKEN_CHARACTERS",
    "SEQUENTIAL_RUN_COMMAND_NAME",
    "SEQUENTIAL_RUN_DISPLAYED_PLAN_SCHEMA_ID",
    "SEQUENTIAL_RUN_MAX_AGENT_REQUEST_BYTES",
    "SEQUENTIAL_RUN_MAX_CHALLENGE_PACKET_BYTES",
    "SEQUENTIAL_RUN_MAX_DELEGATION_LIFETIME_SECONDS",
    "SEQUENTIAL_RUN_MAX_DISPLAYED_PLAN_ENVELOPE_BYTES",
    "SEQUENTIAL_RUN_MAX_INITIAL_APPROVAL_DECISION_BYTES",
    "SEQUENTIAL_RUN_MAX_PREPARE_REQUEST_BYTES",
    "SEQUENTIAL_RUN_MAX_PREPARE_RESULT_BYTES",
    "SEQUENTIAL_RUN_PLAN_COMMITMENT_PROTOCOL",
    "SEQUENTIAL_RUN_PREPARE_REQUEST_SCHEMA_ID",
    "SEQUENTIAL_RUN_PREPARE_REQUEST_V2_SCHEMA_ID",
    "SEQUENTIAL_RUN_PREPARE_RESULT_SCHEMA_ID",
    "SEQUENTIAL_RUN_PRINCIPAL_CLASS",
    "SEQUENTIAL_RUN_SUPERVISED_CHALLENGE_SCHEMA_ID",
    "SequentialRunApprovalDecisionResultState",
    "SequentialRunApprovalDecisionValue",
    "SequentialRunChallengeToken",
    "SequentialRunChallengeValidationError",
    "SequentialRunSupervisedChallengeInvalidationCode",
    "SequentialRunSupervisedChallengeState",
    "generate_sequential_run_presenter_nonce",
    "validate_sequential_agent_run_request_payload",
)

SEQUENTIAL_RUN_PREPARE_REQUEST_SCHEMA_ID = "agent.run.prepare_request.sequential_trusted_host.v1"
SEQUENTIAL_RUN_PREPARE_REQUEST_V2_SCHEMA_ID = "agent.run.prepare_request.sequential_trusted_host.v2"
SEQUENTIAL_RUN_CHALLENGE_PACKET_SCHEMA_ID = "agent.run.challenge_packet.sequential_trusted_host.v1"
SEQUENTIAL_RUN_PREPARE_RESULT_SCHEMA_ID = "agent.run.prepare_result.sequential_trusted_host.v1"
SEQUENTIAL_RUN_DISPLAYED_PLAN_SCHEMA_ID = "agent.run.plan.sequential_trusted_host.v1"
SEQUENTIAL_RUN_APPROVAL_DECISION_SCHEMA_ID = (
    "agent.run.approval_decision.sequential_trusted_host.v1"
)
SEQUENTIAL_RUN_APPROVAL_DECISION_RESULT_SCHEMA_ID = "agent.run.approval_decision_result.v1"
SEQUENTIAL_RUN_SUPERVISED_CHALLENGE_SCHEMA_ID = (
    "agent.run.supervised_challenge.sequential_trusted_host.v1"
)
SEQUENTIAL_RUN_PLAN_COMMITMENT_PROTOCOL = "agent.run.plan_commitment.hmac_sha256.v1"

SEQUENTIAL_RUN_COMMAND_NAME = "kernel.agent_runs.invoke"
SEQUENTIAL_RUN_ACTOR_ID = "local.node.operator"
SEQUENTIAL_RUN_PRINCIPAL_CLASS = "current_user"
SEQUENTIAL_RUN_AGENT_WORKER_TRUST_CLASS = "trusted_local_plugin"
SEQUENTIAL_RUN_AGENT_WORKER_CONTAINMENT = "none"
SEQUENTIAL_RUN_CHALLENGE_TOKEN_BYTES = 32
SEQUENTIAL_RUN_CHALLENGE_TOKEN_CHARACTERS = 43
SEQUENTIAL_RUN_CHALLENGE_LIFETIME_SECONDS = 300
SEQUENTIAL_RUN_MAX_DELEGATION_LIFETIME_SECONDS = 3_600
SEQUENTIAL_RUN_MAX_AGENT_REQUEST_BYTES = 1_048_576
SEQUENTIAL_RUN_MAX_PREPARE_REQUEST_BYTES = 2_000_000
SEQUENTIAL_RUN_MAX_CHALLENGE_PACKET_BYTES = 2_097_152
SEQUENTIAL_RUN_MAX_DISPLAYED_PLAN_ENVELOPE_BYTES = 2_097_152
SEQUENTIAL_RUN_MAX_PREPARE_RESULT_BYTES = 4_194_304
SEQUENTIAL_RUN_MAX_INITIAL_APPROVAL_DECISION_BYTES = 4_194_304

_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{43}$", re.ASCII)
_FINGERPRINT_PATTERN = re.compile(r"^[0-9a-f]{16}$", re.ASCII)
_HMAC_PATTERN = re.compile(r"^hmac-sha256:[0-9a-f]{64}$", re.ASCII)
_PRESET_ID_PATTERN = re.compile(r"^preset_[0-9a-f]{32}$", re.ASCII)
_PRESET_REVISION_PATTERN = re.compile(r"^rev_[0-9a-f]{32}$", re.ASCII)
_CONVERSATION_TURN_METADATA_KEY = "branespace.conversation_turn.v1"
_CONVERSATION_CONTEXT_METADATA_KEY = "branespace.conversation_context.v1"
_OPERATION_WORKSPACE_METADATA_KEY = "branespace.operation_workspace.v1"
_CONVERSATION_TURN_METADATA_FIELDS = frozenset(
    {
        "schema_version",
        "turn_id",
        "conversation_id",
        "preset_id",
        "preset_revision",
        "conversation_authority_agent_provider_id",
        "conversation_authority_agent_provider_plugin_id",
        "accepted_event_id",
        "claimed_generation_id",
    }
)
_CONVERSATION_CONTEXT_METADATA_FIELDS = frozenset({"schema_version", "truncated", "messages"})
_CONVERSATION_CONTEXT_MESSAGE_FIELDS = frozenset({"role", "content"})
_CONVERSATION_CONTEXT_TEXT_BLOCK_FIELDS = frozenset({"type", "text"})
_CONVERSATION_CONTEXT_MAX_MESSAGES = 64
_CONVERSATION_CONTEXT_MAX_BLOCKS_PER_MESSAGE = 64
_CONVERSATION_CONTEXT_MAX_TEXT_BYTES = 262_144
_OPERATION_WORKSPACE_METADATA_FIELDS = frozenset(
    {
        "schema_version",
        "working_directory",
        "input_directory",
        "output_directory",
        "input_files",
        "output_limits",
    }
)
_OPERATION_WORKSPACE_OUTPUT_LIMIT_FIELDS = frozenset(
    {"max_files", "max_file_bytes", "max_aggregate_bytes"}
)
_OPERATION_WORKSPACE_MAX_PATH_BYTES = 16_384
_OPERATION_WORKSPACE_MAX_INPUT_FILES = 8
_OPERATION_WORKSPACE_MAX_FILE_NAME_BYTES = 255
_OPERATION_WORKSPACE_OUTPUT_MAX_FILES = 4
_OPERATION_WORKSPACE_OUTPUT_MAX_FILE_BYTES = 786_432
_OPERATION_WORKSPACE_OUTPUT_MAX_AGGREGATE_BYTES = 2 * 1024 * 1024

SequentialRunChallengeValidationError = AgentRunSequentialContractValidationError


class SequentialRunSupervisedChallengeState(StrEnum):
    PREPARED = "prepared"
    APPROVED = "approved"
    CONSUMED = "consumed"
    EXPIRED = "expired"
    INVALIDATED = "invalidated"


class SequentialRunSupervisedChallengeInvalidationCode(StrEnum):
    EXPIRED = "expired"
    GENERATION_CHANGED = "generation_changed"
    AGENT_BINDING_CHANGED = "agent_binding_changed"
    COMPUTER_BINDING_CHANGED = "computer_binding_changed"
    POLICY_CHANGED = "policy_changed"
    LIMITS_CHANGED = "limits_changed"
    PREDICATE_CHANGED = "predicate_changed"
    PRESENTER_DENIED = "presenter_denied"
    REPLACED = "replaced"
    MEMORY_OWNER_UNAVAILABLE = "memory_owner_unavailable"


class SequentialRunApprovalDecisionValue(StrEnum):
    APPROVE = "approve"
    DENY = "deny"


class SequentialRunApprovalDecisionResultState(StrEnum):
    APPROVED = "approved"
    DENIED = "denied"
    EXPIRED = "expired"
    ALREADY_DECIDED = "already_decided"
    UNAVAILABLE = "unavailable"
    OUTCOME_UNKNOWN = "outcome_unknown"


@final
class SequentialRunChallengeToken:
    """A redacted, immutable 256-bit Run challenge token."""

    __slots__ = ("__key",)
    __hash__ = None

    def __new__(cls, token_bytes: bytes) -> SequentialRunChallengeToken:
        if cls is not SequentialRunChallengeToken:
            raise TypeError("SequentialRunChallengeToken cannot be subclassed.")
        if (
            type(token_bytes) is not bytes
            or len(token_bytes) != SEQUENTIAL_RUN_CHALLENGE_TOKEN_BYTES
        ):
            raise SequentialRunChallengeValidationError(
                "challenge token must contain exactly 32 bytes."
            )
        instance = super().__new__(cls)
        object.__setattr__(instance, "_SequentialRunChallengeToken__key", token_bytes)
        return instance

    def __setattr__(self, name: str, value: object) -> None:
        del name, value
        raise AttributeError("SequentialRunChallengeToken is immutable.")

    def __repr__(self) -> str:
        return "<SequentialRunChallengeToken redacted>"

    def __str__(self) -> str:
        return "<redacted>"

    def __eq__(self, other: object) -> bool:
        return type(other) is SequentialRunChallengeToken and hmac.compare_digest(
            self.__key,
            other.__key,
        )

    def __reduce__(self) -> object:
        raise TypeError("SequentialRunChallengeToken cannot be pickled.")

    def __reduce_ex__(self, protocol: int) -> object:
        del protocol
        raise TypeError("SequentialRunChallengeToken cannot be pickled.")

    def __getstate__(self) -> object:
        raise TypeError("SequentialRunChallengeToken cannot be serialized.")

    @classmethod
    def from_transport_value(cls, value: str) -> SequentialRunChallengeToken:
        if (
            type(value) is not str
            or len(value) != SEQUENTIAL_RUN_CHALLENGE_TOKEN_CHARACTERS
            or _TOKEN_PATTERN.fullmatch(value) is None
        ):
            raise SequentialRunChallengeValidationError(
                "challenge token transport value is not canonical base64url."
            )
        try:
            decoded = base64.b64decode(value + "=", altchars=b"-_", validate=True)
        except (binascii.Error, ValueError) as exc:
            raise SequentialRunChallengeValidationError(
                "challenge token transport value is not canonical base64url."
            ) from exc
        token = cls(decoded)
        if token.to_transport_value() != value:
            raise SequentialRunChallengeValidationError(
                "challenge token transport value is not canonical base64url."
            )
        return token

    @classmethod
    def generate(
        cls,
        random_bytes: Callable[[int], bytes] = secrets.token_bytes,
    ) -> SequentialRunChallengeToken:
        if not callable(random_bytes):
            raise SequentialRunChallengeValidationError("random_bytes must be callable.")
        return cls(random_bytes(SEQUENTIAL_RUN_CHALLENGE_TOKEN_BYTES))

    def to_transport_value(self) -> str:
        return base64.urlsafe_b64encode(self.__key).rstrip(b"=").decode("ascii")

    def _hmac_sha256(self, message: bytes) -> bytes:
        return hmac.digest(self.__key, message, "sha256")


def generate_sequential_run_presenter_nonce(
    random_bytes: Callable[[int], bytes] = secrets.token_bytes,
) -> str:
    """Generate one canonical 32-byte, unpadded base64url presenter nonce."""

    if not callable(random_bytes):
        raise SequentialRunChallengeValidationError("random_bytes must be callable.")
    nonce_bytes = random_bytes(SEQUENTIAL_RUN_CHALLENGE_TOKEN_BYTES)
    if type(nonce_bytes) is not bytes or len(nonce_bytes) != SEQUENTIAL_RUN_CHALLENGE_TOKEN_BYTES:
        raise SequentialRunChallengeValidationError(
            "presenter nonce entropy must contain exactly 32 bytes."
        )
    return base64.urlsafe_b64encode(nonce_bytes).rstrip(b"=").decode("ascii")


def _validate_memory_group(
    payload: Mapping[str, Any],
    *,
    fields: tuple[str, ...],
) -> None:
    mode = payload["memory_mode"]
    if mode == "disabled":
        if any(payload[field_name] is not None for field_name in fields):
            raise SequentialRunChallengeValidationError(
                "disabled Memory identities must all be null."
            )
        return
    if mode == "bound":
        for field_name in fields:
            text(field_name, payload[field_name])
        return
    raise SequentialRunChallengeValidationError("memory_mode is unsupported.")


def _validate_model_class_pair(payload: Mapping[str, Any]) -> None:
    try:
        ModelInferenceAuthorityScope.from_parts(
            provider_id=payload["model_provider_id"],
            provider_plugin_id=payload["model_provider_plugin_id"],
            provider_class=payload["model_provider_class"],
            model_id=payload["model_id"],
            data_egress_class=payload["model_data_egress_class"],
            connection_type_id=None,
        )
    except ModelInferenceAuthorityValidationError as exc:
        raise SequentialRunChallengeValidationError(
            "model provider class and data egress class are invalid."
        ) from exc


def _validate_presenter_shape(payload: Mapping[str, Any]) -> None:
    origin = payload["command_origin"]
    session_id = optional_uuid("presenter_session_id", payload["presenter_session_id"])
    pair = (payload["presenter_id"], payload["approval_method"])
    cli_pair = (
        SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
        SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    )
    web_pair = (
        SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
        SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
    )
    if pair == cli_pair and session_id is None:
        if origin == "local.http" and any(
            item["approval_requirement"] != "run_delegated"
            for item in payload.get("computer_predicates", ())
        ):
            raise SequentialRunChallengeValidationError(
                "HTTP-selected CLI presentation requires only run-delegated predicates."
            )
        return
    if pair == web_pair and origin == "local.http" and session_id is not None:
        return
    raise SequentialRunChallengeValidationError(
        "presenter, method, origin, and session fields are inconsistent."
    )


def _validate_agent_request(value: Any) -> Mapping[str, Any]:
    snapshot = strict_json_snapshot(value, "agent Run request")
    if type(snapshot) is not dict:
        raise SequentialRunChallengeValidationError("agent Run request must be an exact object.")
    try:
        metadata = snapshot.get("metadata", {})
        if metadata:
            base = {**snapshot, "metadata": {}}
            request = dict(
                AgentRunContextualRequest.from_payload(base).payload
                if "attachments" in snapshot
                else validate_agent_run_request_payload(base)
            )
            request["metadata"] = _validate_conversation_request_metadata(metadata)
        elif "attachments" in snapshot:
            request = AgentRunContextualRequest.from_payload(snapshot).payload
        else:
            request = validate_agent_run_request_payload(snapshot)
    except AgentRunContractValidationError as exc:
        raise SequentialRunChallengeValidationError(
            "request is not an exact supported sequential agent Run request."
        ) from exc
    canonical_limit(
        request,
        maximum=SEQUENTIAL_RUN_MAX_AGENT_REQUEST_BYTES,
        label="agent Run request",
    )
    return freeze_json_like(request)


def validate_sequential_agent_run_request_payload(value: Any) -> Mapping[str, Any]:
    """Validate the closed agent request carried by a sequential prepare envelope."""

    return _validate_agent_request(value)


def _validate_conversation_request_metadata(value: Any) -> Mapping[str, Any]:
    metadata = strict_json_snapshot(value, "sequential conversation metadata")
    if type(metadata) is not dict or set(metadata) != {
        _CONVERSATION_TURN_METADATA_KEY,
        _CONVERSATION_CONTEXT_METADATA_KEY,
        _OPERATION_WORKSPACE_METADATA_KEY,
    }:
        raise SequentialRunChallengeValidationError(
            "sequential conversation metadata fields are invalid."
        )
    turn = metadata[_CONVERSATION_TURN_METADATA_KEY]
    if type(turn) is not dict or set(turn) != _CONVERSATION_TURN_METADATA_FIELDS:
        raise SequentialRunChallengeValidationError(
            "sequential conversation turn metadata is invalid."
        )
    if type(turn["schema_version"]) is not int or turn["schema_version"] != 1:
        raise SequentialRunChallengeValidationError(
            "sequential conversation turn metadata version is invalid."
        )
    for field_name in (
        "turn_id",
        "conversation_id",
        "accepted_event_id",
        "claimed_generation_id",
    ):
        uuid(f"sequential conversation {field_name}", turn[field_name])
    if (
        type(turn["preset_id"]) is not str
        or _PRESET_ID_PATTERN.fullmatch(turn["preset_id"]) is None
        or type(turn["preset_revision"]) is not str
        or _PRESET_REVISION_PATTERN.fullmatch(turn["preset_revision"]) is None
    ):
        raise SequentialRunChallengeValidationError(
            "sequential conversation preset identity is invalid."
        )
    for field_name in (
        "conversation_authority_agent_provider_id",
        "conversation_authority_agent_provider_plugin_id",
    ):
        text(f"sequential conversation {field_name}", turn[field_name], maximum=255)

    context = metadata[_CONVERSATION_CONTEXT_METADATA_KEY]
    if type(context) is not dict or set(context) != _CONVERSATION_CONTEXT_METADATA_FIELDS:
        raise SequentialRunChallengeValidationError(
            "sequential conversation context metadata is invalid."
        )
    messages = context["messages"]
    if (
        type(context["schema_version"]) is not int
        or context["schema_version"] != 1
        or type(context["truncated"]) is not bool
        or type(messages) is not list
        or len(messages) > _CONVERSATION_CONTEXT_MAX_MESSAGES
    ):
        raise SequentialRunChallengeValidationError(
            "sequential conversation context metadata is invalid."
        )
    for message in messages:
        if (
            type(message) is not dict
            or set(message) != _CONVERSATION_CONTEXT_MESSAGE_FIELDS
            or message["role"] not in {"user", "assistant"}
            or type(message["content"]) is not list
            or not message["content"]
            or len(message["content"]) > _CONVERSATION_CONTEXT_MAX_BLOCKS_PER_MESSAGE
        ):
            raise SequentialRunChallengeValidationError(
                "sequential conversation context message is invalid."
            )
        for block in message["content"]:
            if (
                type(block) is not dict
                or set(block) != _CONVERSATION_CONTEXT_TEXT_BLOCK_FIELDS
                or block["type"] != "text"
            ):
                raise SequentialRunChallengeValidationError(
                    "sequential conversation context text block is invalid."
                )
            free_text(
                "sequential conversation context text",
                block["text"],
                maximum=_CONVERSATION_CONTEXT_MAX_TEXT_BYTES,
            )

    workspace = metadata[_OPERATION_WORKSPACE_METADATA_KEY]
    if (
        type(workspace) is not dict
        or set(workspace) != _OPERATION_WORKSPACE_METADATA_FIELDS
        or type(workspace["schema_version"]) is not int
        or workspace["schema_version"] != 1
        or type(workspace["input_files"]) is not list
        or len(workspace["input_files"]) > _OPERATION_WORKSPACE_MAX_INPUT_FILES
    ):
        raise SequentialRunChallengeValidationError(
            "sequential operation workspace metadata is invalid."
        )
    paths: dict[str, Path] = {}
    for field_name in ("working_directory", "input_directory", "output_directory"):
        raw_path = text(
            f"sequential operation workspace {field_name}",
            workspace[field_name],
            maximum=_OPERATION_WORKSPACE_MAX_PATH_BYTES,
        )
        if "\x00" in raw_path:
            raise SequentialRunChallengeValidationError(
                "sequential operation workspace path is invalid."
            )
        path = Path(raw_path)
        if not path.is_absolute() or str(path) != raw_path:
            raise SequentialRunChallengeValidationError(
                "sequential operation workspace path is not absolute and normalized."
            )
        paths[field_name] = path
    working_directory = paths["working_directory"]
    workspace_root = working_directory.parent
    if (
        working_directory.name != "work"
        or paths["input_directory"] != workspace_root / "inputs"
        or paths["output_directory"] != workspace_root / "outputs"
    ):
        raise SequentialRunChallengeValidationError(
            "sequential operation workspace paths are not exact sibling directories."
        )
    for file_name in workspace["input_files"]:
        text(
            "sequential operation workspace input file name",
            file_name,
            maximum=_OPERATION_WORKSPACE_MAX_FILE_NAME_BYTES,
        )
        if file_name in {".", ".."} or "/" in file_name or "\\" in file_name or "\x00" in file_name:
            raise SequentialRunChallengeValidationError(
                "sequential operation workspace input file name is invalid."
            )
    if len(set(workspace["input_files"])) != len(workspace["input_files"]):
        raise SequentialRunChallengeValidationError(
            "sequential operation workspace input file names are invalid."
        )
    output_limits = workspace["output_limits"]
    if (
        type(output_limits) is not dict
        or set(output_limits) != _OPERATION_WORKSPACE_OUTPUT_LIMIT_FIELDS
        or type(output_limits["max_files"]) is not int
        or output_limits["max_files"] != _OPERATION_WORKSPACE_OUTPUT_MAX_FILES
        or type(output_limits["max_file_bytes"]) is not int
        or output_limits["max_file_bytes"] != _OPERATION_WORKSPACE_OUTPUT_MAX_FILE_BYTES
        or type(output_limits["max_aggregate_bytes"]) is not int
        or output_limits["max_aggregate_bytes"] != _OPERATION_WORKSPACE_OUTPUT_MAX_AGGREGATE_BYTES
    ):
        raise SequentialRunChallengeValidationError(
            "sequential operation workspace output limits are invalid."
        )
    return freeze_json_like(metadata)


def _parse_descriptor(value: Any) -> ComputerResourceDescriptor:
    try:
        return parse_computer_resource_descriptor(value)
    except ComputerResourceBindingValidationError as exc:
        raise SequentialRunChallengeValidationError(
            "safe computer resource descriptor is invalid."
        ) from exc


def _revalidate_descriptor(value: Any) -> ComputerResourceDescriptor:
    try:
        return revalidate_computer_resource_descriptor(value)
    except ComputerResourceBindingValidationError as exc:
        raise SequentialRunChallengeValidationError(
            "safe computer resource descriptor is invalid."
        ) from exc


def _token(value: SequentialRunChallengeToken | str) -> SequentialRunChallengeToken:
    if type(value) is SequentialRunChallengeToken:
        return value
    if type(value) is str:
        return SequentialRunChallengeToken.from_transport_value(value)
    raise SequentialRunChallengeValidationError(
        "challenge_token must be an exact token or canonical transport value."
    )


def _canonical_base64url_32(field_name: str, value: Any) -> str:
    if type(value) is not str:
        raise SequentialRunChallengeValidationError(
            f"{field_name} must be canonical 32-byte base64url."
        )
    try:
        decoded = base64.b64decode(value + "=", altchars=b"-_", validate=True)
    except (binascii.Error, ValueError) as exc:
        raise SequentialRunChallengeValidationError(
            f"{field_name} must be canonical 32-byte base64url."
        ) from exc
    if (
        len(value) != 43
        or _TOKEN_PATTERN.fullmatch(value) is None
        or len(decoded) != 32
        or base64.urlsafe_b64encode(decoded).rstrip(b"=").decode("ascii") != value
    ):
        raise SequentialRunChallengeValidationError(
            f"{field_name} must be canonical 32-byte base64url."
        )
    return value


def _hmac_sha256(field_name: str, value: Any) -> str:
    if type(value) is not str or _HMAC_PATTERN.fullmatch(value) is None:
        raise SequentialRunChallengeValidationError(
            f"{field_name} must be a canonical HMAC-SHA-256 commitment."
        )
    return value


def _hmac_bytes(value: str) -> bytes:
    return bytes.fromhex(_hmac_sha256("commitment", value)[len("hmac-sha256:") :])


def _fingerprint(value: Any) -> str:
    if type(value) is not str or _FINGERPRINT_PATTERN.fullmatch(value) is None:
        raise SequentialRunChallengeValidationError(
            "fingerprint must be exactly 16 lowercase hexadecimal characters."
        )
    return value


def _command_origin(value: Any) -> str:
    if type(value) is not str or value not in {"local.cli", "local.http"}:
        raise SequentialRunChallengeValidationError(
            "command_origin must be local.cli or local.http."
        )
    return value


def _authority_scope(value: Any) -> str:
    scope = text("authority_scope", value, maximum=8_192)
    if "\x00" in scope:
        raise SequentialRunChallengeValidationError("authority_scope is invalid.")
    return scope


def _time(field_name: str, value: Any) -> datetime:
    exact = timestamp(field_name, value)
    return datetime.strptime(exact, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def _optional_time(field_name: str, value: Any) -> datetime | None:
    return None if value is None else _time(field_name, value)


def _format_time(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_enum(field_name: str, value: Any, enum_type: type[StrEnum]) -> Any:
    if isinstance(value, enum_type):
        return value
    if type(value) is not str:
        raise SequentialRunChallengeValidationError(f"{field_name} is unsupported.")
    try:
        return enum_type(value)
    except ValueError as exc:
        raise SequentialRunChallengeValidationError(f"{field_name} is unsupported.") from exc


def _require_exact_type(field_name: str, value: Any, expected: type[Any]) -> None:
    if type(value) is not expected:
        raise SequentialRunChallengeValidationError(
            f"{field_name} must be an exact {expected.__name__}."
        )
