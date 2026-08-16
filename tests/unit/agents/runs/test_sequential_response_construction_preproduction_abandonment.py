from __future__ import annotations

import asyncio
import copy
import os
import pickle
import threading
import unittest
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from branespace.app.services.agent_runs.sequential import (
    response_construction_local_cli_preproduction_abandonment as abandonment,
)
from branespace.app.services.agent_runs.sequential import (
    response_construction_local_cli_runtime_fence as fence_module,
)
from branespace.app.services.agent_runs.sequential.response_construction_local_cli_preproduction_abandonment import (
    _abandon_local_cli_sequential_response_construction_preproduction,
)
from branespace.app.services.agent_runs.sequential.response_construction_local_cli_runtime_fence import (
    _open_local_cli_sequential_response_construction_runtime_fence,
    _require_local_cli_sequential_response_construction_runtime_scope,
)
from branespace.app.services.agent_runs.sequential.response_construction_production_execution import (
    _open_local_cli_sequential_response_construction_production_execution_owner,
)
from branespace.app.services.computer_executions.process_gate_primitives import (
    ComputerExecutionProcessGateShutdownResult,
    ComputerExecutionProcessGateShutdownState,
)
from branespace.app.services.computer_executions.process_gates import (
    ComputerExecutionProcessGates,
)
from branespace.app.services.plugin_runtime.mount import (
    MountedPluginRuntime,
    mount_plugin_runtime,
)
from branespace.app.services.plugin_runtime.queries import PluginRuntimeLoadingResult


