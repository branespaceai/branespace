from __future__ import annotations

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import copy, deepcopy
from pathlib import Path
from pickle import dumps
from threading import Event
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.construction.initial import (
    challenge_persistence as persistence,
)
from branespace.app.services.agents.runs.sequential.construction.initial.challenge import (
    _open_approved_sequential_response_construction_initial_challenge,
)
from branespace.app.services.agents.runs.sequential.construction.initial.challenge_persistence import (
    SequentialRunResponseConstructionChallengeConsumptionReceipt,
)
from branespace.app.services.agents.runs.sequential.construction.initial.currentness import (
    SequentialRunResponseConstructionInitialCurrentnessResult,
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
from branespace.app.services.agents.runs.sequential.construction.session.consumed_live import (
    SequentialRunResponseConstructionConsumedLiveCustody,
)
from branespace.app.services.agents.runs.sequential.construction.session.initialization import (
    _initialize_approved_sequential_response_construction_agent_session,
)
from branespace.app.services.agents.runs.sequential.preparation.session import (
    readback as session_readback,
)
from branespace.app.services.agents.runs.sequential.preparation.session.consumption_authority import (
    _memory_consumption_authority_facts,
    _memory_consumption_authority_is_current_in_current_transaction,
)
from branespace.app.services.agents.runs.sequential.preparation.session.contracts import (
    _delegation_scope_seed_for_response_construction_consumed_challenge,
)
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationSession,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.computer_delegation_policy import (
    SQLiteComputerDelegationPolicyStore,
)
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallengeInvalidationCode,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.governance.computer_delegation_policy import ComputerDelegationPolicy
from tests.integration.agents.runs.response_construction.preparation.test_challenge_store import (
    _v1_challenge,
)
from tests.integration.agents.runs.response_construction.preparation.test_initial_challenge import (
    _arranged,
    _Arrangement,
    _lifecycle_counts,
    _present,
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
    def test_current_policy_fences_consumption_even_with_a_retained_positive_inspection(self):
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            approved = _approved(arranged)
            before = _lifecycle_counts(arranged.base.app_home)
            with closing(
                connect_existing_database(database_path(arranged.base.app_home))
            ) as connection:
                SQLiteComputerDelegationPolicyStore(connection).replace_policy(
                    expected_revision=None,
                    policy=ComputerDelegationPolicy(maximum_delegation_lifetime_seconds=1),
                )
            read_policy = SQLiteComputerDelegationPolicyStore.inspect
            policy_reads = []

            def read_under_write_lock(store):
                self.assertTrue(store._db.in_transaction)
                policy_reads.append(True)
                return read_policy(store)

            with (
                patch.object(
                    type(arranged.currentness),
                    "prepare_computer_for_consumption",
                    return_value=session_service.CURRENT_RESPONSE_CONSTRUCTION_INITIAL_RUN,
                ),
                patch.object(
                    type(arranged.currentness),
                    "inspect_before_consumption",
                    return_value=session_service.CURRENT_RESPONSE_CONSTRUCTION_INITIAL_RUN,
                ),
                patch.object(
                    SQLiteComputerDelegationPolicyStore,
                    "inspect",
                    autospec=True,
                    side_effect=read_under_write_lock,
                ),
            ):
                result, handoff = _initialize(approved)
            self.assertEqual(result.state, "unavailable")
            self.assertEqual(policy_reads, [True])
            self.assertTrue(handoff.settle_pre_lifecycle_abandon())
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), before)

    def test_correlated_readback_rejects_extra_missing_ambiguous_and_wrong_actor_events(self):
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            approved = _approved(arranged)
            captured = {}
            owners = []
            original = session_readback._strict_session_initialization_readback
            read_events = SQLiteEventStore.list_events_for_job_or_run

            def read_in_snapshot(store, **identities):
                self.assertTrue(store._connection.in_transaction)
                return read_events(store, **identities)

            def readback(**values):
                captured.update(values)
                owners.append(values["storage_phase"].owner)
                with patch.object(SQLiteEventStore, "list_events_for_job_or_run", read_in_snapshot):
                    return original(**values)

            def fresh_readback(**values):
                with (
                    closing(RunStorage(owners[0].provider, owners[0].history)) as owner,
                    owner.read("fixture.initialize_confirmation") as phase,
                ):
                    return original(**dict(values, storage_phase=phase))

            with (
                patch.object(
                    SQLiteConversationSession,
                    "transaction_utc_timestamp",
                    return_value=arranged.postapproval_at,
                ),
                patch.object(
                    session_service, "_strict_session_initialization_readback", side_effect=readback
                ),
            ):
                initialized, handoff = _initialize(approved)
            self.assertEqual(initialized.state, "initialized")
            live = handoff.claim_initialized()
            handoff.acknowledge_initialized(live)
            try:
                with self.assertRaisesRegex(RuntimeError, "inactive"):
                    original(**captured)
                expected = fresh_readback(**captured)
                with closing(
                    connect_existing_database(database_path(arranged.base.app_home))
                ) as connection:
                    store = SQLiteEventStore(connection)
                    job_id, run_id = captured["expected_job"].id, captured["expected_run"].id
                    first = store.list_events_for_job_or_run(job_id=job_id, run_id=run_id)[0]
                    mutations = (
                        (
                            "extra",
                            "INSERT INTO events (id,event_type,actor_id,source,payload_json) "
                            "VALUES ('extra','unexpected','actor','test',json_object('run_id',?))",
                            (run_id,),
                        ),
                        ("actor", "UPDATE events SET actor_id='foreign' WHERE id=?", (first.id,)),
                        (
                            "missing",
                            "UPDATE events SET payload_json=json_set(payload_json,'$.job_id','foreign') WHERE id=?",
                            (first.id,),
                        ),
                        (
                            "ambiguous",
                            'UPDATE events SET payload_json=\'{"job_id":"foreign",\''
                            " || substr(payload_json,2) WHERE id=?",
                            (first.id,),
                        ),
                        (
                            "order",
                            "UPDATE events SET event_type='runtime.run.created' WHERE id=?",
                            (first.id,),
                        ),
                    )
                    with closing(sqlite3.connect(":memory:")) as preserved:
                        connection.backup(preserved)
                        for label, sql, params in mutations:
                            with self.subTest(label=label):
                                try:
                                    connection.execute("DROP TRIGGER events_no_update")
                                    connection.execute(sql, params)
                                    with self.assertRaisesRegex(
                                        RuntimeError, "initialization events are incoherent"
                                    ):
                                        fresh_readback(**captured)
                                finally:
                                    preserved.backup(connection)
                                self.assertEqual(fresh_readback(**captured), expected)
                        turn_values = dict(captured, require_turn_binding=True)
                        with self.assertRaisesRegex(RuntimeError, "turn binding is missing"):
                            fresh_readback(**turn_values)
                        for source, actor, accepted in (
                            (
                                session_readback.AGENT_SESSION_TURN_EVENT_SOURCE,
                                captured["initiator"].actor_id,
                                True,
                            ),
                            ("foreign", captured["initiator"].actor_id, False),
                            (session_readback.AGENT_SESSION_TURN_EVENT_SOURCE, "foreign", False),
                        ):
                            try:
                                store.append(
                                    event_type=session_readback.FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE,
                                    actor_id=actor,
                                    source=source,
                                    payload={"job_id": job_id, "run_id": run_id},
                                )
                                if accepted:
                                    self.assertEqual(fresh_readback(**turn_values), expected)
                                else:
                                    with self.assertRaisesRegex(
                                        RuntimeError, "turn binding is missing"
                                    ):
                                        fresh_readback(**turn_values)
                            finally:
                                preserved.backup(connection)
                self.assertEqual(fresh_readback(**captured), expected)
            finally:
                live._revoke_after_execution()

    def test_disabled_memory_consumes_v2_with_exact_postcommit_custody(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            approved = _approved(arranged)
            before = _lifecycle_counts(arranged.base.app_home)

            with patch.object(
                SQLiteConversationSession,
                "transaction_utc_timestamp",
                return_value=arranged.postapproval_at,
            ):
                initialized, handoff = _initialize(approved)

            self.assertEqual(initialized.state, "initialized")
            live = handoff.claim_initialized()
            self.assertIs(handoff.claim_initialized(), live)
            handoff.acknowledge_initialized(live)
            self.assertIs(
                type(live),
                SequentialRunResponseConstructionConsumedLiveCustody,
            )
            self.assertIs(
                live._launch.consumed_challenge.state,
                SequentialRunSupervisedChallengeState.CONSUMED,
            )
            self.assertFalse(hasattr(live._launch, "prepare_result"))
            self.assertIsNone(live._memory)
            with self.assertRaisesRegex(RuntimeError, "does not match consumed challenge"):
                live._session._require_exact_consumed_challenge(
                    challenge=live._launch.consumed_challenge,  # type: ignore[arg-type]
                    binding=live._launch.binding,
                    authority_scope=live._launch.authority_scope,
                )
            with self.assertRaisesRegex(RuntimeError, "does not match consumed v2 challenge"):
                live._session._require_exact_consumed_response_construction_challenge(
                    challenge=_v1_challenge(),  # type: ignore[arg-type]
                    binding=live._launch.binding,
                    authority_scope=live._launch.authority_scope,
                )
            self.assertEqual(arranged.currentness._state, "transferred")
            self.assertIsNone(arranged.currentness._composition)
            self.assertIsNone(arranged.currentness._mounted_loading_result)
            for removed in ("session_custody", "consumed_claim", "currentness", "memory_custody"):
                self.assertFalse(hasattr(initialized, removed))
            self.assertFalse(hasattr(initialized, "live_custody"))
            self.assertNotIn("challenge_token", repr(live))
            self.assertEqual(
                _lifecycle_counts(arranged.base.app_home),
                tuple(value + 1 for value in before),
            )
            self.assertTrue(
                _settle_sequential_response_construction_session_cleanup(
                    live._session_tail_cleanup_backstop
                )
            )

    def test_bound_memory_owner_is_retained_through_token_free_live_transfer(self) -> None:
        with _arranged_bound_response_construction() as arranged:
            retained_memory = arranged.approved._memory_owner
            before = _lifecycle_counts(arranged.fixture.app_home)
            initialized, handoff = _initialize(arranged.approved)

            self.assertEqual(initialized.state, "initialized")
            live = handoff.claim_initialized()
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
            self.assertTrue(
                _settle_sequential_response_construction_session_cleanup(
                    live._session_tail_cleanup_backstop
                )
            )

    def test_lost_consume_cas_rolls_back_every_lifecycle_write(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            approved = _approved(arranged)
            expected = approved._challenge
            before = _lifecycle_counts(arranged.base.app_home)
            receipt = SequentialRunResponseConstructionChallengeConsumptionReceipt(
                challenge=expected,
                applied=False,
            )

            with (
                patch.object(
                    SQLiteConversationSession,
                    "transaction_utc_timestamp",
                    return_value=arranged.postapproval_at,
                ),
                patch.object(session_service, "_consume_v2_challenge", return_value=receipt),
            ):
                initialized, handoff = _initialize(approved)

            durable = persistence.read_durable_sequential_run_response_construction_challenge(
                app_home=arranged.base.app_home,
                storage_provider=runtime_storage_provider(
                    arranged.base.app_home, arranged.mounted.loading_result
                ),
                expected_history=None,
                challenge_id=expected.challenge_id,
            )
            self.assertEqual(initialized.state, "unavailable")
            self.assertEqual(durable, expected)
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), before)

    def test_live_owner_transition_claim_failure_never_enters_the_transaction(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            approved = _approved(arranged)
            expected = approved._challenge
            before = _lifecycle_counts(arranged.base.app_home)

            with (
                patch.object(
                    session_service,
                    "claim_live_computer_challenge_owner_transition",
                    side_effect=RuntimeError("live owner claim raced"),
                ),
                patch.object(session_service, "_consume_v2_challenge") as consume,
            ):
                initialized, handoff = _initialize(approved)

            durable = persistence.read_durable_sequential_run_response_construction_challenge(
                app_home=arranged.base.app_home,
                storage_provider=runtime_storage_provider(
                    arranged.base.app_home, arranged.mounted.loading_result
                ),
                expected_history=None,
                challenge_id=expected.challenge_id,
            )
            self.assertEqual(initialized.state, "unavailable")
            self.assertEqual(durable, expected)
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), before)
            consume.assert_not_called()

    def test_live_transition_return_interrupt_retains_handoff_custody_until_abandon(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            approved = _approved(arranged)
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
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            approved = _approved(arranged)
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
                patch.object(
                    SQLiteConversationSession,
                    "transaction_utc_timestamp",
                    return_value=arranged.postapproval_at,
                ),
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

    def test_failure_after_applied_consume_rolls_back_challenge_and_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            approved = _approved(arranged)
            expected = approved._challenge
            before = _lifecycle_counts(arranged.base.app_home)

            def consume_then_fail(**values: object):
                receipt = persistence.consume_sequential_run_response_construction_challenge_in_current_transaction_with_receipt(  # noqa: E501
                    **values
                )
                self.assertTrue(receipt.applied)
                raise RuntimeError("fail after exact consume")

            with (
                patch.object(
                    SQLiteConversationSession,
                    "transaction_utc_timestamp",
                    return_value=arranged.postapproval_at,
                ),
                patch.object(
                    session_service,
                    "_consume_v2_challenge",
                    side_effect=consume_then_fail,
                ),
            ):
                initialized, _handoff = _initialize(approved)

            durable = persistence.read_durable_sequential_run_response_construction_challenge(
                app_home=arranged.base.app_home,
                storage_provider=runtime_storage_provider(
                    arranged.base.app_home, arranged.mounted.loading_result
                ),
                expected_history=None,
                challenge_id=expected.challenge_id,
            )
            self.assertEqual(initialized.state, "unavailable")
            self.assertEqual(durable, expected)
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), before)

    def test_transaction_handoff_currentness_drift_invalidates_without_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            approved = _approved(arranged)
            expected = approved._challenge
            before = _lifecycle_counts(arranged.base.app_home)
            drift = SequentialRunResponseConstructionInitialCurrentnessResult(
                "drift",
                SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.RESPONSE_CONSTRUCTION_CHANGED,
            )

            with (
                patch.object(
                    SQLiteConversationSession,
                    "transaction_utc_timestamp",
                    return_value=arranged.postapproval_at,
                ),
                patch.object(
                    type(arranged.currentness),
                    "inspect_before_consumption",
                    return_value=drift,
                ),
            ):
                initialized, handoff = _initialize(approved)

            durable = persistence.read_durable_sequential_run_response_construction_challenge(
                app_home=arranged.base.app_home,
                storage_provider=runtime_storage_provider(
                    arranged.base.app_home, arranged.mounted.loading_result
                ),
                expected_history=None,
                challenge_id=expected.challenge_id,
            )
            self.assertEqual(initialized.state, "invalidated")
            self.assertEqual(durable, initialized.invalidated_challenge)
            self.assertIs(
                durable.invalidation_code,
                SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.RESPONSE_CONSTRUCTION_CHANGED,
            )
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), before)
            self.assertEqual(handoff._state, "abandoned")
            self.assertIsNone(handoff._approved_destination)
            self.assertIsNone(handoff._transition)
            self.assertIsNone(handoff._terminal_projection)

    def test_postcommit_readback_failures_publish_lifecycle_cleanup(self) -> None:
        for failed_readback in (
            "_strict_session_initialization_readback",
            "_strict_v2_challenge_readback",
        ):
            with (
                self.subTest(readback=failed_readback),
                tempfile.TemporaryDirectory() as temporary,
                _arranged(Path(temporary)) as arranged,
            ):
                approved = _approved(arranged)
                expected = approved._challenge
                before = _lifecycle_counts(arranged.base.app_home)
                with (
                    patch.object(
                        SQLiteConversationSession,
                        "transaction_utc_timestamp",
                        return_value=arranged.postapproval_at,
                    ),
                    patch.object(
                        session_service,
                        failed_readback,
                        side_effect=RuntimeError("strict readback failed"),
                    ),
                ):
                    initialized, handoff = _initialize(approved)

                durable = persistence.read_durable_sequential_run_response_construction_challenge(
                    app_home=arranged.base.app_home,
                    storage_provider=runtime_storage_provider(
                        arranged.base.app_home, arranged.mounted.loading_result
                    ),
                    expected_history=None,
                    challenge_id=expected.challenge_id,
                )
                self.assertEqual(initialized.state, "cleanup_required")
                self.assertIs(
                    durable.state,
                    SequentialRunSupervisedChallengeState.CONSUMED,
                )
                self.assertEqual(
                    _lifecycle_counts(arranged.base.app_home),
                    tuple(value + 1 for value in before),
                )
                cleanup = handoff.claim_cleanup_required()
                handoff.acknowledge_cleanup_required(cleanup)
                self.assertTrue(_settle_sequential_response_construction_session_cleanup(cleanup))
                projected = handoff.claim_cleanup_terminal_projection()
                self.assertEqual(projected.state.value, "outcome_unknown")
                self.assertTrue(projected.lifecycle_present)
                handoff.acknowledge_cleanup_terminal_projection(projected)

    def test_failure_after_deposit_publishes_retryable_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            approved = _approved(arranged)
            expected = approved._challenge
            before = _lifecycle_counts(arranged.base.app_home)
            handoff = SequentialResponseConstructionSessionInitializationHandoff()

            with (
                patch.object(
                    SQLiteConversationSession,
                    "transaction_utc_timestamp",
                    return_value=arranged.postapproval_at,
                ),
                patch.object(
                    SequentialResponseConstructionSessionInitializationHandoff,
                    "_publish_initialized",
                    side_effect=KeyboardInterrupt,
                ),
            ):
                initialized = _initialize_approved_sequential_response_construction_agent_session(
                    approved=approved,
                    handoff=handoff,
                )

            durable = persistence.read_durable_sequential_run_response_construction_challenge(
                app_home=arranged.base.app_home,
                storage_provider=runtime_storage_provider(
                    arranged.base.app_home, arranged.mounted.loading_result
                ),
                expected_history=None,
                challenge_id=expected.challenge_id,
            )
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
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            approved = _approved(arranged)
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
                patch.object(
                    SQLiteConversationSession,
                    "transaction_utc_timestamp",
                    return_value=arranged.postapproval_at,
                ),
                patch.object(
                    SequentialResponseConstructionSessionInitializationHandoff,
                    "_mark_lifecycle_committed",
                    new=interrupt_once,
                ),
            ):
                result = _initialize_approved_sequential_response_construction_agent_session(
                    approved=approved,
                    handoff=handoff,
                )

            durable = persistence.read_durable_sequential_run_response_construction_challenge(
                app_home=arranged.base.app_home,
                storage_provider=runtime_storage_provider(
                    arranged.base.app_home, arranged.mounted.loading_result
                ),
                expected_history=None,
                challenge_id=expected.challenge_id,
            )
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

    def test_precommit_session_failure_requires_exact_handoff_abandon(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            approved = _approved(arranged)
            handoff = SequentialResponseConstructionSessionInitializationHandoff()
            with patch.object(
                type(arranged.currentness),
                "inspect_before_consumption",
                side_effect=RuntimeError("precommit failure"),
            ):
                result = _initialize_approved_sequential_response_construction_agent_session(
                    approved=approved,
                    handoff=handoff,
                )
            self.assertEqual(result.state, "unavailable")
            self.assertTrue(handoff.settle_pre_lifecycle_abandon())
            self.assertTrue(handoff.settle_pre_lifecycle_abandon())
            self.assertEqual(approved._state, "abandoned")

    def test_initialized_handoff_completion_retries_after_every_tail_phase(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            with patch.object(
                SQLiteConversationSession,
                "transaction_utc_timestamp",
                return_value=arranged.postapproval_at,
            ):
                initialized, handoff = _initialize(_approved(arranged))
            self.assertEqual(initialized.state, "initialized")
            live = handoff.claim_initialized()
            handoff.acknowledge_initialized(live)
            custody = live._session_tail_cleanup_backstop
            release = cleanup_service.release_live_computer_challenge_owner

            def pop_then_interrupt(**values: object) -> None:
                release(**values)
                raise KeyboardInterrupt

            with (
                patch.object(
                    cleanup_service,
                    "release_live_computer_challenge_owner",
                    side_effect=pop_then_interrupt,
                ),
                self.assertRaises(KeyboardInterrupt),
            ):
                custody._complete_initialized_handoff()
            release_transition = type(custody._transition).release

            def release_transition_then_interrupt(owner: object) -> None:
                release_transition(owner)
                raise KeyboardInterrupt

            with (
                patch.object(
                    type(custody._transition),
                    "release",
                    new=release_transition_then_interrupt,
                ),
                self.assertRaises(KeyboardInterrupt),
            ):
                custody._complete_initialized_handoff()
            detach = cleanup_service._detach_initialized_handoff_currentness_delegate

            def detach_then_interrupt(**values: object) -> None:
                detach(**values)
                raise KeyboardInterrupt

            with (
                patch.object(
                    cleanup_service,
                    "_detach_initialized_handoff_currentness_delegate",
                    side_effect=detach_then_interrupt,
                ),
                self.assertRaises(KeyboardInterrupt),
            ):
                custody._complete_initialized_handoff()
            scrub = type(custody)._scrub_completed_handoff_aliases

            def scrub_then_interrupt(owner: object) -> None:
                scrub(owner)
                raise KeyboardInterrupt

            with (
                patch.object(
                    type(custody),
                    "_scrub_completed_handoff_aliases",
                    new=scrub_then_interrupt,
                ),
                self.assertRaises(KeyboardInterrupt),
            ):
                custody._complete_initialized_handoff()
            custody._complete_initialized_handoff()
            custody._complete_initialized_handoff()
            self.assertEqual(arranged.currentness._state, "transferred")
            self.assertIsNone(arranged.currentness._transferred_cleanup_delegate)

    def test_cleanup_custody_is_redacted_local_and_creator_thread_affine(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged(Path(temporary)) as arranged,
            patch.object(
                SQLiteConversationSession,
                "transaction_utc_timestamp",
                return_value=arranged.postapproval_at,
            ),
            patch.object(
                SequentialResponseConstructionSessionInitializationHandoff,
                "_publish_initialized",
                side_effect=RuntimeError("publish failed"),
            ),
        ):
            initialized, handoff = _initialize(
                _approved(arranged),
            )

        self.assertEqual(initialized.state, "cleanup_required")
        custody = handoff.claim_cleanup_required()
        handoff.acknowledge_cleanup_required(custody)
        self.assertEqual(repr(custody), "<selected v2 session cleanup custody token=redacted>")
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
    result = _initialize_approved_sequential_response_construction_agent_session(
        approved=approved,  # type: ignore[arg-type]
        handoff=handoff,
    )
    return result, handoff


if __name__ == "__main__":
    unittest.main()
