"""Shared primitives for the ADR-123 sequential Run challenge contract."""

from __future__ import annotations

import base64
import binascii
import hmac
import re
import secrets
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any, final

from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunContextualRequest,
    AgentRunContractValidationError,
    validate_agent_run_request_payload,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_execution_authority import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
    SEQUENTIAL_RUN_COMPUTER_WARNING_ID,
    SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    AGENT_RUN_SEQUENTIAL_COMPUTER_PREDICATE_SCHEMA_ID,
    AgentRunSequentialContractValidationError,
    canonical_limit,
    exact_array,
    exact_object,
    free_text,
    integer,
    literal,
    optional_uuid,
    profile,
    required_true,
    schema,
    sha256,
    strict_json_snapshot,
    text,
    timestamp,
    uuid,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_worker_contracts import (
    AGENT_RUN_SEQUENTIAL_MAX_COMPUTER_ALLOWANCE,
    AGENT_RUN_SEQUENTIAL_MAX_PREDICATES,
)
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    ComputerResourceDescriptor,
    parse_computer_resource_descriptor,
    revalidate_computer_resource_descriptor,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    ComputerResourceBindingValidationError,
)
from branespace.kernel.domain.governance.computer_delegation_policy import MAX_EXACT_INTEGER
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
SEQUENTIAL_RUN_MAX_DELEGATION_LIFETIME_SECONDS = MAX_EXACT_INTEGER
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


_PREPARE_REQUEST_V1_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "agent_provider_id",
        "model_provider_id",
        "model_id",
        "presenter_session_id",
        "memory_mode",
        "memory_recall_provider_id",
        "memory_observe_provider_id",
        "memory_scope_id",
        "resource_reference",
        "computer_cwd",
        "computer_predicates",
        "computer_allowance",
        "delegation_lifetime_seconds",
        "request",
    }
)
_TOOL_PREPARE_FIELDS = frozenset(
    {
        "image_generation_provider_id",
        "image_generation_provider_plugin_id",
        "image_generation_model_id",
        "web_search_provider_id",
        "web_search_provider_plugin_id",
        "web_search_model_id",
    }
)
_PREPARE_REQUEST_V2_FIELDS = _PREPARE_REQUEST_V1_FIELDS | _TOOL_PREPARE_FIELDS
# Private compatibility alias used by the frozen response-construction validator.
_PREPARE_REQUEST_FIELDS = _PREPARE_REQUEST_V1_FIELDS
_DISPLAYED_PLAN_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "execution_profile",
        "challenge_id",
        "invocation_id",
        "host_generation_id",
        "command_name",
        "command_origin",
        "actor_id",
        "authority_scope",
        "presenter_id",
        "approval_method",
        "warning_id",
        "presenter_nonce",
        "presenter_session_id",
        "agent_worker_trust_class",
        "agent_worker_containment",
        "agent_provider_id",
        "agent_provider_plugin_id",
        "agent_runtime_artifact_revision",
        "model_provider_id",
        "model_provider_plugin_id",
        "model_id",
        "model_provider_class",
        "model_data_egress_class",
        "memory_mode",
        "memory_plugin_id",
        "memory_recall_provider_id",
        "memory_observe_provider_id",
        "memory_scope_id",
        "resource_reference",
        "resource_descriptor_digest",
        "principal_class",
        "computer_cwd",
        "computer_predicates",
        "computer_allowance",
        "delegation_lifetime_seconds",
        "concurrency",
        "agent_binding_digest",
        "computer_binding_digest",
        "policy_digest",
        "limits_digest",
        "computer_output_flow_id",
        "issued_at",
        "challenge_expires_at",
        "request_schema_id",
        "request",
    }
)

_EXACT_EXECUTABLE_PREDICATE_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "predicate_ordinal",
        "approval_requirement",
        "predicate_kind",
        "executable",
    }
)
_ADVERTISED_SHELL_PREDICATE_FIELDS = frozenset(
    _EXACT_EXECUTABLE_PREDICATE_FIELDS
    | {
        "shell_profile_id",
        "executable_revision",
        "dialect_id",
        "arbitrary_shell_script",
    }
)
_MEMORY_PLAN_FIELDS = (
    "memory_plugin_id",
    "memory_recall_provider_id",
    "memory_observe_provider_id",
    "memory_scope_id",
)
_MEMORY_PREPARE_FIELDS = (
    "memory_recall_provider_id",
    "memory_observe_provider_id",
    "memory_scope_id",
)


