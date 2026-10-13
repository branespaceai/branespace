"""Real SQLite owner transitions behind the global indexing failure envelope."""

import tempfile
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.operational_failures import commands
from branespace.app.services.operational_failures.recovery import OperationalRecovery
from branespace.app.services.operational_failures.relevance import (
    capture_active_failure,
    current_promotion_proves_resolution,
    execute_indexing_action,
    inspect_indexing_recovery,
    preflight_indexing_action,
    problem_key,
    reconcile_existing_indexing_failures,
    report_maintenance_attempt,
)
from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceHostProjectionMaintenanceAttempt,
    RelevanceHostProjectionMaintenanceUnavailable,
)
from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceHostProjectionMaintenanceState as State,
)
from branespace.app.services.relevance.maintenance.runtime import (
    RelevanceExactRecoveryUnavailable,
    promotion_metadata_is_current,
)
from branespace.app.services.relevance.persistence.projections import (
    ProjectionStorageSession,
    RelevanceProjectionStorage,
)
from branespace.app.services.relevance.sources.canonical import canonical_source_corpus_revision
from branespace.app.services.relevance.sources.storage import RelevanceSourceStorage
from branespace.data_layer.sqlite.database.manager import (
    SQLiteDatabaseSessionFactory,
    database_path,
)
from branespace.data_layer.sqlite.extensions.domain_records.store import (
    SQLiteDomainRecordProjectionStore,
)
from branespace.data_layer.sqlite.operational_failures.reporting_health import (
    require_reporting_complete,
)
from branespace.data_layer.sqlite.operational_failures.store import SQLiteOperationalFailureStore
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionLifecycleState as Lifecycle,
)
from branespace.kernel.domain.relevance.message_source import (
    MESSAGE_SOURCE_AUTHORITY_ID,
    MESSAGE_SOURCE_CORPUS_ID,
)
from branespace.kernel.domain.substrate.operational_failures import OperationalStatusUnavailable
from tests.integration.relevance.maintenance import test_service as fixtures
from tests.integration.relevance.maintenance._fixtures import metadata
from tests.support.substrate.home import sqlite_storage_provider


