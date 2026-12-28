"""Detached diagnostic values; never copy artifact data or infer text provenance."""

from __future__ import annotations

from collections.abc import Mapping

from branespace.kernel.domain.substrate.json_values import FrozenJsonArray

_ARTIFACT_FIELDS = (
    "type",
    "artifact_id",
    "artifact_version_id",
    "content_object_id",
    "display_name",
    "media_type",
    "size_bytes",
)
_REQUEST_FIELDS = (
    "schema_version",
    "instructions",
    "generation",
    "model",
    "tool_definitions",
    "tool_definition_set_digest",
    "tool_exchange",
)
_IDENTITY_FIELDS = (
    "job_id",
    "run_id",
    "execution_profile",
    "agent_provider_id",
    "agent_provider_plugin_id",
    "model_provider_id",
    "model_provider_plugin_id",
    "model_id",
    "binding_digest",
)


def request_and_layout(request, layout):
    """Select portable fields before any traversal, representation or serialization."""
    value = {key: request[key] for key in _REQUEST_FIELDS if key in request}
    value["input"] = [
        {"type": "text", "text": block["text"]}
        if block["type"] == "text"
        else {key: block[key] for key in _ARTIFACT_FIELDS if key in block}
        for block in request["input"]
    ]
    return {
        "request": value,
        "layout": {
            "text_composition": layout.text_composition,
            "instructions": _blocks(layout.instruction_references, layout.instruction_texts),
            "context": _blocks(layout.references, layout.text_inputs),
            "memory_recall_move_id": (
                None if layout.memory_recall_move is None else layout.memory_recall_move.id
            ),
        },
    }


def _blocks(references, texts):
    return [
        {
            "position": index,
            "kind": reference.kind,
            "handle_ordinal": reference.handle_ordinal,
            "text": text,
        }
        for index, (reference, text) in enumerate(zip(references, texts, strict=True), 1)
    ]


def capture_model_input(
    store,
    *,
    profile,
    identity,
    move,
    request,
    layout,
    request_schema_id,
    model_contract_id,
    model_contract_digest,
):
    """Best-effort observer. It cannot fail, authorize, retry or settle a model Move."""
    if store is None or profile is None:
        return
    try:
        metadata = {key: getattr(identity, key) for key in _IDENTITY_FIELDS}
        metadata.update(
            preset_id=profile["preset_id"],
            preset_revision=profile["preset_revision"],
            session_id=profile.get("session_id"),
            turn_id=profile.get("turn_id"),
            move_id=move.id,
            callback_ordinal=move.sequence,
            request_schema_id=request_schema_id,
            model_contract_id=model_contract_id,
            model_contract_digest=model_contract_digest,
        )
        return store.record(metadata=metadata, request=request, layout=layout, defer=True)
    except Exception:
        # Diagnostics must never alter execution, including a broken injected observer.
        pass


class SnapshotTooLarge(ValueError):
    pass


def bounded_json_value(value, budget, depth=0):
    """Bound temporary JSON conversion as well as the final encoded snapshot."""
    if depth > 64 or budget[0] < 0:
        raise SnapshotTooLarge
    if value is None or type(value) in (bool, int, float):
        budget[0] -= 32
        return value
    if type(value) is str:
        if len(value) > budget[0]:
            raise SnapshotTooLarge
        budget[0] -= len(value.encode("utf-8"))
        return value
    if isinstance(value, Mapping):
        result = {}
        for key, item in value.items():
            if type(key) is not str:
                raise TypeError
            budget[0] -= 4
            result[bounded_json_value(key, budget, depth + 1)] = bounded_json_value(
                item, budget, depth + 1
            )
        return result
    if type(value) in (tuple, list, FrozenJsonArray):
        result = []
        for item in value:
            budget[0] -= 2
            result.append(bounded_json_value(item, budget, depth + 1))
        return result
    raise TypeError
