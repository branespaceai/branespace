"""Existing approval presenter/HTTP lifecycle on selected SQLite and PostgreSQL."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.agents.tools.artifact_approvals.owner import (
    ComputerArtifactApprovalCancelled,
    ComputerArtifactApprovalObservationUnavailable,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.transactions import unit_of_work
from branespace.kernel.domain.computer.resources.artifact_approvals import (
    ARTIFACT_APPROVAL_EVENT_SOURCE,
    ARTIFACT_APPROVAL_EVENT_TYPE,
    ComputerArtifactApprovalInvalid,
    artifact_approval_fact,
)
from branespace.kernel.domain.extensions.runtime import JobState, RunState
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.computer.artifact_approvals import (
    ComputerArtifactApprovalPersistenceError,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.integration.agents.artifact_approvals import approval_contract as existing
from tests.integration.substrate.restore.native import fixture as restore_fixture


class SelectedApprovalContract:
    @classmethod
    def setUpClass(cls):
        # These classes use their selected sessions, not the legacy SQLite template.
        pass

    def configure_writer(self):
        with self.storage.session() as writer, writer.transaction() as scope:
            self.store_type = type(writer.artifact_approvals)
            self.history = writer.history.require_current(None, scope=scope)
            runtime = RuntimeService(
                runtime=writer.runtime, events=writer.events, transactions=writer.transactions
            )
            job = runtime.create_job_in_current_transaction(
                scope=scope,
                job_type="agent.run.v1",
                payload={"schema_version": 1},
                actor_id="local.node.operator",
            )
            runtime.transition_job_in_current_transaction(
                scope=scope,
                job_id=job.id,
                state=JobState.RUNNING,
                actor_id="local.node.operator",
            )
            run = runtime.create_run_in_current_transaction(
                scope=scope,
                job_id=job.id,
                actor_id="local.node.operator",
            )
            runtime.transition_run_in_current_transaction(
                scope=scope,
                run_id=run.id,
                state=RunState.RUNNING,
                actor_id="local.node.operator",
            )
        self.prepared = SimpleNamespace(payload={"job_id": job.id, "run_id": run.id})
        self.run_storage = existing.RunStorage(self.storage, self.history)

    def test_unverified_presenter_cannot_change_or_consume_either_review(self):
        for stage in ("read", "disclose"):
            review = self.prepare(stage)
            proof = self.proof(review)
            with (
                patch.object(
                    existing.InMemoryWebShellPresenterRegistry,
                    "_presenter_authority_is_active",
                    return_value=False,
                ),
                patch.object(self.store_type, "compare_and_set") as transitions,
            ):
                with self.assertRaises(ComputerArtifactApprovalObservationUnavailable):
                    self.owner.refresh()
                with self.assertRaises(ComputerArtifactApprovalObservationUnavailable):
                    self.owner.decide(proof)
                transitions.assert_not_called()
            self.assertEqual(self.owner.refresh(), review.approval)
            approved = self.owner.decide(proof)
            if stage == "read":
                self.consume_read(approved)
                with (
                    self.run_storage.write("test_disclosure_scope") as phase,
                    self.assertRaises(existing.ComputerArtifactApprovalUnavailable),
                ):
                    self.owner.require_disclosure(
                        phase.scope, self.metadata, approved.payload["approval_id"], phase=phase
                    )
            else:
                with self.run_storage.write("test_disclosure_scope") as phase:
                    self.owner.require_disclosure(
                        phase.scope, self.metadata, approved.payload["approval_id"], phase=phase
                    )
        self.assertEqual(len(self.approval_payloads()), 6)

    def test_failed_observation_cannot_extend_utc_expiry(self):
        self.assert_unavailable_review_expires(wall_clock=True)

    def test_failed_observation_cannot_extend_monotonic_expiry(self):
        self.assert_unavailable_review_expires(wall_clock=False)

    def assert_unavailable_review_expires(self, *, wall_clock):
        review = self.prepare()
        if wall_clock:
            self.now += timedelta(seconds=301)
        else:
            self.monotonic += 301
        with (
            patch.object(
                self.store_type,
                "get_by_id",
                side_effect=OSError("read unavailable"),
            ),
            self.assertRaises(existing.ComputerArtifactApprovalUnavailable),
        ):
            self.owner.refresh()
        self.assertTrue(self.owner._closed.is_set())
        with self.assertRaises(existing.ComputerArtifactApprovalUnavailable):
            self.owner.decide(self.proof(review))
        self.assertEqual(
            self.read_approval(review.approval.payload["approval_id"]), review.approval
        )

    def test_unknown_observation_transaction_closes_without_invalidation_attempt(self):
        review = self.prepare()
        original = existing.RunStorage.read

        @contextmanager
        def uncertain(storage, operation):
            with original(storage, operation) as phase:
                yield phase
            raise TransactionCommitOutcomeUnknownError("acknowledgement unavailable")

        with (
            patch.object(existing.RunStorage, "read", uncertain),
            patch.object(self.store_type, "compare_and_set") as transitions,
            self.assertRaises(existing.ComputerArtifactApprovalOutcomeUnknown),
        ):
            self.owner.refresh()
        transitions.assert_not_called()
        self.assertTrue(self.owner._closed.is_set())
        self.assertTrue(self.owner._uncertain)
        self.assertEqual(
            self.read_approval(review.approval.payload["approval_id"]), review.approval
        )
        with self.assertRaises(existing.ComputerArtifactApprovalUnavailable):
            self.owner.decide(self.proof(review))

    def test_changed_canonical_review_closes_without_attempting_to_replace_it(self):
        review = self.prepare()
        with self.storage.session() as writer, writer.transaction() as scope:
            terminal = writer.artifact_approvals.compare_and_set(
                scope=scope,
                expected=review.approval,
                replacement=review.approval.transition("invalidated", now=self.owner._now()),
                now=self.owner._now(),
                actor_id="local.node.operator",
            )
        with (
            patch.object(self.store_type, "compare_and_set") as transitions,
            self.assertRaises(existing.ComputerArtifactApprovalUnavailable),
        ):
            self.owner.refresh()
        transitions.assert_not_called()
        self.assertTrue(self.owner._closed.is_set())
        self.assertEqual(self.read_approval(review.approval.payload["approval_id"]), terminal)
        with self.assertRaises(existing.ComputerArtifactApprovalUnavailable):
            self.owner.decide(self.proof(review))

    def test_read_and_disclosure_recover_through_explicit_http_decisions(self):
        presenter = existing.ComputerArtifactApprovalPresenter(owner=self.owner)
        self.addCleanup(presenter.close)
        endpoint = existing.AppFunctionToolWebEndpoint(
            storage_provider=self.storage,
            app_home=self.home,
            plugin_source_roots=(),
            remote_catalog=None,
            mounted_runtime=SimpleNamespace(
                computer_resources=SimpleNamespace(host_generation_id=self.generation)
            ),
            presenter_registry=self.registry,
            shell_origin=existing.ORIGIN,
            computer_process_gates=None,
        )
        endpoint._owner = lambda **_: SimpleNamespace(
            artifact_presentation=lambda **_: (presenter, self.owner._presenter)
        )
        client = self.enterContext(
            existing.TestClient(
                existing.create_asgi_app(
                    services=replace(
                        existing.services(
                            None,
                            verifier=existing.FakeAuthorityVerifier(
                                authority_scope=f"app_home:{self.home}"
                            ),
                        ),
                        function_tool_web_endpoint=endpoint,
                    )
                )
            )
        )
        headers = existing.AUTHORIZATION | {
            "Origin": existing.ORIGIN,
            "Branespace-Presenter-Session-Id": self.parent_session.presenter_session_id,
        }
        selectors = dict(
            job_id=self.job_id,
            presenter_session_id=self.session.presenter_session_id,
            shell_origin=existing.ORIGIN,
            command_origin="local.http",
        )
        interrupted, observed = Event(), Event()
        original = existing.RunStorage.read

        @contextmanager
        def currentness(storage, operation):
            if interrupted.is_set():
                observed.set()
                raise OSError("currentness read unavailable")
            with original(storage, operation) as phase:
                yield phase

        def browser():
            revision = 0
            try:
                for stage in ("read", "disclose"):
                    while True:
                        snapshot = presenter.wait_for_approval(
                            **selectors, after_revision=revision, wait_ms=3000
                        )
                        revision = snapshot.approval_revision
                        if snapshot.state == "pending":
                            break
                        self.assertIn(snapshot.state, ("approved", "idle"))
                    self.assertEqual(snapshot.review.approval.payload["stage"], stage)
                    observed.clear()
                    interrupted.set()
                    path = (
                        f"/api/v1/agent-runs/{self.job_id}/computer-artifact-approvals/"
                        f"{snapshot.approval_id}/decisions"
                    )
                    body = dict(
                        tool_presenter_session_id=self.session.presenter_session_id,
                        run_id=self.run_id,
                        worker_generation=self.worker,
                        approval_revision=revision,
                        wait_ms=3000,
                        presenter_proof=existing.to_json_compatible(
                            self.proof(snapshot.review).payload
                        ),
                    )
                    unavailable_headers = headers | {"Idempotency-Key": str(uuid4())}
                    unavailable = client.post(path, headers=unavailable_headers, json=body)
                    self.assertTrue(observed.is_set())
                    self.assertEqual(unavailable.status_code, 200, unavailable.text)
                    self.assertEqual(unavailable.json()["state"], "unavailable")
                    self.assertEqual(
                        client.post(path, headers=unavailable_headers, json=body).json(),
                        unavailable.json(),
                    )
                    self.assertFalse(self.owner._closed.is_set())
                    interrupted.clear()
                    approved = client.post(
                        path, headers=headers | {"Idempotency-Key": str(uuid4())}, json=body
                    )
                    self.assertEqual(approved.status_code, 200, approved.text)
                    self.assertEqual(approved.json()["state"], "approved")
                    revision = approved.json()["approval_revision"]
            except BaseException:
                interrupted.clear()
                presenter.close()
                raise

        with (
            patch.object(existing.RunStorage, "read", currentness),
            ThreadPoolExecutor(max_workers=1) as pool,
        ):
            waiting = pool.submit(browser)
            try:
                read_id = self.owner.review_read(operation_id=self.operation_id, path=self.path)
                with self.run_storage.write("test_consume_read") as phase:
                    self.owner.consume_read(
                        phase.scope,
                        phase=phase,
                        approval_id=read_id,
                        operation_id=self.operation_id,
                        path=self.path,
                    )
                disclosure_id = self.owner.review_disclosure(self.metadata)
                with self.run_storage.write("test_consume_disclosure") as phase:
                    self.owner.require_disclosure(
                        phase.scope, self.metadata, disclosure_id, phase=phase
                    )
            finally:
                interrupted.clear()
                try:
                    waiting.result(timeout=8)
                finally:
                    presenter.close()
        self.assertNotEqual(read_id, disclosure_id)
        self.assertEqual(len(self.approval_payloads()), 6)
        for identity in (read_id, disclosure_id):
            self.assertEqual(self.read_approval(identity).payload["state"], "consumed")

    def test_reopened_store_observes_consent_but_new_owner_has_no_acknowledgement(self):
        approved = self.approve()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            found = session.artifact_approvals.get_by_id(approved.payload["approval_id"])
            self.assertEqual(found, approved)
        previous, self.owner = self.owner, self.make_owner()
        self.addCleanup(previous.close)
        with self.assertRaises(existing.ComputerArtifactApprovalUnavailable):
            self.consume_read(approved)

    def test_canonical_foreign_source_is_not_filtered_out(self):
        review = self.prepare()
        with self.storage.session() as writer, writer.transaction():
            writer.events.append(
                event_type=ARTIFACT_APPROVAL_EVENT_TYPE,
                source="fixture.foreign",
                actor_id="local.node.operator",
                payload=artifact_approval_fact(
                    None, review.approval, now=review.approval.payload["issued_at"]
                ),
            )
        with self.assertRaises(ComputerArtifactApprovalPersistenceError):
            self.read_approval(review.approval.payload["approval_id"])

    def test_extra_fact_cannot_be_hidden_beyond_the_three_transition_limit(self):
        approved = self.approve()
        self.consume_read(approved)
        with self.storage.session() as writer, writer.transaction():
            writer.events.append(
                event_type=ARTIFACT_APPROVAL_EVENT_TYPE,
                source=ARTIFACT_APPROVAL_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=artifact_approval_fact(
                    approved,
                    approved.transition("consumed", now=approved.payload["issued_at"]),
                    now=approved.payload["issued_at"],
                ),
            )
        with self.assertRaises(ComputerArtifactApprovalPersistenceError):
            self.read_approval(approved.payload["approval_id"])

    def test_mixed_session_participant_cannot_prepare_consent(self):
        original = existing.RunStorage.write

        @contextmanager
        def mixed(storage, operation):
            with (
                original(storage, operation) as phase,
                self.storage.session(readonly=True) as foreign,
                patch.object(phase.session, "artifact_approvals", foreign.artifact_approvals),
            ):
                yield phase

        with (
            patch.object(existing.RunStorage, "write", mixed),
            self.assertRaises(TransactionScopeError),
        ):
            self.prepare()
        self.assertEqual(self.approval_payloads(), ())

    def test_foreign_scope_cannot_consume_consent(self):
        approved = self.approve()
        with (
            self.storage.session() as writer,
            writer.transaction() as scope,
            self.run_storage.read("test_foreign_scope") as phase,
            self.assertRaises(TransactionScopeError),
        ):
            self.owner.consume_read(
                scope,
                phase=phase,
                approval_id=approved.payload["approval_id"],
                operation_id=self.operation_id,
                path=self.path,
            )

    def test_two_writers_cannot_consume_one_approval_twice(self):
        approved = self.approve()
        now = self.now.strftime("%Y-%m-%dT%H:%M:%SZ")

        def consume():
            try:
                with self.storage.session() as session, session.transaction() as scope:
                    session.artifact_approvals.compare_and_set(
                        scope=scope,
                        expected=approved,
                        replacement=approved.transition("consumed", now=now),
                        now=now,
                        actor_id="local.node.operator",
                    )
                return True
            except ComputerArtifactApprovalPersistenceError, ComputerArtifactApprovalInvalid:
                return False

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = tuple(pool.map(lambda _: consume(), range(2)))
        self.assertEqual(sorted(results), [False, True])
        self.assertEqual(len(self.approval_payloads()), 3)

    def test_wrong_history_pin_cannot_prepare_consent(self):
        identity = replace(self.history.identity, history_id=str(uuid4()))
        wrong_history = existing.RunStorage(
            self.storage, replace(self.history, identity=identity, history_id=identity.history_id)
        )
        self.addCleanup(wrong_history.close)
        with patch.object(self, "run_storage", wrong_history):
            self.owner = self.make_owner()
            with self.assertRaises(CoreStorageUnavailable):
                self.prepare()
        self.assertEqual(self.approval_payloads(), ())


class SQLiteSelectedArtifactApprovalTests(
    SelectedApprovalContract,
    existing.ArtifactApprovalTests,
    unittest.TestCase,
):
    def test_confirmed_cancellation_waits_for_reader_before_invalidating_file_review(self):
        review = self.prepare()
        with closing(connect_existing_database(database_path(self.home))) as reader:
            reader.execute("BEGIN")
            self.assertIsNotNone(
                reader.execute("SELECT state FROM runs WHERE id=?", (self.run_id,)).fetchone()
            )
            with (
                patch.object(
                    self.owner, "_require_current", side_effect=ComputerArtifactApprovalCancelled
                ),
                patch.object(
                    unit_of_work, "sleep", side_effect=lambda _: reader.rollback()
                ) as wait,
            ):
                cancelled = self.owner.refresh()
        wait.assert_called_once()
        self.assertEqual(cancelled.payload["approval_id"], review.approval.payload["approval_id"])
        self.assertEqual(cancelled.payload["state"], "invalidated")
        self.assertEqual(len(self.approval_payloads()), 2)
        self.assertFalse(self.owner._acknowledged)

    def initialize_runtime(self):
        self.home = (Path(self.enterContext(tempfile.TemporaryDirectory())) / "home").resolve()
        initialize_selected_core(self.home)
        self.storage = self.enterContext(select_core_storage(self.home)).conversation_storage()
        self.configure_writer()


class PostgreSQLSelectedArtifactApprovalTests(
    SelectedApprovalContract,
    existing.ArtifactApprovalTests,
    restore_fixture.PostgreSQLRestoreFixture,
):
    def setUp(self):
        restore_fixture.PostgreSQLRestoreFixture.setUp(self)
        existing.ArtifactApprovalTests.setUp(self)

    def initialize_runtime(self):
        self.home = (
            Path(self.enterContext(tempfile.TemporaryDirectory())) / "unselected-home"
        ).resolve()
        self.storage = self.provider()
        self.configure_writer()
