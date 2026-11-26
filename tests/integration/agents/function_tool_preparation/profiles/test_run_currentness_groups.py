"""Exact remote witnesses are shared only inside one Run-currentness checkpoint."""

from __future__ import annotations

import asyncio
import sys
import unittest
from contextlib import contextmanager
from dataclasses import replace
from threading import Event, Thread, current_thread
from types import SimpleNamespace
from unittest.mock import Mock, PropertyMock, patch
from uuid import uuid4

from branespace.app.runtime.agent_worker.session import launch_agent_run_sequential_worker
from branespace.app.services.agents.runs.function_tools.execution import (
    currentness as currentness_module,
)
from branespace.app.services.agents.runs.function_tools.execution import (
    selected_currentness as selected_currentness_module,
)
from branespace.app.services.agents.runs.function_tools.execution.currentness import (
    FunctionToolRunCurrentness,
    FunctionToolSessionUnavailable,
)
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.function_tools.preparation.owner import (
    prepare_function_tool_cli_initial_run,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.computer import (
    _mint_sequential_computer_currentness_from_prepared_resource,
)
from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
    prepare_function_tool_cli_roles,
)
from branespace.app.services.agents.tools.authority.admission import (
    FunctionToolAdmissionError,
    FunctionToolLeafScope,
    FunctionToolRunAdmission,
)
from branespace.app.services.agents.tools.authority.execution_facts import (
    FunctionToolExecutionFacts,
    require_function_tool_execution_facts,
)
from branespace.app.services.agents.tools.authority.leaf import (
    prepared_function_tool_leaves,
)
from branespace.app.services.agents.tools.preparation.profile import (
    FunctionToolProfileUnavailable,
    prepare_function_tool_profile,
)
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.governance.connections.catalog.bindings import (
    PreparedRemoteFunctionTool,
    RemoteFunctionToolUnavailable,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.substrate.json_values import freeze_json_like, to_json_compatible
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.contract.tools.agent.test_worker_session_v2 import function_session_binding
from tests.integration.agents.function_tool_preparation.initial_consent import (
    test_turn_binding as fixture,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_remote_preparation as remote_fixture,
)
from tests.support.extensions.mcp_gateway import fault_server, reply, tool


class FunctionToolRunCurrentnessGroupingTests(unittest.TestCase):
    def test_another_turn_can_claim_the_worker_while_this_prompt_is_preparing(self):
        from tests.support.computer.resources.mounts import _freeze_resource, _identity

        remote = remote_fixture.RemoteFunctionToolPreparationTests()
        self.addCleanup(remote.doCleanups)
        remote.setUp(remote_only=True)
        catalog = remote.harness.mounted.computer_resources
        reference = remote.harness.computer_reference
        with prepare_function_tool_cli_roles(
            **remote.arguments(),
            predicate_count=1,
            computer_allowance=1,
            delegation_lifetime_seconds=600,
        ) as roles:
            operation = catalog.prepare_resource(
                resource_reference=reference,
                identity=_identity(catalog, reference),
                durable_quarantined_physical_resource_lock_ids=(),
            )
            handoff = _freeze_resource(catalog, preparation=operation, operation_id=str(uuid4()))
            try:
                roles.require_current()
            finally:
                handoff.close_proven_pre_t1()
        self.assertFalse(remote.harness.computer_calls.exists())

    def test_profile_checkpoint_shares_snapshot_and_rechecks_readiness_after_cleanup(self):
        from branespace.app.services.governance.connections.catalog import saved_observations

        f = remote_fixture.RemoteFunctionToolPreparationTests()
        self.addCleanup(f.doCleanups)
        f.setUp(remote_only=True)
        profile = prepare_function_tool_profile(**f.arguments())
        provider = runtime_storage_provider(profile.home, profile.agent.generation)
        native = getattr(provider, "native", provider)
        open_phase = type(native).phase_session
        wall_time = saved_observations.time.time_ns
        acquisitions = []
        expire_after_cleanup = expired = False

        @contextmanager
        def phase(owner, **options):
            nonlocal expired
            acquisitions.append(owner)
            with open_phase(owner, **options) as lease:
                yield lease
            if expire_after_cleanup:
                expired = True

        @contextmanager
        def observe_read():
            # A wrapper would change the exact materializer identity and select
            # its independent-read path. Observe the real method without replacing it.
            monitor = sys.monitoring
            observer = next(number for number in (2, 3, 4) if monitor.get_tool(number) is None)
            monitor.use_tool_id(observer, "profile-currentness-test")
            read = Mock()
            try:
                monitor.register_callback(
                    observer, monitor.events.PY_START, lambda code, offset: read()
                )
                monitor.set_local_events(
                    observer,
                    f.catalog._saved_binding_observation_at.__func__.__code__,
                    monitor.events.PY_START,
                )
                yield read
            finally:
                monitor.free_tool_id(observer)

        before = f.harness.events.list_events()
        with (
            patch.object(type(native), "phase_session", phase),
            patch.object(
                saved_observations.time,
                "time_ns",
                lambda: wall_time() + (600_000_000_000 if expired else 0),
            ),
            observe_read() as read,
            patch("socket.getaddrinfo", side_effect=AssertionError("Currentness used DNS")),
        ):
            profile.require_current()
            self.assertEqual((len(acquisitions), read.call_count), (1, 1))
            expire_after_cleanup = True
            with self.assertRaises(FunctionToolProfileUnavailable):
                profile.require_current()
            self.assertEqual((len(acquisitions), read.call_count), (2, 2))
        self.assertEqual(f.harness.events.list_events(), before)
        self.assertEqual(f.harness.requests(), [])

    def live_admission(self):
        f = fixture.FunctionToolTurnBindingTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        owner = prepare_function_tool_cli_initial_run(f.f.prepared)
        self.addCleanup(owner.close)
        with patch(
            "branespace.app.services.agents.runs.function_tools.preparation.owner."
            "LocalSequentialRunInitialChallengePresenter.present",
            return_value=True,
        ):
            initialized = owner.present_and_consume()
        self.assertEqual(initialized.state.value, "initialized")
        self.addCleanup(initialized.custody.close)
        prepared, _, claim, _ = initialized.custody._claim_for_worker_launch()
        profile, computer = prepared.profile, prepared.computer
        worker = launch_agent_run_sequential_worker(
            app_home=f.home, recipe=profile.agent.worker_recipe
        )
        self.addCleanup(worker.terminate)
        proof = _mint_sequential_computer_currentness_from_prepared_resource(
            app_home=f.home,
            plugin_source_roots=profile.source_roots,
            mounted_runtime=profile.mounted_runtime,
            prepared_resource=computer._prepared_resource_for_currentness(),
            run_resource=computer,
            binding=claim.binding,
            authority_scope=claim.authority_scope,
        )
        provider = runtime_storage_provider(profile.home, profile.agent.generation)
        storage = RunStorage(provider, computer._storage_history)
        self.addCleanup(storage.close)
        with storage.read("test.run.initialize") as phase:
            live = FunctionToolRunCurrentness(
                phase=phase,
                profile=profile,
                claim=claim,
                computer_proof=proof,
                worker=worker,
                session_id=str(uuid4()),
                storage=storage,
                expected_history=computer._storage_history,
            )
        self.addCleanup(live.close)
        gate = FunctionToolRunAdmission(
            binding=claim.binding,
            job_id=claim.job.id,
            run_id=claim.run.id,
            worker_generation=worker.worker_generation_id,
            leaf_scopes=tuple(
                (
                    FunctionToolLeafScope(authority.schema_id, authority.payload)
                    for _, authority, _, _ in prepared_function_tool_leaves(profile)
                )
            ),
            remote_tools=profile.remote_tools,
            read_initial_boundary=live.read_initial_boundary,
            read_current_boundary=live.read_current_boundary,
            read_settlement_boundary=live.read_settlement_boundary,
            storage=storage,
            expected_history=computer._storage_history,
        )
        self.addCleanup(gate.close)
        return f, live, gate

    def test_real_initial_admission_reads_each_witness_once_at_each_checkpoint(self):
        f, live, gate = self.live_admission()
        catalog = live._profile.remote_tools[0]._catalog
        before = f.events()
        self.assertEqual(len(live._profile.remote_tools), 2)
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("Admission used DNS")),
            patch.object(
                catalog,
                "_saved_binding_observation_at",
                wraps=catalog._saved_binding_observation_at,
            ) as read,
            patch.object(
                catalog,
                "_saved_run_source_observation_at",
                wraps=catalog._saved_run_source_observation_at,
            ) as run_read,
        ):
            with live._storage.write("fixture_checkpoint") as phase:
                requirements = gate.derive_requirements(phase=phase, scope=phase.scope)
            self.assertEqual((read.call_count, run_read.call_count), (1, 1))
            self.assertEqual(
                [item.payload["saved_profile_tool_binding_digest"] for item in requirements],
                [item.binding.digest for item in live._profile.remote_tools],
            )
            for selected, model_only, settlement, expected_reads in (
                (None, False, False, 2),
                (None, True, False, 0),
                (live._profile.remote_tools[0].binding.digest, False, False, 2),
                (live._profile.remote_tools[1].binding.digest, False, True, 2),
            ):
                read.reset_mock()
                run_read.reset_mock()
                with self.subTest(selected=selected, settlement=settlement):
                    with live._storage.write("fixture_checkpoint") as phase:
                        current = gate._check(
                            phase=phase,
                            scope=phase.scope,
                            selected=selected,
                            model_only=model_only,
                            settlement=settlement,
                        )
                    self.assertEqual(read.call_count, 0)
                    self.assertEqual(run_read.call_count, expected_reads)
                    self.assertEqual(
                        current,
                        tuple(
                            item
                            for item in requirements
                            if not model_only
                            and (
                                selected is None
                                or item.payload["saved_profile_tool_binding_digest"] == selected
                            )
                        ),
                    )
        self.assertEqual(f.events(), before)
        with live._storage.read("fixture_moves") as phase:
            self.assertEqual(phase.session.runtime.list_moves_for_run(live._run.id), ())
        self.assertEqual(f.f.owner.harness.requests(), [])

    def test_group_keeps_every_tool_deadline_route_and_exact_pinned_witness(self):
        f = remote_fixture.RemoteFunctionToolPreparationTests()
        self.addCleanup(f.doCleanups)
        f.setUp(remote_only=True)
        profile = prepare_function_tool_profile(**f.arguments())
        first, second = profile.remote_tools
        before = f.harness.events.list_events()
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("Currentness used DNS")),
            patch.object(
                f.catalog,
                "_saved_binding_observation_at",
                wraps=f.catalog._saved_binding_observation_at,
            ) as read,
        ):
            for changed in (
                replace(second, _cutoff_ns=0),
                replace(second, _expires_at_epoch_ms=0),
                replace(second, _operation_id=str(uuid4())),
            ):
                with self.subTest(changed=changed):
                    read.reset_mock()
                    observations = {}
                    first._require_current_with_observations(observations)
                    with self.assertRaisesRegex(
                        RemoteFunctionToolUnavailable, "remote_tool_preparation_unavailable"
                    ):
                        changed._require_current_with_observations(observations)
                    self.assertEqual(read.call_count, 1)
            route = PreparedRemoteFunctionTool._require_route_current
            visited = []

            def changed_second_route(item):
                route(item)
                visited.append(item)
                if item is second:
                    raise ValueError("fixture changed second route")

            with patch.object(
                PreparedRemoteFunctionTool, "_require_route_current", changed_second_route
            ):
                observations = {}
                first._require_current_with_observations(observations)
                with self.assertRaises(RemoteFunctionToolUnavailable):
                    second._require_current_with_observations(observations)
            self.assertEqual(visited, [first, second])
        self.assertEqual(f.harness.events.list_events(), before)

        # A real later identical discovery may support a newer preparation;
        # its readiness witness is distinct even though both tools remain valid.
        with fault_server(
            f.http, lambda body, _: reply(body, {"tools": [tool("first"), tool("second")]})
        ):
            observed = f.catalog.discover(**f.command)
        self.assertEqual(observed.status, "observed")
        newer = prepare_function_tool_profile(**f.arguments()).remote_tools[1]
        self.assertNotEqual(first._readiness_revision, newer._readiness_revision)
        self.assertEqual(second.binding, newer.binding)
        before = f.harness.events.list_events()
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("Currentness used DNS")),
            patch.object(
                f.catalog,
                "_saved_binding_observation_at",
                wraps=f.catalog._saved_binding_observation_at,
            ) as read,
        ):
            observations = {}
            first._require_current_with_observations(observations)
            newer._require_current_with_observations(observations)
            self.assertEqual(read.call_count, 2)
            # The ordinary one-tool entry point never retains a group dictionary.
            read.reset_mock()
            first.require_current()
            first.require_current()
            self.assertEqual(read.call_count, 2)
            observations = {}
            first._require_current_with_observations(observations)
            asyncio.run(f.harness.mounted.stop())
            with self.assertRaises(RemoteFunctionToolUnavailable):
                second._require_current_with_observations(observations)
        self.assertEqual(f.harness.events.list_events(), before)

    def test_leaf_checkpoint_still_reads_freshly_and_rejects_intervening_revocation(self):
        f, live, gate = self.live_admission()
        catalog = live._profile.remote_tools[0]._catalog
        before = f.events()
        first = live._profile.remote_tools[0]
        boundary = gate._read_initial_boundary

        def revoke_after_boundary(scope, selected, *, phase):
            evidence = boundary(scope, selected, phase=phase)
            grants = ScopedPermissionGrantService(
                grants=phase.session.scoped_permissions,
                events=phase.session.events,
                transactions=phase.session.transactions,
            )
            grants.revoke_in_current_transaction(
                scope=scope,
                caller_plugin_id=live._binding.payload["agent_provider_plugin_id"],
                capability_name=first.binding.payload["capability_name"],
                risk_class=RiskClass(first.binding.payload["effective_policy"]["risk_floor"]),
                authority_scope_schema_id=first.authority_scope.schema_id,
                authority_scope_digest=first.authority_scope.digest,
                actor_id="fixture.operator",
            )
            return evidence

        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("Admission used DNS")),
            patch.object(gate, "_read_initial_boundary", revoke_after_boundary),
            patch.object(
                catalog,
                "_saved_binding_observation_at",
                wraps=catalog._saved_binding_observation_at,
            ) as read,
            patch.object(
                catalog,
                "_saved_run_source_observation_at",
                wraps=catalog._saved_run_source_observation_at,
            ) as run_read,
            self.assertRaisesRegex(FunctionToolAdmissionError, "tool_scoped_grant_required"),
            live._storage.write("fixture_revoke") as phase,
        ):
            gate.derive_requirements(phase=phase, scope=phase.scope)
        self.assertEqual((read.call_count, run_read.call_count), (1, 1))
        self.assertIsNone(gate._requirements)
        # The injected revocation and rejected derivation share the transaction;
        # nothing is published, and no subsequent effect can use a partial result.
        self.assertEqual(f.events(), before)
        with live._storage.read("fixture_moves") as phase:
            self.assertEqual(phase.session.runtime.list_moves_for_run(live._run.id), ())
        self.assertEqual(f.f.owner.harness.requests(), [])


