from __future__ import annotations


def observe_handler(*_args, **_kwargs):
    return {"probe": "system.provider_probe"}


def register(context):
    context.provide_capability(
        provider_id="ai.branespace.system.provider_probe.default",
        capability_name="system.provider_probe.observe",
        risk_class="low",
        handler=observe_handler,
    )
