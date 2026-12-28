from __future__ import annotations

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import copy, deepcopy
from pathlib import Path
from pickle import dumps
from threading import Event
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.construction.initial.challenge import (
    _open_approved_sequential_response_construction_initial_challenge,
)
from branespace.app.services.agents.runs.sequential.construction.initial.challenge_persistence import (
    SequentialRunResponseConstructionChallengeConsumptionReceipt,
)
from branespace.app.services.agents.runs.sequential.construction.initial.memory_owner import (
    SequentialResponseConstructionBoundMemoryRunCustody,
)
from branespace.app.services.agents.runs.sequential.construction.session import (
    cleanup as cleanup_service,
)
from branespace.app.services.agents.runs.sequential.construction.session import (
    initialization as session_service,
)
from branespace.app.services.agents.runs.sequential.construction.session.cleanup import (
    SequentialResponseConstructionSessionInitializationHandoff,
    SequentialRunResponseConstructionSessionCleanupCustody,
    _settle_sequential_response_construction_session_cleanup,
)
from branespace.app.services.agents.runs.sequential.construction.session.initialization import (
    _initialize_approved_sequential_response_construction_agent_session as _initialize_approved_session,
)
from branespace.app.services.agents.runs.sequential.preparation.session.consumption_authority import (
    _memory_consumption_authority_facts,
    _memory_consumption_authority_is_current_in_current_transaction,
)
from branespace.app.services.agents.runs.sequential.preparation.session.contracts import (
    _delegation_scope_seed_for_response_construction_consumed_challenge,
)
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationSession,
)
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState,
)
from tests.integration.agents.runs.response_construction.preparation.test_challenge_store import (
    _v1_challenge,
)
from tests.integration.agents.runs.response_construction.preparation.test_initial_challenge import (
    _arranged,
    _Arrangement,
    _lifecycle_counts,
    _present,
    _read_challenge,
    _Terminal,
)
from tests.integration.agents.runs.response_construction.preparation.test_memory_owner import (
    _approve as _approve_bound,
)
from tests.integration.agents.runs.response_construction.preparation.test_memory_owner import (
    _arranged_bound,
)
from tests.integration.agents.runs.response_construction.preparation.test_preparation import (
    _arranged_bound_response_construction,
)
from tests.support.substrate.home import sqlite_storage_provider


