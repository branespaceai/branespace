"""Guard native current-query plans against fictitious canonical event roots."""

import unittest
from collections import Counter
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.common.authorization_journal.ceremony.acquisition.current import (
    current_query_parts,
)
from tests.unit.substrate.storage.authorization import test_fold as fold_fixture


class CurrentQueryPlanningTests(unittest.TestCase):
    def parts(self, dialect, **selectors):
        return current_query_parts(**selectors, bind=lambda name: ":" + name, dialect=dialect)

    def test_direct_identity_has_no_empty_event_root_but_keeps_canonical_tail(self):
        # MySQL opens trigger-bearing tables while preparing CTE references,
        # including references whose WHERE clause is always false. A fake
        # events root was cloned through the whole current-facts dependency DAG.
        for dialect in ("sqlite", "postgresql", "mysql", "oracle", "sqlserver"):
            with self.subTest(dialect=dialect):
                ctes, keys, _, _, parameters = self.parts(dialect, authorization_id=str(uuid4()))
                sql = " ".join((*ctes, *keys))
                self.assertNotIn("root_keys", sql)
                self.assertNotIn("root_events", sql)
                self.assertNotIn("WHERE 1=0", sql)
                self.assertIn("canonical_tail AS", sql)
                self.assertIn("oauth_ceremony_authorization_id=t.authorization_id", sql)
                self.assertEqual(set(parameters), {"authorization_id"})

    def test_oracle_seed_keeps_missing_and_duplicate_publication_witnesses(self):
        from branespace.data_layer.common.authorization_journal.phase import seed

        # The IN/FETCH shape crashes Oracle when approvals are finite bound
        # locators. OUTER APPLY retains absence and the second ambiguity row.
        ctes, _, _, _, _ = seed.query_parts(dialect="oracle")
        hits = next(value for value in ctes if value.startswith("seed_selection_hits AS"))
        self.assertIn("OUTER APPLY (SELECT id FROM events WHERE ", hits)
        self.assertIn("oauth_selection_id=seed_root.selection_id", hits)
        self.assertIn("ORDER BY sequence FETCH FIRST 2 ROWS ONLY", hits)
        self.assertNotIn("seed_event.id IN", hits)

    def test_staged_custody_closure_accepts_33_rows_but_rejects_34_before_evidence(self):
        from branespace.data_layer.common.authorization_journal.ceremony.acquisition.staged import (
            acquire_current,
        )
        from branespace.data_layer.common.authorization_journal.ceremony.projection import schema
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )

        auth = str(uuid4())
        part = self.parts("sqlite", authorization_id=auth)
        head = {"p0_" + field: None for field in schema.COLUMNS[schema.HEAD]}
        head.update(record_role="p0", record_key=auth, p0_authorization_id=auth)
        marker = dict(
            record_role="state",
            record_key="1",
            marker_singleton=1,
            marker_version=1,
            marker_complete=1,
        )
        for count in (33, 34):
            with self.subTest(count=count):
                calls = []
                projected = []
                for _ in range(count):
                    row = {"p4_" + field: None for field in schema.COLUMNS[schema.CUSTODY]}
                    key = str(uuid4())
                    row.update(record_role="p4", record_key=key, p4_custody_id=key)
                    projected.append(row)

                def read(sql, parameters, maximum, calls=calls, projected=projected):
                    calls.append(sql)
                    if len(calls) == 1:
                        return (marker, head)
                    if len(calls) == 2:
                        self.assertIn("ORDER BY r.custody_id LIMIT 34", sql)
                        return tuple(projected)
                    # This test proves only the staging capacity, not valid
                    # authority. The canonical evidence stage still must run.
                    raise RuntimeError("canonical evidence stage reached")

                error = RuntimeError if count == 33 else AuthorizationCeremonyUnavailable
                with self.assertRaises(error):
                    acquire_current(part, read=read, bind=lambda name: ":" + name, dialect="sqlite")
                self.assertEqual(len(calls), 3 if count == 33 else 2)


