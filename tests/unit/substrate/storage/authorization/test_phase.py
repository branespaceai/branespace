"""Actual bounded SQL and pure decoding for OAuth phase composition."""

import hashlib
import json
import sqlite3
import unittest
from collections import Counter
from contextlib import nullcontext
from dataclasses import replace
from decimal import Decimal
from importlib import import_module
from threading import get_ident
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.data_layer.authorization_journal.ceremony.projection.access import ProjectionAccess
from branespace.data_layer.authorization_journal.phase import activation, queries, seed
from branespace.data_layer.sqlite.substrate.events.store import event_from_row
from branespace.data_layer.transactions.admission import CurrentStorageObservation
from branespace.data_layer.transactions.phase import (
    DeferredStorageSession,
    StorageObservationPhase,
    _ClosedWriterExit,
    consume_closed_writer_exit,
    native_observation_phase,
)
from branespace.kernel.domain.extensions.preparation_changes import ProfilePreparationChangeCursor
from branespace.kernel.domain.external_authorizations.registrations import ExternalRegistrationSlot
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthClientRegistrationSelection,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.selection_events import (
    SELECTION_EVENT_SOURCE,
    selection_event,
)
from tests.contract.authorization.registrations.test_registration_selections import (
    selection_payload,
)


class FixedAdmissionPreparationTests(unittest.TestCase):
    def test_failed_restriction_closes_reader_before_any_phase_and_never_retains_it(self):
        session, reader = Mock(), Mock()
        reader.restrict_to_current_admission.side_effect = RuntimeError(
            "synthetic restriction failure"
        )
        factory = Mock(return_value=reader)
        owner = DeferredStorageSession(
            session, acquire_current=lambda: None, confirmation_factory=factory
        )
        with self.assertRaises(RuntimeError), owner.admitted_read_with_completion():
            self.fail("An unrestricted reader admitted a storage phase")
        reader.close.assert_called_once()
        factory.assert_called_once()
        session.observation_phase.assert_not_called()
        self.assertIsNone(owner._current_confirmation)


