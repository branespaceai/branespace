"""One canonical meaning for PostgreSQL event bytes and diagnostic inspection."""

import sys
import tempfile
import unittest
from contextlib import contextmanager
from importlib import import_module
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.common.transactions.canonical_commands import event_commands
from branespace.data_layer.postgresql.substrate import events
from branespace.data_layer.sqlite.substrate.events.store import event_from_row
from branespace.kernel.domain.substrate.events import EventValidationError
from branespace.kernel.domain.substrate.storage import CORE_STORE_INITIALIZED_EVENT
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from tests.integration.substrate.events import test_selected_event_inspection as http_fixture
from tests.integration.substrate.restore.native import fixture

PRIVATE_MARKER = "private-canonical-event-value"


def row(payload_json):
    return {
        "sequence": 1,
        "id": str(uuid4()),
        "event_type": "fixture.event.decode",
        "actor_id": "local.node.operator",
        "source": "test.event-decoding",
        "payload_json": payload_json,
        "created_at": "2026-10-06T00:00:00Z",
    }


def unsafe_payloads():
    return (
        '{"value":"' + PRIVATE_MARKER + '","value":"replacement"}',
        '{"nested":{"value":1,"value":2}}',
        '{"number":' + "9" * 5000 + "}",
        '{"number":1e400}',
        '{"nested":' + "[" * 129 + "0" + "]" * 129 + "}",
    )


