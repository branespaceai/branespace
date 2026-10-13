from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

from branespace.app.services.agents.runs.memory_aware.authority import (
    _AgentRunMemoryAwareAuthorityState,
    _inspect_agent_run_memory_aware_outer_authority,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference_authority import (
    ModelInferenceAuthorityScope,
)
from tests.support.agents.memory_aware import outer as fixtures
from tests.support.agents.memory_aware.outer import (
    _grant_scope,
    _zero_lane_authority_scope,
)


class MemoryAwareAgentOuterAuthorityTests(unittest.TestCase):
    def test_local_operator_requires_only_the_exact_final_model_grant(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = fixtures._build_fixture(Path(tmpdir))
            try:
                binding = fixtures._zero_lane_binding(fixture)
                authority_scope = _zero_lane_authority_scope(fixture, binding)
                initiator = AgentRunInitiator.for_local_operator(
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN
                )

                self.assertIs(
                    _inspect_agent_run_memory_aware_outer_authority(
                        storage_provider=fixture.mounted_runtime.loading_result._publication_metadata.storage_provider,
                        app_home=fixture.app_home,
                        binding=binding,
                        authority_scope=authority_scope,
                        initiator=initiator,
                    ),
                    _AgentRunMemoryAwareAuthorityState.DENIED,
                )
                _grant_scope(
                    fixture.app_home,
                    caller_plugin_id=fixtures.AGENT_PLUGIN_ID,
                    capability_name=MODEL_INFER_CAPABILITY_NAME,
                    scope=ModelInferenceAuthorityScope.from_payload(
                        authority_scope.payload["model_authority_scope"]
                    ),
                )
                self.assertIs(
                    _inspect_agent_run_memory_aware_outer_authority(
                        storage_provider=fixture.mounted_runtime.loading_result._publication_metadata.storage_provider,
                        app_home=fixture.app_home,
                        binding=binding,
                        authority_scope=authority_scope,
                        initiator=initiator,
                    ),
                    _AgentRunMemoryAwareAuthorityState.READY,
                )
            finally:
                asyncio.run(fixture.mounted_runtime.stop())

    def test_plugin_initiator_requires_composite_and_final_model_grants(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = fixtures._build_fixture(Path(tmpdir))
            try:
                binding = fixtures._zero_lane_binding(fixture)
                authority_scope = _zero_lane_authority_scope(fixture, binding)
                caller_plugin_id = "fixture.memory_aware.caller"
                initiator = AgentRunInitiator.for_plugin(caller_plugin_id)
                _grant_scope(
                    fixture.app_home,
                    caller_plugin_id=fixtures.AGENT_PLUGIN_ID,
                    capability_name=MODEL_INFER_CAPABILITY_NAME,
                    scope=ModelInferenceAuthorityScope.from_payload(
                        authority_scope.payload["model_authority_scope"]
                    ),
                )

                self.assertIs(
                    _inspect_agent_run_memory_aware_outer_authority(
                        storage_provider=fixture.mounted_runtime.loading_result._publication_metadata.storage_provider,
                        app_home=fixture.app_home,
                        binding=binding,
                        authority_scope=authority_scope,
                        initiator=initiator,
                    ),
                    _AgentRunMemoryAwareAuthorityState.DENIED,
                )
                _grant_scope(
                    fixture.app_home,
                    caller_plugin_id=caller_plugin_id,
                    capability_name=AGENT_RUN_CAPABILITY_NAME,
                    scope=authority_scope,
                )
                self.assertIs(
                    _inspect_agent_run_memory_aware_outer_authority(
                        storage_provider=fixture.mounted_runtime.loading_result._publication_metadata.storage_provider,
                        app_home=fixture.app_home,
                        binding=binding,
                        authority_scope=authority_scope,
                        initiator=initiator,
                    ),
                    _AgentRunMemoryAwareAuthorityState.READY,
                )
            finally:
                asyncio.run(fixture.mounted_runtime.stop())


if __name__ == "__main__":
    unittest.main()
