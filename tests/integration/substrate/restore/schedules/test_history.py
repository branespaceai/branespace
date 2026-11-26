"""Native history transitions retain schedule facts without retaining dispatch."""

import tempfile
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from branespace.app.services.agents.scheduling.service import ScheduledTasks
from branespace.app.services.agents.sessions.personal.storage import PersonalExecutionStorage
from branespace.kernel.domain.agents.scheduling.records import ScheduleConflict
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInputConflict
from tests.integration.agents.pending_inputs import test_scheduled_tasks as scheduling_tests
from tests.integration.agents.pending_inputs.test_scheduled_tasks import (
    Calendar,
    SelectedSchedulingContract,
)
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.agents.inputs.recovery import remove_intake_projection


class NativeScheduleHistoryContract:
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        self.home.mkdir()
        self.history = self.enroll()
        self.storage = self.provider(self.history)
        self.fixture = SimpleNamespace(home=self.home, provider=self.storage)
        SelectedSchedulingContract.prepare_schedule(self.fixture)
        self.service = self.fixture.service

    def cross_history(self):
        # This deliberately tests the published history boundary. The separate
        # native backup test exercises pg_dump/pg_restore and file replacement.
        namespace = self.bound_namespace(self.history)
        departed = namespace.drain()
        transition = self.transition(self.history, departed)
        with (
            namespace.restoration(expected_history=self.history, departed=departed) as lease,
            lease.transaction() as (_session, scope),
        ):
            restored = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, restored)
        self.storage = self.provider(restored)
        self.service = ScheduledTasks(
            self.home,
            Calendar(),
            execution=PersonalExecutionStorage(self.storage),
            clock=lambda: self.fixture.now,
        )
        self.fixture.service = self.service

    def save(self):
        return scheduling_tests.ScheduledTaskTests.save(self.fixture)

    def due(self):
        return scheduling_tests.ScheduledTaskTests.due(self.fixture)

    def test_history_transition_requires_new_intent_and_retains_old_receipts(self):
        original = self.save()
        (old,) = self.due()
        self.cross_history()
        self.service.recover()
        self.fixture.now += timedelta(hours=2)
        self.service.advance_missed()
        self.assertEqual(self.service.claim_due(), [])
        task = self.service.snapshot()[0]
        self.assertTrue(task["requires_review"])
        self.assertTrue(task["occurrences"][0]["historical"])
        with self.service.transaction() as store:
            store.rebuild()
            self.assertEqual(store.occurrences(active=True), ())
            self.assertEqual(store.occurrence(old.occurrence_id), old)
        with (
            self.assertRaises(ScheduleConflict),
            self.storage.session() as session,
            session.transaction() as scope,
        ):
            session.schedules.put(
                old.advance(state="outcome_unknown", reason="Synthetic settlement"),
                previous=old,
                scope=scope,
            )
        (resumed,) = self.service.control(
            schedule_id=task["schedule_id"], expected_revision=task["revision"], action="resume"
        )
        self.assertFalse(resumed["requires_review"])
        self.assertNotEqual(resumed["definition_id"], original["definition_id"])
        (fresh,) = self.due()
        with self.service.transaction(readonly=True) as store:
            self.assertEqual(store.occurrences(active=True), (fresh,))
            self.assertEqual(store.occurrence(old.occurrence_id), old)

    def test_historical_claims_do_not_consume_current_capacity(self):
        for _ in range(3):
            self.fixture.schedule = str(uuid4())
            self.save()
        historical = self.due()
        self.assertEqual(len(historical), 3)
        self.cross_history()
        task = self.service.snapshot()[0]
        self.service.control(
            schedule_id=task["schedule_id"], expected_revision=task["revision"], action="resume"
        )
        (fresh,) = self.due()
        with self.service.transaction(readonly=True) as store:
            self.assertEqual(store.occurrences(active=True, limit=1), (fresh,))
            for old in historical:
                self.assertEqual(store.occurrence(old.occurrence_id), old)

    def test_historical_claim_neither_blocks_manual_nor_authorizes_scheduled_intake(self):
        from branespace.app.services.agents.sessions.lifecycle.private_storage import (
            create_private_conversation_in_transaction,
        )
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.kernel.domain.governance.identity import PrincipalScope

        self.save()
        (old,) = self.due()
        with self.storage.session() as session, session.transaction() as scope:
            principal = initialize_local_identity_in_session(session, scope=scope)
            conversation, _ = create_private_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=PrincipalScope(principal.principal_id, principal.private_space_id),
                clock=lambda: self.fixture.now,
                authority_scope="test:scheduled-history",
                idempotency_key=str(uuid4()),
            )
        old = self.service.bind_session(old, conversation.conversation_id)
        self.cross_history()
        with self.storage.session() as session, session.transaction() as scope:
            session.intake.require_direct_submission_available(
                old.session_id, "fresh-after-recovery", scope=scope
            )
            with self.assertRaises(PendingInputConflict):
                session.intake.require_scheduled_submission_available(old, scope=scope)
        with self.storage.session() as session, session.transaction():
            remove_intake_projection(
                session,
                table="scheduled_occurrences",
                key="occurrence_id",
                identity=old.occurrence_id,
            )
        with (
            self.assertRaises(ScheduleConflict),
            self.storage.session() as session,
            session.transaction() as scope,
        ):
            session.intake.require_direct_submission_available(
                old.session_id, "fresh-after-recovery", scope=scope
            )


class PostgreSQLScheduleHistoryTests(NativeScheduleHistoryContract, PostgreSQLRestoreFixture):
    pass


class OracleScheduleHistoryTests(NativeScheduleHistoryContract, OracleRestoreFixture):
    def setUp(self):
        from tests.integration.substrate.restore.oracle.test_record_lifecycle import (
            disposable_profile,
        )

        super().setUp()
        disposable_profile(self)


class MySQLScheduleHistoryTests(NativeScheduleHistoryContract, MySQLRestoreFixture):
    def setUp(self):
        from tests.integration.substrate.restore.mysql.test_record_lifecycle import (
            disposable_profile,
        )

        super().setUp()
        disposable_profile(self)


class SQLServerScheduleHistoryTests(NativeScheduleHistoryContract, SQLServerRestoreFixture):
    def setUp(self):
        from tests.integration.substrate.restore.sqlserver.test_native_tools import (
            disposable_profile,
        )

        super().setUp()
        disposable_profile(self)
