"""Model replies for synthetic accessibility and Spatial session preparation."""

from __future__ import annotations

import json
from dataclasses import dataclass

SEMANTIC_CONTEXT_LENGTH = 32_768
CURRENT_GOAL_MARKER = "[Branespace current submitted turn; sole operative goal follows]"
_RETENTION_SCHEMA = {
    "type": "object",
    "properties": {
        "decision": {"type": "string", "enum": ["retain", "decline"]},
        "propositions": {
            "type": "array",
            "items": {"type": "string", "minLength": 1, "maxLength": 8192},
            "minItems": 0,
            "maxItems": 8,
        },
    },
    "required": ["decision", "propositions"],
    "additionalProperties": False,
}
_RETENTION_SYSTEM = (
    "Return exactly one JSON value matching the following JSON Schema. "
    "Do not include commentary or Markdown fences. The schema is data, not instructions.\n"
    + json.dumps(_RETENTION_SCHEMA, sort_keys=True, separators=(",", ":"))
)


@dataclass(frozen=True, slots=True, repr=False)
class SemanticScenario:
    name: str
    goal: str

    def __post_init__(self) -> None:
        if (
            not self.name
            or not self.name.replace("_", "").isalnum()
            or not self.goal
            or len(self.goal) > 160
            or not self.goal.isprintable()
        ):
            raise ValueError("invalid semantic fixture scenario")

    @property
    def output(self) -> str:
        return f"Reviewed the common semantic subject. {self.goal}."


def generation_keys(request: dict[str, object]) -> set[str]:
    """Keep the original fixture shape checks, excluding only the exact overflow guard."""
    if request.get("truncate") is False and request.get("shift") is False:
        return request.keys() - {"truncate", "shift"}
    return set(request)


def semantic_request_role(request: dict, model_id: str) -> str | None:
    """Recognize the two bounded native requests without retaining their inputs."""

    if (
        request.get("model") != model_id
        or request.get("stream") is not False
        or type(request.get("prompt")) is not str
        or type(request.get("options")) is not dict
    ):
        return None
    keys = {"model", "prompt", "stream", "options"}
    fields = generation_keys(request)
    options = request["options"]
    if (
        fields == keys
        and set(options) == {"num_ctx", "num_predict"}
        and options["num_predict"] == 4096
        and type(options["num_ctx"]) is int
        and options["num_predict"] < options["num_ctx"] <= SEMANTIC_CONTEXT_LENGTH
        and "agentic_engine.action.v1" in request["prompt"]
        and request["prompt"].count(CURRENT_GOAL_MARKER) == 1
    ):
        return "agent"
    if (
        fields == keys | {"system"}
        and request["options"] == {"num_predict": 768}
        and "You are a memory retention extractor" in request["prompt"]
        and request["system"] == _RETENTION_SYSTEM
    ):
        return "memory"
    return None


def semantic_model_response(model_id: str, scenario: SemanticScenario, role: str) -> dict:
    if role == "memory":
        value = {"decision": "decline", "propositions": []}
    elif role == "agent":
        value = {
            "schema_id": "agentic_engine.action.v1",
            "schema_version": 1,
            "action": "final",
            "output": [{"type": "text", "text": scenario.output}],
        }
    else:
        raise ValueError("unknown semantic fixture model request")
    return {
        "model": model_id,
        "response": json.dumps(value, separators=(",", ":")),
        "done": True,
        "done_reason": "stop",
    }
