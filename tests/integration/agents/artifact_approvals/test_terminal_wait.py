"""File-approval observation must finish quietly on proved normal owner closure."""

import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Event
from unittest.mock import patch

from branespace.app.services.agents.tools.artifact_approvals.owner import (
    ComputerArtifactApprovalUnavailable,
)
from branespace.app.services.agents.tools.artifact_approvals.presenter import (
    ComputerArtifactApprovalPresenter,
)
from branespace.data_layer.common.transactions.connections import LocalStorageChanges
from tests.integration.agents.artifact_approvals import approval_contract as fixture


class ArtifactApprovalTerminalWaitTests(unittest.TestCase):
    setUpClass = classmethod(fixture.ArtifactApprovalTests.setUpClass.__func__)
    initialize_disposable = fixture.ArtifactApprovalTests.initialize_disposable
    initialize_runtime = fixture.ArtifactApprovalTests.initialize_runtime
    storage_arguments = fixture.ArtifactApprovalTests.storage_arguments
    require_current = fixture.ArtifactApprovalTests.require_current
    make_owner = fixture.ArtifactApprovalTests.make_owner
    read_approval = fixture.ArtifactApprovalTests.read_approval

    def setUp(self):
        fixture.ArtifactApprovalTests.setUp(self)
        self.presenter = ComputerArtifactApprovalPresenter(owner=self.owner)
        self.addCleanup(self.presenter.close)
        self.selectors = dict(
            job_id=self.job_id,
            presenter_session_id=self.session.presenter_session_id,
            shell_origin=fixture.ORIGIN,
            command_origin="local.http",
        )

    def retire(self):
        self.registry.retire_tool_operation_session(
            job_id=self.job_id,
            presenter_session_id=self.session.presenter_session_id,
        )

    def test_idle_poll_uses_preliminary_binding_but_new_file_review_reads_fresh(self):
        original = self.registry.run_while_tool_operation_session_active
        checks = []

        def active(_registry, **values):
            checks.append((values.get("preliminary", False), values.get("for_review", False)))
            return original(**values)

        with patch.object(type(self.registry), "run_while_tool_operation_session_active", active):
            idle = self.presenter.wait_for_approval(**self.selectors, after_revision=0, wait_ms=0)
            self.assertEqual(idle.state, "idle")
            self.assertEqual(checks, [(True, False)])
            review = fixture.ArtifactApprovalTests.prepare(self)
            self.presenter._publish("pending", review.approval.payload["approval_id"], review)
            checks.clear()
            result = self.presenter.wait_for_approval(**self.selectors, after_revision=0, wait_ms=0)
            self.assertIs(result.review, review)
            self.assertEqual(checks, [(True, False), (False, True)])

    def test_fresh_binding_denial_withholds_file_review_after_preliminary_success(self):
        from branespace.app.services.governance.local_access.web_shell_presenter import (
            WebShellPresenterUnavailableError,
        )

        review = fixture.ArtifactApprovalTests.prepare(self)
        self.presenter._publish("pending", review.approval.payload["approval_id"], review)
        original = self.registry.run_while_tool_operation_session_active

        def denied_at_delivery(_registry, **values):
            if values.get("for_review"):
                raise WebShellPresenterUnavailableError("fixture_binding_revoked")
            return original(**values)

        with (
            patch.object(
                type(self.registry), "run_while_tool_operation_session_active", denied_at_delivery
            ),
            self.assertRaises(ComputerArtifactApprovalUnavailable),
        ):
            self.presenter.wait_for_approval(**self.selectors, after_revision=0, wait_ms=0)

    def during_wait(self, close):
        admitted = Event()
        original = self.presenter._condition.wait

        def wait(*args, **kwargs):
            admitted.set()
            return original(*args, **kwargs)

        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            patch.object(self.presenter._condition, "wait", wait),
        ):
            future = pool.submit(
                self.presenter.wait_for_approval,
                **self.selectors,
                after_revision=0,
                wait_ms=5000,
            )
            self.assertTrue(admitted.wait(5))
            close()
            return future.result(timeout=5)

    def test_admitted_wait_can_read_only_content_free_closed_receipt_after_retirement(self):
        def close():
            self.presenter.close()
            self.retire()

        result = self.during_wait(close)
        self.assertEqual(result.state, "closed")
        self.assertIsNone(result.review)
        self.assertIsNone(result.approval_id)
        self.assertEqual(self.presenter._waiters, 0)
        with self.assertRaises(ComputerArtifactApprovalUnavailable):
            self.presenter.wait_for_approval(**self.selectors, after_revision=0, wait_ms=0)

    def test_new_read_after_close_is_rejected_even_before_session_retirement(self):
        self.presenter.close()
        with self.assertRaises(ComputerArtifactApprovalUnavailable):
            self.presenter.wait_for_approval(**self.selectors, after_revision=0, wait_ms=0)

    def test_revoked_authority_does_not_mint_a_close_receipt(self):
        def close():
            self.retire()
            self.presenter.close()

        with self.assertRaises(ComputerArtifactApprovalUnavailable):
            self.during_wait(close)

    def test_closed_receipt_redacts_pending_identity_and_private_review(self):
        review = fixture.ArtifactApprovalTests.prepare(self)
        self.presenter._publish("pending", review.approval.payload["approval_id"], review)
        self.presenter.close()
        self.assertIsNone(self.presenter._snapshot.approval_id)
        self.assertIsNone(self.presenter._snapshot.review)

    def parked_owner(self, action):
        review = fixture.ArtifactApprovalTests.prepare(self)
        parked = Event()
        original = self.presenter._condition.wait
        refresh, states = self.owner.refresh, []

        def checked():
            states.append(self.presenter._snapshot.state)
            return refresh()

        def wait(*args, **kwargs):
            if not parked.is_set():
                self.assertEqual(states, ["idle"])
                self.assertEqual(self.presenter._snapshot.state, "pending")
            parked.set()
            return original(*args, **kwargs)

        def browser():
            self.assertTrue(parked.wait(2))
            action()

        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            patch.object(LocalStorageChanges, "_notify"),
            patch.object(self.presenter._condition, "wait", wait),
            patch.object(self.owner, "prepare", return_value=review),
            patch.object(self.owner, "refresh", side_effect=checked) as reads,
        ):
            future = pool.submit(browser)
            with self.assertRaises(ComputerArtifactApprovalUnavailable):
                self.presenter.present()
            future.result(timeout=2)
        return review, reads.call_count

    def test_cancellation_wakes_parked_owner_without_a_commit_notification(self):
        def cancel():
            self.current = False
            self.presenter.notify_cancellation()

        review, count = self.parked_owner(cancel)
        self.assertEqual(count, 2)
        self.assertEqual(
            self.read_approval(review.approval.payload["approval_id"]).payload["state"],
            "invalidated",
        )

    def test_page_retirement_wakes_parked_owner_without_a_commit_notification(self):
        _, count = self.parked_owner(self.retire)
        self.assertEqual(count, 2)

    def test_run_lifetime_wakes_parked_owner_without_a_commit_notification(self):
        original = self.owner.prepare
        self.owner._monotonic_now = time.monotonic

        def prepare(**request):
            review = original(**request)
            self.owner._deadline_monotonic = time.monotonic() + 0.03
            return review

        with patch.object(self.owner, "prepare", prepare):
            _, count = self.parked_owner(lambda: None)
        self.assertEqual(count, 2)

    def test_approval_expiry_wakes_parked_owner_without_a_commit_notification(self):
        original = self.owner.prepare
        parked_at = None

        def start_expiry_clock():
            nonlocal parked_at
            parked_at = time.monotonic()

        def prepare(**request):
            review = original(**request)
            expires = datetime.fromisoformat(review.approval.payload["deadline"])

            def now():
                elapsed = 0 if parked_at is None else time.monotonic() - parked_at
                return expires + timedelta(seconds=elapsed - 0.05)

            self.owner._utc_now = now
            return review

        with patch.object(self.owner, "prepare", prepare):
            review, count = self.parked_owner(start_expiry_clock)
        self.assertEqual(count, 2)
        self.assertEqual(
            self.read_approval(review.approval.payload["approval_id"]).payload["state"], "expired"
        )

    def _assert_run_wait_discards_refreshed_facts(self, *, failed_observation):
        from dataclasses import replace
        from pathlib import Path

        from branespace.app.runtime.storage.selection import select_core_storage
        from branespace.app.services.agents.runs.function_tools.execution.persistence import (
            RunStorage,
        )
        from branespace.app.services.agents.tools.artifact_approvals.owner import (
            ComputerArtifactApprovalObservationUnavailable,
        )
        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )
        from branespace.data_layer.sqlite.transactions.resources import SQLiteConnectionOwner

        class WaitObserved(Exception):
            pass

        # The legacy fixture intentionally uses an unowned SQLite connection;
        # this check needs the selected provider's actual prompt change proof.
        self.presenter.close()
        self.owner.close()
        provider = self.run_storage.provider
        self.run_storage.close()
        # Every fixture copied these exact template bytes; use its selected
        # revision as the pin that each current read independently validates.
        selected = select_core_storage(Path(self._template_home.name))
        try:
            revision = selected.conversation_storage().expected_revision
        finally:
            selected.close()
        provider = replace(provider, expected_revision=revision)
        connections = SQLiteConnectionOwner(
            provider.path,
            expected_identity=provider.expected_identity,
            expected_revision=provider.expected_revision,
            expected_history=self.history,
        )
        self.addCleanup(connections.close)
        self.run_storage = RunStorage(replace(provider, connection_owner=connections), self.history)
        self.addCleanup(self.run_storage.close)
        self.owner = self.make_owner()
        self.addCleanup(self.owner.close)
        self.presenter = ComputerArtifactApprovalPresenter(owner=self.owner)
        self.addCleanup(self.presenter.close)
        storage = self.run_storage
        observed = self.enterContext(
            PreparationObservations(
                provider=storage.provider,
                history=storage.history,
                require_local=lambda: None,
            )
        )
        self.enterContext(storage.observe_prompt(observed))
        review = fixture.ArtifactApprovalTests.prepare(self)
        refresh, entered = self.owner.refresh, []

        def warmed_refresh():
            result = refresh()
            with storage.read("fixture_artifact_wait_facts") as phase:
                observed.read_in_session(
                    phase.session,
                    "catalog",
                    phase.session.connections.list_records,
                    dependency="catalog",
                )
            self.assertTrue(observed._prompt_answers)
            if failed_observation:
                raise ComputerArtifactApprovalObservationUnavailable("fixture_lost_read")
            return result

        def wait(wake, *_args):
            self.assertIs(wake, self.presenter._wake)
            self.assertIs(self.owner._storage._prompt_observations, observed)
            observed.require_open()
            self.assertEqual(observed._prompt_answers, {})
            entered.append(True)
            raise WaitObserved

        with (
            patch.object(self.owner, "prepare", return_value=review),
            patch.object(self.owner, "refresh", warmed_refresh),
            patch.object(type(self.presenter._wake), "wait", wait),
            self.assertRaises(WaitObserved),
        ):
            self.presenter.present()
        self.assertEqual(entered, [True])
        observed.require_open()

    def test_pending_run_wait_discards_refreshed_shared_prompt_facts(self):
        self._assert_run_wait_discards_refreshed_facts(failed_observation=False)

    def test_failed_observation_wait_discards_refreshed_shared_prompt_facts(self):
        self._assert_run_wait_discards_refreshed_facts(failed_observation=True)
