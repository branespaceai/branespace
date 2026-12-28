"""Prompt-owned canonical configuration omits SQL without retaining authority."""

import json
import os
import sys
import unittest
from contextlib import nullcontext
from importlib import import_module
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.tools.preparation.observations import PreparationObservations
from branespace.data_layer.common.transactions.connections.leased_handles import LeaseConnection
from branespace.kernel.ports.external_authorizations.selections import (
    RegistrationSelectionUnavailable,
)
from tests.integration.extensions.authorization.registration_storage.fixture import runtime, storage
from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
    REVIEW,
    SelectionFixture,
)
from tests.integration.substrate.restore.mysql import test_authorization_contracts as mysql
from tests.integration.substrate.restore.oracle import test_authorization_contracts as oracle
from tests.integration.substrate.restore.sqlserver import test_authorization_contracts as sqlserver
from tests.support.extensions.catalog_graph import write_graph_fixture


class SelectionProvenanceContract(SelectionFixture):
    def prepare_selection(self):
        commands, query, arguments = self.custom()
        with patch(REVIEW, return_value=True):
            self.registration = commands.register_from_controlling_terminal(**arguments)
        self.selected = self.select(query=query)
        self._graph_code = self.selection_module().read_registration_graph.__code__

    def selection_module(self):
        path = (
            "sqlite.governance.connections.oauth_registration_selections"
            if self.dialect == "sqlite"
            else self.dialect + ".tools.registration_selections"
        )
        return import_module("branespace.data_layer." + path)

    def owner(self):
        return PreparationObservations(
            provider=self.provider,
            history=self.provider.expected_history,
            require_local=lambda: None,
        )

    def acquire(self, owner, *, current=False, paired=False):
        statements = []
        graphs = []
        original = LeaseConnection._invoke_native
        previous = sys.getprofile()

        def profile(frame, event, argument):
            if event == "call" and frame.f_code is self._graph_code:
                graphs.append(True)
            if previous is not None:
                previous(frame, event, argument)

        def capture(handle, call, *args, **kwargs):
            if (
                getattr(call, "__name__", "") in ("execute", "executemany", "executescript")
                and args
                and type(args[0]) is str
                and args[0].lstrip().upper().startswith(("SELECT", "WITH"))
            ):
                statements.append(args[0])
            return original(handle, call, *args, **kwargs)

        with owner.stage() as stage:
            proof = stage.session.observe_prompt_reads(dependency="authorization")
            registrations = stage.session.registration_store(
                require_origin_current=self.deny_admission
            )
            selections = stage.session.registration_selection_store(
                require_choice_current=self.deny_admission
            )
            sys.setprofile(profile)
            try:
                with (
                    patch.object(LeaseConnection, "_invoke_native", capture)
                    if self.dialect == "sqlite"
                    else nullcontext()
                ):
                    if paired:
                        result = selections.get_current_with_registration(
                            registration_slot_digest=self.registration.payload["slot_digest"],
                            selection_slot_digest=self.selected.payload["slot_digest"],
                        )
                    elif current:
                        result = (
                            registrations.get_current(self.registration.payload["slot_digest"]),
                            selections.get_current(self.selected.payload["slot_digest"]),
                        )
                    else:
                        result = (
                            registrations.get_registration(
                                self.registration.payload["registration_id"]
                            ),
                            selections.get_selection(self.selected.payload["selection_id"]),
                        )
            finally:
                sys.setprofile(previous)
        return result, statements, len(graphs), proof is not None

    def assert_warm(self, acquisition):
        _, statements, graphs, proof = acquisition
        # A native adapter without protected proof must run the original reader.
        self.assertEqual(graphs == 0, proof)
        if self.dialect == "sqlite":
            self.assertEqual(statements, [])

    def corrupt_selection(self, writer):
        table = "[__core__].branes" if self.dialect == "sqlserver" else "branes"
        write_graph_fixture(
            writer,
            f"UPDATE {table} SET brane_type=? WHERE id=?",
            ("fixture.invalid.selection", self.selected.payload["selection_id"]),
        )

    def test_committed_local_graph_change_invalidates_historical_provenance(self):
        with self.owner() as owner:
            self.acquire(owner)
            self.assert_warm(self.acquire(owner))
            with self.provider.session() as writer, writer.transaction():
                self.corrupt_selection(writer)
            with self.assertRaises(RegistrationSelectionUnavailable):
                self.acquire(owner)

    def advance_parent(self, *, select=True):
        registration = type(self.registration)(
            dict(self.registration.payload)
            | {
                "registration_id": str(uuid4()),
            }
        )
        with self.provider.session() as writer, writer.transaction() as scope:
            registrations = writer.registration_store(require_origin_current=lambda *_: None)
            registrations.publish(
                scope=scope,
                expected=registrations.get_slot(registration.payload["slot_digest"]),
                registration=registration,
                actor_id="local.node.operator",
            )
            self.registration = registration
            if select:
                selection = type(self.selected)(
                    dict(self.selected.payload)
                    | {
                        "selection_id": str(uuid4()),
                        "revision": self.selected.payload["revision"] + 1,
                        "registration_id": registration.payload["registration_id"],
                        "registration_record_digest": registration.digest,
                    }
                )
                selections = writer.registration_selection_store(
                    require_choice_current=lambda *_: None
                )
                selections.publish(
                    scope=scope,
                    expected=selections.get_slot(selection.payload["slot_digest"]),
                    selection=selection,
                )
                self.selected = selection

    def test_parent_audit_keeps_all_publications_across_physical_batches(self):
        selected = [self.selected]
        for _ in range(4):
            self.advance_parent()
            selected.append(self.selected)
        with (
            self.provider.session(readonly=True) as reader,
            reader.read_snapshot(),
            patch(
                "branespace.data_layer.common.authorization_journal.source.selection_history._BATCH",
                2,
            ),
        ):
            store = reader.registration_selection_store(require_choice_current=self.deny_admission)
            self.assertEqual(store.audit(self.selected.payload["slot_digest"]).revision, 5)
            for record in selected:
                self.assertEqual(store.get_selection(record.payload["selection_id"]), record)

    def test_foreign_slot_duplicate_publication_cannot_hide_from_audit(self):
        with self.provider.session() as writer, writer.transaction():
            store = writer.registration_selection_store(require_choice_current=self.deny_admission)
            fact = store._publication(self.selected.payload["selection_id"])
            writer.events.append(
                event_type=fact.event_type,
                source=fact.source,
                actor_id=fact.actor_id,
                payload=dict(fact.payload) | {"slot_digest": "sha256:" + "a" * 64},
            )
            with self.assertRaises(RegistrationSelectionUnavailable):
                store.audit(self.selected.payload["slot_digest"])