class FunctionToolCurrentBindingFactsTests(unittest.TestCase):
    def setUp(self):
        self.binding = SequentialAgentRunBinding(function_session_binding())
        self.facts = require_function_tool_execution_facts(self.binding)
        live = object.__new__(FunctionToolRunCurrentness)
        live._selected = None
        live._binding, live._execution_facts = self.binding, self.facts
        live._thread, live._closed = current_thread(), Event()
        live._scope = Mock()
        live._storage = Mock(spec=RunStorage)
        live._run = SimpleNamespace(id=str(uuid4()))
        live._worker_generation = str(uuid4())
        self.live = live

    def current(self):
        return self.live._current_binding_digest("function_tool_session_binding_changed")

    def test_mutations_are_checked_again_including_boolean_integer_collision(self):
        original = self.binding.payload
        for name, mutate in (
            ("model", lambda value: value.update(model_id="changed")),
            ("settings", lambda value: value.update(agent_settings_revision=str(uuid4()))),
            ("boolean", lambda value: value["function_tool_bindings"][0].update(ordinal=True)),
        ):
            changed = to_json_compatible(original)
            mutate(changed)
            if name == "boolean":
                self.assertEqual(changed, original)
            try:
                object.__setattr__(self.binding, "payload", freeze_json_like(changed))
                with self.subTest(name=name):
                    try:
                        expected = self.binding.digest
                    except Exception as exc:
                        with self.assertRaises(type(exc)):
                            self.current()
                    else:
                        self.assertEqual(self.current(), expected)
                        self.assertNotEqual(expected, self.facts.binding_digest)
                        self.live._profile = object()
                        with self.assertRaisesRegex(
                            FunctionToolSessionUnavailable,
                            "^function_tool_session_binding_changed$",
                        ):
                            self.live._read_composition(None, (), phase=None)
            finally:
                object.__setattr__(self.binding, "payload", original)
            self.assertEqual(self.current(), self.facts.binding_digest)
        tools = original["function_tool_bindings"]
        backing = tools._values
        try:
            tools._values = ()
            with self.assertRaises(ValueError):
                self.current()
        finally:
            tools._values = backing
        self.assertEqual(self.current(), self.facts.binding_digest)

    def test_invalid_or_unreadable_payload_keeps_original_effect_uncertainty(self):
        original = self.binding.payload
        changed = to_json_compatible(original)
        changed["function_tool_bindings"][0]["ordinal"] = True
        for name, payload in (
            ("schema_invalid", freeze_json_like(changed)),
            ("not_json", object()),
        ):
            with self.subTest(kind=name):
                try:
                    object.__setattr__(self.binding, "payload", payload)
                    with self.assertRaises(ValueError):
                        _ = self.binding.digest
                    for effect in (
                        lambda **kwargs: self.live.model_effect_currentness(phase=None, **kwargs),
                        lambda **kwargs: self.live.native_tool_effect_currentness(
                            storage=self.live._storage,
                            role=currentness_module.SequentialMoveRole.WEB_SEARCH,
                            **kwargs,
                        ),
                    ):
                        self.assertEqual(
                            effect(
                                run_id=self.live._run.id,
                                move_id="move",
                                callback_ordinal=1,
                                binding_digest=self.facts.binding_digest,
                                worker_generation_id=self.live._worker_generation,
                            ),
                            "outcome_unknown",
                        )
                finally:
                    object.__setattr__(self.binding, "payload", original)
        # A failed fast inspection uses the original validator; it does not
        # convert an unavailable observation into a known authority change.
        with patch.object(
            currentness_module, "canonical_json_bytes", side_effect=RuntimeError("unavailable")
        ):
            self.assertEqual(self.current(), self.facts.binding_digest)

    def test_exact_types_and_cold_fact_authentication_remain_required(self):
        class ForeignBinding(SequentialAgentRunBinding):
            pass

        class ForeignFacts(FunctionToolExecutionFacts):
            __slots__ = ()

        class ForeignText(str):
            pass

        for foreign in (
            SimpleNamespace(payload=self.binding.payload, digest=self.facts.binding_digest),
            ForeignBinding(self.binding.payload),
        ):
            self.live._binding = foreign
            with (
                self.subTest(kind=type(foreign).__name__),
                self.assertRaises(FunctionToolSessionUnavailable),
            ):
                self.current()
        self.live._binding = self.binding
        for foreign in (
            tuple(self.facts),
            ForeignFacts(*self.facts),
            self.facts._replace(binding_bytes=bytearray(self.facts.binding_bytes)),
            self.facts._replace(binding_digest=ForeignText(self.facts.binding_digest)),
        ):
            self.live._execution_facts = foreign
            with (
                self.subTest(kind=type(foreign).__name__),
                self.assertRaises(FunctionToolSessionUnavailable),
            ):
                self.current()
        self.live._execution_facts = self.facts
        for forged in (
            self.facts._replace(binding_digest="sha256:" + "0" * 64),
            self.facts._replace(caller_plugin_id="foreign.plugin"),
            self.facts._replace(context_scope=self.facts.model_scope),
        ):
            # The real owner constructor authenticates all facts before retaining
            # them. The hot check never admits arbitrary replacement facts.
            with self.assertRaisesRegex(ValueError, "^function_tool_execution_facts_invalid$"):
                require_function_tool_execution_facts(self.binding, forged)

    def test_callback_affinity_keeps_thread_and_close_guards_metadata_join_stays_pure(self):
        errors = []

        def require_affinity():
            self.live._affinity(
                self.live._run.id, self.facts.binding_digest, self.live._worker_generation
            )

        def foreign():
            try:
                require_affinity()
            except FunctionToolSessionUnavailable:
                errors.append("denied")

        thread = Thread(target=foreign)
        thread.start()
        thread.join()
        self.assertEqual(errors, ["denied"])
        self.live.close()
        self.live._scope.revoke.assert_called_once()
        with self.assertRaisesRegex(
            FunctionToolSessionUnavailable, "^function_tool_session_unavailable$"
        ):
            require_affinity()
        # An already reserved cancellation publisher is allowed to use the
        # metadata-only reads on its own thread after callback closure. Its
        # private view, not the byte join, authenticates that custody.
        self.live._thread = object()
        self.assertEqual(self.current(), self.facts.binding_digest)
        self.live._profile = object()
        self.live._require_profile_configuration = Mock(
            side_effect=FunctionToolSessionUnavailable("function_tool_session_profile_changed")
        )
        with self.assertRaisesRegex(FunctionToolSessionUnavailable, "profile_changed"):
            self.live._read_composition(
                None, (), phase=None, connection=object(), cancellation=True
            )

    def test_four_owner_entries_use_one_current_snapshot_without_digest_revalidation(self):
        live, value = self.live, self.binding.payload
        provider_ids = (value["agent_provider_plugin_id"], value["model_provider_plugin_id"])
        live._profile = SimpleNamespace(
            record=SimpleNamespace(
                preset_id="preset",
                revision="revision",
                document=SimpleNamespace(function_tool_bindings=SimpleNamespace(bindings=())),
            ),
            image_generation=None,
            web_search=None,
            _host_tool_services=(),
            remote_tools=(),
            _manifests=tuple(SimpleNamespace(plugin_id=identity) for identity in provider_ids),
            agent=SimpleNamespace(generation=object()),
        )
        live._memory, live._authority = None, object()
        live._require_profile_configuration, live._require_model_grants = Mock(), Mock()
        live._computer = Mock()
        live._computer.inspect_fixture_computer_currentness.return_value = (
            currentness_module.SEQUENTIAL_EXECUTION_CURRENT
        )
        live._job = SimpleNamespace(
            id="job", payload={"invocation_id": "invocation", "plan_commitment": "plan"}
        )
        live._delegation = SimpleNamespace(delegation_id="delegation")
        live._selected = Mock()
        live._selected.composition.side_effect = lambda *args, **kwargs: (
            selected_currentness_module.SelectedFunctionToolCurrentness.composition(
                live._selected, *args, **kwargs
            )
        )
        live._session_id = "session"
        turn = SimpleNamespace(
            state=currentness_module.AgentSessionTurnState.RUNNING,
            selection=SimpleNamespace(
                preset_id="preset",
                preset_revision="revision",
                **{
                    key: value[key]
                    for key in (
                        "agent_provider_id",
                        "agent_provider_plugin_id",
                        "model_provider_id",
                        "model_provider_plugin_id",
                        "model_id",
                    )
                },
            ),
            execution_profile=value["execution_profile"],
            job_id="job",
            run_id=live._run.id,
            agent_run_invocation_id="invocation",
            attachments=(),
        )
        rows = SimpleNamespace(
            lifecycle=(
                SimpleNamespace(
                    event_type=currentness_module.FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE,
                    payload={
                        "agent_binding_digest": self.facts.binding_digest,
                        "host_generation_id": value["host_generation_id"],
                        "plan_commitment": "plan",
                    },
                ),
            ),
            challenge=SimpleNamespace(payload={"delegation_id": "delegation"}),
        )
        phase = SimpleNamespace(
            session=SimpleNamespace(runtime=Mock(), sequential_delegations=Mock()),
            scope=None,
        )
        phase.session.runtime.get_move.return_value = SimpleNamespace(
            id="move",
            run_id=live._run.id,
            sequence=1,
            move_type=currentness_module.SequentialMoveRole.MODEL_INFERENCE.move_type,
            state=currentness_module.MoveState.COMPLETED,
            payload={"binding_digest": self.facts.binding_digest},
        )
        phase.session.sequential_delegations.get_move_prefix.return_value = SimpleNamespace(
            delegation_id="delegation",
            move_count=1,
            last_move_id="move",
            last_move_state=currentness_module.MoveState.COMPLETED,
        )
        with (
            patch.object(
                SequentialAgentRunBinding,
                "digest",
                new_callable=PropertyMock,
                side_effect=AssertionError("hot digest revalidation"),
            ),
            patch.object(live._selected, "turn", return_value=rows),
            patch.object(currentness_module, "require_function_tool_turn", return_value=turn),
            patch.object(selected_currentness_module, "_require_typed_authorizations"),
            patch.object(
                currentness_module,
                "canonical_json_bytes",
                wraps=currentness_module.canonical_json_bytes,
            ) as encoded,
        ):
            for name, invoke in (
                ("composition", lambda: live._read_composition(live._delegation, (), phase=phase)),
                ("turn", lambda: live._read_turn_claim(phase=phase)),
                (
                    "affinity",
                    lambda: live._affinity(
                        live._run.id, self.facts.binding_digest, live._worker_generation
                    ),
                ),
                (
                    "move",
                    lambda: live._model_move(
                        "move", 1, currentness_module.MoveState.COMPLETED, phase=phase
                    ),
                ),
            ):
                with self.subTest(entry=name):
                    encoded.reset_mock()
                    invoke()
                    self.assertEqual(encoded.call_count, 1)
        self.assertEqual(live._require_profile_configuration.call_count, 2)
        live._require_model_grants.assert_called_once()
        live._computer.inspect_fixture_computer_currentness.assert_called_once()

    def test_matching_payload_does_not_suppress_live_profile_failure(self):
        self.live._profile = object()
        self.live._require_profile_configuration = Mock(
            side_effect=FunctionToolSessionUnavailable("function_tool_session_profile_changed")
        )
        with self.assertRaisesRegex(FunctionToolSessionUnavailable, "profile_changed"):
            self.live._read_composition(None, (), phase=None)
