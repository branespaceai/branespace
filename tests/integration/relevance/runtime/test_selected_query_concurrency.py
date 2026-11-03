"""Promoted-vector reads coexist with writes in the single selected Core store."""

import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from unittest.mock import Mock, patch

from branespace.app.services.relevance.query.invocations import _operation_binding_context
from branespace.plugin_api.contracts.relevance.projection_storage_v1 import (
    ProjectionStorageUnavailable,
)
from tests.unit.app.services.relevance._invocation_execution_fixture import local_execution_binding
from tests.unit.app.services.relevance.invocation_fixtures import (
    _NOW_UNIX_MS,
    SelectedInvocationFixture,
)


class SelectedQueryConcurrencyTests(SelectedInvocationFixture):
    def setUp(self):
        super().setUp()
        self.now = [_NOW_UNIX_MS / 1000]
        self.enterContext(
            patch(
                "branespace.app.services.relevance.persistence.provider_query.time",
                side_effect=lambda: self.now[0],
            )
        )
        self.binding = local_execution_binding(self.provider, embed_calls=[])
        _, sealed = self.sealed_route(
            handler=lambda _request, _context: {}, authority_kind="core_query"
        )
        self.operation = _operation_binding_context(
            request=self.make_request("core_query"), sealed_route=sealed
        )

    def controller(self, require_authority=lambda: True):
        controller = self.binding.open_projection_storage(self.operation, require_authority)
        self.addCleanup(controller.revoke)
        return controller

    @contextmanager
    def selected_writer(self):
        entered, release = threading.Event(), threading.Event()
        errors = []

        def write():
            try:
                with self.provider.session() as session, session.transaction():
                    session.events.append(
                        event_type="test.selected_writer",
                        source="test.relevance.concurrency",
                        actor_id=None,
                        payload={"synthetic": True},
                    )
                    entered.set()
                    if not release.wait(5):
                        raise AssertionError("readers did not release the selected writer")
            except BaseException as error:
                errors.append(error)
                entered.set()

        thread = threading.Thread(target=write)
        thread.start()
        try:
            self.assertTrue(entered.wait(2))
            self.assertEqual(errors, [])
            yield
        finally:
            release.set()
            thread.join(5)
            self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])

    def test_prepared_and_new_readers_use_promoted_vectors_during_core_write(self):
        prepared = self.controller()
        with self.selected_writer():
            for controller in (prepared, self.controller()):
                self.assertEqual(controller.with_snapshot(lambda view: view.vector_count()), 2)
        self.assertEqual(prepared.with_snapshot(lambda view: view.vector_count()), 2)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                len(session.events.list_events_by_type(event_types=("test.selected_writer",))), 1
            )
        self.assertEqual(tuple(self.home.rglob("plugin.sqlite3")), ())

    def test_parallel_readers_share_committed_projection_during_core_write(self):
        barrier = threading.Barrier(4)

        def read(_):
            controller = self.binding.open_projection_storage(self.operation, lambda: True)
            try:
                # Launch together without requiring four leases to be held at
                # once. The selected owner admits bounded readers beside the
                # writer and queues the remaining requests.
                barrier.wait(3)
                return controller.with_snapshot(lambda view: view.vector_count())
            finally:
                controller.revoke()

        with self.selected_writer(), ThreadPoolExecutor(max_workers=4) as readers:
            self.assertEqual(list(readers.map(read, range(4))), [2] * 4)

    def test_revocation_during_snapshot_withholds_result_and_blocks_retained_view(self):
        authorized, retained = [True], []
        controller = self.controller(lambda: authorized[0])

        def revoke_after_read(view):
            retained.append(view)
            count = view.vector_count()
            authorized[0] = False
            return count

        with self.assertRaises(ProjectionStorageUnavailable):
            controller.with_snapshot(revoke_after_read)
        with self.assertRaises(ProjectionStorageUnavailable):
            retained[0].vector_count()
        forbidden = Mock()
        with self.assertRaises(ProjectionStorageUnavailable):
            controller.with_snapshot(forbidden)
        forbidden.assert_not_called()

    def test_deadline_crossed_in_snapshot_withholds_result_and_later_reads(self):
        controller = self.controller()

        def expire_after_read(view):
            count = view.vector_count()
            self.now[0] = self.operation.deadline_unix_ms / 1000
            return count

        with self.assertRaises(ProjectionStorageUnavailable):
            controller.with_snapshot(expire_after_read)
        forbidden = Mock()
        with self.assertRaises(ProjectionStorageUnavailable):
            controller.with_snapshot(forbidden)
        forbidden.assert_not_called()
