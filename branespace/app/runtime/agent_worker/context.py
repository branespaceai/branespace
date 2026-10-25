"""Private child-side structural ABI for one sequential agent Run worker."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, NoReturn, final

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

from ._context_values import (
    _FRAME_BYTES,
    _MAPPING_PROXY_TYPE,
    _ContextProtocolViolation,
    _freeze_activity,
    _freeze_computer_plan,
    _freeze_computer_request,
    _freeze_generation,
    _freeze_json,
    _freeze_plugin_blocks,
    _freeze_request,
    _freeze_settings,
    _require_bounded_tool_text,
    _require_canonical_bound,
    _require_digest,
    _require_exact_dict,
    _require_memory_mode,
    _require_safe_basename,
    _require_unicode_text,
    _validate_computer_result,
    _validate_image_generation_result,
    _validate_model_result,
    _validate_web_search_result,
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
_MEMORY_SHADOW_SCHEMA_ID = "agent.run.sequential.memory_recall_size_shadow.v1"
_MEMORY_RESULT_SCHEMA_ID = "agent.run.sequential.memory_recall_result.v1"
_CALLBACK_ERROR_SCHEMA_ID = "agent.run.sequential.callback_error.v1"

_MEMORY_RESULT_BYTES = 2_097_152
_MEMORY_ITEM_COUNT = 32
_MEMORY_ITEM_CHARACTERS = 8_192
_MEMORY_AGGREGATE_BYTES = 1_048_576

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


@final
class _HistoryHandle(_OpaqueHandle):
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
        "_conversation_history_handles",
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
        handles = ()
        if "branespace.conversation_context.v2" in request.get("metadata", {}):
            handles = (_HistoryHandle(),)
            self._handles[handles[0]] = ("history", 0)
        object.__setattr__(self, "_conversation_history_handles", handles)

    @property
    def conversation_history_handles(self):
        """Host-owned history placement; no transcript enters worker metadata."""
        return self._conversation_history_handles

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

    def settled_result_context(self, *, role, operation_ordinal):
        def operation():
            if (
                role not in {"computer_execution", "image_generation", "web_search"}
                or type(operation_ordinal) is not int
                or operation_ordinal < 1
            ):
                raise _ContextProtocolViolation("Invalid settled callback selection.")
            handles, ordinals = self._proposed_handles(_TransientHandle, "transient", 1)
            result = self._exchange_once(
                "seal_transient",
                {
                    "settled_result": {"role": role, "operation_ordinal": operation_ordinal},
                    "handle_ordinals": ordinals,
                },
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
            if type(handle) not in {_BaseHandle, _MemoryHandle, _TransientHandle, _HistoryHandle}:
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