class OraclePhaseCompositionTests(unittest.TestCase):
    """Exercise branch semantics locally; native Oracle also checks real LOBs."""

    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        self.db.executescript(
            "CREATE TABLE first_evidence(id TEXT,value BLOB);"
            "CREATE TABLE second_evidence(id TEXT,value TEXT);"
            "INSERT INTO first_evidence VALUES('a',X'0102'),('a',X'0304');"
            "INSERT INTO second_evidence VALUES('a','{\"value\":1}');"
        )
        self.parts = tuple(self.part(name) for name in ("first", "second"))

    @staticmethod
    def part(name):
        key = (
            f"SELECT '{name}_evidence' AS record_role,id AS record_key,"
            f"NULL AS record_position FROM {name}_rows"
        )
        return (
            [f"{name}_rows AS (SELECT * FROM {name}_evidence WHERE id=:{name}_id)"],
            [key, key],
            [f"{name}_row.value AS {name}_value"],
            [
                f"LEFT JOIN {name}_rows {name}_row ON "
                f"k.record_role='{name}_evidence' AND {name}_row.id=k.record_key"
            ],
            {name + "_id": "a"},
        )

    def rows(self, dialect):
        sql, parameters = queries.statement(self.parts, dialect=dialect)
        # Only the final row-limit spelling is native in these small fragments.
        sql = sql.replace(f"FETCH FIRST {queries.MAX_PHASE_ROWS + 1} ROWS ONLY", "")
        sql = sql.replace(
            "FETCH FIRST :closed_maximum_rows ROWS ONLY", "LIMIT :closed_maximum_rows"
        )
        sql = sql.replace(f"TOP ({queries.MAX_PHASE_ROWS + 1}) ", "")
        return tuple(dict(row) for row in self.db.execute(sql, parameters))

    def test_owner_branches_preserve_typed_values_duplicate_evidence_and_null_padding(self):
        expected, actual = self.rows("sqlite"), self.rows("oracle")
        self.assertEqual(len(actual), 3)
        self.assertEqual(
            Counter(tuple(sorted(row.items())) for row in actual),
            Counter(tuple(sorted(row.items())) for row in expected),
        )
        first = [row for row in actual if row["record_role"] == "first_evidence"]
        self.assertEqual({row["first_value"] for row in first}, {b"\x01\x02", b"\x03\x04"})
        self.assertTrue(all(row["second_value"] is None for row in first))

    def test_each_owner_keeps_its_joins_and_the_combined_overflow_bound(self):
        sql, parameters = queries.statement(self.parts, dialect="oracle")
        branches = sql.split(" UNION ALL ")
        self.assertEqual(len(branches), 2)
        self.assertNotIn("LEFT JOIN second_rows", branches[0])
        self.assertNotIn("LEFT JOIN first_rows", branches[1])
        self.assertTrue(sql.endswith("FETCH FIRST :closed_maximum_rows ROWS ONLY"))
        self.assertEqual(
            parameters,
            {"first_id": "a", "second_id": "a", "closed_maximum_rows": queries.MAX_PHASE_ROWS + 1},
        )

    def test_sqlserver_owner_branches_preserve_the_same_evidence_and_bound(self):
        expected, actual = self.rows("sqlite"), self.rows("sqlserver")
        self.assertEqual(
            Counter(tuple(sorted(row.items())) for row in actual),
            Counter(tuple(sorted(row.items())) for row in expected),
        )
        sql, _ = queries.statement(self.parts, dialect="sqlserver")
        branches = sql.split(" UNION ALL ")
        self.assertEqual(len(branches), 2)
        self.assertNotIn("LEFT JOIN second_rows", branches[0])
        self.assertNotIn("LEFT JOIN first_rows", branches[1])
        self.assertIn(f"SELECT TOP ({queries.MAX_PHASE_ROWS + 1}) * FROM (", sql)

    def test_locator_only_part_supplies_other_owners_without_an_empty_evidence_branch(self):
        first, second = self.parts
        support = (("locators AS (SELECT 'a' AS id)",), (), (), (), {})
        first = (
            ("first_rows AS (SELECT * FROM first_evidence WHERE id IN (SELECT id FROM locators))",),
            *first[1:],
        )
        self.parts = support, first, second
        expected = Counter(tuple(sorted(row.items())) for row in self.rows("sqlite"))
        for dialect in ("oracle", "sqlserver"):
            with self.subTest(dialect=dialect):
                actual = Counter(tuple(sorted(row.items())) for row in self.rows(dialect))
                self.assertEqual(actual, expected)

    def test_unaliased_exact_cursor_keys_inherit_the_closed_key_contract(self):
        first, second = self.parts
        cursor = (
            (),
            ("SELECT 'phase_cursor',id,0 FROM second_evidence",),
            ("pc.id AS phase_cursor_id",),
            ("LEFT JOIN second_evidence pc ON pc.id=k.record_key",),
            {},
        )
        self.parts = (first, second, cursor)
        actual = [row for row in self.rows("oracle") if row["record_role"] == "phase_cursor"]
        self.assertEqual(len(actual), 1)
        self.assertEqual(actual[0]["record_key"], "a")
        self.assertEqual(actual[0]["record_position"], 0)
        self.assertEqual(actual[0]["phase_cursor_id"], "a")

    def test_colliding_parameters_or_output_names_cannot_hide_an_owner(self):
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            queries.statement((self.parts[0], self.parts[0]), dialect="oracle")
        first, second = self.parts
        conflicting = (*second[:2], first[2], *second[3:])
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            queries.statement((first, conflicting), dialect="oracle")

    def test_combined_overflow_is_rejected_before_any_partial_evidence_is_released(self):
        self.db.execute("DELETE FROM first_evidence")
        self.db.executemany(
            "INSERT INTO first_evidence VALUES('a',?)",
            ((str(number),) for number in range(queries.MAX_PHASE_ROWS)),
        )
        access = ProjectionAccess(self.db, "sqlite", None)

        def read(sql, parameters, maximum):
            sql = sql.replace(
                "FETCH FIRST :closed_maximum_rows ROWS ONLY", "LIMIT :closed_maximum_rows"
            )
            sql = sql.replace(f"FETCH FIRST {maximum + 1} ROWS ONLY", f"LIMIT {maximum + 1}")
            return access.read(sql, parameters, maximum)

        actual = queries.acquire((self.parts[0],), read=read, dialect="oracle")
        self.assertEqual(len(actual), queries.MAX_PHASE_ROWS)
        self.db.execute("INSERT INTO first_evidence VALUES('a','overflow')")
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            queries.acquire((self.parts[0],), read=read, dialect="oracle")


class PhaseSelectionSeedTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        self.db.executescript(
            "CREATE TABLE approvals(selection_id TEXT);"
            "CREATE TABLE events(id TEXT PRIMARY KEY,sequence INTEGER UNIQUE,event_type TEXT,"
            "actor_id TEXT,source TEXT,payload_json TEXT,created_at TEXT,"
            "oauth_selection_id TEXT GENERATED ALWAYS AS(json_extract(payload_json,'$.selection_id')));"
            "CREATE INDEX selection_lookup ON events(oauth_selection_id,sequence);"
        )
        self.selection = OAuthClientRegistrationSelection(selection_payload())
        self.key = self.selection.payload["selection_id"]
        self.db.executemany("INSERT INTO approvals VALUES(?)", ((self.key,), (self.key,)))
        self.add_event(self.selection)

    def add_event(self, selection):
        kind, payload = selection_event(
            ExternalRegistrationSlot(selection.payload["slot_digest"]), selection
        )
        sequence = self.db.execute("SELECT coalesce(max(sequence),0)+1 FROM events").fetchone()[0]
        self.db.execute(
            "INSERT INTO events(id,sequence,event_type,actor_id,source,payload_json,created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (
                str(uuid4()),
                sequence,
                kind,
                "local.node.operator",
                SELECTION_EVENT_SOURCE,
                json.dumps(to_json_compatible(payload)),
                "2026-10-27T00:00:00Z",
            ),
        )

    def rows(self):
        statement, parameters = queries.statement(
            (seed.query_parts(dialect="sqlite"),), dialect="sqlite"
        )
        return tuple(dict(row) for row in self.db.execute(statement, parameters))

    def decode(self):
        return seed.decode_records(self.rows(), event=event_from_row)

    def test_exact_publication_is_read_once_for_repeated_approval(self):
        self.assertEqual(self.decode(), {self.key: self.selection})
        self.assertEqual(len(self.rows()), 1)

    def test_missing_or_duplicate_publication_fails_closed(self):
        self.add_event(self.selection)
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.decode()
        self.db.execute("DELETE FROM events")
        self.assertEqual(len(self.rows()), 1)
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.decode()

    def test_pure_decoder_rejects_changed_identity_provenance_and_schema(self):
        row = self.rows()[0]
        for change in (
            {"record_key": str(uuid4())},
            {"record_position": None},
            {"seed_actor_id": "untrusted"},
            {"seed_source": "untrusted"},
            {"seed_event_type": "untrusted"},
            {
                "seed_payload_json": json.dumps(
                    {**json.loads(row["seed_payload_json"]), "schema_version": 2}
                )
            },
        ):
            with (
                self.subTest(fields=tuple(change)),
                self.assertRaises(AuthorizationCeremonyUnavailable),
            ):
                seed.decode_records(({**row, **change},), event=event_from_row)

    def test_unrelated_publications_do_not_expand_query_work(self):
        def work():
            ticks = [0]

            def progress():
                ticks[0] += 1
                return 0

            self.db.set_progress_handler(progress, 1)
            try:
                self.assertEqual(self.decode(), {self.key: self.selection})
            finally:
                self.db.set_progress_handler(None, 0)
            return ticks[0]

        before = work()
        self.db.executemany(
            "INSERT INTO events(id,sequence,payload_json) VALUES(?,?,?)",
            (
                (str(uuid4()), number + 2, json.dumps({"selection_id": str(uuid4())}))
                for number in range(1000)
            ),
        )
        self.assertLessEqual(work(), before + 30)


class PhaseActivationTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        self.db.execute(
            "CREATE TABLE events(id TEXT PRIMARY KEY,sequence INTEGER,event_type TEXT,"
            "actor_id TEXT,source TEXT,payload_json TEXT,created_at TEXT)"
        )
        self.db.execute(
            "CREATE TABLE plugin_lifecycle(plugin_id TEXT PRIMARY KEY,name,version,state,source_root,"
            "manifest_path,installed_at,updated_at,activation_event_id,activation_event_sequence,"
            "activation_projection_complete)"
        )
        self.ids = ("ai.fixture.first", "ai.fixture.second")
        self.db.executemany(
            "INSERT INTO plugin_lifecycle VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                (
                    name,
                    name,
                    "1.0.0",
                    "enabled",
                    "/fixture",
                    "/fixture/plugin.json",
                    "2026-10-27T00:00:00Z",
                    "2026-10-27T00:00:00Z",
                    None,
                    0,
                    1,
                )
                for name in (*self.ids, "ai.fixture.unrelated")
            ),
        )

    def rows(self, plugin_ids=None):
        parts = activation.query_parts(
            self.ids if plugin_ids is None else plugin_ids,
            bind=lambda name: ":" + name,
            dialect="sqlite",
        )
        statement, parameters = queries.statement((parts,), dialect="sqlite")
        return tuple(dict(row) for row in self.db.execute(statement, parameters))

    def test_exact_scope_uses_existing_pure_fact_decoder(self):
        facts = activation.decode_records(self.rows(), plugin_ids=self.ids, dialect="sqlite")
        self.assertEqual(tuple(fact.lifecycle.plugin_id for fact in facts), self.ids)
        self.assertTrue(all(fact.activation_event is None for fact in facts))
        self.assertEqual(
            activation.decode_records(self.rows(()), plugin_ids=(), dialect="sqlite"), ()
        )

    def test_missing_duplicate_and_incomplete_facts_fail_closed(self):
        rows = self.rows()
        for changed in (
            rows[:1],
            rows + rows[:1],
            ({**rows[0], "activation_fact_activation_projection_complete": 0}, rows[1]),
            ({**rows[0], "activation_fact_plugin_id": "ai.fixture.foreign"}, rows[1]),
            ({**rows[0], "record_position": Decimal(1)}, rows[1]),
        ):
            with self.assertRaises(AuthorizationCeremonyUnavailable):
                activation.decode_records(changed, plugin_ids=self.ids, dialect="sqlite")
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            activation.decode_records(
                self.rows(("ai.fixture.absent",)),
                plugin_ids=("ai.fixture.absent",),
                dialect="sqlite",
            )

    def test_native_fragments_keep_full_plugin_identifiers_out_of_key_union(self):
        for dialect in ("sqlite", "postgresql", "oracle", "mysql", "sqlserver"):
            bind = (
                (lambda name: ":" + name)
                if dialect in {"sqlite", "oracle"}
                else (lambda name: "%(" + name + ")s")
            )
            with self.subTest(dialect=dialect):
                _, keys, _, _, parameters = activation.query_parts(
                    self.ids, bind=bind, dialect=dialect
                )
                self.assertTrue(
                    all("plugin_id" not in key and "plugin_key" not in key for key in keys)
                )
                if dialect == "mysql":
                    self.assertIn("CAST(activation_row AS SIGNED)", keys[0])
                self.assertEqual(set(parameters), {"activation_plugin_0", "activation_plugin_1"})
                with self.assertRaises(AuthorizationCeremonyUnavailable):
                    activation.query_parts(None, bind=bind, dialect=dialect)

    def test_native_pure_decoders_preserve_exact_hashed_plugin_identity(self):
        for dialect in ("postgresql", "oracle", "mysql", "sqlserver"):
            rows = self.rows()
            if dialect != "postgresql":
                rows = tuple(
                    {
                        **row,
                        "activation_fact_plugin_key": hashlib.sha256(
                            row["activation_fact_plugin_id"].encode("utf-8")
                        ).digest(),
                    }
                    for row in rows
                )
            with self.subTest(dialect=dialect):
                facts = activation.decode_records(rows, plugin_ids=self.ids, dialect=dialect)
                self.assertEqual(tuple(fact.lifecycle.plugin_id for fact in facts), self.ids)
                if dialect != "postgresql":
                    with self.assertRaises(AuthorizationCeremonyUnavailable):
                        activation.decode_records(
                            ({**rows[0], "activation_fact_plugin_key": bytes(32)}, rows[1]),
                            plugin_ids=self.ids,
                            dialect=dialect,
                        )

    def test_unrelated_plugin_inventory_does_not_expand_query_work(self):
        def work():
            ticks = [0]

            def progress():
                ticks[0] += 1
                return 0

            self.db.set_progress_handler(progress, 1)
            try:
                self.assertEqual(len(self.rows()), 2)
            finally:
                self.db.set_progress_handler(None, 0)
            return ticks[0]

        before = work()
        self.db.executemany(
            "INSERT INTO plugin_lifecycle(plugin_id) VALUES(?)",
            ((f"ai.fixture.other{number}",) for number in range(1000)),
        )
        self.assertLessEqual(work(), before + 30)


class PhaseRefreshAuthorityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.integration.extensions.authorization.lifecycle import test_ceremony_journal

        cls.fixture_type = test_ceremony_journal.CeremonyJournalTests
        cls.fixture_type.setUpClass()
        cls.addClassCleanup(cls.fixture_type.doClassCleanups)

    def setUp(self):
        from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
            SQLiteScopedPermissionGrantStore,
        )
        from branespace.kernel.domain.governance.scoped_permissions import (
            SCOPED_PERMISSION_EVENT_SOURCE,
            SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
        )
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh import (
            refresh_grant_key,
        )

        self.fixture = self.fixture_type()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.prepare()
        self.db = self.fixture.database
        self.scope = {"fixture": "exact current authority"}
        self.binding = "sha256:" + "7" * 64
        self.subjects = (str(uuid4()),)
        self.key = refresh_grant_key(self.scope)
        with self.fixture.transactions.transaction():
            SQLiteScopedPermissionGrantStore(self.db).grant(
                **self.key,
                authority_scope=self.scope,
                granted_by="local.node.operator",
            )
            self.granted = self.fixture.events.append(
                event_type=SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
                source=SCOPED_PERMISSION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=dict(self.key, authority_scope=self.scope),
            )

    def rows(self, subjects=None):
        from branespace.data_layer.authorization_journal.phase import authority

        parts = authority.current_authority_query_parts(
            authority=self.scope,
            binding_digest=self.binding,
            new_subjects=self.subjects if subjects is None else subjects,
            bind=lambda name: ":" + name,
            dialect="sqlite",
        )
        statement, parameters = queries.statement((parts,), dialect="sqlite")
        return tuple(dict(row) for row in self.db.execute(statement, parameters))

    def decode(self, rows=None, *, subjects=None, dialect="sqlite"):
        from branespace.data_layer.authorization_journal.phase import authority

        return authority.decode_current_authority_records(
            self.rows(subjects) if rows is None else rows,
            authority=self.scope,
            binding_digest=self.binding,
            new_subjects=self.subjects if subjects is None else subjects,
            event=event_from_row,
            dialect=dialect,
        )

    def test_one_exact_authority_acquisition_and_pure_grant_revision(self):
        records = self.rows()
        facts = self.decode(records)
        self.assertEqual(len(records), 1)
        self.assertEqual(facts.absent_subjects, frozenset(self.subjects))
        self.assertEqual(facts.binding_digest, self.binding)
        queries_seen = []
        self.db.set_trace_callback(queries_seen.append)
        try:
            self.assertEqual(facts.require_grant(authority=self.scope), self.granted.sequence)
            self.assertEqual(self.decode(records), facts)
        finally:
            self.db.set_trace_callback(None)
        self.assertEqual(queries_seen, [])

    def test_existing_subject_and_revocation_reject_current_authority(self):
        from branespace.kernel.domain.governance.scoped_permissions import (
            SCOPED_PERMISSION_EVENT_SOURCE,
            SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
        )
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyConflict,
        )

        with self.assertRaises(AuthorizationCeremonyConflict):
            self.decode(subjects=(self.fixture.operation.payload["operation_id"],))
        with self.fixture.transactions.transaction():
            self.fixture.events.append(
                event_type=SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
                source=SCOPED_PERMISSION_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=dict(self.key, authority_scope=self.scope),
            )
        with self.assertRaises(AuthorizationCeremonyConflict):
            self.decode()

    def test_current_recipient_denial_rejects_refresh_authority(self):
        from branespace.kernel.ports.external_authorizations.ceremonies import (
            AuthorizationCeremonyConflict,
        )

        with self.fixture.transactions.transaction():
            self.db.execute(
                "INSERT INTO oauth_recipient_rejections VALUES(?,?)",
                (self.binding, self.granted.id),
            )
        with self.assertRaises(AuthorizationCeremonyConflict):
            self.decode()

    def test_duplicate_scope_keys_and_oversized_identity_proof_fail_closed(self):
        row = self.rows()[0]
        duplicate = json.dumps(self.scope)[:-1] + ',"fixture":"exact current authority"}'
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.decode(({**row, "authority_grant_authority_scope_json": duplicate},))
        too_many = tuple(str(uuid4()) for _ in range(5))
        row.update({"authority_subject_" + str(index): None for index in range(5)})
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.decode((row,), subjects=too_many)

    def test_native_coordinate_hashes_match_existing_projection_owners(self):
        import importlib

        from branespace.data_layer.authorization_journal.phase import authority

        row = self.rows()[0]
        values = {
            "coordinate_key": tuple(self.key.values()),
            "caller_key": (self.key["caller_plugin_id"],),
            "capability_key": (self.key["capability_name"],),
            "scope_key": tuple(self.key[name] for name in authority._KEY_FIELDS[:3]),
        }
        for dialect in ("mysql", "oracle", "sqlserver"):
            module = importlib.import_module(
                f"branespace.data_layer.{dialect}.governance.permissions.projection"
            )
            indices = {name: module.coordinate_key(items) for name, items in values.items()}
            for name, items in values.items():
                self.assertEqual(authority._coordinate_key(dialect, items), indices[name])
            native = row | {"authority_index_" + name: value for name, value in indices.items()}
            with self.subTest(dialect=dialect):
                self.assertEqual(self.decode((native,), dialect=dialect).grant_event, self.granted)
                with self.assertRaises(AuthorizationCeremonyUnavailable):
                    self.decode(
                        (native | {"authority_index_coordinate_key": bytes(32)},), dialect=dialect
                    )

    def test_unrelated_grant_history_does_not_expand_authority_query_work(self):
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh import (
            refresh_grant_key,
        )

        def work():
            steps = [0]
            self.db.set_progress_handler(lambda: steps.__setitem__(0, steps[0] + 1) or 0, 1)
            try:
                self.assertEqual(self.decode().grant_event, self.granted)
            finally:
                self.db.set_progress_handler(None, 0)
            return steps[0]

        before = work()
        with self.fixture.transactions.transaction():
            for number in range(1000):
                scope = {"fixture": number}
                self.fixture.events.append(
                    event_type=self.granted.event_type,
                    source=self.granted.source,
                    actor_id=self.granted.actor_id,
                    payload=dict(refresh_grant_key(scope), authority_scope=scope),
                )
        self.assertLessEqual(work(), before + 30)


