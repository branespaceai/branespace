"""Canonical, one-use native-tool check receipts never authorize redispatch."""

import shutil
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from threading import Barrier, Thread
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.sqlite.agents.native_tools import checks
from branespace.data_layer.sqlite.agents.native_tools.checks import (
    NativeToolCheckUnavailable,
    SQLiteNativeToolCheckStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    initialize_database,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest
from branespace.kernel.domain.tools.capabilities.web_search import WEB_SEARCH_CONTRACT_DIGEST


def check_scope(**changes):
    scope = {
        "schema_id": "native_tool.compatibility_scope.v1",
        "provider_id": "example.provider.search",
        "provider_plugin_id": "example.provider",
        "capability_name": "web.search",
        "model_id": "provider/model:current",
        "manifest_digest": "sha256:" + "a" * 64,
        "runtime_artifact_revision": "sha256:" + "b" * 64,
        "contract_id": "web.search.v1",
        "contract_digest": WEB_SEARCH_CONTRACT_DIGEST,
        "connection_id": "conn_" + "c" * 32,
        "connection_revision": 17,
        "connection_binding_digest": "sha256:" + "d" * 64,
        "template_digest": "sha256:" + "e" * 64,
    }
    scope.update(changes)
    scope["route_digest"] = scoped_authority_scope_digest(
        {key: value for key, value in scope.items() if key not in {"model_id", "route_digest"}}
    )
    return scope


class NativeToolCheckStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.baseline = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.baseline.cleanup)
        cls.baseline_path = initialize_database(Path(cls.baseline.name))

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "checks.sqlite3"
        shutil.copyfile(self.baseline_path, self.path)
        self.db = connect_existing_database(self.path)
        self.addCleanup(self.db.close)
        self.store = SQLiteNativeToolCheckStore(self.db)
        self.operation = str(uuid4())
        self.scope = check_scope()

    def _reserve(self):
        admitted, record = self.store.reserve(self.operation, self.scope)
        self.assertTrue(admitted)
        self.assertEqual(record["state"], "outcome_unknown")
        self.assertFalse(self.db.in_transaction)
        return record

    def _settle(self, state="supported"):
        return self.store.settle(self.operation, scoped_authority_scope_digest(self.scope), state)

    def _append(
        self, event_type, record, *, actor="local.node.operator", source="kernel.native_tool_check"
    ):
        return SQLiteEventStore(self.db).append(
            event_type=event_type, actor_id=actor, source=source, payload=record
        )

    def test_consumed_reservation_and_metadata_survive_reopen_without_repeat_dispatch(self):
        self.assertIsNone(self.store.get(self.operation))
        record = self._reserve()
        with closing(connect_existing_database(self.path)) as connection:
            reopened = SQLiteNativeToolCheckStore(connection)
            self.assertEqual(reopened.get(self.operation), record)
            self.assertEqual(reopened.reserve(self.operation, self.scope), (False, record))
            self.assertEqual(reopened.supported_models(self.scope["route_digest"]), frozenset())
        self.assertEqual(
            self.db.execute(
                "SELECT count(*) FROM events WHERE source = 'kernel.native_tool_check'"
            ).fetchone()[0],
            1,
        )
        with self.assertRaises(NativeToolCheckUnavailable):
            self.store.reserve(self.operation, check_scope(model_id="other"))
        detached = self.store.get(self.operation)
        detached["scope"]["model_id"] = "changed"
        self.assertEqual(self.store.get(self.operation), record)

    def test_exact_terminal_idempotency_and_unknown_terminal_never_change(self):
        for state in (
            "supported",
            "not_confirmed",
            "outcome_unknown",
            "unavailable",
            "access_denied",
        ):
            with self.subTest(state=state):
                self.operation = str(uuid4())
                record = self._reserve()
                settled = self._settle(state)
                self.assertEqual(settled, {**record, "state": state})
                self.assertEqual(self._settle(state), settled)
                self.assertEqual(self.store.reserve(self.operation, self.scope), (False, settled))
                with self.assertRaises(NativeToolCheckUnavailable):
                    self._settle("not_confirmed" if state == "supported" else "supported")
        with self.assertRaises(NativeToolCheckUnavailable):
            self.store.settle(self.operation, "sha256:" + "0" * 64, "supported")

    def test_scope_is_closed_exact_and_validated_before_any_write(self):
        invalid = [
            {**self.scope, "prompt": "private user content"},
            check_scope(contract_digest="sha256:" + "0" * 64),
            check_scope(contract_id="image.generate.v2"),
            check_scope(connection_revision=True),
            check_scope(connection_binding_digest=None),
            check_scope(provider_id="invalid id"),
            check_scope(model_id=" padded "),
            {**self.scope, "route_digest": "sha256:" + "0" * 64},
        ]
        before = self.db.total_changes
        for scope in invalid:
            with self.subTest(scope=scope), self.assertRaises(NativeToolCheckUnavailable) as error:
                self.store.reserve(self.operation, scope)
            self.assertNotIn("private", str(error.exception))
        self.assertEqual(self.db.total_changes, before)
        self.scope = check_scope(
            connection_id=None, connection_revision=None, connection_binding_digest=None
        )
        self._reserve()
        self._settle()

    def test_concurrent_duplicate_has_only_one_new_dispatch_reservation(self):
        barrier = Barrier(2)
        results, errors = [], []

        def reserve():
            try:
                with closing(connect_existing_database(self.path)) as connection:
                    barrier.wait(timeout=2)
                    results.append(
                        SQLiteNativeToolCheckStore(connection).reserve(self.operation, self.scope)
                    )
            except BaseException as error:
                errors.append(error)

        workers = [Thread(target=reserve, daemon=True) for _ in range(2)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=3)
            self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(sorted(item[0] for item in results), [False, True])
        self.assertEqual(results[0][1], results[1][1])

    def test_receipt_overflow_fails_closed_without_returning_partial_support(self):
        for model in ("first", "second", "third"):
            self.operation = str(uuid4())
            self.scope = check_scope(model_id=model)
            self._reserve()
            self._settle()
        with (
            patch.object(checks, "_MAX_SUPPORTED_MODELS", 2),
            self.assertRaises(NativeToolCheckUnavailable),
        ):
            self.store.supported_models(self.scope["route_digest"])