class EventMaterializerParityTests(unittest.TestCase):
    @staticmethod
    def readers():
        return (
            event_from_row,
            *(
                import_module(f"branespace.data_layer.{dialect}.substrate.events")._event
                for dialect in ("postgresql", "mysql", "oracle", "sqlserver")
            ),
        )

    @contextmanager
    def decoding_phase(self):
        owner = event_commands.begin_stored_event_decoding()
        try:
            yield owner
        finally:
            owner.close()

    @contextmanager
    def decoder_calls(self):
        """Observe the real program without replacing its eligibility pins."""
        decode = event_commands._decode_stored_event.__code__
        classify = event_commands.is_secret_key.__code__
        previous, calls = sys.getprofile(), {"decode": [], "classify": []}

        def observe(frame, event, argument):
            if event == "call":
                if frame.f_code is decode:
                    calls["decode"].append(True)
                elif frame.f_code is classify:
                    calls["classify"].append(frame.f_locals["key"])
            if previous is not None:
                previous(frame, event, argument)

        sys.setprofile(observe)
        try:
            yield calls
        finally:
            sys.setprofile(previous)

    def test_all_adapters_share_one_parse_and_secret_scan_of_each_exact_phase_row(self):
        record = row('{"nested":[{"label":"valid"}],"label":"valid"}')
        with self.decoding_phase() as owner, self.decoder_calls() as calls:
            for read in self.readers():
                self.assertEqual(read(record), event_from_row(record))
            self.assertEqual(len(calls["decode"]), 1)
            self.assertEqual(calls["classify"], ["nested", "label"])
            self.assertTrue(owner._rows._entries)
        self.assertFalse(owner._rows._entries)
        self.assertFalse(owner._keys)
        self.assertIsNone(event_commands._event_decoding.get())

    def test_substituted_decoder_is_dispatched_for_every_exact_row(self):
        record = row('{"value":"ordinary"}')
        original, calls = event_commands._decode_stored_event, []

        def substitute(columns, classify):
            calls.append(True)
            event = original(columns, classify)
            object.__setattr__(event, "source", "substitute-" + str(len(calls)))
            return event

        with self.decoding_phase() as owner:
            self.assertEqual(event_from_row(record).source, record["source"])
            with patch.object(event_commands, "_decode_stored_event", substitute):
                self.assertEqual(event_from_row(record).source, "substitute-1")
                self.assertEqual(event_from_row(record).source, "substitute-2")
            self.assertFalse(owner._rows._entries)
            self.assertEqual(event_from_row(record).source, record["source"])

    def test_changed_secret_classifier_does_not_reuse_an_earlier_valid_row(self):
        record = row('{"value":"ordinary"}')
        with self.decoding_phase() as owner:
            event_from_row(record)
            with (
                patch.object(event_commands, "is_secret_key", return_value=True),
                self.assertRaises(EventValidationError),
            ):
                event_from_row(record)
            self.assertFalse(owner._rows._entries)

    def test_every_consumed_column_is_part_of_the_exact_row_key(self):
        record = row('{"nested":["original"]}')
        changed = dict(
            sequence=2,
            id="other-id",
            event_type="other.type",
            actor_id="other-actor",
            source="other-source",
            payload_json='{"nested":["replacement"]}',
            created_at="2026-11-15T00:00:00Z",
        )
        with self.decoding_phase():
            original = event_from_row(record)
            for name, value in changed.items():
                with self.subTest(column=name):
                    fresh = event_from_row(record | {name: value})
                    self.assertNotEqual(fresh, original)
            # A bool and an int must not alias through Python's ordinary equality.
            with self.assertRaises(EventValidationError):
                event_from_row(record | {"sequence": True})
            with self.assertRaises(EventValidationError):
                event_from_row(record | {"payload_json": '{"access_token":"fixture-raw-value"}'})

    def test_returned_frozen_array_backing_cannot_poison_another_read(self):
        record = row('{"nested":["original"]}')
        with self.decoding_phase():
            first = event_from_row(record)
            first.payload["nested"]._values = ("tampered",)
            self.assertEqual(event_from_row(record).payload["nested"], ["original"])
        with self.decoding_phase():
            self.assertEqual(event_from_row(record).payload["nested"], ["original"])

    def test_malformed_rows_and_raw_secrets_are_rejected_on_every_adapter_read(self):
        for read in self.readers():
            for payload in (
                *unsafe_payloads(),
                '{"client_secret":"fixture-raw-value"}',
                '{"url":"https://example.invalid/?token=fixture-raw-value"}',
            ):
                with (
                    self.subTest(reader=read.__module__, payload=payload[:16]),
                    self.decoding_phase(),
                    self.assertRaises(EventValidationError),
                ):
                    read(row(payload))

    def test_phase_key_classification_is_bounded(self):
        with self.decoding_phase() as owner:
            for index in range(3000):
                key = f"fixture_field_{index}"
                self.assertEqual(owner.classify_key(key), event_commands.is_secret_key(key))
            self.assertLessEqual(len(owner._keys), 1024)
            self.assertLessEqual(owner._key_characters, 16_384)

    def test_rejected_payloads_have_one_canonical_and_diagnostic_meaning(self):
        impossible_native_payloads = (
            "[]",
            "null",
            '{"number":NaN}',
            '{"number":Infinity}',
            '{"value":"' + PRIVATE_MARKER + '" invalid}',
            '{"nested":'
            + "[" * (sys.getrecursionlimit() + 100)
            + "0"
            + "]" * (sys.getrecursionlimit() + 100)
            + "}",
        )
        for payload in (*unsafe_payloads(), *impossible_native_payloads):
            with self.subTest(shape=payload[:12]):
                record = row(payload)
                with self.assertRaises(EventValidationError) as postgres_error:
                    events._event(record)
                with self.assertRaises(EventValidationError) as sqlite_error:
                    event_from_row(record)
                self.assertEqual(str(postgres_error.exception), str(sqlite_error.exception))
                diagnostic = events._event_read_result(record)
                self.assertIsNone(diagnostic.event)
                self.assertEqual(diagnostic.error, str(postgres_error.exception))
                self.assertNotIn(PRIVATE_MARKER, repr(diagnostic))

    def test_parser_exception_does_not_retain_private_payload_in_exception_chain(self):
        with self.assertRaises(EventValidationError) as captured:
            events._event(row('{"private":"' + PRIVATE_MARKER + '" invalid}'))
        error = captured.exception
        self.assertEqual(str(error), "payload must decode from valid JSON.")
        self.assertIsNone(error.__cause__)
        self.assertIsNone(error.__context__)
        self.assertNotIn(PRIVATE_MARKER, repr(vars(error)))

    def test_valid_payload_uses_identical_frozen_value_in_both_adapters(self):
        record = row('{"nested":[{"value":1},true,null],"label":"valid"}')
        actual = events._event(record)
        self.assertEqual(actual, event_from_row(record))
        self.assertEqual(events._event_read_result(record).event, actual)