class ObservedHistorySessionTests(unittest.TestCase):
    """Exercise the real five adapter methods without giving them any SQL transport."""

    def setUp(self):
        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
        self.history = CoreHistoryAdmission(identity, identity.history_id)

    def sessions(self):
        adapters = (
            ("sqlite.agents.conversation_turns.composition", "SQLite"),
            ("postgresql.agents.composition.session", "PostgreSQL"),
            ("oracle.agents.composition.session", "Oracle"),
            ("mysql.agents.composition.session", "MySQL"),
            ("sqlserver.agents.composition.session", "SQLServer"),
        )
        for module, prefix in adapters:
            cls = getattr(
                import_module("branespace.data_layer." + module), prefix + "ConversationSession"
            )
            session = object.__new__(cls)
            session.transactions = SimpleNamespace(_storage_phase=None)
            session.history = SimpleNamespace(require_current=Mock(return_value=self.history))
            session._expected_history = self.history
            yield prefix, session

    def phase(self, session, *, scope=None, active=lambda: True):
        phase = StorageObservationPhase(
            session=session,
            scope=scope,
            observation=SimpleNamespace(history=self.history),
            observe=lambda: 0,
            active=active,
        )
        session.transactions._storage_phase = phase
        self.addCleanup(phase.close)
        return phase

    def test_outside_phase_delegates_and_preserves_rejection(self):
        for engine, session in self.sessions():
            with self.subTest(engine=engine):
                for expected in (self.history, None):
                    self.assertIs(session.require_observed_history(expected), self.history)
                    session.history.require_current.assert_called_with(expected)
                session.history.require_current.side_effect = CoreStorageUnavailable("unavailable")
                with self.assertRaises(CoreStorageUnavailable):
                    session.require_observed_history(self.history)

    def test_active_read_and_write_phases_use_exact_observation_without_sql(self):
        equal_pin = CoreHistoryAdmission(self.history.identity, self.history.history_id)
        for engine, session in self.sessions():
            for scope in (None, object()):
                with self.subTest(engine=engine, writer=scope is not None):
                    phase = self.phase(session, scope=scope)
                    self.assertIs(session.require_observed_history(equal_pin), self.history)
                    session.history.require_current.assert_not_called()
                    self.assertIs(session._expected_history, self.history)
                    self.assertIs(session.transactions._storage_phase, phase)

    def test_missing_or_foreign_pin_cannot_be_adopted_inside_phase(self):
        other = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "b" * 64)
        wrong = CoreHistoryAdmission(other, other.history_id)

        class EqualityImpostor:
            def __eq__(self, other):
                return True

        for engine, session in self.sessions():
            phase = self.phase(session)
            for expected in (None, wrong, EqualityImpostor()):
                with self.subTest(engine=engine, expected=type(expected).__name__):
                    with self.assertRaises(CoreStorageUnavailable):
                        session.require_observed_history(expected)
                    session.history.require_current.assert_not_called()
                    self.assertIs(session._expected_history, self.history)
                    self.assertIs(phase.observation.history, self.history)

    def test_foreign_closed_inactive_or_cross_thread_phase_cannot_be_reused(self):
        for invalid in ("foreign", "closed", "inactive", "cross_thread"):
            for engine, session in self.sessions():
                with self.subTest(engine=engine, invalid=invalid):
                    active = [True]
                    phase = self.phase(session, active=lambda active=active: active[0])
                    if invalid == "foreign":
                        phase.session = object()
                    elif invalid == "closed":
                        phase.close()
                    elif invalid == "inactive":
                        active[0] = False
                    else:
                        phase._thread = -1
                    with self.assertRaises(TransactionScopeError):
                        session.require_observed_history(self.history)
                    session.history.require_current.assert_not_called()


