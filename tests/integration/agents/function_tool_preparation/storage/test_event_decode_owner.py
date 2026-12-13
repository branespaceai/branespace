"""Fresh event rows retain only pure decoding within one explicit prompt."""

import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.tools.preparation.observations import PreparationObservations
from branespace.data_layer.common.transactions.canonical_commands import event_commands
from branespace.data_layer.common.transactions.connections.leased_handles import LeaseConnection
from tests.integration.substrate.events import test_postgresql_event_decoding as event_fixture
from tests.support.agents.performance.budgets import statement_executions
from tests.support.agents.performance.timer import StageTimer
from tests.support.substrate.home import initialized_home, sqlite_storage_provider


class PromptEventMaterializerParityTests(unittest.TestCase):
    readers = staticmethod(event_fixture.EventMaterializerParityTests.readers)
    decoder_calls = event_fixture.EventMaterializerParityTests.decoder_calls

    @contextmanager
    def decoding_phase(self):
        owner = event_commands.StoredEventDecodeMemo()
        try:
            with event_commands.bind_stored_event_decoding(owner):
                yield owner
        finally:
            owner.close()

    def read_in_phase(self, record, memo=None):
        phase = event_commands.begin_stored_event_decoding()
        try:
            if memo is None:
                return event_commands.read_stored_event(record)
            with event_commands.bind_stored_event_decoding(memo):
                return event_commands.read_stored_event(record)
        finally:
            phase.close()

    def test_prompt_reuses_exact_row_across_phases_but_standalone_does_not(self):
        record = event_fixture.row('{"nested":["original"]}')
        memo = event_commands.StoredEventDecodeMemo()
        self.addCleanup(memo.close)
        with self.decoder_calls() as calls:
            first = self.read_in_phase(record, memo)
            first.payload["nested"]._values = ("tampered",)
            object.__setattr__(first, "source", "tampered")
            self.assertEqual(self.read_in_phase(record, memo).source, record["source"])
            self.assertEqual(self.read_in_phase(record, memo).payload["nested"], ["original"])
            self.assertEqual(len(calls["decode"]), 1)
            self.read_in_phase(record)
            self.read_in_phase(record)
            self.assertEqual(len(calls["decode"]), 3)
        self.assertTrue(memo._rows._entries)
        self.assertIsNone(event_commands._event_decoding.get())

    def test_nested_native_phase_borrows_but_cannot_close_prompt_decoder(self):
        record = event_fixture.row('{"nested":["original"]}')
        changes = object()
        session = SimpleNamespace(transactions=SimpleNamespace(_local_changes=changes))
        with (
            self.decoding_phase() as memo,
            self.decoder_calls() as calls,
            event_commands.bind_stored_event_decoding(memo, changes=changes),
        ):
            for read in self.readers():
                phase = event_commands.begin_stored_event_decoding(session)
                try:
                    self.assertIs(event_commands._event_decoding.get(), memo)
                    self.assertEqual(read(record).payload["nested"], ["original"])
                finally:
                    phase.close()
                self.assertFalse(memo._closed)
            self.assertEqual(len(calls["decode"]), 1)
        self.assertTrue(memo._closed)
        self.assertFalse(memo._rows._entries)
        self.assertIsNone(event_commands._event_decoding.get())

    def test_another_or_unsupported_native_owner_cannot_borrow_prompt_decoder(self):
        record = event_fixture.row('{"value":"original"}')
        changes = object()
        with (
            self.decoding_phase() as memo,
            event_commands.bind_stored_event_decoding(memo, changes=changes),
        ):
            event_commands.read_stored_event(record)
            for other in (None, object()):
                with self.subTest(changes=other):
                    session = SimpleNamespace(transactions=SimpleNamespace(_local_changes=other))
                    phase = event_commands.begin_stored_event_decoding(session)
                    try:
                        self.assertIsNot(event_commands._event_decoding.get(), memo)
                        event_commands.read_stored_event(record)
                        self.assertTrue(phase._rows._entries)
                    finally:
                        phase.close()
                    self.assertFalse(phase._rows._entries)
                    self.assertIs(event_commands._event_decoding.get(), memo)
            self.assertTrue(memo._rows._entries)

    def test_supplied_session_must_share_the_decoder_invalidation_owner(self):
        record = event_fixture.row('{"value":"original"}')
        changes = object()
        # A selected lease owns invalidation even if a manager exposes another
        # marker. Matching that manager alone cannot borrow the prompt decoder.
        session = SimpleNamespace(
            transactions=SimpleNamespace(_local_changes=changes),
            _connection=SimpleNamespace(
                _lease=SimpleNamespace(_owner=SimpleNamespace(changes=object()))
            ),
        )
        with (
            self.decoding_phase() as memo,
            event_commands.bind_stored_event_decoding(memo, changes=changes, session=session),
        ):
            self.assertIsNone(event_commands._event_decoding.get())
            event_commands.read_stored_event(record)
            self.assertFalse(memo._rows._entries)

    def test_unsupported_binding_suspends_an_enclosing_prompt_loan(self):
        record = event_fixture.row('{"value":"original"}')
        with self.decoding_phase() as memo:
            with event_commands.bind_stored_event_decoding(None):
                self.assertIsNone(event_commands._event_decoding.get())
                event_commands.read_stored_event(record)
            self.assertIs(event_commands._event_decoding.get(), memo)
            self.assertFalse(memo._rows._entries)

    def test_nested_standalone_phase_keeps_its_own_decoder(self):
        record = event_fixture.row('{"value":"original"}')
        outer = event_commands.begin_stored_event_decoding()
        try:
            event_commands.read_stored_event(record)
            inner = event_commands.begin_stored_event_decoding()
            try:
                self.assertIsNot(inner, outer)
                self.assertIs(event_commands._event_decoding.get(), inner)
                event_commands.read_stored_event(record)
            finally:
                inner.close()
            self.assertFalse(inner._rows._entries)
            self.assertTrue(outer._rows._entries)
            self.assertIs(event_commands._event_decoding.get(), outer)
        finally:
            outer.close()

    def test_discard_during_decode_cannot_repopulate_prompt_memo(self):
        record = event_fixture.row('{"value":"original"}')
        for close in (False, True):
            with self.subTest(close=close):
                memo = event_commands.StoredEventDecodeMemo()
                self.addCleanup(memo.close)
                original = event_commands._decode_stored_event

                def decode(columns, classify, *, memo=memo, close=close, original=original):
                    value = original(columns, classify)
                    (memo.close if close else memo.clear)()
                    return value

                with patch.object(event_commands, "_decode_stored_event", decode):
                    self.read_in_phase(record, memo)
                self.assertFalse(memo._rows._entries)
                self.assertFalse(memo._keys)

    def test_invalid_type_in_each_fresh_column_cannot_alias_valid_cached_row(self):
        record = event_fixture.row('{"value":"original"}')
        invalid = dict(
            sequence=True,
            id=1,
            event_type=2,
            actor_id=False,
            source=[],
            payload_json={},
            created_at=False,
        )
        with self.decoding_phase():
            event_commands.read_stored_event(record)
            for name, value in invalid.items():
                with (
                    self.subTest(column=name),
                    self.assertRaises(event_fixture.EventValidationError),
                ):
                    event_commands.read_stored_event(record | {name: value})

    def test_same_json_with_different_native_type_gets_an_independent_decode(self):
        record = event_fixture.row('{"value":"original"}')
        with self.decoding_phase(), self.decoder_calls() as calls:
            text = event_commands.read_stored_event(record)
            binary = event_commands.read_stored_event(
                record | {"payload_json": record["payload_json"].encode()}
            )
            self.assertEqual(text, binary)
            self.assertEqual(len(calls["decode"]), 2)


class SQLitePromptEventDecodingTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = initialized_home(root)
        selected = select_core_storage(self.home)
        self.addCleanup(selected.close)
        self.provider = selected.conversation_storage()
        with self.provider.session() as session, session.transaction():
            self.event = session.events.append(
                event_type="fixture.event.decode",
                actor_id="local.node.operator",
                source="test.prompt-decoding",
                payload={"nested": ["original"]},
            )
            self.head = session.events.append(
                event_type="fixture.other.head",
                actor_id="local.node.operator",
                source="test.prompt-decoding",
                payload={},
            )
            self.history = session.history.current()
        self.observed = self.enterContext(
            PreparationObservations(
                provider=self.provider, history=self.history, require_local=lambda: None
            )
        )
        self.storage = RunStorage(self.provider, self.history)
        self.addCleanup(self.storage.close)
        self.enterContext(self.storage.observe_prompt(self.observed))

    @contextmanager
    def decoded_rows(self):
        code, calls, previous = event_commands._decode_stored_event.__code__, [], sys.getprofile()
        self.decoded_heads = []

        def observe(frame, event, _):
            if event == "call" and frame.f_code is code:
                if frame.f_locals["columns"][1] == self.event.id:
                    calls.append(True)
                elif frame.f_locals["columns"][1] == self.head.id:
                    self.decoded_heads.append(True)

        sys.setprofile(observe)
        try:
            yield calls
        finally:
            sys.setprofile(previous)

    def read(self):
        with self.storage.read("fixture_event_read") as phase:
            return phase.session.events.list_events_by_type(
                event_types=(self.event.event_type,), limit=1
            )[0]

    def test_real_reads_across_three_owned_phases_fetch_three_times_decode_once(self):
        timer = StageTimer(capture_statement_callsites=True)
        timer.watch(LeaseConnection._invoke_native, kind="statement", label="native_statement")
        with self.decoded_rows() as decodes, timer:
            for _ in range(3):
                self.assertEqual(self.read(), self.event)
        self.assertEqual(len(decodes), 1)
        # The exact-row decoder is lent before admission; its three fresh head
        # acquisitions share pure decoding, not admission or authority.
        self.assertEqual(len(self.decoded_heads), 1)
        self.assertEqual(
            statement_executions(
                timer.snapshot(),
                source_sites=(
                    "branespace.data_layer.sqlite.substrate.events.store:list_events_by_type",
                ),
            ),
            3,
        )

    def test_failed_admission_clears_decoder_before_a_phase_body_can_run(self):
        self.observed.discard_prompt_facts()
        original = event_commands._decode_stored_event
        reached = []

        def decode(columns, classify):
            if columns[1] == self.head.id:
                raise RuntimeError("fixture admission decode failure")
            return original(columns, classify)

        with (
            self.assertRaisesRegex(RuntimeError, "fixture admission decode failure"),
            patch.object(event_commands, "_decode_stored_event", decode),
            self.storage.read("fixture_failed_admission"),
        ):
            reached.append(True)
        self.assertFalse(reached)
        self.assertFalse(self.observed._event_decoding._rows._entries)
        self.assertIsNone(event_commands._event_decoding.get())
        self.assertEqual(self.read(), self.event)

    def test_provider_without_rollback_notifications_keeps_phase_local_decoding(self):
        provider = sqlite_storage_provider(self.home, expected_history=self.history)
        observed = self.enterContext(
            PreparationObservations(
                provider=provider, history=self.history, require_local=lambda: None
            )
        )
        storage = RunStorage(provider, self.history)
        self.addCleanup(storage.close)
        self.assertIsNone(observed._changes)
        with (
            self.observed.decode_events(),
            storage.observe_prompt(observed),
            self.decoded_rows() as decodes,
        ):
            for _ in range(2):
                with storage.read("fixture_unsupported_event_read") as phase:
                    self.assertEqual(
                        phase.session.events.list_events_by_type(
                            event_types=(self.event.event_type,), limit=1
                        ),
                        (self.event,),
                    )
        self.assertEqual(len(decodes), 2)
        self.assertFalse(observed._event_decoding._rows._entries)

    def test_human_wait_and_rollback_discard_prompt_decoding(self):
        with self.decoded_rows() as decodes:
            self.read()
            self.observed.discard_prompt_facts()
            self.assertFalse(self.observed._event_decoding._rows._entries)
            self.read()
            with (
                self.assertRaisesRegex(RuntimeError, "fixture rollback"),
                self.provider.session() as session,
                session.transaction(),
            ):
                raise RuntimeError("fixture rollback")
            self.assertFalse(self.observed._event_decoding._rows._entries)
            self.read()
        self.assertEqual(len(decodes), 3)

    def test_failed_phase_and_unconfirmed_cleanup_discard_decoding(self):
        for cleanup in (False, True):
            with self.subTest(cleanup=cleanup):
                self.read()
                with (
                    self.assertRaises(RuntimeError),
                    self.storage.read("fixture_failed_event_read") as phase,
                ):
                    phase.session.events.list_events_by_type(
                        event_types=(self.event.event_type,), limit=1
                    )
                    if cleanup:
                        phase.session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)
                    else:
                        raise RuntimeError("fixture read failure")
                self.assertFalse(self.observed._event_decoding._rows._entries)
                self.assertEqual(self.read(), self.event)

    def test_prompt_close_clears_rows_and_rejects_later_binding(self):
        self.read()
        self.observed.close()
        self.assertTrue(self.observed._event_decoding._closed)
        self.assertFalse(self.observed._event_decoding._rows._entries)
        with self.assertRaises(ValueError):
            self.read()