class PostgreSQLCanonicalEventTests(fixture.PostgreSQLRestoreFixture):
    def append_corrupt_fixture(self, payload):
        """Append test-owned bytes natively; never update an immutable event."""
        event_id = str(uuid4())
        event_type = "fixture.corrupt." + event_id
        with self.provider(operator=True).session() as session, session.transaction():
            inserted = session._connection.execute(
                "INSERT INTO events (id,event_type,actor_id,source,payload_json) "
                "VALUES (%s,%s,%s,%s,%s) RETURNING sequence",
                (event_id, event_type, "local.node.operator", "test.event-decoding", payload),
            ).fetchone()
        return event_id, event_type, inserted["sequence"]

    def test_actual_canonical_native_reads_reject_ambiguous_or_unrepresentable_payloads(self):
        for payload in unsafe_payloads():
            event_id, event_type, sequence = self.append_corrupt_fixture(payload)
            with (
                self.subTest(event_type=event_type),
                self.provider().session(readonly=True) as session,
                session.read_snapshot(),
            ):
                with self.assertRaises(EventValidationError):
                    session.events.get_event(event_id)
                with self.assertRaises(EventValidationError):
                    session.events.list_events_by_type(event_types=(event_type,))
                result = session.events.read_results_after(after_sequence=sequence - 1, limit=1)
                self.assertEqual(len(result), 1)
                self.assertIsNone(result[0].event)
                self.assertEqual(result[0].error, "payload must decode from valid JSON.")
                self.assertNotIn(PRIVATE_MARKER, repr(result))
        with (
            self.provider().session(readonly=True) as session,
            session.read_snapshot(),
            self.assertRaises(EventValidationError),
        ):
            session.events.list_events()

    def test_native_constraints_reject_nonobject_and_non_json_numbers(self):
        from psycopg import Error

        with self.provider().session(readonly=True) as session, session.read_snapshot():
            before = session.events.list_events()
        with self.provider(operator=True).session() as session, session.transaction():
            for payload in ("[]", "null", '{"number":NaN}', '{"number":Infinity}'):
                with (
                    self.subTest(payload=payload),
                    self.assertRaises(Error) as captured,
                    session._connection.transaction(),
                ):
                    session._connection.execute(
                        "INSERT INTO events (id,event_type,actor_id,source,payload_json) "
                        "VALUES (%s,%s,%s,%s,%s)",
                        (
                            str(uuid4()),
                            "fixture.rejected",
                            None,
                            "test.event-decoding",
                            payload,
                        ),
                    )
                self.assertIn(captured.exception.sqlstate, ("22P02", "23514"))
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.events.list_events(), before)

    def test_normal_append_read_and_diagnostic_read_agree_across_restart(self):
        with self.provider(operator=True).session() as session, session.transaction():
            appended = session.events.append(
                event_type="fixture.event.normal",
                actor_id="local.node.operator",
                source="test.event-decoding",
                payload={"nested": [1, {"ok": True}], "empty": None},
            )
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.events.get_event(appended.id), appended)
            self.assertEqual(
                session.events.list_events_by_type(event_types=(appended.event_type,)), (appended,)
            )
            result = session.events.read_results_after(
                after_sequence=appended.sequence - 1, limit=1
            )
            self.assertEqual(result[0].event, appended)
            self.assertIsNone(result[0].error)

    def test_duplicate_key_namespace_proof_is_refused_by_real_selected_owner(self):
        materialize = events._event
        inspected = []

        def ambiguous_initialization(record):
            if record["event_type"] == CORE_STORE_INITIALIZED_EVENT:
                record = dict(record)
                # The last key still names the correct store; old last-key-wins
                # decoding would silently authorize these ambiguous bytes.
                record["payload_json"] = (
                    '{"store_id":"' + PRIVATE_MARKER + '",' + record["payload_json"][1:]
                )
                inspected.append(True)
            return materialize(record)

        absent = Path(self.enterContext(tempfile.TemporaryDirectory())) / "absent"
        with patch.object(events, "_event", side_effect=ambiguous_initialization):
            with (
                self.assertRaises(ConversationStorageError) as captured,
                self.provider().session(readonly=True),
            ):
                self.fail("ambiguous canonical identity was admitted")
            with http_fixture.event_client(absent, self.provider()) as client:
                response = client.get("/api/v1/events", headers=http_fixture.AUTHORIZATION)
        self.assertTrue(inspected)
        self.assertNotIn(PRIVATE_MARKER, str(captured.exception))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["database_error"], "event ledger could not be read.")
        self.assertEqual(response.json()["events"], [])
        self.assertNotIn(PRIVATE_MARKER, response.text)
        self.assertFalse(absent.exists())
