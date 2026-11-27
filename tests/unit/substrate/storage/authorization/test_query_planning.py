"""Guard native current-query plans against fictitious canonical event roots."""

import json
import sqlite3
import unittest
from collections import Counter
from contextlib import closing
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.common.authorization_journal.ceremony.acquisition.current import (
    current_query_parts,
)
from tests.unit.substrate.storage.authorization import test_fold as fold_fixture


class CurrentQueryPlanningTests(unittest.TestCase):
    def parts(self, dialect, **selectors):
        return current_query_parts(**selectors, bind=lambda name: ":" + name, dialect=dialect)

    def test_statement_templates_reuse_sql_without_retaining_bound_values(self):
        from branespace.data_layer.common.transactions.query_parts import (
            _compiled_statement,
            statement,
        )

        for dialect in ("sqlite", "postgresql", "mysql", "oracle", "sqlserver"):
            _compiled_statement.cache_clear()
            bind = ":value" if dialect in {"sqlite", "oracle"} else "%(value)s"

            def parts(value, bind=bind):
                return (
                    (
                        ["selected AS (SELECT " + bind + " AS value)"],
                        [
                            "SELECT 'selected' AS record_role,'1' AS record_key,0 AS record_position FROM selected"
                        ],
                        ["s.value AS selected_value"],
                        ["LEFT JOIN selected s ON k.record_role='selected'"],
                        {"value": value},
                    ),
                )

            first, first_values = statement(
                parts("first private value"), dialect=dialect, maximum_rows=2
            )
            second, second_values = statement(
                parts("another private value"), dialect=dialect, maximum_rows=2
            )
            self.assertIs(first, second)
            self.assertEqual(_compiled_statement.cache_info().hits, 1)
            self.assertEqual(first_values["value"], "first private value")
            self.assertEqual(second_values["value"], "another private value")
            self.assertNotIn("private value", first)
            changed, _ = statement(parts("value"), dialect=dialect, maximum_rows=3)
            if dialect != "oracle":
                self.assertNotEqual(first, changed)
        _compiled_statement.cache_clear()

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

    def test_selector_roots_still_acquire_independent_canonical_witnesses(self):
        selectors = (
            {"operation_id": str(uuid4())},
            {"effect_id": str(uuid4())},
            {"custody_id": str(uuid4())},
            {"connection_id": "conn_" + uuid4().hex, "profile_id": "fixture"},
            {"authorization_id": str(uuid4()), "operation_id": str(uuid4())},
        )
        for dialect in ("sqlite", "postgresql", "mysql", "oracle", "sqlserver"):
            for selected in selectors:
                with self.subTest(dialect=dialect, selectors=tuple(selected)):
                    ctes, keys, _, _, _ = self.parts(dialect, **selected)
                    sql = " ".join((*ctes, *keys))
                    self.assertIn("root_keys AS", sql)
                    self.assertIn("root_events AS", sql)
                    self.assertIn("SELECT id FROM root_keys", sql)
                    self.assertIn("FROM root_events r WHERE", sql)
                    self.assertIn("'root_target' AS record_role", sql)
                    self.assertIn("canonical_tail AS", sql)

    def test_oracle_tail_probe_uses_one_bounded_ordered_apply_for_every_selector(self):
        # The former correlated IN/FETCH query held an Oracle renewal writer
        # long enough to exhaust both root leases during concurrent prompts.
        # This is a native plan-shape guard; live read-only parity covers the
        # same canonical rows, including the independent latest-event witness.
        selectors = (
            {"authorization_id": str(uuid4())},
            {"operation_id": str(uuid4())},
            {"connection_id": "conn_" + uuid4().hex, "profile_id": "fixture"},
        )
        for selected in selectors:
            with self.subTest(selector=tuple(selected)):
                ctes, _, _, _, _ = self.parts("oracle", **selected)
                tail = next(value for value in ctes if value.startswith("canonical_tail AS"))
                self.assertIn("FROM target t CROSS APPLY (SELECT id FROM events WHERE ", tail)
                self.assertIn("oauth_ceremony_authorization_id=t.authorization_id", tail)
                self.assertIn("ORDER BY sequence DESC FETCH FIRST 1 ROWS ONLY", tail)
                self.assertNotIn("JOIN events e ON e.id IN", tail)

    def test_oracle_graph_probes_keep_ordered_overflow_witnesses_without_correlated_in(self):
        ctes, _, _, _, _ = self.parts("oracle", authorization_id=str(uuid4()))
        expected = {
            "graph_connection_keys": ("ORDER BY sequence", 2),
            "graph_relation_keys": ("ORDER BY id", 3),
            "graph_participant_keys": ("ORDER BY position", 3),
        }
        for name, (ordering, count) in expected.items():
            with self.subTest(probe=name):
                statement = next(value for value in ctes if value.startswith(name + " AS"))
                self.assertIn("CROSS APPLY (SELECT ", statement)
                self.assertIn(f"{ordering} FETCH FIRST {count} ROWS ONLY", statement)
                self.assertNotIn(" IN (", statement)

    def test_redundant_root_target_record_is_not_hidden_by_set_deduplication(self):
        from branespace.data_layer.common.authorization_journal.ceremony.acquisition.current import (
            decode_current_records,
        )
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )

        auth = str(uuid4())
        records = (
            dict(
                record_role="state",
                record_key="1",
                record_position=None,
                marker_singleton=1,
                marker_version=1,
                marker_complete=1,
            ),
            dict(record_role="target", record_key=auth, record_position=None),
            dict(record_role="root_target", record_key=auth, record_position=None),
        )
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            decode_current_records(
                records,
                event=lambda _: self.fail("No event row supplied"),
                authorization_id=auth,
                parameters={"authorization_id": auth},
            )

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

    def test_unselected_tail_custody_requires_exact_authorization_and_event_type(self):
        from branespace.data_layer.common.authorization_journal.ceremony.acquisition.staged import (
            _projections,
        )
        from branespace.data_layer.common.authorization_journal.ceremony.projection import schema
        from branespace.data_layer.common.authorization_journal.ceremony.projection.custody import (
            CUSTODY_OBSERVED,
        )

        auth, event_id, custody_id = (str(uuid4()) for _ in range(3))
        part = self.parts("sqlite", authorization_id=auth)
        custody_keys = next(cte for cte in part[0] if cte.startswith("custody_keys AS"))
        head = {"p0_" + field: None for field in schema.COLUMNS[schema.HEAD]}
        head.update(record_role="p0", p0_authorization_id=auth, p0_last_event_id=event_id)
        statement, parameters = _projections(part, (head,), lambda name: ":" + name, "sqlite")
        with closing(sqlite3.connect(":memory:")) as db:
            db.row_factory = sqlite3.Row
            for table, columns in schema.COLUMNS.items():
                db.execute(f"CREATE TABLE {table}(" + ",".join(columns) + ")")
            db.execute(
                "CREATE TABLE events(id,event_type,payload_json,oauth_ceremony_subject_id,"
                "oauth_ceremony_authorization_id)"
            )
            db.execute("CREATE TABLE head(authorization_id,current_custody_id,last_event_id)")
            db.execute("CREATE TABLE owned_custody(custody_id)")
            db.execute("CREATE TABLE operations(prior_custody_id)")
            db.execute("INSERT INTO head VALUES (?,NULL,?)", (auth, event_id))
            db.execute(
                f"INSERT INTO {schema.CUSTODY}(custody_id,authorization_id) VALUES (?,?)",
                (custody_id, auth),
            )
            db.execute(
                "INSERT INTO events VALUES (?,?,?, ?,?)",
                (event_id, CUSTODY_OBSERVED, "{}", custody_id, auth),
            )

            def selected():
                direct = {
                    row[0]
                    for row in db.execute(
                        "WITH " + custody_keys + " SELECT custody_id FROM custody_keys"
                    )
                }
                staged = {
                    row["record_key"]
                    for row in db.execute(statement, parameters)
                    if row["record_role"] == "p4"
                }
                self.assertEqual(direct, staged)
                return direct

            self.assertEqual(selected(), {custody_id})
            for field, replacement in (
                ("oauth_ceremony_authorization_id", str(uuid4())),
                ("event_type", "unrelated.event"),
                ("id", str(uuid4())),
            ):
                with self.subTest(field=field):
                    original = db.execute(f"SELECT {field} FROM events").fetchone()[0]
                    db.execute(f"UPDATE events SET {field}=?", (replacement,))
                    self.assertEqual(selected(), set())
                    db.execute(f"UPDATE events SET {field}=?", (original,))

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


