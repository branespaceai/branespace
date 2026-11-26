"""Real SQLite admission contention remains pending without inventing an effect."""

import sqlite3
from contextlib import closing, contextmanager
from unittest import TestCase
from unittest.mock import patch

from branespace.app.services.operational_failures import commands
from branespace.app.services.operational_failures.relevance import problem_key
from branespace.app.services.relevance.maintenance.contracts import (
    ProjectionReadAdmissionBusy,
    RelevanceHostProjectionSourceAdvanced,
)
from branespace.app.services.relevance.maintenance.contracts import (
    RelevanceHostProjectionMaintenanceState as State,
)
from branespace.app.services.relevance.maintenance.service import (
    RelevanceHostProjectionMaintenanceService,
)
from branespace.app.services.relevance.persistence.projections import RelevanceProjectionStorage
from branespace.data_layer.sqlite.database.manager import (
    DatabaseSessionError,
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.relevance.projections.store import (
    SQLiteRelevanceHostProjectionCoordinationStore,
)
from branespace.data_layer.sqlite.transactions.admission import (
    SQLiteWriteAdmissionBusy,
    defer_unstarted_write,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.data_layer.sqlite.transactions.write_queue import (
    SQLiteWriterAdmissionReentry,
    SQLiteWriterAdmissionTimeout,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionLifecycleState as Lifecycle,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionOutcomeUnknownError,
)
from tests.integration.relevance.maintenance import test_authorization as authority
from tests.integration.relevance.maintenance.test_service import _MaintenanceHarness
from tests.integration.substrate.operational_failures import test_relevance as operational
from tests.support.substrate.home import sqlite_storage_provider
from tests.unit.relevance.test_host_projection_maintenance_authority import _scope


class WriteQueueDeferralTests(TestCase):
    def test_only_exact_queue_timeout_without_any_change_is_safe_deferral(self):
        class ForeignTimeout(SQLiteWriterAdmissionTimeout):
            pass

        error = SQLiteWriterAdmissionTimeout("queue exhausted")
        self.assertFalse(hasattr(error, "sqlite_errorcode"))
        self.assertFalse(hasattr(error, "sqlite_errorname"))
        wrapped = DatabaseSessionError("database failure", sqlite_cause=error)
        self.assertIsNone(wrapped.sqlite_error_code)
        self.assertIsNone(wrapped.sqlite_error_name)
        with closing(sqlite3.connect(":memory:", isolation_level=None)) as connection:
            connection.execute("CREATE TABLE sample (value INTEGER)")
            with self.assertRaises(SQLiteWriteAdmissionBusy), defer_unstarted_write(connection):
                raise error
            for unsafe in (ForeignTimeout("foreign"), SQLiteWriterAdmissionReentry("nested")):
                with (
                    self.subTest(error=type(unsafe).__name__),
                    self.assertRaises(type(unsafe)),
                    defer_unstarted_write(connection),
                ):
                    raise unsafe
            with (
                SQLiteUnitOfWork(connection).transaction(),
                self.assertRaises(SQLiteWriterAdmissionTimeout),
                defer_unstarted_write(connection),
            ):
                raise error
            with (
                self.assertRaises(SQLiteWriterAdmissionTimeout),
                defer_unstarted_write(connection),
            ):
                connection.execute("INSERT INTO sample VALUES (1)")
                raise error


class _ImmediateStorage:
    def __init__(self, provider):
        self.provider = provider

    def phase_session(self, *, readonly=False, expected_history=None):
        return self.provider.phase_session(
            readonly=readonly, wait_for_locks=False, expected_history=expected_history
        )

    @contextmanager
    def session(self, *, readonly=False):
        with self.provider.session(readonly=readonly) as session:
            # Same native locks without five seconds per injected conflict.
            session._connection.execute("PRAGMA busy_timeout = 0")
            yield session


class _AuthorizedOwner(_MaintenanceHarness):
    _acquire_job = RelevanceHostProjectionMaintenanceService._acquire_job
    _authority_scope_for_record = (
        RelevanceHostProjectionMaintenanceService._authority_scope_for_record
    )
    _require_authorization = RelevanceHostProjectionMaintenanceService._require_authorization

    def __init__(self, *, home):
        super().__init__(home=home, current_revision=1)
        self._storage = RelevanceProjectionStorage(
            home, storage_provider=_ImmediateStorage(sqlite_storage_provider(home))
        )
        self._job_custody._storage = self._storage

    def _prepared(self, record):
        prepared = super()._prepared(record)
        prepared.maintenance_authority_scope = _scope()
        return prepared


class MaintenanceDatabaseContentionTests(TestCase):
    setUpClass = classmethod(operational.RelevanceOperationalFailureTests.setUpClass.__func__)
    _record = authority.HostProjectionMaintenanceAuthorizationTests._record
    _create = authority.HostProjectionMaintenanceAuthorizationTests._create
    _grant = authority.HostProjectionMaintenanceAuthorizationTests._grant
    _revoke = authority.HostProjectionMaintenanceAuthorizationTests._revoke

    def setUp(self):
        operational.RelevanceOperationalFailureTests.setUp(self)
        self.scope = _scope()
        self._grant()
        self.record = self._create(generation=1)
        self.owner = _AuthorizedOwner(home=self.home)

    def _contended_attempt(self, stage):
        with closing(connect_existing_database(database_path(self.home))) as blocker:
            if stage == "acquire":
                blocker.execute("BEGIN IMMEDIATE")
                try:
                    return self.owner.run_once()
                finally:
                    blocker.execute("ROLLBACK")
            acquire = self.owner._acquire_job

            def acquire_then_block(**values):
                acquired = acquire(**values)
                blocker.execute("BEGIN IMMEDIATE")
                return acquired

            with patch.object(self.owner, "_acquire_job", side_effect=acquire_then_block):
                try:
                    return self.owner.run_once()
                finally:
                    if blocker.in_transaction:
                        blocker.execute("ROLLBACK")

    def _assert_waiting(self, attempt):
        self.assertEqual(attempt.state, State.RETRY)
        self.assertEqual(attempt.reason_code, "relevance.maintenance.database_busy")
        self.assertFalse(attempt.more_work)

    def test_host_read_contention_after_reservation_waits_for_exact_receipt(self):
        phases = []

        def busy(**values):
            phases.append(values["request"].payload["phase"])
            raise ProjectionReadAdmissionBusy("no storage session")

        with (
            self.assertNoLogs("branespace.app.services.relevance.maintenance", level="WARNING"),
            patch.object(self.owner, "_invoke_worker", side_effect=busy),
        ):
            self._assert_waiting(self.owner.run_once())
            opened = self._record(self.record.job_id).inflight_operation
            self._assert_waiting(self.owner.run_once())
            self.assertIsNone(
                commands.read_active_failure(
                    problem_key(self.record),
                    storage_provider=sqlite_storage_provider(self.home),
                )
            )
        self.assertIsNotNone(opened)
        self.assertEqual(self._record(self.record.job_id).inflight_operation, opened)
        self.assertEqual(phases, ["execute", "recover_receipt"])
        self.owner.unknown_on_recovery = True
        self.assertEqual(self.owner.run_once().state, State.OUTCOME_UNKNOWN)
        self.assertEqual([request["phase"] for request in self.owner.requests], ["recover_receipt"])

    def test_busy_acquisition_and_operation_admission_resume_to_promotion(self):
        for stage in ("acquire", "operation"):
            with self.subTest(stage=stage):
                self._assert_waiting(self._contended_attempt(stage))
                current = self._record(self.record.job_id)
                self.assertIsNone(current.inflight_operation)
                self.assertEqual(current.checkpoint.revision, 0)
                self.assertEqual(self.owner.requests, [])
                self.assertIsNone(
                    commands.read_active_failure(
                        problem_key(current), storage_provider=sqlite_storage_provider(self.home)
                    )
                )
        self.assertEqual(
            [self.owner.run_once().state for _ in range(4)],
            [State.APPLIED, State.FINALIZED, State.PROMOTION_RESERVED, State.PROMOTED],
        )
        self.assertEqual(len(self.owner.requests), 2)
        self.assertIsNone(
            commands.read_active_failure(
                problem_key(self.record), storage_provider=sqlite_storage_provider(self.home)
            )
        )

    def test_source_growth_during_planning_yields_without_failure_and_resumes(self):
        with (
            patch.object(
                self.owner,
                "prepare_for_record",
                side_effect=(RelevanceHostProjectionSourceAdvanced("source grew before count")),
            ),
            self.assertNoLogs("branespace.app.services.relevance.maintenance", level="WARNING"),
        ):
            attempt = self.owner.run_once()
        self.assertEqual(attempt.state, State.RETRY)
        self.assertEqual(attempt.reason_code, "relevance.maintenance.source_advanced_before_plan")
        self.assertFalse(attempt.more_work)
        current = self._record(self.record.job_id)
        self.assertEqual(current.lifecycle_state, Lifecycle.ACTIVE)
        self.assertIsNone(current.inflight_operation)
        self.assertEqual(current.checkpoint, self.record.checkpoint)
        self.assertEqual(self.owner.requests, [])
        self.assertIsNone(
            commands.read_active_failure(
                problem_key(current), storage_provider=sqlite_storage_provider(self.home)
            )
        )
        self.assertEqual(
            [self.owner.run_once().state for _ in range(4)],
            [State.APPLIED, State.FINALIZED, State.PROMOTION_RESERVED, State.PROMOTED],
        )
        self.assertEqual(len(self.owner.requests), 2)

    def test_busy_target_growth_reservation_and_promotion_wait_without_repeating_work(self):
        self.owner.current_revision = 2
        transitions = (
            (State.COALESCED, ()),
            (State.PROMOTION_RESERVED, (State.APPLIED, State.FINALIZED)),
            (State.PROMOTED, ()),
        )
        for expected, preparation in transitions:
            for state in preparation:
                self.assertEqual(self.owner.run_once().state, state)
            before = self._record(self.record.job_id)
            requests = list(self.owner.requests)
            with (
                self.subTest(transition=expected),
                self.assertNoLogs("branespace.app.services.relevance.maintenance", level="WARNING"),
            ):
                self._assert_waiting(self._contended_attempt("operation"))
            current = self._record(self.record.job_id)
            self.assertEqual(current.checkpoint, before.checkpoint)
            self.assertEqual(current.lifecycle_state, before.lifecycle_state)
            self.assertIsNone(current.inflight_operation)
            self.assertEqual(self.owner.requests, requests)
            self.assertIsNone(
                commands.read_active_failure(
                    problem_key(current), storage_provider=sqlite_storage_provider(self.home)
                )
            )
            self.assertEqual(self.owner.run_once().state, expected)
        self.assertEqual(len(self.owner.requests), 2)

    def test_busy_target_growth_after_receipt_keeps_checkpoint_and_resumes_without_replay(self):
        with closing(connect_existing_database(database_path(self.home))) as blocker:
            revalidate = self.owner.revalidate_prepared

            def grow_after_checkpoint(**values):
                settled = values["record"].checkpoint.provider_receipt_digest is not None
                if settled:
                    self.owner.current_revision = 2
                prepared = revalidate(**values)
                if settled:
                    blocker.execute("BEGIN IMMEDIATE")
                return prepared

            with (
                patch.object(self.owner, "revalidate_prepared", side_effect=grow_after_checkpoint),
                self.assertNoLogs("branespace.app.services.relevance.maintenance", level="WARNING"),
            ):
                try:
                    self._assert_waiting(self.owner.run_once())
                finally:
                    if blocker.in_transaction:
                        blocker.execute("ROLLBACK")
        settled = self._record(self.record.job_id)
        self.assertIsNone(settled.inflight_operation)
        self.assertEqual(settled.checkpoint.indexed_through_revision, 1)
        self.assertEqual(settled.checkpoint.target_corpus_revision, 1)
        self.assertIsNotNone(settled.checkpoint.provider_receipt_digest)
        self.assertIsNone(
            commands.read_active_failure(
                problem_key(settled), storage_provider=sqlite_storage_provider(self.home)
            )
        )
        self.assertEqual(
            [self.owner.run_once().state for _ in range(5)],
            [
                State.COALESCED,
                State.APPLIED,
                State.FINALIZED,
                State.PROMOTION_RESERVED,
                State.PROMOTED,
            ],
        )
        self.assertEqual(len(self.owner.requests), 3)
        self.assertTrue(all(request["phase"] == "execute" for request in self.owner.requests))

    def test_admission_marker_from_transition_body_is_not_safe_waiting(self):
        self.assertEqual(self.owner.run_once().state, State.APPLIED)
        self.assertEqual(self.owner.run_once().state, State.FINALIZED)
        with patch.object(
            SQLiteRelevanceHostProjectionCoordinationStore,
            "reserve_promotion",
            side_effect=TransactionAdmissionBusy("body already entered"),
        ):
            attempt = self.owner.run_once()
        self.assertEqual(attempt.reason_code, "relevance.maintenance.retry")
        self.assertEqual(self._record(self.record.job_id).lifecycle_state, Lifecycle.ACTIVE)
        self.assertEqual(len(self.owner.requests), 2)

    def test_source_growth_does_not_supply_inflight_recovery_or_permission(self):
        with patch.object(
            self.owner,
            "prepare_for_record",
            side_effect=(RelevanceHostProjectionSourceAdvanced("source grew before count")),
        ):
            self.assertEqual(self.owner.run_once().state, State.RETRY)
        self._revoke()
        self.assertEqual(self.owner.run_once().state, State.INVALIDATED)
        self.assertEqual(self.owner.requests, [])

    def test_source_growth_marker_during_recovery_does_not_authorize_safe_replan(self):
        self.owner.fail_next_execute = True
        self.assertEqual(self.owner.run_once().state, State.RETRY)
        before = self._record(self.record.job_id)
        with patch.object(
            self.owner,
            "prepare_recovery_for_record",
            side_effect=(RelevanceHostProjectionSourceAdvanced("not a safe pre-dispatch read")),
        ):
            result = self.owner.run_once()
        self.assertNotEqual(result.reason_code, "relevance.maintenance.source_advanced_before_plan")
        self.assertEqual(
            self._record(self.record.job_id).inflight_operation, before.inflight_operation
        )
        self.assertEqual(len(self.owner.requests), 1)

    def test_source_growth_after_receipt_keeps_completed_checkpoint_without_replay(self):
        revalidate = self.owner.revalidate_prepared
        validations = 0

        def revalidate_with_late_source_growth(**values):
            nonlocal validations
            validations += 1
            if validations == 2:
                raise RelevanceHostProjectionSourceAdvanced("source grew after receipt")
            return revalidate(**values)

        with (
            patch.object(self.owner, "revalidate_prepared", revalidate_with_late_source_growth),
            self.assertNoLogs("branespace.app.services.relevance.maintenance", level="WARNING"),
        ):
            self.assertEqual(self.owner.run_once().state, State.APPLIED)
        current = self._record(self.record.job_id)
        self.assertIsNone(current.inflight_operation)
        self.assertEqual(current.checkpoint.indexed_through_revision, 1)
        self.assertIsNotNone(current.checkpoint.provider_receipt_digest)
        self.assertIsNone(
            commands.read_active_failure(
                problem_key(current), storage_provider=sqlite_storage_provider(self.home)
            )
        )
        self.assertEqual(
            [self.owner.run_once().state for _ in range(3)],
            [State.FINALIZED, State.PROMOTION_RESERVED, State.PROMOTED],
        )
        self.assertEqual(len(self.owner.requests), 2)

    def test_revoked_grant_after_wait_prevents_dispatch(self):
        self._assert_waiting(self._contended_attempt("operation"))
        self._revoke()
        result = self.owner.run_once()
        self.assertEqual(result.state, State.INVALIDATED)
        self.assertEqual(result.reason_code, "relevance.maintenance.permission_revoked")
        self.assertEqual(self.owner.requests, [])
        self.assertEqual(self._record(self.record.job_id).lifecycle_state, Lifecycle.INVALIDATED)

    def test_busy_receipt_checkpoint_recovers_exact_receipt_even_after_revocation(self):
        logger = "branespace.app.services.relevance.maintenance.diagnostics"
        with closing(connect_existing_database(database_path(self.home))) as blocker:
            invoke = self.owner._invoke_worker

            def finish_then_block_checkpoint(**values):
                receipt = invoke(**values)
                blocker.execute("BEGIN IMMEDIATE")
                return receipt

            for phase in ("execute", "recover_receipt"):
                with (
                    patch.object(
                        self.owner, "_invoke_worker", side_effect=finish_then_block_checkpoint
                    ),
                    self.assertNoLogs(logger, level="WARNING"),
                ):
                    try:
                        self._assert_waiting(self.owner.run_once())
                    finally:
                        blocker.execute("ROLLBACK")
                record = self._record(self.record.job_id)
                self.assertIsNotNone(record.inflight_operation)
                self.assertEqual(record.checkpoint.revision, 0)
                self.assertEqual(self.owner.requests[-1]["phase"], phase)
                self.assertIsNone(
                    commands.read_active_failure(
                        problem_key(record), storage_provider=sqlite_storage_provider(self.home)
                    )
                )
            operation = record.inflight_operation
        self._revoke()
        self.assertEqual(self.owner.run_once().state, State.RECOVERED)
        settled = self._record(self.record.job_id)
        self.assertIsNone(settled.inflight_operation)
        self.assertEqual(settled.checkpoint.settled_operation_id, operation.operation_id)
        self.assertEqual(
            [request["phase"] for request in self.owner.requests],
            ["execute", "recover_receipt", "recover_receipt"],
        )
        self.assertEqual(self.owner.run_once().state, State.INVALIDATED)

    def test_post_receipt_planner_marker_is_not_misreported_as_database_wait(self):
        revalidate = self.owner.revalidate_prepared

        def reject_after_checkpoint(**values):
            if values["record"].checkpoint.provider_receipt_digest is not None:
                raise TransactionAdmissionBusy("planner marker is not write-admission proof")
            return revalidate(**values)

        with patch.object(self.owner, "revalidate_prepared", side_effect=reject_after_checkpoint):
            result = self.owner.run_once()
        self.assertEqual(
            result.reason_code, "relevance.maintenance.provider_receipt_settlement_retry"
        )
        self.assertIsNone(self._record(self.record.job_id).inflight_operation)

    def test_busy_recovery_admission_keeps_failure_and_never_redispatches(self):
        self.owner.fail_next_execute = True
        self.assertEqual(self.owner.run_once().state, State.RETRY)
        before = self._record(self.record.job_id)
        failure = commands.read_active_failure(
            problem_key(before), storage_provider=sqlite_storage_provider(self.home)
        )
        self.assertIsNotNone(failure)
        self._assert_waiting(self._contended_attempt("acquire"))
        self.assertEqual(self._record(self.record.job_id), before)
        self.assertEqual(
            commands.read_active_failure(
                problem_key(before), storage_provider=sqlite_storage_provider(self.home)
            ),
            failure,
        )
        self.assertEqual(len(self.owner.requests), 1)
        self.assertEqual(self.owner.run_once().state, State.RECOVERED)
        self.assertEqual(
            [request["phase"] for request in self.owner.requests],
            ["execute", "recover_receipt"],
        )

    def test_nonbusy_admission_error_remains_an_observed_failure(self):
        failure = sqlite3.OperationalError("private path must not be disclosed")
        failure.sqlite_errorcode = sqlite3.SQLITE_IOERR
        with patch.object(
            SQLiteRelevanceHostProjectionCoordinationStore,
            "begin_operation",
            side_effect=failure,
        ):
            attempt = self.owner.run_once()
        self.assertEqual(attempt.reason_code, "relevance.maintenance.retry")
        self.assertIsNotNone(
            commands.read_active_failure(
                problem_key(self.record), storage_provider=sqlite_storage_provider(self.home)
            )
        )
        self.assertEqual(self.owner.requests, [])

    def test_admission_marker_from_planner_or_provider_does_not_become_safe_waiting(self):
        with patch.object(
            self.owner, "prepare_for_record", side_effect=TransactionAdmissionBusy("synthetic")
        ):
            result = self.owner.run_once()
        self.assertEqual(result.reason_code, "relevance.maintenance.retry")
        with patch.object(
            self.owner, "_invoke_worker", side_effect=TransactionAdmissionBusy("synthetic")
        ):
            result = self.owner.run_once()
        self.assertEqual(result.reason_code, "relevance.maintenance.provider_outcome_unresolved")
        self.assertIsNotNone(self._record(self.record.job_id).inflight_operation)

    def test_guard_rejects_unknown_codes_nested_transactions_and_changed_rows(self):
        class ForeignOperationalError(sqlite3.OperationalError):
            pass

        with closing(connect_existing_database(database_path(self.home))) as connection:
            for code in (-251, True, 65541, sqlite3.SQLITE_IOERR):
                with self.subTest(code=code):
                    error = sqlite3.OperationalError("invalid contention evidence")
                    error.sqlite_errorcode = code
                    with (
                        self.assertRaises(sqlite3.OperationalError),
                        defer_unstarted_write(connection),
                    ):
                        raise error
            foreign = ForeignOperationalError("untrusted error")
            foreign.sqlite_errorcode = sqlite3.SQLITE_BUSY
            with self.assertRaises(ForeignOperationalError), defer_unstarted_write(connection):
                raise foreign
            error = sqlite3.OperationalError("busy after host change")
            error.sqlite_errorcode = sqlite3.SQLITE_BUSY
            connection.execute("BEGIN IMMEDIATE")
            try:
                with self.assertRaises(sqlite3.OperationalError), defer_unstarted_write(connection):
                    raise error
            finally:
                connection.execute("ROLLBACK")
            with self.assertRaises(sqlite3.OperationalError), defer_unstarted_write(connection):
                connection.execute(
                    "UPDATE jobs SET updated_at = updated_at WHERE id = ?",
                    (self.record.job_id,),
                )
                raise error

    def test_unknown_commit_and_rollback_acknowledgements_are_not_safe_waiting(self):
        class LostAcknowledgement:
            def __init__(self, connection, statement):
                self.connection = connection
                self.statement = statement

            def __getattr__(self, name):
                return getattr(self.connection, name)

            def execute(self, statement):
                result = self.connection.execute(statement)
                if statement == self.statement:
                    failure = sqlite3.OperationalError("unconfirmed acknowledgement")
                    failure.sqlite_errorcode = sqlite3.SQLITE_BUSY
                    raise failure
                return result

        with closing(connect_existing_database(database_path(self.home))) as connection:
            for statement in ("COMMIT", "ROLLBACK"):
                with self.subTest(statement=statement):
                    uncertain = LostAcknowledgement(connection, statement)
                    with (
                        self.assertRaises(TransactionOutcomeUnknownError),
                        defer_unstarted_write(uncertain),
                        SQLiteUnitOfWork(uncertain).transaction(),
                    ):
                        if statement == "ROLLBACK":
                            raise ValueError("body rejected")

    def test_autocommit_admission_blocked_by_reader_is_proven_unmodified(self):
        with (
            closing(connect_existing_database(database_path(self.home))) as connection,
            closing(connect_existing_database(database_path(self.home))) as reader,
        ):
            connection.execute("PRAGMA busy_timeout=0")
            # jobs now has projection triggers. SQLite counts their attempted
            # writes even when COMMIT fails, so use a genuinely untouched admission body.
            connection.execute("CREATE TABLE admission_sample (id INTEGER PRIMARY KEY)")
            connection.execute("INSERT INTO admission_sample VALUES (1)")
            reader.execute("BEGIN")
            reader.execute("SELECT id FROM admission_sample").fetchall()
            before = connection.total_changes
            try:
                with (
                    self.assertRaises(SQLiteWriteAdmissionBusy),
                    defer_unstarted_write(connection),
                ):
                    connection.execute(
                        "UPDATE admission_sample SET id = id RETURNING id"
                    ).fetchone()
            finally:
                reader.execute("ROLLBACK")
            self.assertEqual(connection.total_changes, before)
            self.assertFalse(connection.in_transaction)
