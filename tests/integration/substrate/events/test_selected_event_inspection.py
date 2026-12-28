"""Bounded personal event inspection over real selected native sessions."""

import os
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import (
    initialize_selected_core,
    select_core_storage,
)
from branespace.app.server.features.substrate_inspection.composition import AppEventLedgerReader
from branespace.app.services.governance.local_access.http_command_authority.service import (
    LocalHttpCommandAuthorityVerifier,
)
from branespace.app.services.substrate_inspection.events.queries import list_events
from branespace.bootstrap.storage.files import CURRENT_FILENAME
from branespace.data_layer.sqlite.database.manager import initialize_database
from branespace.kernel.domain.substrate.status import KernelStatus
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.substrate_inspection.routes import events_router
from tests.integration.substrate.restore.native import fixture
from tests.support.http.fakes import StaticStatusService

AUTHORIZATION = {"Authorization": "Bearer event-inspection-test"}
QUERY_MODULE = "branespace.app.services.substrate_inspection.events.queries"
PRIVATE_MARKER = "private-event-inspection-marker"
INVALID_BOUNDS = (
    ("after_sequence", True),
    ("after_sequence", False),
    ("after_sequence", -1),
    ("after_sequence", 2**63),
    ("after_sequence", "0"),
    ("limit", True),
    ("limit", 0),
    ("limit", 101),
    ("limit", "1"),
)


def event_client(home, storage):
    app = FastAPI()
    app.state.services = HttpServices(
        status_service=StaticStatusService(KernelStatus(checks=())),
        local_http_command_authority_verifier=LocalHttpCommandAuthorityVerifier(
            expected_token="event-inspection-test", authority_scope="local-inspection"
        ),
        event_ledger_reader=AppEventLedgerReader(app_home=home, storage_provider=storage),
    )
    app.include_router(events_router)
    return TestClient(app)


class _ObservedProvider:
    def __init__(
        self, delegate, *, close_failure=False, snapshot_failure=False, attempted_write=None
    ):
        self.delegate = delegate
        self.close_failure = close_failure
        self.snapshot_failure = snapshot_failure
        self.attempted_write = attempted_write
        self.readonly_arguments = []
        self.read_count = 0

    def __bool__(self):
        return False

    @contextmanager
    def session(self, *, readonly=False):
        self.readonly_arguments.append(readonly)
        with self.delegate.session(readonly=readonly) as session:
            original_snapshot = session.read_snapshot
            original_read = session.events.read_results_after

            def read(**keywords):
                self.read_count += 1
                if self.attempted_write is not None:
                    self.attempted_write(session)
                return original_read(**keywords)

            @contextmanager
            def snapshot():
                with original_snapshot():
                    yield
                    if self.snapshot_failure:
                        # The real native snapshot owner must reject a participant
                        # exchanged after the query, before disclosing its results.
                        session.events._connection = object()

            with (
                patch.object(session, "read_snapshot", snapshot),
                patch.object(session.events, "read_results_after", read),
            ):
                yield session
        if self.close_failure:
            raise ConversationStorageError(PRIVATE_MARKER)


