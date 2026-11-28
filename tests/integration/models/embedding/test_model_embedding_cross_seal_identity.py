from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.extensions.runtime.loading import queries as runtime_queries
from branespace.app.services.models.embedding import bindings
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_CAPABILITY_NAME
from tests.support.models.embedding_provider import (
    FIXTURE_CALLER_PLUGIN_ID,
    FIXTURE_MODEL_ID,
    FIXTURE_PROVIDER_ID,
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_CONTRACT_ID,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
)
from tests.support.models.embedding_routes import (
    _UNRELATED_PLUGIN_ID,
    _UNRELATED_PROVIDER_ID,
    _build_profile_embedding_fixture,
    _runtime,
    _with_unrelated_route_noise,
)


class ModelEmbeddingCrossSealIdentityTests(unittest.TestCase):
    def test_host_runtime_read_can_proceed_with_both_storage_roots_validating_a_participant(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier, Event

        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )
        from tests.integration.models.embedding import (
            test_model_embedding_published_route as published,
        )

        fixture = published.PublishedEmbeddingRouteTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        _, seal = fixture.resolve()
        participant = seal._route._publication
        publication = fixture.runtime._publication_metadata
        provider = publication.storage_provider
        admitted = Barrier(3, timeout=5)
        host_read = Event()

        def validate_admitted_reader():
            with provider.session(readonly=True) as session, session.read_snapshot():
                admitted.wait()
                self.assertTrue(host_read.wait(5))
                participant._require_current(
                    runtime_snapshot=fixture.runtime,
                    home=fixture.fixture.app_home,
                    plugin_source_roots=fixture.roots,
                    storage_session=session,
                )

        with (
            PreparationObservations(
                provider=provider,
                history=publication.history,
                require_local=fixture.host_current,
                read_cancellation=lambda _session: None,
            ) as owner,
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            read = owner._host_runtime_changes

            def read_while_occupied(publication, cursor):
                host_read.set()
                return read(publication, cursor)

            peers = [pool.submit(validate_admitted_reader) for _ in range(2)]
            admitted.wait()
            with (
                patch.object(owner, "_host_runtime_changes", read_while_occupied),
                owner.host_runtime((participant,)) as observed,
            ):
                observed.require_current(
                    participant,
                    runtime_snapshot=fixture.runtime,
                    home=fixture.fixture.app_home,
                    plugin_source_roots=fixture.roots,
                )
            for peer in peers:
                peer.result(timeout=5)

            # A participant can also retire after the read, while the host uses
            # its observation. The completion check must see that retirement.
            with (
                self.assertRaisesRegex(ValueError, "mounted_runtime_currentness_unavailable"),
                owner.host_runtime((participant,)),
            ):
                pool.submit(participant._state.close).result(timeout=5)

    def test_metadata_confirmation_releases_publication_locks_before_storage_admission(self):
        from concurrent.futures import ThreadPoolExecutor

        from branespace.app.services.agents.sessions.runtime import function_tool_preparation
        from branespace.app.services.models.embedding import currentness
        from branespace.data_layer.common.transactions import fact_readers
        from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
            SequentialAgentRunMemoryMode,
        )
        from tests.integration.agents.function_tool_preparation.coordinators.test_memory import (
            install_memory,
        )
        from tests.integration.agents.function_tool_preparation.profiles import (
            test_preparation as fixture,
        )
        from tests.support.memory.operations import operation_plans as memory

        setup = fixture.FunctionToolProfilePreparationTests
        harness = setup.harness(self)
        install_memory(harness)
        setup.replace_profile(
            self,
            harness,
            memory_mode=SequentialAgentRunMemoryMode.BOUND,
            memory_plugin_id=memory.PROVIDER_ONE_PLUGIN_ID,
            memory_recall_provider_id=memory._provider_id(1, "recall"),
            memory_observe_provider_id=memory._provider_id(1, "observe"),
            memory_scope_id="fixture.memory.scope.v1",
        )
        check = currentness._unchanged_memory_option_inputs
        confirmed = []

        def check_with_peer(current):
            acquire = fact_readers.host_preparation_frontiers
            participants = (current.publication, *current.host_revalidate.publications())

            def peer_can_validate():
                for participant in participants:
                    lock = participant._state.lock
                    if not lock.acquire(blocking=False):
                        return False
                    lock.release()
                return True

            def acquire_with_peer(*args, **kwargs):
                confirmed.append(peer.submit(peer_can_validate).result(timeout=5))
                return acquire(*args, **kwargs)

            with patch.object(fact_readers, "host_preparation_frontiers", acquire_with_peer):
                return check(current)

        with (
            ThreadPoolExecutor(max_workers=1) as peer,
            patch.object(currentness, "_unchanged_memory_option_inputs", check_with_peer),
            function_tool_preparation.prepare_function_tool_cli_roles(
                **setup.arguments(self, harness),
                predicate_count=1,
                computer_allowance=1,
                delegation_lifetime_seconds=600,
            ) as roles,
        ):
            self.assertIsNotNone(roles.memory)
        self.assertEqual(confirmed, [True, True])
        self.assertEqual(harness.requests(), [])

    def test_memory_embedding_model_identifier_parity_precedes_reads_and_callbacks(self):
        from branespace.app.services.agents.sessions.runtime import function_tool_preparation
        from branespace.app.services.memory.operation_coordination.active_generation.binding_resolution import (
            _MemoryProfileCallbackCurrentness,
        )
        from branespace.app.services.models.embedding import currentness
        from branespace.app.services.models.provider_options import queries
        from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
            SequentialAgentRunMemoryMode,
        )
        from tests.integration.agents.function_tool_preparation.coordinators.test_memory import (
            install_memory,
        )
        from tests.integration.agents.function_tool_preparation.profiles import (
            test_preparation as fixture,
        )
        from tests.support.memory.operations import operation_plans as memory

        harness = fixture.FunctionToolProfilePreparationTests.harness(self)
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
        original, checked = bindings._resolve_published_memory_embedding_binding, []

        class ModelId(str):
            pass

        def resolve(**values):
            if type(values["host"]) is not _MemoryProfileCallbackCurrentness:
                return original(**values)
            with (
                patch.object(
                    currentness,
                    "_route_preparation_read",
                    side_effect=AssertionError("Malformed identifier opened storage"),
                ),
                patch.object(
                    queries,
                    "_query_selected_model_provider_options",
                    side_effect=AssertionError("Malformed identifier reached provider query"),
                ),
            ):
                for invalid in ("x" * 256, "model\ud800", " model", "", 4):
                    with (
                        self.subTest(invalid_type=type(invalid).__name__),
                        self.assertRaises(
                            queries.ModelProviderOptionsError,
                        ),
                    ):
                        original(**{**values, "model_id": invalid})
            with patch.object(
                queries,
                "_query_selected_model_provider_options",
                wraps=queries._query_selected_model_provider_options,
            ) as query:
                result = original(**{**values, "model_id": ModelId(values["model_id"])})
            self.assertIs(type(query.call_args.kwargs["requested_model_id"]), str)
            self.assertEqual(query.call_args.kwargs["requested_model_id"], values["model_id"])
            self.assertIs(type(result[0].model_id), str)
            checked.append(True)
            return result

        with (
            patch.object(bindings, "_resolve_published_memory_embedding_binding", resolve),
            function_tool_preparation.prepare_function_tool_cli_roles(
                **fixture.FunctionToolProfilePreparationTests.arguments(self, harness),
                predicate_count=1,
                computer_allowance=1,
                delegation_lifetime_seconds=600,
            ) as roles,
        ):
            self.assertIsNotNone(roles.memory)
        self.assertEqual(checked, [True, True])
        self.assertEqual(harness.requests(), [])

    def test_memory_metadata_callback_revocation_is_rejected_before_sealing(self):
        import subprocess
        import sys

        from branespace.app.services.agents.sessions.runtime import function_tool_preparation
        from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
        from branespace.app.services.models.provider_options import queries
        from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
            SequentialAgentRunMemoryMode,
        )
        from tests.integration.agents.function_tool_preparation.coordinators.test_memory import (
            install_memory,
        )
        from tests.integration.agents.function_tool_preparation.profiles import (
            test_preparation as fixture,
        )
        from tests.support.memory.operations import operation_plan_dependencies as dependencies
        from tests.support.memory.operations import operation_plans as memory

        for foreign in (False, True):
            with self.subTest(other_process=foreign):
                harness = fixture.FunctionToolProfilePreparationTests.harness(self)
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
                original, callbacks = queries._query_selected_model_provider_options, []
                provider = harness.mounted.loading_result._publication_metadata.storage_provider

                def query(
                    *,
                    original=original,
                    provider=provider,
                    callbacks=callbacks,
                    foreign=foreign,
                    harness=harness,
                    **values,
                ):
                    if (
                        values["selected"].provider.provider_id
                        != dependencies.MODEL_EMBED_PROVIDER_ID
                    ):
                        return original(**values)
                    resolver = values["resolver_callable"]

                    def resolve(*args):
                        # No native lease or transaction from the first
                        # observation survives this public edge.
                        self.assertEqual(provider.connection_owner.state().active, 0)
                        result = resolver(*args)
                        callbacks.append(True)
                        if foreign:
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
    disable_plugin(home=Path(sys.argv[1]), plugin_id=sys.argv[3],
        plugin_source_roots=(Path(sys.argv[2]),), command_origin='local.cli',
        storage_provider=selected.conversation_storage())
