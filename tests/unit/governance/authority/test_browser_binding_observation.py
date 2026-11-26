"""Preliminary pairing observations never confer proof or session authority."""

from concurrent.futures import ThreadPoolExecutor
from importlib import import_module
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from branespace.app.services.governance.local_access.browser_bindings.authority_gate import (
    BrowserBindingAuthorityGate,
)


class BindingObservationTests(TestCase):
    def setUp(self):
        self.store = Mock()
        self.store.is_active.return_value = True
        self.gate = BrowserBindingAuthorityGate(
            store=self.store, installation_id="installation", shell_origin="origin"
        )
        self.time = self.enterContext(
            patch(
                "branespace.app.services.governance.local_access.browser_bindings.authority_gate.monotonic",
                return_value=10.0,
            )
        )

    def test_positive_only_fixed_deadline_exact_binding_and_fresh_boundary(self):
        self.assertTrue(self.gate.allows_preliminary("one"))
        self.time.return_value = 11.9
        self.assertTrue(self.gate.allows_preliminary("one"))
        self.store.is_active.assert_called_once_with(
            "one", installation_id="installation", shell_origin="origin"
        )
        self.assertTrue(self.gate.allows_preliminary("two"))
        self.time.return_value = 12.0
        self.assertTrue(self.gate.allows_preliminary("one"))
        self.assertEqual(self.store.is_active.call_count, 3)
        self.store.is_active.return_value = False
        self.assertFalse(self.gate.allows("one"))
        self.assertEqual(self.store.is_active.call_count, 4)
        self.time.return_value = 14.0
        self.assertFalse(self.gate.allows_preliminary("one"))
        self.assertFalse(self.gate.allows_preliminary("one"))
        self.assertEqual(self.store.is_active.call_count, 6)
        self.store.is_active.side_effect = RuntimeError("unavailable")
        self.assertFalse(self.gate.allows_preliminary("one"))
        self.store.is_active.side_effect = None
        self.store.is_active.return_value = True
        self.assertTrue(self.gate.allows_preliminary("one"))

    def test_slow_read_has_no_new_lifetime_after_completion(self):
        def read(*_args, **_kwargs):
            self.time.return_value = 12.1
            return True

        self.store.is_active.side_effect = read
        self.assertFalse(self.gate.allows_preliminary("one"))
        self.assertNotIn("one", self.gate._active)

    def test_reader_before_drop_cannot_publish_after_commit_and_read_during_commit_denies(self):
        entered, release = Event(), Event()

        def read(*_args, **_kwargs):
            entered.set()
            self.assertTrue(release.wait(2))
            return True

        self.store.is_active.side_effect = read
        with ThreadPoolExecutor(max_workers=1) as executor:
            pending = executor.submit(self.gate.allows_preliminary, "one")
            self.assertTrue(entered.wait(2))
            with self.gate.mutation("one"):
                self.assertFalse(self.gate.allows_preliminary("one"))
            release.set()
            self.assertFalse(pending.result(timeout=2))
        self.assertNotIn("one", self.gate._active)
        self.store.is_active.side_effect = None
        self.assertTrue(self.gate.allows_preliminary("one"))
        with self.gate.mutation("one"):
            self.assertFalse(self.gate.allows_preliminary("one"))
        self.assertTrue(self.gate.allows_preliminary("one"))
        self.assertEqual(self.store.is_active.call_count, 3)

    def test_failed_settlement_and_disable_drop_positive_result(self):
        self.assertTrue(self.gate.allows_preliminary("one"))
        with self.assertRaises(RuntimeError), self.gate.mutation("one"):
            raise RuntimeError("unknown outcome")
        self.assertNotIn("one", self.gate._active)
        self.gate.disable()
        self.assertFalse(self.gate.allows_preliminary("one"))
        self.store.is_active.assert_called_once()


class JoinedBindingSessionTests(TestCase):
    def joined(self, engine, class_name):
        module = import_module(f"branespace.data_layer.{engine}.agents.composition.session")
        session = object.__new__(getattr(module, class_name))
        session._connection, session.transactions = object(), object()
        session._expected_history = object()
        session.require_coherent_read = Mock()
        session.require_observed_history = Mock(
            return_value=SimpleNamespace(
                history_id="original", identity=SimpleNamespace(history_id="original")
            )
        )
        path = f"branespace.data_layer.{engine}.governance.identity.browser_bindings._verified_binding_by_column"
        with patch(path, return_value=object()) as read:
            self.assertIs(session.read_browser_binding("binding"), read.return_value)
            read.assert_called_once_with(
                session._connection, session.transactions, "binding_id", "binding"
            )
            session.require_coherent_read.assert_called_once_with()
            session.require_observed_history.assert_called_once_with(session._expected_history)
            session.require_observed_history.return_value.history_id = "restored"
            with self.assertRaises(RuntimeError):
                session.read_browser_binding("binding")
            self.assertEqual(read.call_count, 1)

    def test_postgresql_joins_canonical_binding_to_admitted_session(self):
        self.joined("postgresql", "PostgreSQLConversationSession")

    def test_mysql_joins_canonical_binding_to_admitted_session(self):
        self.joined("mysql", "MySQLConversationSession")

    def test_sqlserver_joins_canonical_binding_to_admitted_session(self):
        self.joined("sqlserver", "SQLServerConversationSession")
