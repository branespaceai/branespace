"""Canonical direct-resource prefixes, including uncertain and malformed histories."""

import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.governance.authorizations.direct_invocations import (
    SQLiteDirectResourceInvocationStore,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.direct_invocations import (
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
        self.db = self.enterContext(closing(connect_existing_database(database_path(home))))
        self.store = SQLiteDirectResourceInvocationStore(
            self.db, transactions=SQLiteUnitOfWork(self.db)
        )
        self.base, reserved, dispatch = records()
        self.reserved = dict(reserved) | {"deadline_epoch_ms": time.time_ns() // 1_000_000 + 30_000}
        self.dispatch = direct_resource_dispatch(
            self.reserved, dispatch["protected_resource_dispatch"]
        )

    def append(self, dispatch=None, settlement=None, reservation=None):
        return self.store._append(
            direct_resource_trace(
                self.base,
                reservation=reservation or self.reserved,
                dispatch=dispatch,
                settlement=settlement,
            )
        )

    def test_unknown_remains_inspectable_and_a_duplicate_dispatch_invalidates_the_prefix(self):
        self.append()
        self.append(self.dispatch)
        terminal = {
            "state": "outcome_unknown",
            "diagnostic_code": None,
            "response_admission_digest": None,
        }
        self.append(self.dispatch, terminal)
        identity = self.reserved["invocation_id"]
        self.assertEqual(self.store.get(identity).settlement, terminal)
        self.append(self.dispatch, terminal)
        with self.assertRaisesRegex(ValueError, "oauth_direct_prefix_invalid"):
            self.store.get(identity)

    def test_a_dispatch_cannot_create_its_own_reservation(self):
        self.append(self.dispatch)
        with self.assertRaisesRegex(ValueError, "oauth_direct_prefix_invalid"):
            self.store.get(self.reserved["invocation_id"])

    def test_an_unbounded_deadline_is_not_replayable_authority(self):
        self.append(
            reservation=dict(self.reserved)
            | {"deadline_epoch_ms": time.time_ns() // 1_000_000 + 120_000}
        )
        with self.assertRaisesRegex(ValueError, "oauth_direct_deadline_invalid"):
            self.store.get(self.reserved["invocation_id"])
