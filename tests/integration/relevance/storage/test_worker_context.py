"""Selected storage and model effects have disjoint worker callback lifetimes."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from branespace.app.services.governance.connection_context import RuntimeConnectionResolutionError
from branespace.app.services.relevance.runtime.worker_context import (
    _seal_relevance_host_projection_worker_context,
)
from branespace.plugin_api.contracts.relevance.projection_storage_v1 import (
    ProjectionStorageUnavailable,
)
from tests.integration.relevance.storage.fixture import SQLiteVectorFixture
from tests.integration.relevance.storage.test_provider_state import ProviderStateContract
from tests.unit.app.services.relevance.test_provider_context import _worker_binding


class SelectedWorkerContextTests(SQLiteVectorFixture, unittest.TestCase):
    fixture = ProviderStateContract.fixture
    open_operation = ProviderStateContract.open_operation
    retire_fixture_job = ProviderStateContract.retire_fixture_job
    arrange = ProviderStateContract.arrange
    bind = ProviderStateContract.bind
    reserve = ProviderStateContract.reserve
    dispatch = ProviderStateContract.dispatch

    def context(self, *, recovery=False, embed=None):
        operation = self.parent.inflight_operation
        binding = replace(
            _worker_binding(),
            job_id=self.parent.job_id,
            operation_id=operation.operation_id,
            operation_digest=operation.digest,
            operation_kind=operation.operation_kind.value,
            target_corpus_revision=operation.target_corpus_revision,
            from_revision=operation.from_revision,
            through_revision=operation.through_revision,
            batch_digest=operation.batch_digest,
        )
        self.controller = self.bind(recovery=recovery)
        context = _seal_relevance_host_projection_worker_context(
            operation_binding_context=binding,
            projection_storage=self.controller,
            vector_space=None if recovery else self.space,
            embed_documents=embed,
        )
        self.addCleanup(context._revoke)
        return context

    def test_recovery_exposes_only_typed_storage_and_no_model_authority(self):
        self.arrange()
        context = self.context(recovery=True)
        self.assertFalse(hasattr(context, "provider_database"))
        self.assertEqual(context.projection_storage.binding.job_id, self.parent.job_id)
        self.assertIsNone(context.projection_storage.with_snapshot(lambda view: view.operation()))
        for operation in (
            lambda: context.vector_space,
            lambda: context.embed_documents(
                text_inputs=("Synthetic material",), before_dispatch=lambda: None
            ),
        ):
            with self.assertRaises(RuntimeConnectionResolutionError):
                operation()
        with self.assertRaises(ProjectionStorageUnavailable):
            context.projection_storage.with_snapshot(lambda view: view.vector_count())
        context._revoke()
        with self.assertRaises(RuntimeConnectionResolutionError):
            _ = context.operation_binding_context
        with self.assertRaises(ProjectionStorageUnavailable):
            self.controller.with_snapshot(lambda view: view.operation())

    def test_model_entry_is_once_outside_storage_and_requires_dispatch_callback(self):
        self.arrange()
        calls = []

        def embed(*, before_dispatch, text_inputs):
            before_dispatch()
            calls.append(text_inputs)
            return "synthetic response"

        context = self.context(embed=embed)
        self.reserve()
        with self.assertRaises(RuntimeConnectionResolutionError):
            context.embed_documents(text_inputs=("Synthetic material",))
        with self.assertRaises(ProjectionStorageUnavailable):
            context.projection_storage.with_transaction(
                lambda view: context.embed_documents(
                    text_inputs=("Synthetic material",), before_dispatch=self.dispatch
                )
            )
        self.assertEqual(calls, [])
        self.assertEqual(
            context.embed_documents(
                text_inputs=("Synthetic material",), before_dispatch=self.dispatch
            ),
            "synthetic response",
        )
        self.assertEqual(calls, [("Synthetic material",)])
        with self.assertRaises(RuntimeConnectionResolutionError):
            context.embed_documents(
                text_inputs=("Synthetic material",), before_dispatch=self.dispatch
            )

    def test_worker_thread_and_retained_snapshot_have_no_authority(self):
        self.arrange()
        context = self.context()
        view = context.projection_storage.with_snapshot(lambda view: view)
        with self.assertRaises(ProjectionStorageUnavailable):
            view.generation()
        with (
            ThreadPoolExecutor(max_workers=1) as executor,
            self.assertRaises(RuntimeConnectionResolutionError),
        ):
            executor.submit(lambda: context.projection_storage).result()
        with self.assertRaises(RuntimeConnectionResolutionError):
            _seal_relevance_host_projection_worker_context(
                operation_binding_context=replace(
                    context.operation_binding_context, operation_digest="sha256:" + "e" * 64
                ),
                projection_storage=self.controller,
                vector_space=self.space,
                embed_documents=None,
            )
