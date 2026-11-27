"""Personal completion notices and attention on the captured Core store."""

import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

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
    NotificationEvidence,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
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

    def test_lost_conversation_ownership_cannot_publish_outcome_or_repeat_work(self):
        with patch(
            "branespace.app.services.governance.notifications.completions._publish_completion",
            side_effect=NotificationPublicationError("disposable notice outage"),
        ):
            turn = self.interrupted_turn()
        self.assertIs(turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        with self.reopen().session() as storage, storage.transaction():
            storage._connection.execute("DELETE FROM resource_ownerships")
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            before = storage.events.list_events()
            self.assertEqual(storage.events.list_events_by_type(event_types=(PUBLISHED,)), ())
        publish_agent_turn_completion(turn.turn_id, storage_provider=self.reopen())
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.events.list_events(), before)
            self.assertEqual(storage.turns.get(turn.turn_id), turn)
        self.assertEqual(self.source.requests(), [])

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

    def test_unavailable_inbox_does_not_change_completed_turn_or_repeat_model(self):
        with self.reopen().session() as storage, storage.transaction():
            storage._connection.execute("DELETE FROM notification_projection")
        turn = execute_function_tool_cli_turn(self.consume())
        self.assertIs(turn.state, AgentSessionTurnState.COMPLETED)
        self.assertIsNotNone(turn.output_message_id)
        self.assertEqual(len(self.source.requests()), 1)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.events.list_events_by_type(event_types=(PUBLISHED,)), ())
        with self.assertRaises(NotificationCenterUnavailable):
            AppNotificationCenterEndpoint(
                app_home=self.home, storage_provider=self.reopen()
            ).notifications()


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
    def test_core_publication_uses_one_writer_without_a_preliminary_session(self):
        provider, acquisitions = self.reopen(), []

        class OwnedWriter:
            def session(self, **kwargs):
                raise AssertionError("Core publication must not open a preliminary session")

            @contextmanager
            def phase_session(self, **kwargs):
                acquisitions.append(kwargs)
                with provider.phase_session(**kwargs) as owner:
                    yield owner

        notice = self.publish(storage_provider=OwnedWriter())
        self.assertEqual(len(acquisitions), 1)
        self.assertEqual(
            self.endpoint().notifications()["items"][0]["notification_id"], notice.notification_id
        )
        self.assertEqual(sum(event.event_type == PUBLISHED for event in self.events()), 1)

    def test_pinned_corpus_and_notification_reads_require_history_and_cleanup(self):
        from branespace.app.services.agents.sessions.contracts.errors import AgentSessionUnavailable
        from branespace.app.services.agents.sessions.projections.corpus_revision import (
            read_agent_session_corpus_revision_details,
        )

        provider = self.reopen()
        with provider.session(readonly=True) as storage, storage.read_snapshot():
            history = storage.history.current()

        class UnconfirmedRelease:
            @contextmanager
            def phase_session(self, **kwargs):
                with provider.phase_session(**kwargs) as owner:
                    session = owner._session
                    yield owner
                session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

        for label, read, error in (
            (
                "corpus",
                lambda owner, pin: read_agent_session_corpus_revision_details(
                    app_home=self.home, storage_provider=owner, expected_history=pin
                ),
                AgentSessionUnavailable,
            ),
            (
                "notifications",
                lambda owner, pin: AppNotificationCenterEndpoint(
                    app_home=self.home, storage_provider=owner, expected_history=pin
                ).notifications(),
                NotificationCenterUnavailable,
            ),
        ):
            with self.subTest(owner=label):
                self.assertIsNotNone(read(provider, history))
                with self.assertRaises(error):
                    read(
                        provider,
                        replace(history, identity=replace(history.identity, store_id=str(uuid4()))),
                    )
                with self.assertRaises(error):
                    read(UnconfirmedRelease(), history)

    def test_notification_active_callback_keeps_original_session_boundary(self):
        from branespace.app.services.governance.notifications.storage import notification_session

        provider = self.reopen()
        with provider.session(readonly=True) as storage, storage.read_snapshot():
            history = storage.history.current()
        calls = []

        class CallbackProvider:
            session = provider.session

            def phase_session(self, **kwargs):
                raise AssertionError("A caller callback must keep its original storage boundary.")

        with notification_session(
            CallbackProvider(),
            readonly=True,
            expected_history=history,
            require_active=lambda: calls.append("current"),
        ) as (service, scope):
            self.assertIsNone(scope)
            self.assertEqual(service.list_page().items, ())
        self.assertEqual(calls, ["current"] * 4)

    def test_absent_local_scope_closes_publication_and_background_reads(self):
        provider = self.reopen()

        class MissingLocalScope:
            @contextmanager
            def session(self, *, readonly=False):
                with (
                    provider.session(readonly=readonly) as storage,
                    patch.object(storage.local_identity, "read", return_value=None),
                ):
                    yield storage

            @contextmanager
            def phase_session(self, **kwargs):
                with (
                    provider.phase_session(**kwargs) as owner,
                    patch.object(owner._session.local_identity, "read", return_value=None),
                ):
                    yield owner

        before = self.events()
        endpoint = AppNotificationCenterEndpoint(
            app_home=self.home, storage_provider=MissingLocalScope()
        )
        with self.assertRaises(NotificationPublicationError):
            self.publish(storage_provider=MissingLocalScope())
        with self.assertRaises(NotificationCenterUnavailable):
            endpoint.notifications()
        with self.assertRaises(NotificationCenterUnavailable):
            endpoint.background_work()
        self.assertEqual(self.events(), before)

    def test_missing_local_identity_projection_closes_publication_and_http_attention(self):
        notice = self.publish()
        before = self.events()
        with self.reopen().session() as storage, storage.transaction():
            storage._connection.execute("DELETE FROM local_identity_bindings")
        with self.assertRaises(NotificationPublicationError):
            self.publish("after-identity-loss")
        with http._client(self.endpoint()) as client:
            for path in (http.INBOX, http.WORK):
                response = client.get(path, headers=http.AUTH)
                self.assertEqual(response.status_code, 503, response.text)
                self.assertNotIn(notice.notification_id, response.text)
            response = client.post(
                f"{http.INBOX}/{notice.notification_id}/attention",
                headers=http.AUTH,
                json={"action": "read"},
            )
            self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(self.events(), before)

    def test_declared_keyword_projection_supports_publication_and_attention(self):
        from branespace.kernel.domain.substrate.notifications import NotificationDraft
        from branespace.kernel.services.status.notifications import NotificationService

        with self.provider.session() as session:
            put = session.notifications.put

            def project(notification, *, event):
                return put(notification=notification, event=event)

            service = NotificationService(
                store=session.notifications,
                events=session.events,
                branes=session.branes,
                relations=session.relations,
                transactions=session,
            )
            with patch.object(session.notifications, "put", project):
                with session.transaction() as scope:
                    notice = service.publish(
                        NotificationDraft(
                            source_kind="kernel",
                            source_id="test.owner",
                            source_key="keyword",
                            title="Completed",
                            body="Inspect the work.",
                        ),
                        scope=scope,
                    )
                with session.transaction() as scope:
                    service.mark_read(notice.notification_id, scope=scope)
                with session.transaction() as scope:
                    dismissed = service.dismiss(notice.notification_id, scope=scope)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.notifications.get(notice.notification_id), dismissed)
            self.assertEqual(session.notifications.unread_count(), 0)
            self.assertTrue(dismissed.is_dismissed)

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

    def test_pagination_deduplication_case_sensitive_keys_and_immutable_content(self):
        notices = [self.publish(key) for key in ("first", "FIRST", "last")]
        self.assertEqual(self.publish("first"), notices[0])
        with self.assertRaises(NotificationPublicationError):
            publish_core_notification(
                "test.owner",
                "first",
                "Changed",
                "Changed immutable facts.",
                storage_provider=self.reopen(),
            )
        before = self.events()
        first = self.endpoint().notifications(limit=2)
        self.assertEqual(first["unread_count"], 3)
        self.assertEqual(
            [n["notification_id"] for n in first["items"]],
            [n.notification_id for n in reversed(notices[1:])],
        )
        second = self.endpoint().notifications(before=first["next_cursor"])
        self.assertEqual(
            [n["notification_id"] for n in second["items"]], [notices[0].notification_id]
        )
        self.assertIsNone(second["next_cursor"])
        self.assertEqual(self.events(), before)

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

    def test_projection_write_failure_rolls_back_event_graph_and_attention(self):
        provider = self.reopen()
        before = self.events()
        writes, acquisitions = [], []

        def fail_projection(*args, **kwargs):
            writes.append("put")
            raise RuntimeError("injected")

        class BrokenProjection:
            @contextmanager
            def phase_session(self, **kwargs):
                with (
                    provider.phase_session(**kwargs) as owner,
                    patch.object(owner._session.notifications, "put", side_effect=fail_projection),
                ):
                    acquisitions.append("writer")
                    yield owner

        with self.assertRaises(NotificationPublicationError):
            self.publish(storage_provider=BrokenProjection())
        self.assertEqual(acquisitions, ["writer"])
        self.assertEqual(writes, ["put"])
        self.assertEqual(self.events(), before)
        self.assertEqual(self.endpoint().notifications()["items"], [])

    def test_bulk_attention_covers_older_pages_and_excludes_new_arrivals(self):
        for index in range(52):
            self.publish(f"batch-{index}")
        cutoff = self.endpoint().notifications()["revision"]
        later = self.publish("later")
        first = self.endpoint().attention_batch(action="read", through_revision=cutoff)
        self.assertEqual(first["changed_count"], 50)
        self.assertEqual(first["unread_count"], 3)
        self.assertIsNotNone(first["next_cursor"])
        events = self.events()
        replay = self.endpoint().attention_batch(action="read", through_revision=cutoff)
        self.assertEqual(replay["changed_count"], 0)
        self.assertEqual(replay["next_cursor"], first["next_cursor"])
        self.assertEqual(self.events(), events)
        last = self.endpoint().attention_batch(
            action="read", through_revision=cutoff, before=first["next_cursor"]
        )
        self.assertEqual(last["changed_count"], 2)
        self.assertEqual(last["unread_count"], 1)
        self.assertIsNone(last["next_cursor"])
        before = None
        dismissed = 0
        while True:
            batch = self.endpoint().attention_batch(
                action="dismiss", through_revision=cutoff, before=before
            )
            dismissed += batch["changed_count"]
            before = batch["next_cursor"]
            if before is None:
                break
        self.assertEqual(dismissed, 52)
        page = self.endpoint().notifications()
        self.assertEqual([row["notification_id"] for row in page["items"]], [later.notification_id])
        self.assertEqual(page["unread_count"], 1)
        history = self.endpoint().notifications(limit=100, include_dismissed=True)
        self.assertEqual(sum(row["dismissed_at"] is not None for row in history["items"]), 52)
        self.assertEqual(
            self.endpoint().attention_batch(action="read", through_revision=0)["changed_count"], 0
        )

    def test_attention_filters_apply_before_pagination_without_changing_global_count(self):
        notices = [self.publish(f"filtered-{index}") for index in range(5)]
        endpoint = self.endpoint()
        for index in (1, 2):
            endpoint.attention(notification_id=notices[index].notification_id, action="dismiss")
        endpoint.attention(notification_id=notices[4].notification_id, action="read")
        events = self.events()
        for attention_filter, indices in (("dismissed", (2, 1)), ("unread", (3, 0))):
            with self.subTest(attention_filter=attention_filter):
                first = endpoint.notifications(limit=1, attention_filter=attention_filter)
                self.assertEqual(
                    first["items"][0]["notification_id"], notices[indices[0]].notification_id
                )
                self.assertEqual(first["unread_count"], 2)
                self.assertIsNotNone(first["next_cursor"])
                second = endpoint.notifications(
                    limit=1,
                    before=first["next_cursor"],
                    attention_filter=attention_filter,
                    include_dismissed=True,
                )
                self.assertEqual(
                    second["items"][0]["notification_id"], notices[indices[1]].notification_id
                )
                self.assertIsNone(second["next_cursor"])
        self.assertEqual(self.events(), events)

    def test_failed_bulk_attention_rolls_back_the_entire_batch(self):
        for index in range(3):
            self.publish(f"batch-{index}")
        cutoff = self.endpoint().notifications()["revision"]
        provider, before = self.reopen(), self.events()

        class BrokenProjection:
            @contextmanager
            def phase_session(self, **kwargs):
                with provider.phase_session(**kwargs) as owner:
                    storage = owner._session
                    put, calls = storage.notifications.put, 0

                    def fail_second(*args, **kwargs):
                        nonlocal calls
                        calls += 1
                        if calls == 2:
                            raise ValueError("private storage failure")
                        return put(*args, **kwargs)

                    with patch.object(storage.notifications, "put", fail_second):
                        yield owner

        with self.assertRaises(NotificationCenterUnavailable):
            AppNotificationCenterEndpoint(
                app_home=self.home, storage_provider=BrokenProjection()
            ).attention_batch(action="read", through_revision=cutoff)
        self.assertEqual(self.events(), before)
        self.assertEqual(self.endpoint().notifications()["unread_count"], 3)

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

    def test_foreign_history_withholds_reads_and_mutations(self):
        notice = self.publish()
        before = self.events()
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            history = storage.history.current()
        foreign = replace(history, identity=replace(history.identity, store_id=str(uuid4())))
        endpoint = self.endpoint(expected_history=foreign)
        with self.assertRaises(NotificationCenterUnavailable):
            endpoint.notifications()
        with self.assertRaises(NotificationCenterUnavailable):
            endpoint.attention(notification_id=notice.notification_id, action="dismiss")
        with self.assertRaises(NotificationPublicationError):
            self.publish("later", expected_history=foreign)
        self.assertEqual(self.events(), before)

    def test_foreign_participant_cannot_join_read_or_writer(self):
        with self.reopen().session() as first, self.reopen().session(readonly=True) as second:
            first.notifications = second.notifications
            with self.assertRaises(TransactionScopeError), first.read_snapshot():
                self.fail("mixed inbox participant entered read snapshot")
            with self.assertRaises(TransactionScopeError), first.transaction() as scope:
                first.require_participants(scope)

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

    def test_missing_marker_is_unavailable_even_for_an_empty_page(self):
        self.publish()
        before = self.events()
        with self.reopen().session() as storage, storage.transaction():
            storage._connection.execute("DELETE FROM notification_projection")
        with self.assertRaises(NotificationCenterUnavailable):
            self.endpoint().notifications(before="1")
        self.assertEqual(self.events(), before)

    def test_rebuild_from_events_preserves_read_dismissal_and_links_without_producing(self):
        notice = self.publish(evidence=(NotificationEvidence("job", "synthetic-job"),))
        self.endpoint().attention(notification_id=notice.notification_id, action="read")
        self.endpoint().attention(notification_id=notice.notification_id, action="dismiss")
        expected = self.endpoint().notifications(include_dismissed=True)
        before = self.events()
        with self.reopen().session() as storage, storage.transaction():
            storage.notifications.rebuild()
        actual = self.endpoint().notifications(include_dismissed=True)
        for key in ("items", "unread_count", "next_cursor", "revision"):
            self.assertEqual(actual[key], expected[key])
        self.assertEqual(self.events(), before)

    def test_history_loss_after_read_or_write_withholds_result_and_aborts_writer(self):
        self.publish()
        provider = self.reopen()
        before = self.events()
        changed = []

        def replace_history_after(storage, stack, name):
            original = getattr(storage.notifications, name)

            def lose_history(*args, **kwargs):
                result = original(*args, **kwargs)
                changed.append(name)
                if name == "put":
                    # Writer admission owns history validation. Change its
                    # captured pin instead of patching an obsolete helper read.
                    storage._expected_history = replace(
                        storage.history.current(),
                        history_id=str(uuid4()),
                    )
                else:
                    stack.enter_context(
                        patch.object(
                            storage.history,
                            "require_current",
                            side_effect=ValueError("history lost"),
                        )
                    )
                return result

            stack.enter_context(patch.object(storage.notifications, name, lose_history))

        class ChangedHistory:
            @contextmanager
            def session(self, *, readonly=False):
                with provider.session(readonly=readonly) as storage, ExitStack() as stack:
                    replace_history_after(storage, stack, "list_page" if readonly else "put")
                    yield storage

            @contextmanager
            def phase_session(self, **kwargs):
                with provider.phase_session(**kwargs) as owner, ExitStack() as stack:
                    replace_history_after(owner._session, stack, "put")
                    yield owner

        with self.assertRaises(NotificationCenterUnavailable):
            AppNotificationCenterEndpoint(
                app_home=self.home, storage_provider=ChangedHistory()
            ).notifications()
        with self.assertRaises(NotificationPublicationError):
            self.publish("later", storage_provider=ChangedHistory())
        self.assertEqual(changed, ["list_page", "put"])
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

    def test_batch_validates_one_page_and_final_state_for_both_attention_commands(self):
        from branespace.app.services.governance.notifications.storage import notification_session
        from branespace.data_layer.sqlite.substrate.notifications.repository import (
            SQLiteNotificationRepository,
        )
        from branespace.kernel.domain.substrate.notifications import NotificationDraft

        with notification_session(self.provider) as (service, scope):
            for index in range(51):
                service.publish(
                    NotificationDraft(
                        source_kind="kernel",
                        source_id="test.owner",
                        source_key=f"batch-{index}",
                        title="Completed",
                        body="Inspect existing work.",
                    ),
                    scope=scope,
                )
        endpoint = AppNotificationCenterEndpoint(app_home=self.home, storage_provider=self.provider)
        cutoff = endpoint.notifications()["revision"]
        original = SQLiteNotificationRepository._ready
        for action in ("read", "dismiss"):
            with (
                self.subTest(action=action),
                patch.object(
                    SQLiteNotificationRepository,
                    "_ready",
                    autospec=True,
                    side_effect=original,
                ) as readiness,
            ):
                result = endpoint.attention_batch(action=action, through_revision=cutoff)
                self.assertEqual(result["changed_count"], 50)
                self.assertIsNotNone(result["next_cursor"])
                self.assertEqual(readiness.call_count, 2)
        remaining = endpoint.notifications()
        self.assertEqual(len(remaining["items"]), 1)
        self.assertEqual(remaining["unread_count"], 1)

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
