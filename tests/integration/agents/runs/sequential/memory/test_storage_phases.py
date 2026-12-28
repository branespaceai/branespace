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
from branespace.app.services.agents.runs.sequential.execution.coordinator import native_tools
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle import (
    SequentialAgentMoveLifecycleOwner,
)
from branespace.app.services.agents.runs.sequential.memory.execution.observation import (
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
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_CAPABILITY_NAME,
)
from tests.integration.relevance.storage.fixture import SQLiteVectorFixture
from tests.unit.app.services.agent_tools import test_native_tool_callback as native_fixture

from . import test_observation as observe_fixture


class _SessionCounter:
    def __init__(self, provider):
        self.provider = provider
        self.active = self.opened = self.closed = 0

    @contextmanager
    def _count(self):
        self.active += 1
        self.opened += 1
        try:
            yield
        finally:
            self.active -= 1
            self.closed += 1

    @contextmanager
    def session(self, **options):
        with self.provider.session(**options) as session, self._count():
            yield session

    @contextmanager
    def phase_session(self, **options):
        with self.provider.phase_session(**options) as owner, self._count():
            yield owner


def _append_claim(ledger, identity):
    return ledger.append_claim_and_readback(
        identity=identity,
        agent_terminal_state="completed",
        payload=_observation_claim_payload(identity, recorded_at=observe_fixture._NOW),
    )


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
        self.addCleanup(composed.image_drafts.discard)
        self.assertEqual(self.counter.active, 0)
        self.assertIsNone(composed.web_search)
        self.assert_native_callback(composed.image_generation)
        self.assertEqual(len(composed.image_drafts.claim_after_success()), 1)

    def native_identity(self):
        from tests.integration.agents.runs.sequential.execution.native_tool_terminal_facts_support import (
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

    def terminal_observation(self):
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
        identity = replace(observe_fixture._identity(), job_id=self.job.id, run_id=self.run.id)
        return identity, self.observation_ledger()

    def observation_ledger(self):
        return SequentialMemoryObservationLedger(
            storage=self.storage,
            expected_history=self.storage.history,
        )

    def claim_events(self, phase):
        return phase.session.events.list_events_by_type(
            event_types=(observe_fixture.SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE,),
            run_id=self.run.id,
        )

    def test_observation_known_rollback_uses_retired_phase_proof(self):
        identity, ledger = self.terminal_observation()
        with self.storage.read("fixture_event_type") as phase:
            event_type = type(phase.session.events)
        with patch.object(
            event_type, "append", side_effect=RuntimeError("synthetic write failure")
        ):
            result = _append_claim(ledger, identity)
        self.assertEqual(result.state, "unavailable")
        self.assertEqual(self.counter.active, 0)
        with self.storage.read("fixture_no_claim") as phase:
            self.assertEqual(self.claim_events(phase), ())

    def test_live_observation_claim_is_local_exact_and_retires_before_settlement(self):
        from concurrent.futures import ThreadPoolExecutor

        identity, ledger = self.terminal_observation()
        claim = _append_claim(ledger, identity)
        self.assertEqual(claim.state, "confirmed")
        values = dict(identity=identity, agent_terminal_state="completed", claim_event=claim.event)
        foreign = self.observation_ledger()
        effect = SequentialMemoryObserveEffectResult(
            lane_state="failed",
            memory_intent_event_id=None,
            memory_outcome_event_id=None,
        )

        def settle(writer):
            return writer.append_terminal_and_readback(
                **values, effect=effect, recorded_at=observe_fixture._NOW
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
            self.assertEqual(settle(foreign).state, "unavailable")
            with ThreadPoolExecutor(max_workers=1) as workers:
                self.assertEqual(
                    workers.submit(ledger.revalidate_claim_for_effect, **values).result(),
                    "unavailable",
                )
        terminal = settle(ledger)
        self.assertEqual(terminal.state, "confirmed")
        before = self.counter.opened
        self.assertEqual(ledger.revalidate_claim_for_effect(**values), "unavailable")
        self.assertEqual(settle(ledger).state, "unavailable")
        self.assertEqual(self.counter.opened, before)
