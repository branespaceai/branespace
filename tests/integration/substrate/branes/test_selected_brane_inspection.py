"""Existing local inspection over a selected snapshot; never managed disclosure."""

import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.server.features.substrate_inspection.composition import AppBraneRegistryReader
from branespace.kernel.domain.substrate.status import KernelStatus
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.branes import BraneReadError
from branespace.kernel.ports.substrate.transactions import TransactionRollbackOutcomeUnknownError
from branespace.kernel.services.branes.service import BraneRegistryService
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.managed import create_managed_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.integration.substrate.restore.native import fixture
from tests.support.http.fakes import StaticStatusService
from tests.support.substrate.home import initialized_home


def inspection_app(home, provider=None):
    return create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(KernelStatus(checks=())),
            brane_registry_reader=AppBraneRegistryReader(app_home=home, storage_provider=provider),
        )
    )


class _InspectionCases:
    def seed(self):
        with self.storage.session() as session, session.transaction() as scope:
            registry = BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session.transactions,
            )
            for kind in ("core.message", "core.artifact", "core.memory"):
                registry.create_brane_in_current_transaction(
                    scope=scope, brane_type=kind, actor_id="local.node.operator"
                )

    def client(self, provider=None):
        return TestClient(
            inspection_app(self.home, self.storage if provider is None else provider),
            raise_server_exceptions=False,
        )

    def test_actual_http_bounded_order_matches_canonical_creation_facts(self):
        self.seed()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            before = session.events.list_events()
            ids = tuple(
                fact.payload["brane_id"]
                for fact in before
                if fact.event_type == "kernel.brane.created"
            )
            records = [session.branes.get_brane(identity) for identity in ids]
            expected = sorted(records, key=lambda record: (record.created_at, record.id))[:2]
        result = self.client().get("/api/v1/branes", params={"limit": 2})
        self.assertEqual(result.status_code, 200)
        body = result.json()
        self.assertIsNone(body["database_error"])
        self.assertEqual(body["returned_count"], 2)
        self.assertEqual([row["id"] for row in body["branes"]], [row.id for row in expected])
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.events.list_events(), before)

    def test_query_limits_before_decoding_and_invalid_row_discards_entire_page(self):
        self.seed()
        with self.storage.session() as session, session.transaction():
            session._connection.execute(
                "UPDATE branes SET created_at = "
                + self.placeholder
                + " WHERE brane_type = 'core.message'",
                ("zz-private-sentinel\t",),
            )
        client = self.client()
        valid = client.get("/api/v1/branes", params={"limit": 1}).json()
        self.assertIsNone(valid["database_error"])
        self.assertEqual(valid["returned_count"], 1)
        invalid = client.get("/api/v1/branes", params={"limit": 100})
        self.assertEqual(invalid.status_code, 200)
        self.assertEqual(invalid.json()["database_error"], "brane registry contains invalid data.")
        self.assertEqual(invalid.json()["branes"], [])
        self.assertNotIn("private-sentinel", invalid.text)

    def test_exact_store_identity_refuses_foreign_target(self):
        result = self.client(self.foreign_provider()).get("/api/v1/branes")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["database_error"], "brane registry could not be read.")
        self.assertEqual(result.json()["branes"], [])

    def test_invalid_namespace_projection_denies_before_any_rows_are_disclosed(self):
        # Deliberate privileged corruption, outside the normal scoped writer
        # whose exit validation would reject and roll back this mutation.
        with self.storage.session() as session:
            session._connection.execute(
                "UPDATE branes SET created_at = "
                + self.placeholder
                + " WHERE brane_type = 'kernel.storage.namespace.v1'",
                ("\tprivate-namespace-detail",),
            )
        response = self.client().get("/api/v1/branes")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["database_error"], "brane registry could not be read.")
        self.assertEqual(response.json()["branes"], [])
        self.assertNotIn("private-namespace-detail", response.text)

    def test_native_bound_is_enforced_even_for_non_http_callers(self):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            for limit in (0, 101, True, "2"):
                with self.subTest(limit=limit), self.assertRaises(BraneReadError):
                    session.branes.list_branes(limit=limit)

    def test_snapshot_close_uncertainty_discards_materialized_rows(self):
        self.seed()
        actual = self.storage

        class SnapshotFailure:
            @contextmanager
            def session(self, *, readonly=False):
                with actual.session(readonly=readonly) as session:
                    original = session.read_snapshot

                    @contextmanager
                    def fail_after_read():
                        with original():
                            yield
                        raise TransactionRollbackOutcomeUnknownError("private close detail")

                    session.read_snapshot = fail_after_read
                    yield session

        response = self.client(SnapshotFailure()).get("/api/v1/branes")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["branes"], [])
        self.assertNotIn("private close detail", response.text)


