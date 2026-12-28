"""Bounded real SQLite routing reads and independent adversarial projections."""

import json
import unittest
from dataclasses import replace
from unittest.mock import patch

from branespace.data_layer.common.agent_custody.routing_profiles.maintenance import (
    rebuild_projection,
)
from branespace.data_layer.sqlite.agents.routing_presets.store import SQLiteRoutingProfileStore
from branespace.kernel.domain.agents.presets.composition_presets import new_preset_id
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
