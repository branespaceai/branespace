from __future__ import annotations

from branespace.app.services.agents.runs.memory_aware.execution import (
    _prepare_agent_run_memory_aware_execution,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunInitiator,
    AgentRunRequest,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference_authority import (
    ModelInferenceAuthorityScope,
)
from tests.support.agents.memory_aware.outer import _grant_scope
from tests.support.memory.profiles import profile_scoped_callers as profile_fixtures


def _prepare(
    joined,
    *,
    recall,
    observe,
    binding=None,
    authority_scope=None,
    initiator=None,
):
    return _prepare_agent_run_memory_aware_execution(
        home=joined.fixture.memory.app_home,
        plugin_source_roots=(joined.fixture.memory.source_root,),
        mounted_runtime=joined.fixture.mounted_runtime,
        initiator=(
            AgentRunInitiator.for_local_operator(command_origin=LOCAL_CLI_COMMAND_ORIGIN)
            if initiator is None
            else initiator
        ),
        outer_prebinding=joined.fixture.outer_prebinding,
        binding=joined.binding if binding is None else binding,
        authority_scope=(joined.authority_scope if authority_scope is None else authority_scope),
        recall=recall,
        observe=observe,
    )


def _grant_final_model_authority(joined) -> None:
    _grant_scope(
        joined.fixture.memory.app_home,
        caller_plugin_id=joined.binding.payload["agent_provider"]["provider_plugin_id"],
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        scope=ModelInferenceAuthorityScope.from_payload(
            joined.authority_scope.payload["model_authority_scope"]
        ),
    )


def _request() -> AgentRunRequest:
    return AgentRunRequest.from_payload(
        {
            "schema_version": 1,
            "goal": [{"type": "text", "text": "fixture input"}],
            "metadata": {},
        }
    )


def _agent_runtime_source(handler_body: str) -> str:
    return f"""from __future__ import annotations


def handle(request, context):
{handler_body}


def register(context):
    context.provide_capability(
        provider_id={profile_fixtures._AGENT_PROVIDER_ID!r},
        capability_name="agent.run",
        risk_class="high",
        handler=handle,
    )
    context.declare_agent_run_memory_aware_requirement(
        provider_id={profile_fixtures._AGENT_PROVIDER_ID!r},
    )
"""
