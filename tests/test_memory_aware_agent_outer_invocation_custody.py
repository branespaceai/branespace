from __future__ import annotations

import asyncio
import copy
import json
import pickle
import tempfile
import unittest
from pathlib import Path

from branespace.app.services.agent_runs.memory_aware_bindings import (
    AGENT_RUN_MEMORY_AWARE_OUTER_PREBINDING_UNAVAILABLE_REASON,
    _AgentRunMemoryAwareOuterPrebindingUnavailable,
)
from branespace.kernel.domain.agent_runs import AgentRunInitiator
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory_aware_agent_runs import (
    AgentRunMemoryAwareAuthorityScope,
)
from branespace.kernel.domain.model_inference_authority import (
    ModelInferenceAuthorityScope,
)
from tests import test_memory_aware_agent_outer_prebinding as fixtures


class MemoryAwareAgentOuterInvocationCustodyTests(unittest.TestCase):
    def test_runtime_stop_revokes_exact_custody_currentness(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = fixtures._build_fixture(Path(tmpdir))
            try:
                prebinding = fixtures._prepare(fixture)
                binding = fixtures._zero_lane_binding(fixture)
                authority_scope = _zero_lane_authority_scope(fixture, binding)
                custody = prebinding._claim_outer_invocation_custody(
                    binding=binding,
                    authority_scope=authority_scope,
                    initiator=_local_initiator(),
                )

                asyncio.run(fixture.mounted_runtime.stop())
                with self.assertRaisesRegex(
                    _AgentRunMemoryAwareOuterPrebindingUnavailable,
                    f"^{AGENT_RUN_MEMORY_AWARE_OUTER_PREBINDING_UNAVAILABLE_REASON}$",
                ):
                    custody._revalidate_currentness()
            finally:
                asyncio.run(fixture.mounted_runtime.stop())

    def test_claim_and_handler_invocation_are_one_use_and_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = fixtures._build_fixture(Path(tmpdir))
            try:
                prebinding = fixtures._prepare(fixture)
                binding = fixtures._zero_lane_binding(fixture)
                authority_scope = _zero_lane_authority_scope(fixture, binding)
                custody = prebinding._claim_outer_invocation_custody(
                    binding=binding,
                    authority_scope=authority_scope,
                    initiator=_local_initiator(),
                )
                runtime_scope = object.__getattribute__(
                    custody,
                    "_AgentRunMemoryAwareOuterInvocationCustody__runtime_scope",
                )
                self.assertTrue(runtime_scope.active)

                with self.assertRaisesRegex(
                    _AgentRunMemoryAwareOuterPrebindingUnavailable,
                    f"^{AGENT_RUN_MEMORY_AWARE_OUTER_PREBINDING_UNAVAILABLE_REASON}$",
                ):
                    prebinding._claim_outer_invocation_custody(
                        binding=binding,
                        authority_scope=authority_scope,
                        initiator=_local_initiator(),
                    )
                self.assertFalse(runtime_scope.active)
                with self.assertRaisesRegex(
                    _AgentRunMemoryAwareOuterPrebindingUnavailable,
                    f"^{AGENT_RUN_MEMORY_AWARE_OUTER_PREBINDING_UNAVAILABLE_REASON}$",
                ):
                    custody._revalidate_currentness()
            finally:
                asyncio.run(fixture.mounted_runtime.stop())

    def test_custody_is_opaque_noncopyable_and_nonserializable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = fixtures._build_fixture(Path(tmpdir))
            try:
                prebinding = fixtures._prepare(fixture)
                binding = fixtures._zero_lane_binding(fixture)
                custody = prebinding._claim_outer_invocation_custody(
                    binding=binding,
                    authority_scope=_zero_lane_authority_scope(fixture, binding),
                    initiator=_local_initiator(),
                )

                rendered = repr(custody)
                self.assertNotIn(fixtures.AGENT_PROVIDER_ID, rendered)
                self.assertNotIn(fixtures.MODEL_PROVIDER_ID, rendered)
                self.assertNotIn("sha256:", rendered)
                self.assertNotIn("0x", rendered)
                self.assertFalse(hasattr(custody, "__dict__"))
                for operation in (
                    lambda: copy.copy(custody),
                    lambda: copy.deepcopy(custody),
                    lambda: pickle.dumps(custody),
                    lambda: json.dumps(custody),
                ):
                    with self.assertRaises(TypeError):
                        operation()
                custody._release()
            finally:
                asyncio.run(fixture.mounted_runtime.stop())


def _zero_lane_authority_scope(
    fixture: fixtures._Fixture,
    binding,
) -> AgentRunMemoryAwareAuthorityScope:
    model_authority = next(
        item
        for item in fixture.runtime.model_inference_authorities
        if item.provider_id == fixtures.MODEL_PROVIDER_ID
    )
    model_scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=fixtures.MODEL_PROVIDER_ID,
        provider_plugin_id=fixtures.MODEL_PLUGIN_ID,
        provider_class=model_authority.provider_class,
        model_id=fixtures.MODEL_ID,
        data_egress_class=model_authority.data_egress_class,
        connection_type_id=model_authority.connection_type_id,
    )
    return AgentRunMemoryAwareAuthorityScope.from_parts(
        agent_provider_id=fixtures.AGENT_PROVIDER_ID,
        agent_provider_plugin_id=fixtures.AGENT_PLUGIN_ID,
        model_authority_scope=model_scope,
        binding=binding,
    )


def _local_initiator() -> AgentRunInitiator:
    return AgentRunInitiator.for_local_operator(command_origin=LOCAL_CLI_COMMAND_ORIGIN)


if __name__ == "__main__":
    unittest.main()