class _EventInspectionCases:
    def append(self, value):
        with self.writer.session() as session, session.transaction():
            return session.events.append(
                event_type="fixture.event.inspection",
                actor_id="local.node.operator",
                source="test.event-inspection",
                payload={"value": value},
            )

    def append_invalid(self, *payloads):
        invalid = []
        with self.writer.session() as session, session.transaction():
            for payload in payloads:
                identity = str(uuid4())
                session._connection.execute(
                    "INSERT INTO events (id, event_type, actor_id, source, payload_json) "
                    f"VALUES ({', '.join([self.placeholder] * 5)})",
                    (
                        identity,
                        "fixture.event.invalid",
                        "local.node.operator",
                        "test.event-inspection",
                        payload,
                    ),
                )
                row = session._connection.execute(
                    f"SELECT sequence FROM events WHERE id = {self.placeholder}", (identity,)
                ).fetchone()
                invalid.append((identity, row["sequence"]))
            # Admission validates the ledger head. Exercise malformed historical rows.
            later = session.events.append(
                event_type="fixture.event.inspection",
                actor_id="local.node.operator",
                source="test.event-inspection",
                payload={"value": "later"},
            )
        return invalid, later

    def inspect(self, *, storage=None, **keywords):
        return list_events(
            home=self.absent_home,
            storage_provider=self.storage if storage is None else storage,
            **keywords,
        )

    def assert_unavailable(self, result):
        self.assertEqual(result.database_error, "event ledger could not be read.")
        self.assertLessEqual(len(result.database_error), 200)
        self.assertNotIn(PRIVATE_MARKER, result.database_error)
        self.assertEqual(result.events, ())
        self.assertEqual(result.invalid_events, ())
        self.assertEqual(result.returned_count, 0)
        self.assertEqual(result.invalid_event_count, 0)

    def test_http_page_counts_invalid_row_without_filling_from_later_rows(self):
        first = self.append({"nested": ["first"]})
        ((invalid_id, invalid_sequence),), later = self.append_invalid(
            '{"token":"' + PRIVATE_MARKER + '"}'
        )
        with event_client(self.absent_home, self.storage) as client:
            response = client.get(
                "/api/v1/events",
                params={"after_sequence": first.sequence - 1, "limit": 2},
                headers=AUTHORIZATION,
            )
            following = client.get(
                "/api/v1/events",
                params={"after_sequence": invalid_sequence, "limit": 1},
                headers=AUTHORIZATION,
            )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        body = response.json()
        self.assertIsNone(body["database_error"])
        self.assertEqual(body["returned_count"], 1)
        self.assertEqual(body["invalid_event_count"], 1)
        self.assertEqual([item["id"] for item in body["events"]], [first.id])
        self.assertEqual(body["events"][0]["payload"], {"value": {"nested": ["first"]}})
        self.assertEqual(body["invalid_events"][0]["event_id"], invalid_id)
        self.assertEqual(body["invalid_events"][0]["sequence"], invalid_sequence)
        self.assertLessEqual(len(body["invalid_events"][0]["error"]), 200)
        self.assertNotIn(PRIVATE_MARKER, response.text)
        self.assertNotIn("payload", body["invalid_events"][0])
        self.assertEqual(following.status_code, 200, following.text)
        self.assertEqual([item["id"] for item in following.json()["events"]], [later.id])
        self.assertFalse(self.absent_home.exists())

    def test_decoder_failures_preserve_row_metadata_without_payload_values(self):
        first = self.append("before invalid payloads")
        ((huge_id, _), (duplicate_id, _)), _ = self.append_invalid(
            '{"number":' + "9" * 5000 + "}",
            '{"value":"' + PRIVATE_MARKER + '","value":"replacement"}',
        )
        result = self.inspect(after_sequence=first.sequence, limit=2)
        self.assertIsNone(result.database_error)
        self.assertEqual(result.events, ())
        self.assertEqual(result.invalid_event_count, 2)
        self.assertEqual(
            tuple(item.event_id for item in result.invalid_events), (huge_id, duplicate_id)
        )
        for item in result.invalid_events:
            self.assertEqual(item.error, "payload must decode from valid JSON.")
            self.assertNotIn(PRIVATE_MARKER, repr(item))
            self.assertNotIn("99999999999999999999", repr(item))

    def test_explicit_native_provider_needs_no_home_and_reads_without_mutation(self):
        event = self.append("selected provider")
        observed = _ObservedProvider(self.storage)
        with patch(
            "branespace.app.runtime.storage.selection.select_core_storage",
            side_effect=AssertionError("fallback"),
        ):
            result = self.inspect(storage=observed, after_sequence=event.sequence - 1)
        self.assertIsNone(result.database_error)
        self.assertEqual(tuple(item.id for item in result.events), (event.id,))
        self.assertEqual(result.limit, 50)
        self.assertEqual(observed.readonly_arguments, [True])
        self.assertEqual(observed.read_count, 1)
        self.assertFalse(self.absent_home.exists())
        empty = self.inspect(after_sequence=event.sequence, limit=100)
        self.assertEqual(empty.events, ())
        self.assertEqual(empty.invalid_events, ())

    def test_maximum_cursor_is_an_empty_valid_page(self):
        result = self.inspect(after_sequence=2**63 - 1, limit=100)
        self.assertIsNone(result.database_error)
        self.assertEqual(result.events, ())
        self.assertEqual(result.invalid_events, ())

    def test_application_rejects_invalid_bounds_before_opening_storage(self):
        unopened = Mock()
        unopened.session.side_effect = AssertionError("storage must remain unopened")
        for field, value in INVALID_BOUNDS:
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                self.inspect(storage=unopened, **{field: value})
        unopened.session.assert_not_called()

    def test_native_reader_rejects_invalid_bounds(self):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            for field, value in INVALID_BOUNDS:
                parameters = {"after_sequence": 0, "limit": 50, field: value}
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    session.events.read_results_after(**parameters)

    def test_http_authority_and_query_validation_precede_opening_storage(self):
        unopened = Mock()
        unopened.session.side_effect = AssertionError("storage must remain unopened")
        with event_client(self.absent_home, unopened) as client:
            for headers in (
                {},
                {"Authorization": "Bearer wrong"},
                [("Authorization", AUTHORIZATION["Authorization"])] * 2,
            ):
                response = client.get(
                    "/api/v1/events?after_sequence=private-query&limit=0", headers=headers
                )
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertNotIn("private-query", response.text)
            for query in (
                "after_sequence=-1",
                "after_sequence=9223372036854775808",
                "after_sequence=true",
                "after_sequence=0&after_sequence=1",
                "limit=0",
                "limit=101",
                "limit=1&limit=2",
            ):
                response = client.get("/api/v1/events?" + query, headers=AUTHORIZATION)
                self.assertEqual(response.status_code, 422)
                self.assertEqual(response.headers["cache-control"], "no-store")
        unopened.session.assert_not_called()
        self.assertFalse(self.absent_home.exists())

    def test_refused_session_close_discards_successfully_read_rows(self):
        self.append(PRIVATE_MARKER)
        observed = _ObservedProvider(self.storage, close_failure=True)
        result = self.inspect(storage=observed)
        self.assertEqual(observed.read_count, 1)
        self.assert_unavailable(result)

    def test_refused_snapshot_close_discards_successfully_read_rows(self):
        self.append(PRIVATE_MARKER)
        observed = _ObservedProvider(self.storage, snapshot_failure=True)
        result = self.inspect(storage=observed)
        self.assertEqual(observed.read_count, 1)
        self.assert_unavailable(result)

    def test_malformed_namespace_denies_before_disclosing_any_ledger_rows(self):
        self.append("must remain undisclosed")
        # Deliberately corrupt this owned fixture outside the normal scoped
        # writer, whose canonical exit checks would reject the mutation.
        with self.writer.session() as session:
            session._connection.execute(
                "UPDATE branes SET created_at = "
                + self.placeholder
                + " WHERE brane_type = 'kernel.storage.namespace.v1'",
                ("\t" + PRIVATE_MARKER,),
            )
        with event_client(self.absent_home, self.storage) as client:
            response = client.get("/api/v1/events", headers=AUTHORIZATION)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["database_error"], "event ledger could not be read.")
        self.assertEqual(response.json()["events"], [])
        self.assertEqual(response.json()["invalid_events"], [])
        self.assertNotIn(PRIVATE_MARKER, response.text)

    def test_native_readonly_inspection_cannot_append_an_event(self):
        last = self.append("last admitted event")

        def attempt_write(session):
            session._connection.execute(
                "INSERT INTO events (id, event_type, actor_id, source, payload_json) "
                f"VALUES ({', '.join([self.placeholder] * 5)})",
                (
                    str(uuid4()),
                    "fixture.event.forbidden-write",
                    "local.node.operator",
                    "test.event-inspection",
                    '{"value":"' + PRIVATE_MARKER + '"}',
                ),
            )

        observed = _ObservedProvider(self.storage, attempted_write=attempt_write)
        self.assert_unavailable(self.inspect(storage=observed))
        self.assertEqual(observed.readonly_arguments, [True])
        self.assertEqual(observed.read_count, 1)
        subsequent = self.inspect(after_sequence=last.sequence)
        self.assertIsNone(subsequent.database_error)
        self.assertEqual(subsequent.events, ())
        self.assertEqual(subsequent.invalid_events, ())