""",
                                    str(harness.home),
                                    str(harness.root),
                                    dependencies.MODEL_EMBED_PROVIDER_PLUGIN_ID,
                                ),
                                check=True,
                                capture_output=True,
                                timeout=15,
                            )
                        else:
                            disable_plugin(
                                home=harness.home,
                                plugin_id=dependencies.MODEL_EMBED_PROVIDER_PLUGIN_ID,
                                plugin_source_roots=(harness.root,),
                                command_origin="local.cli",
                                storage_provider=provider,
                            )
                        return result

                    return original(**{**values, "resolver_callable": resolve})

                with (
                    patch.object(queries, "_query_selected_model_provider_options", query),
                    self.assertRaises(function_tool_preparation.FunctionToolRunRolesUnavailable),
                    function_tool_preparation.prepare_function_tool_cli_roles(
                        **fixture.FunctionToolProfilePreparationTests.arguments(self, harness),
                        predicate_count=1,
                        computer_allowance=1,
                        delegation_lifetime_seconds=600,
                    ),
                ):
                    self.fail("Revoked metadata was sealed as a prepared Memory role")
                self.assertEqual(callbacks, [True])
                self.assertEqual(harness.requests(), [])

    def test_host_stage_checks_definition_once_and_next_boundary_catches_mutation(self):
        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )
        from branespace.app.services.models.embedding import binding_evidence
        from tests.integration.models.embedding import (
            test_model_embedding_published_route as published,
        )

        fixture = published.PublishedEmbeddingRouteTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        _, seal = fixture.resolve()
        publication = fixture.runtime._publication_metadata
        owner = PreparationObservations(
            provider=publication.storage_provider,
            history=publication.history,
            require_local=fixture.host_current,
        )
        with (
            owner,
            patch.object(
                binding_evidence,
                "matches_validated_metadata",
                wraps=binding_evidence.matches_validated_metadata,
            ) as checked,
        ):
            with owner.host_runtime((seal._route._publication,)) as observation:
                for index in range(3):
                    with owner.host_runtime((seal._route._publication,)) as nested:
                        self.assertIs(nested, observation)
                        bindings._revalidate_profile_scoped_model_embedding_operation_binding(
                            plugin_source_roots=fixture.roots,
                            runtime_snapshot=fixture.runtime,
                            seal=seal,
                            runtime_observation=nested,
                        )
                    if index == 0:
                        first_count = checked.call_count
                        self.assertGreater(first_count, 0)
                    self.assertEqual(checked.call_count, first_count)
            self.assertEqual(observation._metadata, {})
            required = seal._route._static.package.request_schema["required"]
            original = required._values
            required._values = (*original, "tampered_after_host_stage")
            try:
                with self.assertRaises(bindings.ModelEmbeddingBindingError):
                    fixture.revalidate(seal)
                with self.assertRaises(ValueError):
                    observation.checked_metadata(object(), (), lambda: self.fail("closed stage"))
            finally:
                required._values = original
            fixture.revalidate(seal)

    def test_profile_seal_rejects_source_root_set_substitution(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            fixture = _build_profile_embedding_fixture(root)
            runtime = self.enterContext(_runtime(fixture))
            _, seal = bindings._resolve_profile_scoped_model_embedding_operation_binding(
                home=fixture.app_home,
                plugin_source_roots=(fixture.plugin_source_root,),
                runtime_snapshot=runtime,
                caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
                provider_id=FIXTURE_PROVIDER_ID,
                model_id=FIXTURE_MODEL_ID,
                host_revalidate=lambda: None,
            )
            unrelated_root = root / "unrelated-plugins"
            unrelated_root.mkdir()

            with self.assertRaises(bindings.ModelEmbeddingBindingError) as raised:
                bindings._revalidate_profile_scoped_model_embedding_operation_binding(
                    plugin_source_roots=(fixture.plugin_source_root, unrelated_root),
                    runtime_snapshot=runtime,
                    seal=seal,
                )

            self.assertEqual(
                str(raised.exception),
                bindings.MODEL_EMBED_BINDING_UNAVAILABLE_REASON,
            )
            self.assertEqual(fixture.provider_call_count, 0)

    def test_valid_route_seal_from_another_provider_cannot_be_cross_wired(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_profile_embedding_fixture(Path(tmpdir))
            selected_runtime = self.enterContext(_runtime(fixture))
            runtime = _with_unrelated_route_noise(selected_runtime)
            unrelated_route = runtime_queries._seal_exact_provider_runtime_route(
                runtime_snapshot=runtime,
                provider_id=_UNRELATED_PROVIDER_ID,
                provider_plugin_id=_UNRELATED_PLUGIN_ID,
                capability_name=MODEL_EMBED_CAPABILITY_NAME,
                risk_class=RiskClass.HIGH,
                contract_steward_plugin_id=MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
                contract_id=MODEL_EMBED_CONTRACT_ID,
                contract_digest=MODEL_EMBED_CONTRACT_DIGEST,
                require_context=True,
            )
            _, binding_seal = bindings._resolve_profile_scoped_model_embedding_operation_binding(
                home=fixture.app_home,
                plugin_source_roots=(fixture.plugin_source_root,),
                runtime_snapshot=selected_runtime,
                caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
                provider_id=FIXTURE_PROVIDER_ID,
                model_id=FIXTURE_MODEL_ID,
                host_revalidate=lambda: None,
            )
            cross_wired_route = replace(
                binding_seal._route,
                _runtime_route=unrelated_route,
            )
            cross_wired_seal = replace(binding_seal, _route=cross_wired_route)

            with self.assertRaises(bindings.ModelEmbeddingBindingError) as raised:
                bindings._revalidate_profile_scoped_model_embedding_operation_binding(
                    plugin_source_roots=(fixture.plugin_source_root,),
                    runtime_snapshot=runtime,
                    seal=cross_wired_seal,
                )

            self.assertEqual(
                str(raised.exception),
                bindings.MODEL_EMBED_BINDING_UNAVAILABLE_REASON,
            )
            self.assertEqual(fixture.provider_call_count, 0)


if __name__ == "__main__":
    unittest.main()
