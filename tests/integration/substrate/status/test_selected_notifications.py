"""Personal completion notices and attention on the captured Core store."""

import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.server.features.substrate_inspection.notifications import (
    AppNotificationCenterEndpoint,
)
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
    fail_unpublished_function_tool_turn,
)
from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.app.services.governance.notifications.completions import (
    publish_agent_turn_completion,
)
from branespace.app.services.governance.notifications.publication import (
    NotificationPublicationError,
    publish_core_notification,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnState
from branespace.kernel.domain.substrate.notifications import (
    DISMISSED,
    NOTIFICATION_SOURCE,
    PUBLISHED,
)
from branespace.surfaces.http.features.notifications.contracts import NotificationCenterUnavailable
from tests.integration.agents.function_tool_approval.review import test_cli_review as cli_review
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.storage.test_currentness import SelectedWorkerFixture
from tests.integration.agents.function_tools.storage.test_launch import SelectedLaunchContract
from tests.integration.substrate.operational import test_notifications_http as http


class SelectedCompletionContract(SelectedWorkerFixture):
    setup_worker = SelectedLaunchContract.setup_worker
    consume = SelectedLaunchContract.consume
    terminal = cli_review.FunctionToolCliReviewTests.terminal

    def interrupted_turn(self):
        custody = self.consume()
        claimed = custody._turn
        custody.close()
        return fail_unpublished_function_tool_turn(self.sessions, claimed, unknown=True)

    def test_successful_reply_leaves_the_http_inbox_empty_after_reopen(self):
        turn = execute_function_tool_cli_turn(self.consume())
        self.assertIs(turn.state, AgentSessionTurnState.COMPLETED)
        self.assertIsNotNone(turn.output_message_id)
        self.assertEqual(len(self.source.requests()), 1)
        endpoint = AppNotificationCenterEndpoint(app_home=self.home, storage_provider=self.reopen())
        with http._client(endpoint) as client:
            response = client.get(http.INBOX, headers=http.AUTH)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["items"], [])
            self.assertEqual(response.json()["unread_count"], 0)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.events.list_events_by_type(event_types=(PUBLISHED,)), ())

    def test_uncertain_turn_publishes_once_and_http_attention_survives_reopen(self):
        turn = self.interrupted_turn()
        self.assertIs(turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        publish_agent_turn_completion(turn.turn_id, storage_provider=self.reopen())
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            events = storage.events.list_events_by_type(event_types=(PUBLISHED,))
        self.assertEqual(len(events), 1)
        endpoint = AppNotificationCenterEndpoint(app_home=self.home, storage_provider=self.reopen())
        with http._client(endpoint) as client:
            response = client.get(http.INBOX, headers=http.AUTH)
            self.assertEqual(response.status_code, 200, response.text)
            body = response.json()
            self.assertEqual(body["unread_count"], 1)
            self.assertEqual(len(body["items"]), 1)
            notice = body["items"][0]
            self.assertEqual(notice["title"], "Agent turn outcome is unknown")
            route = f"{http.INBOX}/{notice['notification_id']}/attention"
            for action in ("read", "dismiss", "read"):
                response = client.post(route, headers=http.AUTH, json={"action": action})
                self.assertEqual(response.status_code, 200, response.text)
            dismissed = response.json()
            self.assertIsNotNone(dismissed["dismissed_at"])
        reopened = AppNotificationCenterEndpoint(app_home=self.home, storage_provider=self.reopen())
        self.assertEqual(reopened.notifications()["items"], [])
        self.assertEqual(reopened.notifications()["unread_count"], 0)
        self.assertEqual(reopened.notifications(include_dismissed=True)["items"], [dismissed])
        self.assertEqual(self.source.requests(), [])


class SQLiteCompletionTests(SelectedCompletionContract, unittest.TestCase):
    def setUp(self):
        self.setup_worker(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLCompletionTests(SelectedCompletionContract, unittest.TestCase):
    def setUp(self):
        self.setup_worker(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen


class SelectedInboxContract:
    def initialize(self):
        with self.provider.session() as storage, storage.transaction() as scope:
            initialize_local_identity_in_session(storage, scope=scope)

    def publish(self, key="completed", **overrides):
        return publish_core_notification(
            "test.owner",
            key,
            "Work completed",
            "Inspect the existing work.",
            storage_provider=overrides.pop("storage_provider", self.reopen()),
            **overrides,
        )

    def endpoint(self, **kwargs):
        return AppNotificationCenterEndpoint(
            app_home=self.home, storage_provider=self.reopen(), **kwargs
        )

    def events(self):
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            return storage.events.list_events()

    def test_concurrent_publication_and_attention_are_atomic_and_monotonic(self):
        with ThreadPoolExecutor(max_workers=3) as workers:
            notices = list(workers.map(lambda _: self.publish(), range(3)))
        self.assertEqual(len({n.notification_id for n in notices}), 1)
        notice = notices[0]
        with ThreadPoolExecutor(max_workers=3) as workers:
            list(
                workers.map(
                    lambda action: self.endpoint().attention(
                        notification_id=notice.notification_id, action=action
                    ),
                    ("read", "dismiss", "read"),
                )
            )
        page = self.endpoint().notifications(include_dismissed=True)
        self.assertEqual(page["unread_count"], 0)
        self.assertIsNotNone(page["items"][0]["dismissed_at"])
        before = self.events()
        self.endpoint().attention(notification_id=notice.notification_id, action="read")
        self.endpoint().attention(notification_id=notice.notification_id, action="dismiss")
        self.assertEqual(self.events(), before)
        events = [e for e in before if e.source == NOTIFICATION_SOURCE]
        self.assertEqual(sum(e.event_type == PUBLISHED for e in events), 1)
        self.assertEqual(sum(e.event_type == DISMISSED for e in events), 1)
        self.assertIn(len(events), (2, 3))

    def test_bulk_attention_rejects_invalid_cutoffs_without_writes(self):
        from branespace.surfaces.http.features.notifications.contracts import (
            NotificationCenterInvalidRequest,
        )

        self.publish()
        cutoff, before = self.endpoint().notifications()["revision"], self.events()
        for options in (
            {"action": [], "through_revision": cutoff},
            {"action": "read", "through_revision": cutoff + 1},
            {"action": "read", "through_revision": True},
            {"action": "read", "through_revision": cutoff, "before": str(cutoff + 1)},
        ):
            with self.subTest(options=options), self.assertRaises(NotificationCenterInvalidRequest):
                self.endpoint().attention_batch(**options)
        self.assertEqual(self.events(), before)

    def test_lost_acknowledgement_retains_one_notice_without_replaying_owner(self):
        provider, checkpoints = self.reopen(), []

        class LostAcknowledgement:
            @contextmanager
            def phase_session(self, **kwargs):
                with provider.phase_session(**kwargs) as owner:
                    checkpoints.append("writer")
                    yield owner
                checkpoints.append("owner_returned")
                raise RuntimeError("injected acknowledgement loss")

        with self.assertRaises(NotificationPublicationError):
            self.publish(storage_provider=LostAcknowledgement())
        self.assertEqual(checkpoints, ["writer", "owner_returned"])
        self.assertEqual(len(self.endpoint().notifications()["items"]), 1)
        self.assertEqual(sum(e.event_type == PUBLISHED for e in self.events()), 1)

    def test_corrupt_projection_is_unavailable_and_never_repaired_by_read(self):
        notice = self.publish()
        before = self.events()
        with self.reopen().session() as storage, storage.transaction():
            storage._connection.execute("UPDATE notifications SET title='inconsistent'")
        with self.assertRaises(NotificationCenterUnavailable):
            self.endpoint().notifications()
        with self.assertRaises(NotificationCenterUnavailable):
            self.endpoint().attention(notification_id=notice.notification_id, action="read")
        with self.assertRaises(NotificationPublicationError):
            self.publish()
        self.assertEqual(self.events(), before)


class SQLiteInboxTests(SelectedInboxContract, unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        initialize_selected_core(self.home)
        self.provider = self.reopen()
        self.initialize()

    def reopen(self):
        return self.enterContext(select_core_storage(self.home)).conversation_storage()

    def test_final_batch_projection_validation_failure_rolls_back_all_changes(self):
        from branespace.data_layer.sqlite.substrate.notifications.repository import (
            SQLiteNotificationRepository,
        )
        from branespace.kernel.domain.substrate.notifications import NotificationsUnavailable

        self.publish("final-check")
        endpoint = AppNotificationCenterEndpoint(app_home=self.home, storage_provider=self.provider)
        cutoff, before = endpoint.notifications()["revision"], self.events()
        original = SQLiteNotificationRepository._ready
        calls = 0

        def validate(repository):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise NotificationsUnavailable("injected final projection failure")
            return original(repository)

        with (
            patch.object(SQLiteNotificationRepository, "_ready", validate),
            self.assertRaises(NotificationCenterUnavailable),
        ):
            endpoint.attention_batch(action="read", through_revision=cutoff)
        self.assertEqual(calls, 2)
        self.assertEqual(self.events(), before)
        self.assertEqual(endpoint.notifications()["unread_count"], 1)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLInboxTests(SelectedInboxContract, unittest.TestCase):
    def setUp(self):
        from tests.integration.relevance.storage.fixture import select_initialized_native_provider
        from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture

        native = PostgreSQLRestoreFixture()
        self.addCleanup(native.doCleanups)
        native.setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.destination, self.native_operator_destination = native.runtime, native.operator
        self.store_id = native.identity.store_id
        # Runtime DML has no CREATE/TRUNCATE authority; setup retains the exact
        # operator only for explicit disposable corruption, never runtime access.
        self.provider = select_initialized_native_provider(
            self,
            native.provider(),
            engine="postgresql",
            identity=native.identity,
        )
        self.initialize()

    def reopen(self):
        return self.provider