class ClosedWriterExitTests(unittest.TestCase):
    def owner(self):
        connection = object()
        manager = SimpleNamespace(_connection=connection, _uncertain=False, _storage_phase=None)
        scope = SimpleNamespace(
            manager=manager, connection=connection, thread_id=get_ident(), outcome="active"
        )
        manager._scope = scope
        return manager, scope, _ClosedWriterExit(manager, scope)

    def test_only_the_exact_sealed_and_closed_owner_can_replace_the_final_native_check(self):
        manager, scope, issuer = self.owner()
        self.assertFalse(consume_closed_writer_exit(manager, scope))
        issuer.seal(("native-transaction", 7))
        receipt = scope._closed_writer_exit
        with self.assertRaises(TransactionScopeError):
            consume_closed_writer_exit(manager, scope)
        scope._closed_writer_exit = receipt
        issuer.close()
        with self.assertRaises(TransactionScopeError):
            consume_closed_writer_exit(manager, scope)
        manager, scope, issuer = self.owner()
        issuer.seal(("native-transaction", 8))
        receipt = scope._closed_writer_exit
        issuer.close()
        self.assertTrue(consume_closed_writer_exit(manager, scope))
        self.assertFalse(consume_closed_writer_exit(manager, scope))
        scope._closed_writer_exit = receipt
        with self.assertRaises(TransactionScopeError):
            consume_closed_writer_exit(manager, scope)

    def test_copied_foreign_inactive_and_cross_thread_receipts_cannot_certify_exit(self):
        for changed in ("copied", "foreign", "inactive", "thread", "uncertain"):
            with self.subTest(changed=changed):
                manager, scope, issuer = self.owner()
                issuer.seal(("native-transaction", 7))
                issuer.close()
                if changed == "copied":
                    scope._closed_writer_exit = replace(scope._closed_writer_exit)
                elif changed == "foreign":
                    manager._scope = object()
                elif changed == "inactive":
                    scope.outcome = "committed"
                elif changed == "thread":
                    scope.thread_id = -1
                else:
                    manager._uncertain = True
                with self.assertRaises(TransactionScopeError):
                    consume_closed_writer_exit(manager, scope)

    def test_closed_only_session_never_releases_generic_callbacks_or_participants(self):
        session = Mock()
        owner = DeferredStorageSession(session)
        owner.restrict_to_oauth_refresh()
        with self.assertRaises(TransactionScopeError), owner.observation_phase(Mock(), Mock()):
            self.fail("Restricted owner released its raw session")
        session.observation_phase.assert_not_called()

    def test_used_generic_session_cannot_be_relabelled_as_closed_only(self):
        session = Mock()
        session.observation_phase.return_value = nullcontext((object(), "facts"))
        owner = DeferredStorageSession(session)
        with owner.observation_phase(Mock(), Mock()):
            pass
        with self.assertRaises(TransactionScopeError):
            owner.restrict_to_oauth_refresh()


class NativePhaseWitnessTests(unittest.TestCase):
    def test_missing_witness_cannot_match_a_supplied_empty_checkpoint(self):
        witness = Mock(return_value=0)
        phase = StorageObservationPhase(
            session=self.session, scope=None, observation=None, observe=witness, active=lambda: True
        )
        self.addCleanup(phase.close)
        witness.return_value = None
        with self.assertRaises(TransactionScopeError):
            phase.require_unchanged(None, (phase, None))

    def setUp(self):
        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
        history = CoreHistoryAdmission(identity, identity.history_id)
        self.observation = CurrentStorageObservation(
            history,
            None,
            ProfilePreparationChangeCursor(
                identity.store_id, identity.history_id, 0, None, None, None
            ),
        )
        self.version = 0
        self.witness = Mock(side_effect=lambda: self.version)
        self.scope = object()
        connection = object()
        self.transactions = SimpleNamespace(
            _scope=self.scope,
            _connection=connection,
            _storage_phase=None,
            _callback_witness=self.witness,
            _observation_witness=self.witness,
            require_active=Mock(),
        )
        self.session = SimpleNamespace(
            _connection=connection,
            transactions=self.transactions,
            _expected_revision=None,
            _expected_history=history,
            _idle_proof=None,
            _require_read_participants=Mock(),
        )

    def phase(self, *, writer=True, acquire=None):
        self.transactions._scope = self.scope if writer else None
        return native_observation_phase(
            self.session,
            acquire or (lambda scope: (self.observation, "facts")),
            lambda cursor: self.observation,
            writer=writer,
            boundary=lambda: nullcontext(self.scope if writer else None),
            read_active=lambda: True,
            write_active=self.transactions.require_active,
        )

    def test_writer_reuses_only_its_just_validated_acquisition_witness(self):
        for _ in range(2):
            self.witness.reset_mock()
            with self.phase() as (scope, facts):
                self.assertIs(scope, self.scope)
                self.assertEqual(facts, "facts")
                self.assertEqual(self.witness.call_count, 2)
            self.assertEqual(self.witness.call_count, 4)
            self.assertIsNone(self.transactions._storage_phase)
            self.version += 1

    def test_writer_cannot_omit_confirmation(self):
        boundary = Mock()
        with (
            self.assertRaises(TransactionScopeError),
            native_observation_phase(
                self.session,
                lambda scope: (self.observation, "facts"),
                None,
                writer=True,
                boundary=boundary,
                read_active=lambda: True,
                write_active=self.transactions.require_active,
            ),
        ):
            self.fail("unconfirmed writer admitted")
        boundary.assert_not_called()

    def test_read_phase_shares_acquisition_but_direct_constructor_checks_its_own(self):
        with self.phase(writer=False):
            self.assertEqual(self.witness.call_count, 2)
        self.assertEqual(self.witness.call_count, 3)
        self.witness.reset_mock()
        phase = StorageObservationPhase(
            session=self.session,
            scope=self.scope,
            observation=self.observation,
            observe=self.witness,
            active=lambda: True,
        )
        self.addCleanup(phase.close)
        self.witness.assert_called_once_with()

    def test_acquisition_mutation_and_later_unacknowledged_write_still_fail(self):
        def changed(scope):
            self.version += 1
            return self.observation, "facts"

        for writer in (False, True):
            with (
                self.subTest(writer=writer),
                self.assertRaises(TransactionScopeError),
                self.phase(writer=writer, acquire=changed),
            ):
                self.fail("Changed acquisition entered its body")
            self.assertIsNone(self.transactions._storage_phase)
            with self.assertRaises(TransactionScopeError), self.phase(writer=writer):
                self.version += 1
            self.assertIsNone(self.transactions._storage_phase)

    def test_callback_checkpoints_remain_fresh_after_acquisition(self):
        with self.assertRaises(TransactionScopeError), self.phase():
            phase = self.transactions._storage_phase
            checkpoint = phase.checkpoint(self.scope)
            self.version += 1
            with self.assertRaises(TransactionScopeError):
                phase.require_unchanged(self.scope, checkpoint)

    def test_checkpoints_reject_replaced_local_owners_before_querying(self):
        for writer in (False, True):
            for target, attribute in (
                (self.transactions, "_scope"),
                (self.transactions, "_connection"),
                (self.session, "_connection"),
                (self.session, "transactions"),
            ):
                with self.subTest(writer=writer, attribute=attribute), self.phase(writer=writer):
                    phase = self.transactions._storage_phase
                    before = phase.checkpoint(phase.scope)
                    self.witness.reset_mock()
                    with patch.object(target, attribute, object()):
                        with self.assertRaises(TransactionScopeError):
                            phase.checkpoint(phase.scope)
                        with self.assertRaises(TransactionScopeError):
                            phase.require_unchanged(phase.scope, before)
                        with self.assertRaises(TransactionScopeError):
                            phase.require_scope(phase.scope)
                        self.witness.assert_not_called()

    def test_writer_confirmation_cannot_change_the_owner_after_its_first_finish(self):
        def confirm(cursor):
            self.version += 1
            return self.observation

        with (
            self.assertRaises(TransactionScopeError),
            native_observation_phase(
                self.session,
                lambda scope: (self.observation, "facts"),
                confirm,
                writer=True,
                boundary=lambda: nullcontext(self.scope),
                read_active=lambda: True,
                write_active=self.transactions.require_active,
            ),
        ):
            pass
        self.assertIsNone(self.transactions._storage_phase)

    def test_writer_confirmation_rechecks_exact_participant_identity(self):
        self.session._require_read_participants.side_effect = [
            None,
            None,
            TransactionScopeError("changed participant"),
        ]
        with self.assertRaises(TransactionScopeError), self.phase():
            pass
        self.assertIsNone(self.transactions._storage_phase)