class LocalCliSequentialResponseConstructionPreproductionAbandonmentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.fixture = self._new_fixture("default")

    def test_success_claim_and_ack_scrub_without_result_publication(self) -> None:
        fixture = self.fixture
        self.assertIs(
            fixture.production_owner._preproduction_result_destination(),
            fixture.result_destination,
        )
        self.assertTrue(fixture.abandon())
        self.assertFalse(fixture.scope.active)
        self.assertEqual(fixture.result_destination._state, "abandonment_pending")
        self.assertIsNone(fixture.result_destination._result_publication)
        self.assertIsNone(fixture.result_destination._result_retained_receipt)

        evidence = fixture.claim()
        self.assertIs(fixture.claim(), evidence)
        self.assertIn("preproduction abandonment evidence", repr(evidence))
        for operation in (
            lambda: copy.copy(evidence),
            lambda: copy.deepcopy(evidence),
            lambda: pickle.dumps(evidence),
        ):
            with self.assertRaises(TypeError):
                operation()

        fixture.ack(evidence)
        fixture.ack(evidence)

        destination = fixture.result_destination
        self.assertTrue(fixture.owner._acknowledged)
        self.assertEqual(destination._state, "abandoned")
        self.assertIsNone(destination._source)
        self.assertIsNone(destination._result_publication)
        self.assertIsNone(destination._result_retained_receipt)
        self.assertIsNone(destination._result_retention_pair)
        self.assertIsNone(destination._runtime_fence_material)
        self.assertIsNone(fixture.owner._binding)
        self.assertIsNone(fixture.owner._destination_binding)
        self.assertIsNone(fixture.owner._evidence)
        self.assertIsNone(evidence._owner_seal)
        self.assertIs(
            fixture.production_owner._preproduction_result_destination(),
            fixture.result_destination,
        )

    def test_abandon_claim_and_ack_return_loss_replay_exact_evidence(self) -> None:
        fixture = self.fixture
        exact_abandon = (
            abandonment._abandon_local_cli_sequential_response_construction_preproduction
        )
        abandon_calls = 0

        def interrupted_abandon(*arguments, **keywords):
            nonlocal abandon_calls
            result = exact_abandon(*arguments, **keywords)
            abandon_calls += 1
            if abandon_calls == 1:
                raise KeyboardInterrupt
            return result

        with patch.object(
            abandonment,
            "_abandon_local_cli_sequential_response_construction_preproduction",
            interrupted_abandon,
        ):
            with self.assertRaises(KeyboardInterrupt):
                fixture.abandon(module=abandonment)
            self.assertTrue(fixture.abandon(module=abandonment))
        self.assertEqual(abandon_calls, 2)

        exact_claim = (
            abandonment._claim_local_cli_sequential_response_construction_preproduction_abandonment
        )
        claimed = None

        def interrupted_claim(*arguments, **keywords):
            nonlocal claimed
            claimed = exact_claim(*arguments, **keywords)
            raise KeyboardInterrupt

        with (
            patch.object(
                abandonment,
                "_claim_local_cli_sequential_response_construction_preproduction_abandonment",
                interrupted_claim,
            ),
            self.assertRaises(KeyboardInterrupt),
        ):
            fixture.claim(module=abandonment)
        evidence = fixture.claim()
        self.assertIs(evidence, claimed)

        exact_retention_ack = abandonment._acknowledge_retention_abandonment
        ack_calls = 0

        def interrupted_retention_ack(**keywords):
            nonlocal ack_calls
            exact_retention_ack(**keywords)
            ack_calls += 1
            if ack_calls == 1:
                raise KeyboardInterrupt

        with patch.object(
            abandonment,
            "_acknowledge_retention_abandonment",
            interrupted_retention_ack,
        ):
            with self.assertRaises(KeyboardInterrupt):
                fixture.ack(evidence)
            fixture.ack(evidence)
        self.assertEqual(ack_calls, 2)
        self.assertTrue(fixture.owner._acknowledged)
        self.assertEqual(fixture.result_destination._state, "abandoned")

    def test_result_journal_commit_before_state_and_owner_publication_replays(self) -> None:
        fixture = self.fixture
        retained_journal = None

        def interrupted_deposit(
            result_destination,
            *,
            binding,
            destination_binding,
            journal,
        ):
            nonlocal retained_journal
            result_destination._require_thread()
            with result_destination._lock:
                result_destination._require_thread()
                abandonment._require_pristine_result_locked(
                    result_destination,
                    binding=binding,
                    destination_binding=destination_binding,
                )
                result_destination._result_transfer_seal = journal
                retained_journal = journal
            raise KeyboardInterrupt

        with (
            patch.object(
                abandonment,
                "_deposit_result_abandonment_journal",
                interrupted_deposit,
            ),
            self.assertRaises(KeyboardInterrupt),
        ):
            fixture.abandon()
        self.assertEqual(fixture.result_destination._state, "new")
        self.assertIs(fixture.result_destination._result_transfer_seal, retained_journal)
        self.assertIsNone(fixture.owner._ack_record)

        self.assertTrue(fixture.abandon())
        self.assertIs(fixture.owner._ack_record, retained_journal)
        self.assertEqual(fixture.result_destination._state, "abandonment_pending")
        evidence = fixture.claim()
        fixture.ack(evidence)
        self.assertTrue(fixture.owner._acknowledged)

    def test_terminal_ack_replays_after_result_and_owner_scrub_interruptions(self) -> None:
        result_fixture = self._new_fixture("result-scrub")
        self.assertTrue(result_fixture.abandon())
        evidence = result_fixture.claim()
        exact_result_ack = abandonment._acknowledge_result_destination_abandonment
        result_calls = 0

        def interrupted_result_ack(*arguments, **keywords):
            nonlocal result_calls
            exact_result_ack(*arguments, **keywords)
            result_calls += 1
            if result_calls == 1:
                raise KeyboardInterrupt

        with patch.object(
            abandonment,
            "_acknowledge_result_destination_abandonment",
            interrupted_result_ack,
        ):
            with self.assertRaises(KeyboardInterrupt):
                result_fixture.ack(evidence)
            result_fixture.ack(evidence)
        self.assertEqual(result_calls, 2)
        self.assertTrue(result_fixture.owner._acknowledged)

        owner_fixture = self._new_fixture("owner-scrub")
        self.assertTrue(owner_fixture.abandon())
        evidence = owner_fixture.claim()
        exact_owner_scrub = abandonment._scrub_owner_locked
        owner_calls = 0

        def interrupted_owner_scrub(owner):
            nonlocal owner_calls
            exact_owner_scrub(owner)
            owner_calls += 1
            if owner_calls == 1:
                raise KeyboardInterrupt

        with patch.object(abandonment, "_scrub_owner_locked", interrupted_owner_scrub):
            with self.assertRaises(KeyboardInterrupt):
                owner_fixture.ack(evidence)
            owner_fixture.ack(evidence)
        self.assertEqual(owner_calls, 2)
        self.assertTrue(owner_fixture.owner._acknowledged)
        self.assertIsNone(owner_fixture.owner._binding)

    def test_terminal_ack_resumes_each_committed_partial_scrub(self) -> None:
        retention_fixture = self._new_fixture("retention-partial")
        self.assertTrue(retention_fixture.abandon())
        evidence = retention_fixture.claim()
        material = retention_fixture.owner._ack_record[5]
        publisher, verifier, retention_binding, state, _bootstrap = material
        arguments = (
            abandonment._ABANDONMENT_KIND,
            evidence,
            publisher,
            verifier,
            retention_binding,
            retention_fixture.destination_binding,
            retention_fixture.result_destination,
        )
        with state._lock:
            state._ack_record = arguments
            state._state = "abandoned"
            object.__setattr__(publisher, "_state", None)
        retention_fixture.ack(evidence)
        self.assertEqual(state._state, "abandoned")
        self.assertIsNone(state._result_destination)

        result_fixture = self._new_fixture("result-partial")
        self.assertTrue(result_fixture.abandon())
        evidence = result_fixture.claim()
        material = result_fixture.owner._ack_record[5]
        abandonment._acknowledge_retention_abandonment(
            material=material,
            evidence=evidence,
            destination_binding=result_fixture.destination_binding,
            result_destination=result_fixture.result_destination,
        )
        with result_fixture.result_destination._lock:
            result_fixture.result_destination._result_transfer_seal = evidence._seal
            result_fixture.result_destination._state = "abandoned"
        result_fixture.ack(evidence)
        self.assertIsNone(result_fixture.result_destination._result_retention_pair)
        self.assertIsNone(result_fixture.result_destination._runtime_fence_material)

        owner_fixture = self._new_fixture("owner-partial")
        self.assertTrue(owner_fixture.abandon())
        evidence = owner_fixture.claim()
        material = owner_fixture.owner._ack_record[5]
        abandonment._acknowledge_retention_abandonment(
            material=material,
            evidence=evidence,
            destination_binding=owner_fixture.destination_binding,
            result_destination=owner_fixture.result_destination,
        )
        abandonment._acknowledge_result_destination_abandonment(
            owner_fixture.result_destination,
            binding=owner_fixture.binding,
            destination_binding=owner_fixture.destination_binding,
            material=material,
            evidence=evidence,
        )
        with owner_fixture.owner._lock:
            owner_fixture.owner._ack_record = (
                *owner_fixture.owner._ack_record[:5],
                None,
            )
            owner_fixture.owner._acknowledged = True
            object.__setattr__(owner_fixture.binding, "_owner", None)
        owner_fixture.ack(evidence)
        self.assertIsNone(owner_fixture.owner._binding)
        self.assertIsNone(owner_fixture.owner._evidence)

    def test_foreign_destination_and_nonpristine_destination_reject_before_effects(self) -> None:
        fixture = self.fixture
        foreign = self._new_fixture("foreign")
        with self.assertRaises(RuntimeError):
            _abandon_local_cli_sequential_response_construction_preproduction(
                fixture.owner,
                binding=fixture.binding,
                destination_binding=fixture.destination_binding,
                result_destination=foreign.result_destination,
                mounted_runtime=fixture.runtime,
                runtime_scope=fixture.scope,
                process_gates=fixture.gates,
            )
        self.assertTrue(fixture.scope.active)
        self.assertTrue(foreign.scope.active)

        state = fixture.result_destination._result_retention_pair[0]._state
        foreign_state = foreign.result_destination._result_retention_pair[0]._state
        transfer = state._verifier_transfer_record
        foreign_bootstrap = foreign_state._verifier_transfer_record[0]
        state._verifier_transfer_record = (foreign_bootstrap, *transfer[1:])
        try:
            with self.assertRaises(RuntimeError):
                fixture.abandon()
            self.assertTrue(fixture.scope.active)
            self.assertTrue(foreign.scope.active)
            self.assertIsNone(fixture.owner._shutdown_result)
            self.assertIs(foreign_bootstrap._state, foreign_state)
        finally:
            state._verifier_transfer_record = transfer

        fixture.result_destination._source = object()
        with self.assertRaises(RuntimeError):
            fixture.abandon()
        self.assertTrue(fixture.scope.active)
        self.assertIsNone(fixture.owner._shutdown_result)

    def test_premature_claim_and_incomplete_or_active_scope_retain_custody(self) -> None:
        fixture = self.fixture
        with self.assertRaises(RuntimeError):
            fixture.claim()
        with self.assertRaises(TypeError):
            fixture.ack(object())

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
            self.assertFalse(fixture.abandon())
        self.assertTrue(fixture.scope.active)
        self.assertIsNone(fixture.owner._ack_record)

        active_scope_fixture = self._new_fixture("active-scope")
        with patch.object(fence_module, "_revoke_scope", return_value=False):
            self.assertFalse(active_scope_fixture.abandon())
        self.assertTrue(active_scope_fixture.scope.active)
        self.assertIsNone(active_scope_fixture.owner._ack_record)

    def test_pending_and_acknowledged_abandon_replay_reject_foreign_lower_inputs(
        self,
    ) -> None:
        fixture = self.fixture
        foreign = self._new_fixture("foreign-replay-inputs")
        self.assertTrue(fixture.abandon())

        for acknowledged in (False, True):
            with self.assertRaises(RuntimeError):
                _abandon_local_cli_sequential_response_construction_preproduction(
                    fixture.owner,
                    binding=fixture.binding,
                    destination_binding=fixture.destination_binding,
                    result_destination=fixture.result_destination,
                    mounted_runtime=foreign.runtime,
                    runtime_scope=foreign.scope,
                    process_gates=foreign.gates,
                )
            self.assertTrue(foreign.scope.active)
            if not acknowledged:
                evidence = fixture.claim()
                fixture.ack(evidence)

        with self.assertRaises(RuntimeError):
            fixture.abandon()

    def test_wrong_thread_rejects_without_settlement(self) -> None:
        fixture = self.fixture
        errors: list[BaseException] = []

        def foreign_thread() -> None:
            try:
                fixture.abandon()
            except BaseException as exception:
                errors.append(exception)

        thread = threading.Thread(target=foreign_thread)
        thread.start()
        thread.join(2)
        self.assertEqual(len(errors), 1)
        self.assertIs(type(errors[0]), RuntimeError)
        self.assertTrue(fixture.scope.active)
        self.assertIsNone(fixture.owner._shutdown_result)

        self.assertTrue(fixture.abandon())
        errors.clear()
        thread = threading.Thread(target=foreign_thread)
        thread.start()
        thread.join(2)
        self.assertEqual(len(errors), 1)
        self.assertIs(type(errors[0]), RuntimeError)

        def foreign_claim() -> None:
            try:
                fixture.claim()
            except BaseException as exception:
                errors.append(exception)

        errors.clear()
        thread = threading.Thread(target=foreign_claim)
        thread.start()
        thread.join(2)
        self.assertEqual(len(errors), 1)
        self.assertIs(type(errors[0]), RuntimeError)

        evidence = fixture.claim()

        def foreign_ack() -> None:
            try:
                fixture.ack(evidence)
            except BaseException as exception:
                errors.append(exception)

        errors.clear()
        thread = threading.Thread(target=foreign_ack)
        thread.start()
        thread.join(2)
        self.assertEqual(len(errors), 1)
        self.assertIs(type(errors[0]), RuntimeError)
        fixture.ack(evidence)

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
                fixture.abandon()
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

    def _new_fixture(self, name: str) -> _Fixture:
        app_home = (self.root / name).resolve()
        app_home.mkdir(parents=True, exist_ok=True)
        runtime = mount_plugin_runtime(
            home=app_home,
            loading_result=PluginRuntimeLoadingResult.empty(),
            source_roots=(),
        )
        self.addCleanup(self._stop_runtime, runtime)
        gates = ComputerExecutionProcessGates()
        owner = _open_local_cli_sequential_response_construction_runtime_fence()
        binding = owner._bind(mounted_runtime=runtime, process_gates=gates)
        production_owner = (
            _open_local_cli_sequential_response_construction_production_execution_owner()
        )
        destination = production_owner._preproduction_result_destination()
        production_owner._bind_local_cli_runtime_fence(binding=binding)
        destination_binding = production_owner._runtime_fence_destination_binding()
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
            result_destination=destination,
            production_owner=production_owner,
            scope=scope,
        )

    @staticmethod
    def _stop_runtime(runtime: MountedPluginRuntime) -> None:
        with suppress(BaseException):
            asyncio.run(runtime.stop())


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
        production_owner,
        scope,
    ) -> None:
        self.runtime = runtime
        self.gates = gates
        self.owner = owner
        self.binding = binding
        self.destination_binding = destination_binding
        self.result_destination = result_destination
        self.production_owner = production_owner
        self.scope = scope

    def abandon(self, *, module=abandonment) -> bool:
        return module._abandon_local_cli_sequential_response_construction_preproduction(
            self.owner,
            binding=self.binding,
            destination_binding=self.destination_binding,
            result_destination=self.result_destination,
            mounted_runtime=self.runtime,
            runtime_scope=self.scope,
            process_gates=self.gates,
        )

    def claim(self, *, module=abandonment):
        return module._claim_local_cli_sequential_response_construction_preproduction_abandonment(
            self.owner,
            binding=self.binding,
            destination_binding=self.destination_binding,
            result_destination=self.result_destination,
        )

    def ack(self, evidence, *, module=abandonment) -> None:
        module._acknowledge_local_cli_sequential_response_construction_preproduction_abandonment(
            self.owner,
            binding=self.binding,
            destination_binding=self.destination_binding,
            result_destination=self.result_destination,
            evidence=evidence,
        )


if __name__ == "__main__":
    unittest.main()
