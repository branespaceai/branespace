"""Selected Notification Center work pages retain the existing execution owners."""

import os
import unittest
from contextlib import contextmanager
from dataclasses import asdict, replace
from threading import Event, Thread
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.server.features.substrate_inspection.notifications import (
    AppNotificationCenterEndpoint,
)
from branespace.app.services.agents.runs.core.context import AgentRunConversationHistorySource
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
    fail_unpublished_function_tool_turn,
)
from branespace.app.services.substrate_inspection.work.dtos import BackgroundWorkUnavailable
from branespace.app.services.substrate_inspection.work.queries import read_background_work
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.memory.revectorization_primitives import MEMORY_REVECTORIZE_JOB_TYPE
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RELEVANCE_HOST_PROJECTION_JOB_TYPE,
    RelevanceHostProjectionCoverageState,
    RelevanceHostProjectionOperationKind,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.integration.agents.function_tool_approval.review import test_cli_review as cli_review
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.storage.test_currentness import SelectedWorkerFixture
from tests.integration.agents.function_tools.storage.test_launch import SelectedLaunchContract
from tests.integration.relevance.custody.test_selected_projection_coordination import (
    SelectedProjectionContract,
)
from tests.integration.substrate.operational import test_notifications_http as http
from tests.integration.substrate.persistence import test_conversation_storage as native
from tests.integration.substrate.persistence import test_runtime_storage as runtime_fixture
from tests.integration.substrate.status import test_selected_notifications as inbox
from tests.support.agents.sequential import selected_runtime as standard


class SelectedWorkContract(SelectedWorkerFixture):
    setup_worker = SelectedLaunchContract.setup_worker
    consume = SelectedLaunchContract.consume
    terminal = cli_review.FunctionToolCliReviewTests.terminal

    def test_actual_run_is_one_item_and_completion_removes_it_without_extra_dispatch(self):
        custody = self.consume()
        claimed = custody._turn
        endpoint = AppNotificationCenterEndpoint(app_home=self.home, storage_provider=self.reopen())
        with http._client(endpoint) as client:
            response = client.get(http.WORK + "?limit=1", headers=http.AUTH)
            self.assertEqual(response.status_code, 200, response.text)
            page = response.json()
            self.assertEqual(page["total_count"], 1)
            self.assertEqual(len(page["items"]), 1)
            item = page["items"][0]
            self.assertEqual(item["turn_id"], claimed.turn_id)
            self.assertEqual(item["job_id"], claimed.job_id)
            self.assertEqual(item["run_id"], claimed.run_id)
            self.assertEqual(item["owner_state"], "running")
            self.assertIsNone(item["progress"])
            self.assertEqual(self.source.requests(), [])
            execute_function_tool_cli_turn(custody)
            response = client.get(http.WORK, headers=http.AUTH)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["items"], [])
            self.assertEqual(response.json()["total_count"], 0)
        self.assertEqual(len(self.source.requests()), 1)

    def test_unknown_turn_keeps_unfinished_job_as_one_item_and_reads_cannot_retry(self):
        custody = self.consume()
        turn = fail_unpublished_function_tool_turn(self.sessions, custody._turn, unknown=True)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            before = storage.events.list_events()
        for _ in range(2):
            page = read_background_work(self.home, storage_provider=self.reopen(), limit=1)
            self.assertEqual(page.total_count, 1)
            self.assertEqual(page.items[0].turn_id, turn.turn_id)
            self.assertEqual(page.items[0].job_id, turn.job_id)
            self.assertEqual(page.items[0].owner_state, "outcome_unknown")
            self.assertIn(page.items[0].job_state, ("queued", "running"))
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.events.list_events(), before)
        self.assertEqual(self.source.requests(), [])

    def test_initial_review_is_visible_without_inventing_a_job(self):
        self.prepare_owner()
        page = read_background_work(self.home, storage_provider=self.reopen())
        self.assertEqual(page.total_count, 1)
        self.assertEqual(page.items[0].turn_id, self.turn.turn_id)
        self.assertIsNone(page.items[0].job_id)
        self.assertIsNone(page.items[0].progress)
        self.assertEqual(self.source.requests(), [])