class SelectorRootParityTests(
    fold_fixture.refresh_fixture.fixture.OAuthDiscoveryScenario, unittest.TestCase
):
    initial = fold_fixture.CeremonyCurrentAcquisitionTests.initial
    refresh = fold_fixture.CeremonyCurrentAcquisitionTests.refresh
    _state = fold_fixture.CeremonyCurrentAcquisitionTests._state
    _refresh_ready = fold_fixture.CeremonyCurrentAcquisitionTests._refresh_ready
    _database = fold_fixture.CeremonyCurrentAcquisitionTests._database
    _load = fold_fixture.CeremonyCurrentAcquisitionTests._load

    def test_separate_actor_witnesses_match_complete_history_and_fail_closed(self):
        from branespace.data_layer.common.authorization_journal.ceremony.acquisition.actor_witnesses import (
            acquire_actor_witnesses,
        )
        from branespace.data_layer.common.authorization_journal.ceremony.acquisition.current import (
            decode_current_records,
        )
        from branespace.data_layer.sqlite.substrate.events.store import event_from_row
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
            OPERATION_RESERVED_EVENT,
        )

        previous, vault = self.initial()
        for _ in range(3):
            with self.network(
                (dict(access_token="actor.witness.fixture", token_type="Bearer", expires_in=3600),)
            ):
                previous = self.refresh(previous, vault)
        state, _ = self._state()
        db = self._database()
        db.execute("BEGIN")
        before = db.total_changes

        def separate(selected, fault=None):
            calls = []

            def read(sql, parameters, maximum):
                rows = tuple(dict(row) for row in db.execute(sql, parameters).fetchmany(maximum))
                calls.append(rows)
                if fault == "missing actor witness":
                    rows = tuple(
                        r for r in rows if r.get("event_event_type") != OPERATION_RESERVED_EVENT
                    )
                if len(calls) > 1:
                    if fault == "failed read":
                        raise RuntimeError("fixture acquisition failed")
                    if fault == "changed witness":
                        rows = tuple(dict(r, event_source="fixture.forged") for r in rows)
                return rows

            part = current_query_parts(**selected, bind=lambda name: ":" + name)
            records = acquire_actor_witnesses(
                part,
                read=read,
                event=event_from_row,
                bind=lambda name: ":" + name,
                dialect="sqlite",
            )
            self.assertEqual(len(calls), 2)
            return decode_current_records(
                records,
                event=event_from_row,
                authorization_id=selected.get("authorization_id"),
                parameters=part[4],
            )

        selectors = (
            {"authorization_id": previous.authorization_id},
            {"binding_digest": previous.pointer["binding_digest"]},
            {"operation_id": state.latest_operation_id},
        )
        for selected in selectors:
            with self.subTest(selector=tuple(selected)):
                actual, expected = separate(selected), self._load(db, **selected)
                self.assertEqual(actual[:2], expected[:2])
                for role in actual[2]:
                    self.assertCountEqual(actual[2][role], expected[2][role])
        for fault in ("missing actor witness", "changed witness", "failed read"):
            with (
                self.subTest(fault=fault),
                self.assertRaises(
                    RuntimeError if fault == "failed read" else AuthorizationCeremonyUnavailable
                ),
            ):
                separate(selectors[0], fault)
        self.assertEqual(db.total_changes, before)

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

    def _legacy_load(self, db, **selectors):
        """Execute the former target-union plan independently on the same facts."""
        from branespace.data_layer.common.authorization_journal.ceremony.acquisition.current import (
            decode_current_records,
        )
        from branespace.data_layer.sqlite.substrate.events.store import event_from_row

        ctes, keys, columns, joins, parameters = current_query_parts(
            **selectors, bind=lambda name: ":" + name
        )
        ctes = tuple(
            cte[:-1] + " UNION SELECT oauth_ceremony_authorization_id AS authorization_id "
            "FROM root_events WHERE oauth_ceremony_authorization_id IS NOT NULL)"
            if cte.startswith("target AS ")
            else cte
            for cte in ctes
        )
        keys = tuple(key for key in keys if "'root_target'" not in key)
        statement = (
            "WITH "
            + ",".join((*ctes, "selected_keys AS (" + " UNION ".join(keys) + ")"))
            + " SELECT "
            + ",".join(columns)
            + " FROM selected_keys k "
            + " ".join(joins)
            + " LIMIT 2049"
        )
        records = tuple(dict(row) for row in db.execute(statement, parameters))
        return decode_current_records(
            records,
            event=event_from_row,
            authorization_id=selectors.get("authorization_id"),
            parameters=parameters,
        )

    def test_independent_root_witnesses_match_old_plan_and_reject_corrupt_locators(self):
        from branespace.data_layer.common.authorization_journal.ceremony.projection import schema
        from branespace.data_layer.common.authorization_journal.ceremony.projection.codec import (
            encode_state,
        )
        from branespace.kernel.domain.substrate.json_values import to_json_compatible
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyUnavailable,
        )

        state, _ = self._refresh_ready()
        db = self._database()
        auth = state.authorization_event.payload["authorization_id"]
        head = encode_state(state)[schema.HEAD][auth]
        connection = {
            "connection_id": head["connection_id"],
            "profile_id": head["authorization_profile_id"],
        }
        operation = {"operation_id": state.latest_operation_id}
        selectors = (
            connection,
            operation,
            {"effect_id": next(reversed(state.effects[0]))},
            {"custody_id": state.current_custody_id},
        )
        for selected in selectors:
            with self.subTest(selector=tuple(selected)):
                self.assertEqual(self._load(db, **selected), self._legacy_load(db, **selected))

        duplicate = to_json_compatible(state.authorization_event.payload)
        duplicate["authorization_id"] = str(uuid4())
        corruptions = (
            (
                "missing head with canonical root present",
                f"DELETE FROM {schema.HEAD} WHERE authorization_id=?",
                (auth,),
                connection,
            ),
            (
                "missing operation locator with canonical root present",
                f"DELETE FROM {schema.OPERATION} WHERE operation_id=?",
                (state.latest_operation_id,),
                operation,
            ),
            (
                "wrong target identity",
                f"UPDATE {schema.OPERATION} SET authorization_id=? WHERE operation_id=?",
                (str(uuid4()), state.latest_operation_id),
                operation,
            ),
            (
                "duplicate connection root",
                "INSERT INTO events(id,event_type,actor_id,source,payload_json,created_at) "
                "SELECT ?,event_type,actor_id,source,?,created_at FROM events WHERE id=?",
                (str(uuid4()), json.dumps(duplicate), state.authorization_event.id),
                connection,
            ),
        )
        for name, statement, parameters, selected in corruptions:
            with self.subTest(corruption=name):
                db.execute("SAVEPOINT corrupt_locator")
                try:
                    db.execute(statement, parameters)
                    for load in (self._load, self._legacy_load):
                        with self.assertRaises(AuthorizationCeremonyUnavailable):
                            load(db, **selected)
                finally:
                    db.execute("ROLLBACK TO corrupt_locator")
                    db.execute("RELEASE corrupt_locator")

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
