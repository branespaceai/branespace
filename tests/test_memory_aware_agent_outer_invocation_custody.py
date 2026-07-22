from __future__ import annotations

import asyncio
import copy
import json
import pickle
import tempfile
import unittest
from contextlib import suppress
from pathlib import Path
from threading import Thread
from unittest.mock import patch

from branespace.app.services.agent_runs import memory_aware_bindings
from branespace.app.services.agent_runs.memory_aware_bindings import (
    AGENT_RUN_MEMORY_AWARE_OUTER_PREBINDING_UNAVAILABLE_REASON,
    _AgentRunMemoryAwareOuterPrebindingUnavailable,
)
from branespace.app.services.agent_runs.memory_aware_context import (
    AgentRunMemoryAwareOperationBindingContext,
    AgentRunMemoryAwareProviderInvocationContext,
    _AgentRunMemoryAwareInvocationController,
)
from branespace.app.services.agent_runs.memory_aware_execution import (
    _PreparedAgentRunMemoryAwareExecution,
)
from branespace.kernel.domain.agent_runs import AgentRunInitiator, AgentRunRequest
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory_aware_agent_runs import (
    AgentRunMemoryAwareAuthorityScope,
)
from branespace.kernel.domain.model_inference_authority import (
    ModelInferenceAuthorityScope,
)
from tests import test_memory_aware_agent_outer_prebinding as fixtures


