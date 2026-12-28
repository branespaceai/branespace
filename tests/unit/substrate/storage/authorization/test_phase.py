"""Actual bounded SQL and pure decoding for OAuth phase composition."""

import hashlib
import json
import sqlite3
import unittest
from contextlib import nullcontext
from dataclasses import replace
from decimal import Decimal
from importlib import import_module
from threading import get_ident
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.data_layer.common.authorization_journal.phase import activation, queries, seed
from branespace.data_layer.common.transactions.admission import CurrentStorageObservation
from branespace.data_layer.common.transactions.phase import (
    StorageObservationPhase,
    _ClosedWriterExit,
    consume_closed_writer_exit,
    native_observation_phase,
)
from branespace.data_layer.sqlite.substrate.events.store import event_from_row
from branespace.kernel.domain.extensions.preparation_changes import ProfilePreparationChangeCursor
from branespace.kernel.domain.external_authorizations.registrations import ExternalRegistrationSlot
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreStoreIdentity,
)
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.connections.oauth._journals.selection_events import (
    SELECTION_EVENT_SOURCE,
    selection_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthClientRegistrationSelection,
)
from tests.contract.authorization.registrations.test_registration_selections import (
    selection_payload,
)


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
        from branespace.kernel.services.connections.oauth._authorization.refresh import (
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
        from branespace.data_layer.common.authorization_journal.phase import authority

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
        from branespace.data_layer.common.authorization_journal.phase import authority

        return authority.decode_current_authority_records(
            self.rows(subjects) if rows is None else rows,
            authority=self.scope,
            binding_digest=self.binding,
            new_subjects=self.subjects if subjects is None else subjects,
            event=event_from_row,
            dialect=dialect,
        )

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

        from branespace.data_layer.common.authorization_journal.phase import authority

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


class ClosedWriterExitTests(unittest.TestCase):
    def owner(self):
        connection = object()
        manager = SimpleNamespace(_connection=connection, _uncertain=False, _storage_phase=None)
        scope = SimpleNamespace(
            manager=manager, connection=connection, thread_id=get_ident(), outcome="active"
        )
        manager._scope = scope
        return manager, scope, _ClosedWriterExit(manager, scope)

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


class NativePhaseWitnessTests(unittest.TestCase):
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
