from __future__ import annotations

import asyncio
import tempfile
import unittest
from collections.abc import Callable, Mapping
from contextlib import closing
from pathlib import Path
from typing import Any

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.memory.execution.observation import (
    SEQUENTIAL_AGENT_EVENT_SOURCE,
    SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE,
    SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE,
    SequentialMemoryObservation,
    SequentialMemoryObservationIdentity,
    SequentialMemoryObservationUnavailable,
    SequentialMemoryObservationWrite,
    SequentialMemoryObserveEffectResult,
    _observation_claim_payload,
    _observe_lane_state,
    _SequentialMemoryObservationClaimRevalidator,
)
from branespace.app.services.agents.runs.sequential.memory.execution.observation_adapter import (
    SequentialADR121MemoryObserveOwner,
    SequentialMemoryObservationLedger,
    _require_effect_memory_facts,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.runs.agent_run_primitives import AGENT_RUN_JOB_TYPE
from branespace.kernel.domain.extensions.runtime import JobState, RunState
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory.memory_operation_authority import (
    MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID,
    MEMORY_OBSERVE_BINDING_SCHEMA_ID,
)
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OBSERVE_SUCCEEDED_REASON,
    MEMORY_OPERATION_EVENT_SOURCE,
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CONTRACT_DIGEST,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.support.memory.profiles.profile_coordination import _prepare_joined
from tests.support.memory.profiles.profile_fanout import (
    _build_profile_fixture,
    _grant_plan_authorities,
)

_INVOCATION_ID = "00000000-0000-4000-8000-000000000001"
_JOB_ID = "00000000-0000-4000-8000-000000000002"
_RUN_ID = "00000000-0000-4000-8000-000000000003"
_CLAIM_ID = "00000000-0000-4000-8000-000000000004"
_TERMINAL_ID = "00000000-0000-4000-8000-000000000005"
_MEMORY_INTENT_ID = "00000000-0000-4000-8000-000000000006"
_MEMORY_OUTCOME_ID = "00000000-0000-4000-8000-000000000007"
_DIGEST = "sha256:" + ("a" * 64)
_NOW = "2026-08-01T12:00:00Z"


class SequentialAgentMemoryObservationTests(unittest.TestCase):
    def test_authority_denied_before_effect_is_known_failed_without_memory_facts(
        self,
    ) -> None:
        self.assertEqual(
            _observe_lane_state(
                invocation_state="authority_denied",
                intent=None,
                outcome=None,
            ),
            "failed",
        )
        self.assertEqual(
            _observe_lane_state(
                invocation_state="authority_denied",
                intent=_memory_fact_events(_identity())[0],
                outcome=None,
            ),
            "outcome_unknown",
        )

    def test_terminal_memory_fact_readback_rejects_provider_authority_and_order_drift(
        self,
    ) -> None:
        identity = _identity()
        intent, outcome = _memory_fact_events(identity)
        effect = SequentialMemoryObserveEffectResult(
            lane_state="succeeded",
            memory_intent_event_id=intent.id,
            memory_outcome_event_id=outcome.id,
        )
        _require_effect_memory_facts(
            _FactReader(intent, outcome),  # type: ignore[arg-type]
            identity=identity,
            effect=effect,
        )

        for field_name, replacement in (
            ("selected_provider_plugin_id", "plugin.memory.substituted"),
            ("authority_scope_digest", "sha256:" + ("b" * 64)),
        ):
            tampered = _event(
                event_id=intent.id,
                sequence=intent.sequence,
                event_type=intent.event_type,
                payload=dict(intent.payload) | {field_name: replacement},
                source=intent.source,
            )
            with self.subTest(field_name=field_name), self.assertRaises(ValueError):
                _require_effect_memory_facts(
                    _FactReader(tampered, outcome),  # type: ignore[arg-type]
                    identity=identity,
                    effect=effect,
                )

        reversed_intent = _event(
            event_id=intent.id,
            sequence=2,
            event_type=intent.event_type,
            payload=intent.payload,
            source=intent.source,
        )
        reversed_outcome = _event(
            event_id=outcome.id,
            sequence=1,
            event_type=outcome.event_type,
            payload=outcome.payload,
            source=outcome.source,
        )
        with self.assertRaises(ValueError):
            _require_effect_memory_facts(
                _FactReader(reversed_intent, reversed_outcome),  # type: ignore[arg-type]
                identity=identity,
                effect=effect,
            )

    def test_adr121_owner_rejects_substituted_claim_and_revalidator_before_memory(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=1,
            )
            recall_coordination = observe_coordination = None
            connection = None
            try:
                _grant_plan_authorities(joined)
                participant = joined.observe_admitted.plan.participants[0]
                recall_coordination, observe_coordination = _prepare_joined(joined)
                connection = connect_existing_database(
                    database_path(joined.fixture.memory.app_home)
                )
                events = SQLiteEventStore(connection)
                identity = SequentialMemoryObservationIdentity(
                    invocation_id=_INVOCATION_ID,
                    job_id=_JOB_ID,
                    run_id=_RUN_ID,
                    agent_provider_id="agent.provider",
                    agent_provider_plugin_id=participant.binding.caller_plugin_id,
                    binding_digest=_DIGEST,
                    authority_scope_digest=_DIGEST,
                    memory_observe_provider_id=participant.provider.provider_id,
                    memory_plugin_id=participant.provider.provider_plugin_id,
                    memory_observe_manifest_digest=(
                        participant.provider_activation.manifest_digest
                    ),
                    memory_observe_runtime_artifact_revision=(
                        participant.provider_contract.runtime_artifact_revision
                    ),
                    memory_observe_binding_digest=participant.binding.digest,
                    memory_observe_authority_scope_digest=(participant.authority_scope.digest),
                    memory_scope_digest=participant.binding.payload["memory_scope_digest"],
                )
                claim_payload = _observation_claim_payload(identity, recorded_at=_NOW)
                claim = _event(
                    event_id=_CLAIM_ID,
                    sequence=1,
                    event_type=SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE,
                    payload=claim_payload,
                    actor_id=identity.agent_provider_plugin_id,
                )
                original_input = ("claim-affine input",)

                def new_owner() -> SequentialADR121MemoryObserveOwner:
                    return SequentialADR121MemoryObserveOwner(
                        app_home=joined.fixture.memory.app_home,
                        plugin_source_roots=(joined.fixture.memory.source_root,),
                        mounted_runtime=joined.fixture.mounted_runtime,
                        prepared_owner=observe_coordination,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        vault=None,
                        original_input=original_input,
                        identity=identity,
                    )

                revalidate = _SequentialMemoryObservationClaimRevalidator(
                    ledger=_Ledger(),
                    identity=identity,
                    agent_terminal_state="completed",
                    claim_event=claim,
                )
                substituted_claim = _event(
                    event_id="00000000-0000-4000-8000-000000000099",
                    sequence=2,
                    event_type=SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE,
                    payload=claim_payload,
                    actor_id=identity.agent_provider_plugin_id,
                )
                with self.assertRaises(SequentialMemoryObservationUnavailable):
                    new_owner().invoke_once(
                        original_input=original_input,
                        parent_operation_id=_INVOCATION_ID,
                        causal_exclusion_id=_INVOCATION_ID,
                        claim_event=substituted_claim,
                        revalidate=revalidate,
                    )
                with self.assertRaises(SequentialMemoryObservationUnavailable):
                    new_owner().invoke_once(
                        original_input=original_input,
                        parent_operation_id=_INVOCATION_ID,
                        causal_exclusion_id=_INVOCATION_ID,
                        claim_event=claim,
                        revalidate=lambda: None,  # type: ignore[arg-type]
                    )
                self.assertEqual(
                    events.list_events_by_type(
                        event_types=(
                            MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                            MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
                        )
                    ),
                    (),
                )
            finally:
                if connection is not None:
                    connection.close()
                if recall_coordination is not None:
                    recall_coordination._revoke()
                if observe_coordination is not None:
                    observe_coordination._revoke()
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_real_sqlite_terminal_owner_claims_and_invokes_exact_adr121_observe(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_profile_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=1,
            )
            recall_coordination = observe_coordination = None
            connection = None
            try:
                _grant_plan_authorities(joined)
                participant = joined.observe_admitted.plan.participants[0]
                recall_coordination, observe_coordination = _prepare_joined(joined)
                app_home = joined.fixture.memory.app_home
                connection = connect_existing_database(database_path(app_home))
                events = SQLiteEventStore(connection)
                runtime_store = SQLiteRuntimeStore(connection)
                transactions = SQLiteUnitOfWork(connection)
                runtime = RuntimeService(
                    runtime=runtime_store,
                    events=events,
                    transactions=transactions,
                )
                actor_id = participant.binding.caller_plugin_id
                with transactions.transaction() as scope:
                    job = runtime.create_job_in_current_transaction(
                        scope=scope,
                        job_type=AGENT_RUN_JOB_TYPE,
                        payload={
                            "schema_version": 1,
                            "payload_persisted": False,
                            "response_data_persisted": False,
                        },
                        actor_id="local.node.operator",
                    )
                    job = runtime.transition_job_in_current_transaction(
                        scope=scope,
                        job_id=job.id,
                        state=JobState.RUNNING,
                        actor_id="local.node.operator",
                    )
                    run = runtime.create_run_in_current_transaction(
                        scope=scope,
                        job_id=job.id,
                        actor_id=actor_id,
                    )
                    run = runtime.transition_run_in_current_transaction(
                        scope=scope,
                        run_id=run.id,
                        state=RunState.RUNNING,
                        actor_id=actor_id,
                    )
                    run = runtime.transition_run_in_current_transaction(
                        scope=scope,
                        run_id=run.id,
                        state=RunState.COMPLETED,
                        actor_id=actor_id,
                    )
                    job = runtime.transition_job_in_current_transaction(
                        scope=scope,
                        job_id=job.id,
                        state=JobState.COMPLETED,
                        actor_id="local.node.operator",
                    )
                identity = SequentialMemoryObservationIdentity(
                    invocation_id=_INVOCATION_ID,
                    job_id=job.id,
                    run_id=run.id,
                    agent_provider_id="agent.provider",
                    agent_provider_plugin_id=actor_id,
                    binding_digest=_DIGEST,
                    authority_scope_digest=_DIGEST,
                    memory_observe_provider_id=participant.provider.provider_id,
                    memory_plugin_id=participant.provider.provider_plugin_id,
                    memory_observe_manifest_digest=(
                        participant.provider_activation.manifest_digest
                    ),
                    memory_observe_runtime_artifact_revision=(
                        participant.provider_contract.runtime_artifact_revision
                    ),
                    memory_observe_binding_digest=participant.binding.digest,
                    memory_observe_authority_scope_digest=(participant.authority_scope.digest),
                    memory_scope_digest=participant.binding.payload["memory_scope_digest"],
                )
                original_input = ("real Observe original input",)
                owner = SequentialADR121MemoryObserveOwner(
                    app_home=app_home,
                    plugin_source_roots=(joined.fixture.memory.source_root,),
                    mounted_runtime=joined.fixture.mounted_runtime,
                    prepared_owner=observe_coordination,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    vault=None,
                    original_input=original_input,
                    identity=identity,
                )
                publication = joined.fixture.mounted_runtime.loading_result._publication_metadata
                storage = self.enterContext(
                    closing(
                        RunStorage(
                            publication.storage_provider,
                            publication.history,
                        )
                    )
                )
                observation = SequentialMemoryObservation(
                    memory_mode="bound",
                    identity=identity,
                    original_input=original_input,
                    owner=owner,
                    ledger=SequentialMemoryObservationLedger(
                        storage=storage,
                        expected_history=storage.history,
                        owner=owner,
                    ),
                    clock=lambda: _NOW,
                )

                result = observation.observe_known_terminal(agent_terminal_state="completed")

                memory_facts = events.list_events_by_type(
                    event_types=(
                        MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                        MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
                    )
                )
                observation_facts = events.list_events_by_type(
                    event_types=(
                        SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE,
                        SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE,
                    )
                )
                self.assertEqual(result.agent_terminal_state, "completed")
                self.assertEqual(result.observation_lane_state, "succeeded")
                self.assertEqual(result.coordination_state, "recorded")
                self.assertEqual(len(memory_facts), 2)
                self.assertEqual(len(observation_facts), 2)
                self.assertNotIn("real Observe original input", repr(events.list_events()))
            finally:
                if connection is not None:
                    connection.close()
                if recall_coordination is not None:
                    recall_coordination._revoke()
                if observe_coordination is not None:
                    observe_coordination._revoke()
                asyncio.run(joined.fixture.mounted_runtime.stop())

    def test_disabled_mode_has_no_owner_ledger_fact_effect_or_delay(self) -> None:
        observation = SequentialMemoryObservation(
            memory_mode="disabled",
            identity=None,
            original_input=("disabled sentinel",),
            owner=None,
            ledger=None,
            clock=lambda: _NOW,
        )

        result = observation.observe_known_terminal(agent_terminal_state="completed")

        self.assertEqual(result.agent_terminal_state, "completed")
        self.assertEqual(result.observation_lane_state, "disabled")
        self.assertEqual(result.coordination_state, "disabled")

    def test_bound_mode_claims_then_observes_original_input_then_records_terminal(self) -> None:
        ledger = _Ledger()
        owner = _Owner(
            SequentialMemoryObserveEffectResult(
                lane_state="succeeded",
                memory_intent_event_id=_MEMORY_INTENT_ID,
                memory_outcome_event_id=_MEMORY_OUTCOME_ID,
            ),
            ledger=ledger,
        )
        observation = _bound_observation(owner=owner, ledger=ledger)

        result = observation.observe_known_terminal(agent_terminal_state="completed")

        self.assertEqual(ledger.calls, ["claim", "effect_gate", "terminal"])
        self.assertEqual(owner.original_input, ("first input", "second input"))
        self.assertEqual(owner.parent_operation_id, _INVOCATION_ID)
        self.assertEqual(owner.causal_exclusion_id, _INVOCATION_ID)
        self.assertEqual(result.agent_terminal_state, "completed")
        self.assertEqual(result.observation_lane_state, "succeeded")
        self.assertEqual(result.claim_event_id, _CLAIM_ID)
        self.assertEqual(result.terminal_event_id, _TERMINAL_ID)
        self.assertTrue(owner.revoked)

        claim = ledger.payloads[0]
        terminal = ledger.payloads[1]
        self.assertEqual(
            set(claim),
            {
                "schema_id",
                "schema_version",
                "invocation_id",
                "job_id",
                "run_id",
                "agent_provider_id",
                "agent_provider_plugin_id",
                "execution_profile",
                "binding_digest",
                "authority_scope_digest",
                "memory_observe_provider_id",
                "memory_observe_binding_digest",
                "memory_scope_digest",
                "parent_operation_id",
                "payload_persisted",
                "response_data_persisted",
                "recorded_at",
            },
        )
        self.assertEqual(terminal["claim_event_id"], _CLAIM_ID)
        self.assertEqual(terminal["memory_intent_event_id"], _MEMORY_INTENT_ID)
        self.assertEqual(terminal["memory_outcome_event_id"], _MEMORY_OUTCOME_ID)
        self.assertNotIn("first input", repr(claim))
        self.assertNotIn("second input", repr(terminal))

    def test_known_observe_failure_never_rewrites_known_agent_failure(self) -> None:
        ledger = _Ledger()
        owner = _Owner(
            SequentialMemoryObserveEffectResult(
                lane_state="failed",
                memory_intent_event_id=None,
                memory_outcome_event_id=None,
            ),
            ledger=ledger,
        )

        result = _bound_observation(owner=owner, ledger=ledger).observe_known_terminal(
            agent_terminal_state="failed"
        )

        self.assertEqual(result.agent_terminal_state, "failed")
        self.assertEqual(result.observation_lane_state, "failed")
        self.assertEqual(result.coordination_state, "recorded")

    def test_unknown_agent_outcome_revokes_without_claim_or_observe(self) -> None:
        ledger = _Ledger()
        owner = _Owner(
            SequentialMemoryObserveEffectResult(
                lane_state="failed",
                memory_intent_event_id=None,
                memory_outcome_event_id=None,
            ),
            ledger=ledger,
        )

        result = _bound_observation(owner=owner, ledger=ledger).discard_for_unknown_agent_outcome()

        self.assertEqual(result.agent_terminal_state, "outcome_unknown")
        self.assertIsNone(result.observation_lane_state)
        self.assertEqual(ledger.calls, [])
        self.assertEqual(owner.invocation_count, 0)
        self.assertTrue(owner.revoked)

    def test_claim_uncertainty_invokes_no_observer_and_never_retries(self) -> None:
        ledger = _Ledger(claim_state="outcome_unknown")
        owner = _Owner(
            SequentialMemoryObserveEffectResult(
                lane_state="succeeded",
                memory_intent_event_id=_MEMORY_INTENT_ID,
                memory_outcome_event_id=_MEMORY_OUTCOME_ID,
            ),
            ledger=ledger,
        )
        observation = _bound_observation(owner=owner, ledger=ledger)

        result = observation.observe_known_terminal(agent_terminal_state="cancelled")

        self.assertEqual(result.agent_terminal_state, "cancelled")
        self.assertEqual(result.observation_lane_state, "outcome_unknown")
        self.assertEqual(ledger.calls, ["claim"])
        self.assertEqual(owner.invocation_count, 0)
        self.assertTrue(owner.revoked)
        with self.assertRaisesRegex(
            SequentialMemoryObservationUnavailable,
            "sequential Memory observation unavailable",
        ):
            observation.observe_known_terminal(agent_terminal_state="cancelled")

    def test_terminal_write_failure_after_effect_is_unknown_and_not_retried(self) -> None:
        ledger = _Ledger(terminal_state="unavailable")
        owner = _Owner(
            SequentialMemoryObserveEffectResult(
                lane_state="succeeded",
                memory_intent_event_id=_MEMORY_INTENT_ID,
                memory_outcome_event_id=_MEMORY_OUTCOME_ID,
            ),
            ledger=ledger,
        )
        observation = _bound_observation(owner=owner, ledger=ledger)

        result = observation.observe_known_terminal(agent_terminal_state="completed")

        self.assertEqual(result.agent_terminal_state, "completed")
        self.assertEqual(result.observation_lane_state, "outcome_unknown")
        self.assertEqual(result.coordination_state, "outcome_unknown")
        self.assertEqual(owner.invocation_count, 1)
        self.assertTrue(owner.revoked)
        with self.assertRaises(SequentialMemoryObservationUnavailable):
            observation.observe_known_terminal(agent_terminal_state="completed")


class _Owner:
    def __init__(
        self,
        result: SequentialMemoryObserveEffectResult,
        *,
        ledger: _Ledger,
    ) -> None:
        self.result = result
        self.ledger = ledger
        self.original_input: tuple[str, ...] | None = None
        self.parent_operation_id: str | None = None
        self.causal_exclusion_id: str | None = None
        self.invocation_count = 0
        self.revoked = False

    def invoke_once(
        self,
        *,
        original_input: tuple[str, ...],
        parent_operation_id: str,
        causal_exclusion_id: str,
        claim_event: Event,
        revalidate: Callable[[], str | None],
    ) -> SequentialMemoryObserveEffectResult:
        self.invocation_count += 1
        self.original_input = original_input
        self.parent_operation_id = parent_operation_id
        self.causal_exclusion_id = causal_exclusion_id
        self.assert_claim_id(claim_event.id)
        self.assert_gate(revalidate)
        self.ledger.calls.append("effect_gate")
        return self.result

    def revoke(self) -> None:
        self.revoked = True

    def assert_claim_id(self, claim_event_id: str) -> None:
        if claim_event_id != _CLAIM_ID:
            raise AssertionError("wrong claim")

    def assert_gate(self, revalidate: Callable[[], str | None]) -> None:
        if revalidate() is not None:
            raise AssertionError("claim was not current")


class _Ledger:
    def __init__(
        self,
        *,
        claim_state: str = "confirmed",
        terminal_state: str = "confirmed",
    ) -> None:
        self.claim_state = claim_state
        self.terminal_state = terminal_state
        self.calls: list[str] = []
        self.payloads: list[Mapping[str, Any]] = []

    def append_claim_and_readback(
        self,
        *,
        identity: SequentialMemoryObservationIdentity,
        agent_terminal_state: str,
        payload: object,
    ) -> SequentialMemoryObservationWrite:
        self.calls.append("claim")
        self._assert_identity(identity)
        if agent_terminal_state not in {"completed", "failed", "cancelled"}:
            raise AssertionError("unknown terminal reached claim")
        if not isinstance(payload, Mapping):
            raise AssertionError("claim payload is not a mapping")
        self.payloads.append(payload)
        if self.claim_state != "confirmed":
            return SequentialMemoryObservationWrite(state=self.claim_state)
        return SequentialMemoryObservationWrite(
            state="confirmed",
            event=_event(
                event_id=_CLAIM_ID,
                sequence=1,
                event_type=SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE,
                payload=payload,
            ),
        )

    def revalidate_claim_for_effect(
        self,
        *,
        identity: SequentialMemoryObservationIdentity,
        agent_terminal_state: str,
        claim_event: Event,
    ) -> str | None:
        self._assert_identity(identity)
        if agent_terminal_state not in {"completed", "failed", "cancelled"}:
            return "unavailable"
        return None if claim_event.id == _CLAIM_ID else "unavailable"

    def append_terminal_and_readback(
        self,
        *,
        identity: SequentialMemoryObservationIdentity,
        agent_terminal_state: str,
        claim_event: Event,
        effect: SequentialMemoryObserveEffectResult,
        recorded_at: str,
    ) -> SequentialMemoryObservationWrite:
        from branespace.app.services.agents.runs.sequential.memory.execution.observation import (
            _observation_terminal_payload,
        )

        payload = _observation_terminal_payload(
            identity,
            claim_event_id=claim_event.id,
            effect=effect,
            recorded_at=recorded_at,
        )
        self.calls.append("terminal")
        self._assert_identity(identity)
        if claim_event.id != _CLAIM_ID or agent_terminal_state not in {
            "completed",
            "failed",
            "cancelled",
        }:
            raise AssertionError("terminal did not match claim")
        if effect.lane_state not in {"succeeded", "failed", "outcome_unknown"}:
            raise AssertionError("bad effect")
        if not isinstance(payload, Mapping):
            raise AssertionError("terminal payload is not a mapping")
        self.payloads.append(payload)
        if self.terminal_state != "confirmed":
            return SequentialMemoryObservationWrite(state=self.terminal_state)
        return SequentialMemoryObservationWrite(
            state="confirmed",
            event=_event(
                event_id=_TERMINAL_ID,
                sequence=2,
                event_type=SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE,
                payload=payload,
            ),
        )

    def _assert_identity(self, identity: SequentialMemoryObservationIdentity) -> None:
        if identity != _identity():
            raise AssertionError("wrong identity")


class _FactReader:
    def __init__(self, *events: Event) -> None:
        self._events = {event.id: event for event in events}

    def get_event(self, event_id: str) -> Event | None:
        return self._events.get(event_id)


def _bound_observation(
    *,
    owner: _Owner,
    ledger: _Ledger,
) -> SequentialMemoryObservation:
    return SequentialMemoryObservation(
        memory_mode="bound",
        identity=_identity(),
        original_input=("first input", "second input"),
        owner=owner,
        ledger=ledger,
        clock=lambda: _NOW,
    )


def _identity() -> SequentialMemoryObservationIdentity:
    return SequentialMemoryObservationIdentity(
        invocation_id=_INVOCATION_ID,
        job_id=_JOB_ID,
        run_id=_RUN_ID,
        agent_provider_id="agent.provider",
        agent_provider_plugin_id="plugin.agent",
        binding_digest=_DIGEST,
        authority_scope_digest=_DIGEST,
        memory_observe_provider_id="memory.observe.provider",
        memory_plugin_id="plugin.memory",
        memory_observe_manifest_digest=_DIGEST,
        memory_observe_runtime_artifact_revision=_DIGEST,
        memory_observe_binding_digest=_DIGEST,
        memory_observe_authority_scope_digest=_DIGEST,
        memory_scope_digest=_DIGEST,
    )


def _event(
    *,
    event_id: str,
    sequence: int,
    event_type: str,
    payload: Mapping[str, Any],
    actor_id: str = "plugin.agent",
    source: str = SEQUENTIAL_AGENT_EVENT_SOURCE,
) -> Event:
    return Event(
        sequence=sequence,
        id=event_id,
        event_type=event_type,
        actor_id=actor_id,
        source=source,
        payload=payload,
        created_at=_NOW,
    )


def _memory_fact_events(
    identity: SequentialMemoryObservationIdentity,
) -> tuple[Event, Event]:
    intent_payload: Mapping[str, Any] = {
        "schema_version": 1,
        "operation_id": _MEMORY_INTENT_ID,
        "parent_operation_id": identity.invocation_id,
        "capability_name": MEMORY_OBSERVE_CAPABILITY_NAME,
        "provider_ordinal": 0,
        "provider_required": False,
        "selected_provider_id": identity.memory_observe_provider_id,
        "selected_provider_plugin_id": identity.memory_plugin_id,
        "contract_steward_plugin_id": MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
        "contract_id": MEMORY_OBSERVE_CONTRACT_ID,
        "contract_digest": MEMORY_OBSERVE_CONTRACT_DIGEST,
        "activated_manifest_digest": identity.memory_observe_manifest_digest,
        "runtime_artifact_revision": identity.memory_observe_runtime_artifact_revision,
        "binding_schema_id": MEMORY_OBSERVE_BINDING_SCHEMA_ID,
        "binding_digest": identity.memory_observe_binding_digest,
        "authority_scope_schema_id": MEMORY_OBSERVE_AUTHORITY_SCOPE_SCHEMA_ID,
        "authority_scope_digest": identity.memory_observe_authority_scope_digest,
        "payload_persisted": False,
        "response_data_persisted": False,
    }
    outcome_payload = dict(intent_payload) | {
        "outcome_state": "success",
        "outcome_reason": MEMORY_OBSERVE_SUCCEEDED_REASON,
        "recall_item_count": None,
        "observe_disposition": "retained",
    }
    return (
        _event(
            event_id=_MEMORY_INTENT_ID,
            sequence=1,
            event_type=MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
            payload=intent_payload,
            source=MEMORY_OPERATION_EVENT_SOURCE,
        ),
        _event(
            event_id=_MEMORY_OUTCOME_ID,
            sequence=2,
            event_type=MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
            payload=outcome_payload,
            source=MEMORY_OPERATION_EVENT_SOURCE,
        ),
    )


if __name__ == "__main__":
    unittest.main()
