"""Closed, content-free provider model-limit evidence."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import asdict
from typing import Any

from .budgets import ContextBudgetError, ModelContextFacts

MODEL_CONTEXT_FACTS_SCHEMA = "model.context_facts.v1"
LIMIT_FIELDS = (
    "context_window_tokens",
    "runtime_context_tokens",
    "input_token_limit",
    "output_token_limit",
)
FACT_FIELDS = (*LIMIT_FIELDS, "requires_runtime_allocation", "model_revision")


def model_context_facts_payload(
    *,
    context_window_tokens: int | None = None,
    runtime_context_tokens: int | None = None,
    input_token_limit: int | None = None,
    output_token_limit: int | None = None,
    requires_runtime_allocation: bool = False,
    model_revision: str | None = None,
) -> dict[str, Any]:
    facts = ModelContextFacts(
        "reported",
        context_window_tokens,
        runtime_context_tokens,
        input_token_limit,
        output_token_limit,
        requires_runtime_allocation,
        model_revision,
    )
    return {"schema_id": MODEL_CONTEXT_FACTS_SCHEMA} | {
        name: getattr(facts, name) for name in FACT_FIELDS
    }


def parse_model_context_facts(value: Mapping[str, Any] | None) -> ModelContextFacts:
    if value is None:
        return ModelContextFacts("unreported")
    if (
        not isinstance(value, Mapping)
        or set(value) != {"schema_id", *FACT_FIELDS}
        or value["schema_id"] != MODEL_CONTEXT_FACTS_SCHEMA
    ):
        raise ContextBudgetError("invalid model context facts")
    facts = ModelContextFacts("reported", **{name: value[name] for name in FACT_FIELDS})
    revision = hashlib.sha256(
        json.dumps(asdict(facts), sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return ModelContextFacts(revision, **{name: getattr(facts, name) for name in FACT_FIELDS})
