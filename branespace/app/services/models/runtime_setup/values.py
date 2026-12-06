"""Closed setup protocol values; no installer or provider-native protocol in Core."""

import re
from collections.abc import Mapping

PLUGIN_ID = "ai.branespace.provider.ollama"
CONTRACT_DIGESTS = {
    "inspect": "sha256:b9093708e38be175e8a386d44548fb0732e053d731722d2ca1e0d6bdf846e86c",
    "setup": "sha256:46dc5d12d5d67f20ed87db9d4ffef35d0652326bce266bbeb405f45100e12a2a",
}
JOB_TYPE = "onboarding.ollama.setup"
INSPECT_JOB_TYPE = "onboarding.ollama.inspect"
SCOPE_ID = "onboarding.ollama.setup.authority.v1"
REVIEW_EVENT = "onboarding.ollama.review.created"
ACTOR = "local.node.operator"
PLAN_STRINGS = frozenset(
    (
        "platform",
        "architecture",
        "host_label",
        "runtime_state",
        "runtime_version",
        "runtime_path",
        "install_path",
        "asset_name",
        "asset_url",
        "asset_sha256",
        "release_version",
        "inference_model",
        "embedding_model",
    )
)
PLAN_BOOLEANS = frozenset(("native_approval_required", "inference_ready", "embedding_ready"))
PLAN_NUMBERS = frozenset(("asset_bytes", "inference_bytes", "embedding_bytes", "free_disk_bytes"))
STAGES = frozenset(("inspecting", "downloading", "installing", "starting", "pulling", "verifying"))


class RuntimeSetupUnavailable(ValueError):
    def __init__(self):
        super().__init__(
            "Ollama setup is unavailable. Inspect its current state before trying again."
        )


def model_id(value):
    if type(value) is not str:
        raise RuntimeSetupUnavailable()
    if ":" not in value:
        value = f"{value}:latest"
    if (
        ".." in value
        or not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}:[a-z0-9][a-z0-9._-]{0,63}", value)
        or value.split(":")[0].endswith(".")
        or "cloud" in value.split(":")[1]
    ):
        raise RuntimeSetupUnavailable()
    return value


def validate_plan(plan):
    if not isinstance(plan, Mapping) or set(plan) != PLAN_STRINGS | PLAN_BOOLEANS | PLAN_NUMBERS:
        raise RuntimeSetupUnavailable()
    if any(
        type(plan[k]) is not str
        or len(plan[k].encode()) > 4096
        or any(ord(c) < 32 for c in plan[k])
        for k in PLAN_STRINGS
    ):
        raise RuntimeSetupUnavailable()
    if any(type(plan[k]) is not bool for k in PLAN_BOOLEANS) or any(
        type(plan[k]) is not int or not -1 <= plan[k] <= 2**53 - 1 for k in PLAN_NUMBERS
    ):
        raise RuntimeSetupUnavailable()
    if plan["platform"] not in ("macos", "windows", "linux", "unsupported") or plan[
        "runtime_state"
    ] not in ("ready", "installed", "missing", "needs_attention"):
        raise RuntimeSetupUnavailable()
    for key in ("inference_model", "embedding_model"):
        model_id(plan[key])
    return dict(plan)


def validate_progress(kind, payload):
    if (
        kind != "ollama.setup.progress"
        or set(payload) != {"stage", "completed_bytes", "total_bytes", "model"}
        or payload["stage"] not in STAGES
    ):
        raise RuntimeSetupUnavailable()
    if any(
        type(payload[k]) is not int or not 0 <= payload[k] <= 2**53 - 1
        for k in ("completed_bytes", "total_bytes")
    ):
        raise RuntimeSetupUnavailable()
    if payload["model"] != "":
        model_id(payload["model"])
    return dict(payload)
