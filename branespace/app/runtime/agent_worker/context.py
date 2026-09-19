"""Private child-side structural ABI for one sequential agent Run worker."""

from __future__ import annotations

import json
import math
import threading
import unicodedata
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, NoReturn, final
from urllib.parse import urlsplit

from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunRequest
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_LIVE_SEQUENTIAL_EXECUTION_PROFILES,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.skills.skill_resources import (
    SKILL_EXECUTION_PROFILES,
    validate_skill_request,
    validate_skill_result,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    validate_computer_execution_response_payload,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_MAX_CONTENT_BYTES,
    IMAGE_GENERATE_MEDIA_TYPES,
)
from branespace.kernel.domain.tools.capabilities.web_search import (
    WEB_SEARCH_MAX_ANSWER_CHARACTERS,
    WEB_SEARCH_MAX_ANSWER_UTF8_BYTES,
    WEB_SEARCH_MAX_SOURCE_TITLE_CHARACTERS,
    WEB_SEARCH_MAX_SOURCE_TITLE_UTF8_BYTES,
    WEB_SEARCH_MAX_SOURCE_URL_BYTES,
    normalize_web_search_source_url,
)

__all__: tuple[str, ...] = ()

_CONTEXT_SCHEMA_ID = "agent.run.sequential.provider_context.v1"
_NATIVE_TOOL_EXECUTION_PROFILES = frozenset(
    {
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    }
)
_EXECUTION_PROFILES = AGENT_RUN_LIVE_SEQUENTIAL_EXECUTION_PROFILES
_DEFAULT_EXECUTION_PROFILE = "agent.run.sequential.trusted_host.v1"
_SETTINGS_SCHEMA_ID = "agent.run.sequential.worker_settings.v1"
_COMPUTER_PLAN_SCHEMA_ID = "agent.run.sequential.computer_plan.v1"
_MEMORY_SHADOW_SCHEMA_ID = "agent.run.sequential.memory_recall_size_shadow.v1"
_MEMORY_RESULT_SCHEMA_ID = "agent.run.sequential.memory_recall_result.v1"
_MODEL_RESULT_SCHEMA_ID = "agent.run.sequential.model_callback_result.v1"
_COMPUTER_RESULT_SCHEMA_ID = "agent.run.sequential.computer_callback_result.v1"
_IMAGE_GENERATION_RESULT_SCHEMA_ID = "agent.run.sequential.image_generation_result.v1"
_WEB_SEARCH_RESULT_SCHEMA_ID = "agent.run.sequential.web_search_result.v1"
_CALLBACK_ERROR_SCHEMA_ID = "agent.run.sequential.callback_error.v1"

_FRAME_BYTES = 4_194_304
_MEMORY_RESULT_BYTES = 2_097_152
_MODEL_RESULT_BYTES = 2_097_152
_COMPUTER_RESULT_BYTES = 3_145_728
_NATIVE_TOOL_RESULT_BYTES = 524_288
_ACTIVITY_ITEM_BYTES = 16 * 1024
_SIGNED_64_MAX = (1 << 63) - 1
_MEMORY_ITEM_COUNT = 32
_MEMORY_ITEM_CHARACTERS = 8_192
_MEMORY_AGGREGATE_BYTES = 1_048_576
_MAPPING_PROXY_TYPE = type(MappingProxyType({}))

_CALLBACK_REASONS = frozenset(
    {
        "cancelled",
        "authority_denied",
        "binding_changed",
        "unavailable",
        "provider_failed",
        "response_invalid",
        "outcome_unknown",
        "protocol_invalid",
    }
)
_ACTIVITY_KINDS = frozenset(
    {
        "status",
        "reasoning_summary",
        "tool_started",
        "tool_progress",
        "tool_completed",
        "tool_failed",
    }
)


class _ContextProtocolViolation(ValueError):
    pass


