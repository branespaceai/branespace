from __future__ import annotations

import copy
import os
import pickle
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.construction.local_cli.runtime import (
    fence as fence_module,
)
from branespace.app.services.agents.runs.sequential.construction.local_cli.runtime.fence import (
    _require_local_cli_sequential_response_construction_runtime_fenced,
)
from branespace.app.services.agents.runs.sequential.construction.local_cli.runtime.result import (
    _open_local_cli_response_construction_result_handoff,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from branespace.app.services.extensions.runtime.mounted.mount import (
    MountedPluginRuntime,
)
from branespace.app.services.extensions.runtime.mounted.scopes import (
    PluginRuntimeOperationScope,
    PluginRuntimeOperationScopeRegistry,
)
from tests.unit.agents.runs._response_construction_fence import (
    FirstReturnLoss,
    RuntimeFence,
    assert_foreign_thread_rejected,
    assert_fork_rejected,
)

PRIVATE_PATH_CANARY = "PRIVATE_RUNTIME_PATH_CANARY"


class LocalCliSequentialResponseConstructionRuntimeFenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()

    def test_gate_scope_and_completed_runtime_return_interruptions_replay(self) -> None:
        gate_fixture = self._new_fixture("gate-interrupt")
        original_finish = ComputerExecutionProcessGates.finish_shutdown
        finish_loss = FirstReturnLoss()

        def interrupted_finish(gates, *, timeout_seconds):
            return finish_loss.after(original_finish(gates, timeout_seconds=timeout_seconds))

        with patch.object(
            ComputerExecutionProcessGates,
            "finish_shutdown",
            interrupted_finish,
        ):
            self.assertIs(gate_fixture.settle(), False)
            self.assertIs(gate_fixture.scope.active, True)
            self.assertIs(gate_fixture.settle(), True)

        scope_fixture = self._new_fixture("scope-interrupt")
        with _interrupt_revoke(scope_fixture.scope):
            self.assertIs(scope_fixture.settle(), False)
            self.assertIs(scope_fixture.scope.active, False)
            self.assertIs(scope_fixture.settle(), True)

        runtime_fixture = self._new_fixture("runtime-return-interrupt")
        original_runtime_stop = MountedPluginRuntime._stop_with_evidence
        original_registry_stop = PluginRuntimeOperationScopeRegistry.stop
        runtime_calls = 0
        registry_cycles = 0

        async def interrupted_runtime_stop(runtime, *, binding):
            nonlocal runtime_calls
            result = await original_runtime_stop(runtime, binding=binding)
            runtime_calls += 1
            if runtime_calls == 1:
                raise KeyboardInterrupt
            return result

        def counted_registry_stop(registry):
            nonlocal registry_cycles
            registry_cycles += 1
            return original_registry_stop(registry)

        with (
            patch.object(
                MountedPluginRuntime,
                "_stop_with_evidence",
                interrupted_runtime_stop,
            ),
            patch.object(
                PluginRuntimeOperationScopeRegistry,
                "stop",
                counted_registry_stop,
            ),
        ):
            self.assertIs(runtime_fixture.settle(), False)
            self.assertIs(runtime_fixture.settle(), True)
        self.assertEqual(runtime_calls, 2)
        self.assertEqual(registry_cycles, 1)

    def test_extra_scope_interruption_is_retained_and_closed_on_retry(self) -> None:
        fixture = self._new_fixture()
        registry = fixture.binding._runtime_stop_binding._operation_scope_registry
        extra_scope = registry.open_scope()
        with _interrupt_revoke(extra_scope):
            self.assertIs(fixture.settle(), False)
            self.assertIs(extra_scope.active, False)
            self.assertIs(fixture.settle(), True)
        self.assertEqual(self._registry_scope_count(fixture.binding), 0)

    def test_runtime_binding_stops_original_registry_after_runtime_field_swap(self) -> None:
        fixture = self._new_fixture()
        original_registry = fixture.binding._runtime_stop_binding._operation_scope_registry
        replacement_registry = PluginRuntimeOperationScopeRegistry()
        fixture.runtime._operation_scope_registry = replacement_registry
        self.assertIs(fixture.settle(), True)
        self.assertTrue(original_registry._stopped.is_set())
        self.assertFalse(original_registry._accepting)
        self.assertFalse(original_registry._scopes)
        self.assertTrue(replacement_registry._accepting)

    def test_result_verifier_deposit_rejects_foreign_and_stale_inputs(self) -> None:
        default = self._new_fixture()
        fence = RuntimeFence(self, self.root / PRIVATE_PATH_CANARY / "verifier-deposit")
        binding = fence.binding
        result_destination = _open_local_cli_response_construction_result_handoff()
        bootstrap_verifier = result_destination._result_retention_pair[1]
        verifier_type = type(bootstrap_verifier)

        with (
            patch.object(
                verifier_type,
                "_transfer_to_runtime_fence",
                side_effect=KeyboardInterrupt,
            ),
            self.assertRaises(KeyboardInterrupt),
        ):
            result_destination._bind_runtime_fence(runtime_binding=binding)
        destination_binding = fence.owner._destination_binding
        self.assertIsNone(destination_binding._retention_verifier)
        with self.assertRaises((TypeError, RuntimeError)):
            destination_binding._deposit_result_retention_verifier(
                bootstrap_verifier=bootstrap_verifier,
                fence_verifier=default.destination_binding._retention_verifier,
                retention_binding=destination_binding._retention_binding,
            )
        result_destination._bind_runtime_fence(runtime_binding=binding)
        with self.assertRaises(RuntimeError):
            destination_binding._deposit_result_retention_verifier(
                bootstrap_verifier=bootstrap_verifier,
                fence_verifier=destination_binding._retention_verifier,
                retention_binding=destination_binding._retention_binding,
            )

    def test_terminal_ack_replay_finishes_every_partial_scrub_phase(self) -> None:
        for completed_phases in range(6):
            with self.subTest(completed_phases=completed_phases):
                fixture = self._new_fixture(f"ack-scrub-{completed_phases}")
                self.assertTrue(fixture.settle())
                evidence = fixture.claim()
                owner = fixture.owner
                receipt = object()
                owner._ack_record = (
                    fixture.binding,
                    fixture.destination_binding,
                    evidence,
                    receipt,
                )
                owner._ack_retention_material = (
                    fixture.destination_binding._retention_verifier,
                    fixture.destination_binding._retention_binding,
                )
                owner._acknowledged = True
                object_phases = (
                    (fixture.binding, fence_module._RUNTIME_BINDING_SCRUB),
                    (fixture.destination_binding, fence_module._DESTINATION_BINDING_SCRUB),
                    (evidence, fence_module._EVIDENCE_SCRUB),
                )
                for value, names in object_phases[:completed_phases]:
                    for name in names:
                        object.__setattr__(value, name, None)
                if completed_phases >= 4:
                    owner._binding = None
                    owner._destination_binding = None
                    owner._result_destination = None
                    owner._evidence = None
                if completed_phases >= 5:
                    owner._ack_retention_material = None

                owner._scrub_acknowledged()

                for value, names in object_phases:
                    self.assertTrue(all(getattr(value, name) is None for name in names))
                self.assertIsNone(owner._binding)
                self.assertIsNone(owner._destination_binding)
                self.assertIsNone(owner._result_destination)
                self.assertIsNone(owner._evidence)
                self.assertIsNone(owner._ack_retention_material)
                self.assertTrue(owner._acknowledged)

    def test_owner_objects_are_thread_local_noncopyable_and_redacted(self) -> None:
        fixture = self._new_fixture()
        assert_foreign_thread_rejected(self, fixture.settle)
        self.assertIs(fixture.settle(), True)
        evidence = fixture.claim()
        values = (
            fixture.owner,
            fixture.binding,
            fixture.destination_binding,
            evidence,
            fixture.binding._runtime_stop_binding,
            fixture.owner._runtime_stop_evidence,
        )
        for value in values:
            with self.subTest(value=type(value).__name__):
                rendered = repr(value)
                self.assertNotIn(PRIVATE_PATH_CANARY, rendered)
                self.assertNotIn(str(self.root), rendered)
                with self.assertRaises(TypeError):
                    copy.copy(value)
                with self.assertRaises(TypeError):
                    copy.deepcopy(value)
                with self.assertRaises(TypeError):
                    pickle.dumps(value)

    @unittest.skipUnless(hasattr(os, "fork"), "fork is required")
    def test_forked_child_rejects_before_inherited_owner_lock(self) -> None:
        fixture = self._new_fixture()
        assert_fork_rejected(self, fixture.owner._lock, fixture.settle)

    def _new_fixture(self, name: str = "default") -> _Fixture:
        return _Fixture(self, self.root / PRIVATE_PATH_CANARY / name)

    @staticmethod
    def _registry_scope_count(binding) -> int:
        registry = binding._runtime_stop_binding._operation_scope_registry
        with registry._lock:
            return len(registry._scopes)


def _interrupt_revoke(target: PluginRuntimeOperationScope):
    original_revoke = PluginRuntimeOperationScope.revoke
    loss = FirstReturnLoss()

    def interrupted_revoke(scope):
        result = original_revoke(scope)
        return loss.after(result) if scope is target else result

    return patch.object(PluginRuntimeOperationScope, "revoke", interrupted_revoke)


class _Fixture(RuntimeFence):
    def __init__(self, test: unittest.TestCase, home: Path) -> None:
        super().__init__(test, home)
        self.result_destination = _open_local_cli_response_construction_result_handoff()
        self.result_destination._bind_runtime_fence(runtime_binding=self.binding)
        self.bind_scope(self.result_destination._runtime_fence_destination_binding())

    def settle(self) -> bool:
        return self.owner._settle(
            binding=self.binding,
            destination_binding=self.destination_binding,
            mounted_runtime=self.runtime,
            runtime_scope=self.scope,
            process_gates=self.gates,
        )

    def claim(self):
        return self.owner._claim_fenced_evidence(
            binding=self.binding,
            destination_binding=self.destination_binding,
        )

    def require(self, evidence) -> None:
        _require_local_cli_sequential_response_construction_runtime_fenced(
            evidence,
            expected_binding=self.binding,
            expected_destination_binding=self.destination_binding,
        )


if __name__ == "__main__":
    unittest.main()
