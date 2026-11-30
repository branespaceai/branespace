"""Read provider-published facts from the activated plugin's immutable resources."""

from __future__ import annotations

import json
from functools import cache
from importlib.resources import files


@cache
def model_cards():
    cards = json.loads(files(__package__).joinpath("model_cards.json").read_bytes())
    by_id = {}
    for model, facts in cards.items():
        default = facts["default_snapshot"]
        names = {model, *facts["aliases"]}
        if default:
            names.add(default)
        for name in names:
            if name in by_id:
                raise ValueError("Conflicting published model identities")
            by_id[name] = (model, facts)
    return by_id


def text_responses_support(model_id: str) -> bool | None:
    entry = model_cards().get(model_id)
    if entry is None:
        return None
    facts = entry[1]
    return facts["responses"] and "text" in facts["inputs"] and "text" in facts["outputs"]


def supports_image_input(model_id: str) -> bool | None:
    if text_responses_support(model_id) is not True:
        return None
    return "image" in model_cards()[model_id][1]["inputs"]


def text_responses_model_ids() -> tuple[str, ...]:
    return tuple(
        sorted(
            name
            for name, (model, facts) in model_cards().items()
            if (name == model or name in facts["aliases"]) and text_responses_support(name)
        )
    )


def native_model_suggestions(tool: str) -> tuple[str, ...]:
    return tuple(
        sorted(name for name, (_, facts) in model_cards().items() if tool in facts.get("tools", ()))
    )


def native_model_availability(model_id: str) -> str:
    entry = model_cards().get(model_id)
    if entry is not None and not entry[1]["responses"]:
        return "unavailable"
    return "unverified"


def reasoning_options(model_id: str, effort: str | None) -> dict:
    entry = model_cards().get(model_id)
    if entry and effort in entry[1].get("reasoning_efforts", ()):
        return {"reasoning": {"effort": effort}}
    return {}


def connected_response_ids(requested: str, *, contextual: bool) -> tuple[str, ...]:
    entry = model_cards().get(requested)
    if entry is None:
        return ()
    model, facts = entry
    if (
        not facts["responses"]
        or not {"function_calling", "structured_outputs"}.issubset(facts["features"])
        or "text" not in facts["inputs"]
        or "text" not in facts["outputs"]
        or (contextual and "image" not in facts["inputs"])
    ):
        return ()
    if requested == facts["default_snapshot"] and requested != model:
        return (requested,)
    return tuple(
        dict.fromkeys(name for name in (requested, model, facts["default_snapshot"]) if name)
    )