class SQLiteSelectedEventInspectionTests(_EventInspectionCases, unittest.TestCase):
    placeholder = "?"

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = self.root / "personal"
        self.absent_home = self.root / "absent"
        initialize_selected_core(self.home)
        selected = select_core_storage(self.home)
        self.addCleanup(selected.close)
        self.storage = selected.conversation_storage()
        self.writer = self.storage

    def test_foreign_store_pin_fails_without_disclosing_rows(self):
        other = self.root / "foreign"
        initialize_selected_core(other)
        selected = select_core_storage(other)
        self.addCleanup(selected.close)
        foreign = selected.conversation_storage()
        wrong = replace(self.storage, path=foreign.path)
        self.assert_unavailable(self.inspect(storage=wrong))

    def test_missing_selection_does_not_initialize_or_fall_back(self):
        result = list_events(home=self.absent_home)
        self.assert_unavailable(result)
        self.assertFalse(self.absent_home.exists())

    def test_unselected_sqlite_file_does_not_become_an_implicit_selection(self):
        unselected = self.root / "unselected"
        initialize_database(unselected)
        result = list_events(home=unselected)
        self.assert_unavailable(result)
        self.assertFalse((unselected / "config/core-storage.json").exists())

    def test_staged_only_selection_remains_unavailable_without_publishing(self):
        current = self.home / "config" / CURRENT_FILENAME
        current.unlink()
        self.assert_unavailable(list_events(home=self.home))
        self.assertFalse(current.exists())

    def test_replaced_database_cannot_redirect_retained_or_default_reader(self):
        other = self.root / "replacement"
        initialize_selected_core(other)
        selected = select_core_storage(other)
        self.addCleanup(selected.close)
        foreign = selected.conversation_storage()
        os.replace(foreign.path, self.storage.path)
        self.assert_unavailable(self.inspect(storage=self.storage))
        self.assert_unavailable(list_events(home=self.home))


