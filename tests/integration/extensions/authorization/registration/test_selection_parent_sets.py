"""Historical parent set reads preserve cutoffs and eliminate per-item SQL."""

import json
import unittest
from contextlib import closing, nullcontext
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.sqlite.database.manager import connect_existing_database
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
)
from branespace.kernel.ports.external_authorizations.selections import (
    RegistrationSelectionUnavailable,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthClientRegistration,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.selection_events import (
    SELECTION_EVENT_SOURCE,
    selection_event,
)

from . import test_selection_journal as fixture


class SelectionParentSetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.RegistrationSelectionJournalTests.setUpClass.__func__(cls)

    setUp = fixture.RegistrationSelectionJournalTests.setUp
    make_store = fixture.RegistrationSelectionJournalTests.make_store
    record = fixture.RegistrationSelectionJournalTests.record
    publish = fixture.RegistrationSelectionJournalTests.publish

    def measured(self, callback):
        statements = []
        self.database.set_trace_callback(
            lambda sql: (
                statements.append(sql)
                if sql.lstrip().upper().startswith(("SELECT", "WITH"))
                else None
            )
        )
        try:
            result = callback()
        finally:
            self.database.set_trace_callback(None)
        return result, statements

    def replace_registration(self):
        self.registration = OAuthClientRegistration(
            dict(self.registration.payload) | {"registration_id": str(uuid4())}
        )
        with self.transactions.transaction() as scope:
            self.registrations.publish(
                scope=scope,
                expected=self.registrations.get_slot(self.registration.payload["slot_digest"]),
                registration=self.registration,
                actor_id="local.node.operator",
            )

    def test_exact_and_current_choice_use_one_parent_acquisition(self):
        selected = self.record()
        self.publish(selected)
        for callback, maximum in (
            (lambda: self.store.get_selection(selected.payload["selection_id"]), 5),
            (lambda: self.store.get_current(selected.payload["slot_digest"]), 7),
        ):
            actual, statements = self.measured(callback)
            self.assertEqual(actual, selected)
            # Parent publications form one set; each complete canonical graph
            # now uses one rowset while retaining both graph validators.
            self.assertLessEqual(len(statements), maximum)
            self.assertEqual(sum("parent_requests AS" in sql for sql in statements), 1)
            query = next(sql for sql in statements if "parent_requests AS" in sql)
            plan = self.database.execute("EXPLAIN QUERY PLAN " + query).fetchall()
            self.assertFalse(
                any(
                    row[3] in ("SCAN events", "SCAN e") or "events_event_type_idx" in row[3]
                    for row in plan
                )
            )

    def test_audit_reads_publications_and_parents_as_sets(self):
        counts = []
        for revision in range(1, 9):
            if revision > 1:
                self.replace_registration()
            selected = self.record(revision=revision)
            self.publish(selected, self.store.get_slot(selected.payload["slot_digest"]))
            if revision not in (1, 8):
                continue
            result, statements = self.measured(
                lambda selected=selected: self.store.audit(selected.payload["slot_digest"])
            )
            self.assertEqual(result.revision, revision)
            counts.append(len(statements))
            self.assertEqual(sum("parent_requests AS" in sql for sql in statements), 1)
            self.assertEqual(sum("publication_position <= 2" in sql for sql in statements), 3)
        self.assertEqual(counts, [11, 11])

    def test_audit_keeps_complete_evidence_across_physical_key_batches(self):
        for revision in range(1, 6):
            if revision > 1:
                self.replace_registration()
            selected = self.record(revision=revision)
            self.publish(selected, self.store.get_slot(selected.payload["slot_digest"]))
        with patch(
            "branespace.data_layer.common.authorization_journal.source.selection_history._BATCH", 2
        ):
            slot, statements = self.measured(
                lambda: self.store.audit(selected.payload["slot_digest"])
            )
        self.assertEqual(slot.revision, 5)
        self.assertEqual(len(statements), 19)
        self.assertEqual(sum("parent_requests AS" in sql for sql in statements), 3)

    def test_parent_cutoff_is_not_replaced_by_current_state(self):
        selected = self.record()
        self.publish(selected)
        first = self.store._publication(selected.payload["selection_id"])
        self.replace_registration()
        self.assertEqual(self.store.get_selection(selected.payload["selection_id"]), selected)
        # A canonical second choice maliciously names the old registration.
        # Its parent admission must reject before any selection graph is read.
        candidate = self.record(revision=2)
        candidate = type(candidate)(
            dict(candidate.payload)
            | {
                name: selected.payload[name]
                for name in ("registration_id", "registration_record_digest")
            }
        )
        kind, payload = selection_event(
            self.store.get_slot(selected.payload["slot_digest"]), candidate
        )
        with self.transactions.transaction():
            fact = self.events.append(
                event_type=kind,
                source=SELECTION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=payload,
            )
            self.store._require_historical_parents(selected, first)
            with self.assertRaises(RegistrationSelectionUnavailable):
                self.store._require_historical_parents(candidate, fact)

    def test_connection_and_source_cutoffs_are_independent(self):
        selected = self.record()
        self.publish(selected)
        first = self.store._publication(selected.payload["selection_id"])
        with self.transactions.transaction() as scope:
            self.database.execute("SAVEPOINT source_change")
            self.sources.compare_and_set(
                scope=scope,
                expected=self.source,
                replacement=replace(self.source, revision=2, state="disabled"),
            )
            latest = self.database.execute("SELECT MAX(sequence) FROM events").fetchone()[0]
            self.store._require_historical_parents(selected, first)
            with self.assertRaises(RegistrationSelectionUnavailable), self.store._snapshot():
                self.store._require_historical_parents(
                    selected, replace(first, sequence=latest + 1)
                )
            self.database.execute("ROLLBACK TO source_change")
            self.database.execute("RELEASE source_change")
        # A separate connection event must also fence a choice after it,
        # independently of the source check.
        created = self.events.get_event(
            self.database.execute(
                "SELECT id FROM events WHERE sequence=?", (self.connection_revision,)
            ).fetchone()[0]
        )
        with self.transactions.transaction():
            later = self.events.append(
                event_type=CONNECTION_CREATED_EVENT_TYPE,
                source=CONNECTION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=created.payload,
            )
            self.store._require_historical_parents(selected, first)
            with self.assertRaises(RegistrationSelectionUnavailable):
                self.store._require_historical_parents(
                    selected, replace(first, sequence=later.sequence + 1)
                )

    def test_parent_set_rejects_changed_envelopes_local_and_other_connection(self):
        selected = self.record()
        self.publish(selected)
        source_id = self.database.execute(
            "SELECT id FROM events WHERE remote_source_id=? ORDER BY sequence LIMIT 1",
            (self.source.source_brane_id,),
        ).fetchone()[0]
        # Disposable corruption fixture: production events remain append-only.
        self.database.execute("DROP TRIGGER events_no_update")
        for external in (False, True):
            with self.subTest(external=external):
                self.assertEqual(
                    self.store.get_selection(selected.payload["selection_id"]), selected
                )
                context = (
                    closing(connect_existing_database(self.path))
                    if external
                    else nullcontext(self.database)
                )
                with context as writer:
                    writer.execute(
                        "UPDATE events SET actor_id='foreign.actor' WHERE id=?", (source_id,)
                    )
                    with self.assertRaises(RegistrationSelectionUnavailable):
                        self.store.get_selection(selected.payload["selection_id"])
                    with self.assertRaises(RegistrationSelectionUnavailable):
                        self.store.audit(selected.payload["slot_digest"])
                    writer.execute(
                        "UPDATE events SET actor_id='local.node.operator' WHERE id=?", (source_id,)
                    )

    def test_audit_publication_set_rejects_foreign_slot_duplicate(self):
        selected = self.record()
        self.publish(selected)
        original = self.store._publication(selected.payload["selection_id"])
        payload = dict(original.payload) | {"slot_digest": "sha256:" + "a" * 64}
        self.database.execute(
            "INSERT INTO events(id,event_type,actor_id,source,payload_json) VALUES(?,?,?,?,?)",
            (
                str(uuid4()),
                original.event_type,
                original.actor_id,
                original.source,
                json.dumps(payload, default=dict),
            ),
        )
        with self.assertRaises(RegistrationSelectionUnavailable):
            self.store.audit(selected.payload["slot_digest"])

    def test_audit_rejects_missing_registration_publication(self):
        selected = self.record()
        self.publish(selected)
        # Exercise missing canonical evidence independently of the remaining
        # intact graph/pointer in a disposable corruption fixture.
        self.database.execute("PRAGMA foreign_keys=OFF")
        self.database.execute("DROP TRIGGER events_no_delete")
        self.database.execute(
            "DELETE FROM events WHERE oauth_registration_id=?",
            (selected.payload["registration_id"],),
        )
        with self.assertRaises(RegistrationSelectionUnavailable):
            self.store.audit(selected.payload["slot_digest"])

    def test_current_slot_reads_canonical_heads_and_projection_in_one_statement(self):
        from branespace.data_layer.common.authorization_journal.source.current_slot import (
            read_current_slot,
        )
        from branespace.data_layer.sqlite.substrate.events.store import event_from_row

        selected = self.record()
        self.publish(selected)
        for kind, store, slot in (
            ("registration", self.registrations, self.registration.payload["slot_digest"]),
            ("selection", self.store, selected.payload["slot_digest"]),
        ):
            with self.subTest(kind=kind):
                expected = store._head(slot)
                (heads, pointer), statements = self.measured(
                    lambda store=store, slot=slot, kind=kind: read_current_slot(
                        store, slot, kind=kind, dialect="sqlite", event=event_from_row
                    )
                )
                self.assertEqual(heads, expected)
                self.assertEqual(pointer["last_event_id"], expected[0].id)
                self.assertEqual(pointer["slot_digest"], slot)
                self.assertEqual(len(statements), 1)
                plan = self.database.execute("EXPLAIN QUERY PLAN " + statements[0]).fetchall()
                self.assertFalse(any("SCAN events" in row[3] for row in plan), plan)
                self.assertTrue(any("SEARCH events USING INDEX" in row[3] for row in plan), plan)

    def test_current_slot_keeps_empty_and_missing_projection_evidence_distinct(self):
        from branespace.data_layer.common.authorization_journal.source.current_slot import (
            read_current_slot,
        )
        from branespace.data_layer.sqlite.substrate.events.store import event_from_row

        selected = self.record()
        self.publish(selected)
        empty = "sha256:" + "9" * 64
        self.assertEqual(
            read_current_slot(
                self.store, empty, kind="selection", dialect="sqlite", event=event_from_row
            ),
            ((), None),
        )
        self.database.execute(
            "DELETE FROM external_authorization_registration_selection_slots WHERE slot_digest=?",
            (selected.payload["slot_digest"],),
        )
        heads, pointer = read_current_slot(
            self.store,
            selected.payload["slot_digest"],
            kind="selection",
            dialect="sqlite",
            event=event_from_row,
        )
        self.assertEqual(len(heads), 1)
        self.assertIsNone(pointer)
        with self.assertRaises(RegistrationSelectionUnavailable):
            self.store.get_current(selected.payload["slot_digest"])

    def test_current_registration_selection_pair_uses_one_indexed_head_statement(self):
        selected = self.record()
        self.publish(selected)
        registration_slot = self.registration.payload["slot_digest"]
        selection_slot = selected.payload["slot_digest"]
        expected, separate = self.measured(
            lambda: (
                self.registrations.get_current(registration_slot),
                self.store.get_current(selection_slot),
            )
        )
        actual, paired = self.measured(
            lambda: self.store.get_current_with_registration(
                registration_slot_digest=registration_slot, selection_slot_digest=selection_slot
            )
        )
        self.assertEqual(actual, expected)
        self.assertEqual(len(paired), len(separate) - 1)
        self.assertEqual(sum("current_pair_heads" in sql for sql in paired), 1)
        self.assertFalse(any("current_slot_head_keys" in sql for sql in paired))
        statement = next(sql for sql in paired if "current_pair_heads" in sql)
        plan = self.database.execute("EXPLAIN QUERY PLAN " + statement).fetchall()
        self.assertFalse(any("SCAN events" in row[3] for row in plan), plan)

    def test_current_pair_keeps_missing_projection_and_empty_slot_distinct(self):
        selected = self.record()
        self.publish(selected)
        empty = "sha256:" + "9" * 64
        self.assertEqual(
            self.store.get_current_with_registration(
                registration_slot_digest=empty, selection_slot_digest=empty
            ),
            (None, None),
        )
        for table, slot in (
            ("external_authorization_registration_slots", self.registration.payload["slot_digest"]),
            (
                "external_authorization_registration_selection_slots",
                selected.payload["slot_digest"],
            ),
        ):
            with self.subTest(table=table):
                self.database.execute(
                    f"UPDATE {table} SET revision=revision+1 WHERE slot_digest=?", (slot,)
                )
                with self.assertRaises(RegistrationSelectionUnavailable):
                    self.store.get_current_with_registration(
                        registration_slot_digest=self.registration.payload["slot_digest"],
                        selection_slot_digest=selected.payload["slot_digest"],
                    )
                self.database.execute(
                    f"UPDATE {table} SET revision=revision-1 WHERE slot_digest=?", (slot,)
                )

    def test_current_pair_preserves_substituted_reader_dispatch(self):
        selected = self.record()
        self.publish(selected)
        with patch.object(self.store._registrations, "get_current", return_value=None) as replaced:
            result = self.store.get_current_with_registration(
                registration_slot_digest=self.registration.payload["slot_digest"],
                selection_slot_digest=selected.payload["slot_digest"],
            )
        replaced.assert_called_once_with(self.registration.payload["slot_digest"])
        self.assertEqual(result, (None, selected))


if __name__ == "__main__":
    unittest.main()