def _validate_computer_predicates(value: Any) -> Sequence[Mapping[str, Any]]:
    predicates = exact_array(value, "computer_predicates")
    if not 1 <= len(predicates) <= AGENT_RUN_SEQUENTIAL_MAX_PREDICATES:
        raise SequentialRunChallengeValidationError("computer_predicates cardinality is invalid.")
    normalized: list[Mapping[str, Any]] = []
    executables: set[str] = set()
    for expected_ordinal, item in enumerate(predicates, start=1):
        if type(item) is not dict:
            # strict_json_snapshot has already reduced accepted JSON objects to dict.
            raise SequentialRunChallengeValidationError(
                "computer_predicates must contain exact objects."
            )
        kind = item.get("predicate_kind")
        if kind == "exact_executable":
            fields = _EXACT_EXECUTABLE_PREDICATE_FIELDS
        elif kind == "advertised_shell":
            fields = _ADVERTISED_SHELL_PREDICATE_FIELDS
        else:
            raise SequentialRunChallengeValidationError("predicate_kind is unsupported.")
        predicate = exact_object(item, fields, "computer predicate")
        schema(predicate, AGENT_RUN_SEQUENTIAL_COMPUTER_PREDICATE_SCHEMA_ID)
        literal("predicate_ordinal", predicate["predicate_ordinal"], expected_ordinal)
        if predicate["approval_requirement"] not in {"run_delegated", "per_operation"}:
            raise SequentialRunChallengeValidationError("approval_requirement is unsupported.")
        executable = text("executable", predicate["executable"], maximum=4_096)
        if executable in executables:
            raise SequentialRunChallengeValidationError("computer_predicates repeat executable.")
        executables.add(executable)
        if kind == "advertised_shell":
            for field_name in ("shell_profile_id", "executable_revision", "dialect_id"):
                text(field_name, predicate[field_name])
            required_true("arbitrary_shell_script", predicate["arbitrary_shell_script"])
        normalized.append(predicate)
    return normalized


def _validate_optional_tool_provider_group(
    payload: Mapping[str, Any],
    *,
    prefix: str,
) -> None:
    fields = (
        f"{prefix}_provider_id",
        f"{prefix}_provider_plugin_id",
        f"{prefix}_model_id",
    )
    values = tuple(payload[field_name] for field_name in fields)
    if all(value is None for value in values):
        return
    if any(value is None for value in values):
        raise SequentialRunChallengeValidationError(
            f"{prefix} provider selection must be wholly null or wholly populated."
        )
    for field_name, value in zip(fields, values, strict=True):
        text(field_name, value)


def _validate_common_prepare_fields(payload: dict[str, Any], *, native_tools: bool) -> None:
    for field_name in ("agent_provider_id", "model_provider_id", "model_id"):
        text(field_name, payload[field_name])
    optional_uuid("presenter_session_id", payload["presenter_session_id"])
    _validate_memory_group(payload, fields=_MEMORY_PREPARE_FIELDS)
    if native_tools:
        _validate_optional_tool_provider_group(payload, prefix="image_generation")
        _validate_optional_tool_provider_group(payload, prefix="web_search")
    uuid("resource_reference", payload["resource_reference"])
    payload["computer_cwd"] = text(
        "computer_cwd",
        payload["computer_cwd"],
        maximum=4_096,
    )
    payload["computer_predicates"] = _validate_computer_predicates(payload["computer_predicates"])
    integer(
        "computer_allowance",
        payload["computer_allowance"],
        minimum=1,
        maximum=AGENT_RUN_SEQUENTIAL_MAX_COMPUTER_ALLOWANCE,
    )
    integer(
        "delegation_lifetime_seconds",
        payload["delegation_lifetime_seconds"],
        minimum=1,
        maximum=SEQUENTIAL_RUN_MAX_DELEGATION_LIFETIME_SECONDS,
    )
    payload["request"] = _validate_agent_request(payload["request"])
    request_metadata = payload["request"].get("metadata", {})
    operation_workspace = request_metadata.get("branespace.operation_workspace.v1")
    if (
        operation_workspace is not None
        and operation_workspace["working_directory"] != payload["computer_cwd"]
    ):
        raise SequentialRunChallengeValidationError(
            "operation workspace and approved computer working directory differ."
        )


