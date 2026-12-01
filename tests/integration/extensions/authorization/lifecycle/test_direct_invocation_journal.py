"""Canonical direct-resource prefixes, including uncertain and malformed histories."""

import tempfile
import time
import unittest
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.common.authorization_journal.resource.direct_invocations import (
    replay_direct_resource_invocation,
)
from branespace.data_layer.common.authorization_journal.resource.resource_custody import (
    OAuthResourceUseUnavailable,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    connect_readonly_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.governance.authorizations.direct_invocations import (
    SQLiteDirectResourceInvocationStore,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.services.connections.oauth._journals.direct_invocations import (
    direct_resource_dispatch,
    direct_resource_trace,
)
from tests.contract.authorization.ceremonies.test_direct_resource_invocations import records


class DirectResourceJournalTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="branespace-direct-oauth-journal-")
        self.addCleanup(temporary.cleanup)
        home = ensure_home(Path(temporary.name) / "home")
        initialize_database(home)
        self.path = database_path(home)
        self.db = self.enterContext(closing(connect_existing_database(self.path)))
        self.store = SQLiteDirectResourceInvocationStore(
            self.db, transactions=SQLiteUnitOfWork(self.db)
        )
        self.base, reserved, dispatch = records()
        self.reserved = dict(reserved) | {"deadline_epoch_ms": time.time_ns() // 1_000_000 + 30_000}
        self.dispatch = direct_resource_dispatch(
            self.reserved, dispatch["protected_resource_dispatch"]
        )

    def trace(self, dispatch=None, settlement=None, reservation=None):
        return direct_resource_trace(
            self.base,
            reservation=self.reserved if reservation is None else reservation,
            dispatch=dispatch,
            settlement=settlement,
        )

    def read_committed(self):
        with closing(connect_readonly_database(self.path)) as db:
            journal = SQLiteDirectResourceInvocationStore(db, transactions=SQLiteUnitOfWork(db))
            return journal.get(self.reserved["invocation_id"])

    def assert_rejected(self, trace, *, prefix, replay_error):
        with self.assertRaises(OAuthResourceUseUnavailable):
            self.store._append(trace)
        self.assertEqual(self.read_committed(), prefix)

        # The independent replay check also covers previously stored malformed
        # records, which the current native appender refuses to commit.
        events = () if prefix is None else prefix.events
        candidate = Event(
            sequence=events[-1].sequence + 1 if events else 1,
            id=str(uuid4()),
            event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
            actor_id=self.base["caller_plugin_id"],
            source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
            payload=trace,
            created_at=datetime.now(UTC).isoformat(timespec="seconds"),
        )
        with self.assertRaisesRegex(ValueError, replay_error):
            replay_direct_resource_invocation((*events, candidate))

    def test_unknown_remains_inspectable_and_a_duplicate_dispatch_invalidates_the_prefix(self):
        self.store._append(self.trace())
        self.store._append(self.trace(self.dispatch))
        terminal = {
            "state": "outcome_unknown",
            "diagnostic_code": None,
            "response_admission_digest": None,
        }
        trace = self.trace(self.dispatch, terminal)
        self.store._append(trace)
        prefix = self.read_committed()
        self.assertEqual(prefix.settlement, terminal)
        self.assertEqual(len(prefix.events), 3)
        self.assert_rejected(trace, prefix=prefix, replay_error="oauth_direct_prefix_invalid")

    def test_a_dispatch_cannot_create_its_own_reservation(self):
        self.assert_rejected(
            self.trace(self.dispatch), prefix=None, replay_error="oauth_direct_prefix_invalid"
        )

    def test_an_unbounded_deadline_is_not_replayable_authority(self):
        reservation = dict(self.reserved) | {
            "deadline_epoch_ms": time.time_ns() // 1_000_000 + 120_000
        }
        self.assert_rejected(
            self.trace(reservation=reservation),
            prefix=None,
            replay_error="oauth_direct_deadline_invalid",
        )