class RefreshConfirmationIssuanceTests(unittest.TestCase):
    def test_reader_rejects_unissued_or_replaced_native_routines_before_execution(self):
        from branespace.data_layer.authorization_journal.phase.acquisition import RefreshPhaseReader
        from branespace.data_layer.authorization_journal.phase.components import (
            RefreshPhaseComponents,
            components,
        )

        identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "a" * 64)
        session = SimpleNamespace(
            _expected_revision=None,
            _expected_history=CoreHistoryAdmission(identity, identity.history_id),
        )
        selected = components(dialect="sqlite")
        injected = Mock(side_effect=AssertionError("injected routine executed"))
        for forged in (
            replace(selected, storage_parts=injected),
            RefreshPhaseComponents("sqlite", injected, injected, injected),
        ):
            with (
                self.subTest(forged=type(forged)),
                self.assertRaises(AuthorizationCeremonyUnavailable),
            ):
                RefreshPhaseReader(session, forged)
        injected.assert_not_called()
        self.assertIs(RefreshPhaseReader(session, selected)._components, selected)

    def test_exact_but_unissued_confirmation_never_reaches_native_transport(self):
        from branespace.data_layer.authorization_journal.phase.acquisition import (
            ClosedRefreshConfirmationReader,
            RefreshPhaseConfirmation,
            RefreshPhaseReader,
        )
        from branespace.data_layer.authorization_journal.phase.components import components

        identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "a" * 64)
        session = SimpleNamespace(
            _expected_revision=None,
            _expected_history=CoreHistoryAdmission(identity, identity.history_id),
        )
        reader = RefreshPhaseReader(session, components(dialect="sqlite"))
        forged = RefreshPhaseConfirmation(reader, {}, None)
        transport = Mock()
        owner = ClosedRefreshConfirmationReader(transport)
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            owner.observe_phase(forged)
        transport.observe_phase.assert_not_called()
