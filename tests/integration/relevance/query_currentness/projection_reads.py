"""Projection identity, permissions and read-only access during selected retrieval."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from unittest.mock import patch


class QueryProjectionReadContract:
    def test_selected_query_view_is_readonly_scoped_and_excludes_model_dispatch(self):
        from branespace.app.services.governance.connection_context import (
            RuntimeConnectionResolutionError,
        )
        from branespace.app.services.relevance.persistence.provider_query import (
            SelectedProjectionQueryController,
        )
        from branespace.app.services.relevance.runtime.context import (
            _seal_relevance_provider_execution_context,
        )
        from branespace.plugin_api.contracts.relevance.projection_storage_v1 import (
            ProjectionStorageUnavailable,
        )

        self.prepare_index()
        self.authorize_query()
        observed, model_calls, contexts = [], [], []
        original = SelectedProjectionQueryController.with_snapshot

        def inspect(controller, work):
            if observed:
                return original(controller, work)
            with (
                ThreadPoolExecutor(max_workers=1) as workers,
                self.assertRaises(ProjectionStorageUnavailable),
            ):
                workers.submit(original, controller, lambda view: view.generation()).result(
                    timeout=5
                )
            context = _seal_relevance_provider_execution_context(
                operation_binding_context=controller._operation,
                projection_storage=controller,
                vector_space=controller._space,
                embed_query=lambda: model_calls.append(True),
                operation_authority_guard=lambda: True,
            )
            contexts.append(context)

            def check(view):
                observed.append(view)
                for name in (
                    "execute",
                    "fetch_one",
                    "connection",
                    "transaction",
                    "publish_vectors",
                ):
                    self.assertFalse(hasattr(view, name), name)
                with self.assertRaises(RuntimeConnectionResolutionError):
                    context.embed_query()
                return work(view)

            result = original(controller, check)
            with self.assertRaises(ProjectionStorageUnavailable):
                observed[0].generation()
            return result

        with patch.object(SelectedProjectionQueryController, "with_snapshot", inspect):
            response = self.query()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn(self.target, response.text)
        self.assertEqual(model_calls, [])
        with self.assertRaises(RuntimeConnectionResolutionError):
            contexts[0].embed_query()
        self.assertEqual(model_calls, [])

    def test_native_query_of_exact_generation_cannot_fall_back_or_release_partial_results(self):
        from branespace.app.services.relevance.persistence.provider_query import (
            SelectedProjectionQueryController,
        )
        from branespace.plugin_api.contracts.relevance.projection_storage_v1 import (
            ProjectionStorageUnavailable,
        )

        self.prepare_index()
        self.authorize_query()
        original = SelectedProjectionQueryController.with_snapshot
        attempts = []

        def invalid(controller, work):
            def read(view):
                (vector, *_) = view.vectors()
                attempts.append(True)
                with self.assertRaises(ValueError):
                    view.native_candidates(query_f32le=vector.vector_f32le)
                # Catching unsupported native nomination cannot release another
                # result or turn this descriptor into a full-scan fallback.
                with self.assertRaises(ProjectionStorageUnavailable):
                    view.vector_count()
                return "must not be released"

            return original(controller, read)

        with patch.object(SelectedProjectionQueryController, "with_snapshot", invalid):
            response = self.query()
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(attempts, [True])
        self.assertNotIn("results", response.json())
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_caught_invalid_vector_read_cannot_release_a_query_snapshot(self):
        from branespace.app.services.relevance.persistence.provider_query import (
            SelectedProjectionQueryController,
        )

        self.prepare_index()
        self.authorize_query()
        original = SelectedProjectionQueryController.with_snapshot
        attempts = []

        def invalid(controller, work):
            def read(view):
                attempts.append(True)
                with self.assertRaises(ValueError):
                    view.vectors(after_message_id="not-a-message-id")
                return work(view)

            return original(controller, read)

        with patch.object(SelectedProjectionQueryController, "with_snapshot", invalid):
            response = self.query()
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(attempts, [True])
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_oversized_exact_query_rejects_before_loading_vectors(self):
        self.prepare_index()
        self.authorize_query()
        with self.storage.session(readonly=True) as session:
            store_type = type(session.message_vectors)
        with (
            patch.object(store_type, "count", return_value=4097),
            patch.object(
                store_type, "read_page", side_effect=AssertionError("Unbounded vector read")
            ) as reads,
        ):
            response = self.query()
        self.assertEqual(response.status_code, 503, response.text)
        reads.assert_not_called()
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_composed_read_rejects_unconfirmed_cleanup_and_owner_substitution(self):
        from types import SimpleNamespace

        from branespace.app.services.relevance.persistence.operations import query_storage_read
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        self.prepare()
        query_owner = self.composition.query_service
        projection_owner = query_owner._projection_storage
        provider = query_owner._storage_provider
        original = type(provider).phase_session
        released = []

        @contextmanager
        def unconfirmed(selected, **kwargs):
            with original(selected, **kwargs) as phase:
                yield phase
            phase._session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)
            released.append(phase)

        for name, read, owner, field in (
            ("route", lambda: query_storage_read(query_owner), query_owner, "_storage_provider"),
            ("projection", projection_owner.read, projection_owner, "_provider"),
        ):
            with self.subTest(owner=name):
                with (
                    patch.object(type(provider), "phase_session", unconfirmed),
                    self.assertRaises(CoreStorageUnavailable),
                    read(),
                ):
                    pass
                before = getattr(owner, field)
                try:
                    with self.assertRaises(CoreStorageUnavailable), read():
                        setattr(owner, field, object())
                finally:
                    setattr(owner, field, before)
                # Neither failure silently changes the retained provider.
                with read() as current:
                    self.assertEqual(current.source.history, query_owner._storage_history)
        self.assertEqual(len(released), 2)

    def test_supplied_projection_open_override_keeps_its_original_query_boundary(self):
        self.prepare_index()
        self.authorize_query()
        resolver = self.composition.query_service._resolve_host_local_execution_binding.__self__
        owner = resolver._storage
        original = owner.open
        reads = []

        @contextmanager
        def supplied_open(*, readonly=False):
            reads.append(readonly)
            with original(readonly=readonly) as storage:
                yield storage

        with patch.object(owner, "open", supplied_open):
            response = self.query()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn(self.target, response.text)
        self.assertTrue(reads)
        self.assertTrue(all(reads))
