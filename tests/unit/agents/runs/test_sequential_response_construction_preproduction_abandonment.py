from __future__ import annotations

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.construction.local_cli.runtime import (
    prelaunch_abandonment as abandonment,
)
from branespace.app.services.agents.runs.sequential.construction.local_cli.runtime.prelaunch_abandonment import (
    _abandon_local_cli_sequential_response_construction_preproduction,
)
from branespace.app.services.agents.runs.sequential.construction.production.execution import (
    _open_local_cli_sequential_response_construction_production_execution_owner,
)
from tests.unit.agents.runs._response_construction_fence import (
    FirstReturnLoss,
    RuntimeFence,
    assert_foreign_thread_rejected,
    assert_fork_rejected,
)


class LocalCliSequentialResponseConstructionPreproductionAbandonmentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()

    def test_result_journal_commit_before_state_and_owner_publication_replays(self) -> None:
        fixture = self._new_fixture()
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
        result_loss = FirstReturnLoss()

        def interrupted_result_ack(*arguments, **keywords):
            result_loss.after(exact_result_ack(*arguments, **keywords))

        with patch.object(
            abandonment,
            "_acknowledge_result_destination_abandonment",
            interrupted_result_ack,
        ):
            with self.assertRaises(KeyboardInterrupt):
                result_fixture.ack(evidence)
            result_fixture.ack(evidence)
        self.assertEqual(result_loss.completed, 2)
        self.assertTrue(result_fixture.owner._acknowledged)

        owner_fixture = self._new_fixture("owner-scrub")
        self.assertTrue(owner_fixture.abandon())
        evidence = owner_fixture.claim()
        exact_owner_scrub = abandonment._scrub_owner_locked
        scrub_loss = FirstReturnLoss()

        def interrupted_owner_scrub(owner):
            scrub_loss.after(exact_owner_scrub(owner))

        with patch.object(abandonment, "_scrub_owner_locked", interrupted_owner_scrub):
            with self.assertRaises(KeyboardInterrupt):
                owner_fixture.ack(evidence)
            owner_fixture.ack(evidence)
        self.assertEqual(scrub_loss.completed, 2)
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

    def test_pending_and_acknowledged_abandon_replay_reject_foreign_lower_inputs(
        self,
    ) -> None:
        fixture = self._new_fixture()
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
        fixture = self._new_fixture()
        assert_foreign_thread_rejected(self, fixture.abandon, timeout=2)
        self.assertTrue(fixture.scope.active)
        self.assertIsNone(fixture.owner._shutdown_result)

        self.assertTrue(fixture.abandon())
        assert_foreign_thread_rejected(self, fixture.abandon, timeout=2)
        assert_foreign_thread_rejected(self, fixture.claim, timeout=2)
        evidence = fixture.claim()
        assert_foreign_thread_rejected(self, lambda: fixture.ack(evidence), timeout=2)
        fixture.ack(evidence)

    @unittest.skipUnless(hasattr(os, "fork"), "fork is required")
    def test_forked_child_rejects_before_inherited_owner_lock(self) -> None:
        fixture = self._new_fixture()
        assert_fork_rejected(self, fixture.owner._lock, fixture.abandon)

    def _new_fixture(self, name: str = "default") -> _Fixture:
        return _Fixture(self, self.root / name)


class _Fixture(RuntimeFence):
    def __init__(self, test: unittest.TestCase, home: Path) -> None:
        super().__init__(test, home)
        self.production_owner = (
            _open_local_cli_sequential_response_construction_production_execution_owner()
        )
        self.result_destination = self.production_owner._preproduction_result_destination()
        self.production_owner._bind_local_cli_runtime_fence(binding=self.binding)
        self.bind_scope(self.production_owner._runtime_fence_destination_binding())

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