class MemoryAwareAgentOuterInvocationCustodyTests(unittest.TestCase):
    def test_ready_custody_quiesces_before_observe_and_final_release_revokes_prebinding(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = fixtures._build_fixture(Path(tmpdir))
            try:
                prebinding, _binding, custody, execution_owner = _bound_custody(fixture)
                runtime_scope = _runtime_scope(custody)

                custody._quiesce_for_postterminal_observe(
                    _guard=memory_aware_bindings._OUTER_EXECUTION_OWNER_GUARD,
                    execution_owner=execution_owner,
                )

                self.assertEqual(_custody_state(custody), "observe_pending")
                self.assertFalse(runtime_scope.active)
                prebinding._revalidate_currentness()

                custody._release()
                custody._release()
                self.assertEqual(_custody_state(custody), "released")
                self.assertFalse(runtime_scope.active)
                with self.assertRaisesRegex(
                    _AgentRunMemoryAwareOuterPrebindingUnavailable,
                    f"^{AGENT_RUN_MEMORY_AWARE_OUTER_PREBINDING_UNAVAILABLE_REASON}$",
                ):
                    prebinding._revalidate_currentness()
            finally:
                asyncio.run(fixture.mounted_runtime.stop())

    def test_invoked_custody_quiesces_without_retaining_handler_runtime_fence(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = fixtures._build_fixture(Path(tmpdir))
            try:
                prebinding, binding, custody, execution_owner = _bound_custody(fixture)
                with self.assertRaisesRegex(AssertionError, "agent must not be invoked"):
                    custody._invoke_agent_handler(
                        _guard=memory_aware_bindings._OUTER_EXECUTION_OWNER_GUARD,
                        execution_owner=execution_owner,
                        request=_request(),
                        context=_context(binding),
                    )
                self.assertEqual(_custody_state(custody), "invoked")

                custody._quiesce_for_postterminal_observe(
                    _guard=memory_aware_bindings._OUTER_EXECUTION_OWNER_GUARD,
                    execution_owner=execution_owner,
                )

                self.assertEqual(_custody_state(custody), "observe_pending")
                self.assertFalse(_runtime_scope(custody).active)
                prebinding._revalidate_currentness()
                custody._release()
            finally:
                asyncio.run(fixture.mounted_runtime.stop())

    def test_post_quiescence_custody_rejects_every_handler_fence_operation(self) -> None:
        for operation in ("currentness", "run", "invoke"):
            with self.subTest(operation=operation), tempfile.TemporaryDirectory() as tmpdir:
                fixture = fixtures._build_fixture(Path(tmpdir))
                called = False
                custody = None
                try:
                    prebinding, binding, custody, execution_owner = _bound_custody(fixture)
                    custody._quiesce_for_postterminal_observe(
                        _guard=memory_aware_bindings._OUTER_EXECUTION_OWNER_GUARD,
                        execution_owner=execution_owner,
                    )
                    prebinding._revalidate_currentness()

                    def marker() -> None:
                        nonlocal called
                        called = True

                    with self.assertRaisesRegex(
                        _AgentRunMemoryAwareOuterPrebindingUnavailable,
                        f"^{AGENT_RUN_MEMORY_AWARE_OUTER_PREBINDING_UNAVAILABLE_REASON}$",
                    ):
                        if operation == "currentness":
                            custody._revalidate_currentness()
                        elif operation == "run":
                            custody._run_while_runtime_active(
                                _guard=memory_aware_bindings._OUTER_EXECUTION_OWNER_GUARD,
                                execution_owner=execution_owner,
                                work=marker,
                            )
                        else:
                            custody._invoke_agent_handler(
                                _guard=memory_aware_bindings._OUTER_EXECUTION_OWNER_GUARD,
                                execution_owner=execution_owner,
                                request=_request(),
                                context=_context(binding),
                            )
                    self.assertFalse(called)
                    self.assertFalse(_runtime_scope(custody).active)
                    with self.assertRaises(_AgentRunMemoryAwareOuterPrebindingUnavailable):
                        prebinding._revalidate_currentness()
                finally:
                    if custody is not None:
                        with suppress(BaseException):
                            custody._release()
                    asyncio.run(fixture.mounted_runtime.stop())

    def test_quiescence_rejects_wrong_guard_owner_and_thread_fail_closed(self) -> None:
        for mismatch in ("guard", "owner", "thread"):
            with self.subTest(mismatch=mismatch), tempfile.TemporaryDirectory() as tmpdir:
                fixture = fixtures._build_fixture(Path(tmpdir))
                custody = None
                try:
                    prebinding, _binding, custody, execution_owner = _bound_custody(fixture)
                    guard = (
                        object()
                        if mismatch == "guard"
                        else memory_aware_bindings._OUTER_EXECUTION_OWNER_GUARD
                    )
                    owner = object() if mismatch == "owner" else execution_owner
                    raised: list[BaseException] = []

                    if mismatch == "thread":
                        worker = Thread(
                            target=_capture_quiescence,
                            args=(raised, custody, guard, owner),
                        )
                        worker.start()
                        worker.join(timeout=5)
                        self.assertFalse(worker.is_alive())
                    else:
                        _capture_quiescence(raised, custody, guard, owner)

                    self.assertEqual(len(raised), 1)
                    self.assertIs(type(raised[0]), _AgentRunMemoryAwareOuterPrebindingUnavailable)
                    self.assertEqual(_custody_state(custody), "revoked")
                    self.assertFalse(_runtime_scope(custody).active)
                    with self.assertRaises(_AgentRunMemoryAwareOuterPrebindingUnavailable):
                        prebinding._revalidate_currentness()
                finally:
                    if custody is not None:
                        with suppress(BaseException):
                            custody._release()
                    asyncio.run(fixture.mounted_runtime.stop())

    def test_quiescence_preserves_runtime_scope_revoke_base_exception_and_cleans_up(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = fixtures._build_fixture(Path(tmpdir))
            custody = None
            fatal = _CustodyFatal()
            try:
                prebinding, _binding, custody, execution_owner = _bound_custody(fixture)
                runtime_scope = _runtime_scope(custody)
                with (
                    patch.object(type(runtime_scope), "revoke", side_effect=fatal),
                    self.assertRaises(_CustodyFatal) as raised,
                ):
                    custody._quiesce_for_postterminal_observe(
                        _guard=memory_aware_bindings._OUTER_EXECUTION_OWNER_GUARD,
                        execution_owner=execution_owner,
                    )
                self.assertIs(raised.exception, fatal)
                self.assertEqual(_custody_state(custody), "revoked")
                with self.assertRaises(_AgentRunMemoryAwareOuterPrebindingUnavailable):
                    prebinding._revalidate_currentness()

                custody._release()
                self.assertEqual(_custody_state(custody), "released")
                self.assertFalse(runtime_scope.active)
            finally:
                if custody is not None:
                    with suppress(BaseException):
                        custody._release()
                asyncio.run(fixture.mounted_runtime.stop())

    def test_final_release_preserves_base_exception_and_can_retry_scope_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = fixtures._build_fixture(Path(tmpdir))
            custody = None
            fatal = _CustodyFatal()
            try:
                prebinding, _binding, custody, _execution_owner = _bound_custody(fixture)
                runtime_scope = _runtime_scope(custody)
                with (
                    patch.object(type(runtime_scope), "revoke", side_effect=fatal),
                    self.assertRaises(_CustodyFatal) as raised,
                ):
                    custody._release()
                self.assertIs(raised.exception, fatal)
                self.assertEqual(_custody_state(custody), "release_failed")
                self.assertTrue(runtime_scope.active)
                with self.assertRaises(_AgentRunMemoryAwareOuterPrebindingUnavailable):
                    prebinding._revalidate_currentness()

                custody._release()
                self.assertEqual(_custody_state(custody), "released")
                self.assertFalse(runtime_scope.active)
            finally:
                if custody is not None:
                    with suppress(BaseException):
                        custody._release()
                asyncio.run(fixture.mounted_runtime.stop())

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


def _bound_custody(fixture: fixtures._Fixture):
    prebinding = fixtures._prepare(fixture)
    binding = fixtures._zero_lane_binding(fixture)
    custody = prebinding._claim_outer_invocation_custody(
        binding=binding,
        authority_scope=_zero_lane_authority_scope(fixture, binding),
        initiator=_local_initiator(),
    )
    execution_owner = object.__new__(_PreparedAgentRunMemoryAwareExecution)
    custody._bind_execution_owner(
        _guard=memory_aware_bindings._OUTER_EXECUTION_OWNER_GUARD,
        execution_owner=execution_owner,
    )
    return prebinding, binding, custody, execution_owner


def _runtime_scope(custody):
    return object.__getattribute__(
        custody,
        "_AgentRunMemoryAwareOuterInvocationCustody__runtime_scope",
    )


def _custody_state(custody) -> str:
    return object.__getattribute__(
        custody,
        "_AgentRunMemoryAwareOuterInvocationCustody__state",
    )


def _request() -> AgentRunRequest:
    return AgentRunRequest.from_payload(
        {
            "schema_version": 1,
            "goal": [{"type": "text", "text": "custody fixture input"}],
            "metadata": {},
        }
    )


def _context(binding) -> AgentRunMemoryAwareProviderInvocationContext:
    return AgentRunMemoryAwareProviderInvocationContext(
        operation_binding_context=AgentRunMemoryAwareOperationBindingContext(
            schema_version=1,
            execution_profile=binding.payload["execution_profile"],
            binding_digest=binding.digest,
        ),
        controller=_AgentRunMemoryAwareInvocationController(
            host_recall_callback=lambda: None,  # type: ignore[arg-type,return-value]
            host_model_callback=lambda _payload, _selection: None,  # type: ignore[arg-type,return-value]
        ),
    )


class _CustodyFatal(BaseException):
    pass


def _capture_quiescence(raised, custody, guard, owner) -> None:
    try:
        custody._quiesce_for_postterminal_observe(
            _guard=guard,
            execution_owner=owner,
        )
    except BaseException as exc:
        raised.append(exc)


if __name__ == "__main__":
    unittest.main()
