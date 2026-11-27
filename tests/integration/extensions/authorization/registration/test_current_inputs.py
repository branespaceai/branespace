"""One current OAuth source proof without nested storage getters or history replay."""

import unittest
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.common.authorization_journal.source import inputs as input_records
from branespace.data_layer.common.authorization_journal.source.inputs import (
    CurrentInputEvidenceUnavailable,
    InputRecordDecoder,
    InputRoots,
    decode_current_input_records,
    load_current_inputs,
)
from branespace.data_layer.sqlite.substrate.events.store import event_from_row
from branespace.kernel.domain.external_authorizations.registrations import ExternalRegistrationSlot
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthClientRegistration,
    OAuthClientRegistrationSelection,
)
from tests.contract.authorization.registrations.test_client_registrations import (
    plugin_origin,
    registration_payload,
)
from tests.contract.authorization.registrations.test_registration_selections import (
    selection_payload,
)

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

    def test_store_input_reads_observe_local_changes_and_rollback(self):
        from dataclasses import asdict

        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )

        store = self.journal()
        before = store.get_current_source_inputs(**asdict(self.roots))
        with (
            self.assertRaisesRegex(RuntimeError, "fixture rollback"),
            self.fixture.transactions.transaction() as scope,
        ):
            replacement = self.fixture.record(revision=2)
            self.fixture.store.publish(
                scope=scope,
                selection=replacement,
                expected=self.fixture.store.get_slot(self.selection.payload["slot_digest"]),
            )
            with self.assertRaises(AuthorizationCeremonyUnavailable):
                store.get_current_source_inputs(**asdict(self.roots))
            after = store.get_current_source_inputs(
                **asdict(replace(self.roots, selection_id=replacement.payload["selection_id"]))
            )
            self.assertEqual(after.selection, replacement)
            raise RuntimeError("fixture rollback")
        self.assertEqual(store.get_current_source_inputs(**asdict(self.roots)), before)

    def test_store_input_read_cannot_expand_a_closed_phase(self):
        from dataclasses import asdict

        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )

        store, queries = self.journal(), []
        store._projection._observed_phase = object()
        self.database.set_trace_callback(queries.append)
        try:
            with self.assertRaises(AuthorizationCeremonyUnavailable):
                store.get_current_source_inputs(**asdict(self.roots))
        finally:
            self.database.set_trace_callback(None)
        self.assertEqual(queries, [])

    def test_current_inputs_are_one_acquisition_and_pure_supplied_evidence(self):
        with (
            patch.object(self.fixture.sources, "get", side_effect=AssertionError("nested source")),
            patch.object(
                self.fixture.registrations,
                "get_current",
                side_effect=AssertionError("nested registration"),
            ),
            patch.object(
                self.fixture.store, "get_current", side_effect=AssertionError("nested selection")
            ),
        ):
            current = self.current()
        self.assertEqual(len(self.statements), 1)
        self.assertEqual(current.source, self.fixture.source)
        self.assertEqual(current.connection, self.fixture.connection)
        self.assertEqual(current.connection_revision, self.fixture.connection_revision)
        self.assertEqual(current.registration, self.fixture.registration)
        self.assertEqual(current.selection, self.selection)
        queries = []
        self.database.set_trace_callback(queries.append)
        try:
            self.assertEqual(
                decode_current_input_records(self.records, roots=self.roots, event=event_from_row),
                current,
            )
        finally:
            self.database.set_trace_callback(None)
        self.assertEqual(queries, [])

    def decoded(self, decoder, records=None, **kwargs):
        return decoder.decode(
            self.records if records is None else records,
            **dict(roots=self.roots, event=event_from_row, dialect="sqlite") | kwargs,
        )

    def test_repeated_fresh_input_rows_reuse_decoding_and_detach_results(self):
        expected = self.current()
        decoder = InputRecordDecoder()
        with patch(
            "branespace.data_layer.common.authorization_journal.source.inputs._decode",
            wraps=input_records._decode,
        ) as decode:
            first = self.decoded(decoder)
            self.current()  # An independent SQL acquisition is still required.
            before = decode.call_count
            second = self.decoded(decoder)
            self.assertEqual(self.decoded(decoder, tuple(reversed(self.records))), expected)
            self.assertEqual(decode.call_count, before)
            self.assertEqual(len(self.statements), 2)
            self.assertEqual(first, expected)
            self.assertEqual(second, expected)
            self.assertIsNot(first, second)
            object.__setattr__(first.connection, "display_name", "caller changed returned data")
            self.assertEqual(self.decoded(decoder), expected)

    def test_same_event_heads_do_not_hide_changed_input_projection(self):
        self.current()
        decoder = InputRecordDecoder()
        self.decoded(decoder)
        rows = [dict(row) for row in self.records]
        connection = next(row for row in rows if row["record_role"] == "input_connection")
        connection["input_connection_display_name"] = "corrupted without another event"
        with self.assertRaises(CurrentInputEvidenceUnavailable):
            self.decoded(decoder, tuple(rows))
        self.assertIsNone(decoder._memo)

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

    def test_input_decoder_never_accepts_foreign_or_spoofed_roots(self):
        self.current()
        decoder = InputRecordDecoder()
        self.decoded(decoder)

        class PretendedRoots:
            def __eq__(self, other):
                return True

        for roots in (replace(self.roots, source_id=str(uuid4())), PretendedRoots()):
            with (
                self.subTest(roots=type(roots).__name__),
                self.assertRaises(CurrentInputEvidenceUnavailable),
            ):
                self.decoded(decoder, roots=roots)
            self.decoded(decoder)

    def test_input_decoder_observes_new_canonical_selection_after_reuse(self):
        self.current()
        decoder = InputRecordDecoder()
        self.decoded(decoder)
        replacement = self.fixture.record(revision=2)
        self.fixture.publish(
            replacement, self.fixture.store.get_slot(self.selection.payload["slot_digest"])
        )
        with self.assertRaises(CurrentInputEvidenceUnavailable):
            self.current()
        with self.assertRaises(CurrentInputEvidenceUnavailable):
            self.decoded(decoder)
        roots = replace(self.roots, selection_id=replacement.payload["selection_id"])
        current = self.current(roots)
        self.assertEqual(self.decoded(decoder, roots=roots), current)

    def test_large_or_invalid_rows_do_not_leave_a_reusable_decode(self):
        self.current()
        decoder = InputRecordDecoder()
        expected = self.decoded(decoder)
        self.assertIsNotNone(decoder._memo)
        rows = [dict(row) for row in self.records]
        from branespace.data_layer.common.authorization_journal.source.input_query import (
            ROLE_ALIASES,
        )

        role = rows[0]["record_role"]
        field = next(key for key in rows[0] if key.startswith(ROLE_ALIASES[role] + "_"))
        rows[0][field] = "x" * (2 * 1024 * 1024 + 1)
        with self.assertRaises(CurrentInputEvidenceUnavailable):
            self.decoded(decoder, tuple(rows))
        self.assertIsNone(decoder._memo)
        self.assertEqual(self.decoded(decoder), expected)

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

    def test_changed_source_is_not_current(self):
        with self.fixture.transactions.transaction() as scope:
            self.fixture.sources.compare_and_set(
                scope=scope,
                expected=self.fixture.source,
                replacement=replace(self.fixture.source, revision=2),
            )
            with self.assertRaises(CurrentInputEvidenceUnavailable):
                self.current()

    def test_changed_connection_projection_is_not_current(self):
        self.database.execute("UPDATE connections SET display_name='wrong current value'")
        with self.assertRaises(CurrentInputEvidenceUnavailable):
            self.current()

    def test_current_work_stays_bounded_across_all_three_histories(self):
        fixture = self.fixture
        observations = []
        for version in range(1, 1001):
            if version > 1:
                with fixture.transactions.transaction() as scope:
                    fixture.source = fixture.sources.compare_and_set(
                        scope=scope,
                        expected=fixture.source,
                        replacement=replace(fixture.source, revision=version),
                    )
                origin = dict(fixture.registration.payload["origin"]) | {
                    "source_revision": fixture.source.revision,
                    "source_content_digest": fixture.source.content.digest,
                    "source_relation_digest": fixture.source.relation_digest,
                }
                fixture.registration = OAuthClientRegistration(
                    dict(fixture.registration.payload)
                    | {
                        "registration_id": str(uuid4()),
                        "origin": origin,
                    }
                )
                with fixture.transactions.transaction() as scope:
                    fixture.registrations.publish(
                        scope=scope,
                        expected=fixture.registrations.get_slot(
                            fixture.registration.payload["slot_digest"]
                        ),
                        registration=fixture.registration,
                        actor_id="local.node.operator",
                    )
                self.selection = fixture.record(revision=version)
                fixture.publish(
                    self.selection, fixture.store.get_slot(self.selection.payload["slot_digest"])
                )
                self.roots = replace(
                    self.roots,
                    registration_id=fixture.registration.payload["registration_id"],
                    selection_id=self.selection.payload["selection_id"],
                )
            with fixture.transactions.transaction():
                fixture.sources._relations.create_relation(
                    relation_id=str(uuid4()),
                    relation_type="fixture.history",
                    participants=fixture.source.relation_participants,
                    source_event_id=fixture.source.connection_created_event_id,
                )
            if version not in (1, 10, 100, 1000):
                continue
            self.statements.clear()
            steps, queries = [0], []
            self.database.set_trace_callback(queries.append)
            self.database.set_progress_handler(
                lambda steps=steps: steps.__setitem__(0, steps[0] + 100) or 0, 100
            )
            try:
                current = self.current()
            finally:
                self.database.set_trace_callback(None)
                self.database.set_progress_handler(None, 0)
            self.assertEqual(
                (current.source, current.registration, current.selection),
                (fixture.source, fixture.registration, self.selection),
            )
            self.assertEqual(len(self.statements), 1)
            plans = [
                tuple(row)
                for sql in queries
                for row in self.database.execute("EXPLAIN QUERY PLAN " + sql)
            ]
            self.assertFalse(any("SCAN events" in str(plan) for plan in plans), plans)
            observations.append((version, len(self.records), steps[0]))
        self.assertLessEqual(max(value[1] for value in observations), 38, observations)
        self.assertLessEqual(max(value[2] for value in observations), 8000, observations)
        self.assertLessEqual(
            max(value[2] for value in observations) - min(value[2] for value in observations),
            2000,
            observations,
        )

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

    def test_each_current_projection_and_graph_witness_is_required(self):
        self.current()
        original = self.records
        for role in (
            "input_registration_pointer",
            "input_selection_pointer",
            "input_source_projection",
            "input_connection",
            "input_branes",
            "input_relations",
            "input_participants",
            "input_adjacency",
            "input_source_relation_event",
            "input_connection_creation",
        ):
            rows = list(original)
            index = next(index for index, row in enumerate(rows) if row["record_role"] == role)
            del rows[index]
            with self.subTest(role=role), self.assertRaises(CurrentInputEvidenceUnavailable):
                decode_current_input_records(rows, roots=self.roots, event=event_from_row)

    def test_duplicate_canonical_publications_and_wrong_envelope_are_rejected(self):
        self.current()
        original = self.records
        for role in ("input_registration_publication", "input_selection_publication"):
            record = next(row for row in original if row["record_role"] == role)
            with self.subTest(role=role), self.assertRaises(CurrentInputEvidenceUnavailable):
                decode_current_input_records(
                    (*original, record), roots=self.roots, event=event_from_row
                )
        for role in ("input_registration_publication", "input_selection_publication"):
            rows = [dict(row) for row in original]
            target = next(row for row in rows if row["record_role"] == role)
            target["input_event_source"] = "fixture.foreign.source"
            with self.subTest(role=role), self.assertRaises(CurrentInputEvidenceUnavailable):
                decode_current_input_records(rows, roots=self.roots, event=event_from_row)

    def test_typed_plugin_selection_does_not_require_a_custom_source(self):
        payload = registration_payload(plugin_origin()) | {
            name: self.fixture.registration.payload[name]
            for name in (
                "connection_type_id",
                "connection_type_declaration_digest",
                "authorization_profile_id",
                "authorization_profile_digest",
            )
        }
        # The slot digest depends on connection_type_id; the fixture plugin
        # origin uses the same declared connection type only after recomputation.
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
            value_digest,
        )

        payload["slot_digest"] = value_digest(
            "connection.authorization.oauth.client_registration.slot.v1",
            {
                "origin_class": "plugin_declaration",
                "declaring_plugin_id": payload["origin"]["declaring_plugin_id"],
                "connection_type_id": payload["connection_type_id"],
                "declaration_id": payload["origin"]["declaration_id"],
            },
        )
        registration = OAuthClientRegistration(payload)
        with self.fixture.transactions.transaction() as scope:
            self.fixture.registrations.publish(
                scope=scope,
                expected=ExternalRegistrationSlot(registration.payload["slot_digest"]),
                registration=registration,
                actor_id="local.node.operator",
            )
        selected = OAuthClientRegistrationSelection(
            selection_payload(source=self.fixture.source, typed=True)
            | {
                "connection_revision": self.fixture.connection_revision,
                "connection_binding_digest": self.selection.payload["connection_binding_digest"],
                "registration_id": registration.payload["registration_id"],
                "registration_record_digest": registration.digest,
            }
        )
        self.fixture.publish(selected)
        roots = InputRoots(
            self.roots.connection_id,
            registration.payload["registration_id"],
            selected.payload["selection_id"],
        )
        current = self.current(roots)
        self.assertIsNone(current.source)
        self.assertEqual(current.registration, registration)
        self.assertEqual(current.selection, selected)


if __name__ == "__main__":
    unittest.main()
