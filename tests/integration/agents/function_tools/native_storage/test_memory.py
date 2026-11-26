"""Memory corpus and conversation execution share the selected instance database."""

import asyncio
import os
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from threading import Event
from types import FunctionType
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.currentness import (
    FunctionToolRunCurrentness,
)
from branespace.app.services.agents.runs.function_tools.execution.host_session import (
    FunctionToolWorkerHostSession,
)
from branespace.app.services.agents.runs.function_tools.execution.native_roles import (
    FunctionToolNativeRoles,
)
from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.integrity import (
    SequentialAgentRunTerminalIntegrityFence,
)
from branespace.app.services.agents.runs.sequential.memory.execution.callback_adr121 import (
    SequentialADR121MemoryRecallOwner,
)
from branespace.app.services.agents.runs.sequential.memory.execution.observation import (
    SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE,
    SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE,
    SequentialMemoryObservation,
)
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.sessions.context.function_tool_context import (
    prepare_function_tool_cli_turn,
)
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
    prepare_function_tool_cli_roles,
)
from branespace.app.services.extensions.management.settings import replace_plugin_settings
from branespace.app.services.memory.operation_coordination.active_generation import (
    profile_validation,
)
from branespace.data_layer.transactions.connections import ConnectionOwner
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunMemoryMode,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnState
from branespace.kernel.domain.extensions.runtime import MoveState, RunState
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE as INTENT,
)
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE as OUTCOME,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tool_preparation.coordinators import (
    test_memory as memory_fixture,
)
from tests.integration.agents.function_tool_preparation.profiles import test_preparation
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.storage import test_launch
from tests.integration.agents.function_tools.storage.test_currentness import SelectedWorkerFixture
from tests.integration.agents.function_tools.storage.test_currentness_facts import (
    _NativeFactsFixture,
)
from tests.integration.agents.function_tools.storage.test_launch import SelectedLaunchContract
from tests.integration.agents.function_tools.storage.test_model import existing
from tests.integration.models.context.agent_fixture import (
    with_context_install,
    with_context_profile,
)
from tests.unit.agents.run_contracts import test_function_tool_initial_challenges as consent

from ..write_ownership.context import ContextWriteOwnershipContract
from ..write_ownership.terminal import TerminalReceiptOwnershipContract
from .memory_ownership import MemoryOwnershipContract


