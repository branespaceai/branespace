"""Real native archive restoration fences already-issued private source readers."""

import tempfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.services.relevance.query.focus import RelevanceCompletedFocusUnavailable
from branespace.data_layer.postgresql.database.native_tools import export_core, prepare_replacement
from branespace.data_layer.postgresql.runtime.retained import capture_retained_tail
from branespace.kernel.ports.substrate.feedback import FeedbackUnavailable
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.relevance.custody.test_selected_sources import SelectedSourcesContract
from tests.integration.relevance.federation.test_http import _route_app
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.integration.substrate.restore.native.native_tools_fixture import DockerPostgreSQLTools


class NativeSourceRestoreTests(PostgreSQLRestoreFixture):
    arrange = SelectedSourcesContract.arrange
    message = SelectedSourcesContract.message
    conversation = SelectedSourcesContract.conversation
    focus_value = SelectedSourcesContract.focus_value
    access = SelectedSourcesContract.access
    commands = SelectedSourcesContract.commands
    command = SelectedSourcesContract.command

    def test_restore_preserves_message_feedback_facts_and_rejects_old_pages_and_http_commands(self):
        self.history = self.enroll()
        self.storage = self.provider(self.history)
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        self.arrange()
        message, _ = self.message(self.focus, text="Synthetic retained message")
        target, _ = self.message(self.conversation())
        command = self.command(target)
        feedback = self.commands().record(command)
        access, commands = self.access(), self.commands()
        focus = self.focus_value()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            revision = session.relevance_messages.current_revision()
            backup = session.events.list_events()[-1]
        namespace = self.bound_namespace(self.history)
        departed = namespace.drain()
        tools = DockerPostgreSQLTools(self.operator)
        archive = self.home / "source.dump"
        with (
            namespace.capture(expected_history=self.history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            artifact = export_core(snapshot, tools, self.operator, archive)
            retained = capture_retained_tail(
                snapshot,
                backup_history_id=self.history.history_id,
                backup_event_id=backup.id,
                backup_event_sequence=backup.sequence,
            )
        transition = replace(
            self.transition(self.history, departed),
            backup_event_id=backup.id,
            backup_event_sequence=backup.sequence,
            backup_digest=artifact.archive_digest,
            fingerprint_digest=artifact.fingerprint.digest,
            tail_digest=retained.tail_digest,
            review_digest=retained.review_digest,
            exclusions_digest=retained.exclusions_digest,
        )
        with namespace.restoration(expected_history=self.history, departed=departed) as lease:
            with prepare_replacement(
                lease,
                tools,
                self.operator,
                archive,
                artifact.archive_digest,
                artifact.fingerprint,
            ) as prepared:
                self.assertEqual(prepared.replace(), artifact.fingerprint)
            with lease.transaction() as (_, scope):
                current = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, current)
        with self.assertRaises(RelevanceCompletedFocusUnavailable):
            access.read_focus_page(include_text=True)
        with self.assertRaises(FeedbackUnavailable):
            commands.record(command)
        services = replace(_route_app(None).state.services, feedback_endpoint=commands)
        payload = command.payload()
        del payload["actor_id"]
        with TestClient(create_asgi_app(services=services)) as client:
            for suffix in ("inspect", "assessments"):
                response = client.post(
                    "/api/v1/feedback/" + suffix,
                    json=payload,
                    headers={"Authorization": "Bearer relevance-test"},
                )
                self.assertEqual(response.status_code, 503, response.text)
                self.assertEqual(response.json(), {"detail": "Feedback is unavailable."})
                self.assertEqual(response.headers["cache-control"], "no-store")
        self.history, self.storage = current, self.provider(current)
        with patch("sqlite3.connect", side_effect=AssertionError("native restore opened SQLite")):
            # Exact content survived; equal content coordinates cannot reopen the
            # old reader's authority in the newly admitted history.
            self.assertEqual(self.focus_value(), focus)
            page = self.access().read_focus_page(include_text=True)
            self.assertEqual(page["items"][0]["reference"]["brane_id"], message)
            self.assertEqual(page["items"][0]["text"], "Synthetic retained message")
            self.assertEqual(self.commands().inspect(command), feedback)
            self.assertEqual(self.commands().record(command), feedback)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.relevance_messages.current_revision(), revision)
            facts = [e for e in session.events.list_events() if e.source == "kernel.feedback"]
            self.assertEqual(len(facts), 1)
