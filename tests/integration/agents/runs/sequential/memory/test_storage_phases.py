"""Real SQLite callback facts retire every selected session before effects."""

import unittest
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.callbacks.model.ledger import (
    SequentialAgentModelFactLedgerAdapter,
)
from branespace.app.services.agents.runs.sequential.callbacks.native.callback import (
    SequentialImageGenerationCallback,
)
from branespace.app.services.agents.runs.sequential.callbacks.native.custody import (
    SequentialImageDraftCustody,
    SequentialNativeToolEffectCustody,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator import native_tools
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle import (
    SequentialAgentMoveLifecycleOwner,
)
from branespace.app.services.agents.runs.sequential.memory.execution.callback import (
    SequentialMemoryRecallCallback,
    SequentialMemoryRecallEffectResult,
    SequentialMemoryRecallFactLedgerAdapter,
    SequentialMemoryRecallFacts,
)
from branespace.app.services.agents.runs.sequential.memory.execution.observation import (
    SequentialMemoryObservation,
    SequentialMemoryObserveEffectResult,
    _observation_claim_payload,
)
from branespace.app.services.agents.runs.sequential.memory.execution.observation_adapter import (
    SequentialMemoryObservationLedger,
)
from branespace.app.services.agents.tools.native import bound_invocations
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.kernel.domain.agents.runs.agent_run_primitives import AGENT_RUN_JOB_TYPE
from branespace.kernel.domain.extensions.runtime import JobState, MoveState, RunState
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_RECALL_SUCCEEDED_REASON,
)
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_CAPABILITY_NAME,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope, TransactionScopeError
from tests.integration.relevance.storage.fixture import SQLiteVectorFixture
from tests.unit.app.services.agent_tools import test_native_tool_callback as native_fixture

from . import test_callback as recall_fixture
from . import test_observation as observe_fixture


class _SessionCounter:
    def __init__(self, provider):
        self.provider = provider
        self.active = self.opened = self.closed = 0

    @contextmanager
    def session(self, **options):
        with self.provider.session(**options) as session:
            self.active += 1
            self.opened += 1
            try:
                yield session
            finally:
                self.active -= 1
                self.closed += 1

    @contextmanager
    def phase_session(self, **options):
        with self.provider.phase_session(**options) as owner:
            self.active += 1
            self.opened += 1
            try:
                yield owner
            finally:
                self.active -= 1
                self.closed += 1


class _Currentness:
    def __init__(self, case):
        self.case = case

    def require_callback_admission_in_current_transaction(self, *, scope, storage_phase, **values):
        self.case.storage.require_phase(storage_phase, scope=scope)
        return 1

    def accept_callback_settlement(self, **values):
        self.case.assertIsNone(self.case.storage._phase)
        return True

    def require_callback_delegation_revision(self, *, storage_phase, **values):
        self.case.assertEqual(self.case.counter.active, 1)
        self.case.storage.require_phase(storage_phase, scope=None)
        return 1

    def native_tool_effect_currentness(
        self,
        *,
        storage,
        role,
        run_id,
        move_id,
        callback_ordinal,
        binding_digest,
        worker_generation_id,
    ):
        self.case.assertIs(storage, self.case.storage)
        self.case.assertIsNone(storage._phase)
        self.case.assertEqual(self.case.counter.active, 0)
        with storage.read("fixture.native.currentness") as phase:
            storage.require_phase(phase)
            self.case.assertEqual(self.case.counter.active, 1)
        return None