class _OpaqueHandle:
    __slots__ = ()

    def __repr__(self) -> str:
        return "<opaque agent content handle>"

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError("agent content handles are immutable.")

    def __copy__(self) -> NoReturn:
        raise TypeError("agent content handles are identity-only.")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError("agent content handles are identity-only.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("agent content handles are nonserializable.")


@final
class _BaseHandle(_OpaqueHandle):
    __slots__ = ()


@final
class _MemoryHandle(_OpaqueHandle):
    __slots__ = ()


@final
class _TransientHandle(_OpaqueHandle):
    __slots__ = ()


@dataclass(frozen=True, slots=True, repr=False)
class _AgentRunSequentialWorkerContextSnapshot:
    state: str
    frozen: bool
    revoked: bool
    in_flight: bool
    base_sealed: bool
    recall_attempted: bool
    callback_attempts: int
    callback_successes: int
    exchange_attempts: int
    live_handle_count: int


class _AgentRunSequentialWorkerContext:
    """Provider-visible object; all host communication uses one closed exchange."""

    _allowed_profiles = _EXECUTION_PROFILES
    _native_tool_profiles = _NATIVE_TOOL_EXECUTION_PROFILES

    __slots__ = (
        "_base_seal_attempted",
        "_base_sealed",
        "_binding_digest",
        "_callback_attempts",
        "_callback_successes",
        "_computer_plan",
        "_creator_thread_id",
        "_exchange",
        "_exchange_attempts",
        "_execution_profile",
        "_handles",
        "_in_flight",
        "_image_generation_available",
        "_lock",
        "_memory_mode",
        "_next_handle_ordinals",
        "_plugin_settings",
        "_recall_attempted",
        "_request",
        "_state",
        "_web_search_available",
    )

    def __init__(
        self,
        *,
        request: MappingProxyType,
        execution_profile: str,
        binding_digest: str,
        memory_mode: str,
        plugin_settings: MappingProxyType,
        computer_plan: MappingProxyType,
        image_generation_available: bool,
        web_search_available: bool,
        exchange: Any,
    ) -> None:
        if type(request) is not _MAPPING_PROXY_TYPE:
            raise TypeError("sequential worker request must be frozen.")
        if type(plugin_settings) is not _MAPPING_PROXY_TYPE:
            raise TypeError("sequential worker settings must be frozen.")
        if type(computer_plan) is not _MAPPING_PROXY_TYPE:
            raise TypeError("sequential worker computer plan must be frozen.")
        if not callable(exchange):
            raise TypeError("sequential worker exchange must be callable.")
        if type(image_generation_available) is not bool or type(web_search_available) is not bool:
            raise TypeError("sequential worker native-tool availability must be exact booleans.")
        tool_profile = execution_profile in self._native_tool_profiles
        if not tool_profile and (image_generation_available or web_search_available):
            raise TypeError("sequential worker native tools require a tool-capable profile.")
        object.__setattr__(self, "_request", request)
        if (
            not isinstance(execution_profile, str)
            or execution_profile not in self._allowed_profiles
        ):
            raise ValueError("sequential worker execution profile is invalid.")
        object.__setattr__(self, "_execution_profile", execution_profile)
        object.__setattr__(self, "_binding_digest", _require_digest(binding_digest))
        object.__setattr__(self, "_memory_mode", _require_memory_mode(memory_mode))
        object.__setattr__(self, "_plugin_settings", plugin_settings)
        object.__setattr__(self, "_computer_plan", computer_plan)
        object.__setattr__(self, "_image_generation_available", image_generation_available)
        object.__setattr__(self, "_web_search_available", web_search_available)
        object.__setattr__(self, "_exchange", exchange)
        object.__setattr__(self, "_creator_thread_id", threading.get_ident())
        object.__setattr__(self, "_lock", threading.RLock())
        object.__setattr__(self, "_state", "active")
        object.__setattr__(self, "_in_flight", False)
        object.__setattr__(self, "_base_seal_attempted", False)
        object.__setattr__(self, "_base_sealed", False)
        object.__setattr__(self, "_recall_attempted", False)
        object.__setattr__(self, "_callback_attempts", 0)
        object.__setattr__(self, "_callback_successes", 0)
        object.__setattr__(self, "_exchange_attempts", 0)
        object.__setattr__(self, "_next_handle_ordinals", {"base": 0, "memory": 0, "transient": 0})
        object.__setattr__(self, "_handles", {})

    @property
    def schema_id(self) -> str:
        return _CONTEXT_SCHEMA_ID

    @property
    def schema_version(self) -> int:
        return 1

    @property
    def execution_profile(self) -> str:
        return self._execution_profile

    @property
    def binding_digest(self) -> str:
        return self._binding_digest

    @property
    def memory_mode(self) -> str:
        return self._memory_mode

    @property
    def plugin_settings(self) -> MappingProxyType:
        return self._plugin_settings

    @property
    def computer_plan(self) -> MappingProxyType:
        return self._computer_plan

    @property
    def activity_available(self) -> bool:
        """Report whether the closed transient-activity channel remains active."""

        with self._lock:
            return self._state == "active"

    @property
    def image_generation_available(self) -> bool:
        return self._image_generation_available

    @property
    def web_search_available(self) -> bool:
        return self._web_search_available

    def seal_base_blocks(self, blocks, /):
        def operation() -> tuple[_BaseHandle, ...]:
            if self._base_seal_attempted:
                raise _ContextProtocolViolation("base blocks were already attempted.")
            object.__setattr__(self, "_base_seal_attempted", True)
            frozen = _freeze_plugin_blocks(blocks, require_non_empty=True)
            if frozen != self._request["goal"]:
                raise _ContextProtocolViolation("base blocks differ from the request goal.")
            handles, ordinals = self._proposed_handles(_BaseHandle, "base", len(frozen))
            result = self._exchange_once(
                "seal_base",
                {"blocks": frozen, "handle_ordinals": ordinals},
            )
            _require_exact_dict(result, frozenset())
            self._publish_handles(handles, "base", ordinals)
            object.__setattr__(self, "_base_sealed", True)
            return handles

        return self._perform(operation, callback=False)

    def seal_transient_blocks(self, blocks, /):
        def operation() -> tuple[_TransientHandle, ...]:
            frozen = _freeze_plugin_blocks(blocks, require_non_empty=True)
            handles, ordinals = self._proposed_handles(_TransientHandle, "transient", len(frozen))
            result = self._exchange_once(
                "seal_transient",
                {"blocks": frozen, "handle_ordinals": ordinals},
            )
            _require_exact_dict(result, frozenset())
            self._publish_handles(handles, "transient", ordinals)
            return handles

        return self._perform(operation, callback=False)

    def recall_bound_memory(self):
        def operation() -> MappingProxyType:
            if self._memory_mode != "bound" or self._recall_attempted:
                raise _ContextProtocolViolation("Memory recall is unavailable.")
            object.__setattr__(self, "_recall_attempted", True)
            raw = self._exchange_once("memory_recall", {})
            self._raise_for_callback_error(raw, role="memory_recall")
            return self._memory_result(raw)

        return self._perform(operation, callback=True)

    def skill_catalog(self):
        return self._skill_operation("skill_catalog", {})

    def read_skill_resource(self, *, skill_id, path="SKILL.md"):
        return self._skill_operation("skill_read", {"skill_id": skill_id, "path": path})

    def _skill_operation(self, name, payload):
        def operation():
            if self.execution_profile not in SKILL_EXECUTION_PROFILES:
                raise _ContextProtocolViolation("Skills require a current conversation Run.")
            validate_skill_request(name, payload)
            result = self._exchange_once(name, payload)
            self._raise_for_callback_error(result, role="model_inference")
            validate_skill_result(name, result)
            return _freeze_json(result)

        return self._perform(operation, callback=False)

    def invoke_bound_model_inference(self, *, layout, generation):
        def operation() -> MappingProxyType:
            selected = self._validate_layout(layout)
            frozen_generation = _freeze_generation(generation)
            raw = self._exchange_once(
                "model_inference",
                {"layout": selected, "generation": frozen_generation},
            )
            self._raise_for_callback_error(raw, role="model_inference")
            return _validate_model_result(raw)

        return self._perform(operation, callback=True)

    def execute_bound_computer(self, *, request):
        def operation() -> MappingProxyType:
            frozen_request = _freeze_computer_request(request)
            raw = self._exchange_once("computer_execution", {"request": frozen_request})
            self._raise_for_callback_error(raw, role="computer_execution")
            contract_id = self._computer_plan["safe_resource_descriptor"]["contract_id"]
            return _validate_computer_result(raw, contract_id=contract_id)

        return self._perform(operation, callback=True)

    def generate_bound_image(self, *, prompt, display_name):
        def operation() -> MappingProxyType:
            if not self.image_generation_available:
                raise _ContextProtocolViolation("Image generation is unavailable.")
            frozen_prompt = _require_bounded_tool_text(
                prompt,
                label="image prompt",
                maximum_characters=32_768,
                maximum_bytes=131_072,
            )
            frozen_name = _require_safe_basename(display_name)
            raw = self._exchange_once(
                "image_generation",
                {"prompt": frozen_prompt, "display_name": frozen_name},
            )
            self._raise_for_callback_error(raw, role="image_generation")
            return _validate_image_generation_result(raw)

        return self._perform(operation, callback=True)

    def search_bound_web(self, *, query):
        def operation() -> MappingProxyType:
            if not self.web_search_available:
                raise _ContextProtocolViolation("Web search is unavailable.")
            frozen_query = _require_bounded_tool_text(
                query,
                label="web search query",
                maximum_characters=32_768,
                maximum_bytes=131_072,
            )
            raw = self._exchange_once("web_search", {"query": frozen_query})
            self._raise_for_callback_error(raw, role="web_search")
            return _validate_web_search_result(raw)

        return self._perform(operation, callback=True)

    def emit_activity(self, kind, payload, /):
        """Publish one bounded user-safe progress item through the host."""

        def operation() -> None:
            frozen_kind, frozen_payload = _freeze_activity(kind, payload)
            result = self._exchange_once(
                "emit_activity",
                {"kind": frozen_kind, "payload": frozen_payload},
            )
            _require_exact_dict(result, frozenset())

        return self._perform(operation, callback=False)

    def _perform(self, operation: Any, *, callback: bool) -> Any:
        started = False
        try:
            self._begin(callback=callback)
            started = True
            result = operation()
            with self._lock:
                if self._state != "active":
                    raise _ContextProtocolViolation("worker context was revoked.")
                if callback:
                    object.__setattr__(self, "_callback_successes", self._callback_successes + 1)
            return result
        except BaseException:
            self._revoke()
            raise RuntimeError("agent callback failed.") from None
        finally:
            if started:
                with self._lock:
                    object.__setattr__(self, "_in_flight", False)

    def _begin(self, *, callback: bool) -> None:
        with self._lock:
            if (
                threading.get_ident() != self._creator_thread_id
                or self._state != "active"
                or self._in_flight
            ):
                self._revoke_locked()
                raise _ContextProtocolViolation("worker context operation is invalid.")
            object.__setattr__(self, "_in_flight", True)
            if callback:
                object.__setattr__(self, "_callback_attempts", self._callback_attempts + 1)

    def _exchange_once(self, operation: str, body: dict[str, Any]) -> dict[str, Any]:
        frozen_body = _freeze_json(body)
        _require_canonical_bound(frozen_body, _FRAME_BYTES)
        object.__setattr__(self, "_exchange_attempts", self._exchange_attempts + 1)
        result = self._exchange(operation, frozen_body)
        if type(result) is not dict:
            raise _ContextProtocolViolation("worker exchange result is malformed.")
        return result

    def _raise_for_callback_error(self, value: dict[str, Any], *, role: str) -> None:
        if value.get("schema_id") != _CALLBACK_ERROR_SCHEMA_ID:
            return
        _require_exact_dict(
            value,
            frozenset({"schema_id", "schema_version", "role", "reason"}),
        )
        if (
            value["schema_version"] != 1
            or value["role"] != role
            or value["reason"] not in _CALLBACK_REASONS
        ):
            raise _ContextProtocolViolation("worker callback error is malformed.")
        raise _ContextProtocolViolation("worker callback failed.")

    def _memory_result(self, value: dict[str, Any]) -> MappingProxyType:
        _require_exact_dict(
            value,
            frozenset({"schema_id", "schema_version", "state", "items"}),
        )
        if value["schema_id"] != _MEMORY_SHADOW_SCHEMA_ID or value["schema_version"] != 1:
            raise _ContextProtocolViolation("Memory result identity is invalid.")
        state = value["state"]
        items = value["items"]
        if state not in {"empty", "contributed"} or type(items) is not list:
            raise _ContextProtocolViolation("Memory result is malformed.")
        if len(items) > _MEMORY_ITEM_COUNT or (state == "empty") != (not items):
            raise _ContextProtocolViolation("Memory result state is invalid.")
        aggregate = 0
        public_items: list[MappingProxyType] = []
        for ordinal, item in enumerate(items):
            _require_exact_dict(
                item,
                frozenset({"item_ordinal", "text", "handle_ordinal"}),
            )
            text = _require_unicode_text(item["text"], allow_empty=False)
            aggregate += len(text.encode("utf-8"))
            if (
                item["item_ordinal"] != ordinal
                or item["handle_ordinal"] != ordinal
                or len(text) > _MEMORY_ITEM_CHARACTERS
                or aggregate > _MEMORY_AGGREGATE_BYTES
            ):
                raise _ContextProtocolViolation("Memory result item is invalid.")
            handle = _MemoryHandle()
            local_ordinal = self._next_handle_ordinals["memory"]
            self._next_handle_ordinals["memory"] = local_ordinal + 1
            self._handles[handle] = ("memory", local_ordinal)
            public_items.append(
                MappingProxyType({"item_ordinal": ordinal, "text": text, "handle": handle})
            )
        _require_canonical_bound(value, _MEMORY_RESULT_BYTES)
        return MappingProxyType(
            {
                "schema_id": _MEMORY_RESULT_SCHEMA_ID,
                "schema_version": 1,
                "state": state,
                "items": tuple(public_items),
            }
        )

    def _validate_layout(self, value: Any) -> tuple[MappingProxyType, ...]:
        if type(value) is not tuple or not value:
            raise _ContextProtocolViolation("model layout must be a non-empty exact tuple.")
        selected: list[MappingProxyType] = []
        seen: set[int] = set()
        for handle in value:
            if type(handle) not in {_BaseHandle, _MemoryHandle, _TransientHandle}:
                raise _ContextProtocolViolation("model layout handle is invalid.")
            if id(handle) in seen or handle not in self._handles:
                raise _ContextProtocolViolation("model layout handles must be unique and live.")
            seen.add(id(handle))
            kind, ordinal = self._handles[handle]
            if kind == "memory" and self._memory_mode != "bound":
                raise _ContextProtocolViolation("Memory layout handle is unavailable.")
            selected.append(MappingProxyType({"kind": kind, "handle_ordinal": ordinal}))
        return tuple(selected)

    def _proposed_handles(
        self, handle_type: type, kind: str, count: int
    ) -> tuple[tuple[Any, ...], tuple[int, ...]]:
        start = self._next_handle_ordinals[kind]
        return tuple(handle_type() for _ in range(count)), tuple(range(start, start + count))

    def _publish_handles(
        self,
        handles: tuple[Any, ...],
        kind: str,
        ordinals: tuple[int, ...],
    ) -> None:
        for handle, ordinal in zip(handles, ordinals, strict=True):
            self._handles[handle] = (kind, ordinal)
        self._next_handle_ordinals[kind] = ordinals[-1] + 1

    def _freeze_after_handler_return(self) -> _AgentRunSequentialWorkerContextSnapshot:
        with self._lock:
            if threading.get_ident() != self._creator_thread_id or self._in_flight:
                self._revoke_locked()
            elif self._state == "active":
                object.__setattr__(self, "_state", "frozen")
                self._handles.clear()
            return self._snapshot_locked()

    def _revoke(self) -> _AgentRunSequentialWorkerContextSnapshot:
        with self._lock:
            self._revoke_locked()
            return self._snapshot_locked()

    def _revoke_locked(self) -> None:
        if self._state != "frozen":
            object.__setattr__(self, "_state", "revoked")
        self._handles.clear()

    def _snapshot(self) -> _AgentRunSequentialWorkerContextSnapshot:
        with self._lock:
            return self._snapshot_locked()

    def _snapshot_locked(self) -> _AgentRunSequentialWorkerContextSnapshot:
        return _AgentRunSequentialWorkerContextSnapshot(
            state=self._state,
            frozen=self._state == "frozen",
            revoked=self._state == "revoked",
            in_flight=self._in_flight,
            base_sealed=self._base_sealed,
            recall_attempted=self._recall_attempted,
            callback_attempts=self._callback_attempts,
            callback_successes=self._callback_successes,
            exchange_attempts=self._exchange_attempts,
            live_handle_count=len(self._handles),
        )

    def __repr__(self) -> str:
        return "<sequential agent provider context>"

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError("sequential agent provider contexts are immutable.")

    def __copy__(self) -> NoReturn:
        raise TypeError("sequential agent provider contexts are process-local.")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError("sequential agent provider contexts are process-local.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("sequential agent provider contexts are process-local.")


def _build_agent_run_sequential_worker_context(
    *,
    request: Any,
    execution_profile: str = _DEFAULT_EXECUTION_PROFILE,
    binding_digest: str,
    memory_mode: str,
    plugin_settings: Any,
    computer_plan: Any,
    exchange: Any,
    image_generation_available: bool = False,
    web_search_available: bool = False,
) -> tuple[MappingProxyType, _AgentRunSequentialWorkerContext]:
    frozen_request = _freeze_request(request)
    frozen_settings = _freeze_settings(plugin_settings)
    frozen_plan = _freeze_computer_plan(computer_plan)
    return frozen_request, _AgentRunSequentialWorkerContext(
        request=frozen_request,
        execution_profile=execution_profile,
        binding_digest=binding_digest,
        memory_mode=memory_mode,
        plugin_settings=frozen_settings,
        computer_plan=frozen_plan,
        image_generation_available=image_generation_available,
        web_search_available=web_search_available,
        exchange=exchange,
    )


def _freeze_request(value: Any) -> MappingProxyType:
    request = AgentRunRequest.from_sequential_payload(value)
    frozen = _freeze_json(to_json_compatible(request.payload))
    _require_mapping(frozen)
    _require_canonical_bound(frozen, 1_048_576)
    return frozen


def _freeze_settings(value: Any) -> MappingProxyType:
    frozen = _freeze_json(value)
    _require_mapping(frozen)
    expected = {
        "schema_id",
        "schema_version",
        "plugin_id",
        "plugin_version",
        "manifest_digest",
        "revision",
        "settings",
    }
    if (
        set(frozen) != expected
        or frozen["schema_id"] != _SETTINGS_SCHEMA_ID
        or frozen["schema_version"] != 1
    ):
        raise ValueError("sequential worker settings are invalid.")
    for field in ("plugin_id", "plugin_version"):
        _require_nonempty_text(frozen[field])
    _require_digest(frozen["manifest_digest"])
    revision = frozen["revision"]
    if revision is not None:
        _require_nonempty_text(revision)
    _require_mapping(frozen["settings"])
    if revision is None and frozen["settings"]:
        raise ValueError("null settings revision requires an empty object.")
    _require_canonical_bound(frozen, 1_048_576)
    return frozen


def _freeze_computer_plan(value: Any) -> MappingProxyType:
    frozen = _freeze_json(value)
    _require_mapping(frozen)
    expected = {
        "schema_id",
        "schema_version",
        "role_alias",
        "safe_resource_descriptor",
        "approved_cwd",
        "approved_predicates",
        "allowance_total",
        "delegation_expires_at",
        "principal_class",
        "computer_output_flow_id",
        "mediated_callbacks_only",
        "agent_worker_containment",
    }
    if (
        set(frozen) != expected
        or frozen["schema_id"] != _COMPUTER_PLAN_SCHEMA_ID
        or frozen["schema_version"] != 1
    ):
        raise ValueError("sequential worker computer plan is invalid.")
    if (
        frozen["role_alias"] != "computer"
        or frozen["principal_class"] != "current_user"
        or frozen["mediated_callbacks_only"] is not True
        or frozen["agent_worker_containment"] != "none"
    ):
        raise ValueError("sequential worker computer plan literals are invalid.")
    _require_mapping(frozen["safe_resource_descriptor"])
    predicates = frozen["approved_predicates"]
    if type(predicates) is not tuple or not 1 <= len(predicates) <= 16:
        raise ValueError("sequential worker computer predicates are invalid.")
    for predicate in predicates:
        _require_mapping(predicate)
    if type(frozen["allowance_total"]) is not int or not 1 <= frozen["allowance_total"] <= 16:
        raise ValueError("sequential worker computer allowance is invalid.")
    for field in ("approved_cwd", "delegation_expires_at", "computer_output_flow_id"):
        _require_nonempty_text(frozen[field])
    _require_canonical_bound(frozen, _FRAME_BYTES)
    return frozen


def _freeze_plugin_blocks(value: Any, *, require_non_empty: bool) -> tuple[MappingProxyType, ...]:
    if type(value) is not tuple or (require_non_empty and not value):
        raise _ContextProtocolViolation("content blocks must be a non-empty exact tuple.")
    frozen: list[MappingProxyType] = []
    for block in value:
        if type(block) not in {dict, _MAPPING_PROXY_TYPE}:
            raise _ContextProtocolViolation("content blocks must contain exact mappings.")
        copied = _freeze_json(block)
        _validate_text_block(copied, require_non_empty=require_non_empty)
        frozen.append(copied)
    result = tuple(frozen)
    _require_canonical_bound(result, _FRAME_BYTES)
    return result


def _validate_frozen_blocks(value: Any, *, require_non_empty: bool) -> None:
    if type(value) is not tuple or (require_non_empty and not value):
        raise ValueError("content blocks are invalid.")
    for block in value:
        _validate_text_block(block, require_non_empty=require_non_empty)


def _validate_text_block(value: Any, *, require_non_empty: bool) -> None:
    _require_mapping(value)
    if set(value) != {"type", "text"} or value["type"] != "text":
        raise _ContextProtocolViolation("text block is invalid.")
    _require_unicode_text(value["text"], allow_empty=not require_non_empty)


def _freeze_generation(value: Any) -> MappingProxyType:
    if type(value) is not dict or set(value) - {"max_output_tokens"}:
        raise _ContextProtocolViolation("model generation is invalid.")
    if "max_output_tokens" in value:
        count = value["max_output_tokens"]
        if type(count) is not int or not 1 <= count <= _SIGNED_64_MAX:
            raise _ContextProtocolViolation("model generation limit is invalid.")
    return _freeze_json(value)


def _validate_model_result(value: dict[str, Any]) -> MappingProxyType:
    _require_exact_dict(value, frozenset({"schema_id", "schema_version", "output", "stop_reason"}))
    if value["schema_id"] != _MODEL_RESULT_SCHEMA_ID or value["schema_version"] != 1:
        raise _ContextProtocolViolation("model callback result identity is invalid.")
    output = value["output"]
    if type(output) is not list or not output:
        raise _ContextProtocolViolation("model callback output is invalid.")
    frozen_output = tuple(_freeze_json(block) for block in output)
    _validate_frozen_blocks(frozen_output, require_non_empty=False)
    if value["stop_reason"] not in {None, "complete", "max_output_tokens", "provider_stopped"}:
        raise _ContextProtocolViolation("model callback stop reason is invalid.")
    frozen = MappingProxyType(
        {
            "schema_id": _MODEL_RESULT_SCHEMA_ID,
            "schema_version": 1,
            "output": frozen_output,
            "stop_reason": value["stop_reason"],
        }
    )
    _require_canonical_bound(frozen, _MODEL_RESULT_BYTES)
    return frozen


def _validate_image_generation_result(value: dict[str, Any]) -> MappingProxyType:
    _require_exact_dict(
        value,
        frozenset({"schema_id", "schema_version", "artifact"}),
    )
    if value["schema_id"] != _IMAGE_GENERATION_RESULT_SCHEMA_ID or value["schema_version"] != 1:
        raise _ContextProtocolViolation("image generation result identity is invalid.")
    artifact = value["artifact"]
    _require_exact_dict(
        artifact,
        frozenset({"display_name", "media_type", "size_bytes", "sha256"}),
    )
    name = _require_safe_basename(artifact["display_name"])
    media_type = artifact["media_type"]
    if media_type not in IMAGE_GENERATE_MEDIA_TYPES:
        raise _ContextProtocolViolation("image generation media type is invalid.")
    size_bytes = artifact["size_bytes"]
    if type(size_bytes) is not int or not 1 <= size_bytes <= IMAGE_GENERATE_MAX_CONTENT_BYTES:
        raise _ContextProtocolViolation("image generation byte size is invalid.")
    digest = _require_digest(artifact["sha256"])
    frozen = MappingProxyType(
        {
            "schema_id": _IMAGE_GENERATION_RESULT_SCHEMA_ID,
            "schema_version": 1,
            "artifact": MappingProxyType(
                {
                    "display_name": name,
                    "media_type": media_type,
                    "size_bytes": size_bytes,
                    "sha256": digest,
                }
            ),
        }
    )
    _require_canonical_bound(frozen, _NATIVE_TOOL_RESULT_BYTES)
    return frozen


def _validate_web_search_result(value: dict[str, Any]) -> MappingProxyType:
    _require_exact_dict(
        value,
        frozenset({"schema_id", "schema_version", "answer", "sources"}),
    )
    if value["schema_id"] != _WEB_SEARCH_RESULT_SCHEMA_ID or value["schema_version"] != 1:
        raise _ContextProtocolViolation("web search result identity is invalid.")
    answer = _require_bounded_tool_text(
        value["answer"],
        label="web search answer",
        maximum_characters=WEB_SEARCH_MAX_ANSWER_CHARACTERS,
        maximum_bytes=WEB_SEARCH_MAX_ANSWER_UTF8_BYTES,
    )
    sources = value["sources"]
    if type(sources) is not list or not 1 <= len(sources) <= 8:
        raise _ContextProtocolViolation("web search sources are invalid.")
    normalized_sources: list[MappingProxyType] = []
    seen_urls: set[str] = set()
    for ordinal, source in enumerate(sources, start=1):
        _require_exact_dict(
            source,
            frozenset({"source_ordinal", "title", "url"}),
        )
        if source["source_ordinal"] != ordinal:
            raise _ContextProtocolViolation("web search source ordinal is invalid.")
        title = _require_bounded_tool_text(
            source["title"],
            label="web search source title",
            maximum_characters=WEB_SEARCH_MAX_SOURCE_TITLE_CHARACTERS,
            maximum_bytes=WEB_SEARCH_MAX_SOURCE_TITLE_UTF8_BYTES,
        )
        if title != title.strip():
            raise _ContextProtocolViolation("web search source title is invalid.")
        url = _require_bounded_tool_text(
            source["url"],
            label="web search source URL",
            maximum_characters=WEB_SEARCH_MAX_SOURCE_URL_BYTES,
            maximum_bytes=WEB_SEARCH_MAX_SOURCE_URL_BYTES,
        )
        parsed = urlsplit(url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
            or url != normalize_web_search_source_url(url)
            or url in seen_urls
        ):
            raise _ContextProtocolViolation("web search source URL is invalid.")
        seen_urls.add(url)
        normalized_sources.append(
            MappingProxyType(
                {
                    "source_ordinal": ordinal,
                    "title": title,
                    "url": url,
                }
            )
        )
    frozen = MappingProxyType(
        {
            "schema_id": _WEB_SEARCH_RESULT_SCHEMA_ID,
            "schema_version": 1,
            "answer": answer,
            "sources": tuple(normalized_sources),
        }
    )
    _require_canonical_bound(frozen, _NATIVE_TOOL_RESULT_BYTES)
    return frozen


def _require_bounded_tool_text(
    value: Any,
    *,
    label: str,
    maximum_characters: int,
    maximum_bytes: int,
) -> str:
    if (
        type(value) is not str
        or not value
        or len(value) > maximum_characters
        or len(value.encode("utf-8")) > maximum_bytes
        or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
    ):
        raise _ContextProtocolViolation(f"{label} is invalid.")
    return value


def _require_safe_basename(value: Any) -> str:
    name = _require_bounded_tool_text(
        value,
        label="image display name",
        maximum_characters=255,
        maximum_bytes=255,
    )
    if (
        unicodedata.normalize("NFC", name) != name
        or name in {".", ".."}
        or "/" in name
        or "\\" in name
        or any(not character.isprintable() for character in name)
        or name != name.strip()
        or not name.casefold().endswith((".png", ".jpg", ".jpeg", ".webp"))
    ):
        raise _ContextProtocolViolation("image display name is invalid.")
    return name


def _freeze_computer_request(value: Any) -> MappingProxyType:
    if type(value) is not dict:
        raise _ContextProtocolViolation("computer request must be an exact mapping.")
    if (
        set(value) != {"schema_version", "executable", "arguments", "cwd"}
        or value["schema_version"] != 1
    ):
        raise _ContextProtocolViolation("computer request is invalid.")
    for field in ("executable", "cwd"):
        _require_nonempty_text(value[field])
    arguments = value["arguments"]
    if type(arguments) not in {list, tuple} or len(arguments) > 128:
        raise _ContextProtocolViolation("computer request arguments are invalid.")
    for argument in arguments:
        _require_unicode_text(argument, allow_empty=True)
    frozen = _freeze_json(value)
    _require_canonical_bound(frozen, _FRAME_BYTES)
    return frozen


def _freeze_activity(kind: Any, payload: Any) -> tuple[str, MappingProxyType]:
    if type(kind) is not str or kind not in _ACTIVITY_KINDS:
        raise _ContextProtocolViolation("agent activity kind is invalid.")
    if type(payload) not in {dict, _MAPPING_PROXY_TYPE}:
        raise _ContextProtocolViolation("agent activity payload is invalid.")
    frozen = _freeze_json(payload)
    _require_mapping(frozen)
    fields = (
        ("message",)
        if kind == "status"
        else (("summary",) if kind == "reasoning_summary" else ("tool_name", "summary"))
    )
    if set(frozen) != set(fields):
        raise _ContextProtocolViolation("agent activity payload is invalid.")
    for field in fields:
        value = frozen[field]
        if type(value) is not str or not value.strip():
            raise _ContextProtocolViolation("agent activity text is invalid.")
    _require_canonical_bound(
        {"kind": kind, "payload": frozen},
        _ACTIVITY_ITEM_BYTES,
    )
    return kind, frozen


def _validate_computer_result(value: dict[str, Any], *, contract_id: str) -> MappingProxyType:
    _require_exact_dict(
        value,
        frozenset(
            {
                "schema_id",
                "schema_version",
                "allowance_ordinal",
                "allowance_remaining",
                "delegation_state",
                "response",
            }
        ),
    )
    if value["schema_id"] != _COMPUTER_RESULT_SCHEMA_ID or value["schema_version"] != 1:
        raise _ContextProtocolViolation("computer callback result identity is invalid.")
    ordinal, remaining, state = (
        value["allowance_ordinal"],
        value["allowance_remaining"],
        value["delegation_state"],
    )
    if type(ordinal) is not int or ordinal <= 0 or type(remaining) is not int or remaining < 0:
        raise _ContextProtocolViolation("computer callback allowance is invalid.")
    if state not in {"active", "exhausted", "expired"} or (state == "exhausted") != (
        remaining == 0
    ):
        raise _ContextProtocolViolation("computer callback delegation state is invalid.")
    response = validate_computer_execution_response_payload(
        value["response"],
        contract_id=contract_id,
    )
    response = _freeze_json(value["response"])
    frozen = MappingProxyType(
        {
            "schema_id": _COMPUTER_RESULT_SCHEMA_ID,
            "schema_version": 1,
            "allowance_ordinal": ordinal,
            "allowance_remaining": remaining,
            "delegation_state": state,
            "response": response,
        }
    )
    _require_canonical_bound(frozen, _COMPUTER_RESULT_BYTES)
    return frozen


def _freeze_json(value: Any, *, _depth: int = 0, _active: set[int] | None = None) -> Any:
    if _depth > 128:
        raise ValueError("worker value nesting is out of bounds.")
    if value is None or type(value) in {bool, str, int}:
        if type(value) is str:
            _require_unicode_text(value, allow_empty=True)
        return value
    if type(value) is float:
        if not math.isfinite(value):
            raise ValueError("worker value number is invalid.")
        return value
    if type(value) not in {dict, list, tuple, _MAPPING_PROXY_TYPE}:
        raise ValueError("worker value is not structurally JSON-compatible.")
    active = set() if _active is None else _active
    if id(value) in active:
        raise ValueError("worker value contains a cycle.")
    active.add(id(value))
    try:
        if type(value) in {dict, _MAPPING_PROXY_TYPE}:
            frozen: dict[str, Any] = {}
            for key, nested in value.items():
                if type(key) is not str or key in frozen:
                    raise ValueError("worker mapping keys are invalid.")
                frozen[key] = _freeze_json(nested, _depth=_depth + 1, _active=active)
            return MappingProxyType(frozen)
        return tuple(_freeze_json(item, _depth=_depth + 1, _active=active) for item in value)
    finally:
        active.remove(id(value))


def _require_canonical_bound(value: Any, maximum: int) -> None:
    try:
        encoded = json.dumps(
            _plain(value),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except TypeError, ValueError, UnicodeError, RecursionError:
        raise _ContextProtocolViolation("worker value cannot be encoded.") from None
    if not encoded or len(encoded) > maximum:
        raise _ContextProtocolViolation("worker value exceeds its bound.")


def _plain(value: Any) -> Any:
    if type(value) is _MAPPING_PROXY_TYPE or type(value) is dict:
        return {key: _plain(nested) for key, nested in value.items()}
    if type(value) in {tuple, list}:
        return [_plain(item) for item in value]
    if type(value) in {str, int, float, bool} or value is None:
        return value
    raise TypeError("worker value is not canonical JSON.")


def _require_exact_dict(value: Any, fields: frozenset[str]) -> None:
    if type(value) is not dict or set(value) != fields:
        raise _ContextProtocolViolation("worker exchange result fields are invalid.")


def _require_mapping(value: Any) -> None:
    if type(value) is not _MAPPING_PROXY_TYPE:
        raise ValueError("worker value must be an immutable mapping.")


def _require_digest(value: Any) -> str:
    if (
        type(value) is not str
        or len(value) != 71
        or not value.startswith("sha256:")
        or any(character not in "0123456789abcdef" for character in value[7:])
    ):
        raise ValueError("worker binding digest is invalid.")
    return value


def _require_memory_mode(value: Any) -> str:
    if value not in {"disabled", "bound"} or type(value) is not str:
        raise ValueError("worker Memory mode is invalid.")
    return value


def _require_nonempty_text(value: Any) -> str:
    text = _require_unicode_text(value, allow_empty=False)
    if text != text.strip():
        raise ValueError("worker text must not be padded.")
    return text


def _require_unicode_text(value: Any, *, allow_empty: bool) -> str:
    if (
        type(value) is not str
        or (not allow_empty and not value)
        or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
    ):
        raise _ContextProtocolViolation("worker text is invalid.")
    return value