class SelectionProvenanceTests(SelectionProvenanceContract, unittest.TestCase):
    dialect = "sqlite"
    reopen = runtime.SQLiteRuntimeStorageTests.reopen

    def setUp(self):
        self.sqlite_setup()
        self.prepare_selection()


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSelectionProvenanceTests(SelectionProvenanceContract, unittest.TestCase):
    dialect = "postgresql"
    reopen = storage.PostgreSQLConversationStorageTests.reopen

    def setUp(self):
        self.postgres_setup()
        self.prepare_selection()

    def test_foreign_slot_duplicate_publication_cannot_hide_from_audit(self):
        from psycopg.errors import UniqueViolation

        from branespace.data_layer.common.authorization_journal.source import selection_history
        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.tools.registration_selections import (
            PostgreSQLAuthorizationRegistrationSelectionStore,
        )
        from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
        from branespace.kernel.domain.substrate.json_values import to_json_compatible

        selection_id, slot = (
            self.selected.payload[name] for name in ("selection_id", "slot_digest")
        )
        with self.provider.session(readonly=True) as reader, reader.read_snapshot():
            store = reader.registration_selection_store(require_choice_current=self.deny_admission)
            original = store._publication(selection_id)
            expected = store.audit(slot)
        foreign_slot, duplicate_id = "sha256:" + "a" * 64, str(uuid4())
        self.assertNotEqual(slot, foreign_slot)
        statement = "INSERT INTO events (id,event_type,actor_id,source,payload_json) VALUES (%s,%s,%s,%s,%s)"
        parameters = (
            duplicate_id,
            original.event_type,
            original.actor_id,
            original.source,
            json.dumps(to_json_compatible(dict(original.payload) | {"slot_digest": foreign_slot})),
        )
        index_query = (
            "SELECT indexrelid::text AS identity,indisunique FROM pg_index "
            "WHERE indexrelid='external_authorization_selection_identity'::regclass"
        )
        with open_connection(self.native_operator_destination) as database:
            index = database.execute(index_query).fetchone()
            self.assertIsNotNone(index)
            self.assertIs(index["indisunique"], True)
            # PostgreSQL prevents this corruption at INSERT, independently of
            # the changed slot. Preserve that native protection as an assertion.
            with (
                database.transaction(force_rollback=True),
                self.assertRaises(UniqueViolation) as rejected,
            ):
                database.execute(statement, parameters)
            self.assertEqual(
                rejected.exception.diag.constraint_name, "external_authorization_selection_identity"
            )
            # Only this disposable operator transaction may bypass the index.
            # The real audit reads its uncommitted duplicate on the same native
            # connection, with no retained owner or altered permission verdict.
            with database.transaction(force_rollback=True):
                database.execute("DROP INDEX external_authorization_selection_identity")
                database.execute(statement, parameters)
                rows = database.execute(
                    "SELECT id,oauth_slot_digest FROM events WHERE oauth_selection_id=%s ORDER BY sequence",
                    (selection_id,),
                ).fetchall()
                self.assertEqual(
                    [(row["id"], row["oauth_slot_digest"]) for row in rows],
                    [(original.id, slot), (duplicate_id, foreign_slot)],
                )
                store = PostgreSQLAuthorizationRegistrationSelectionStore(
                    database,
                    transactions=PostgreSQLUnitOfWork(database),
                    require_choice_current=self.deny_admission,
                )
                reached, previous = [], sys.gettrace()
                code = selection_history.publications.__code__

                def observe(frame, event, argument):
                    if (
                        frame.f_code is code
                        and event == "exception"
                        and argument[0] is RegistrationSelectionUnavailable
                    ):
                        values = frame.f_locals
                        key = values["key"]
                        reached.append(
                            (
                                key,
                                values["raw"]["id"],
                                getattr(values["result"].get(key), "id", None),
                            )
                        )
                    if previous is not None:
                        previous(frame, event, argument)
                    return observe

                sys.settrace(observe)
                try:
                    with self.assertRaises(RegistrationSelectionUnavailable):
                        store.audit(slot)
                finally:
                    sys.settrace(previous)
                self.assertEqual(reached, [(selection_id, duplicate_id, original.id)])
            # PostgreSQL rolls back the DDL and corrupt event together. Check
            # the same index identity, then reopen the normal selected reader.
            self.assertEqual(database.execute(index_query).fetchone(), index)
        with self.provider.session(readonly=True) as reader, reader.read_snapshot():
            store = reader.registration_selection_store(require_choice_current=self.deny_admission)
            self.assertEqual(store._publication(selection_id), original)
            self.assertEqual(store.audit(slot), expected)


class MySQLSelectionProvenanceTests(SelectionProvenanceContract, mysql._MySQLAuthorizationFixture):
    dialect = "mysql"

    def setUp(self):
        super().setUp()
        self.prepare_selection()


class OracleSelectionProvenanceTests(
    SelectionProvenanceContract, oracle._OracleAuthorizationFixture
):
    dialect = "oracle"

    def setUp(self):
        super().setUp()
        self.prepare_selection()


class SQLServerSelectionProvenanceTests(
    SelectionProvenanceContract, sqlserver._SQLServerAuthorizationFixture
):
    dialect = "sqlserver"

    def setUp(self):
        super().setUp()
        self.prepare_selection()