class SQLiteSelectedBraneInspectionTests(_InspectionCases, unittest.TestCase):
    placeholder = "?"

    def setUp(self):
        self.home = initialized_home(self.enterContext(tempfile.TemporaryDirectory()))
        selected = select_core_storage(self.home)
        self.addCleanup(selected.close)
        self.storage = selected.conversation_storage()

    def foreign_provider(self):
        other = self.home.parent / "other"
        initialize_selected_core(other)
        with select_core_storage(other) as selected:
            return replace(self.storage, path=selected.conversation_storage().path)

    def test_absent_selection_does_not_read_unselected_database_or_create_home(self):
        missing = self.home.parent / "missing"
        response = TestClient(inspection_app(missing)).get("/api/v1/branes")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["branes"], [])
        self.assertEqual(response.json()["database_error"], "brane registry could not be read.")
        self.assertFalse(missing.exists())

    def test_existing_unselected_database_is_not_a_fallback(self):
        from branespace.data_layer.sqlite.database.manager import initialize_database

        unselected = self.home.parent / "unselected"
        initialize_database(unselected)
        response = TestClient(inspection_app(unselected)).get("/api/v1/branes")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["database_error"], "brane registry could not be read.")
        self.assertEqual(response.json()["branes"], [])

    def test_falsey_explicit_provider_cannot_fall_back_to_home(self):
        class Unavailable:
            def __bool__(self):
                return False

            def session(self, *, readonly=False):
                raise ConversationStorageError("postgresql://private-credential")

        with patch(
            "branespace.app.runtime.storage.selection.select_core_storage",
            side_effect=AssertionError("unexpected fallback"),
        ):
            response = self.client(Unavailable()).get("/api/v1/branes")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["branes"], [])
        self.assertNotIn("private-credential", response.text)

    def test_unrecognized_native_diagnostic_is_not_disclosed(self):
        class Invalid:
            def session(self, *, readonly=False):
                raise BraneReadError("postgresql://private-credential")

        response = self.client(Invalid()).get("/api/v1/branes")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["database_error"], "brane registry could not be read.")
        self.assertNotIn("private-credential", response.text)

    def test_invalid_http_bound_never_opens_provider(self):
        class MustNotOpen:
            def session(self, *, readonly=False):
                raise AssertionError("unexpected storage query")

        response = self.client(MustNotOpen()).get("/api/v1/branes", params={"limit": 101})
        self.assertEqual(response.status_code, 422)

    def test_managed_service_does_not_mount_broad_brane_inspection(self):
        app = create_managed_asgi_app(
            endpoint=object(),
            public_origin="https://managed.example",
        )
        response = TestClient(app, base_url="https://managed.example").get("/api/v1/branes")
        self.assertEqual(response.status_code, 404)


class PostgreSQLSelectedBraneInspectionTests(_InspectionCases, fixture.PostgreSQLRestoreFixture):
    placeholder = "%s"

    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "not-a-local-core"
        self.storage = self.provider(operator=True)

    def foreign_provider(self):
        return replace(self.storage, expected_store_id=str(uuid4()))

    def test_excessively_nested_namespace_event_has_bounded_failure(self):
        import sys

        from branespace.data_layer.postgresql.substrate import events
        from branespace.kernel.domain.substrate.storage import CORE_STORE_INITIALIZED_EVENT

        materialize = events._event

        def malformed_read(row):
            if row["event_type"] == CORE_STORE_INITIALIZED_EVENT:
                row = dict(row)
                # Substitute the corrupted read; never mutate the immutable ledger.
                depth = sys.getrecursionlimit() + 100
                row["payload_json"] = '{"nested":' + "[" * depth + "0" + "]" * depth + "}"
            return materialize(row)

        with patch.object(events, "_event", side_effect=malformed_read):
            response = self.client().get("/api/v1/branes")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["database_error"], "brane registry could not be read.")
        self.assertEqual(response.json()["branes"], [])

    def tearDown(self):
        self.assertFalse(self.home.exists())
