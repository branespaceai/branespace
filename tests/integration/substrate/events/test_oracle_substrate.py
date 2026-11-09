"""Native Oracle ledger/graph contracts, using an explicitly disposable fixture.

BRANESPACE_TEST_ORACLE_FIXTURE names a private directory with ready.json
(loopback port and service_name) and credentials.json (disposable SYS password).
Each run creates its own owner/runtime users and drops only those exact users.
No Oracle startup-provider eligibility is implied by this substrate slice.
"""

from __future__ import annotations

import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.substrate.branes import RelationParticipant
from branespace.kernel.domain.substrate.events import EventValidationError
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionCommitOutcomeUnknownError,
    TransactionError,
    TransactionRollbackOutcomeUnknownError,
    TransactionScopeError,
)
from tests.support.substrate.oracle import (
    ORACLE_AVAILABLE,
    ORACLE_REQUIRED,
    OracleFixture,
    oracledb,
)


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleSubstrateTests(OracleFixture, unittest.TestCase):
    def append(self, session, payload=None, *, event_type=None):
        return session.events.append(
            event_type=event_type or "test.oracle." + str(uuid4()),
            actor_id=None,
            source="test.oracle",
            payload=payload or {},
        )

    def test_kernel_graph_commands_survive_fresh_native_connections(self):
        with self.session() as session:
            first = session.service.create_brane(brane_type="core.message", actor_id=None)
            second = session.service.create_brane(brane_type="core.artifact", actor_id=None)
            relation = session.service.create_relation(
                relation_type="derived_from",
                actor_id="principal.local",
                participants=(
                    RelationParticipant("source", "brane", first.id, 1),
                    RelationParticipant("output", "brane", second.id, 2),
                ),
            )
        with self.session() as reader, reader.transactions.read_snapshot():
            self.assertEqual(reader.branes.get_brane(first.id), first)
            self.assertEqual(reader.relations.get_relation(relation.id), relation)
            self.assertEqual(reader.relations.list_relations_for_brane(first.id), (relation,))
            self.assertEqual(
                reader.relations.find_relation_by_type_and_participants(
                    relation_type=relation.relation_type, participants=relation.participants
                ),
                relation,
            )
            self.assertEqual(
                reader.events.get_event(first.source_event_id).payload["brane_id"], first.id
            )

    def test_event_and_projection_rollback_together(self):
        with self.session() as session:
            with self.assertRaises(LookupError), session.transactions.transaction() as scope:
                brane = session.service.create_brane_in_current_transaction(
                    scope=scope, brane_type="fixture.rollback", actor_id=None
                )
                raise LookupError("reject the whole command")
            session.transactions.require_rolled_back(scope)
        with self.session() as reader, reader.transactions.read_snapshot():
            self.assertIsNone(reader.events.get_event(brane.source_event_id))
            self.assertIsNone(reader.branes.get_brane(brane.id))

    def test_rejected_relation_restores_savepoint_when_outer_command_continues(self):
        with self.session() as session, session.transactions.transaction():
            event = self.append(session)
            missing = str(uuid4())
            with self.assertRaises(oracledb.Error):
                session.relations.create_relation(
                    relation_id=missing,
                    relation_type="fixture.invalid",
                    source_event_id=event.id,
                    participants=(
                        RelationParticipant("one", "event", event.id, 1),
                        RelationParticipant("two", "brane", str(uuid4()), 2),
                    ),
                )
            self.assertIsNone(session.relations.get_relation(missing))
            after = self.append(session)
        with self.session() as reader:
            self.assertEqual(reader.events.get_event(after.id), after)
            self.assertIsNone(reader.relations.get_relation(missing))

    def test_bounded_participant_batches_preserve_rows_and_fragment_rollback(self):
        from branespace.data_layer.oracle.database import statements

        participants = tuple(RelationParticipant("member", "event", str(uuid4()), index + 1)
                             for index in range(101))
        with self.session() as session, session.transactions.transaction():
            event = self.append(session)
            with patch.object(statements, "execute", wraps=statements.execute) as submitted:
                relation = session.relations.create_relation(
                    relation_id=str(uuid4()), relation_type="fixture.batched",
                    source_event_id=event.id, participants=participants, weight=.25, schema_version=2,
                )
            batches = [call for call in submitted.call_args_list
                       if call.args[1].startswith("INSERT INTO relation_participants ")]
            self.assertEqual(len(batches), 2)
            self.assertEqual(session.relations.get_relation(relation.id), relation)
            failed_id = str(uuid4())
            invalid = participants[:100] + (RelationParticipant("missing", "brane", str(uuid4()), 101),)
            with self.assertRaises(oracledb.Error):
                session.relations.create_relation(
                    relation_id=failed_id, relation_type="fixture.batched.failure",
                    source_event_id=event.id, participants=invalid,
                )
            self.assertIsNone(session.relations.get_relation(failed_id))
            with session.connection.cursor() as cursor:
                cursor.execute("SELECT COUNT(*) FROM relation_participants WHERE relation_id=:id",
                               id=failed_id)
                self.assertEqual(cursor.fetchone()[0], 0)
            after = self.append(session)
        with self.session() as reader, reader.transactions.read_snapshot():
            self.assertEqual(reader.relations.get_relation(relation.id), relation)
            self.assertEqual(relation.participants, participants)
            self.assertEqual((relation.weight, relation.schema_version), (.25, 2))
            self.assertEqual(reader.events.get_event(after.id), after)
            self.assertIsNone(reader.relations.get_relation(failed_id))

    def test_append_only_is_enforced_natively_and_runtime_has_no_ddl(self):
        with self.session() as session, session.transactions.transaction():
            event = self.append(session)
        with self.session(owner=True) as session, session.transactions.transaction():
            for statement in (
                "UPDATE events SET source='changed' WHERE id=:id",
                "DELETE FROM events WHERE id=:id",
            ):
                with (
                    session.connection.cursor() as cursor,
                    self.assertRaises(oracledb.Error) as captured,
                ):
                    cursor.execute(statement, id=event.id)
                self.assertEqual(captured.exception.args[0].code, 20002)
        with self.session() as session:
            for statement in (
                "TRUNCATE TABLE events",
                "ALTER TABLE events ADD forbidden NUMBER",
                "CREATE TABLE forbidden (id NUMBER)",
                "DROP TABLE events",
            ):
                with session.connection.cursor() as cursor, self.assertRaises(oracledb.Error):
                    cursor.execute(statement)
            self.assertEqual(session.events.get_event(event.id), event)

    def test_contended_writer_never_enters_body_and_resumes_after_release(self):
        with self.session() as holder, holder.transactions.transaction():
            first = self.append(holder)
            with (
                self.session() as waiting,
                self.assertRaises(TransactionAdmissionBusy),
                waiting.transactions.transaction(defer_unstarted=True),
            ):
                self.fail("contention entered the caller body")
            with self.session() as reader, reader.transactions.read_snapshot():
                self.assertIsNone(reader.events.get_event(first.id))
                self.assertLess(reader.events.head_sequence(), first.sequence)
        with self.session() as writer, writer.transactions.transaction():
            second = self.append(writer)
            self.assertGreater(second.sequence, first.sequence)
        with self.session() as reader:
            self.assertEqual(reader.events.get_event_at_sequence(first.sequence), first)
            self.assertEqual(reader.events.get_event_at_sequence(second.sequence), second)

    def test_multiple_queries_retain_one_snapshot_across_another_commit(self):
        with self.session() as reader, reader.transactions.read_snapshot():
            head = reader.events.head_sequence()
            with self.session() as writer:
                brane = writer.service.create_brane(brane_type="fixture.snapshot", actor_id=None)
            self.assertEqual(reader.events.head_sequence(), head)
            self.assertIsNone(reader.events.get_event(brane.source_event_id))
            self.assertIsNone(reader.branes.get_brane(brane.id))
        with self.session() as reader, reader.transactions.read_snapshot():
            self.assertEqual(reader.branes.get_brane(brane.id), brane)

    def test_lost_commit_acknowledgement_is_unknown_without_replaying(self):
        with self.session(lost="commit") as session:
            with (
                self.assertRaises(TransactionCommitOutcomeUnknownError),
                session.transactions.transaction() as scope,
            ):
                event = self.append(session)
            with self.assertRaises(TransactionScopeError):
                session.transactions.require_rolled_back(scope)
            with self.assertRaises(TransactionError), session.transactions.transaction():
                self.fail("uncertain connection reused")
        with self.session() as reader:
            self.assertEqual(reader.events.get_event(event.id), event)
            self.assertEqual(
                reader.events.list_events_by_type(event_types=(event.event_type,)), (event,)
            )

    def test_lost_rollback_acknowledgement_is_not_confirmed_abort(self):
        with self.session(lost="rollback") as session:
            with (
                self.assertRaises(TransactionRollbackOutcomeUnknownError),
                session.transactions.transaction() as scope,
            ):
                event = self.append(session)
                raise LookupError("synthetic body failure")
            with self.assertRaises(TransactionScopeError):
                session.transactions.require_rolled_back(scope)
        with self.session() as reader:
            self.assertIsNone(reader.events.get_event(event.id))

    def test_scope_rejects_foreign_connection_thread_and_completed_use(self):
        with self.session() as first, self.session() as second:
            with first.transactions.transaction() as scope:
                with self.assertRaises(TransactionScopeError):
                    second.transactions.require_active(scope)
                with self.assertRaises(TransactionScopeError):
                    first.transactions.require_active_for_connection(
                        scope, connection=second.connection
                    )
                with (
                    ThreadPoolExecutor(max_workers=1) as workers,
                    self.assertRaises(TransactionScopeError),
                ):
                    workers.submit(first.transactions.require_active, scope).result(timeout=2)
            with self.assertRaises(TransactionScopeError):
                first.transactions.require_active(scope)

    def test_readonly_snapshot_rejects_native_mutation_and_nested_transactions(self):
        with self.session() as session, session.transactions.read_snapshot():
            with self.assertRaises(TransactionError), session.transactions.transaction():
                self.fail("nested writer entered")
            with session.connection.cursor() as cursor, self.assertRaises(oracledb.Error):
                cursor.execute(
                    "INSERT INTO events (id,event_type,source,payload_json) "
                    "VALUES (:id,'test.readonly','test','{}')",
                    id=str(uuid4()),
                )

    def test_json_string_correlations_filter_before_limit(self):
        kind, identity = "test.correlated." + str(uuid4()), "Abé" + str(uuid4())
        with self.session() as session, session.transactions.transaction():
            for value in (identity.lower(), 123, None, [identity], {"nested": identity}, True):
                self.append(session, {"run_id": value}, event_type=kind)
            wanted = self.append(
                session, {"run_id": identity, "operation_id": "operation"}, event_type=kind
            )
        with self.session() as reader, reader.transactions.read_snapshot():
            self.assertEqual(
                reader.events.list_events_by_type(event_types=(kind,), run_id=identity, limit=1),
                (wanted,),
            )
            self.assertEqual(
                reader.events.list_events_for_run_by_type(
                    run_id=identity, event_type=kind, operation_id="operation", limit=1
                ),
                (wanted,),
            )
            self.assertEqual(
                reader.events.list_events_for_job_or_run(job_id=str(uuid4()), run_id=identity),
                (wanted,),
            )
            self.assertEqual(reader.events.list_events_by_type(event_types=()), ())

    def test_json_text_preserves_empty_values_unicode_and_large_payloads(self):
        payload = {"empty": "", "null": None, "unicode": "é🙂東京", "large": "α" * 33000}
        with self.session() as session, session.transactions.transaction():
            event = self.append(session, payload)
        with self.session() as reader:
            self.assertEqual(reader.events.get_event(event.id), event)
            self.assertEqual(
                reader.events.read_results_after(after_sequence=event.sequence - 1, limit=1)[
                    0
                ].event,
                event,
            )

    def test_duplicate_keys_remain_visible_to_canonical_validation(self):
        event_id = str(uuid4())
        with (
            self.session() as session,
            session.transactions.transaction(),
            session.connection.cursor() as cursor,
        ):
            cursor.execute(
                "INSERT INTO events (id,event_type,source,payload_json) "
                "VALUES (:id,'test.ambiguous','test',:payload)",
                id=event_id,
                payload='{"private":"one","private":"two"}',
            )
            cursor.execute("SELECT sequence FROM events WHERE id=:id", id=event_id)
            sequence = cursor.fetchone()[0]
        with self.session() as reader:
            with self.assertRaises(EventValidationError) as captured:
                reader.events.get_event(event_id)
            self.assertIsNone(captured.exception.__context__)
            diagnostic = reader.events.read_results_after(after_sequence=sequence - 1, limit=1)[0]
            self.assertIsNone(diagnostic.event)
            self.assertEqual(diagnostic.error, "payload must decode from valid JSON.")

    def test_cached_event_queries_keep_each_raw_json_value(self):
        kind = "test.cached-json." + str(uuid4())
        created = []
        with self.session() as session, session.transactions.transaction():
            for index in range(36):
                payload = {
                    "index": index,
                    "identity": str(uuid4()),
                    "text": "é🙂" * (1, 300, 17000)[index % 3],
                    "empty": "",
                    "null": None,
                }
                event = self.append(session, payload, event_type=kind)
                created.append(event)
                self.assertEqual(event.payload, payload)
                self.assertEqual(session.events.get_event(created[0].id), created[0])
                self.assertEqual(session.events.get_event(event.id), event)
            self.assertEqual(
                session.events.list_events_by_type(event_types=(kind,)), tuple(created)
            )
        with self.session() as session:
            for event in reversed(created):
                self.assertEqual(session.events.get_event(event.id), event)

    def test_empty_cached_lookup_preserves_raw_json_after_insert(self):
        from branespace.data_layer.oracle.database.statements import execute, row

        event_id = str(uuid4())
        statement = "SELECT * FROM events WHERE id=:id"
        payload = '{"ordinary":"first","ordinary":"second"}'
        with self.session() as session, session.transactions.transaction():
            self.assertIsNone(row(session.connection, statement, {"id": event_id}))
            execute(
                session.connection,
                "INSERT INTO events (id,event_type,source,payload_json) "
                "VALUES (:id,'test.cached-json','test',:payload)",
                {"id": event_id, "payload": payload},
            )
            for _ in range(3):
                self.assertEqual(
                    row(session.connection, statement, {"id": event_id})["payload_json"], payload
                )

    def test_relation_inventory_and_adjacency_keep_complete_ordered_participants(self):
        kind = "test.graph." + str(uuid4())
        anchor = str(uuid4())
        with self.session() as session, session.transactions.transaction():
            event = self.append(session)
            created = []
            for _ in range(3):
                created.append(
                    session.relations.create_relation(
                        relation_id=str(uuid4()),
                        relation_type=kind,
                        source_event_id=event.id,
                        participants=(
                            RelationParticipant("anchor", "event", anchor, 1),
                            RelationParticipant("peer", "event", str(uuid4()), 2),
                        ),
                    )
                )
        expected = tuple(sorted(created, key=lambda x: (x.created_at, x.id)))
        with self.session() as reader, reader.transactions.read_snapshot():
            self.assertEqual(
                reader.relations.list_relations_for_target_by_types(
                    target_type="event", target_id=anchor, relation_types=(kind,), limit=10
                ),
                expected,
            )
            self.assertEqual(
                tuple(
                    r.relation
                    for r in reader.relations.read_results_by_types(
                        relation_types=(kind,), limit=10
                    )
                ),
                expected,
            )
            page = reader.relations.read_adjacency_window(
                anchor_target_type="event",
                anchor_target_id=anchor,
                relation_type=kind,
                limit=1,
                after_sequence=0,
            )
            self.assertEqual(len(page), 3)
            self.assertEqual({r.source_event_sequence for r in page}, {event.sequence})
            self.assertEqual(
                reader.relations.read_adjacency_window(
                    anchor_target_type="event",
                    anchor_target_id=anchor,
                    relation_type=kind,
                    limit=1,
                    before_sequence=event.sequence,
                ),
                (),
            )

    def test_runtime_credentials_cannot_read_an_unrelated_owner_namespace(self):
        with (
            self.session() as session,
            session.connection.cursor() as cursor,
            self.assertRaises(oracledb.Error),
        ):
            cursor.execute("SELECT password FROM SYS.USER$")

    def test_binary_identity_and_ordering_do_not_use_linguistic_session_defaults(self):
        kind = "test.exact." + str(uuid4())
        with self.session() as session, session.transactions.transaction():
            event = self.append(session, {"job_id": "Aé"}, event_type=kind)
        with self.session() as reader:
            self.assertEqual(
                reader.events.list_events_by_type(event_types=(kind,), job_id="Aé"), (event,)
            )
            for value in ("aé", "Ae", "Aé "):
                if value.endswith(" "):
                    with self.assertRaises(ValueError):
                        reader.events.list_events_by_type(event_types=(kind,), job_id=value)
                else:
                    self.assertEqual(
                        reader.events.list_events_by_type(event_types=(kind,), job_id=value), ()
                    )

    def test_rejects_scope_free_writes_without_creating_an_event(self):
        with self.session() as session:
            before = session.events.head_sequence()
            with self.assertRaises(TransactionScopeError):
                self.append(session)
            self.assertEqual(session.events.head_sequence(), before)

    def test_connection_failure_exposes_only_closed_storage_diagnostic(self):
        from branespace.data_layer.oracle.database.connection import open_connection

        with (
            self.assertRaises(ConversationStorageError) as captured,
            open_connection(replace(self.runtime, password=lambda: "synthetic-incorrect-password")),
        ):
            self.fail("incorrect password admitted")
        self.assertEqual(str(captured.exception), "Oracle storage is unavailable.")

    def test_namespace_with_synonyms_is_not_admitted_as_owned_storage(self):
        from branespace.data_layer.oracle.database.connection import open_connection

        # The runtime owns no tables. A private synonym must not make it look
        # like a second Core namespace or redirect an owned-table query.
        with self.admin() as admin, admin.cursor() as cursor:
            for table in (
                "events",
                "branes",
                "relations",
                "relation_participants",
                "core_write_serialization",
            ):
                cursor.execute(
                    f"CREATE SYNONYM {self.runtime.user}.{table} FOR {self.owner.user}.{table}"
                )
        with (
            self.assertRaisesRegex(ConversationStorageError, "substrate is incomplete"),
            open_connection(replace(self.runtime, namespace=self.runtime.user)),
        ):
            self.fail("synonyms admitted as owned storage")

    def test_native_statement_failure_is_rolled_back_before_sequence_reuse(self):
        with self.session() as session:
            with self.assertRaises(oracledb.Error), session.transactions.transaction():
                rolled_back = self.append(session)
                # A duplicate projected identifier fails after canonical append.
                session.branes.create_brane(
                    brane_id="duplicate." + rolled_back.id,
                    brane_type="test",
                    source_event_id=rolled_back.id,
                )
                session.branes.create_brane(
                    brane_id="duplicate." + rolled_back.id,
                    brane_type="test",
                    source_event_id=rolled_back.id,
                )
            with session.transactions.transaction():
                committed = self.append(session)
                self.assertEqual(committed.sequence, rolled_back.sequence)
        with self.session() as reader:
            self.assertIsNone(reader.events.get_event(rolled_back.id))
            self.assertEqual(reader.events.get_event_at_sequence(committed.sequence), committed)

    def test_invalid_relation_occupies_its_diagnostic_page_slot(self):
        kind, anchor = "test.invalid." + str(uuid4()), str(uuid4())
        with self.session(owner=True) as session, session.transactions.transaction():
            event = self.append(session)
            invalid = session.relations.create_relation(
                relation_id=str(uuid4()),
                relation_type=kind,
                source_event_id=event.id,
                participants=(
                    RelationParticipant("anchor", "event", anchor, 1),
                    RelationParticipant("peer", "event", str(uuid4()), 2),
                ),
            )
            with session.connection.cursor() as cursor:
                cursor.execute(
                    "DELETE FROM relation_participants WHERE relation_id=:id AND position=2",
                    id=invalid.id,
                )
        with self.session() as reader, reader.transactions.read_snapshot():
            results = reader.relations.read_results_for_target(
                target_type="event", target_id=anchor, limit=1
            )
            self.assertEqual(len(results), 1)
            self.assertEqual(results[0].relation_id, invalid.id)
            self.assertIsNone(results[0].relation)
            self.assertEqual(results[0].error, "relation registry contains invalid data.")
