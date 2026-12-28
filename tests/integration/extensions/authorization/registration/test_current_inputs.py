"""One current OAuth source proof without nested storage getters or history replay."""

import unittest
from dataclasses import replace
from uuid import uuid4

from branespace.data_layer.common.authorization_journal.source.inputs import (
    CurrentInputEvidenceUnavailable,
    InputRecordDecoder,
    InputRoots,
    load_current_inputs,
)
from branespace.data_layer.sqlite.substrate.events.store import event_from_row

from . import test_selection_journal as selection_fixture


class CurrentSourceInputTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        selection_fixture.RegistrationSelectionJournalTests.setUpClass()
        cls.addClassCleanup(selection_fixture.RegistrationSelectionJournalTests.doClassCleanups)

    def setUp(self):
        self.fixture = selection_fixture.RegistrationSelectionJournalTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.selection = self.fixture.record()
        self.fixture.publish(self.selection)
        self.database = self.fixture.database
        self.roots = InputRoots(
            self.fixture.connection.connection_id,
            self.fixture.registration.payload["registration_id"],
            self.selection.payload["selection_id"],
            self.fixture.source.source_brane_id,
        )
        self.statements, self.records = [], None

    def read(self, sql, parameters, maximum):
        self.statements.append(sql)
        self.records = tuple(dict(row) for row in self.database.execute(sql, parameters))
        self.assertLessEqual(len(self.records), maximum)
        return self.records

    def current(self, roots=None):
        return load_current_inputs(
            self.roots if roots is None else roots,
            read=self.read,
            event=event_from_row,
            bind=lambda name: ":" + name,
        )

    def journal(self):
        from branespace.data_layer.sqlite.governance.authorizations.ceremonies import (
            SQLiteAuthorizationCeremonyStore,
        )

        def denied(*_):
            self.fail("A current-input observation attempted admission")

        return SQLiteAuthorizationCeremonyStore(
            self.database,
            transactions=self.fixture.transactions,
            require_parents_current=denied,
            require_presenter_decision=denied,
            require_coordinator_start=denied,
        )

    def decoded(self, decoder, records=None, **kwargs):
        return decoder.decode(
            self.records if records is None else records,
            **dict(roots=self.roots, event=event_from_row, dialect="sqlite") | kwargs,
        )

    def test_input_decoder_rechecks_scalar_types_and_missing_or_duplicate_rows(self):
        self.current()
        original = self.records
        variants = [original[:-1], (*original, original[0])]
        for role in ("input_selection_pointer", "input_registration_pointer"):
            for value in (True, 1.0):
                altered = [dict(row) for row in original]
                row = next(row for row in altered if row["record_role"] == role)
                self.assertEqual(row[role + "_revision"], 1)
                row[role + "_revision"] = value
                variants.append(tuple(altered))
        altered = [dict(row) for row in original]
        del altered[0]["record_role"]
        variants.append(tuple(altered))
        for records in variants:
            with self.subTest(kind=len(records)):
                decoder = InputRecordDecoder()
                self.decoded(decoder, original)
                with self.assertRaises(CurrentInputEvidenceUnavailable):
                    self.decoded(decoder, records)
                self.assertIsNone(decoder._memo)

    def test_missing_custom_root_and_foreign_exact_roots_fail_closed(self):
        for roots in (
            replace(self.roots, source_id=None),
            replace(self.roots, source_id=str(uuid4())),
            replace(self.roots, connection_id="conn_" + uuid4().hex),
            replace(self.roots, registration_id=str(uuid4())),
            replace(self.roots, selection_id=str(uuid4())),
        ):
            with self.subTest(roots=roots), self.assertRaises(CurrentInputEvidenceUnavailable):
                self.current(roots)

    def test_changed_connection_projection_is_not_current(self):
        self.database.execute("UPDATE connections SET display_name='wrong current value'")
        with self.assertRaises(CurrentInputEvidenceUnavailable):
            self.current()

    def test_superseded_selection_and_retired_registration_are_rejected(self):
        replacement = self.fixture.record(revision=2)
        expected = self.fixture.store.get_slot(self.selection.payload["slot_digest"])
        self.fixture.publish(replacement, expected)
        with self.assertRaises(CurrentInputEvidenceUnavailable):
            self.current()
        self.roots = replace(self.roots, selection_id=replacement.payload["selection_id"])
        self.assertEqual(self.current().selection, replacement)
        with self.fixture.transactions.transaction() as scope:
            self.fixture.registrations.retire(
                scope=scope,
                expected=self.fixture.registrations.get_slot(
                    self.fixture.registration.payload["slot_digest"]
                ),
                actor_id="local.node.operator",
            )
        with self.assertRaises(CurrentInputEvidenceUnavailable):
            self.current()


if __name__ == "__main__":
    unittest.main()