class SelectorRootParityTests(fold_fixture.CurrentCeremonyFixture, unittest.TestCase):
    def test_actor_acquisition_decodes_each_exact_event_once_per_read(self):
        from branespace.data_layer.common.authorization_journal.ceremony.acquisition import (
            actor_witnesses,
            current,
        )
        from branespace.data_layer.sqlite.substrate.events.store import event_from_row
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )

        previous, _ = self.initial()
        db = self._database()
        db.execute("BEGIN")
        selected = {"authorization_id": previous.authorization_id}
        part = current_query_parts(**selected, bind=lambda name: ":" + name)
        acquire = actor_witnesses.acquire_actor_witnesses
        decoded = Counter()

        def event(row):
            decoded[tuple(row[name] for name in current._EVENT_COLUMNS)] += 1
            return event_from_row(row)

        def read(sql, parameters, maximum):
            return tuple(dict(row) for row in db.execute(sql, parameters).fetchmany(maximum))

        # Exercise the Oracle two-stage acquisition using the equivalent SQLite
        # SQL spelling; all rows and the final canonical validation are real.
        with (
            patch.object(current, "current_query_parts", return_value=part),
            patch.object(
                actor_witnesses,
                "acquire_actor_witnesses",
                side_effect=lambda part, **options: acquire(
                    part, **(options | {"dialect": "sqlite"})
                ),
            ),
        ):
            first = current.load(
                **selected, read=read, event=event, bind=lambda name: ":" + name, dialect="oracle"
            )
            self.assertTrue(decoded)
            self.assertEqual(set(decoded.values()), {1})
            decoded.clear()
            second = current.load(
                **selected, read=read, event=event, bind=lambda name: ":" + name, dialect="oracle"
            )
            self.assertEqual(second, first)
            self.assertTrue(decoded)  # A later acquisition validates its own facts.
            self.assertEqual(set(decoded.values()), {1})

            def contradictory_read(sql, parameters, maximum):
                return tuple(
                    dict(row, event_source="fixture.contradiction")
                    if row["record_role"] == "tail"
                    else row
                    for row in read(sql, parameters, maximum)
                )

            with self.assertRaises(AuthorizationCeremonyUnavailable):
                current.load(
                    **selected,
                    read=contradictory_read,
                    event=event,
                    bind=lambda name: ":" + name,
                    dialect="oracle",
                )

    def test_staged_acquisition_preserves_canonical_closure_and_rejects_missing_facts(self):
        from branespace.data_layer.common.authorization_journal.ceremony.acquisition.current import (
            decode_current_records,
        )
        from branespace.data_layer.common.authorization_journal.ceremony.acquisition.staged import (
            acquire_current,
        )
        from branespace.data_layer.common.authorization_journal.ceremony.projection import schema
        from branespace.data_layer.common.authorization_journal.ceremony.projection.codec import (
            decode_state,
            encode_state,
        )
        from branespace.data_layer.common.authorization_journal.ceremony.projection.graph import (
            CurrentCeremonyGraph,
        )
        from branespace.data_layer.sqlite.substrate.events.store import event_from_row
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )

        state, _ = self._refresh_ready()
        db = self._database()
        db.execute("BEGIN")
        auth = state.authorization_event.payload["authorization_id"]
        head = encode_state(state)[schema.HEAD][auth]
        acquired = []

        def staged(*, fault=None, **selectors):
            # Execute the exact native staging transform with SQLite syntax on
            # real canonical rows; native planner/custody evidence is separate.
            acquired.clear()

            def read(sql, parameters, maximum):
                rows = tuple(dict(row) for row in db.execute(sql, parameters).fetchmany(maximum))
                acquired.append(rows)
                if len(acquired) == 2 and fault == "projection overflow":
                    original = next(row for row in rows if row["record_role"] == "p4")
                    copies = []
                    for _ in range(34):
                        key = str(uuid4())
                        copies.append(dict(original, record_key=key, p4_custody_id=key))
                    return tuple(row for row in rows if row["record_role"] != "p4") + tuple(copies)
                if len(acquired) == 3 and fault == "duplicate evidence":
                    return rows + rows[:1]
                if len(acquired) == 3 and fault == "missing canonical root":
                    root = next(row for row in acquired[0] if row["record_role"] == "event")
                    return tuple(
                        row
                        for row in rows
                        if row["record_role"] != "event" or row["record_key"] != root["record_key"]
                    )
                return rows

            part = current_query_parts(**selectors, bind=lambda name: ":" + name)
            records = acquire_current(
                part, read=read, bind=lambda name: ":" + name, dialect="sqlite"
            )
            result = decode_current_records(
                records,
                event=event_from_row,
                authorization_id=selectors.get("authorization_id"),
                parameters=part[4],
            )
            rows, events, graph = result
            if rows[schema.HEAD]:
                self.assertEqual(len(acquired), 3)
                decoded = decode_state(rows, events, authorization_id=auth)
                CurrentCeremonyGraph(
                    None,
                    read=lambda *args, **kwargs: self.fail("Unexpected graph I/O"),
                    bind=lambda name: ":" + name,
                    dialect="sqlite",
                ).validate(decoded, facts=graph)
            return result

        selectors = (
            {"authorization_id": auth},
            {"operation_id": state.latest_operation_id},
            {"binding_digest": head["binding_digest"]},
            {
                "connection_id": head["connection_id"],
                "profile_id": head["authorization_profile_id"],
            },
            {"effect_id": next(reversed(state.effects[0]))},
            {"custody_id": state.current_custody_id},
            {"authorization_id": str(uuid4())},
            {"operation_id": str(uuid4())},
        )
        for selected in selectors:
            with self.subTest(selector=tuple(selected)):
                actual, expected = staged(**selected), self._load(db, **selected)
                self.assertEqual(actual[:2], expected[:2])
                # SQL has no ordering contract for the independent graph rows.
                for role in actual[2]:
                    self.assertCountEqual(actual[2][role], expected[2][role])

        corruptions = (
            ("missing head", f"DELETE FROM {schema.HEAD}", ()),
            (
                "missing operation",
                f"DELETE FROM {schema.OPERATION} WHERE operation_id=?",
                (state.latest_operation_id,),
            ),
            (
                "wrong canonical tail",
                f"UPDATE {schema.HEAD} SET last_event_id=maximum_generation_event_id",
                (),
            ),
            ("missing projection marker", "DELETE FROM oauth_ceremony_projection_state", ()),
            (
                "malformed operation locator",
                f"UPDATE {schema.HEAD} SET initial_operation_id='malformed'",
                (),
            ),
        )
        for name, sql, parameters in corruptions:
            with self.subTest(corruption=name):
                db.execute("SAVEPOINT staged_corruption")
                try:
                    db.execute(sql, parameters)
                    with self.assertRaises(AuthorizationCeremonyUnavailable):
                        staged(operation_id=state.latest_operation_id)
                finally:
                    db.execute("ROLLBACK TO staged_corruption")
                    db.execute("RELEASE staged_corruption")

        for fault in ("duplicate evidence", "missing canonical root", "projection overflow"):
            with self.subTest(fault=fault), self.assertRaises(AuthorizationCeremonyUnavailable):
                staged(operation_id=state.latest_operation_id, fault=fault)
