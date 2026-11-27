"""Bounded real SQLite routing reads and independent adversarial projections."""

import json
import re
import unittest
from dataclasses import replace
from unittest.mock import patch

from branespace.data_layer.common.agent_custody.routing_profiles.current import (
    RoutingCurrentProjection,
)
from branespace.data_layer.common.agent_custody.routing_profiles.maintenance import (
    rebuild_projection,
)
from branespace.data_layer.common.agent_custody.routing_profiles.queries import query
from branespace.data_layer.sqlite.agents.routing_presets.fields import RoutingProfileFields
from branespace.data_layer.sqlite.agents.routing_presets.store import SQLiteRoutingProfileStore
from branespace.kernel.domain.agents.presets.composition_presets import new_preset_id
from branespace.kernel.domain.agents.presets.routing_presets import ROUTING_PROFILE_EVENT_SOURCE
from branespace.kernel.services.composition_presets.routing import RoutingProfileCommands
from tests.unit.substrate.storage.native import test_routing_profiles as fixtures


class SQLiteRoutingCurrentProjectionTests(unittest.TestCase):
    def setUp(self):
        fixtures.NativeRoutingCurrentProjectionTests.setUp(self)
        self.store = SQLiteRoutingProfileStore(self.database)
        self.commands = RoutingProfileCommands(
            profiles=self.store, events=self.events, transactions=self.transactions
        )

    def mutate(self, current=None, label="Route", operation=None):
        return self.commands.mutate(
            operation=operation or ("create" if current is None else "replace"),
            profile_id=new_preset_id() if current is None else current.profile_id,
            document=None if operation == "delete" else replace(self.document, display_name=label),
            expected_revision=None if current is None else current.revision,
            timestamp=fixtures._TIME,
            command_origin="local.cli",
            actor_id="fixture",
        )

    def measured(self, callback):
        statements, counts, instructions = [], [], [0]
        read = self.store._current._read

        def counted(sql, values, maximum):
            rows = read(sql, values, maximum)
            counts.append(len(rows))
            return rows

        self.database.set_trace_callback(statements.append)
        self.database.set_progress_handler(
            lambda: instructions.__setitem__(0, instructions[0] + 100) or 0, 100
        )
        try:
            with (
                patch.object(self.store._current, "_read", counted),
                patch.object(
                    self.store, "_canonical", side_effect=AssertionError("history replay")
                ),
            ):
                result = callback()
        finally:
            self.database.set_trace_callback(None)
            self.database.set_progress_handler(None, 0)
        reads = sum(sql.lstrip().upper().startswith(("SELECT", "WITH")) for sql in statements)
        return result, reads, sum(counts), instructions[0]

    def test_cold_current_read_stays_bounded_through_one_thousand_revisions(self):
        current = None
        measurements = []
        for revision in range(1, 1001):
            current = self.mutate(current, str(revision)).record
            if revision in (1, 10, 100, 1000):
                # Reconstruct the adapter to exclude instance memoization.
                self.store = SQLiteRoutingProfileStore(self.database)
                result, reads, rows, instructions = self.measured(
                    lambda current=current: self.store.get(current.profile_id)
                )
                self.assertEqual(result, current)
                self.assertEqual(reads, 1)
                self.assertLessEqual(rows, 8)
                self.assertLessEqual(instructions, 4000)
                measurements.append(instructions)
        # The created-only case has fewer witnesses. Once a predecessor exists,
        # work remains flat as superseded history grows by two orders of magnitude.
        self.assertLessEqual(max(measurements[1:]) - min(measurements[1:]), 200)
        sql, values, _ = query(dialect="sqlite", profile_id=current.profile_id)
        plan = [row["detail"] for row in self.database.execute("EXPLAIN QUERY PLAN " + sql, values)]
        self.assertTrue(any("routing_profile_events" in detail for detail in plan))

    def test_page_deduplicates_exact_captured_destinations_in_one_query(self):
        created = sorted(
            (self.mutate().record for _ in range(20)), key=lambda item: item.profile_id
        )
        for limit in (1, 10, 20):
            with self.subTest(limit=limit):
                result, reads, rows, _ = self.measured(
                    lambda limit=limit: self.store.list_records(limit=limit)
                )
                self.assertEqual(result, tuple(created[:limit]))
                self.assertEqual(reads, 1)
                # Shared destination appears once even when every Profile uses it.
                self.assertLessEqual(rows, 4 * limit + 5)

    def test_old_profile_lookup_does_not_scan_newer_unrelated_history(self):
        oldest = self.mutate().record
        other = None
        measurements = []
        for revision in range(1, 1001):
            other = self.mutate(other, str(revision)).record
            if revision in (1, 10, 100, 1000):
                result, reads, rows, instructions = self.measured(
                    lambda: self.store.get(oldest.profile_id)
                )
                self.assertEqual(result, oldest)
                self.assertEqual(reads, 1)
                self.assertLessEqual(rows, 8)
                self.assertLessEqual(instructions, 4000)
                measurements.append(instructions)
        self.assertLessEqual(max(measurements[1:]) - min(measurements[1:]), 200)

    def test_native_query_has_closed_names_and_no_untyped_null_page_parameter(self):
        for dialect in ("sqlite", "postgresql", "oracle", "mysql", "sqlserver"):
            with self.subTest(dialect=dialect):
                sql, values, _ = query(dialect=dialect, limit=10)
                self.assertNotIn("after", values)
                self.assertNotIn(" IS NULL OR profile_id", sql)
                self.assertIn("routing_keys AS", sql)
                self.assertNotIn("FROM keys ", sql)
                exact, _, _ = query(dialect=dialect, profile_id="preset_" + "1" * 32)
                if dialect == "mysql":
                    self.assertIn(" AS CHAR(39)", exact)

    def test_native_publication_bindings_avoid_reserved_words_for_create_replace_delete(self):
        publish = RoutingCurrentProjection.publish
        for dialect in ("sqlite", "postgresql", "oracle", "mysql", "sqlserver"):
            statements = []

            def bridged(projector, event, *, dialect=dialect, statements=statements):
                acquire, execute = projector._acquire, projector._execute

                def sqlite_acquisition(**options):
                    with patch.object(projector, "_dialect", "sqlite"):
                        return acquire(**options)

                def native_write(statement, parameters):
                    self.assertFalse({"current", "sequence", "previous"} & parameters.keys())
                    statements.append(statement)
                    translated = re.sub(r"%\(([a-z_]+)\)s", r":\1", statement)
                    return execute(translated, parameters)

                with (
                    patch.object(projector, "_dialect", dialect),
                    patch.object(projector, "_acquire", sqlite_acquisition),
                    patch.object(projector, "_execute", native_write),
                ):
                    return publish(projector, event)

            with (
                self.subTest(dialect=dialect),
                patch.object(RoutingCurrentProjection, "publish", bridged),
            ):
                created = self.mutate().record
                changed = self.mutate(created, "Changed").record
                deleted = self.mutate(changed, operation="delete").record
                self.assertEqual(self.store.get(created.profile_id), deleted)
                self.assertEqual(len(statements), 6)

    def test_captured_destination_and_head_corruption_fail_closed(self):
        current = self.mutate().record
        cases = (
            ("UPDATE captured_model_profile_revisions SET model_id='changed'", ()),
            ("UPDATE routing_profile_heads SET current_event_id=creation_event_id", ()),
            ("UPDATE routing_profile_global SET last_event_id=NULL,last_sequence=0", ()),
            ("UPDATE routing_profile_projection_state SET complete=0", ()),
            ("DELETE FROM routing_profile_heads WHERE profile_id=?", (current.profile_id,)),
        )
        current = self.mutate(current, "Second").record
        for sql, values in cases:
            with self.subTest(sql=sql):
                self.database.execute("SAVEPOINT corrupt_current")
                try:
                    self.database.execute(sql, values)
                    with self.assertRaises(ValueError):
                        self.store.get(current.profile_id)
                    with self.assertRaises(ValueError):
                        self.store.list_records(limit=10)
                finally:
                    self.database.execute("ROLLBACK TO corrupt_current")
                    self.database.execute("RELEASE corrupt_current")

    def test_superseded_history_audit_is_explicit_and_still_rejects_corruption(self):
        current = None
        mutations = []
        for number in range(6):
            mutation = self.mutate(current, str(number))
            current = mutation.record
            mutations.append(mutation)
        old = mutations[1]
        row = self.database.execute(
            "SELECT payload_json FROM events WHERE id=?", (old.event_id,)
        ).fetchone()
        payload = json.loads(row["payload_json"])
        payload["previous_revision"] = "rev_" + "f" * 32
        # Deliberately simulate operator corruption beneath the canonical writer.
        self.database.execute("DROP TRIGGER events_no_update")
        self.database.execute(
            "UPDATE events SET payload_json=? WHERE id=?", (json.dumps(payload), old.event_id)
        )
        self.assertEqual(self.store.get(current.profile_id), current)
        with self.assertRaises(ValueError):
            self.store.audit(current.profile_id)
        with self.assertRaises(ValueError):
            self.store.record_at_event(old.event_id)

    def test_coordinated_old_inventory_loss_requires_exact_lookup_or_full_audit(self):
        older = self.mutate().record
        newer = self.mutate().record
        # This corruption is below the trusted canonical append transaction;
        # a current page is not a fresh full-history inventory audit.
        self.database.execute(
            "DELETE FROM routing_profile_heads WHERE profile_id=?", (older.profile_id,)
        )
        self.database.execute(
            "DELETE FROM routing_profiles WHERE profile_id=?", (older.profile_id,)
        )
        self.assertEqual(self.store.list_records(limit=10), (newer,))
        with self.assertRaises(ValueError):
            self.store.get(older.profile_id)
        with self.assertRaises(ValueError):
            rebuild_projection(self.database, dialect="sqlite")

    def test_malformed_governed_append_cannot_commit_even_when_error_is_caught(self):
        before = self.database.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        with self.transactions.transaction(), self.assertRaises(ValueError):
            self.events.append(
                event_type="invalid.routing.kind",
                actor_id="fixture",
                source=ROUTING_PROFILE_EVENT_SOURCE,
                payload={},
            )
        self.assertEqual(self.database.execute("SELECT COUNT(*) FROM events").fetchone()[0], before)
        self.assertEqual(self.store.list_records(limit=10), ())

    def test_partial_destination_publication_rolls_back_with_its_event(self):
        before = self.database.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        save = RoutingProfileFields.save

        def fail_after_fields(fields, record, event_id):
            save(fields, record, event_id)
            raise RuntimeError("synthetic projection failure")

        with self.transactions.transaction() as scope:
            with (
                patch.object(RoutingProfileFields, "save", fail_after_fields),
                self.assertRaises(RuntimeError),
            ):
                self.commands.mutate_in_current_transaction(
                    scope=scope,
                    operation="create",
                    profile_id=new_preset_id(),
                    document=self.document,
                    expected_revision=None,
                    timestamp=fixtures._TIME,
                    command_origin="local.cli",
                    actor_id="fixture",
                )
            self.assertEqual(
                self.database.execute("SELECT COUNT(*) FROM events").fetchone()[0], before
            )
            self.assertEqual(self.store.list_records(limit=10), ())
        self.assertEqual(
            self.database.execute("SELECT COUNT(*) FROM routing_profile_heads").fetchone()[0], 0
        )