def _validate_common_displayed_plan_fields(payload: dict[str, Any], *, remote=False) -> None:
    profile(payload)
    for field_name in ("challenge_id", "invocation_id", "host_generation_id"):
        uuid(field_name, payload[field_name])
    literal("command_name", payload["command_name"], SEQUENTIAL_RUN_COMMAND_NAME)
    if remote:
        from .remote_channels import validate_remote_presenter_fields

        try:
            validate_remote_presenter_fields(payload)
        except ValueError, KeyError, TypeError:
            raise SequentialRunChallengeValidationError("remote presenter is invalid.") from None
    else:
        _command_origin(payload["command_origin"])
        literal("actor_id", payload["actor_id"], SEQUENTIAL_RUN_ACTOR_ID)
        _validate_presenter_shape(payload)
    _authority_scope(payload["authority_scope"])
    literal("warning_id", payload["warning_id"], SEQUENTIAL_RUN_COMPUTER_WARNING_ID)
    _canonical_base64url_32("presenter_nonce", payload["presenter_nonce"])
    literal(
        "agent_worker_trust_class",
        payload["agent_worker_trust_class"],
        SEQUENTIAL_RUN_AGENT_WORKER_TRUST_CLASS,
    )
    literal(
        "agent_worker_containment",
        payload["agent_worker_containment"],
        SEQUENTIAL_RUN_AGENT_WORKER_CONTAINMENT,
    )
    for field_name in (
        "agent_provider_id",
        "agent_provider_plugin_id",
        "model_provider_id",
        "model_provider_plugin_id",
        "model_id",
    ):
        text(field_name, payload[field_name])
    sha256("agent_runtime_artifact_revision", payload["agent_runtime_artifact_revision"])
    if payload["agent_provider_plugin_id"] == payload["model_provider_plugin_id"]:
        raise SequentialRunChallengeValidationError(
            "agent and model providers must be owned by different plugins."
        )
    _validate_model_class_pair(payload)
    _validate_memory_group(payload, fields=_MEMORY_PLAN_FIELDS)
    uuid("resource_reference", payload["resource_reference"])
    sha256("resource_descriptor_digest", payload["resource_descriptor_digest"])
    literal("principal_class", payload["principal_class"], SEQUENTIAL_RUN_PRINCIPAL_CLASS)
    payload["computer_cwd"] = text(
        "computer_cwd",
        payload["computer_cwd"],
        maximum=4_096,
    )
    payload["computer_predicates"] = _validate_computer_predicates(payload["computer_predicates"])
    integer(
        "computer_allowance",
        payload["computer_allowance"],
        minimum=1,
        maximum=AGENT_RUN_SEQUENTIAL_MAX_COMPUTER_ALLOWANCE,
    )
    integer(
        "delegation_lifetime_seconds",
        payload["delegation_lifetime_seconds"],
        minimum=1,
        maximum=SEQUENTIAL_RUN_MAX_DELEGATION_LIFETIME_SECONDS,
    )
    literal("concurrency", payload["concurrency"], 1)
    for field_name in (
        "agent_binding_digest",
        "computer_binding_digest",
        "policy_digest",
        "limits_digest",
    ):
        sha256(field_name, payload[field_name])
    literal(
        "computer_output_flow_id",
        payload["computer_output_flow_id"],
        SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    )
    issued = _time("issued_at", payload["issued_at"])
    expires = _time("challenge_expires_at", payload["challenge_expires_at"])
    if expires != issued + timedelta(seconds=SEQUENTIAL_RUN_CHALLENGE_LIFETIME_SECONDS):
        raise SequentialRunChallengeValidationError(
            "challenge_expires_at must be exactly 300 seconds after issued_at."
        )