class SelectedMemoryContract(
    ContextWriteOwnershipContract,
    MemoryOwnershipContract,
    TerminalReceiptOwnershipContract,
    SelectedWorkerFixture,
):
    consume = SelectedLaunchContract.consume

    def setup_memory(self, setup):
        harness = with_context_profile(test_preparation.FunctionToolProfilePreparationTests.harness)
        memory, dependencies = memory_fixture.memory, memory_fixture.dependencies

        def source(owner, **values):
            result = harness(owner, **values)
            self.memory_log = memory_fixture.install_memory(
                result, model_children="child_models" in self._testMethodName
            )
            result.document = replace(
                result.document,
                memory_mode=SequentialAgentRunMemoryMode.BOUND,
                memory_plugin_id=memory.PROVIDER_ONE_PLUGIN_ID,
                memory_recall_provider_id=memory._provider_id(1, "recall"),
                memory_observe_provider_id=memory._provider_id(1, "observe"),
                memory_scope_id="fixture.memory.scope.v1",
            )
            return result

        worker = memory_fixture.WORKER.replace(
            "layout=handles + base",
            "layout=(*context.conversation_history_handles, *handles, *base)",
        )
        with (
            patch.object(existing, "WORKER_SOURCE", worker),
            patch.object(
                test_preparation.options_fixture,
                "_install",
                with_context_install(test_preparation.options_fixture._install),
            ),
            patch.object(test_preparation.FunctionToolProfilePreparationTests, "harness", source),
        ):
            setup(self)
        asyncio.run(self.mounted.stop())
        replace_plugin_settings(
            home=self.home,
            plugin_source_roots=(self.root,),
            plugin_id=memory.PROVIDER_ONE_PLUGIN_ID,
            expected_revision=None,
            command_origin="local.cli",
            runtime_snapshot=self.generation,
            storage_provider=self.provider,
            settings={
                "retention_target": {
                    "provider_id": dependencies.MODEL_INFER_PROVIDER_ID,
                    "model_id": dependencies.RETENTION_MODEL_ID,
                },
                "embedding_target": {
                    "provider_id": dependencies.MODEL_EMBED_PROVIDER_ID,
                    "model_id": dependencies.MODEL_ID,
                },
            },
        )
        self.mount()
        memory_fixture._seed_memory_generation(
            self, self.generation, storage_provider=self.provider
        )

    def authority(self):
        self.roles = self.enterContext(
            prepare_function_tool_cli_roles(
                **self.arguments(),
                predicate_count=1,
                computer_allowance=1,
                delegation_lifetime_seconds=600,
            )
        )
        owner = FunctionToolProfileAuthority(
            profile=self.roles.profile, computer=self.roles.computer, memory=self.roles.memory
        )
        self.addCleanup(owner.close)
        return owner

    def prepare_context(self):
        prepared = prepare_function_tool_cli_turn(
            profile=self.profile,
            computer=self.computer,
            memory=self.roles.memory,
            claimed=self.turn,
            computer_predicates=consent.payloads(self.document.execution_profile)[1][
                "computer_predicates"
            ],
        )
        self.addCleanup(prepared.memory_owner.revoke)
        return prepared

    def execute(self, custody=None, **values):
        custody = self.consume() if custody is None else custody
        original = SequentialMemoryObservation.observe_known_terminal
        self.observations = []

        def observe(owner, **values):
            result = original(owner, **values)
            self.observations.append(result)
            return result

        with patch.object(SequentialMemoryObservation, "observe_known_terminal", observe):
            return execute_function_tool_cli_turn(custody, **values)

    def assert_published(self, turn):
        self.assertIs(turn.state, AgentSessionTurnState.COMPLETED)
        self.assertEqual(
            self.memory_log.read_text().splitlines(),
            ["recall provider call sentinel", "observe provider call sentinel"],
        )
        self.assertEqual(len(self.source.requests()), 1)
        self.assertIn("Synthetic remembered preference.", repr(self.source.requests()))
        self.assertFalse(self.source.computer_calls.exists())
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(turn.run_id).state, RunState.COMPLETED)
            moves = reader.runtime.list_moves_for_run(turn.run_id)
            self.assertEqual(len(moves), 2)
            self.assertTrue(all(move.state is MoveState.COMPLETED for move in moves))
        view = self.sessions.get_turn(session_id=turn.conversation_id, turn_id=turn.turn_id)
        self.assertTrue(view.output_text_blocks)
        self.assertEqual(len(self.observations), 1)
        self.assertEqual(self.observations[0].observation_lane_state, "succeeded")

    def test_memory_corpus_and_conversation_use_the_same_selected_database(self):
        from branespace.kernel.ports.memory.corpus import MemoryCorpusOwner

        turn = self.execute()
        self.assert_published(turn)
        owner = MemoryCorpusOwner(
            memory_fixture.memory.PROVIDER_ONE_PLUGIN_ID, "fixture.memory.scope.v1"
        )
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            corpus = reader.memory_corpus.snapshot(owner=owner)
            items = reader.memory_corpus.read_page(
                owner=owner,
                generation_pin=corpus.generation.generation_pin,
                high_water_sequence=corpus.high_water_sequence,
                exclude_causal_id="different",
            )
            self.assertEqual(
                [row.item.proposition for row in items], ["Synthetic remembered preference."]
            )
            self.assertEqual(reader.notifications.list_page().items, ())
        self.assertEqual(list((self.home / "data" / "plugins").rglob("*.sqlite3")), [])

    def test_recall_reaches_model_then_observe_and_private_conversation_publication(self):
        self.assert_published(self.execute())

    def test_recall_claim_uses_only_its_writer(self):
        from branespace.app.services.agents.runs.function_tools.execution.persistence import (
            RunStorage,
        )

        custody = self.consume()
        reader = self.provider.preparation_reader()
        reader_type = type(reader)
        reader.close()
        write, claims = RunStorage.write, []

        @contextmanager
        def owned(storage, operation):
            with write(storage, operation) as phase:
                if operation != "move.intent":
                    yield phase
                    return
                claims.append(operation)
                self.assertIsNotNone(phase.scope)
                with (
                    patch.object(
                        reader_type, "read", side_effect=AssertionError("independent metadata read")
                    ),
                    patch.object(
                        type(self.provider),
                        "phase_session",
                        side_effect=AssertionError("nested storage phase"),
                    ),
                ):
                    yield phase

        with patch.object(RunStorage, "write", owned):
            self.assert_published(self.execute(custody))
        self.assertEqual(claims, ["move.intent"])

    def test_receipt_validator_write_rolls_back_before_recall_effect(self):
        from branespace.app.services.agents.runs.sequential.memory.execution.callback import (
            SequentialMemoryRecallFacts,
        )

        custody = self.consume()
        original = SequentialMemoryRecallFacts.require_memory_recall_intent_readback
        attempted = []

        def write_during_validation(facts, *, storage_phase, **values):
            original(facts, storage_phase=storage_phase, **values)
            event = storage_phase.session.events.append(
                event_type="tests.receipt.unexpected_write",
                actor_id=None,
                source="tests.receipt",
                payload={},
            )
            attempted.append(event.id)

        with patch.object(
            SequentialMemoryRecallFacts,
            "require_memory_recall_intent_readback",
            write_during_validation,
        ):
            turn = self.execute(custody)
        self.assertEqual(len(attempted), 1)
        self.assertNotEqual(turn.state, AgentSessionTurnState.COMPLETED)
        self.assertFalse(self.memory_log.exists())
        self.assertEqual(self.source.requests(), [])
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIsNone(reader.events.get_event(attempted[0]))
            self.assertEqual(tuple(reader.runtime.list_moves_for_run(turn.run_id)), ())

    def test_profile_observation_ends_before_computer_resource_resolver(self):
        from branespace.app.services.extensions.runtime.facets.computer_facets import (
            ComputerResourceResolverReference,
        )

        custody = self.consume()
        observe = type(self.profile)._configuration_in_storage
        resolve = ComputerResourceResolverReference.resolve
        active, observations, callbacks = [], [], []

        @contextmanager
        def observed(profile, *args, **kwargs):
            with observe(profile, *args, **kwargs):
                active.append(profile)
                observations.append(profile)
                try:
                    yield
                finally:
                    active.pop()

        def resolved(resolver):
            callbacks.append(resolver)
            self.assertEqual(active, [], "Profile facts must not span a plugin callback")
            return resolve(resolver)

        with (
            patch.object(type(self.profile), "_configuration_in_storage", observed),
            patch.object(ComputerResourceResolverReference, "resolve", resolved),
        ):
            self.assert_published(self.execute(custody))
        self.assertTrue(observations)
        self.assertTrue(callbacks)

    def test_real_recall_revocation_during_resolver_blocks_following_effect(self):
        from branespace.app.services.extensions.runtime.facets.computer_facets import (
            ComputerResourceResolverReference,
        )

        custody = self.consume()
        binding = self.prepared.binding.payload
        selector = dict(
            caller_plugin_id=binding["agent_provider_plugin_id"],
            capability_name="memory.recall",
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id="memory.recall.authority_scope.v1",
            authority_scope_digest=binding["memory_recall_authority_scope_digest"],
        )
        with self.provider.session(readonly=True) as reader, reader.read_snapshot():
            before, revision = reader.scoped_permissions.get_current_with_event_revision(**selector)
        self.assertEqual(before.status.value, "active")
        entered, committed = Event(), Event()
        verified, futures = [], []
        resolve = ComputerResourceResolverReference.resolve

        def revoke():
            self.assertTrue(entered.wait(5))
            with self.provider.session() as writer:
                result = ScopedPermissionGrantService(
                    grants=writer.scoped_permissions,
                    events=writer.events,
                    transactions=writer,
                ).revoke(actor_id="fixture.admin", **selector)
            self.assertTrue(result.grant_found)
            self.assertFalse(result.already_revoked)
            # The normal owner wrote both canonical authority and projection.
            # Reconcile them from a new snapshot after acknowledged cleanup.
            with self.provider.session(readonly=True) as reader, reader.read_snapshot():
                after, changed_revision = reader.scoped_permissions.get_current_with_event_revision(
                    **selector
                )
            self.assertEqual(after.status.value, "revoked")
            self.assertGreater(changed_revision, revision)
            committed.set()

        with ThreadPoolExecutor(max_workers=1) as executor:

            def resolved(resolver):
                value = resolve(resolver)
                if not entered.is_set():
                    entered.set()
                    future = executor.submit(revoke)
                    futures.append(future)
                    future.result(timeout=5)
                    self.assertTrue(committed.is_set())
                    verified.append(True)
                return value

            with patch.object(ComputerResourceResolverReference, "resolve", resolved):
                turn = self.execute(custody)
            for future in futures:
                future.result(timeout=5)
        self.assertEqual(verified, [True], "Revocation must commit before the resolver returns")
        self.assertNotEqual(turn.state, AgentSessionTurnState.COMPLETED)
        self.assertFalse(self.memory_log.exists())
        self.assertEqual(self.source.requests(), [])

    def test_profile_dependency_change_before_initial_disclosure_blocks_worker_request(self):
        from branespace.app.runtime.agent_worker.session import (
            AgentRunSequentialWorkerBootstrapSession,
        )

        custody = self.consume()
        plugin_id = memory_fixture.memory.PROVIDER_ONE_PLUGIN_ID
        with self.provider.session(readonly=True) as reader, reader.read_snapshot():
            settings = reader.settings.get(plugin_id=plugin_id)
        self.assertIsNotNone(settings)
        replace_plugin_settings(
            home=self.home,
            plugin_source_roots=(self.root,),
            plugin_id=plugin_id,
            expected_revision=settings.revision,
            command_origin="local.cli",
            runtime_snapshot=self.generation,
            storage_provider=self.provider,
            settings=settings.settings,
        )
        with patch.object(AgentRunSequentialWorkerBootstrapSession, "execute") as dispatch:
            turn = self.execute(custody)
        dispatch.assert_not_called()
        self.assertNotEqual(turn.state, AgentSessionTurnState.COMPLETED)
        self.assertFalse(self.memory_log.exists())
        self.assertEqual(self.source.requests(), [])

    def test_run_facts_recheck_memory_grants_after_real_participant_callbacks(self):
        from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
            SelectedFunctionToolCurrentness,
        )

        custody = self.consume()
        callback = SelectedFunctionToolCurrentness._require_participant_callbacks
        revoked = []

        def revoke(owner, live, *args, **kwargs):
            result = callback(owner, live, *args, **kwargs)
            self.assertIsNone(owner.storage._phase)
            self.assertFalse(owner.storage._observing)
            if not revoked:
                binding = live._binding.payload
                with self.provider.session() as writer:
                    changed = ScopedPermissionGrantService(
                        grants=writer.scoped_permissions,
                        events=writer.events,
                        transactions=writer,
                    ).revoke(
                        caller_plugin_id=binding["agent_provider_plugin_id"],
                        capability_name="memory.recall",
                        risk_class=RiskClass.HIGH,
                        authority_scope_schema_id="memory.recall.authority_scope.v1",
                        authority_scope_digest=binding["memory_recall_authority_scope_digest"],
                        actor_id="fixture.operator",
                    )
                self.assertTrue(changed.grant_found)
                self.assertFalse(changed.already_revoked)
                revoked.append(True)
            return result

        with patch.object(
            SelectedFunctionToolCurrentness, "_require_participant_callbacks", revoke
        ):
            turn = self.execute(custody)
        self.assertEqual(revoked, [True])
        self.assertNotEqual(turn.state, AgentSessionTurnState.COMPLETED)
        self.assertEqual(
            self.memory_log.read_text().splitlines(), ["recall provider call sentinel"]
        )
        self.assertEqual(self.source.requests(), [])

    def test_recall_binds_revision_in_claim_writer_and_retires_it_before_provider(self):
        revision = FunctionToolRunCurrentness.require_callback_admission_in_current_transaction
        invoke = SequentialADR121MemoryRecallOwner.invoke_once
        owners, stages = [], []

        def read_revision(owner, *, storage_phase, **values):
            if storage_phase.operation == "move.intent":
                self.assertIsNotNone(storage_phase.scope)
                owner._storage.require_phase(storage_phase, scope=values["scope"])
                owners.append(owner)
                stages.append("revision")
            return revision(owner, storage_phase=storage_phase, **values)

        def effect(owner, **values):
            self.assertEqual(len(owners), 1)
            self.assertIsNone(owners[0]._storage._phase)
            stages.append("provider")
            return invoke(owner, **values)

        with (
            patch.object(
                FunctionToolRunCurrentness,
                "require_callback_admission_in_current_transaction",
                read_revision,
            ),
            patch.object(SequentialADR121MemoryRecallOwner, "invoke_once", effect),
        ):
            self.assert_published(self.execute())
        self.assertEqual(stages, ["revision", "provider"])

    def test_memory_authority_reads_one_set_in_its_admitted_phase(self):
        from branespace.app.services.memory.operation_coordination.profiles.pair_currentness import (
            _MemoryProfileCoordinationPairCurrentnessSeal as Pair,
        )

        custody = self.consume()
        provider = type(self.mounted.loading_result._publication_metadata.storage_provider)
        inspect = Pair._inspect_agent_execution_pair_currentness
        acquired = []

        def read_pair(pair, **values):
            session = values.get("storage_session")
            if session is None:
                return inspect(pair, **values)
            store = session.scoped_permissions
            with (
                patch.object(
                    store,
                    "get_current_set_with_event_revisions",
                    wraps=store.get_current_set_with_event_revisions,
                ) as read,
                patch.object(
                    provider, "phase_session", side_effect=AssertionError("nested acquisition")
                ),
            ):
                result = inspect(pair, **values)
            self.assertEqual(read.call_count, 1)
            acquired.append(read.call_args.kwargs["grants"])
            return result

        with (
            patch.object(Pair, "_inspect_agent_execution_pair_currentness", read_pair),
            patch.object(
                provider,
                "memory_pair_authority_facts",
                side_effect=AssertionError("standalone pair read"),
            ),
        ):
            self.assert_published(self.execute(custody))
        self.assertTrue(acquired)
        self.assertTrue(
            all(
                {"memory.recall", "memory.observe"} <= {grant.capability_name for grant in grants}
                for grants in acquired
            )
        )

    def test_shared_runtime_observations_retire_before_real_provider_calls(self):
        custody = self.consume()
        codes = {
            entry.handler.__code__
            for entry in self.mounted.loading_result.provider_handlers
            if type(entry.handler) is FunctionType
        }
        original = ConnectionOwner.lease
        active, leases, calls, violations = [], [], [], []

        @contextmanager
        def leased(owner, *args, **kwargs):
            with original(owner, *args, **kwargs) as lease:
                leases.append(lease)
                active.append(lease)
                try:
                    yield lease
                finally:
                    active.remove(lease)

        previous = sys.getprofile()

        def profile(frame, event, argument):
            if event == "call" and frame.f_code in codes:
                calls.append(frame.f_code.co_name)
                if active:
                    violations.append(frame.f_code.co_name)
            if previous is not None:
                previous(frame, event, argument)

        try:
            sys.setprofile(profile)
            with patch.object(ConnectionOwner, "lease", leased):
                self.assert_published(self.execute(custody))
        finally:
            sys.setprofile(previous)
        self.assertTrue(calls)
        self.assertTrue(leases)
        self.assertFalse(violations)
        self.assertFalse(active)
        self.assertTrue(all(not lease._active for lease in leases))

    def test_profile_lane_authority_shares_facts_without_repreparing_the_lane(self):
        from branespace.app.services.memory.operation_coordination.active_generation import (
            profile_participant_admission,
        )
        from branespace.app.services.memory.operation_coordination.plans import participant_read

        custody = self.consume()
        inspect_lane = profile_participant_admission._inspect_profile_lane_authority
        validate_lane = profile_validation._MemoryProfileValidationMixin._validate_profile_lane_runtime_currentness_after_static
        provider = type(self.provider)
        acquire = provider.memory_participant_facts
        phase_name = (
            "_resource_read_phase" if hasattr(provider, "_resource_read_phase") else "phase_session"
        )
        phase = getattr(provider, phase_name)
        reader_type = type(self.mounted._published_currentness.reader)
        calls = []

        def repeat_validation(owner, **kwargs):
            # Adding pure validators must not add another acquisition.
            for _ in range(3):
                validate_lane(owner, **kwargs)

        def inspect_once(owner, **kwargs):
            requests = []
            session = kwargs.get("storage_session")
            facts_owner = provider if session is None else type(session)
            acquire_facts = acquire if session is None else facts_owner.memory_participant_facts

            def read(selected, request, **options):
                requests.append(request)
                return acquire_facts(selected, request, **options)

            with (
                patch.object(facts_owner, "memory_participant_facts", read),
                patch.object(
                    provider, phase_name, autospec=True, side_effect=phase
                ) as acquisitions,
                patch.object(
                    provider, "session", side_effect=AssertionError("Independent session")
                ),
                patch.object(
                    reader_type, "read", side_effect=AssertionError("Independent runtime read")
                ),
                patch.object(
                    participant_read,
                    "permission_read_session",
                    side_effect=AssertionError("Separate grant acquisition"),
                ),
                patch.object(
                    participant_read._MemoryParticipantRead,
                    "_require_participant",
                    side_effect=AssertionError("Admitted lane was prepared again"),
                ),
                patch.object(
                    profile_validation._MemoryProfileValidationMixin,
                    "_validate_profile_lane_runtime_currentness_after_static",
                    repeat_validation,
                ),
            ):
                result = inspect_lane(owner, **kwargs)
            self.assertEqual(len(requests), 1)
            self.assertEqual(acquisitions.call_count, 1 if session is None else 0)
            calls.append(requests[0].authority.scoped_grants[0].capability_name)
            return result

        with patch.object(
            profile_participant_admission, "_inspect_profile_lane_authority", inspect_once
        ):
            self.assert_published(self.execute(custody))
        self.assertEqual(set(calls), {"memory.recall", "memory.observe"})

    def test_profile_lane_authority_full_read_preserves_admitted_identity_seals(self):
        from branespace.app.services.memory.operation_coordination.active_generation import (
            profile_participant_admission,
        )
        from branespace.app.services.memory.operation_coordination.plans import participant_facts

        custody = self.consume()
        inspect_lane = profile_participant_admission._inspect_profile_lane_authority
        calls = []

        def inspect_full(owner, **kwargs):
            if kwargs.get("storage_session") is not None:
                return inspect_lane(owner, **kwargs)
            # An unavailable retained frontier requires the full selected read;
            # it must validate the existing lane, including Observe's retention seal.
            with patch.object(participant_facts, "_participant_request", return_value=None):
                result = inspect_lane(owner, **kwargs)
            calls.append(result)
            return result

        with patch.object(
            profile_participant_admission, "_inspect_profile_lane_authority", inspect_full
        ):
            self.assert_published(self.execute(custody))
        self.assertTrue(calls)
        self.assertTrue(all(state is None for state in calls))

    def test_observe_grant_revoked_before_writer_admission_blocks_corpus_callback(self):
        self._assert_corpus_revocation_prevents_callback("memory.observe", readonly=False)

    def test_observe_revoked_before_recall_entry_blocks_provider(self):
        self._recall_entry_revocation("observe")

    def test_recall_grant_revoked_before_read_admission_blocks_corpus_callback(self):
        self._assert_corpus_revocation_prevents_callback("memory.recall", readonly=True)

    def _assert_corpus_revocation_prevents_callback(self, capability, *, readonly):
        from branespace.app.services.memory.provider_databases import commands, corpus_controller

        custody = self.consume()
        binding = self.prepared.binding.payload
        session_owner = commands._MemoryProviderSessionAuthority.session_owner
        dispatch = corpus_controller.SelectedMemoryCorpusController._dispatch
        revoked, actions = [], []

        def revoke():
            with self.provider.session() as writer:
                return ScopedPermissionGrantService(
                    grants=writer.scoped_permissions,
                    events=writer.events,
                    transactions=writer,
                ).revoke(
                    actor_id="fixture.admin",
                    caller_plugin_id=binding["agent_provider_plugin_id"],
                    capability_name=capability,
                    risk_class=RiskClass.HIGH,
                    authority_scope_schema_id=capability + ".authority_scope.v1",
                    authority_scope_digest=binding[
                        capability.replace(".", "_") + "_authority_scope_digest"
                    ],
                )

        expected_readonly = readonly

        @contextmanager
        def before_admission(authority, provider, *, readonly):
            with session_owner(authority, provider, readonly=readonly) as owner:
                if (
                    readonly is expected_readonly
                    and not revoked
                    and authority._prepared.binding.capability_name == capability
                ):
                    result = executor.submit(revoke).result(timeout=5)
                    self.assertTrue(result.grant_found)
                    self.assertFalse(result.already_revoked)
                    revoked.append(True)
                yield owner

        def observed(controller, *args, **kwargs):
            if controller.purpose == capability.removeprefix("memory."):
                actions.append(args[2])
            return dispatch(controller, *args, **kwargs)

        with (
            ThreadPoolExecutor(max_workers=1) as executor,
            patch.object(
                commands._MemoryProviderSessionAuthority, "session_owner", before_admission
            ),
            patch.object(corpus_controller.SelectedMemoryCorpusController, "_dispatch", observed),
        ):
            self.execute(custody)
        self.assertEqual(revoked, [True])
        self.assertEqual(
            actions, [], "Revocation must precede every corpus action in the admitted phase"
        )

    def test_embedding_claim_uses_one_preparation_of_the_captured_definition(self):
        from branespace.app.services.models.embedding import bound_invocations, bound_operation

        custody = self.consume()
        claim, claims = bound_operation._BoundEmbeddingOperation.claim, []

        def claimed(owner):
            claims.append(owner.inputs.binding_seal.binding)
            return claim(owner)

        with (
            patch.object(bound_operation._BoundEmbeddingOperation, "claim", claimed),
            patch.object(
                bound_invocations,
                "_prepared_child_invocation",
                wraps=bound_invocations._prepared_child_invocation,
            ) as prepared,
            patch.object(
                bound_invocations,
                "_resolve_profile_scoped_model_embedding_operation_binding",
                side_effect=AssertionError("repeated definition resolution"),
            ),
        ):
            self.assert_published(self.execute(custody))
        self.assertEqual(prepared.call_count, 1)
        self.assertEqual(claims, [prepared.call_args.kwargs["child"].binding])

    def test_embedding_dependency_settings_change_before_claim_blocks_dispatch(self):
        from branespace.app.services.models.embedding import bound_operation

        custody = self.consume()
        claim = bound_operation._BoundEmbeddingOperation.claim
        plugin_id = memory_fixture.memory.PROVIDER_ONE_PLUGIN_ID
        changes = []
        calls = self.home / "embedding-calls"
        before = calls.read_bytes() if calls.exists() else b""

        def changed(owner):
            with self.provider.session(readonly=True) as reader, reader.read_snapshot():
                settings = reader.settings.get(plugin_id=plugin_id)
            self.assertIsNotNone(settings)
            replace_plugin_settings(
                home=self.home,
                plugin_source_roots=(self.root,),
                plugin_id=plugin_id,
                expected_revision=settings.revision,
                command_origin="local.cli",
                runtime_snapshot=self.generation,
                storage_provider=self.provider,
                settings=settings.settings,
            )
            changes.append(plugin_id)
            return claim(owner)

        with patch.object(bound_operation._BoundEmbeddingOperation, "claim", changed):
            turn = self.execute(custody)
        self.assertEqual(changes, [plugin_id])
        self.assertEqual(calls.read_bytes() if calls.exists() else b"", before)
        self.assertIsNot(turn.state, AgentSessionTurnState.COMPLETED)
        self.assertFalse(self.source.requests())

    def test_terminal_readback_keeps_independent_readers_live_with_a_waiting_writer(self):
        started, admitted = Event(), Event()
        futures = []
        exact = SequentialAgentRunTerminalIntegrityFence.require_terminal_readback

        def write():
            with self.provider.session() as session:
                started.set()
                with session.transaction():
                    admitted.set()
                    session.events.append(
                        event_type="fixture.concurrent_readback",
                        source="fixture.concurrent_readback",
                        actor_id=None,
                        payload={},
                    )

        with ThreadPoolExecutor(max_workers=1) as executor:

            def read(fence, **values):
                fence._transactions.require_active(values["scope"])
                futures.append(executor.submit(write))
                self.assertTrue(started.wait(2))
                self.assertFalse(admitted.wait(0.05))
                # Other readers see the committed state until completion commits.
                with self.provider.session(readonly=True) as session, session.read_snapshot():
                    self.assertIs(session.runtime.get_run(values["run"].id).state, RunState.RUNNING)
                return exact(fence, **values)

            with patch.object(
                SequentialAgentRunTerminalIntegrityFence, "require_terminal_readback", read
            ):
                result = self.execute()
            for future in futures:
                future.result(timeout=5)
        self.assertEqual(len(futures), 1)
        self.assertTrue(admitted.is_set())
        self.assert_published(result)

    def test_unrelated_receipts_do_not_block_the_memory_workflow(self):
        with self.provider.session() as writer:
            event_store = type(writer.events)
            with writer.transaction():
                for _ in range(128):
                    for kind, field in (
                        (INTENT, "operation_id"),
                        (SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE, "run_id"),
                    ):
                        writer.events.append(
                            event_type=kind,
                            source="fixture.unrelated",
                            actor_id=None,
                            payload={field: str(uuid4())},
                        )
        query, observed = event_store.list_events_by_type, []

        def read(events, **values):
            observed.append(values)
            return query(events, **values)

        with patch.object(event_store, "list_events_by_type", read):
            self.assert_published(self.execute())
        memory_queries = [
            values for values in observed if set(values["event_types"]) == {INTENT, OUTCOME}
        ]
        self.assertTrue(memory_queries)
        self.assertTrue(any(values.get("operation_id") for values in memory_queries))
        for values in memory_queries:
            self.assertTrue(values.get("operation_id") or values.get("parent_operation_id"))
            self.assertIsNotNone(values.get("limit"))
            if values.get("operation_id"):
                self.assertEqual(values["limit"], 3)
        observation_queries = [
            values
            for values in observed
            if set(values["event_types"])
            == {SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE, SEQUENTIAL_OBSERVATION_TERMINAL_EVENT_TYPE}
        ]
        self.assertTrue(observation_queries)
        for values in observation_queries:
            self.assertTrue(values.get("run_id"))
            self.assertEqual(values["limit"], 3)

    def test_cancelled_recall_waits_for_publication_after_worker_return(self):
        custody = self.consume()
        original_turn = custody._turn
        controls, requests, publications = [], [], []
        reserved, publication_entered, release = Event(), Event(), Event()
        invoke = FunctionToolNativeRoles.invoke_memory
        reserve = FunctionToolWorkerHostSession.reserve_cancellation_attempt
        publish = FunctionToolWorkerHostSession.publish_cancellation_result
        claim = FunctionToolWorkerHostSession.claim_cancellation_continuation

        def reserve_once(host):
            result = reserve(host)
            if result is not None:
                reserved.set()
            return result

        def after_recall(native, **values):
            result = invoke(native, **values)
            self.sessions.cancel_turn(
                session_id=original_turn.conversation_id,
                turn_id=original_turn.turn_id,
                command_origin="local.cli",
                authority_scope=f"app_home:{self.home}",
                idempotency_key=str(uuid4()),
            )
            requests.append(pool.submit(controls[0].cancel, reason_code="operator_cancelled"))
            self.assertTrue(reserved.wait(5))
            return result

        def delayed_publication(host, reservation, result):
            publications.append(result.state)
            publication_entered.set()
            self.assertTrue(release.wait(5))
            return publish(host, reservation, result)

        def after_worker_return(host, **values):
            self.assertTrue(publication_entered.wait(5))
            release.set()
            return claim(host, **values)

        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            patch.object(FunctionToolNativeRoles, "invoke_memory", after_recall),
            patch.object(
                FunctionToolWorkerHostSession, "reserve_cancellation_attempt", reserve_once
            ),
            patch.object(
                FunctionToolWorkerHostSession, "publish_cancellation_result", delayed_publication
            ),
            patch.object(
                FunctionToolWorkerHostSession,
                "claim_cancellation_continuation",
                after_worker_return,
            ),
        ):
            try:
                turn = self.execute(custody, live_control_ready=controls.append)
            finally:
                release.set()
            self.assertEqual(len(requests), 1)
            self.assertEqual(requests[0].result(timeout=5).state, "revoked")
        self.assertEqual(publications, ["revoked"])
        self.assertIs(turn.state, AgentSessionTurnState.CANCELLED)
        self.assertIsNone(turn.output_message_id)
        self.assertEqual(self.source.requests(), [])
        self.assertEqual(
            self.memory_log.read_text().splitlines(),
            ["recall provider call sentinel", "observe provider call sentinel"],
        )
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(turn.run_id).state, RunState.CANCELLED)
            (move,) = reader.runtime.list_moves_for_run(turn.run_id)
            self.assertIs(move.state, MoveState.COMPLETED)
        proof = inspect_function_tool_run(
            home=self.home, storage_provider=self.reopen(), job_id=turn.job_id
        )
        self.assertEqual(proof["classification"], "cancelled", proof)

    def test_child_models_and_generation_pin_use_selected_authority_and_corpus(self):
        self.assert_published(self.execute())
        self.assertTrue((self.source.home / "embedding-calls").read_text())
        self.assertTrue((self.source.home / "retention-calls").read_text())

    def test_revoked_recall_after_consent_starts_no_memory_or_model_effect(self):
        custody = self.consume()
        binding = self.prepared.binding.payload
        with self.reopen().session() as writer:
            ScopedPermissionGrantService(
                grants=writer.scoped_permissions, events=writer.events, transactions=writer
            ).revoke(
                actor_id="fixture.admin",
                caller_plugin_id=binding["agent_provider_plugin_id"],
                capability_name="memory.recall",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id="memory.recall.authority_scope.v1",
                authority_scope_digest=binding["memory_recall_authority_scope_digest"],
            )
        turn = self.execute(custody)
        # Initial consent has already committed a Run. Revocation prevents
        # acquiring its execution ownership, so this path cannot assert failure.
        self.assertIs(turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertFalse(self.memory_log.exists())
        self.assertEqual(self.source.requests(), [])
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(turn.run_id).state, RunState.RUNNING)
            self.assertEqual(reader.runtime.list_moves_for_run(turn.run_id), ())

    def test_duplicate_recall_terminal_invalidates_whole_prefix_before_visible_page(self):
        turn = self.execute()
        self.assert_published(turn)
        with self.reopen().session() as writer, writer.transaction():
            (terminal,) = writer.events.list_events_by_type(
                event_types=(OUTCOME,), capability_name="memory.recall"
            )
            writer.events.append(
                event_type=terminal.event_type,
                actor_id=terminal.actor_id,
                source=terminal.source,
                payload=terminal.payload,
            )
        inspected = inspect_function_tool_run(
            home=self.home,
            storage_provider=self.reopen(),
            job_id=turn.job_id,
            after_sequence=1,
            page_limit=1,
        )
        self.assertEqual(inspected["classification"], "structural_invalid", inspected)


class SQLiteMemoryTests(SelectedMemoryContract, unittest.TestCase):
    def setUp(self):
        self.setup_memory(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLMemoryTests(SelectedMemoryContract, unittest.TestCase):
    def setUp(self):
        self._selected_launch_provider = None
        self.setup_memory(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_launch.PostgreSQLLaunchTests.reopen


class _NativeMemoryFixture(SelectedMemoryContract, _NativeFactsFixture):
    def setUp(self):
        self.setup_memory(_NativeFactsFixture.setup_selected_fixture)


class MySQLMemoryTests(_NativeMemoryFixture, test_launch.MySQLRestoreFixture):
    fixture_type = test_launch.MySQLRestoreFixture
    reopen = test_launch.MySQLLaunchTests.reopen


class OracleMemoryTests(_NativeMemoryFixture, test_launch.OracleRestoreFixture):
    fixture_type = test_launch.OracleRestoreFixture


class SQLServerMemoryTests(_NativeMemoryFixture, test_launch.SQLServerRestoreFixture):
    fixture_type = test_launch.SQLServerRestoreFixture
