"""Published configuration stays fixed while canonical runtime eligibility remains live."""

from __future__ import annotations

import asyncio
import json
import shutil
import unittest
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event
from unittest.mock import patch

from branespace.app.runtime.plugins.artifacts import verify_plugin_runtime_artifact_stage
from branespace.app.runtime.plugins.snapshot_imports import (
    RuntimeArtifactModuleLoader,
)
from branespace.app.services.agents.tools.native.provider_options import (
    resolve_agent_tool_provider_option,
)
from branespace.app.services.agents.tools.preparation import model as model_module
from branespace.app.services.agents.tools.preparation import profile as profile_module
from branespace.app.services.agents.tools.preparation.profile import (
    FunctionToolProfileUnavailable,
    prepare_function_tool_profile,
)
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.runtime import (
    ModelProviderOptionsResolverReference,
    PluginRuntimeLoadState,
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.extensions.runtime.facets.agent_tool_facets import (
    AgentToolProviderOptionsResolverReference,
)
from branespace.app.services.extensions.runtime.loading import runtime_loading
from branespace.app.services.extensions.runtime.loading.health import (
    RUNTIME_SOURCE_UNCERTAIN_REASON,
    runtime_admission_unavailable_reason,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.tools.capabilities.web_search import (
    WEB_SEARCH_CONTRACT_DIGEST,
    WEB_SEARCH_CONTRACT_ID,
)
from tests.integration.agents.function_tool_preparation.profiles import test_preparation as fixture
from tests.integration.agents.function_tools.profiles import test_tool_options as options_fixture
from tests.support.extensions.contract_sidecars import base_manifest_data
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tools.repository.repository_paths import REPOSITORY_ROOT


class FunctionToolRuntimeObservationTests(unittest.TestCase):
    def harness(self, *, native=True):
        return fixture.FunctionToolProfilePreparationTests.harness(self, native=native)

    def arguments(self, harness):
        return fixture.FunctionToolProfilePreparationTests.arguments(self, harness)

    def test_unrelated_commit_during_cold_profile_read_allows_web_and_image_roles(self):
        from branespace.app.runtime.storage.selection import select_core_storage

        harness = self.harness()
        # Let this disposable store commit while the profile holds its snapshot.
        mode = harness.connection.execute("PRAGMA journal_mode=WAL").fetchone()[0]
        self.assertEqual(mode, "wal")
        self.enterContext(
            patch("branespace.data_layer.sqlite.database.manager.DATABASE_JOURNAL_MODE", "WAL")
        )
        selected = self.enterContext(select_core_storage(harness.home))
        writer = selected.conversation_storage()
        read_profile = profile_module.read_active_profile
        commits = []

        def background_write():
            with writer.session() as session, session.transaction():
                return session.events.append(
                    event_type="fixture.concurrent", source="fixture", actor_id=None, payload={}
                )

        def read_then_commit(*args, **kwargs):
            record = read_profile(*args, **kwargs)
            if not commits:
                commits.append(executor.submit(background_write).result(timeout=5))
            return record

        with (
            ThreadPoolExecutor(max_workers=1) as executor,
            patch.object(profile_module, "read_active_profile", read_then_commit),
            patch.object(
                profile_module,
                "prepare_function_tool_model",
                wraps=profile_module.prepare_function_tool_model,
            ) as model,
        ):
            prepared = prepare_function_tool_profile(**self.arguments(harness))
            prepared.require_current()
        self.assertEqual(len(commits), 1)
        model.assert_called_once()
        self.assertIsNotNone(prepared.web_search)
        self.assertIsNotNone(prepared.image_generation)
        self.assertEqual(harness.requests(), [])

    def test_real_writer_fences_preparation_before_commit_and_until_settlement(self):
        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )

        harness = self.harness()
        profile = prepare_function_tool_profile(**self.arguments(harness))
        before_commit, commit_allowed, after_commit, settle_allowed = (Event() for _ in range(4))
        from branespace.app.runtime.storage.selection import select_core_storage

        with PreparationObservations.for_profile(profile) as owner:
            # Independent selection of this same store must fence the original
            # reader before COMMIT and until cleanup/notification settlement.
            writer_selection = self.enterContext(select_core_storage(harness.home))
            writer_provider = writer_selection.conversation_storage()
            changes, reads = owner.provider.local_changes, []
            self.assertIs(writer_provider.local_changes, changes)

            def read(session):
                reads.append(True)
                return session.events.head_sequence()

            def stage():
                with owner.stage() as current:
                    return current.answer(
                        "fixture_head", dependencies=(), read=read, require_local=lambda _: None
                    )

            original_settle = changes.settle

            def settle(*args, **kwargs):
                after_commit.set()
                if not settle_allowed.wait(5):
                    raise AssertionError("Writer settlement was not released")
                return original_settle(*args, **kwargs)

            def write():
                with writer_provider.session() as session, session.transaction():
                    session.events.append(
                        event_type="fixture.concurrent", source="fixture", actor_id=None, payload={}
                    )
                    before_commit.set()
                    if not commit_allowed.wait(5):
                        raise AssertionError("Writer commit was not released")

            first = stage()
            self.assertEqual(stage(), first)
            self.assertEqual(len(reads), 1)
            with (
                ThreadPoolExecutor(max_workers=1) as executor,
                patch.object(changes, "settle", settle),
            ):
                pending = executor.submit(write)
                try:
                    self.assertTrue(before_commit.wait(5))
                    self.assertEqual(stage(), first)
                    self.assertEqual(len(reads), 2)
                    self.assertEqual(owner._answers, {})
                    commit_allowed.set()
                    self.assertTrue(after_commit.wait(5))
                    self.assertGreater(stage(), first)
                    self.assertEqual(len(reads), 3)
                    self.assertEqual(owner._answers, {})
                finally:
                    commit_allowed.set()
                    settle_allowed.set()
                pending.result(timeout=5)
            self.assertGreater(stage(), first)
            self.assertEqual(len(reads), 4)
            stage()
            self.assertEqual(len(reads), 4)

    def test_cached_profile_and_host_runtime_still_read_stored_cancellation(self):
        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )
        from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
            _retain_published_runtime_participant,
        )

        harness = self.harness()
        arguments = self.arguments(harness)
        prepared = prepare_function_tool_profile(**arguments)
        checked = []

        def cancelled(session):
            session.require_coherent_read()
            checked.append(True)
            if session.events.list_events_by_type(event_types=("fixture.cancelled",), limit=1):
                raise RuntimeError("fixture cancelled")

        warm = prepare_function_tool_profile(**arguments, _read_cancellation=cancelled)
        self.assertIs(warm._configuration, prepared._configuration)
        runtime = warm.agent.generation
        participant = _retain_published_runtime_participant(
            home=warm.home,
            plugin_source_roots=warm.source_roots,
            runtime_snapshot=runtime,
            mounted_runtime=harness.mounted,
            selected_plugin_ids=(warm.record.document.agent_provider_plugin_id,),
        )
        with PreparationObservations.for_profile(warm, read_cancellation=cancelled) as owner:
            with owner.host_runtime((participant,)):
                pass
            before = len(checked)
            with owner.host_runtime((participant,)):
                pass
            self.assertGreater(len(checked), before)
            with owner.provider.session() as session, session.transaction():
                session.events.append(
                    event_type="fixture.cancelled", actor_id=None, source="fixture", payload={}
                )
            with (
                self.assertRaisesRegex(RuntimeError, "fixture cancelled"),
                owner.host_runtime((participant,)),
            ):
                self.fail("Cancelled preparation reached its provider callback")

    def test_preparation_proves_each_stage_and_never_expires_unchanged_facts(self):
        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )
        from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
            _retain_published_runtime_participant,
        )
        from branespace.data_layer.transactions.connections import StorageVisitCounter

        harness = self.harness()
        profile = prepare_function_tool_profile(**self.arguments(harness))
        runtime = profile.agent.generation
        inputs = dict(
            home=profile.home, plugin_source_roots=profile.source_roots, runtime_snapshot=runtime
        )
        first = _retain_published_runtime_participant(
            **inputs,
            mounted_runtime=harness.mounted,
            selected_plugin_ids=(profile.record.document.agent_provider_plugin_id,),
        )
        second = _retain_published_runtime_participant(
            **inputs,
            mounted_runtime=harness.mounted,
            selected_plugin_ids=(
                profile.record.document.model_provider_plugin_id,
                "ai.fixture.native",
            ),
        )
        counter = StorageVisitCounter()
        with (
            PreparationObservations.for_profile(profile) as owner,
            counter.capture(),
            patch(
                "branespace.app.services.agents.tools.preparation.observations.monotonic",
                return_value=10.0,
            ) as clock,
        ):
            with owner.stage() as stage:
                stage.runtime_namespace(runtime._publication_metadata)
                self.assertEqual(
                    stage.session.agent_profile_presets.get(profile.record.preset_id),
                    profile.record,
                )
            for participants in ((first,), (second,), (first, second)):
                with owner.host_runtime(participants) as observed:
                    for participant in participants:
                        participant._require_current(**inputs, runtime_observation=observed)
            self.assertEqual(counter.snapshot()["visits"], 4)
            changes = owner.provider.local_changes
            # Even a precise, unrelated write cannot extend this whole-namespace answer.
            changes.settle(
                changes.begin(), outcome="committed", dependencies=(("profile", "other"),)
            )
            with owner.host_runtime((second,)) as observed:
                second._require_current(**inputs, runtime_observation=observed)
            self.assertEqual(counter.snapshot()["visits"], 5)
            clock.return_value = 20.0
            with owner.host_runtime((first, second)) as observed:
                first._require_current(**inputs, runtime_observation=observed)
            self.assertEqual(counter.snapshot()["visits"], 6)
            with self.assertRaises(ValueError):
                first._require_current(**inputs, runtime_observation=observed)
        with self.assertRaises(ValueError), owner.host_runtime((first,)):
            pass

    def test_explicit_prompt_discard_retires_metadata_in_an_open_host_scope(self):
        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )
        from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
            _retain_published_runtime_participant,
        )

        harness = self.harness()
        profile = prepare_function_tool_profile(**self.arguments(harness))
        participant = _retain_published_runtime_participant(
            home=profile.home,
            plugin_source_roots=profile.source_roots,
            runtime_snapshot=profile.agent.generation,
            mounted_runtime=harness.mounted,
            selected_plugin_ids=(profile.record.document.agent_provider_plugin_id,),
        )
        with (
            PreparationObservations.for_profile(profile) as owner,
            self.assertRaisesRegex(ValueError, "observation_discarded"),
            owner.host_runtime((participant,)) as observed,
        ):
            self.assertEqual(
                observed.checked_metadata(self, (), lambda: "before wait"), "before wait"
            )
            owner.discard_prompt_facts()
            observed.checked_metadata(self, (), self.fail)
            self.fail("Runtime metadata survived the prompt discard")

    def test_invalidation_during_host_scope_refreshes_without_restarting_preparation(self):
        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )
        from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
            _retain_published_runtime_participant,
        )
        from branespace.data_layer.transactions.connections import StorageVisitCounter

        harness = self.harness()
        profile = prepare_function_tool_profile(**self.arguments(harness))
        inputs = dict(
            home=profile.home,
            plugin_source_roots=profile.source_roots,
            runtime_snapshot=profile.agent.generation,
        )
        participant = _retain_published_runtime_participant(
            **inputs,
            mounted_runtime=harness.mounted,
            selected_plugin_ids=(profile.record.document.agent_provider_plugin_id,),
        )
        counter = StorageVisitCounter()
        with (
            PreparationObservations.for_profile(profile) as owner,
            counter.capture(),
            patch(
                "branespace.app.services.agents.tools.preparation.observations.monotonic",
                return_value=10.0,
            ) as clock,
        ):
            with owner.host_runtime((participant,)) as observed:
                participant._require_current(**inputs, runtime_observation=observed)
                self.assertEqual(counter.snapshot()["visits"], 1)
                changes = owner.provider.local_changes
                changes.settle(changes.begin(), outcome="committed", dependencies=None)
                participant._require_current(**inputs, runtime_observation=observed)
                self.assertEqual(counter.snapshot()["visits"], 2)
                participant._require_current(**inputs, runtime_observation=observed)
                self.assertEqual(counter.snapshot()["visits"], 2)
                clock.return_value = 20.0
                participant._require_current(**inputs, runtime_observation=observed)
                self.assertEqual(counter.snapshot()["visits"], 2)
            self.assertEqual(counter.snapshot()["visits"], 2)
            with owner.host_runtime((participant,)) as observed:
                pending = changes.begin()
                try:
                    for count in (4, 5):
                        participant._require_current(**inputs, runtime_observation=observed)
                        self.assertEqual(counter.snapshot()["visits"], count)
                finally:
                    changes.settle(pending, outcome="rolled_back")
                participant._require_current(**inputs, runtime_observation=observed)
                self.assertEqual(counter.snapshot()["visits"], 6)
            self.assertEqual(counter.snapshot()["visits"], 6)

    def test_new_host_participants_join_the_existing_publication_cut(self):
        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )
        from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
            _retain_published_runtime_participant,
        )
        from branespace.data_layer.transactions.connections import StorageVisitCounter

        harness = self.harness()
        profile = prepare_function_tool_profile(**self.arguments(harness))
        inputs = dict(
            home=profile.home,
            plugin_source_roots=profile.source_roots,
            runtime_snapshot=profile.agent.generation,
        )

        def participant(plugin):
            return _retain_published_runtime_participant(
                **inputs, mounted_runtime=harness.mounted, selected_plugin_ids=(plugin,)
            )

        first = participant(profile.record.document.agent_provider_plugin_id)
        counter = StorageVisitCounter()
        cancelled = []
        with (
            PreparationObservations.for_profile(
                profile, read_cancellation=lambda session: cancelled.append(session)
            ) as owner,
            counter.capture(),
        ):
            with owner.host_runtime((first,)) as outer:
                second = participant("ai.fixture.native")
                third = participant(profile.record.document.model_provider_plugin_id)
                for members in ((first, second), (third,), (first, second, third)):
                    with owner.host_runtime(members) as observed:
                        self.assertIs(observed, outer)
                        for member in members:
                            member._require_current(**inputs, runtime_observation=observed)
                self.assertEqual(counter.snapshot()["visits"], 1)
                self.assertEqual(len(cancelled), 1)
                changes = owner.provider.local_changes
                changes.settle(changes.begin(), outcome="committed", dependencies=None)
                second._require_current(**inputs, runtime_observation=outer)
                self.assertEqual(counter.snapshot()["visits"], 2)
                self.assertEqual(len(cancelled), 2)
            with self.assertRaises(ValueError):
                second._require_current(**inputs, runtime_observation=outer)
            with owner.host_runtime((second,)):
                pass
            self.assertEqual(counter.snapshot()["visits"], 3)
            self.assertEqual(len(cancelled), 3)

    def test_memory_role_preparation_joins_host_reads_but_keeps_pin_callback_reads(self):
        from branespace.app.services.agents.sessions.runtime import function_tool_preparation
        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )
        from branespace.data_layer.transactions.connections import StorageVisitCounter
        from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
            SequentialAgentRunMemoryMode,
        )
        from tests.integration.agents.function_tool_preparation.coordinators.test_memory import (
            install_memory,
        )
        from tests.support.memory.operations import operation_plans as memory

        harness = self.harness()
        install_memory(harness)
        fixture.FunctionToolProfilePreparationTests.replace_profile(
            self,
            harness,
            memory_mode=SequentialAgentRunMemoryMode.BOUND,
            memory_plugin_id=memory.PROVIDER_ONE_PLUGIN_ID,
            memory_recall_provider_id=memory._provider_id(1, "recall"),
            memory_observe_provider_id=memory._provider_id(1, "observe"),
            memory_scope_id="fixture.memory.scope.v1",
        )
        prepare = function_tool_preparation._prepare_sequential_bound_memory
        stage = PreparationObservations.stage
        captures = []

        def captured(**values):
            counter, stages = StorageVisitCounter(), []

            @contextmanager
            def observed(owner, **selectors):
                stages.append(True)
                with stage(owner, **selectors) as current:
                    yield current

            with counter.capture(), patch.object(PreparationObservations, "stage", observed):
                result = prepare(**values)
            captures.append((counter.snapshot()["visits"], len(stages)))
            return result

        with patch.object(function_tool_preparation, "_prepare_sequential_bound_memory", captured):
            roles = self.enterContext(
                function_tool_preparation.prepare_function_tool_cli_roles(
                    **self.arguments(harness),
                    predicate_count=1,
                    computer_allowance=1,
                    delegation_lifetime_seconds=600,
                )
            )
        self.assertIsNotNone(roles.memory)
        self.assertEqual(len(captures), 1)
        visits, stages = captures[0]
        self.assertLessEqual(stages, 2, captures)
        # The two resolver callbacks retain their own before/after currentness
        # and admitted corpus reads. Pure host handoffs share the outer cut.
        self.assertLessEqual(visits, 9, captures)

    def test_host_scope_refresh_still_rejects_revoked_participant(self):
        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )
        from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
            _retain_published_runtime_participant,
        )

        harness = self.harness()
        profile = prepare_function_tool_profile(**self.arguments(harness))
        inputs = dict(
            home=profile.home,
            plugin_source_roots=profile.source_roots,
            runtime_snapshot=profile.agent.generation,
        )
        first = _retain_published_runtime_participant(
            **inputs,
            mounted_runtime=harness.mounted,
            selected_plugin_ids=(profile.record.document.agent_provider_plugin_id,),
        )
        participant = _retain_published_runtime_participant(
            **inputs, mounted_runtime=harness.mounted, selected_plugin_ids=("ai.fixture.native",)
        )
        with (
            PreparationObservations.for_profile(profile) as owner,
            self.assertRaises(ValueError),
            owner.host_runtime((first,)),
            owner.host_runtime((participant,)) as observed,
        ):
            participant._require_current(**inputs, runtime_observation=observed)
            disable_plugin(
                home=harness.home,
                plugin_id="ai.fixture.native",
                plugin_source_roots=(harness.root,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=owner.provider,
            )
            participant._require_current(**inputs, runtime_observation=observed)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_enrolled_host_participant_reads_foreign_revocation_at_callback_exit(self):
        import subprocess
        import sys

        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )
        from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
            _retain_published_runtime_participant,
        )

        harness = self.harness()
        profile = prepare_function_tool_profile(**self.arguments(harness))
        inputs = dict(
            home=profile.home,
            plugin_source_roots=profile.source_roots,
            runtime_snapshot=profile.agent.generation,
        )
        first = _retain_published_runtime_participant(
            **inputs,
            mounted_runtime=harness.mounted,
            selected_plugin_ids=(profile.record.document.agent_provider_plugin_id,),
        )
        participant = _retain_published_runtime_participant(
            **inputs, mounted_runtime=harness.mounted, selected_plugin_ids=("ai.fixture.native",)
        )
        with (
            PreparationObservations.for_profile(profile) as owner,
            self.assertRaises(ValueError),
            owner.host_runtime((first,)),
        ):
            with owner.host_runtime((participant,)):
                pass
            subprocess.run(
                (
                    sys.executable,
                    "-c",
                    """
from pathlib import Path
import sys
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
with select_core_storage(Path(sys.argv[1])) as selected:
    disable_plugin(home=Path(sys.argv[1]), plugin_id='ai.fixture.native',
        plugin_source_roots=(Path(sys.argv[2]),), command_origin='local.cli',
        storage_provider=selected.conversation_storage())
""",
                    str(harness.home),
                    str(harness.root),
                ),
                check=True,
                capture_output=True,
                timeout=15,
            )
            # The callback edge deliberately gets no host observation. It must
            # observe another process's commit, even while the host cut is open.
            participant._require_current(**inputs)
        self.assertEqual(harness.requests(), [])

    def test_host_scope_refresh_failure_closes_preparation(self):
        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )
        from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
            _retain_published_runtime_participant,
        )

        harness = self.harness()
        profile = prepare_function_tool_profile(**self.arguments(harness))
        inputs = dict(
            home=profile.home,
            plugin_source_roots=profile.source_roots,
            runtime_snapshot=profile.agent.generation,
        )
        participant = _retain_published_runtime_participant(
            **inputs, mounted_runtime=harness.mounted, selected_plugin_ids=("ai.fixture.native",)
        )
        with PreparationObservations.for_profile(profile) as owner:
            with (
                self.assertRaisesRegex(ValueError, "read refused"),
                owner.host_runtime((participant,)) as observed,
            ):
                changes = owner.provider.local_changes
                changes.settle(changes.begin(), outcome="committed", dependencies=None)
                with patch.object(
                    type(owner.provider), "phase_session", side_effect=ValueError("read refused")
                ):
                    participant._require_current(**inputs, runtime_observation=observed)
            with self.assertRaises(ValueError):
                owner.require_open()

    @contextmanager
    def without_runtime_registration(self):
        # These fixture callbacks need no lazy imports. Other providers may
        # legitimately import verified helpers inside an admitted callback.
        with (
            patch.object(
                RuntimeArtifactModuleLoader,
                "exec_module",
                side_effect=AssertionError("Currentness imported plugin code"),
            ) as imported,
            patch.object(
                runtime_loading,
                "run_runtime_entrypoint",
                side_effect=AssertionError("Currentness ran plugin registration"),
            ) as registered,
        ):
            try:
                yield
            finally:
                imported.assert_not_called()
                registered.assert_not_called()

    def test_cold_options_compile_once_while_direct_inspection_remains_live(self):
        harness = self.harness()
        runtime = harness.mounted.loading_result
        before = harness.events.list_events()
        native_query = AgentToolProviderOptionsResolverReference.resolve
        model_query = ModelProviderOptionsResolverReference.resolve
        native_queries, model_queries = [], []

        def native_options(resolver, query, context):
            self.assertTrue(
                any(
                    resolver.resolver is item.resolver
                    and (
                        resolver.provider_id,
                        resolver.provider_plugin_id,
                        resolver.capability_name,
                    )
                    == (item.provider_id, item.provider_plugin_id, item.capability_name)
                    for item in runtime.agent_tool_provider_option_resolvers
                )
            )
            native_queries.append(resolver.capability_name)
            return native_query(resolver, query, context)

        def model_options(resolver, query, context):
            self.assertTrue(
                any(
                    resolver.resolver is item.resolver
                    and (
                        resolver.provider_id,
                        resolver.provider_plugin_id,
                        resolver.capability_name,
                    )
                    == (item.provider_id, item.provider_plugin_id, item.capability_name)
                    for item in runtime.model_provider_option_resolvers
                )
            )
            model_queries.append(resolver.provider_id)
            return model_query(resolver, query, context)

        with (
            self.without_runtime_registration(),
            patch.object(AgentToolProviderOptionsResolverReference, "resolve", new=native_options),
            patch.object(ModelProviderOptionsResolverReference, "resolve", new=model_options),
        ):
            prepared = prepare_function_tool_profile(**self.arguments(harness))
            self.assertIs(prepared.agent.generation, runtime)
            first_model_queries = len(model_queries)
            self.assertGreater(first_model_queries, 0)
            prepared.require_current()
            self.assertEqual(len(model_queries), first_model_queries)
            self.assertEqual(Counter(native_queries), {"image.generate": 1, "web.search": 1})
            harness.native_control.write_text("unavailable")
            direct_options = dict(
                home=harness.home,
                plugin_source_roots=(harness.root,),
                mounted_runtime=harness.mounted,
                capability_name="image.generate",
                provider_id="ai.fixture.native.image_generate",
                provider_plugin_id="ai.fixture.native",
                model_id="fixture.native",
            )
            try:
                prepared.require_current()
                self.assertEqual(len(model_queries), first_model_queries)
                self.assertEqual(Counter(native_queries), {"image.generate": 1, "web.search": 1})
                self.assertIsNone(resolve_agent_tool_provider_option(**direct_options))
            finally:
                harness.native_control.write_text("available")
            self.assertIsNotNone(resolve_agent_tool_provider_option(**direct_options))
            self.assertEqual(Counter(native_queries), {"image.generate": 3, "web.search": 1})
            prepared.require_current()
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_retained_profile_checks_reuse_configuration_without_model_callbacks(self):
        harness = self.harness(native=False)
        prepared = prepare_function_tool_profile(**self.arguments(harness))
        retained_model = prepared.agent.model
        before = harness.events.list_events()
        with (
            patch.object(
                profile_module, "_prepare", side_effect=AssertionError("Profile rebuilt")
            ) as rebuilt,
            patch.object(
                model_module,
                "resolve_model_provider_option",
                side_effect=AssertionError("Model options rerun"),
            ) as options,
        ):
            prepared.require_current()
            prepared.require_current()
            rebuilt.assert_not_called()
            options.assert_not_called()
        with patch.object(
            model_module,
            "resolve_model_provider_option",
            side_effect=AssertionError("Warm acquisition reran model options"),
        ) as options:
            current = prepare_function_tool_profile(**self.arguments(harness))
            options.assert_not_called()
        self.assertIs(prepared.agent.model, retained_model)
        self.assertEqual(current.agent.model, retained_model)
        self.assertIsNot(current.agent.model, retained_model)
        self.assertIsNot(
            current.agent.model.authority_scope.payload, retained_model.authority_scope.payload
        )
        self.assertIsNot(current.agent.model.binding_context, retained_model.binding_context)
        self.assertIs(current.agent.model.handler, retained_model.handler)
        self.assertIsNone(prepared.image_generation)
        self.assertIsNone(prepared.web_search)
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_next_checkpoint_detects_disabled_native_plugin(self):
        harness = self.harness()
        before = harness.events.list_events()
        with self.without_runtime_registration():
            prepared = prepare_function_tool_profile(**self.arguments(harness))
            self.assertIsNotNone(prepared.image_generation)
            self.assertIsNotNone(prepared.web_search)
            self.assertEqual(len(prepared.projections), 1)
            prepared.require_current()
        self.assertEqual(harness.events.list_events(), before)

        disable_plugin(
            home=harness.home,
            plugin_id="ai.fixture.native",
            plugin_source_roots=(harness.root,),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        with self.without_runtime_registration(), self.assertRaises(FunctionToolProfileUnavailable):
            prepared.require_current()
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_native_disable_during_cold_option_callback_prevents_publication(self):
        harness = self.harness()
        original = AgentToolProviderOptionsResolverReference.resolve
        disabled = []

        def disable_after_options(resolver, query, context):
            result = original(resolver, query, context)
            if resolver.provider_id == "ai.fixture.native.image_generate" and not disabled:
                disable_plugin(
                    home=harness.home,
                    plugin_id="ai.fixture.native",
                    plugin_source_roots=(harness.root,),
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
                disabled.append(resolver.provider_id)
            return result

        with (
            self.without_runtime_registration(),
            patch.object(
                AgentToolProviderOptionsResolverReference, "resolve", new=disable_after_options
            ),
            self.assertRaises(FunctionToolProfileUnavailable),
        ):
            prepare_function_tool_profile(**self.arguments(harness))
        self.assertEqual(disabled, ["ai.fixture.native.image_generate"])
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_forged_retained_binding_cannot_change_the_immutable_configuration(self):
        harness = self.harness()
        prepared = prepare_function_tool_profile(**self.arguments(harness))
        before = harness.events.list_events()
        binding = prepared.agent.model.binding_context
        original_digest = binding.binding_digest
        try:
            # Explicit consumer forgery, not a settings update: this frozen
            # dataclass still has an accessible instance dictionary.
            binding.__dict__["binding_digest"] = "sha256:" + "0" * 64
            with (
                self.without_runtime_registration(),
                patch.object(
                    AgentToolProviderOptionsResolverReference,
                    "resolve",
                    side_effect=AssertionError("Warm checks invoked options"),
                ) as options,
            ):
                with self.assertRaises(FunctionToolProfileUnavailable):
                    prepared.require_current()
                current = prepare_function_tool_profile(**self.arguments(harness))
                self.assertEqual(
                    current.agent.model.binding_context.binding_digest, original_digest
                )
                self.assertIsNot(current.agent.model.binding_context, binding)
                current.require_current()
                options.assert_not_called()
        finally:
            binding.__dict__["binding_digest"] = original_digest
        prepared.require_current()
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_new_loading_rejects_source_collision_while_published_route_stays_current(self):
        harness = self.harness()
        prepared = prepare_function_tool_profile(**self.arguments(harness))
        manifest = base_manifest_data(
            plugin_id="ai.fixture.unselected_collision",
            plugin_type="feature",
            entrypoints={},
            capabilities={"provides": [], "requires": []},
        )
        for name in ("unselected-first", "unselected-second"):
            folder = harness.root / name
            folder.mkdir()
            (folder / "plugin.json").write_text(json.dumps(manifest))
        before = harness.events.list_events()
        with self.without_runtime_registration():
            prepared.require_current()
        replacement = load_plugin_runtime_providers(
            home=harness.home, plugin_source_roots=(harness.root,)
        )
        self.assertEqual(replacement.source_conflict_count, 1)
        self.assertEqual(
            runtime_admission_unavailable_reason(replacement, caller_plugin_id=None),
            RUNTIME_SOURCE_UNCERTAIN_REASON,
        )
        prepared.require_current()
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_changed_source_and_staged_bytes_preserve_publication_but_new_loading_rejects(self):
        harness = self.harness()
        prepared = prepare_function_tool_profile(**self.arguments(harness))
        before = harness.events.list_events()
        manifest_path = harness.root / "ai.fixture.native" / "plugin.json"
        manifest = json.loads(manifest_path.read_text())
        package_path = harness.root / "core.tools" / "plugin.json"
        package = json.loads(package_path.read_text())
        selected = next(
            item
            for item in package["capabilities"]["contracts"]
            if item["contract_id"] == "image.generate.v2"
        )
        selected["semantic_profile"]["document"] += "\nChanged fixture contract."
        stage = verify_plugin_runtime_artifact_stage(
            app_home=harness.home,
            plugin_id="ai.fixture.native",
            runtime_artifact_revision=prepared.image_generation.resolved.activation.runtime_artifact_revision,
        )
        executed = harness.home / "tampered-runtime-executed"
        tampered_runtime = (
            "from pathlib import Path\n"
            f"Path({str(executed)!r}).write_text('executed')\n"
            "raise RuntimeError('changed fixture')\n"
        ).encode()
        for kind, path, replacement in (
            ("manifest", manifest_path, json.dumps(manifest | {"name": "Changed source"}).encode()),
            ("package", package_path, json.dumps(package).encode()),
            (
                "artifact",
                stage.root_path / "runtime.py",
                tampered_runtime,
            ),
        ):
            original, mode = path.read_bytes(), path.stat().st_mode & 0o777
            with self.subTest(kind=kind):
                try:
                    path.chmod(0o600)
                    path.write_bytes(replacement)
                    path.chmod(mode)
                    with self.without_runtime_registration():
                        prepared.require_current()
                    replacement_runtime = load_plugin_runtime_providers(
                        home=harness.home, plugin_source_roots=(harness.root,)
                    )
                    selected_plugin = (
                        "ai.branespace.core.tools" if kind == "package" else "ai.fixture.native"
                    )
                    selected_result = next(
                        item
                        for item in replacement_runtime.plugin_results
                        if item.plugin_id == selected_plugin
                    )
                    self.assertIs(
                        selected_result.state,
                        PluginRuntimeLoadState.FAILED_IMPORT
                        if kind == "artifact"
                        else PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED,
                    )
                    self.assertFalse(executed.exists(), "New loading executed unverified bytes")
                    prepared.require_current()
                finally:
                    path.chmod(0o600)
                    path.write_bytes(original)
                    path.chmod(mode)
        with self.without_runtime_registration():
            prepared.require_current()
        after = harness.events.list_events()
        self.assertEqual(after[: len(before)], before)
        failures = after[len(before) :]
        self.assertTrue(failures)
        self.assertTrue(
            all(event.event_type == "core.operational_failure.observed" for event in failures)
        )
        self.assertTrue(
            all(
                event.payload["observation"]["diagnostic_code"] == "plugin_unavailable"
                for event in failures
            )
        )
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_malformed_new_source_blocks_new_admission_without_changing_publication(self):
        harness = self.harness()
        prepared = prepare_function_tool_profile(**self.arguments(harness))
        folder = harness.root / "unselected-malformed"
        folder.mkdir()
        (folder / "plugin.json").write_text("{not valid JSON")
        before = harness.events.list_events()
        with self.without_runtime_registration():
            prepared.require_current()
        replacement = load_plugin_runtime_providers(
            home=harness.home, plugin_source_roots=(harness.root,)
        )
        self.assertEqual(replacement.source_error_count, 1)
        self.assertEqual(
            runtime_admission_unavailable_reason(replacement, caller_plugin_id=None),
            RUNTIME_SOURCE_UNCERTAIN_REASON,
        )
        prepared.require_current()
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_unrelated_failed_registration_does_not_disable_valid_mounted_route(self):
        harness = self.harness()
        plugin_id = "ai.fixture.unrelated_invalid"
        manifest = base_manifest_data(
            plugin_id=plugin_id,
            plugin_type="provider",
            entrypoints={"python": "runtime:register"},
            capabilities={"provides": [], "requires": []},
        )
        manifest["runtime_artifacts"] = ["runtime.py"]
        options_fixture._install(
            harness.root,
            harness.home,
            plugin_id,
            manifest,
            "def register(context):\n    raise ValueError('invalid fixture registration')\n",
        )
        asyncio.run(harness.mounted.stop())
        runtime = load_plugin_runtime_providers(
            home=harness.home, plugin_source_roots=(harness.root,)
        )
        failures = tuple(item for item in runtime.plugin_results if item.plugin_id == plugin_id)
        self.assertEqual(len(failures), 1)
        self.assertIs(failures[0].state, PluginRuntimeLoadState.FAILED_ENTRYPOINT)
        harness.mounted = mount_plugin_runtime(
            home=harness.home, source_roots=(harness.root,), loading_result=runtime
        )
        before = harness.events.list_events()
        with self.without_runtime_registration():
            prepared = prepare_function_tool_profile(**self.arguments(harness))
            prepared.require_current()
        self.assertIs(prepared.agent.generation, runtime)
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())

    def test_mounted_registration_capture_is_not_replaced_by_a_new_unpublished_runtime(self):
        harness = self.harness(native=False)
        shutil.copytree(REPOSITORY_ROOT / "plugins" / "core.tools", harness.root / "core.tools")
        install_enable_activate_plugin(harness.home, "ai.branespace.core.tools", harness.root)
        plugin_id, provider_id = "ai.fixture.captured_native", "ai.fixture.captured_native.search"
        claim = {
            "steward_plugin_id": "ai.branespace.core.tools",
            "contract_id": WEB_SEARCH_CONTRACT_ID,
            "contract_digest": WEB_SEARCH_CONTRACT_DIGEST,
        }
        manifest = base_manifest_data(
            plugin_id=plugin_id,
            plugin_type="provider",
            entrypoints={"python": "runtime:register"},
            capabilities={
                "provides": [
                    {"name": "web.search", "risk_class": "high", "contract_references": [claim]}
                ],
                "requires": [],
            },
        )
        manifest["runtime_artifacts"] = ["runtime.py"]
        control = harness.home / "fixture-registration-class"
        control.write_text("deterministic_test")
        options_fixture._install(
            harness.root,
            harness.home,
            plugin_id,
            manifest,
            f"""
from pathlib import Path
def handler(request, context):
    raise AssertionError("Preparation cannot invoke the captured native tool")
def register(context):
    captured_class = Path({str(control)!r}).read_text()
    def options(query, operation_context):
        return {{"schema_id": "agent.tool.provider_options.v1", "schema_version": 1,
            "provider_id": {provider_id!r}, "provider_plugin_id": {plugin_id!r},
            "capability_name": "web.search", "options": [{{
                "model_id": "fixture." + captured_class, "availability": "available"}}]}}
    context.provide_capability(provider_id={provider_id!r}, capability_name="web.search",
        risk_class="high", handler=handler)
    context.declare_provider_contract(provider_id={provider_id!r}, **{claim!r})
    context.declare_agent_tool_authority(provider_id={provider_id!r}, capability_name="web.search",
        provider_class=captured_class, data_egress_class="none")
    context.declare_agent_tool_provider_options(provider_id={provider_id!r},
        capability_name="web.search", resolver=options)
""",
        )
        fixture.FunctionToolProfilePreparationTests.replace_profile(
            self,
            harness,
            web_search_provider_id=provider_id,
            web_search_provider_plugin_id=plugin_id,
            web_search_model_id="fixture.deterministic_test",
        )
        asyncio.run(harness.mounted.stop())
        runtime = load_plugin_runtime_providers(
            home=harness.home, plugin_source_roots=(harness.root,)
        )
        harness.mounted = mount_plugin_runtime(
            home=harness.home, source_roots=(harness.root,), loading_result=runtime
        )
        before = harness.events.list_events()
        with self.without_runtime_registration():
            prepared = prepare_function_tool_profile(**self.arguments(harness))
            control.write_text("local_runtime")
            prepared.require_current()
        self.assertIs(prepared.agent.generation, runtime)
        self.assertEqual(
            prepared.web_search.resolved.authority.provider_class, "deterministic_test"
        )
        self.assertEqual(prepared.web_search.resolved.option.model_id, "fixture.deterministic_test")
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())
