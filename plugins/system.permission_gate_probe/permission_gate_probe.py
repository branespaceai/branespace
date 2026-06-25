from __future__ import annotations


def observe_handler(*_args, **_kwargs):
    return {
        "probe": "system.permission_gate_probe",
        "permission_gate": "granted",
    }


def register(context):
    context.provide_capability(
        provider_id="ai.branespace.system.permission_gate_probe.default",
        capability_name="system.permission_gate_probe.observe",
        risk_class="high",
        handler=observe_handler,
    )
