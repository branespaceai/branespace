"""A departed application owner cannot use restored query custody as fresh authority."""

import tempfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.relevance.persistence.authorization import change_query_authority
from branespace.app.services.relevance.query import settlement
from branespace.app.services.relevance.sources.catalog import RelevancePreparationUnavailable
from branespace.data_layer.postgresql.database.native_tools import export_core, prepare_replacement
from branespace.data_layer.postgresql.runtime.retained import capture_retained_tail
from branespace.kernel.domain.relevance.query_operations import RelevanceQueryOperationKind as Kind
from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationState as State,
)
from branespace.kernel.domain.substrate.operational_failures import OperationalStatusUnavailable
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.relevance.custody.test_selected_admission import SelectedAdmissionContract
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.integration.substrate.restore.native.native_tools_fixture import DockerPostgreSQLTools


class NativeAdmissionRestoreTests(PostgreSQLRestoreFixture):
    arrange = SelectedAdmissionContract.arrange
    owner = SelectedAdmissionContract.owner
    create = SelectedAdmissionContract.create
    authority = SelectedAdmissionContract.authority
    dispatch = SelectedAdmissionContract.dispatch
    current = SelectedAdmissionContract.current

    def test_departed_owner_cannot_dispatch_or_settle_after_actual_history_replacement(self):
        self.history = self.enroll()
        self.storage = self.provider(self.history)
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        self.arrange()
        owner = self.owner()
        inspection = dict(
            focus_session_id=self.focus, focus_turn_id=None, caller_coordinate="local-node:test"
        )
        self.assertEqual(owner.inspect_authorization(**inspection).routes, ())
        inflight = self.dispatch(owner, self.create(owner))
        prepared = self.create(owner, kind=Kind.READINESS)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            backup = session.events.list_events()[-1]
        namespace = self.bound_namespace(self.history)
        departed = namespace.drain()
        tools = DockerPostgreSQLTools(self.operator)
        archive = self.home / "query-owner.dump"
        with (
            namespace.capture(expected_history=self.history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            artifact = export_core(snapshot, tools, self.operator, archive)
        # A completion after the backup demonstrates why restoring its in-flight
        # row cannot authorize another dispatch, even if the operation is known.
        with self.provider(self.history, operator=True).session() as session, session.transaction():
            session.relevance_queries.terminalize(
                operation_id=inflight.operation_id,
                expected_state=State.IN_FLIGHT,
                terminal_state=State.SUCCEEDED,
                failure_code=None,
                now="2026-10-07T12:00:01.000Z",
            )
        with (
            namespace.capture(expected_history=self.history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            retained = capture_retained_tail(
                snapshot,
                backup_history_id=self.history.history_id,
                backup_event_id=backup.id,
                backup_event_sequence=backup.sequence,
            )
        self.assertIn(inflight.operation_id, {item.record_id for item in retained.review})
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
            ) as replacement:
                self.assertEqual(replacement.replace(), artifact.fingerprint)
            with lease.transaction() as (_, scope):
                current = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, current)
        self.assertNotEqual(current.history_id, self.history.history_id)
        with self.assertRaises(RelevancePreparationUnavailable):
            owner.inspect_authorization(**inspection)
        for active in (True, False):
            with self.assertRaises(CoreStorageUnavailable):
                change_query_authority(owner, self.authority(), active)
        with self.assertRaises(CoreStorageUnavailable):
            owner._bind_operation_scope(prepared, authority_scope=self.authority())
        self.assertFalse(
            owner._consume_operation_nonce(
                inflight, nonce=inflight.operation_nonce, authority_scope=self.authority()
            )
        )
        self.assertFalse(
            settlement.settle_query_operation(
                owner,
                inflight,
                succeeded=True,
                completion_proven=True,
                failure_code="relevance.unused",
                _retained_reporting_custody=True,
            )
        )
        with self.assertRaises(CoreStorageUnavailable):
            owner._recover_prior_runtime_once()
        self.history, self.storage = current, self.provider(current)
        with patch("sqlite3.connect", side_effect=AssertionError("native owner opened SQLite")):
            fresh = self.owner()
            self.assertEqual(fresh.inspect_authorization(**inspection).routes, ())
            self.assertIs(self.current(inflight).state, State.IN_FLIGHT)
            self.assertIs(self.current(prepared).state, State.PREPARED)
            with self.assertRaises(OperationalStatusUnavailable):
                fresh.require_reporting_complete()
            fresh._recover_prior_runtime_once()
            fresh.require_reporting_complete()
            self.assertIs(self.current(inflight).state, State.OUTCOME_UNKNOWN)
            self.assertIs(self.current(prepared).state, State.FAILED)
            with self.storage.session(readonly=True) as session, session.read_snapshot():
                failures = session.operational_failures.list_active()
            self.assertTrue(any(record.outcome == "outcome_unknown" for record in failures))
            from tests.integration.relevance.commands.query_contract import (
                assert_fixed_query_commands,
            )

            # The fixed writer must retain the original restored-history
            # exclusion validator, including an empty exclusion inventory.
            assert_fixed_query_commands(self)
