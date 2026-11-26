"""HTTP fixtures for sequential and function-tool profile settings."""

from __future__ import annotations

from typing import Any

from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.services import HttpServices
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService

COMPUTER_RESOURCE = "00000000-0000-4000-8000-000000000001"
OPAQUE = "00000000-0000-4000-8000-000000000001"


def document_body(
    *,
    display_name: str = "Autonomous workspace",
    model_id: str = "gpt-5.6",
    memory_mode: str = "disabled",
) -> dict[str, Any]:
    memory_bound = memory_mode == "bound"
    return {
        "display_name": display_name,
        "agent_provider_id": "ai.branespace.core.agentic_engine.agent_run",
        "agent_provider_plugin_id": "ai.branespace.core.agentic_engine",
        "model_provider_id": "ai.branespace.provider.openai.default",
        "model_provider_plugin_id": "ai.branespace.provider.openai",
        "model_id": model_id,
        "memory_mode": memory_mode,
        "memory_plugin_id": ("ai.branespace.memory.default" if memory_bound else None),
        "memory_recall_provider_id": (
            "ai.branespace.memory.default.recall" if memory_bound else None
        ),
        "memory_observe_provider_id": (
            "ai.branespace.memory.default.observe" if memory_bound else None
        ),
        "memory_scope_id": "research" if memory_bound else None,
        "computer_resource_reference": COMPUTER_RESOURCE,
    }


def services(endpoint, *, verifier=None, legacy=None):
    return HttpServices(
        status_service=StaticStatusService(
            KernelStatus(
                checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
            )
        ),
        local_http_command_authority_verifier=verifier or FakeAuthorityVerifier(),
        function_tool_preset_endpoint=endpoint,
        sequential_agent_run_composition_preset_endpoint=legacy,
    )


def body():
    return {
        **document_body(),
        "execution_profile": FUNCTION_TOOLS_PROFILE,
        "tool_options_snapshot_id": OPAQUE,
        "tool_binding_ids": [],
    }


class _RecordingEndpoint:
    def __init__(self):
        self.calls = []
        self.error = RuntimeError("must not reach endpoint")

    def __getattr__(self, name):
        def call(**values):
            self.calls.append((name, values))
            raise self.error

        return call
