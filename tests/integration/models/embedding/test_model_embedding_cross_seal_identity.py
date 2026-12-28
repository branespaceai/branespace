from __future__ import annotations

import unittest
from unittest.mock import patch


class ModelEmbeddingCrossSealIdentityTests(unittest.TestCase):
    def published_seal(self):
        from tests.integration.models.embedding import (
            test_model_embedding_published_route as published,
        )

        fixture = published.PublishedEmbeddingRouteTests()
        fixture.addCleanup = self.addCleanup
        fixture.setUp()
        _, seal = fixture.resolve()
        return fixture, seal

    def test_host_runtime_read_can_proceed_with_both_storage_roots_validating_a_participant(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier, Event

        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )

        fixture, seal = self.published_seal()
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

    def memory_profile(self):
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
        return setup, harness

    def test_metadata_confirmation_releases_publication_locks_before_storage_admission(self):
        from concurrent.futures import ThreadPoolExecutor

        from branespace.app.services.agents.sessions.runtime import function_tool_preparation
        from branespace.app.services.models.embedding import currentness
        from branespace.data_layer.common.transactions import fact_readers

        setup, harness = self.memory_profile()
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


if __name__ == "__main__":
    unittest.main()
