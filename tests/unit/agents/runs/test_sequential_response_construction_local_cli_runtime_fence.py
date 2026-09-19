from __future__ import annotations

import asyncio
import copy
import inspect
import os
import pickle
import threading
import unittest
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.construction.local_cli.publication import (
    retention as retention_module,
)
from branespace.app.services.agents.runs.sequential.construction.local_cli.runtime import (
    fence as fence_module,
)
from branespace.app.services.agents.runs.sequential.construction.local_cli.runtime.fence import (
    _bind_local_cli_sequential_response_construction_result_destination,
    _open_local_cli_sequential_response_construction_runtime_fence,
    _require_local_cli_sequential_response_construction_process_gates,
    _require_local_cli_sequential_response_construction_runtime_fenced,
    _require_local_cli_sequential_response_construction_runtime_scope,
)
from branespace.app.services.agents.runs.sequential.construction.local_cli.runtime.result import (
    _open_local_cli_response_construction_result_handoff,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from branespace.app.services.computer_executions.custody.primitives import (
    ComputerExecutionProcessGateShutdownResult,
    ComputerExecutionProcessGateShutdownState,
)
from branespace.app.services.extensions.runtime.loading.queries import PluginRuntimeLoadingResult
from branespace.app.services.extensions.runtime.mounted.mount import (
    MountedPluginRuntime,
    mount_plugin_runtime,
)
from branespace.app.services.extensions.runtime.mounted.scopes import (
    PluginRuntimeOperationScope,
    PluginRuntimeOperationScopeRegistry,
)

PRIVATE_PATH_CANARY = "PRIVATE_RUNTIME_PATH_CANARY"


class LocalCliSequentialResponseConstructionRuntimeFenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.fixture = self._new_fixture("default")

    def test_success_orders_full_fence_and_rejects_premature_ack(self) -> None:
        fixture = self.fixture
        events: list[str] = []
        original_begin = ComputerExecutionProcessGates.begin_shutdown
        original_finish = ComputerExecutionProcessGates.finish_shutdown
        original_revoke = PluginRuntimeOperationScope.revoke
        original_stop = MountedPluginRuntime._stop_with_evidence

        def begin(gates: ComputerExecutionProcessGates):
            events.append("gates.begin")
            return original_begin(gates)

        def finish(gates: ComputerExecutionProcessGates, *, timeout_seconds: float):
            events.append(f"gates.finish:{timeout_seconds}")
            return original_finish(gates, timeout_seconds=timeout_seconds)

        def revoke(scope: PluginRuntimeOperationScope):
            events.append("scope.revoke")
            return original_revoke(scope)

        async def stop(runtime: MountedPluginRuntime, *, binding):
            events.append("runtime.stop")
            return await original_stop(runtime, binding=binding)

        with (
            patch.object(ComputerExecutionProcessGates, "begin_shutdown", begin),
            patch.object(ComputerExecutionProcessGates, "finish_shutdown", finish),
            patch.object(PluginRuntimeOperationScope, "revoke", revoke),
            patch.object(MountedPluginRuntime, "_stop_with_evidence", stop),
        ):
            self.assertIs(fixture.settle(), True)

        self.assertEqual(
            events[:4],
            ["gates.begin", "gates.finish:5.0", "scope.revoke", "runtime.stop"],
        )
        self.assertIs(fixture.scope.active, False)
        evidence = fixture.claim()
        self.assertIs(fixture.claim(), evidence)
        fixture.require(evidence)
        with self.assertRaises(RuntimeError):
            fixture.owner._acknowledge_fenced_evidence(
                binding=fixture.binding,
                destination_binding=fixture.destination_binding,
                evidence=evidence,
                result_retained_receipt=object(),
            )
        with self.assertRaises(RuntimeError):
            fixture.result_destination._claim_runtime_fence_result_retained_receipt()

    def test_destination_binding_is_mandatory_exact_and_bound_before_effects(self) -> None:
        fixture = self.fixture
        foreign = self._new_fixture("foreign")
        self.assertIs(
            _require_local_cli_sequential_response_construction_process_gates(
                fixture.binding,
                destination_binding=fixture.destination_binding,
            ),
            fixture.gates,
        )
        wrong_destinations = (object(), foreign.destination_binding)
        for destination in wrong_destinations:
            with (
                self.subTest(destination=type(destination).__name__),
                self.assertRaises((TypeError, RuntimeError)),
            ):
                _require_local_cli_sequential_response_construction_runtime_scope(
                    fixture.binding,
                    destination_binding=destination,
                    mounted_runtime=fixture.runtime,
                    process_gates=fixture.gates,
                )
        with self.assertRaises(RuntimeError):
            _bind_local_cli_sequential_response_construction_result_destination(
                fixture.binding,
                destination=foreign.result_destination,
            )
        with self.assertRaises(TypeError):
            _bind_local_cli_sequential_response_construction_result_destination(
                fixture.binding,
                destination=object(),
            )
        self.assertFalse(hasattr(retention_module, "_DESTINATION_GUARD"))
        self.assertFalse(
            hasattr(
                retention_module,
                "_mint_local_cli_sequential_response_construction_result_retention_pair",
            )
        )
        self.assertFalse(
            hasattr(
                fence_module,
                "_publish_local_cli_sequential_response_construction_result_retained",
            )
        )

    def test_wrong_runtime_scope_gates_binding_and_destination_reject(self) -> None:
        fixture = self.fixture
        other = self._new_fixture("other")
        cases = (
            dict(
                binding=fixture.binding,
                destination_binding=fixture.destination_binding,
                mounted_runtime=other.runtime,
                runtime_scope=fixture.scope,
                process_gates=fixture.gates,
            ),
            dict(
                binding=fixture.binding,
                destination_binding=fixture.destination_binding,
                mounted_runtime=fixture.runtime,
                runtime_scope=other.scope,
                process_gates=fixture.gates,
            ),
            dict(
                binding=fixture.binding,
                destination_binding=fixture.destination_binding,
                mounted_runtime=fixture.runtime,
                runtime_scope=fixture.scope,
                process_gates=other.gates,
            ),
            dict(
                binding=other.binding,
                destination_binding=other.destination_binding,
                mounted_runtime=fixture.runtime,
                runtime_scope=fixture.scope,
                process_gates=fixture.gates,
            ),
            dict(
                binding=fixture.binding,
                destination_binding=other.destination_binding,
                mounted_runtime=fixture.runtime,
                runtime_scope=fixture.scope,
                process_gates=fixture.gates,
            ),
        )
        for arguments in cases:
            with self.subTest(arguments=tuple(arguments)):
                with self.assertRaises(RuntimeError) as raised:
                    fixture.owner._settle(**arguments)
                self.assertIsNone(raised.exception.__cause__)
                self.assertIsNone(raised.exception.__context__)
        self.assertIs(fixture.scope.active, True)
        self.assertIs(other.scope.active, True)

    def test_incomplete_process_gate_retains_runtime_until_retry(self) -> None:
        fixture = self.fixture
        incomplete = ComputerExecutionProcessGateShutdownResult(
            state=ComputerExecutionProcessGateShutdownState.INCOMPLETE,
            active_http_leases=1,
            active_physical_leases=0,
            newly_quarantined_physical_resources=0,
        )
        with patch.object(
            ComputerExecutionProcessGates,
            "finish_shutdown",
            return_value=incomplete,
        ):
            self.assertIs(fixture.settle(), False)
        self.assertIs(fixture.scope.active, True)
        self.assertTrue(self._registry_accepting(fixture.binding))
        with self.assertRaises(RuntimeError):
            fixture.claim()
        self.assertIs(fixture.settle(), True)

    def test_settle_withholds_proof_inside_exact_runtime_scope_callback(self) -> None:
        fixture = self.fixture
        callback_events: list[str] = []

        def attempt_reentrant_settle() -> None:
            callback_events.append("before")
            self.assertIs(fixture.settle(), False)
            self.assertTrue(fixture.scope.active)
            self.assertIsNone(fixture.owner._evidence)
            callback_events.append("after")

        fixture.scope._run_while_active(attempt_reentrant_settle)

        self.assertEqual(callback_events, ["before", "after"])
        self.assertIs(fixture.settle(), True)
        fixture.require(fixture.claim())

    def test_gate_scope_and_completed_runtime_return_interruptions_replay(self) -> None:
        gate_fixture = self._new_fixture("gate-interrupt")
        original_finish = ComputerExecutionProcessGates.finish_shutdown
        finish_calls = 0

        def interrupted_finish(gates, *, timeout_seconds):
            nonlocal finish_calls
            result = original_finish(gates, timeout_seconds=timeout_seconds)
            finish_calls += 1
            if finish_calls == 1:
                raise KeyboardInterrupt
            return result

        with patch.object(
            ComputerExecutionProcessGates,
            "finish_shutdown",
            interrupted_finish,
        ):
            self.assertIs(gate_fixture.settle(), False)
            self.assertIs(gate_fixture.scope.active, True)
            self.assertIs(gate_fixture.settle(), True)

        scope_fixture = self._new_fixture("scope-interrupt")
        original_revoke = PluginRuntimeOperationScope.revoke
        interrupted = False

        def interrupted_revoke(scope):
            nonlocal interrupted
            result = original_revoke(scope)
            if scope is scope_fixture.scope and not interrupted:
                interrupted = True
                raise KeyboardInterrupt
            return result

        with patch.object(PluginRuntimeOperationScope, "revoke", interrupted_revoke):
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
        fixture = self.fixture
        registry = fixture.binding._runtime_stop_binding._operation_scope_registry
        extra_scope = registry.open_scope()
        original_revoke = PluginRuntimeOperationScope.revoke
        interrupted = False

        def interrupted_extra_revoke(scope):
            nonlocal interrupted
            result = original_revoke(scope)
            if scope is extra_scope and not interrupted:
                interrupted = True
                raise KeyboardInterrupt
            return result

        with patch.object(
            PluginRuntimeOperationScope,
            "revoke",
            interrupted_extra_revoke,
        ):
            self.assertIs(fixture.settle(), False)
            self.assertIs(extra_scope.active, False)
            self.assertIs(fixture.settle(), True)
        self.assertEqual(self._registry_scope_count(fixture.binding), 0)

    def test_runtime_binding_stops_original_registry_after_runtime_field_swap(self) -> None:
        fixture = self.fixture
        original_registry = fixture.binding._runtime_stop_binding._operation_scope_registry
        replacement_registry = PluginRuntimeOperationScopeRegistry()
        fixture.runtime._operation_scope_registry = replacement_registry
        self.assertIs(fixture.settle(), True)
        self.assertTrue(original_registry._stopped.is_set())
        self.assertFalse(original_registry._accepting)
        self.assertFalse(original_registry._scopes)
        self.assertTrue(replacement_registry._accepting)

    def test_bind_and_destination_publication_return_loss_replay_exact_alias(self) -> None:
        runtime = self._mount_runtime("bind-return-loss")
        gates = ComputerExecutionProcessGates()
        owner = _open_local_cli_sequential_response_construction_runtime_fence()
        original_open = MountedPluginRuntime._open_stop_binding
        calls = 0

        def interrupted_open(mounted_runtime):
            nonlocal calls
            result = original_open(mounted_runtime)
            calls += 1
            if calls == 1:
                raise KeyboardInterrupt
            return result

        with patch.object(MountedPluginRuntime, "_open_stop_binding", interrupted_open):
            with self.assertRaises(KeyboardInterrupt):
                owner._bind(mounted_runtime=runtime, process_gates=gates)
            binding = owner._bind(mounted_runtime=runtime, process_gates=gates)
        self.assertEqual(calls, 2)
        self.assertIs(runtime._open_stop_binding(), binding._runtime_stop_binding)
        result_destination = _open_local_cli_response_construction_result_handoff()
        verifier_type = type(result_destination._result_retention_pair[1])
        exact_publish = verifier_type._publish_destination_binding
        publication_calls = 0

        def interrupted_publish(verifier, **arguments):
            nonlocal publication_calls
            result = exact_publish(verifier, **arguments)
            publication_calls += 1
            if publication_calls == 1:
                raise KeyboardInterrupt
            return result

        with patch.object(
            verifier_type,
            "_publish_destination_binding",
            new=interrupted_publish,
        ):
            with self.assertRaises(KeyboardInterrupt):
                result_destination._bind_runtime_fence(runtime_binding=binding)
            result_destination._bind_runtime_fence(runtime_binding=binding)
            destination = result_destination._runtime_fence_destination_binding()
        self.assertEqual(publication_calls, 2)
        result_destination._bind_runtime_fence(runtime_binding=binding)
        self.assertIs(
            result_destination._runtime_fence_destination_binding(),
            destination,
        )
        scope = _require_local_cli_sequential_response_construction_runtime_scope(
            binding,
            destination_binding=destination,
            mounted_runtime=runtime,
            process_gates=gates,
        )
        self.assertTrue(
            owner._settle(
                binding=binding,
                destination_binding=destination,
                mounted_runtime=runtime,
                runtime_scope=scope,
                process_gates=gates,
            )
        )

    def test_verifier_transfer_and_source_ack_return_loss_replay(self) -> None:
        runtime = self._mount_runtime("transfer-return-loss")
        gates = ComputerExecutionProcessGates()
        owner = _open_local_cli_sequential_response_construction_runtime_fence()
        binding = owner._bind(mounted_runtime=runtime, process_gates=gates)
        result_destination = _open_local_cli_response_construction_result_handoff()
        bootstrap_verifier = result_destination._result_retention_pair[1]
        verifier_type = type(bootstrap_verifier)
        exact_transfer = verifier_type._transfer_to_runtime_fence
        transfer_calls = 0

        def interrupted_transfer(verifier, **arguments):
            nonlocal transfer_calls
            result = exact_transfer(verifier, **arguments)
            transfer_calls += 1
            if transfer_calls == 1:
                raise KeyboardInterrupt
            return result

        with patch.object(
            verifier_type,
            "_transfer_to_runtime_fence",
            new=interrupted_transfer,
        ):
            with self.assertRaises(KeyboardInterrupt):
                result_destination._bind_runtime_fence(runtime_binding=binding)
            result_destination._bind_runtime_fence(runtime_binding=binding)
        destination_binding = result_destination._runtime_fence_destination_binding()
        self.assertEqual(transfer_calls, 2)
        self.assertIsNone(destination_binding._bootstrap_retention_verifier)
        self.assertIsNone(result_destination._result_retention_pair[1])
        self.assertIs(
            destination_binding._retention_verifier,
            destination_binding._retention_binding._verifier,
        )

        runtime = self._mount_runtime("source-ack-return-loss")
        gates = ComputerExecutionProcessGates()
        owner = _open_local_cli_sequential_response_construction_runtime_fence()
        binding = owner._bind(mounted_runtime=runtime, process_gates=gates)
        result_destination = _open_local_cli_response_construction_result_handoff()
        destination_type = type(result_destination)
        exact_ack = destination_type._acknowledge_result_retention_verifier_transfer
        ack_calls = 0

        def interrupted_ack(destination, **arguments):
            nonlocal ack_calls
            result = exact_ack(destination, **arguments)
            ack_calls += 1
            if destination is result_destination and ack_calls == 1:
                raise KeyboardInterrupt
            return result

        with patch.object(
            destination_type,
            "_acknowledge_result_retention_verifier_transfer",
            new=interrupted_ack,
        ):
            with self.assertRaises(KeyboardInterrupt):
                result_destination._bind_runtime_fence(runtime_binding=binding)
            result_destination._bind_runtime_fence(runtime_binding=binding)
        destination_binding = result_destination._runtime_fence_destination_binding()
        self.assertEqual(ack_calls, 2)
        self.assertIsNone(destination_binding._bootstrap_retention_verifier)
        self.assertIsNone(result_destination._result_retention_pair[1])

    def test_result_verifier_deposit_rejects_foreign_and_stale_inputs(self) -> None:
        runtime = self._mount_runtime("verifier-deposit")
        gates = ComputerExecutionProcessGates()
        owner = _open_local_cli_sequential_response_construction_runtime_fence()
        binding = owner._bind(mounted_runtime=runtime, process_gates=gates)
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
        destination_binding = owner._destination_binding
        self.assertIsNone(destination_binding._retention_verifier)
        with self.assertRaises((TypeError, RuntimeError)):
            destination_binding._deposit_result_retention_verifier(
                bootstrap_verifier=bootstrap_verifier,
                fence_verifier=self.fixture.destination_binding._retention_verifier,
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

    def test_foreign_or_unclaimed_evidence_is_rejected(self) -> None:
        fixture = self.fixture
        other = self._new_fixture("evidence-foreign")
        self.assertIs(fixture.settle(), True)
        self.assertIs(other.settle(), True)
        other_evidence = other.claim()
        with self.assertRaises(RuntimeError):
            fixture.require(fixture.owner._evidence)
        with self.assertRaises(RuntimeError):
            _require_local_cli_sequential_response_construction_runtime_fenced(
                other_evidence,
                expected_binding=fixture.binding,
                expected_destination_binding=fixture.destination_binding,
            )
        evidence = fixture.claim()
        fixture.require(evidence)

    def test_owner_objects_are_thread_local_noncopyable_and_redacted(self) -> None:
        fixture = self.fixture
        errors: list[BaseException] = []

        def settle_on_foreign_thread() -> None:
            try:
                fixture.settle()
            except BaseException as exception:
                errors.append(exception)

        thread = threading.Thread(target=settle_on_foreign_thread)
        thread.start()
        thread.join()
        self.assertEqual(len(errors), 1)
        self.assertIs(type(errors[0]), RuntimeError)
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
        fixture = self.fixture
        lock_held = threading.Event()
        release_lock = threading.Event()

        def hold_lock() -> None:
            with fixture.owner._lock:
                lock_held.set()
                release_lock.wait(5)

        thread = threading.Thread(target=hold_lock, daemon=True)
        thread.start()
        self.assertTrue(lock_held.wait(2))
        read_fd, write_fd = os.pipe()
        child = os.fork()
        if child == 0:
            os.close(read_fd)
            try:
                fixture.settle()
            except RuntimeError:
                os.write(write_fd, b"rejected")
            except BaseException:
                os.write(write_fd, b"wrong")
            else:
                os.write(write_fd, b"accepted")
            os.close(write_fd)
            os._exit(0)
        os.close(write_fd)
        try:
            _, status = os.waitpid(child, 0)
            outcome = os.read(read_fd, 16)
        finally:
            os.close(read_fd)
            release_lock.set()
            thread.join(2)
        self.assertEqual(status, 0)
        self.assertEqual(outcome, b"rejected")

    def test_contract_excludes_database_output_and_lower_private_repair(self) -> None:
        forbidden = {"event_connection", "database", "db", "output", "stdout", "stderr"}
        self.assertTrue(
            forbidden.isdisjoint(inspect.signature(self.fixture.owner._settle).parameters)
        )
        self.assertTrue(
            forbidden.isdisjoint(inspect.signature(self.fixture.owner._bind).parameters)
        )
        source = inspect.getsource(fence_module)
        self.assertNotIn("object.__getattribute__", source)
        self.assertNotIn("_repair_interrupted_runtime_registry", source)
        self.assertNotIn("_exact_runtime_stopped", source)

    def _new_fixture(self, name: str, *, cleanup: bool = True) -> _Fixture:
        runtime = self._mount_runtime(name, cleanup=cleanup)
        gates = ComputerExecutionProcessGates()
        owner = _open_local_cli_sequential_response_construction_runtime_fence()
        binding = owner._bind(mounted_runtime=runtime, process_gates=gates)
        result_destination = _open_local_cli_response_construction_result_handoff()
        result_destination._bind_runtime_fence(runtime_binding=binding)
        destination_binding = result_destination._runtime_fence_destination_binding()
        scope = _require_local_cli_sequential_response_construction_runtime_scope(
            binding,
            destination_binding=destination_binding,
            mounted_runtime=runtime,
            process_gates=gates,
        )
        return _Fixture(
            runtime=runtime,
            gates=gates,
            owner=owner,
            binding=binding,
            destination_binding=destination_binding,
            result_destination=result_destination,
            scope=scope,
        )

    def _mount_runtime(self, name: str, *, cleanup: bool = True) -> MountedPluginRuntime:
        app_home = (self.root / PRIVATE_PATH_CANARY / name).resolve()
        app_home.mkdir(parents=True, exist_ok=True)
        runtime = mount_plugin_runtime(
            home=app_home,
            loading_result=PluginRuntimeLoadingResult.empty(),
            source_roots=(),
        )
        if cleanup:
            self.addCleanup(self._stop_runtime, runtime)
        return runtime

    @staticmethod
    def _stop_runtime(runtime: MountedPluginRuntime) -> None:
        with suppress(BaseException):
            asyncio.run(runtime.stop())

    @staticmethod
    def _registry_accepting(binding) -> bool:
        registry = binding._runtime_stop_binding._operation_scope_registry
        with registry._lock:
            return registry._accepting

    @staticmethod
    def _registry_scope_count(binding) -> int:
        registry = binding._runtime_stop_binding._operation_scope_registry
        with registry._lock:
            return len(registry._scopes)


class _Fixture:
    def __init__(
        self,
        *,
        runtime,
        gates,
        owner,
        binding,
        destination_binding,
        result_destination,
        scope,
    ) -> None:
        self.runtime = runtime
        self.gates = gates
        self.owner = owner
        self.binding = binding
        self.destination_binding = destination_binding
        self.result_destination = result_destination
        self.scope = scope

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
