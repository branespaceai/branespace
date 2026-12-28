"""Host snapshot observations while preparation or concurrent writes are in progress."""

from __future__ import annotations

from contextlib import contextmanager
from threading import Event
from unittest.mock import Mock, patch
from uuid import uuid4


class RuntimeObservationChecks:
    def read_runtime_during_admission(
        self, on_open, *, on_read=None, cancelled=False, cleanup=True
    ):
        from types import SimpleNamespace

        from branespace.app.services.agents.tools.preparation.observations import (
            PendingInputCancellation,
        )

        stop = Event()
        session_id = str(uuid4())
        self.owner._read_cancellation = PendingInputCancellation(
            session_id, str(uuid4()), "routed", stop
        )
        publication = SimpleNamespace(
            storage_provider=self.provider,
            history=self.owner.history,
            cursor=None,
            activation_namespace=(),
        )
        admitted = self.provider.admitted_read
        changes = self.provider.local_changes
        self.namespace = Mock()

        @contextmanager
        def admitted_read():
            visit = self.provider.visits
            if on_open(visit, stop):
                changes.settle(changes.begin(), outcome="committed")
            with admitted() as (session, history):
                session.local_identity = Mock()
                session.local_identity.read.return_value = SimpleNamespace(
                    principal_id=str(uuid4()), private_space_id=str(uuid4())
                )
                session.ownership = Mock()
                session.routing_attempts = Mock()
                session.routing_attempts.get.return_value = SimpleNamespace(
                    session_id=session_id, state="dispatching", cancellation_requested=cancelled
                )
                session.preparation_changes = self.namespace
                session._fact_cleanup_receipt.confirmed = cleanup
                self.namespace.read.return_value = visit
                if on_read is not None:
                    self.namespace.read.side_effect = lambda **_: on_read(visit, stop)
                yield session, history

        with patch.object(self.provider, "admitted_read", admitted_read):
            return self.owner._host_runtime_changes(publication, None)

    def test_busy_host_snapshot_still_rejects_a_cancelled_route(self):
        with self.assertRaisesRegex(ValueError, "preparation_route_unavailable"):
            self.read_runtime_during_admission(lambda *_: True, cancelled=True)
        self.namespace.read.assert_not_called()

    def test_busy_host_snapshot_still_requires_confirmed_cleanup(self):
        with self.assertRaisesRegex(ValueError, "cleanup_unconfirmed"):
            self.read_runtime_during_admission(lambda *_: True, cleanup=False)
        self.assertEqual(self.owner._answers, {})
