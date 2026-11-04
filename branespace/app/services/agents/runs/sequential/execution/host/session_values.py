"""Private concrete values and validators for the worker-host bridge."""

from __future__ import annotations

import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from threading import get_ident
from typing import Any

from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.callback import (
    SequentialAgentComputerCallback as _ComputerCallback,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.contracts import (
    SequentialComputerCallbackIdentity,
)
from branespace.app.services.agents.runs.sequential.callbacks.model.callback import (
    SequentialAgentModelCallback as _ModelCallback,
)
from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SequentialAgentModelCallbackIdentity,
    SequentialAgentModelLayoutReference,
    SequentialAgentResolvedModelLayout,
)
from branespace.app.services.agents.runs.sequential.callbacks.native.callback import (
    SequentialImageGenerationCallback as _ImageGenerationCallback,
)
from branespace.app.services.agents.runs.sequential.callbacks.native.callback import (
    SequentialNativeToolCallbackIdentity,
)
from branespace.app.services.agents.runs.sequential.callbacks.native.callback import (
    SequentialWebSearchCallback as _WebSearchCallback,
)
from branespace.app.services.agents.runs.sequential.callbacks.native.custody import (
    SequentialNativeToolEffectCustody,
)
from branespace.app.services.agents.runs.sequential.callbacks.native.preparation import (
    PreparedSequentialNativeTool,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.currentness import (
    SequentialAgentExecutionCurrentnessCustody as _ExecutionCurrentness,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle import (
    SequentialAgentMoveLifecycleOwner as _MoveLifecycleOwner,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveRole,
)
from branespace.app.services.agents.runs.sequential.memory.execution.callback import (
    SequentialADR121MemoryRecallOwner,
)
from branespace.app.services.agents.runs.sequential.memory.execution.callback import (
    SequentialMemoryRecallCallback as _MemoryCallback,
)
from branespace.app.services.agents.runs.sequential.memory.execution.callback import (
    SequentialMemoryRecallFacts as _MemoryFacts,
)
from branespace.app.services.agents.runs.sequential.memory.execution.callback_contracts import (
    SequentialMemoryRecallIdentity,
)
from branespace.app.services.agents.runs.sequential.preparation.session.callback_predicate import (
    InitializedSequentialAgentSessionPredicate as _InitializedSessionPredicate,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.extensions.runtime import (
    Job,
    JobState,
    Move,
    MoveState,
    Run,
    RunState,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_MAX_CONTENT_BYTES,
    IMAGE_GENERATE_MAX_DISPLAY_NAME_UTF8_BYTES,
    IMAGE_GENERATE_MAX_PROMPT_CHARACTERS,
    IMAGE_GENERATE_MAX_PROMPT_UTF8_BYTES,
    IMAGE_GENERATE_MEDIA_TYPES,
)
from branespace.kernel.domain.tools.capabilities.web_search import (
    WEB_SEARCH_MAX_ANSWER_CHARACTERS,
    WEB_SEARCH_MAX_ANSWER_UTF8_BYTES,
    WEB_SEARCH_MAX_QUERY_CHARACTERS,
    WEB_SEARCH_MAX_QUERY_UTF8_BYTES,
    WEB_SEARCH_MAX_SOURCE_TITLE_CHARACTERS,
    WEB_SEARCH_MAX_SOURCE_TITLE_UTF8_BYTES,
    WEB_SEARCH_MAX_SOURCE_URL_BYTES,
    WEB_SEARCH_MAX_SOURCES,
    normalize_web_search_source_url,
)

from .session_contracts import (
    _require_digest,
    _require_uuid,
)


@dataclass(frozen=True, slots=True)
class _PendingFrame:
    operation: str
    semantic_ordinal: int
    role: SequentialMoveRole | None
    durable_ordinal: int | None
    requires_durable_currentness: bool
    fatal: bool


def _json_object(value: Mapping[str, Any]) -> dict[str, Any]:
    compatible = to_json_compatible(value)
    if type(compatible) is not dict:
        raise ValueError
    return compatible


def _image_generation_request(value: Mapping[str, Any]) -> tuple[str, str]:
    exact = _json_object(value)
    if set(exact) != {"display_name", "prompt"}:
        raise ValueError
    prompt = _bounded_native_tool_text(
        exact["prompt"],
        maximum_characters=IMAGE_GENERATE_MAX_PROMPT_CHARACTERS,
        maximum_bytes=IMAGE_GENERATE_MAX_PROMPT_UTF8_BYTES,
    )
    display_name = _safe_image_basename(exact["display_name"])
    return prompt, display_name


def _web_search_request(value: Mapping[str, Any]) -> str:
    exact = _json_object(value)
    if set(exact) != {"query"}:
        raise ValueError
    return _bounded_native_tool_text(
        exact["query"],
        maximum_characters=WEB_SEARCH_MAX_QUERY_CHARACTERS,
        maximum_bytes=WEB_SEARCH_MAX_QUERY_UTF8_BYTES,
    )


def _image_generation_result(
    value: Mapping[str, Any],
    *,
    expected_display_name: str,
) -> dict[str, Any]:
    exact = _json_object(value)
    if (
        set(exact) != {"artifact", "schema_id", "schema_version"}
        or exact["schema_id"] != "agent.run.sequential.image_generation_result.v1"
        or type(exact["schema_version"]) is not int
        or exact["schema_version"] != 1
        or type(exact["artifact"]) is not dict
    ):
        raise ValueError
    artifact = exact["artifact"]
    if set(artifact) != {"display_name", "media_type", "sha256", "size_bytes"}:
        raise ValueError
    display_name = _safe_image_basename(artifact["display_name"])
    media_type = artifact["media_type"]
    size_bytes = artifact["size_bytes"]
    digest = artifact["sha256"]
    expected_suffixes = {
        "image/png": (".png",),
        "image/jpeg": (".jpg", ".jpeg"),
        "image/webp": (".webp",),
    }
    if (
        type(media_type) is not str
        or media_type not in IMAGE_GENERATE_MEDIA_TYPES
        or display_name != expected_display_name
        or not display_name.casefold().endswith(expected_suffixes[media_type])
        or type(size_bytes) is not int
        or not 1 <= size_bytes <= IMAGE_GENERATE_MAX_CONTENT_BYTES
        or not _is_sha256_digest(digest)
    ):
        raise ValueError
    return exact


def _web_search_result(value: Mapping[str, Any]) -> dict[str, Any]:
    exact = _json_object(value)
    if (
        set(exact) != {"answer", "schema_id", "schema_version", "sources"}
        or exact["schema_id"] != "agent.run.sequential.web_search_result.v1"
        or type(exact["schema_version"]) is not int
        or exact["schema_version"] != 1
    ):
        raise ValueError
    _bounded_native_tool_text(
        exact["answer"],
        maximum_characters=WEB_SEARCH_MAX_ANSWER_CHARACTERS,
        maximum_bytes=WEB_SEARCH_MAX_ANSWER_UTF8_BYTES,
    )
    sources = exact["sources"]
    if type(sources) is not list or not 1 <= len(sources) <= WEB_SEARCH_MAX_SOURCES:
        raise ValueError
    seen_urls: set[str] = set()
    for ordinal, source in enumerate(sources, start=1):
        if (
            type(source) is not dict
            or set(source) != {"source_ordinal", "title", "url"}
            or type(source["source_ordinal"]) is not int
            or source["source_ordinal"] != ordinal
        ):
            raise ValueError
        title = _bounded_native_tool_text(
            source["title"],
            maximum_characters=WEB_SEARCH_MAX_SOURCE_TITLE_CHARACTERS,
            maximum_bytes=WEB_SEARCH_MAX_SOURCE_TITLE_UTF8_BYTES,
        )
        url = _bounded_native_tool_text(
            source["url"],
            maximum_characters=WEB_SEARCH_MAX_SOURCE_URL_BYTES,
            maximum_bytes=WEB_SEARCH_MAX_SOURCE_URL_BYTES,
        )
        if (
            title != title.strip()
            or url in seen_urls
            or url != normalize_web_search_source_url(url)
        ):
            raise ValueError
        seen_urls.add(url)
    return exact


def _bounded_native_tool_text(
    value: Any,
    *,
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
        raise ValueError
    return value


def _safe_image_basename(value: Any) -> str:
    name = _bounded_native_tool_text(
        value,
        maximum_characters=IMAGE_GENERATE_MAX_DISPLAY_NAME_UTF8_BYTES,
        maximum_bytes=IMAGE_GENERATE_MAX_DISPLAY_NAME_UTF8_BYTES,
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
        raise ValueError
    return name


def _is_sha256_digest(value: Any) -> bool:
    return (
        type(value) is str
        and len(value) == 71
        and value.startswith("sha256:")
        and all(character in "0123456789abcdef" for character in value[7:])
    )


def _text_blocks(value: Any) -> tuple[str, ...]:
    if type(value) is not list or not value:
        raise ValueError
    texts: list[str] = []
    for block in value:
        if (
            type(block) is not dict
            or set(block) != {"type", "text"}
            or block["type"] != "text"
            or type(block["text"]) is not str
            or not block["text"]
            or any(0xD800 <= ord(character) <= 0xDFFF for character in block["text"])
        ):
            raise ValueError
        texts.append(block["text"])
    return tuple(texts)


def _require_handle_ordinals(value: Any, *, count: int, start: int) -> None:
    if type(value) is not list or value != list(range(start, start + count)):
        raise ValueError


def _generation(value: Any) -> Mapping[str, Any]:
    if type(value) is not dict or set(value) not in (set(), {"max_output_tokens"}):
        raise ValueError
    if value:
        maximum = value["max_output_tokens"]
        if type(maximum) is not int or not 1 <= maximum <= (1 << 63) - 1:
            raise ValueError
    return value


def _require_original_input(value: tuple[str, ...]) -> None:
    if type(value) is not tuple or not value:
        raise ValueError("original_input must be a non-empty tuple.")
    if any(
        type(text) is not str
        or not text
        or any(0xD800 <= ord(character) <= 0xDFFF for character in text)
        for text in value
    ):
        raise ValueError("original_input entries are invalid.")


def _resolved_model_layout(
    value: Any,
    *,
    base_text: tuple[str, ...] | None,
    memory_text: tuple[str, ...],
    transient_text: tuple[str, ...],
    memory_move: Move | None,
    history_text: tuple[str, ...] = (),
) -> SequentialAgentResolvedModelLayout:
    if type(value) is not list or not value:
        raise ValueError
    references: list[SequentialAgentModelLayoutReference] = []
    text_inputs: list[str] = []
    seen: set[tuple[str, int]] = set()
    memory_present = False
    values_by_kind = {
        "base": base_text,
        "memory": memory_text,
        "transient": transient_text,
        "history": history_text,
    }
    for raw_entry in value:
        if type(raw_entry) is not dict or set(raw_entry) != {"kind", "handle_ordinal"}:
            raise ValueError
        kind = raw_entry["kind"]
        ordinal = raw_entry["handle_ordinal"]
        values = values_by_kind.get(kind)
        identity = (kind, ordinal)
        if (
            kind not in values_by_kind
            or type(ordinal) is not int
            or ordinal < 0
            or identity in seen
            or values is None
            or ordinal >= len(values)
        ):
            raise ValueError
        seen.add(identity)
        references.append(
            SequentialAgentModelLayoutReference(
                kind=kind,
                handle_ordinal=ordinal,
            )
        )
        text_inputs.append(values[ordinal])
        memory_present = memory_present or kind == "memory"
    return SequentialAgentResolvedModelLayout(
        references=tuple(references),
        text_inputs=tuple(text_inputs),
        memory_recall_move=memory_move if memory_present else None,
    )


def _terminal_move_matches(
    move: Move | None,
    *,
    run_id: str,
    role: SequentialMoveRole,
    durable_ordinal: int | None,
) -> bool:
    return (
        type(move) is Move
        and type(durable_ordinal) is int
        and move.run_id == run_id
        and move.sequence == durable_ordinal
        and move.move_type == role.move_type
        and move.state in {MoveState.COMPLETED, MoveState.FAILED}
    )


def _callback_terminal_move(callback: object) -> Move | None:
    try:
        move = callback.terminal_move  # type: ignore[attr-defined]
    except Exception:
        return None
    return move if type(move) is Move else None


def _require_host_collaborators(
    *,
    run: Run,
    session_id: str,
    worker_generation_id: str,
    host_generation_id: str,
    binding_digest: str,
    authority_scope_digest: str,
    memory_mode: str,
    original_input: tuple[str, ...],
    session_predicate: object,
    lifecycle: object,
    model_callback: object,
    memory_callback: object | None,
    computer_callback: object,
    image_generation_callback: object | None,
    web_search_callback: object | None,
) -> None:
    if type(run) is not Run or run.state is not RunState.RUNNING:
        raise TypeError("run must be one exact running Run.")
    _require_uuid("run_id", run.id)
    _require_uuid("session_id", session_id)
    _require_uuid("worker_generation_id", worker_generation_id)
    _require_uuid("host_generation_id", host_generation_id)
    _require_digest("binding_digest", binding_digest)
    _require_digest("authority_scope_digest", authority_scope_digest)
    _require_original_input(original_input)
    if memory_mode not in {"disabled", "bound"}:
        raise ValueError("memory_mode must be disabled or bound.")
    if memory_mode == "disabled":
        if memory_callback is not None:
            raise ValueError("disabled Memory cannot retain a Recall callback.")
    elif type(memory_callback) is not _MemoryCallback:
        raise TypeError("bound Memory requires one exact Recall callback.")
    if type(session_predicate) is not _InitializedSessionPredicate:
        raise TypeError("initialized session predicate must be exact.")
    if type(lifecycle) is not _MoveLifecycleOwner:
        raise TypeError("sequential Move lifecycle owner must be exact.")
    if type(model_callback) is not _ModelCallback:
        raise TypeError("bound model callback must be exact.")
    if type(computer_callback) is not _ComputerCallback:
        raise TypeError("bound computer callback must be exact.")
    if image_generation_callback is not None and type(image_generation_callback) is not (
        _ImageGenerationCallback
    ):
        raise TypeError("bound image-generation callback must be exact.")
    if web_search_callback is not None and type(web_search_callback) is not _WebSearchCallback:
        raise TypeError("bound Web-search callback must be exact.")

    try:
        predicate_job = object.__getattribute__(session_predicate, "_job")
        predicate_run = object.__getattribute__(session_predicate, "_run")
        binding = object.__getattribute__(session_predicate, "_binding")
        authority_scope = object.__getattribute__(session_predicate, "_authority_scope")
        delegation = object.__getattribute__(session_predicate, "_delegation")
        currentness = object.__getattribute__(session_predicate, "_currentness")
        predicate_thread = object.__getattribute__(session_predicate, "_thread_id")
        lifecycle_job = object.__getattribute__(lifecycle, "_job")
        lifecycle_run = object.__getattribute__(lifecycle, "_run")
        lifecycle_session = object.__getattribute__(lifecycle, "_session")
        lifecycle_thread = object.__getattribute__(lifecycle, "_owner_thread_id")
        model_identity = object.__getattribute__(model_callback, "_identity")
        model_lifecycle = object.__getattribute__(model_callback, "_lifecycle")
        model_session = object.__getattribute__(model_callback, "_session")
        model_thread = object.__getattribute__(model_callback, "_owner_thread_id")
        computer_identity = object.__getattribute__(computer_callback, "_identity")
        computer_lifecycle = object.__getattribute__(computer_callback, "_lifecycle")
        computer_currentness = object.__getattribute__(computer_callback, "_currentness")
        computer_thread = object.__getattribute__(computer_callback, "_owner_thread_id")
        currentness_job = object.__getattribute__(currentness, "_job")
        currentness_run = object.__getattribute__(currentness, "_run")
        currentness_binding = object.__getattribute__(currentness, "_binding")
        currentness_authority = object.__getattribute__(currentness, "_authority_scope")
        currentness_delegation = object.__getattribute__(currentness, "_delegation")
        currentness_host_generation = object.__getattribute__(
            currentness,
            "_host_generation_id",
        )
        currentness_worker_generation = object.__getattribute__(
            currentness,
            "_worker_generation_id",
        )
    except Exception:
        raise TypeError("worker-host authority affinity is unavailable.") from None

    thread_id = get_ident()
    try:
        affinity_invalid = (
            type(predicate_job) is not Job
            or predicate_job.state is not JobState.RUNNING
            or predicate_job.id != run.job_id
            or predicate_run is not run
            or type(binding) is not SequentialAgentRunBinding
            or type(authority_scope) is not SequentialAgentRunAuthorityScope
            or type(delegation) is not SequentialRunDelegation
            or type(currentness) is not _ExecutionCurrentness
            or delegation.scope.job_id != predicate_job.id
            or delegation.scope.run_id != run.id
            or delegation.scope.payload["agent_binding_digest"] != binding_digest
            or binding.digest != binding_digest
            or authority_scope.digest != authority_scope_digest
            or binding.payload["host_generation_id"] != host_generation_id
            or binding.computer_binding["host_generation_id"] != host_generation_id
            or binding.payload["memory_mode"] != memory_mode
            or authority_scope.payload["binding_digest"] != binding_digest
            or lifecycle_job is not predicate_job
            or lifecycle_run is not run
            or lifecycle_session is not session_predicate
            or currentness_job is not predicate_job
            or currentness_run is not run
            or currentness_binding is not binding
            or currentness_authority is not authority_scope
            or currentness_delegation is not delegation
            or currentness_host_generation != host_generation_id
            or currentness_worker_generation != worker_generation_id
            or type(model_identity) is not SequentialAgentModelCallbackIdentity
            or model_lifecycle is not lifecycle
            or model_session is not currentness
            or model_identity.invocation_id != delegation.scope.invocation_id
            or model_identity.job_id != predicate_job.id
            or model_identity.run_id != run.id
            or model_identity.delegation_id != delegation.delegation_id
            or model_identity.delegation_scope_digest != delegation.delegation_scope_digest
            or model_identity.delegation_revision_at_admission != delegation.revision
            or model_identity.binding_digest != binding_digest
            or model_identity.authority_scope_digest != authority_scope_digest
            or model_identity.worker_generation_id != worker_generation_id
            or model_identity.memory_mode != memory_mode
            or type(computer_identity) is not SequentialComputerCallbackIdentity
            or computer_lifecycle is not lifecycle
            or computer_currentness is not currentness
            or computer_identity.invocation_id != delegation.scope.invocation_id
            or computer_identity.job_id != predicate_job.id
            or computer_identity.run_id != run.id
            or computer_identity.delegation_id != delegation.delegation_id
            or computer_identity.delegation_scope_digest != delegation.delegation_scope_digest
            or computer_identity.binding_digest != binding_digest
            or computer_identity.authority_scope_digest != authority_scope_digest
            or computer_identity.worker_generation_id != worker_generation_id
            or predicate_thread != thread_id
            or lifecycle_thread != thread_id
            or model_thread != thread_id
            or computer_thread != thread_id
        )
    except Exception:
        raise TypeError("worker-host authority affinity is unavailable.") from None
    if affinity_invalid:
        raise TypeError("worker-host authority affinity is invalid.")

    _require_native_tool_callback_affinity(
        callback=image_generation_callback,
        expected_type=_ImageGenerationCallback,
        expected_role=SequentialMoveRole.IMAGE_GENERATION,
        binding_field="image_generation_binding",
        binding=binding,
        authority_scope=authority_scope,
        delegation=delegation,
        currentness=currentness,
        lifecycle=lifecycle,
        binding_digest=binding_digest,
        authority_scope_digest=authority_scope_digest,
        worker_generation_id=worker_generation_id,
        thread_id=thread_id,
    )
    _require_native_tool_callback_affinity(
        callback=web_search_callback,
        expected_type=_WebSearchCallback,
        expected_role=SequentialMoveRole.WEB_SEARCH,
        binding_field="web_search_binding",
        binding=binding,
        authority_scope=authority_scope,
        delegation=delegation,
        currentness=currentness,
        lifecycle=lifecycle,
        binding_digest=binding_digest,
        authority_scope_digest=authority_scope_digest,
        worker_generation_id=worker_generation_id,
        thread_id=thread_id,
    )

    if memory_callback is not None:
        try:
            memory_identity = object.__getattribute__(memory_callback, "_identity")
            memory_lifecycle = object.__getattribute__(memory_callback, "_lifecycle")
            memory_callback_mode = object.__getattribute__(memory_callback, "_memory_mode")
            memory_input = object.__getattribute__(memory_callback, "_original_input")
            memory_thread = object.__getattribute__(memory_callback, "_owner_thread_id")
            memory_owner = object.__getattribute__(memory_callback, "_owner")
            memory_revalidate = object.__getattribute__(memory_callback, "_revalidate")
            memory_facts = object.__getattribute__(memory_callback, "_facts")
            facts_identity = object.__getattribute__(memory_facts, "_identity")
            facts_owner = object.__getattribute__(memory_facts, "_owner")
        except Exception:
            raise TypeError("worker-host Memory affinity is unavailable.") from None
        try:
            memory_affinity_invalid = (
                type(memory_identity) is not SequentialMemoryRecallIdentity
                or type(memory_facts) is not _MemoryFacts
                or facts_identity is not memory_identity
                or memory_lifecycle is not lifecycle
                or memory_callback_mode != memory_mode
                or memory_input != original_input
                or memory_thread != thread_id
                or type(memory_owner) is not SequentialADR121MemoryRecallOwner
                or facts_owner is not memory_owner
                or memory_revalidate is not memory_owner.revalidate
                or memory_owner._pair_currentness is None
                or memory_owner._pair_currentness is not currentness._memory_currentness
                or memory_identity.invocation_id != delegation.scope.invocation_id
                or memory_identity.run_id != run.id
                or memory_identity.delegation_id != delegation.delegation_id
                or memory_identity.delegation_scope_digest != delegation.delegation_scope_digest
                or memory_identity.delegation_revision_at_admission != delegation.revision
                or memory_identity.binding_digest != binding_digest
                or memory_identity.authority_scope_digest != authority_scope_digest
                or memory_identity.invocation_id != model_identity.invocation_id
            )
        except Exception:
            raise TypeError("worker-host Memory affinity is unavailable.") from None
        if memory_affinity_invalid:
            raise TypeError("worker-host Memory affinity is invalid.")


def _require_native_tool_callback_affinity(
    *,
    callback: object | None,
    expected_type: type[_ImageGenerationCallback] | type[_WebSearchCallback],
    expected_role: SequentialMoveRole,
    binding_field: str,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
    delegation: SequentialRunDelegation,
    currentness: _ExecutionCurrentness,
    lifecycle: _MoveLifecycleOwner,
    binding_digest: str,
    authority_scope_digest: str,
    worker_generation_id: str,
    thread_id: int,
) -> None:
    expected_binding = binding.payload.get(binding_field)
    if expected_binding is None:
        if callback is not None:
            raise TypeError("worker-host native-tool presence affinity is invalid.")
        return
    if type(callback) is not expected_type:
        raise TypeError("worker-host native-tool presence affinity is invalid.")
    try:
        identity = object.__getattribute__(callback, "_identity")
        callback_session = object.__getattribute__(callback, "_session")
        callback_lifecycle = object.__getattribute__(callback, "_lifecycle")
        callback_custody = object.__getattribute__(callback, "_custody")
        callback_thread = object.__getattribute__(callback, "_owner_thread_id")
        prepared = object.__getattribute__(callback_custody, "prepared")
    except Exception:
        raise TypeError("worker-host native-tool affinity is unavailable.") from None
    try:
        invalid = (
            type(identity) is not SequentialNativeToolCallbackIdentity
            or type(callback_custody) is not SequentialNativeToolEffectCustody
            or type(prepared) is not PreparedSequentialNativeTool
            or callback_session is not currentness
            or callback_lifecycle is not lifecycle
            or callback_thread != thread_id
            or identity.role is not expected_role
            or identity.invocation_id != delegation.scope.invocation_id
            or identity.job_id != delegation.scope.job_id
            or identity.run_id != delegation.scope.run_id
            or identity.agent_provider_id != binding.payload["agent_provider_id"]
            or identity.agent_provider_plugin_id != binding.payload["agent_provider_plugin_id"]
            or identity.binding_digest != binding_digest
            or identity.authority_scope_schema_id != authority_scope.payload["schema_id"]
            or identity.authority_scope_digest != authority_scope_digest
            or identity.delegation_id != delegation.delegation_id
            or identity.delegation_scope_digest != delegation.delegation_scope_digest
            or identity.delegation_revision_at_admission != delegation.revision
            or identity.worker_generation_id != worker_generation_id
            or identity.execution_profile != binding.payload["execution_profile"]
            or identity.command_origin != delegation.scope.payload["command_origin"]
            or prepared.binding.payload != expected_binding
        )
    except Exception:
        raise TypeError("worker-host native-tool affinity is unavailable.") from None
    if invalid:
        raise TypeError("worker-host native-tool affinity is invalid.")
