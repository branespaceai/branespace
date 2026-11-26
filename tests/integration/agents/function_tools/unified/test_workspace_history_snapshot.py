"""Oracle requires a coherent selected snapshot even for a conversation with no document."""

import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

from branespace.app.server.features.agents.agent_sessions.app_documents import WorkspaceDocuments


class WorkspaceHistorySnapshotTests(unittest.TestCase):
    def test_direct_submission_and_empty_document_review_read_committed_history(self):
        active = False
        reads = []

        @contextmanager
        def snapshot():
            nonlocal active
            self.assertFalse(active)
            active = True
            try:
                yield
            finally:
                active = False

        def read(windows):
            self.assertTrue(active)
            reads.append(windows)
            return ((),)

        @contextmanager
        def session(*, readonly):
            self.assertIs(readonly, True)
            yield SimpleNamespace(
                read_snapshot=snapshot, events=SimpleNamespace(read_event_windows=read)
            )
            self.assertFalse(active)

        surface = dict(
            presenter_session_id="presenter", authority_scope="local", shell_origin="origin"
        )
        owner = Mock()
        owner.require_surface.return_value = surface
        documents = WorkspaceDocuments(owner, SimpleNamespace(session=session))
        documents.require_history("conversation", surface, "preset", 1, 1, 600)
        self.assertEqual(
            documents.action(session_id="conversation", action="review", data={}, **surface),
            {"review": None},
        )
        self.assertEqual(len(reads), 2)