class SequentialResponseConstructionSessionInitializationTests(unittest.TestCase):
    def test_bound_memory_owner_is_retained_through_token_free_live_transfer(self) -> None:
        with _arranged_bound_response_construction() as arranged:
            retained_memory = arranged.approved._memory_owner
            before = _lifecycle_counts(arranged.fixture.app_home)
            initialized, handoff = _initialize(arranged.approved)

            self.assertEqual(initialized.state, "initialized")
            live = handoff.claim_initialized()
            try:
                handoff.acknowledge_initialized(live)
                self.assertIs(
                    type(live._memory),
                    SequentialResponseConstructionBoundMemoryRunCustody,
                )
                self.assertFalse(hasattr(live._memory, "consumed_claim"))
                self.assertFalse(hasattr(live._memory, "prepare_result"))
                self.assertEqual(retained_memory._state, "transferred")
                self.assertIsNone(retained_memory._prepare_result)
                self.assertEqual(
                    _lifecycle_counts(arranged.fixture.app_home),
                    tuple(value + 1 for value in before),
                )
            finally:
                self.assertTrue(
                    _settle_sequential_response_construction_session_cleanup(
                        live._session_tail_cleanup_backstop
                    )
                )

    def test_lost_consume_cas_rolls_back_every_lifecycle_write(self) -> None:
        with _approved_arrangement() as (arranged, approved):
            expected = approved._challenge
            before = _lifecycle_counts(arranged.base.app_home)
            receipt = SequentialRunResponseConstructionChallengeConsumptionReceipt(
                challenge=expected,
                applied=False,
            )

            with (
                _postapproval_clock(arranged),
                patch.object(session_service, "_consume_v2_challenge", return_value=receipt),
            ):
                initialized, handoff = _initialize(approved)

            durable = _read_challenge(arranged, expected)
            self.assertEqual(initialized.state, "unavailable")
            self.assertEqual(durable, expected)
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), before)
            self.assertTrue(handoff.settle_pre_lifecycle_abandon())

    def test_live_transition_return_interrupt_retains_handoff_custody_until_abandon(self) -> None:
        with _approved_arrangement() as (arranged, approved):
            exact_deposit = cleanup_service._deposit_live_computer_challenge_transition_from_source
            captured = []

            def deposit_then_interrupt(*args: object, **values: object) -> bool:
                deposited = exact_deposit(*args, **values)
                captured.append(values["transition"])
                if deposited:
                    raise KeyboardInterrupt
                return deposited

            with patch.object(
                cleanup_service,
                "_deposit_live_computer_challenge_transition_from_source",
                side_effect=deposit_then_interrupt,
            ):
                initialized, handoff = _initialize(approved)

            self.assertEqual(initialized.state, "unavailable")
            self.assertEqual(len(captured), 1)
            self.assertFalse(captured[0]._released)
            self.assertIs(handoff._transition, captured[0])
            self.assertTrue(handoff.settle_pre_lifecycle_abandon())
            self.assertTrue(captured[0]._released)
            self.assertIsNone(handoff._transition)

    def test_live_owner_transition_blocks_a_competing_revoke_through_readback(self) -> None:
        with _approved_arrangement() as (arranged, approved):
            expected = approved._challenge
            started = Event()
            finished = Event()
            futures = []
            consume = session_service._consume_v2_challenge
            strict_readback = session_service._strict_v2_challenge_readback

            def competing_revoke() -> None:
                started.set()
                cleanup_service.revoke_live_computer_challenge_owner(
                    app_home=arranged.base.app_home,
                    authority_scope=expected.payload["authority_scope"],
                    physical_resource_lock_id=expected.payload["physical_resource_lock_id"],
                    challenge_id=expected.challenge_id,
                    profile="sequential",
                )
                finished.set()

            def consume_while_contended(**values: object):
                futures.append(executor.submit(competing_revoke))
                self.assertTrue(started.wait(timeout=1))
                self.assertFalse(finished.wait(timeout=0.05))
                return consume(**values)

            def readback_while_contended(**values: object):
                self.assertFalse(finished.is_set())
                return strict_readback(**values)

            with (
                ThreadPoolExecutor(max_workers=1) as executor,
                _postapproval_clock(arranged),
                patch.object(
                    session_service,
                    "_consume_v2_challenge",
                    side_effect=consume_while_contended,
                ),
                patch.object(
                    session_service,
                    "_strict_v2_challenge_readback",
                    side_effect=readback_while_contended,
                ),
            ):
                initialized, handoff = _initialize(approved)
                self.assertEqual(initialized.state, "initialized")
                live = handoff.claim_initialized()
                handoff.acknowledge_initialized(live)
                live._session_tail_cleanup_backstop._complete_initialized_handoff()

            self.assertEqual(len(futures), 1)
            futures[0].result(timeout=1)
            self.assertTrue(finished.is_set())
            live._revoke_after_execution()

    def test_failure_after_deposit_publishes_retryable_cleanup(self) -> None:
        with _approved_arrangement() as (arranged, approved):
            expected = approved._challenge
            before = _lifecycle_counts(arranged.base.app_home)
            handoff = SequentialResponseConstructionSessionInitializationHandoff()

            with (
                _postapproval_clock(arranged),
                _interrupt_handoff("_publish_initialized"),
            ):
                initialized = _initialize_approved_session(approved=approved, handoff=handoff)

            durable = _read_challenge(arranged, expected)
            self.assertEqual(initialized.state, "cleanup_required")
            custody = handoff.claim_cleanup_required()
            self.assertIs(
                type(custody),
                SequentialRunResponseConstructionSessionCleanupCustody,
            )
            self.assertIs(handoff.claim_cleanup_required(), custody)
            handoff.acknowledge_cleanup_required(custody)
            self.assertIs(durable.state, SequentialRunSupervisedChallengeState.CONSUMED)
            self.assertEqual(
                _lifecycle_counts(arranged.base.app_home),
                tuple(value + 1 for value in before),
            )
            computer = custody._live._launch.computer
            revoke = type(computer)._revoke_initial_challenge_preparation
            attempts = 0

            def fail_once(owner: object) -> None:
                nonlocal attempts
                attempts += 1
                if attempts == 1:
                    raise RuntimeError("first cleanup attempt failed")
                revoke(owner)

            def fail_first_quarantine(catalog: object, prepared: object) -> None:
                del catalog, prepared
                raise RuntimeError("first quarantine attempt failed")

            with (
                patch.object(
                    type(computer),
                    "_revoke_initial_challenge_preparation",
                    new=fail_once,
                ),
                patch.object(
                    type(computer._catalog),
                    "retain_process_local_quarantine",
                    new=fail_first_quarantine,
                ),
            ):
                self.assertFalse(_settle_sequential_response_construction_session_cleanup(custody))
            with patch.object(
                type(computer),
                "_revoke_initial_challenge_preparation",
                new=fail_once,
            ):
                self.assertTrue(_settle_sequential_response_construction_session_cleanup(custody))
            self.assertEqual(arranged.currentness._state, "revoked")
            self.assertTrue(_settle_sequential_response_construction_session_cleanup(custody))
            projected = handoff.claim_cleanup_terminal_projection()
            self.assertIs(handoff.claim_cleanup_terminal_projection(), projected)
            self.assertTrue(projected.lifecycle_present)
            self.assertEqual(projected.state.value, "outcome_unknown")
            self.assertEqual(projected.challenge_id, durable.challenge_id)
            self.assertEqual(projected.job_id, durable.payload["job_id"])
            self.assertEqual(projected.run_id, durable.payload["run_id"])
            self.assertEqual(projected.delegation_id, durable.payload["delegation_id"])
            self.assertFalse(projected.resource_quarantined)
            self.assertEqual(projected.observation_lane_state.value, "disabled")
            handoff.acknowledge_cleanup_terminal_projection(projected)
            handoff.acknowledge_cleanup_terminal_projection(projected)

    def test_commit_exit_interrupt_recovers_pre_live_cleanup_and_terminal_projection(
        self,
    ) -> None:
        with _approved_arrangement() as (arranged, approved):
            expected = approved._challenge
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
            mark = (
                SequentialResponseConstructionSessionInitializationHandoff._mark_lifecycle_committed
            )
            attempts = 0

            def interrupt_once(owner: object) -> None:
                nonlocal attempts
                attempts += 1
                if attempts == 1:
                    raise KeyboardInterrupt
                mark(owner)

            with (
                _postapproval_clock(arranged),
                patch.object(
                    SequentialResponseConstructionSessionInitializationHandoff,
                    "_mark_lifecycle_committed",
                    new=interrupt_once,
                ),
            ):
                result = _initialize_approved_session(approved=approved, handoff=handoff)

            durable = _read_challenge(arranged, expected)
            self.assertEqual(result.state, "cleanup_required")
            self.assertIs(durable.state, SequentialRunSupervisedChallengeState.CONSUMED)
            cleanup = handoff.claim_cleanup_required()
            handoff.acknowledge_cleanup_required(cleanup)
            self.assertTrue(_settle_sequential_response_construction_session_cleanup(cleanup))
            projected = handoff.claim_cleanup_terminal_projection()
            self.assertTrue(projected.lifecycle_present)
            self.assertEqual(projected.challenge_id, durable.challenge_id)
            self.assertEqual(projected.invocation_id, durable.payload["invocation_id"])
            self.assertEqual(projected.job_id, durable.payload["job_id"])
            self.assertEqual(projected.run_id, durable.payload["run_id"])
            self.assertEqual(projected.delegation_id, durable.payload["delegation_id"])
            self.assertEqual(projected.observation_lane_state.value, "disabled")
            with self.assertRaisesRegex(RuntimeError, "terminal projection is unavailable"):
                handoff.acknowledge_cleanup_terminal_projection(object())
            handoff.acknowledge_cleanup_terminal_projection(projected)
            handoff.acknowledge_cleanup_terminal_projection(projected)

    def test_cleanup_custody_is_redacted_local_and_creator_thread_affine(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            with (
                _postapproval_clock(arranged),
                patch.object(
                    SequentialResponseConstructionSessionInitializationHandoff,
                    "_publish_initialized",
                    side_effect=RuntimeError("publish failed"),
                ),
            ):
                initialized, handoff = _initialize(_approved(arranged))

            self.assertEqual(initialized.state, "cleanup_required")
            custody = handoff.claim_cleanup_required()
            try:
                handoff.acknowledge_cleanup_required(custody)
                self.assertEqual(
                    repr(custody), "<selected v2 session cleanup custody token=redacted>"
                )
                self.assertFalse(hasattr(custody, "__dict__"))
                for operation in (copy, deepcopy, dumps):
                    with self.assertRaises(TypeError):
                        operation(custody)
                with ThreadPoolExecutor(max_workers=1) as executor:
                    future = executor.submit(
                        _settle_sequential_response_construction_session_cleanup,
                        custody,
                    )
                    with self.assertRaisesRegex(RuntimeError, "cleanup custody is unavailable"):
                        future.result()
            finally:
                self.assertTrue(_settle_sequential_response_construction_session_cleanup(custody))

    def test_cross_family_inputs_never_enter_the_v2_transaction(self) -> None:
        result, _handoff = _initialize(object())
        self.assertEqual(result.state, "unavailable")
        with self.assertRaises(ValueError):
            _delegation_scope_seed_for_response_construction_consumed_challenge(
                challenge=_v1_challenge(),  # type: ignore[arg-type]
                binding=object(),  # type: ignore[arg-type]
                consumed_at="2026-08-15T12:00:00Z",
                lifetime_seconds=300,
            )

    def test_bound_memory_postclaim_facts_are_checked_under_the_write_lock(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_bound(Path(temporary)) as arranged,
        ):
            approved = _approve_bound(arranged)
            arranged.owner.claim_for_consumption(
                challenge=approved,
                prepare_result=arranged.prepare_result,
                binding=arranged.binding,
                authority_scope=arranged.authority_scope,
            )
            recall, observe = arranged.owner._exact_plans_for_consumption_fence(
                prepare_result=arranged.prepare_result,
                binding=arranged.binding,
                authority_scope=arranged.authority_scope,
            )
            facts = _memory_consumption_authority_facts(recall=recall, observe=observe)
            with (
                sqlite_storage_provider(arranged.base.app_home).session() as storage,
                storage.transactions.transaction() as scope,
            ):
                self.assertTrue(
                    _memory_consumption_authority_is_current_in_current_transaction(
                        storage=storage,
                        scope=scope,
                        facts=facts,
                    )
                )
                with patch.object(
                    SQLiteScopedPermissionGrantStore,
                    "get",
                    return_value=None,
                ):
                    self.assertFalse(
                        _memory_consumption_authority_is_current_in_current_transaction(
                            storage=storage,
                            scope=scope,
                            facts=facts,
                        )
                    )


@contextmanager
def _approved_arrangement():
    with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
        yield arranged, _approved(arranged)


def _postapproval_clock(arranged: _Arrangement):
    return patch.object(
        SQLiteConversationSession,
        "transaction_utc_timestamp",
        return_value=arranged.postapproval_at,
    )


def _interrupt_handoff(method: str):
    return patch.object(
        SequentialResponseConstructionSessionInitializationHandoff,
        method,
        side_effect=KeyboardInterrupt,
    )


def _approved(arranged: _Arrangement):
    destination = _open_approved_sequential_response_construction_initial_challenge()
    result = _present(
        arranged,
        terminal=_Terminal(True),
        destination=destination,
    )
    if result.state.value != "approved":
        raise AssertionError("selected v2 challenge was not approved")
    return destination


def _initialize(approved: object):
    handoff = SequentialResponseConstructionSessionInitializationHandoff()
    result = _initialize_approved_session(
        approved=approved,  # type: ignore[arg-type]
        handoff=handoff,
    )
    return result, handoff


if __name__ == "__main__":
    unittest.main()