class CallbackStoragePhaseTests(SQLiteVectorFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        self.counter = _SessionCounter(self.provider)
        self.storage = RunStorage(self.counter, history)
        self.addCleanup(self.storage.close)
        self.currentness = _Currentness(self)
        with self.storage.write("fixture_running_run") as phase:
            runtime = self.runtime(phase)
            job = runtime.create_job_in_current_transaction(
                scope=phase.scope,
                job_type=AGENT_RUN_JOB_TYPE,
                payload={"schema_version": 1},
                actor_id="plugin.agent",
            )
            self.job = runtime.transition_job_in_current_transaction(
                scope=phase.scope,
                job_id=job.id,
                state=JobState.RUNNING,
                actor_id="plugin.agent",
            )
            run = runtime.create_run_in_current_transaction(
                scope=phase.scope,
                job_id=job.id,
                actor_id="plugin.agent",
            )
            self.run = runtime.transition_run_in_current_transaction(
                scope=phase.scope,
                run_id=run.id,
                state=RunState.RUNNING,
                actor_id="plugin.agent",
            )

    def runtime(self, phase):
        return phase.session.runtime_commands

    def lifecycle(self, actor="plugin.agent"):
        return SequentialAgentMoveLifecycleOwner(
            job=self.job,
            run=self.run,
            actor_id=actor,
            storage=self.storage,
            session=self.currentness,
        )

    def ledger(self, phase):
        self.storage.require_phase(phase)
        return SequentialAgentModelFactLedgerAdapter(storage_phase=phase)

    def recall_parts(self):
        owner = recall_fixture._Owner(state="empty", items=())
        fixture_callback = recall_fixture._bound_callback(
            owner=owner,
            ledger=recall_fixture._Ledger(),
            lifecycle=recall_fixture._Lifecycle(),
        )
        identity = replace(fixture_callback._identity, run_id=self.run.id)
        facts = SequentialMemoryRecallFacts(identity=identity, owner=owner, storage=self.storage)
        return owner, identity, facts

    def test_memory_ledgers_reject_raw_sessions_and_retired_phases(self):
        with self.storage.read("fixture.memory.capture") as phase:
            with self.assertRaises(TypeError):
                SequentialMemoryRecallFactLedgerAdapter(storage_phase=phase.session)
            with self.assertRaises(TypeError):
                SequentialMemoryObservationLedger(
                    storage=phase.session,
                    expected_history=self.storage.history,
                )
            ledger = SequentialMemoryRecallFactLedgerAdapter(storage_phase=phase)
        with self.storage.read("fixture.memory.reborrow"):
            with self.assertRaises(TransactionScopeError):
                ledger.get_event("retired")
            with self.assertRaises(TransactionScopeError):
                SequentialMemoryRecallFactLedgerAdapter(storage_phase=phase)
        self.assertEqual(self.counter.active, 0)

    def test_recall_t1_effect_t2_uses_distinct_phases_and_no_dispatch_session(self):
        owner, identity, facts = self.recall_parts()
        effects = []

        def invoke(**values):
            self.assertEqual(self.counter.active, 0)
            self.assertIsNone(self.storage._phase)
            effects.append(values["move_id"])
            return SequentialMemoryRecallEffectResult(
                state="empty",
                items=(),
                outcome_payload=dict(owner.draft.payload)
                | {
                    "outcome_state": "success",
                    "outcome_reason": MEMORY_RECALL_SUCCEEDED_REASON,
                    "recall_item_count": 0,
                    "observe_disposition": None,
                },
            )

        callback = SequentialMemoryRecallCallback(
            memory_mode="bound",
            identity=identity,
            original_input=("private input",),
            owner=owner,
            lifecycle=self.lifecycle(),
            facts=facts,
            revalidate=lambda: None,
        )
        readback = facts.require_memory_recall_intent_readback
        provisional = []

        def validate(*args, **kwargs):
            readback(*args, **kwargs)
            with self.assertRaises(TransactionScopeError):
                facts.acknowledge_intent_commit(move=kwargs["move"], intent=kwargs["evidence"])
            self.assertIsNone(owner.acknowledged_intent)
            provisional.append(True)

        before = self.counter.opened
        with (
            patch.object(owner, "invoke_once", side_effect=invoke),
            patch.object(
                SequentialMemoryRecallFacts,
                "require_memory_recall_intent_readback",
                lambda _facts, *args, **kwargs: validate(*args, **kwargs),
            ),
        ):
            result = callback.recall()
        self.assertEqual(provisional, [True])
        self.assertEqual(
            self.counter.opened - before, 2, "Only claim and settlement acquire storage"
        )
        self.assertEqual(result.state, "empty")
        self.assertEqual(len(effects), 1)
        self.assertFalse(hasattr(facts, "_ledger"))
        self.assertIs(callback.terminal_move.state, MoveState.COMPLETED)
        self.assertEqual(self.counter.active, 0)
        self.assertEqual(self.counter.opened, self.counter.closed)
        with self.storage.read("fixture_recall_readback") as phase:
            self.assertEqual(phase.session.runtime.get_move(effects[0]), callback.terminal_move)
            self.assertEqual(
                phase.session.events.get_event(facts._terminal_event.id), facts._terminal_event
            )

    def test_recall_cleanup_failure_withholds_intent_acknowledgement_and_effect(self):
        from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
            SequentialMoveOutcomeUnknown,
        )

        owner, identity, facts = self.recall_parts()
        callback = SequentialMemoryRecallCallback(
            memory_mode="bound",
            identity=identity,
            original_input=("private input",),
            owner=owner,
            lifecycle=self.lifecycle(),
            facts=facts,
            revalidate=lambda: None,
        )
        acquire = type(self.provider).phase_session

        @contextmanager
        def missing_cleanup(selected, **options):
            with acquire(selected, **options) as phase_owner:
                session = phase_owner._session
                yield phase_owner
            session._fact_cleanup_receipt = None

        with (
            patch.object(type(self.provider), "phase_session", missing_cleanup),
            self.assertRaises(SequentialMoveOutcomeUnknown),
        ):
            callback.recall()
        self.assertIsNone(owner.acknowledged_intent)
        self.assertEqual(owner.invocation_count, 0)
        self.assertTrue(owner.revoked)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNotNone(session.events.get_event(facts._intent_event.id))
        with self.assertRaises(recall_fixture.SequentialMemoryRecallUnavailable):
            callback.recall()
        self.assertEqual(owner.invocation_count, 0)

    def test_native_callback_writes_and_reads_facts_without_retaining_phase_ledger(self):
        identity = self.native_identity()
        callback = self.native_callback(identity)
        self.assert_native_callback(callback)

    def test_classic_native_factory_uses_fresh_phase_ledger_and_releases_before_effect(self):
        identity = self.native_identity()
        prepared = SimpleNamespace(
            image_generation=native_fixture._prepared(IMAGE_GENERATE_CAPABILITY_NAME),
            web_search=None,
            currentness=self.currentness,
            app_home=self.home,
            plugin_source_roots=(),
            mounted_runtime=object.__new__(MountedPluginRuntime),
            model=SimpleNamespace(vault=None),
        )
        with patch.object(native_tools, "_identity", return_value=identity):
            composed = native_tools._compose_sequential_native_tool_callbacks(
                prepared=prepared,
                metadata={},
                storage=self.storage,
                lifecycle=self.lifecycle(identity.agent_provider_plugin_id),
                output_workspace=native_fixture._workspace(self.home, ordinal=17),
            )
        self.assertEqual(self.counter.active, 0)
        self.assertIsNone(composed.web_search)
        self.assert_native_callback(composed.image_generation)
        self.assertEqual(len(composed.image_drafts.claim_after_success()), 1)

    def native_callback(self, identity):
        prepared = native_fixture._prepared(IMAGE_GENERATE_CAPABILITY_NAME)
        return SequentialImageGenerationCallback(
            identity=identity,
            session=self.currentness,
            storage=self.storage,
            ledger_for_phase=self.ledger,
            lifecycle=self.lifecycle(identity.agent_provider_plugin_id),
            custody=SequentialNativeToolEffectCustody(
                app_home=self.home,
                plugin_source_roots=(),
                mounted_runtime=object.__new__(MountedPluginRuntime),
                prepared=prepared,
                vault=None,
                image_drafts=SequentialImageDraftCustody(),
            ),
        )

    def test_native_claim_binds_the_revision_advanced_after_callback_construction(self):
        from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
            clear_sequential_run_delegation_active_operation,
            reserve_sequential_run_delegation_operation,
        )

        identity = self.native_identity()
        callback = self.native_callback(identity)
        with self.storage.write("fixture_delegation_reservation_and_clearance") as phase:
            store = phase.session.sequential_delegations
            current = store.get(identity.delegation_id)
            reserved = reserve_sequential_run_delegation_operation(
                current,
                expected_revision=current.revision,
                operation_id=identity.invocation_id,
                transitioned_at="2026-08-01T12:00:03Z",
            )
            store.compare_and_set(
                scope=phase.scope,
                expected_revision=current.revision,
                expected_state=current.state,
                replacement=reserved,
            )
            cleared = clear_sequential_run_delegation_active_operation(
                reserved,
                expected_revision=reserved.revision,
                operation_id=identity.invocation_id,
                transitioned_at="2026-08-01T12:00:04Z",
            )
            store.compare_and_set(
                scope=phase.scope,
                expected_revision=reserved.revision,
                expected_state=reserved.state,
                replacement=cleared,
            )
        self.assertGreater(cleared.revision, identity.delegation_revision_at_admission)

        def admit(*, scope, storage_phase, **values):
            self.storage.require_phase(storage_phase, scope=scope)
            return storage_phase.session.sequential_delegations.get(identity.delegation_id).revision

        with (
            patch.object(
                self.currentness, "require_callback_admission_in_current_transaction", admit
            ),
            patch.object(
                self.currentness,
                "require_callback_delegation_revision",
                side_effect=AssertionError("revision belongs to the claim"),
            ),
        ):
            self.assert_native_callback(callback)
        self.assertEqual(
            callback.terminal_move.payload["delegation_revision_at_admission"], cleared.revision
        )

    def native_identity(self):
        from tests.integration.agents.runs.sequential.execution.test_native_tool_terminal_facts import (
            _tool_binding,
        )
        from tests.integration.agents.runs.sequential.execution.test_session_initialization import (
            _initialize,
        )

        initialized = _initialize(
            self.home,
            storage_provider=self.provider,
            binding=_tool_binding(),
        )
        self.assertIsNotNone(initialized.custody)
        claim = initialized.custody.claim_for_worker_launch()
        self.job, self.run = claim.job, claim.run
        return native_tools._identity(
            SimpleNamespace(
                session=claim,
                worker=SimpleNamespace(
                    worker_generation_id=native_fixture._identity().worker_generation_id,
                ),
            ),
            claim.job.payload,
            role=native_fixture._identity().role,
        )

    def assert_native_callback(self, callback):
        effects = []

        def invoke(**values):
            self.assertEqual(self.counter.active, 0)
            self.assertIsNone(values["pre_provider_revalidation"]())
            self.assertEqual(self.counter.active, 0)
            effects.append(values["invocation_id"])
            return SimpleNamespace(
                invocation_state="succeeded",
                response=native_fixture._response("circle.png"),
                provider_failure_code=None,
            )

        with patch.object(bound_invocations, "invoke_bound_image_generation", side_effect=invoke):
            result = callback.invoke(prompt="Draw a circle", display_name="circle.png")
        self.assertEqual(result["artifact"]["display_name"], "circle.png")
        self.assertEqual(len(effects), 1)
        self.assertFalse(hasattr(callback, "_ledger"))
        self.assertIs(callback.terminal_move.state, MoveState.COMPLETED)
        self.assertEqual(self.counter.active, 0)
        self.assertEqual(self.counter.opened, self.counter.closed)

    def terminal_identity(self):
        with self.storage.write("fixture_terminal_run") as phase:
            runtime = self.runtime(phase)
            runtime.transition_run_in_current_transaction(
                scope=phase.scope,
                run_id=self.run.id,
                state=RunState.COMPLETED,
                actor_id="plugin.agent",
            )
            runtime.transition_job_in_current_transaction(
                scope=phase.scope,
                job_id=self.job.id,
                state=JobState.COMPLETED,
                actor_id="plugin.agent",
            )
        return replace(observe_fixture._identity(), job_id=self.job.id, run_id=self.run.id)

    def test_observation_releases_claim_and_revalidation_sessions_before_effect(self):
        identity = self.terminal_identity()
        ledger = SequentialMemoryObservationLedger(
            storage=self.storage,
            expected_history=self.storage.history,
        )
        effects = []

        def invoke(**values):
            self.assertEqual(self.counter.active, 0)
            self.assertIsNone(values["revalidate"]())
            self.assertEqual(self.counter.active, 0)
            effects.append(values["claim_event"].id)
            with self.storage.write("fixture_memory_provider_facts") as phase:
                events = [
                    phase.session.events.append_in_current_transaction(
                        scope=phase.scope,
                        event_type=event.event_type,
                        actor_id=event.actor_id,
                        source=event.source,
                        payload=event.payload,
                    )
                    for event in observe_fixture._memory_fact_events(identity)
                ]
            return SequentialMemoryObserveEffectResult(
                lane_state="succeeded",
                memory_intent_event_id=events[0].id,
                memory_outcome_event_id=events[1].id,
            )

        owner = SimpleNamespace(invoke_once=invoke, revoke=lambda: None)
        observation = SequentialMemoryObservation(
            memory_mode="bound",
            identity=identity,
            original_input=("private input",),
            owner=owner,
            ledger=ledger,
            clock=lambda: observe_fixture._NOW,
        )
        result = observation.observe_known_terminal(agent_terminal_state="completed")
        self.assertEqual(result.coordination_state, "recorded")
        self.assertEqual(result.observation_lane_state, "succeeded")
        self.assertEqual(len(effects), 1)
        self.assertEqual(self.counter.active, 0)
        self.assertEqual(self.counter.opened, self.counter.closed)
        self.assertFalse(hasattr(ledger, "_participants"))

    def test_fact_methods_reject_expired_foreign_and_wrong_scope_phases(self):
        _, _, facts = self.recall_parts()
        with self.storage.read("fixture_retired_phase") as retired:
            pass
        foreign = RunStorage(self.counter, self.storage.history)
        self.addCleanup(foreign.close)
        with foreign.read("fixture_foreign_phase") as other:
            for phase in (retired, other, None):
                with self.subTest(phase=phase), self.assertRaises(TransactionScopeError):
                    facts.require_memory_recall_intent_readback(
                        move=None,
                        evidence=None,
                        storage_phase=phase,
                    )
        with (
            self.storage.write("fixture_wrong_scope") as phase,
            self.assertRaises(TransactionScopeError),
        ):
            facts.append_memory_recall_intent_in_current_transaction(
                scope=TransactionScope(),
                move=None,
                callback_ordinal=1,
                storage_phase=phase,
            )

    def test_observation_known_rollback_uses_retired_phase_proof(self):
        identity = self.terminal_identity()
        ledger = SequentialMemoryObservationLedger(
            storage=self.storage,
            expected_history=self.storage.history,
        )
        with self.storage.read("fixture_event_type") as phase:
            event_type = type(phase.session.events)
        with patch.object(
            event_type, "append", side_effect=RuntimeError("synthetic write failure")
        ):
            result = ledger.append_claim_and_readback(
                identity=identity,
                agent_terminal_state="completed",
                payload=_observation_claim_payload(identity, recorded_at=observe_fixture._NOW),
            )
        self.assertEqual(result.state, "unavailable")
        self.assertEqual(self.counter.active, 0)
        with self.storage.read("fixture_no_claim") as phase:
            self.assertEqual(
                phase.session.events.list_events_by_type(
                    event_types=(observe_fixture.SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE,),
                    run_id=self.run.id,
                ),
                (),
            )

    def test_observation_claim_rejects_payload_for_another_run_without_storage(self):
        from uuid import uuid4

        identity = self.terminal_identity()
        ledger = SequentialMemoryObservationLedger(
            storage=self.storage,
            expected_history=self.storage.history,
        )
        payload = dict(_observation_claim_payload(identity, recorded_at=observe_fixture._NOW))
        payload["run_id"] = str(uuid4())
        before = self.counter.opened
        result = ledger.append_claim_and_readback(
            identity=identity,
            agent_terminal_state="completed",
            payload=payload,
        )
        self.assertEqual(result.state, "unavailable")
        self.assertEqual(self.counter.opened, before)

    def test_live_observation_claim_is_local_exact_and_retires_before_settlement(self):
        from concurrent.futures import ThreadPoolExecutor

        identity = self.terminal_identity()
        ledger = SequentialMemoryObservationLedger(
            storage=self.storage,
            expected_history=self.storage.history,
        )
        claim = ledger.append_claim_and_readback(
            identity=identity,
            agent_terminal_state="completed",
            payload=_observation_claim_payload(identity, recorded_at=observe_fixture._NOW),
        )
        self.assertEqual(claim.state, "confirmed")
        values = dict(identity=identity, agent_terminal_state="completed", claim_event=claim.event)
        foreign = SequentialMemoryObservationLedger(
            storage=self.storage,
            expected_history=self.storage.history,
        )
        effect = SequentialMemoryObserveEffectResult(
            lane_state="failed",
            memory_intent_event_id=None,
            memory_outcome_event_id=None,
        )
        with patch.object(
            type(self.provider), "phase_session", side_effect=AssertionError("custody I/O")
        ):
            for _ in range(5):
                self.assertIsNone(ledger.revalidate_claim_for_effect(**values))
            for changed in (
                {"identity": replace(identity)},
                {"claim_event": replace(claim.event)},
                {"agent_terminal_state": "failed"},
            ):
                self.assertEqual(
                    ledger.revalidate_claim_for_effect(**(values | changed)), "unavailable"
                )
            self.assertEqual(foreign.revalidate_claim_for_effect(**values), "unavailable")
            self.assertEqual(
                foreign.append_terminal_and_readback(
                    **values,
                    effect=effect,
                    recorded_at=observe_fixture._NOW,
                ).state,
                "unavailable",
            )
            with ThreadPoolExecutor(max_workers=1) as workers:
                self.assertEqual(
                    workers.submit(ledger.revalidate_claim_for_effect, **values).result(),
                    "unavailable",
                )
        terminal = ledger.append_terminal_and_readback(
            **values, effect=effect, recorded_at=observe_fixture._NOW
        )
        self.assertEqual(terminal.state, "confirmed")
        before = self.counter.opened
        self.assertEqual(ledger.revalidate_claim_for_effect(**values), "unavailable")
        self.assertEqual(
            ledger.append_terminal_and_readback(
                **values,
                effect=effect,
                recorded_at=observe_fixture._NOW,
            ).state,
            "unavailable",
        )
        self.assertEqual(self.counter.opened, before)

    def test_closed_run_owner_cannot_continue_its_observation_claim(self):
        identity = self.terminal_identity()
        ledger = SequentialMemoryObservationLedger(
            storage=self.storage,
            expected_history=self.storage.history,
        )
        claim = ledger.append_claim_and_readback(
            identity=identity,
            agent_terminal_state="completed",
            payload=_observation_claim_payload(identity, recorded_at=observe_fixture._NOW),
        )
        self.assertEqual(claim.state, "confirmed")
        self.storage.close()
        before = self.counter.opened
        self.assertEqual(
            ledger.revalidate_claim_for_effect(
                identity=identity,
                agent_terminal_state="completed",
                claim_event=claim.event,
            ),
            "unavailable",
        )
        self.assertEqual(self.counter.opened, before)

    def test_observation_terminal_rejects_another_claim_without_storage(self):
        identity = self.terminal_identity()
        ledger = SequentialMemoryObservationLedger(
            storage=self.storage,
            expected_history=self.storage.history,
        )
        claim = ledger.append_claim_and_readback(
            identity=identity,
            agent_terminal_state="completed",
            payload=_observation_claim_payload(identity, recorded_at=observe_fixture._NOW),
        )
        effect = SequentialMemoryObserveEffectResult(
            lane_state="failed",
            memory_intent_event_id=None,
            memory_outcome_event_id=None,
        )
        before = self.counter.opened
        result = ledger.append_terminal_and_readback(
            identity=identity,
            agent_terminal_state="completed",
            claim_event=replace(claim.event),
            effect=effect,
            recorded_at=observe_fixture._NOW,
        )
        self.assertEqual(result.state, "unavailable")
        self.assertEqual(self.counter.opened, before)

    def test_observation_receipt_rejects_rolled_back_validator_writes(self):
        from branespace.app.services.agents.runs.sequential.memory.execution import (
            observation_adapter,
        )

        identity = self.terminal_identity()
        ledger = SequentialMemoryObservationLedger(
            storage=self.storage,
            expected_history=self.storage.history,
        )
        validate, attempted = observation_adapter._require_exact_observation_event, []

        def mutate(*args, **kwargs):
            validate(*args, **kwargs)
            session = self.storage._phase.session
            session._connection.execute("SAVEPOINT receipt_probe")
            attempted.append(
                session.events.append(
                    event_type="tests.receipt.write",
                    actor_id=None,
                    source="tests.receipt",
                    payload={},
                ).id
            )
            session._connection.execute("ROLLBACK TO SAVEPOINT receipt_probe")
            session._connection.execute("RELEASE SAVEPOINT receipt_probe")

        with patch.object(observation_adapter, "_require_exact_observation_event", mutate):
            result = ledger.append_claim_and_readback(
                identity=identity,
                agent_terminal_state="completed",
                payload=_observation_claim_payload(identity, recorded_at=observe_fixture._NOW),
            )
        self.assertEqual(result.state, "unavailable")
        self.assertEqual(len(attempted), 1)
        with self.storage.read("fixture_no_claim") as phase:
            self.assertIsNone(phase.session.events.get_event(attempted[0]))
            self.assertEqual(
                phase.session.events.list_events_by_type(
                    event_types=(observe_fixture.SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE,),
                    run_id=self.run.id,
                ),
                (),
            )

    def test_missing_cleanup_withholds_acknowledgement_of_committed_observation(self):
        identity = self.terminal_identity()
        ledger = SequentialMemoryObservationLedger(
            storage=self.storage,
            expected_history=self.storage.history,
        )
        acquire = type(self.provider).phase_session

        @contextmanager
        def missing_cleanup(selected, **options):
            with acquire(selected, **options) as owner:
                session = owner._session
                yield owner
            session._fact_cleanup_receipt = None

        with patch.object(type(self.provider), "phase_session", missing_cleanup):
            result = ledger.append_claim_and_readback(
                identity=identity,
                agent_terminal_state="completed",
                payload=_observation_claim_payload(identity, recorded_at=observe_fixture._NOW),
            )
        self.assertEqual(result.state, "outcome_unknown")
        self.assertIsNone(result.event)
        with self.storage.read("fixture_committed_claim") as phase:
            claims = phase.session.events.list_events_by_type(
                event_types=(observe_fixture.SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE,),
                run_id=self.run.id,
            )
        self.assertEqual(len(claims), 1)
        self.assertEqual(
            ledger.revalidate_claim_for_effect(
                identity=identity,
                agent_terminal_state="completed",
                claim_event=claims[0],
            ),
            "unavailable",
        )
