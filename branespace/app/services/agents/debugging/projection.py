"""Passive graphs of saved bindings and observed portable model requests.

Configuration is not execution evidence. Only a captured, validated request can
provide request text; durable selection facts provide coordinates, never text.
"""

from __future__ import annotations

import json


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _node(
    identity,
    label,
    kind,
    *,
    owner=None,
    revision=None,
    content=None,
    captured=False,
    text=False,
    **details,
):
    return {
        "id": identity,
        "label": label,
        "kind": kind,
        "owner_plugin_id": owner,
        "source_revision": revision,
        "content_state": "captured" if captured else "metadata",
        "content": content if content is None or text else _json(content),
        "content_format": "none" if content is None else "text" if text else "json",
        "details": [
            {"label": key.replace("_", " "), "value": str(value)}
            for key, value in details.items()
            if value is not None
        ],
    }


def _edge(source, target, label):
    return {"source": source, "target": target, "label": label}


def configured_graph(profile):
    """Render only the saved Profile's declared bindings, without discovery."""
    nodes = [
        _node(
            "profile",
            profile.display_name,
            "profile",
            revision=profile.revision,
            profile_id=profile.preset_id,
            execution_profile=profile.execution_profile,
        )
    ]
    edges = []

    def add(node):
        nodes.append(node)
        edges.append(_edge(node["id"], "profile", "configured for"))

    add(
        _node(
            "engine",
            "Agent engine",
            "engine",
            owner=profile.agent_provider_plugin_id,
            provider_id=profile.agent_provider_id,
        )
    )
    add(
        _node(
            "model",
            "Model",
            "model",
            owner=profile.model_provider_plugin_id,
            provider_id=profile.model_provider_id,
            model_id=profile.model_id,
        )
    )
    if profile.memory_mode != "disabled":
        add(
            _node(
                "memory",
                "Memory",
                "memory",
                owner=profile.memory_plugin_id,
                mode=profile.memory_mode,
                scope_id=profile.memory_scope_id,
                recall_provider=profile.memory_recall_provider_id,
                observe_provider=profile.memory_observe_provider_id,
            )
        )
    computer = getattr(profile, "computer_selection_id", None) or getattr(
        profile, "computer_resource_reference", None
    )
    if computer:
        add(_node("computer", "Computer resource", "computer", selection=computer))
    for name, label in (("image_generation", "Image generation"), ("web_search", "Web search")):
        provider = getattr(profile, f"{name}_provider_id", None)
        if provider:
            add(
                _node(
                    name,
                    label,
                    "tool",
                    provider_id=provider,
                    owner=getattr(profile, f"{name}_provider_plugin_id", None),
                    model_id=getattr(profile, f"{name}_model_id", None),
                )
            )
    for index, binding in enumerate(getattr(profile, "function_tool_bindings", ())):
        # Deliberately exclude credentials, authentication snapshots and settings.
        add(
            _node(
                f"tool-{index}",
                binding["public_name"],
                "tool",
                owner=binding["provider_plugin_id"],
                revision=binding.get("definition_digest"),
                provider_id=binding["provider_id"],
                source_class=binding["source_class"],
                source_id=binding["source_id"],
                capability=binding["capability_name"],
                contract_id=binding["contract_id"],
            )
        )
    return {"nodes": nodes, "edges": edges}


def request_graph(round_record, snapshot=None):
    """Project exact captured text or honest metadata-only selection evidence."""
    selection = round_record.get("selection")
    nodes = [
        _node(
            "request",
            "Prepared model request",
            "request",
            move_id=round_record["move_id"],
            interpretation="Preparation is not evidence of transmission or success.",
        )
    ]
    edges = []

    def add(node, label="contributes to"):
        nodes.append(node)
        edges.append(_edge(node["id"], "request", label))

    if selection is not None:
        add(
            _node("selection", "Recorded source coordinates", "selection", content=selection),
            "records selection for",
        )
    if snapshot is None or snapshot["payload_state"] != "captured":
        nodes[0]["content_state"] = "not_captured"
        nodes[0]["details"].append(
            {
                "label": "Content",
                "value": "Request text was not retained or has expired."
                if snapshot is None
                else "Request exceeds the capture limit; only metadata was retained.",
            }
        )
        return {"nodes": nodes, "edges": edges}

    request, layout = snapshot["request"], snapshot["layout"]
    nodes[0].update(content_state="captured", content=_json(request), content_format="json")
    add(
        _node(
            "provider",
            "Selected model provider",
            "model",
            owner=snapshot.get("model_provider_plugin_id"),
            provider_id=snapshot.get("model_provider_id"),
            model_id=snapshot.get("model_id"),
            contract_id=snapshot.get("model_contract_id"),
            request_schema_id=snapshot.get("request_schema_id"),
        ),
        "prepared for",
    )
    edges[-1] = _edge("request", "provider", "prepared for")
    # Bound visual node count without truncating or inventing origins. An unusually
    # long layout remains fully inspectable in its grouped JSON node.
    for group, label in (("instructions", "Instruction"), ("context", "Context")):
        blocks = layout[group]
        if len(blocks) > 200:
            add(
                _node(
                    group, f"{label} sources ({len(blocks)})", group, content=blocks, captured=True
                )
            )
            continue
        for index, block in enumerate(blocks):
            add(
                _node(
                    f"{group}-{index}",
                    f"{label} {block['position']} · {block['kind']}",
                    group,
                    content=block["text"],
                    captured=True,
                    text=True,
                    owner=(
                        snapshot.get("agent_provider_plugin_id")
                        if block["kind"] == "transient"
                        else None
                    ),
                    source_kind=block["kind"],
                    handle_ordinal=block["handle_ordinal"],
                    memory_recall_move_id=(
                        layout["memory_recall_move_id"] if block["kind"] == "memory" else None
                    ),
                )
            )
    artifacts = [block for block in request["input"] if block["type"] != "text"]
    if artifacts:
        add(
            _node(
                "artifacts",
                "Attachment references",
                "artifacts",
                content=artifacts,
                captured=True,
                scope="Metadata only; attachment bytes are not captured.",
            )
        )
    for key, label in (
        ("tool_definitions", "Tool definitions"),
        ("tool_exchange", "Tool calls and results"),
        ("generation", "Generation parameters"),
    ):
        if key in request:
            add(_node(key, label, key, content=request[key], captured=True))
    return {"nodes": nodes, "edges": edges}
