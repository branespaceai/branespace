"""Selected, coherent conversation invalidation through the real HTTP surface."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions import AppAgentSessionEndpoint
from branespace.app.services.agents.sessions import AgentSessionService
from branespace.app.services.agents.sessions.projections.corpus_revision import (
    agent_session_corpus_revision_details,
)
from branespace.data_layer.sqlite.agents.conversation_turns.corpus_revision import (
    read_corpus_revision_watermarks,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.agents.sessions.session_turns import AGENT_SESSION_DELETED_EVENT_TYPE
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.substrate.feedback import FeedbackCommand, FeedbackReference
from branespace.kernel.ports.substrate.events import EventReadError
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from branespace.kernel.services.feedback import FeedbackService
from tests.integration.agents.sessions.http_session_fixtures import AUTHORIZATION, route_app
from tests.integration.relevance.custody import test_selected_sources as sources
from tests.integration.relevance.runtime import test_selected_retrieval as retrieval
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


class SelectedCorpusRevisionContract:
    arrange = sources.SelectedSourcesContract.arrange

    def prepare(self):
        self.arrange()
        self.service = AgentSessionService(
            app_home=self.home, plugin_source_roots=(), storage_provider=self.storage
        )
        self.client = self.enterContext(
            TestClient(route_app(AppAgentSessionEndpoint(service=self.service, worker=None)))
        )
        self.feedback_command = FeedbackCommand(
            command_id=str(uuid4()),
            actor_id="synthetic.operator",
            context=FeedbackReference("test.context", "context", "version"),
            target=FeedbackReference("test.target", "target", "version"),
            kind="context_usefulness",
            direction=1,
            strength=1,
            expected_revision=0,
        )

    def observe(self, after=0):
        response = self.client.get(
            "/api/v1/agent-sessions/corpus-revision",
            params={"after_revision": after, "wait_ms": 0},
            headers=AUTHORIZATION,
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        return response.json()

    def feedback(self):
        with self.storage.session() as session:
            feedback = FeedbackService(
                session.feedback, session.events, session.branes, session.transactions
            )
            with session.transaction() as scope:
                feedback.record(self.feedback_command, scope=scope)
        return self.service.corpus_revision()[0]

    def append(self, event_type="test.unrelated", *, source="test.corpus", payload=None):
        with self.storage.session() as session, session.transaction():
            return session.events.append(
                event_type=event_type, actor_id=None, source=source, payload=payload or {}
            ).sequence

    def job(self, job_type="relevance.projection.host_local.v1"):
        with self.storage.session() as session:
            service = RuntimeService(
                runtime=session.runtime, events=session.events, transactions=session.transactions
            )
            job = service.create_job(job_type=job_type, payload={}, actor_id=None)
            service.transition_job(job_id=job.id, state=JobState.RUNNING, actor_id=None)
            return job

    def test_watermark_projection_rolls_back_with_its_event(self):
        self.prepare()
        before = self.service.corpus_revision()
        with (
            self.storage.session() as session,
            self.assertRaisesRegex(RuntimeError, "fixture rollback"),
            session.transaction(),
        ):
            session.events.append(
                event_type=AGENT_SESSION_DELETED_EVENT_TYPE,
                actor_id=None,
                source="test.corpus",
                payload={},
            )
            self.assertGreater(
                agent_session_corpus_revision_details(session.conversations)[0], before[0]
            )
            raise RuntimeError("fixture rollback")
        self.assertEqual(self.service.corpus_revision(), before)

    def test_feedback_partition_and_irrelevant_events_through_http(self):
        self.prepare()
        self.assertEqual(self.service.corpus_revision(), (0, 0))
        feedback = self.feedback()
        self.assertEqual(self.service.corpus_revision(), (feedback, 0))
        self.append()
        self.assertEqual(
            self.observe(),
            {
                "revision": feedback,
                "changed": True,
                "feedback_only": True,
            },
        )

    def test_later_feedback_cannot_hide_deletion_or_projection_job_changes(self):
        self.prepare()
        self.append(AGENT_SESSION_DELETED_EVENT_TYPE)
        self.job()
        non_feedback = self.service.corpus_revision()[1]
        feedback = self.feedback()
        self.assertGreater(feedback, non_feedback)
        self.assertEqual(self.service.corpus_revision(), (feedback, non_feedback))
        self.assertFalse(self.observe()["feedback_only"])
        self.assertTrue(self.observe(non_feedback)["feedback_only"])

    def test_only_kernel_runtime_facts_for_the_selected_job_type_contribute(self):
        self.prepare()
        job = self.job()
        before = self.service.corpus_revision()
        self.job("test.unrelated")
        self.append("kernel.job.state_changed", payload={"job_id": job.id})
        self.append("kernel.job.created", source="kernel.runtime", payload={"job_id": "missing"})
        self.assertEqual(self.service.corpus_revision(), before)

    def test_watermark_pair_obeys_the_callers_snapshot_across_a_concurrent_write(self):
        self.prepare()
        written = Event()

        def write():
            try:
                with self.storage.session() as session, session.transaction():
                    event = session.events.append(
                        event_type=AGENT_SESSION_DELETED_EVENT_TYPE,
                        actor_id=None,
                        source="test.corpus",
                        payload={},
                    )
                    written.set()
                return event.sequence
            finally:
                written.set()

        with ThreadPoolExecutor(max_workers=1) as executor:
            with self.storage.session(readonly=True) as reader, reader.read_snapshot():
                before = agent_session_corpus_revision_details(reader.conversations)
                future = executor.submit(write)
                self.assertTrue(written.wait(3), "writer did not reach its bounded transaction")
                self.assertEqual(
                    agent_session_corpus_revision_details(reader.conversations), before
                )
            committed = future.result(timeout=6)
        self.assertEqual(self.service.corpus_revision(), (committed, committed))

    def test_storage_read_failure_is_content_free_unavailable(self):
        self.prepare()
        with self.storage.session(readonly=True) as session:
            store_type = type(session.conversations)
        marker = "synthetic-sensitive-driver-detail"
        with patch.object(
            store_type, "corpus_revision_watermarks", side_effect=EventReadError(marker)
        ):
            response = self.client.get(
                "/api/v1/agent-sessions/corpus-revision",
                params={"after_revision": 0, "wait_ms": 0},
                headers=AUTHORIZATION,
            )
        self.assertEqual(response.status_code, 503, response.text)
        self.assertNotIn(marker, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")


class SQLiteSelectedCorpusRevisionTests(SelectedCorpusRevisionContract, unittest.TestCase):
    setUp = retrieval.SQLiteSelectedRetrievalTests.setUp

    def test_concrete_sqlite_missing_path_remains_a_read_error_without_creation(self):
        missing = self.home / "missing.sqlite3"
        with self.assertRaises(EventReadError):
            read_corpus_revision_watermarks(
                missing,
                event_types=(),
                feedback_event_type="test.feedback",
                projection_job_type="test.projection",
            )
        self.assertFalse(missing.exists())


class PostgreSQLSelectedCorpusRevisionTests(
    SelectedCorpusRevisionContract, PostgreSQLRestoreFixture
):
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = self.provider(self.history)
        self.addCleanup(lambda: self.assertFalse(database_path(self.home).exists()))


class OracleSelectedCorpusRevisionTests(SelectedCorpusRevisionContract, OracleRestoreFixture):
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = self.provider(self.history)
        self.addCleanup(lambda: self.assertFalse(database_path(self.home).exists()))


class MySQLSelectedCorpusRevisionTests(SelectedCorpusRevisionContract, MySQLRestoreFixture):
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = self.provider(self.history)
        self.addCleanup(lambda: self.assertFalse(database_path(self.home).exists()))


class SQLServerSelectedCorpusRevisionTests(SelectedCorpusRevisionContract, SQLServerRestoreFixture):
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = self.provider(self.history)
        self.addCleanup(lambda: self.assertFalse(database_path(self.home).exists()))