class SQLiteWorkTests(SelectedWorkContract, unittest.TestCase):
    def setUp(self):
        self.setup_worker(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLWorkTests(SelectedWorkContract, unittest.TestCase):
    def setUp(self):
        self.setup_worker(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen


class SelectedStandardWorkContract(standard.SelectedStandardAgentFixture):
    @contextmanager
    def active_standard(self):
        model = standard._ExecutionModel()
        self.prepare_case(model=model)
        custody, _ = self.compose_commands()
        entered, release = Event(), Event()
        results, failures = [], []
        original = standard._ExecutionModelHandler.do_POST

        def paused(handler):
            if handler.path in {"/api/generate", "/api/chat"} and not entered.is_set():
                entered.set()
                if not release.wait(45):
                    raise AssertionError("work inspection did not release the model fixture")
            return original(handler)

        def run():
            try:
                results.append(
                    self.runner.invoke(
                        claimed=self.claimed,
                        goal_text_blocks=("Hello.",),
                        artifact_blocks=(),
                        conversation_history=AgentRunConversationHistorySource(
                            messages=(), truncated=False
                        ),
                        workspace=self.workspace,
                        activity_sink=lambda *_: None,
                    )
                )
            except BaseException as error:
                failures.append(error)

        with patch.object(standard._ExecutionModelHandler, "do_POST", paused):
            worker = Thread(target=run, daemon=True)
            worker.start()
            try:
                self.assertTrue(entered.wait(30), (results, failures))
                with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
                    turn = storage.turns.get(self.claimed.turn_id)
                    self.assertIsNone(turn.job_id)
                    self.assertIsNone(turn.run_id)
                    (job,) = tuple(
                        job for job in storage.runtime.list_jobs() if job.job_type == "agent.run.v1"
                    )
                    (run_record,) = storage.runtime.list_runs_for_job(job.id)
                yield model, job, run_record
            finally:
                release.set()
                worker.join(45)
                if worker.is_alive():
                    custody.close()
                    worker.join(5)
                self.assertFalse(worker.is_alive(), "standard Agent did not settle")
            if failures:
                raise failures[0]
            self.assertEqual(len(results), 1)
            self.result = results[0]

    def test_live_standard_turn_is_one_http_item_until_conversation_settlement(self):
        with self.active_standard() as (model, job, run):
            endpoint = AppNotificationCenterEndpoint(
                app_home=self.home, storage_provider=self.reopen()
            )
            with http._client(endpoint) as client:
                self.assertEqual(client.get(http.WORK).status_code, 401)
                with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
                    before = storage.events.list_events()
                response = client.get(http.WORK + "?limit=1", headers=http.AUTH)
                self.assertEqual(response.status_code, 200, response.text)
                page = response.json()
                self.assertEqual(page["total_count"], 1)
                self.assertFalse(page["has_more"])
                self.assertIsNone(page["next_cursor"])
                (item,) = page["items"]
                self.assertEqual(
                    (item["turn_id"], item["job_id"], item["run_id"]),
                    (self.claimed.turn_id, job.id, run.id),
                )
                self.assertEqual((item["owner_state"], item["job_state"]), ("running", "running"))
                self.assertIn("no-store", response.headers["cache-control"])
                self.assertNotIn("Hello.", response.text)
                with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
                    self.assertEqual(storage.events.list_events(), before)
        self.assertEqual(self.result.state, "succeeded", self.result)
        with http._client(endpoint) as client:
            response = client.get(http.WORK, headers=http.AUTH)
            self.assertEqual(response.status_code, 200, response.text)
            (item,) = response.json()["items"]
            self.assertEqual((item["job_id"], item["run_id"]), (job.id, run.id))
            self.assertEqual(item["owner_state"], "running")
            self.assertEqual(item["job_state"], "completed")
            self.service.complete_sequential_turn(
                claimed=self.claimed,
                generation_id=self.generation,
                response_payload=self.result.response_payload,
                agent_run_invocation_id=self.result.agent_run_invocation_id,
            )
            response = client.get(http.WORK, headers=http.AUTH)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual((response.json()["items"], response.json()["total_count"]), ([], 0))
        self.assertEqual(model.server.retention_calls, 1)

    def test_missing_exact_receipt_never_guesses_a_link_from_running_work(self):
        with self.active_standard() as (_, job, _):
            with self.reopen().session() as storage, storage.transaction():
                changed = storage._connection.execute(
                    "UPDATE command_idempotency SET profile_namespace='fixture.unrelated' "
                    "WHERE command_name='kernel.agent_runs.invoke' "
                    "AND profile_namespace='agent.run.sequential.trusted_host.v1'"
                )
                self.assertEqual(changed.rowcount, 1)
            try:
                before = inbox.SelectedInboxContract.events(self)
                page = read_background_work(self.home, storage_provider=self.reopen(), limit=1)
                following = read_background_work(
                    self.home, storage_provider=self.reopen(), limit=1, cursor=page.next_cursor
                )
                self.assertEqual((page.total_count, following.total_count), (2, 2))
                self.assertTrue(page.has_more)
                self.assertFalse(following.has_more)
                items = page.items + following.items
                self.assertEqual({item.kind for item in items}, {"agent_turn", "job"})
                orphan = next(item for item in items if item.kind == "job")
                self.assertEqual(orphan.job_id, job.id)
                self.assertIsNone(orphan.turn_id)
                self.assertIsNone(orphan.run_id)
                self.assertEqual(inbox.SelectedInboxContract.events(self), before)
            finally:
                with self.reopen().session() as storage, storage.transaction():
                    storage._connection.execute(
                        "UPDATE command_idempotency "
                        "SET profile_namespace='agent.run.sequential.trusted_host.v1' "
                        "WHERE profile_namespace='fixture.unrelated'"
                    )
        self.assertEqual(self.result.state, "succeeded", self.result)

    def test_unknown_turn_retains_early_running_job_without_mutation_or_replay(self):
        with self.active_standard() as (_, job, run):
            unknown = self.service.fail_turn(
                claimed=self.claimed,
                generation_id=self.generation,
                reason_code="fixture_lost_owner_readback",
                reason="Synthetic unknown outcome.",
                outcome_unknown=True,
            )
            self.assertEqual(unknown.state.value, "outcome_unknown")
            self.assertIsNone(unknown.job_id)
            before = inbox.SelectedInboxContract.events(self)
            for _ in range(2):
                page = read_background_work(self.home, storage_provider=self.reopen(), limit=1)
                self.assertEqual(page.total_count, 1)
                (item,) = page.items
                self.assertEqual(
                    (item.turn_id, item.job_id, item.run_id), (unknown.turn_id, job.id, run.id)
                )
                self.assertEqual((item.owner_state, item.job_state), ("outcome_unknown", "running"))
            self.assertEqual(inbox.SelectedInboxContract.events(self), before)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.turns.get(unknown.turn_id), unknown)
            self.assertEqual(len(storage.runtime.list_runs_for_job(job.id)), 1)


class SQLiteStandardWorkTests(SelectedStandardWorkContract, unittest.TestCase):
    setUp = runtime_fixture.SQLiteRuntimeStorageTests.setUp
    reopen = runtime_fixture.SQLiteRuntimeStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLStandardWorkTests(SelectedStandardWorkContract, unittest.TestCase):
    setUp = native.PostgreSQLConversationStorageTests.setUp
    reopen = native.PostgreSQLConversationStorageTests.reopen


class SelectedWorkPageContract:
    initialize = inbox.SelectedInboxContract.initialize
    events = inbox.SelectedInboxContract.events

    def read(self, **values):
        return read_background_work(self.home, **{"storage_provider": self.reopen(), **values})

    def test_missing_turn_ownership_closes_counts_before_pagination(self):
        import base64
        import json

        from tests.integration.substrate.persistence import test_personal_turn_storage as turns

        self.storage = self.reopen()
        turns.PersonalTurnContract.create(self, turns.DIRECT, claim_generation=str(uuid4()))
        with self.reopen().session() as storage, storage.transaction():
            storage._connection.execute("DELETE FROM resource_ownerships")
        before = self.events()
        cursor = (
            base64.urlsafe_b64encode(json.dumps([1, "9999", "turn:future"]).encode())
            .decode()
            .rstrip("=")
        )
        for selected_cursor in (None, cursor):
            with self.subTest(cursor=selected_cursor), self.assertRaises(BackgroundWorkUnavailable):
                self.read(cursor=selected_cursor)
        self.assertEqual(self.events(), before)

    def test_another_canonical_principal_cannot_appear_in_personal_work(self):
        import base64
        import json
        from types import SimpleNamespace

        from branespace.app.services.agents.sessions.lifecycle.private_storage import (
            create_private_conversation_in_transaction,
        )
        from tests.integration.substrate.persistence import test_conversation_storage as native
        from tests.integration.substrate.persistence import test_personal_turn_storage as turns

        other = native.ConversationStorageContract.provision_scope(self)
        with self.reopen().session() as session, session.transaction() as scope:
            conversation, _ = create_private_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=other,
                clock=native._clock,
                authority_scope="foreign-work-fixture",
                idempotency_key=str(uuid4()),
            )
        self.storage = self.reopen()
        with patch.object(
            turns,
            "create_session",
            return_value=SimpleNamespace(
                session=SimpleNamespace(session_id=conversation.conversation_id)
            ),
        ):
            turn = turns.PersonalTurnContract.create(self, turns.DIRECT, actor=other.principal_id)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertIsNotNone(
                session.conversations.get_private_session(turn.conversation_id, other)
            )
        before = self.events()
        cursor = (
            base64.urlsafe_b64encode(json.dumps([1, "9999", "turn:future"]).encode())
            .decode()
            .rstrip("=")
        )
        for selected_cursor in (None, cursor):
            with self.subTest(cursor=selected_cursor), self.assertRaises(BackgroundWorkUnavailable):
                self.read(cursor=selected_cursor)
        self.assertEqual(self.events(), before)

    def jobs(self, count, *, completed=False, job_type="synthetic.work"):
        result = []
        with self.reopen().session() as storage, storage.transaction() as scope:
            runtime = RuntimeService(
                runtime=storage.runtime, events=storage.events, transactions=storage.transactions
            )
            for _ in range(count):
                job = runtime.create_job_in_current_transaction(
                    scope=scope,
                    job_type=job_type,
                    payload={"content": "private-work-sentinel"},
                    actor_id=None,
                )
                if completed:
                    for state in (JobState.RUNNING, JobState.COMPLETED):
                        job = runtime.transition_job_in_current_transaction(
                            scope=scope, job_id=job.id, state=state, actor_id=None
                        )
                result.append(job)
            storage._connection.execute("UPDATE jobs SET created_at='2026-10-06T12:00:00.000Z'")
        return result

    def test_filtering_precedes_pagination_and_equal_timestamps_have_stable_order(self):
        self.jobs(105, completed=True)
        active = self.jobs(3)
        before = self.events()
        first = self.read(limit=2)
        second = self.read(limit=2, cursor=first.next_cursor)
        self.assertEqual(first.total_count, 3)
        self.assertTrue(first.has_more)
        self.assertFalse(second.has_more)
        self.assertEqual(
            [v.job_id for v in (*first.items, *second.items)], sorted(j.id for j in active)
        )
        self.assertNotIn("private-work-sentinel", repr(asdict(first)))
        self.assertTrue(first.observed_at.endswith("Z"))
        self.assertEqual(self.events(), before)

    def test_orphan_agent_job_has_no_invented_owner_or_progress(self):
        self.jobs(1, job_type="agent.run.v1")
        (item,) = self.read().items
        self.assertEqual(item.owner_state, "owner_unavailable")
        self.assertIsNone(item.session_id)
        self.assertIsNone(item.progress)

    def test_index_finalization_and_unknown_are_read_only_through_http_and_reopen(self):
        fixture = SelectedProjectionContract()
        with self.reopen().session() as storage:
            record = fixture.create(storage)
        endpoint = AppNotificationCenterEndpoint(app_home=self.home, storage_provider=self.reopen())
        with http._client(endpoint) as client:
            before = self.events()
            response = client.get(http.WORK, headers=http.AUTH)
            self.assertEqual(response.status_code, 200, response.text)
            page = response.json()
            self.assertEqual(page["total_count"], 1)
            (item,) = page["items"]
            self.assertEqual(item["kind"], "relevance_index")
            self.assertEqual(item["job_id"], record.job_id)
            self.assertEqual(item["owner_state"], "finalizing")
            self.assertEqual(
                item["progress"], {"unit": "source_revisions", "completed": 0, "total": 0}
            )
            self.assertEqual(self.events(), before)
        with self.reopen().session() as storage:
            opened = fixture.begin(
                storage,
                fixture.acquire(storage, record),
                RelevanceHostProjectionOperationKind.FINALIZE,
            )
            with storage.transaction():
                record = storage.relevance_projections.freeze_after_unknown_provider_effect(
                    **fixture.fences(opened),
                    expected_lifecycle_state=opened.lifecycle_state,
                    expected_inflight_operation=opened.inflight_operation,
                    terminal_provider_outcome_digest="sha256:" + "6" * 64,
                )
        before = self.events()
        for _ in range(2):
            endpoint = AppNotificationCenterEndpoint(
                app_home=self.home, storage_provider=self.reopen()
            )
            with http._client(endpoint) as client:
                response = client.get(http.WORK, headers=http.AUTH)
                self.assertEqual(response.status_code, 200, response.text)
                (item,) = response.json()["items"]
                self.assertEqual(item["owner_state"], "outcome_unknown")
                self.assertEqual(item["job_state"], "running")
                self.assertEqual(
                    item["progress"], {"unit": "source_revisions", "completed": 0, "total": 0}
                )
                self.assertNotIn("authorization", response.text)
            with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
                self.assertEqual(storage.relevance_projections.get(record.job_id), record)
                self.assertEqual(storage.events.list_events(), before)

    def test_index_progress_retains_completed_revisions_when_the_target_grows(self):
        fixture = SelectedProjectionContract()
        with self.reopen().session() as storage:
            record = fixture.create(storage, target=2)
            record = fixture.settle(
                storage,
                fixture.begin(storage, fixture.acquire(storage, record)),
                indexed=2,
                coverage=RelevanceHostProjectionCoverageState.COMPLETE,
            )
            with storage.transaction():
                record = storage.relevance_projections.coalesce_target(
                    job_id=record.job_id,
                    authorization_digest=record.authorization_digest,
                    expected_target_revision=record.checkpoint.target_revision,
                    target_corpus_revision=3,
                    now=record.updated_at,
                )
        before = self.events()
        (item,) = self.read().items
        self.assertEqual(item.owner_state, "indexing")
        self.assertEqual(
            asdict(item.progress), {"unit": "source_revisions", "completed": 2, "total": 3}
        )
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.relevance_projections.get(record.job_id), record)
            self.assertEqual(storage.events.list_events(), before)

    def _assert_missing_owner_unavailable(self, kind):
        self.jobs(1, job_type=kind)
        before = self.events()
        endpoint = AppNotificationCenterEndpoint(app_home=self.home, storage_provider=self.reopen())
        with http._client(endpoint) as client:
            response = client.get(http.WORK, headers=http.AUTH)
            self.assertEqual(response.status_code, 503, response.text)
            self.assertNotIn("items", response.json())
            self.assertNotIn("private-work-sentinel", response.text)
        self.assertEqual(self.events(), before)

    def test_missing_memory_owner_is_unavailable_without_a_partial_work_page(self):
        self._assert_missing_owner_unavailable(MEMORY_REVECTORIZE_JOB_TYPE)

    def test_missing_index_owner_is_unavailable_without_a_partial_work_page(self):
        self._assert_missing_owner_unavailable(RELEVANCE_HOST_PROJECTION_JOB_TYPE)

    def test_index_identity_is_immutable_and_original_work_remains_visible(self):
        with self.reopen().session() as storage:
            record = SelectedProjectionContract().create(storage)
        before = self.events()
        with (
            self.assertRaises(ConversationStorageError),
            self.reopen().session() as storage,
            storage.transaction(),
        ):
            # Native constraints reject a contradictory identity before inspection.
            storage._connection.execute(
                "UPDATE relevance_host_projection_coordination "
                "SET provider_plugin_id='private-work-sentinel'"
            )
        endpoint = AppNotificationCenterEndpoint(app_home=self.home, storage_provider=self.reopen())
        with http._client(endpoint) as client:
            response = client.get(http.WORK, headers=http.AUTH)
            self.assertEqual(response.status_code, 200, response.text)
            (item,) = response.json()["items"]
            self.assertEqual(item["job_id"], record.job_id)
            self.assertEqual(
                item["owner_plugin_id"], record.authorization.payload["provider_plugin_id"]
            )
            self.assertNotIn("private-work-sentinel", response.text)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.relevance_projections.get(record.job_id), record)
            self.assertEqual(storage.events.list_events(), before)

    def test_live_page_changes_do_not_repeat_completed_items(self):
        self.jobs(3)
        first = self.read(limit=1)
        with self.reopen().session() as storage, storage.transaction() as scope:
            runtime = RuntimeService(
                runtime=storage.runtime, events=storage.events, transactions=storage.transactions
            )
            for state in (JobState.RUNNING, JobState.COMPLETED):
                runtime.transition_job_in_current_transaction(
                    scope=scope, job_id=first.items[0].job_id, state=state, actor_id=None
                )
        second = self.read(cursor=first.next_cursor)
        self.assertEqual(second.total_count, 2)
        self.assertEqual(len(second.items), 2)
        self.assertNotIn(first.items[0].job_id, [v.job_id for v in second.items])

    def test_provider_is_captured_and_unselected_home_is_not_opened(self):
        (job,) = self.jobs(1)
        result = read_background_work(self.home / "unselected", storage_provider=self.reopen())
        self.assertEqual(result.items[0].job_id, job.id)
        self.assertFalse((self.home / "unselected").exists())

    def test_http_retains_a_supplied_provider_with_false_boolean_value(self):
        provider = self.reopen()

        class FalseyProvider:
            def __bool__(self):
                return False

            def session(self, *, readonly=False):
                return provider.session(readonly=readonly)

            def phase_session(self, **options):
                return provider.phase_session(**options)

        (job,) = self.jobs(1)
        notice = inbox.SelectedInboxContract.publish(self)
        home = self.home / "unselected"
        endpoint = AppNotificationCenterEndpoint(app_home=home, storage_provider=FalseyProvider())
        with http._client(endpoint) as client:
            response = client.get(http.WORK, headers=http.AUTH)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["items"][0]["job_id"], job.id)
            response = client.get(http.INBOX, headers=http.AUTH)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["items"][0]["notification_id"], notice.notification_id)
            response = client.post(
                http.INBOX + "/" + notice.notification_id + "/attention",
                headers=http.AUTH,
                json={"action": "read"},
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIsNotNone(response.json()["read_at"])
        self.assertFalse(home.exists())

    def test_foreign_history_withholds_even_empty_page(self):
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            history = storage.history.current()
        foreign = replace(history, identity=replace(history.identity, store_id=str(uuid4())))
        with self.assertRaises(BackgroundWorkUnavailable):
            self.read(expected_history=foreign)

    def test_foreign_work_reader_cannot_join_snapshot(self):
        with (
            self.reopen().session(readonly=True) as first,
            self.reopen().session(readonly=True) as second,
        ):
            first.background_work = second.background_work
            with self.assertRaises(TransactionScopeError), first.read_snapshot():
                self.fail("mixed work participant entered snapshot")

    def test_history_loss_after_inspection_withholds_page(self):
        self.jobs(1)
        provider = self.reopen()

        class ChangedHistory:
            @contextmanager
            def session(self, *, readonly=False):
                with provider.session(readonly=readonly) as storage:
                    original = storage.background_work.read_snapshot

                    def read(**kwargs):
                        result = original(**kwargs)
                        storage.history.require_current = Mock(
                            side_effect=ValueError("history lost")
                        )
                        return result

                    with patch.object(storage.background_work, "read_snapshot", read):
                        yield storage

        with self.assertRaises(BackgroundWorkUnavailable):
            self.read(storage_provider=ChangedHistory())

    def test_duplicate_job_ownership_is_rejected_before_an_empty_requested_page(self):
        from tests.integration.substrate.persistence import test_personal_turn_storage as turns

        self.storage = self.reopen()
        for _ in range(2):
            turns.PersonalTurnContract.create(self, turns.DIRECT, claim_generation=str(uuid4()))
        (job,) = self.jobs(1)
        with self.reopen().session() as storage, storage.transaction():
            # Controlled projection corruption, no worker or provider invocation.
            storage._connection.execute(
                "UPDATE conversation_agent_turns SET job_id = "
                + ("?" if isinstance(self, SQLiteWorkPageTests) else "%s"),
                (job.id,),
            )
        import base64
        import json

        cursor = (
            base64.urlsafe_b64encode(json.dumps([1, "9999", "turn:future"]).encode())
            .decode()
            .rstrip("=")
        )
        with self.assertRaises(BackgroundWorkUnavailable):
            self.read(cursor=cursor)


class SQLiteWorkPageTests(SelectedWorkPageContract, unittest.TestCase):
    setUp = inbox.SQLiteInboxTests.setUp
    reopen = inbox.SQLiteInboxTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLWorkPageTests(SelectedWorkPageContract, unittest.TestCase):
    setUp = inbox.PostgreSQLInboxTests.setUp
    reopen = inbox.PostgreSQLInboxTests.reopen

    def test_relevance_reader_from_another_session_cannot_join_work_snapshot(self):
        with (
            self.reopen().session(readonly=True) as first,
            self.reopen().session(readonly=True) as second,
        ):
            for name, replacement in (
                ("_relevance_projections", second.relevance_projections),
                ("_idempotency", second.idempotency),
                ("_delegations", second.sequential_delegations),
            ):
                with (
                    self.subTest(participant=name),
                    patch.object(first.background_work, name, replacement),
                    first.read_snapshot(),
                    self.assertRaises(TransactionScopeError),
                ):
                    first.background_work.read_snapshot(
                        limit=1, after=None, authority_scope="local"
                    )

    def test_actual_managed_turn_withholds_personal_counts_before_pagination(self):
        import base64
        import json

        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from tests.integration.agents.runs.lifecycle.test_managed_turn_admission import (
            PostgreSQLManagedTurnAdmissionTests,
        )

        fixture = PostgreSQLManagedTurnAdmissionTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        managed = fixture.accept().turn
        with fixture.provider.session() as storage, storage.transaction() as scope:
            initialize_local_identity_in_session(storage, scope=scope)
            RuntimeService(
                runtime=storage.runtime, events=storage.events, transactions=storage.transactions
            ).create_job_in_current_transaction(
                scope=scope, job_type="synthetic.work", payload={}, actor_id=None
            )
        with fixture.provider.session(readonly=True) as storage, storage.read_snapshot():
            before = storage.events.list_events()
        cursor = base64.urlsafe_b64encode(json.dumps([1, "9999", "turn:future"]).encode())
        cursor = cursor.decode().rstrip("=")
        endpoint = AppNotificationCenterEndpoint(
            app_home=fixture.home, storage_provider=fixture.provider
        )
        with http._client(endpoint) as client:
            for suffix in ("", "?limit=1&cursor=" + cursor):
                response = client.get(http.WORK + suffix, headers=http.AUTH)
                self.assertEqual(response.status_code, 503, response.text)
                self.assertNotIn("total_count", response.json())
                self.assertNotIn(managed.turn_id, response.text)
                self.assertNotIn(managed.conversation_id, response.text)
        with fixture.provider.session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.events.list_events(), before)
            self.assertEqual(storage.turns.get(managed.turn_id), managed)