class RelevanceOperationalFailureTests(TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        initialize_selected_core(self.home)
        # This owner harness supplies a synthetic source, while all coordination
        # and failure observations below use the real SQLite stores.
        self.source_revision = 1
        source = patch(
            "branespace.app.services.relevance.maintenance.runtime.canonical_source_corpus_revision",
            side_effect=lambda *_, storage=None: self.source_revision,
        )
        source.start()
        self.addCleanup(source.stop)

    def _create(self, *args, target):
        self.source_revision = target
        return fixtures.HostProjectionMaintenanceServiceTests._create(self, *args, target=target)

    _record = fixtures.HostProjectionMaintenanceServiceTests._record

    def _pending(self, failure):
        values = dict(
            failure_id=failure.failure_id,
            expected_revision=failure.revision,
            action_id=failure.actions[0].action_id,
            request_id=str(uuid4()),
        )
        with sqlite_storage_provider(self.home).session() as storage:
            service, transactions, _ = commands.service_for_session(storage)
            with transactions.transaction() as scope:
                service.request_recovery(
                    **values, operation_id=failure.actions[0].target_id, scope=scope
                )
        return values

    def _fail_before_dispatch(self, service, record):
        with patch.object(service, "_build_batch", side_effect=RuntimeError("secret-canary")):
            attempt = service.run_exact(
                job_id=record.job_id,
                authorization_digest=record.authorization_digest,
                acquisition_generation=record.acquisition_generation,
            )
        self.assertEqual(attempt.state, State.RETRY)
        failure = commands.read_active_failure(
            problem_key(record), storage_provider=sqlite_storage_provider(self.home)
        )
        self.assertIsNotNone(failure)
        self.assertNotIn("secret-canary", str(failure.payload()))
        return failure

    def test_known_failure_recovers_exact_job_and_resolves_only_its_episode(self):
        first = self._create(metadata(1), target=2)
        other = self._create(metadata(1, source_plugin_id="crm.other"), target=2)
        service = fixtures._MaintenanceHarness(home=self.home, current_revision=2)
        failure = self._fail_before_dispatch(service, first)
        report_maintenance_attempt(
            service,
            RelevanceHostProjectionMaintenanceAttempt(
                State.RETRY,
                "relevance.maintenance.retry",
                other.job_id,
            ),
        )
        report_maintenance_attempt(
            service,
            RelevanceHostProjectionMaintenanceAttempt(
                State.RETRY,
                "relevance.maintenance.retry",
                first.job_id,
            ),
        )
        self.assertEqual(
            commands.read_active_failure(
                failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
            ).revision,
            1,
        )
        # Recovery can use the owner's declared operations without its private state.
        public_owner = SimpleNamespace(
            read_recovery_record=service.read_recovery_record,
            read_exact_recovery_target=service.read_exact_recovery_target,
            require_current_recovery_target=service.require_current_recovery_target,
            current_promotion_is_complete=service.current_promotion_is_complete,
            run_exact=service.run_exact,
        )
        status, resolved, evidence = execute_indexing_action(
            public_owner, failure, failure.actions[0]
        )
        self.assertEqual((status, resolved), ("succeeded", True))
        self.assertEqual(evidence[0].target_id, first.job_id)
        self.assertEqual(self._record(first.job_id).lifecycle_state, Lifecycle.PROMOTED)
        self.assertEqual(self._record(other.job_id).acquisition_generation, 0)
        self.assertIsNone(
            commands.read_active_failure(
                failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
            )
        )
        self.assertIsNotNone(
            commands.read_active_failure(
                problem_key(other), storage_provider=sqlite_storage_provider(self.home)
            )
        )

    def test_stale_recovery_action_and_changed_route_dispatch_nothing(self):
        first = self._create(metadata(1), target=1)
        service = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        failure = self._fail_before_dispatch(service, first)
        with self.assertRaises(RelevanceExactRecoveryUnavailable):
            preflight_indexing_action(service, replace(failure.actions[0], expected_revision=0))
        service._drifted = True
        with self.assertRaises(RelevanceExactRecoveryUnavailable):
            execute_indexing_action(service, failure, failure.actions[0])
        self.assertEqual(service.requests, [])

    def test_unknown_generation_inspection_never_redispatches_or_unfreezes(self):
        first = self._create(metadata(1), target=1)
        service = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        service.fail_next_execute = True
        self.assertEqual(service.run_once().state, State.RETRY)
        service.unknown_on_recovery = True
        self.assertEqual(service.run_once().state, State.OUTCOME_UNKNOWN)
        failure = commands.read_active_failure(
            problem_key(first), storage_provider=sqlite_storage_provider(self.home)
        )
        self.assertEqual(failure.outcome, "outcome_unknown")
        self.assertEqual(failure.actions[0].mode, "reconcile")
        before = self._record(first.job_id)
        calls = len(service.requests)
        status, resolved, _ = execute_indexing_action(service, failure, failure.actions[0])
        self.assertEqual((status, resolved), ("outcome_unknown", False))
        self.assertEqual(len(service.requests), calls)
        self.assertEqual(self._record(first.job_id), before)
        self.assertEqual(service.run_once().state, State.IDLE)

    def test_newer_observation_prevents_late_promotion_resolution(self):
        first = self._create(metadata(1), target=1)
        service = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        failure = self._fail_before_dispatch(service, first)
        for _ in range(3):
            service.run_once()
        captured = capture_active_failure(service, self._record(first.job_id))
        newer = commands.record_observation(
            self.home,
            replace(
                failure.observation,
                evidence=(replace(failure.evidence[0], revision="newer-canonical-observation"),),
            ),
            storage_provider=sqlite_storage_provider(self.home),
        )
        with patch(
            "branespace.app.services.operational_failures.relevance.capture_active_failure",
            return_value=captured,
        ):
            self.assertEqual(service.run_once().state, State.PROMOTED)
        retained = commands.read_active_failure(
            failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
        )
        self.assertEqual(retained.revision, newer.revision)
        self.assertTrue(
            current_promotion_proves_resolution(service, self._record(first.job_id), retained)
        )
        service.current_revision += 1
        self.assertFalse(
            current_promotion_proves_resolution(service, self._record(first.job_id), retained)
        )

    def test_failed_prior_lookup_keeps_episode_active_after_successful_promotion(self):
        first = self._create(metadata(1), target=1)
        service = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        failure = self._fail_before_dispatch(service, first)
        for _ in range(3):
            service.run_once()
        calls = len(service.requests)
        with patch.object(
            SQLiteOperationalFailureStore,
            "get_active",
            side_effect=RuntimeError("private-read-error"),
        ) as read:
            self.assertEqual(service.run_once().state, State.PROMOTED)
        read.assert_called_once_with(failure.problem_key)
        self.assertEqual(len(service.requests), calls)
        self.assertEqual(
            commands.read_active_failure(
                failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
            ),
            failure,
        )
        require_reporting_complete(self.home)

    def test_failed_resolution_checks_retain_failure_without_poisoning_reporting(self):
        for index, phase in enumerate(("read", "proof", "publish")):
            with self.subTest(phase=phase):
                original = self._create(
                    metadata(1, source_plugin_id=f"crm.source{index}"), target=1
                )
                owner = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
                failure = self._fail_before_dispatch(owner, original)
                for _ in range(3):
                    owner.run_once()
                calls = len(owner.requests)
                target = (
                    patch.object(owner, "read_recovery_record")
                    if phase == "read"
                    else patch.object(owner, "current_promotion_is_complete")
                    if phase == "proof"
                    else patch(
                        "branespace.app.services.operational_failures.relevance._resolve_promotion"
                    )
                )
                with (
                    target as unavailable,
                    self.assertLogs(
                        "branespace.app.services.relevance.maintenance.diagnostics", level="WARNING"
                    ) as diagnostic,
                ):
                    unavailable.side_effect = RelevanceHostProjectionMaintenanceUnavailable(
                        "private-resolution-canary"
                    )
                    attempt = owner.run_once()
                self.assertEqual(attempt.state, State.PROMOTED)
                self.assertEqual(len(owner.requests), calls)
                self.assertEqual(
                    commands.read_active_failure(
                        failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
                    ),
                    failure,
                )
                require_reporting_complete(self.home)
                self.assertIn("stage=report_resolution", diagnostic.output[0])
                self.assertNotIn("private-resolution-canary", diagnostic.output[0])

                report_maintenance_attempt(owner, attempt, captured=failure)

                self.assertIsNone(
                    commands.read_active_failure(
                        failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
                    )
                )
                self.assertEqual(len(owner.requests), calls)
                require_reporting_complete(self.home)

    def test_successful_progress_has_no_failure_reporting_read(self):
        owner = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        with patch.object(
            owner, "read_recovery_record", side_effect=RuntimeError("unavailable")
        ) as read:
            for state in (
                State.APPLIED,
                State.SEEDED,
                State.COALESCED,
                State.FINALIZED,
                State.PROMOTION_RESERVED,
                State.PROMOTED,
                State.RECOVERED,
            ):
                for job_id in (None, str(uuid4())):
                    report_maintenance_attempt(
                        owner,
                        RelevanceHostProjectionMaintenanceAttempt(
                            state, f"relevance.maintenance.{state.value}", job_id
                        ),
                    )
            read.assert_not_called()
        require_reporting_complete(self.home)

    def test_lost_failure_observation_still_withholds_reporting_completeness(self):
        owner = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        original = self._create(metadata(1), target=1)
        with patch.object(
            owner, "read_recovery_record", side_effect=RuntimeError("private-read-canary")
        ):
            report_maintenance_attempt(
                owner,
                RelevanceHostProjectionMaintenanceAttempt(
                    State.RETRY, "relevance.maintenance.retry", original.job_id
                ),
            )
        with self.assertRaises(OperationalStatusUnavailable):
            require_reporting_complete(self.home)
        self.assertIsNone(
            commands.read_active_failure(
                problem_key(original), storage_provider=sqlite_storage_provider(self.home)
            )
        )
        self.assertEqual(owner.requests, [])

    def test_startup_imports_only_retained_uncertainty_and_is_idempotent(self):
        first = self._create(metadata(1), target=1)
        service = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        self.assertTrue(reconcile_existing_indexing_failures(service))
        self.assertIsNone(
            commands.read_active_failure(
                problem_key(first), storage_provider=sqlite_storage_provider(self.home)
            )
        )
        service.fail_next_execute = True
        service.unknown_on_recovery = True
        with patch(
            "branespace.app.services.operational_failures.relevance.report_maintenance_attempt"
        ):
            service.run_once()
            service.run_once()
        self.assertIsNone(
            commands.read_active_failure(
                problem_key(first), storage_provider=sqlite_storage_provider(self.home)
            )
        )
        calls = len(service.requests)
        self.assertTrue(reconcile_existing_indexing_failures(service))
        failure = commands.read_active_failure(
            problem_key(first), storage_provider=sqlite_storage_provider(self.home)
        )
        self.assertEqual(failure.outcome, "outcome_unknown")
        self.assertTrue(reconcile_existing_indexing_failures(service))
        self.assertEqual(
            commands.read_active_failure(
                failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
            ),
            failure,
        )
        self.assertEqual(len(service.requests), calls)

    def test_missing_grant_stops_exact_retry_before_acquisition(self):
        first = self._create(metadata(1), target=1)
        service = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        failure = self._fail_before_dispatch(service, first)
        before = self._record(first.job_id)
        with (
            patch.object(service, "_require_authorization", side_effect=ValueError("revoked")),
            self.assertRaises(RelevanceExactRecoveryUnavailable),
        ):
            execute_indexing_action(service, failure, failure.actions[0])
        self.assertEqual(self._record(first.job_id), before)
        self.assertEqual(service.requests, [])

    def test_pending_recovery_inspects_exact_promoted_job_without_dispatch(self):
        record = self._create(metadata(1), target=1)
        owner = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        failure = self._fail_before_dispatch(owner, record)
        values = self._pending(failure)
        for _ in range(4):
            owner.run_once()
        self.assertEqual(self._record(record.job_id).lifecycle_state, Lifecycle.PROMOTED)
        calls = len(owner.requests)
        recovery = OperationalRecovery(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            mounted_runtime=None,
            maintenance_service=owner,
        )
        with (
            patch.object(recovery, "require_current_plugin"),
            patch.object(owner, "run_exact", side_effect=AssertionError("replayed recovery")),
        ):
            result = recovery.recover(**values)
            duplicate = recovery.recover(**values)
        self.assertTrue(result.resolved)
        self.assertEqual(result.failure.last_request.request_id, values["request_id"])
        self.assertEqual(duplicate.failure, result.failure)
        self.assertTrue(duplicate.resolved)
        self.assertEqual(duplicate.resolution_event_id, result.resolution_event_id)
        self.assertEqual(len(owner.requests), calls)

    def test_pending_without_proof_stays_pending_and_mismatched_action_cannot_lower_risk(self):
        record = self._create(metadata(1), target=1)
        owner = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        failure = self._fail_before_dispatch(owner, record)
        values = self._pending(failure)
        recovery = OperationalRecovery(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            mounted_runtime=None,
            maintenance_service=owner,
        )
        before = self._record(record.job_id)
        with (
            patch.object(recovery, "require_current_plugin"),
            patch.object(owner, "run_exact", side_effect=AssertionError("replayed recovery")),
        ):
            result = recovery.recover(**values)
            with (
                SQLiteDatabaseSessionFactory(database_path(self.home)).existing() as connection,
                self.assertRaises(OperationalStatusUnavailable),
            ):
                recovery._admit(
                    connection,
                    replace(failure.actions[0], capability_id="operational.recovery.inspect.v1"),
                )
        self.assertTrue(result.failure.active)
        self.assertEqual(result.failure.last_request.status, "pending")
        self.assertEqual(self._record(record.job_id), before)
        self.assertEqual(owner.requests, [])

    def test_old_recovery_proof_cannot_clear_new_observation_or_new_source_revision(self):
        record = self._create(metadata(1), target=1)
        owner = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        failure = self._fail_before_dispatch(owner, record)
        values = self._pending(failure)
        newer = commands.record_observation(
            self.home,
            replace(
                failure.observation,
                evidence=(replace(failure.evidence[0], revision="new-observation"),),
            ),
            storage_provider=sqlite_storage_provider(self.home),
        )
        for _ in range(4):
            owner.run_once()
        recovery = OperationalRecovery(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            mounted_runtime=None,
            maintenance_service=owner,
        )
        with patch.object(recovery, "require_current_plugin"):
            result = recovery.recover(**values)
        self.assertFalse(result.resolved)
        self.assertTrue(result.failure.active)
        self.assertEqual(result.failure.observation_revision, newer.observation_revision)
        with (
            patch.object(recovery, "require_current_plugin"),
            patch.object(owner, "run_exact", side_effect=AssertionError("replayed terminal Job")),
        ):
            current = recovery.recover(
                failure_id=result.failure.failure_id,
                expected_revision=result.failure.revision,
                action_id=result.failure.actions[0].action_id,
                request_id=str(uuid4()),
            )
        self.assertTrue(current.resolved)
        with self.assertRaises(ValueError):
            preflight_indexing_action(owner, replace(failure.actions[0], binding_id="changed"))
        owner.current_revision += 1
        resolved, _ = inspect_indexing_recovery(owner, failure, failure.actions[0])
        self.assertFalse(resolved)

    def test_source_commit_between_proof_read_and_result_write_cannot_resolve(self):
        record = self._create(metadata(1), target=1)
        owner = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        failure = self._fail_before_dispatch(owner, record)
        values = self._pending(failure)
        for _ in range(4):
            owner.run_once()
        recovery = OperationalRecovery(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            mounted_runtime=None,
            maintenance_service=owner,
        )
        inspect = recovery._inspect
        validated_jobs = []

        def source_advances(*args):
            proof = inspect(*args)
            self.assertTrue(proof[0])
            self.source_revision = 2
            return proof

        def validate_in_writer(current, *, storage):
            self.assertTrue(storage.source.session._connection.in_transaction)
            validated_jobs.append(current.job_id)
            return promotion_metadata_is_current(current, storage=storage)

        with (
            patch.object(recovery, "require_current_plugin"),
            patch.object(recovery, "_inspect", side_effect=source_advances),
            patch(
                "branespace.app.services.operational_failures.relevance.promotion_metadata_is_current",
                side_effect=validate_in_writer,
            ),
        ):
            result = recovery.recover(**values)
        self.assertEqual(validated_jobs, [record.job_id])
        self.assertFalse(result.resolved)
        self.assertTrue(result.failure.active)
        self.assertEqual(result.failure.last_request.status, "succeeded")
        self.assertFalse(result.failure.last_request.resolution_applied)

    def test_unreadable_job_coordination_withholds_normal_without_invented_evidence(self):
        owner = fixtures._MaintenanceHarness(home=self.home, current_revision=1)
        with patch(
            "branespace.data_layer.sqlite.relevance.projections.store."
            "SQLiteRelevanceHostProjectionCoordinationStore.list_recoverable",
            side_effect=RuntimeError("private-storage-error"),
        ):
            attempt = owner.run_once()
        self.assertEqual(attempt.state, State.RETRY)
        self.assertIsNone(attempt.job_id)
        with self.assertRaises(OperationalStatusUnavailable):
            require_reporting_complete(self.home)
        self.assertEqual(owner.requests, [])


class CanonicalRelevanceRevisionTests(TestCase):
    """Exercise real canonical source facts without replacing the revision reader."""

    _create = fixtures.HostProjectionMaintenanceServiceTests._create
    _record = fixtures.HostProjectionMaintenanceServiceTests._record
    _fail_before_dispatch = RelevanceOperationalFailureTests._fail_before_dispatch

    def setUp(self):
        from branespace.app.runtime.storage.selection import initialize_selected_core
        from branespace.bootstrap.home.paths import ensure_home

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.home = ensure_home(self.root / "home")
        initialize_selected_core(self.home)
        self.provider = sqlite_storage_provider(self.home)
        self.storage = RelevanceProjectionStorage(self.home, storage_provider=self.provider)

    def test_domain_record_recovery_uses_corpus_revision_and_fences_new_writes(self):
        from branespace.app.services.extensions.domain_records.authority import (
            CoreLocalRecordStorage,
        )
        from branespace.app.services.extensions.domain_records.catalog import (
            list_activated_domain_record_types,
        )
        from branespace.app.services.extensions.domain_records.commands import create_domain_record
        from tests.integration.domain_records.test_domain_record_commands import (
            PLUGIN_ID,
            RECORD_TYPE_ID,
            _write_plugin,
        )
        from tests.support.plugins.lifecycle import install_enable_activate_plugin

        source_root = self.root / "sources"
        _write_plugin(source_root)
        install_enable_activate_plugin(self.home, PLUGIN_ID, source_root)
        (activated,) = list_activated_domain_record_types(
            app_home=self.home, plugin_source_roots=(source_root,)
        )
        record_storage = CoreLocalRecordStorage(self.home, provider=self.provider)

        def create_record():
            action = str(uuid4())
            return create_domain_record(
                app_home=self.home,
                plugin_source_roots=(source_root,),
                authority_scope="local-test-authority",
                idempotency_key=action,
                declaring_plugin_id=PLUGIN_ID,
                record_type_id=RECORD_TYPE_ID,
                declaration_digest=activated.declaration_digest,
                action_id=action,
                document={"title": "Canonical source", "note": "Revision regression"},
                storage=record_storage,
            )

        create_record()
        create_record()
        record = self._create(metadata(1, source_plugin_id=PLUGIN_ID), target=2)
        with self.storage.open(readonly=True) as storage, storage.snapshot():
            revision, event_sequence = storage.source.domain_records.corpus_revision()
            self.assertEqual(revision, 2)
            self.assertGreater(event_sequence, revision)
            self.assertEqual(
                canonical_source_corpus_revision(record, storage=storage.source), revision
            )
        owner = fixtures._MaintenanceHarness(home=self.home, current_revision=revision)
        failure = self._fail_before_dispatch(owner, record)
        recovery = OperationalRecovery(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            mounted_runtime=None,
            maintenance_service=owner,
        )
        with patch.object(recovery, "require_current_plugin"):
            result = recovery.recover(
                failure_id=failure.failure_id,
                expected_revision=failure.revision,
                action_id=failure.actions[0].action_id,
                request_id=str(uuid4()),
            )
        self.assertTrue(result.resolved)
        self.assertIsNone(
            commands.read_active_failure(
                failure.problem_key, storage_provider=sqlite_storage_provider(self.home)
            )
        )
        promoted = self._record(record.job_id)
        with self.storage.open(readonly=True) as storage, storage.snapshot():
            self.assertTrue(promotion_metadata_is_current(promoted, storage=storage))
        advance = SQLiteDomainRecordProjectionStore.advance_corpus_revision
        transaction = record_storage.transaction
        writer_storage = []
        writer_revisions = []

        @contextmanager
        def observe_writer(session):
            selected = ProjectionStorageSession(RelevanceSourceStorage(session=session))
            with transaction(session) as scope:
                writer_storage.append(selected)
                try:
                    yield scope
                finally:
                    writer_storage.pop()

        def advance_and_check_writer(store, **values):
            revision = advance(store, **values)
            connection = store._connection
            self.assertTrue(connection.in_transaction)
            (selected,) = writer_storage
            self.assertIs(selected.source.session._connection, connection)
            # A fresh session sees revision 2 until this real create commits.
            with self.storage.open(readonly=True) as reader, reader.snapshot():
                self.assertEqual(
                    canonical_source_corpus_revision(promoted, storage=reader.source), 2
                )
            self.assertEqual(canonical_source_corpus_revision(promoted, storage=selected.source), 3)
            self.assertFalse(promotion_metadata_is_current(promoted, storage=selected))
            writer_revisions.append(revision)
            return revision

        with (
            patch.object(record_storage, "transaction", observe_writer),
            patch.object(
                SQLiteDomainRecordProjectionStore,
                "advance_corpus_revision",
                advance_and_check_writer,
            ),
        ):
            create_record()
        self.assertEqual(writer_revisions, [3])
        with self.storage.open(readonly=True) as storage, storage.snapshot():
            self.assertEqual(canonical_source_corpus_revision(promoted, storage=storage.source), 3)
            self.assertFalse(promotion_metadata_is_current(promoted, storage=storage))

    def test_message_source_uses_corpus_revision_not_event_sequence(self):
        record = SimpleNamespace(
            authorization=SimpleNamespace(
                payload={
                    "source_authority_id": MESSAGE_SOURCE_AUTHORITY_ID,
                    "source_corpus_id": MESSAGE_SOURCE_CORPUS_ID,
                }
            )
        )
        with self.storage.open() as storage, storage.transaction():
            events = storage.source.events
            for _ in range(2):
                events.append(event_type="test.unrelated", source="test", actor_id=None, payload={})
            for revision in (1, 2):
                accepted = events.append(
                    event_type="kernel.conversation.turn.accepted",
                    source="kernel.conversation.runtime",
                    actor_id=None,
                    payload={
                        "conversation_id": str(uuid4()),
                        "turn_id": str(uuid4()),
                        "submitted_message_id": str(uuid4()),
                        "submitted_content_object_id": "sha256:" + "a" * 64,
                    },
                )
                self.assertEqual(
                    storage.source.messages.current_revision(),
                    (revision, accepted.sequence),
                )
                self.assertGreater(accepted.sequence, revision)
                self.assertEqual(
                    canonical_source_corpus_revision(record, storage=storage.source), revision
                )