class PostgreSQLSelectedEventInspectionTests(
    _EventInspectionCases, fixture.PostgreSQLRestoreFixture
):
    placeholder = "%s"

    def setUp(self):
        super().setUp()
        self.absent_home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "absent"
        self.storage = self.provider()
        self.writer = self.provider(operator=True)

    def test_non_object_read_substitution_preserves_native_diagnostic(self):
        # PostgreSQL's table constraint forbids this row; the materializer must
        # nevertheless distinguish valid JSON from its invalid event shape.
        from branespace.data_layer.postgresql.substrate.events import _event_read_result
        from branespace.data_layer.sqlite.substrate.events.store import _event_read_result_from_row

        record = {
            "sequence": 1,
            "id": str(uuid4()),
            "event_type": "fixture.invalid",
            "actor_id": None,
            "source": "test",
            "created_at": "2026-10-06T00:00:00Z",
            "payload_json": "[]",
        }
        actual = _event_read_result(record)
        self.assertEqual(actual, _event_read_result_from_row(record))
        self.assertEqual(actual.error, "payload must decode to a JSON object.")
        self.assertIsNone(actual.event)

    def test_foreign_store_pin_fails_without_disclosing_rows(self):
        wrong = replace(self.storage, expected_store_id=str(uuid4()))
        self.assert_unavailable(self.inspect(storage=wrong))
