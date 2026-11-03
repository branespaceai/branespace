"""Selected native metadata commands and their actual managed HTTP boundary."""

import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime
from importlib import import_module
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionConflict,
    AgentSessionNotFound,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    AGENT_SESSION_ARCHIVE_COMMAND,
    AGENT_SESSION_RENAME_COMMAND,
    AGENT_SESSION_RESTORE_COMMAND,
)
from branespace.app.services.agents.sessions.lifecycle.private_mutations import (
    mutate_owned_conversation_in_transaction,
)
from branespace.app.services.agents.sessions.lifecycle.private_storage import (
    create_private_conversation_in_transaction,
    list_private_conversations_in_transaction,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_ARCHIVED_EVENT_TYPE,
    AGENT_SESSION_RENAMED_EVENT_TYPE,
    AGENT_SESSION_RESTORED_EVENT_TYPE,
    AgentSessionTurnValidationError,
)
from branespace.kernel.domain.governance.identity import ResourceAuthorityError
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.kernel.services.commands import CommandPolicyDenied
from tests.integration.governance.managed_access import test_managed_http as http
from tests.integration.substrate.persistence import test_conversation_storage as base
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED


def _CLOCK():
    return datetime(2026, 10, 5, 12, tzinfo=UTC)


_ACTIONS = {
    "rename": (
        AGENT_SESSION_RENAME_COMMAND,
        AGENT_SESSION_RENAMED_EVENT_TYPE,
        "A private title",
        None,
    ),
    "archive": (AGENT_SESSION_ARCHIVE_COMMAND, AGENT_SESSION_ARCHIVED_EVENT_TYPE, None, True),
    "restore": (AGENT_SESSION_RESTORE_COMMAND, AGENT_SESSION_RESTORED_EVENT_TYPE, None, False),
}


class MetadataContract:
    provision_scope = base.ConversationStorageContract.provision_scope

    def overwrite_projection(self, table, key, identity, **values):
        placeholder = "%s" if hasattr(self.provider, "destination") else "?"
        with self.provider.session() as session, session.transaction():
            session._connection.execute(
                f"UPDATE {table} SET "
                + ", ".join(f"{name} = {placeholder}" for name in values)
                + f" WHERE {key} = {placeholder}",
                (*values.values(), identity),
            )

    def prepare(self):
        self.first = self.provision_scope()
        self.second = self.provision_scope()
        self.record = self.create(self.first)

    def create(self, owner):
        with self.provider.session() as session, session.transaction() as scope:
            return create_private_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=owner,
                clock=_CLOCK,
                authority_scope="test-managed",
                idempotency_key="create",
            )[0]

    def test_private_page_ownership_batch_returns_exact_scope(self):
        with self.provider.session() as session, session.transaction() as scope:
            for index in range(31):
                create_private_conversation_in_transaction(
                    session=session,
                    transaction_scope=scope,
                    principal_scope=self.first,
                    clock=_CLOCK,
                    authority_scope="batch-native",
                    idempotency_key=str(index),
                )
        other = self.create(self.second)
        with (
            self.provider.session(readonly=True) as session,
            session.read_snapshot(),
            patch.object(
                session.ownership,
                "_require_ownership_fact",
                side_effect=AssertionError("per-session ownership query"),
            ),
        ):
            records = session.conversations.list_private_sessions(self.first, limit=101)
            self.assertEqual(len(records), 32)
            self.assertNotIn(other.conversation_id, {record.conversation_id for record in records})
            self.assertEqual(
                session.conversations.list_private_sessions(self.second, limit=101),
                (other,),
            )

    def mutate(self, action="rename", *, owner=None, key=None, **overrides):
        command, event, title, archived = _ACTIONS[action]
        arguments = dict(
            principal_scope=self.first if owner is None else owner,
            clock=_CLOCK,
            conversation_id=self.record.conversation_id,
            title=title,
            archived=archived,
            command_name=command,
            event_type=event,
            authority_scope="test-managed",
            idempotency_key=key or action,
            actor_id=self.first.principal_id,
            origin="managed.http",
        )
        arguments.update(overrides)
        with self.provider.session() as session, session.transaction() as scope:
            return mutate_owned_conversation_in_transaction(
                session=session, transaction_scope=scope, **arguments
            )

    def test_metadata_revision_receipt_noop_and_archive_restore_visibility(self):
        restored, duplicate = self.mutate("restore")
        self.assertFalse(duplicate)
        self.assertEqual(restored.session_revision, 1)
        self.assertEqual(self.mutate("restore"), (restored, True))
        renamed, duplicate = self.mutate()
        self.assertEqual(renamed.title_override, "A private title")
        self.assertEqual(renamed.session_revision, 2)
        self.assertFalse(duplicate)
        self.assertEqual(self.mutate(), (renamed, True))
        noop, duplicate = self.mutate(key="same-title-new-command")
        self.assertEqual(noop.session_revision, 2)
        self.assertFalse(duplicate)
        archived, _ = self.mutate("archive")
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.conversations.list_private_sessions(self.first, limit=5), ())
        self.assertTrue(archived.archived)
        restored, _ = self.mutate("restore", key="restore-again")
        self.assertEqual(restored.session_revision, 4)
        self.assertFalse(restored.archived)
        self.assertEqual(self.mutate()[0], restored)

    def test_other_owner_cannot_read_or_mutate_even_known_duplicate_key(self):
        self.mutate()
        for action in _ACTIONS:
            with self.assertRaises(AgentSessionNotFound):
                self.mutate(action, owner=self.second)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.conversations.get_private_session(
                    self.record.conversation_id, self.first
                ).session_revision,
                2,
            )

    def test_changed_payload_conflicts_and_invalid_command_never_mutates(self):
        self.mutate()
        with self.assertRaises(AgentSessionConflict):
            self.mutate(title="Different request")
        with self.assertRaises((CommandPolicyDenied, ConversationStorageError)):
            self.mutate(origin="plugin")
        with self.assertRaises(AgentSessionConflict):
            self.mutate(event_type=AGENT_SESSION_ARCHIVED_EVENT_TYPE)

    def test_projection_failure_rolls_back_event_receipt_and_retry_is_new(self):
        with self.provider.session() as session:
            original = type(session.conversations).update_session_metadata
            with (
                patch.object(
                    type(session.conversations),
                    "update_session_metadata",
                    side_effect=AgentSessionUnavailable,
                ),
                self.assertRaises(AgentSessionUnavailable),
            ):
                self.mutate()
            self.assertIs(type(session.conversations).update_session_metadata, original)
        self.assertFalse(self.mutate()[1])
        self.assertEqual(self.mutate()[0].session_revision, 2)

    def test_receipt_foreign_resource_and_false_trace_never_choose_response(self):
        self.mutate()
        other = self.create(self.second)
        self.overwrite_projection(
            "command_idempotency",
            "command_name",
            AGENT_SESSION_RENAME_COMMAND,
            invocation_id=other.conversation_id,
        )
        with self.assertRaises(AgentSessionUnavailable):
            self.mutate()
        self.overwrite_projection(
            "command_idempotency",
            "command_name",
            AGENT_SESSION_RENAME_COMMAND,
            invocation_id=self.record.conversation_id,
            trace_event_id=other.source_event_id,
        )
        with self.assertRaises(AgentSessionUnavailable):
            self.mutate()

    def test_native_metadata_cas_rejects_stale_revision(self):
        renamed, _ = self.mutate()
        with (
            self.provider.session() as session,
            session.transaction(),
            self.assertRaises(AgentSessionTurnValidationError),
        ):
            session.conversations.update_session_metadata(
                conversation_id=self.record.conversation_id,
                expected_revision=1,
                title_override="stale",
                archived=False,
                event_id=renamed.metadata_event_id,
                event_sequence=renamed.metadata_event_sequence,
                timestamp=renamed.updated_at,
            )

    def test_projection_only_title_cannot_mint_noop_receipt(self):
        self.mutate()
        self.overwrite_projection(
            "conversation_agent_sessions",
            "conversation_id",
            self.record.conversation_id,
            title_override="Projection-only title",
        )
        with self.assertRaises(AgentSessionUnavailable):
            self.mutate(title="Projection-only title", key="adversarial-noop")

    def test_projection_only_archive_cannot_hide_canonical_active_conversation(self):
        self.overwrite_projection(
            "conversation_agent_sessions",
            "conversation_id",
            self.record.conversation_id,
            archived=True,
        )
        with (
            self.assertRaises(AgentSessionUnavailable),
            self.provider.session() as session,
            session.transaction() as scope,
        ):
            list_private_conversations_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=self.first,
                limit=5,
            )

    def test_lost_commit_acknowledgement_preserves_unknown_and_durable_receipt(self):
        provider = self.provider

        class LostAcknowledgement:
            @contextmanager
            def session(self, **kwargs):
                with provider.session(**kwargs) as session:
                    yield session
                raise TransactionCommitOutcomeUnknownError("synthetic acknowledgement loss")

        self.provider = LostAcknowledgement()
        with self.assertRaises(TransactionCommitOutcomeUnknownError):
            self.mutate()
        self.provider = provider
        self.assertTrue(self.mutate()[1])


class SQLiteMetadataTests(MetadataContract, unittest.TestCase):
    reopen = base.SQLiteConversationStorageTests.reopen

    def setUp(self):
        base.SQLiteConversationStorageTests.setUp(self)
        self.prepare()

    def test_private_page_batches_canonical_ownership_for_one_and_32_sessions(self):
        for count in (1, 32):
            if count > 1:
                with self.provider.session() as session, session.transaction() as scope:
                    for index in range(1, count):
                        create_private_conversation_in_transaction(
                            session=session,
                            transaction_scope=scope,
                            principal_scope=self.first,
                            clock=_CLOCK,
                            authority_scope="batch-owner",
                            idempotency_key=str(index),
                        )
            with self.provider.session(readonly=True) as session, session.read_snapshot():
                acquisitions = []
                session._connection.set_trace_callback(
                    lambda sql, seen=acquisitions: (
                        seen.append(1) if sql.startswith("WITH wanted AS") else None
                    )
                )
                try:
                    with patch.object(
                        session.ownership,
                        "_require_ownership_fact",
                        side_effect=AssertionError("per-session ownership query"),
                    ):
                        records = session.conversations.list_private_sessions(self.first, limit=101)
                finally:
                    session._connection.set_trace_callback(None)
                self.assertEqual(len(records), count)
                self.assertEqual(acquisitions, [1])
                self.assertEqual(
                    session.conversations.list_private_sessions(self.second, limit=101),
                    (),
                )

    def test_batched_ownership_keeps_canonical_graph_validation(self):
        class UndoFixture(Exception):
            pass

        with self.provider.session(readonly=True) as session, session.read_snapshot():
            ownership = session.ownership.get_owned(self.record.conversation_id, self.first)
        mutations = (
            (
                "UPDATE branes SET brane_type='synthetic.changed' WHERE id=?",
                (ownership.resource_id,),
            ),
            (
                "UPDATE relations SET source_event_id=? WHERE id=?",
                (self.record.source_event_id, ownership.ownership_relation_id),
            ),
            (
                "UPDATE relation_participants SET role='changed' WHERE relation_id=? AND position=2",
                (ownership.ownership_relation_id,),
            ),
            (
                "INSERT INTO relation_participants(relation_id,position,role,target_type,target_id) "
                "VALUES (?,4,'extra','brane',?)",
                (ownership.ownership_relation_id, self.second.principal_id),
            ),
        )
        for index, (sql, values) in enumerate(mutations):
            with (
                self.subTest(mutation=index),
                self.assertRaises(UndoFixture),
                self.provider.session() as session,
                session.transaction(),
            ):
                session._connection.execute(sql, values)
                with self.assertRaises(ValueError):
                    session.ownership._require_ownership_fact(ownership)
                with self.assertRaises(ValueError):
                    session.ownership._require_ownership_facts((ownership,))
                if index == 0:
                    # The canonical conversation-type predicate excludes this row.
                    self.assertEqual(
                        session.conversations.list_private_sessions(self.first, limit=101), ()
                    )
                else:
                    with self.assertRaises(ValueError):
                        session.conversations.list_private_sessions(self.first, limit=101)
                raise UndoFixture

    def test_batched_ownership_rejects_ambiguous_canonical_candidate(self):
        from branespace.kernel.domain.governance.identity import RESOURCE_OWNERSHIP_RELATION_TYPE
        from branespace.kernel.domain.substrate.branes import (
            RelationParticipant,
            RelationTargetType,
        )
        from branespace.kernel.services.branes.service import BraneRegistryService

        with self.provider.session() as session, session.transaction() as scope:
            registry = BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session.transactions,
            )
            registry.create_relation_in_current_transaction(
                scope=scope,
                relation_type=RESOURCE_OWNERSHIP_RELATION_TYPE,
                actor_id=self.first.principal_id,
                participants=(
                    RelationParticipant(
                        "resource", RelationTargetType.BRANE, self.record.conversation_id, 1
                    ),
                    RelationParticipant(
                        "owner", RelationTargetType.BRANE, self.first.principal_id, 2
                    ),
                    RelationParticipant(
                        "space", RelationTargetType.BRANE, self.first.private_space_id, 3
                    ),
                ),
            )
        with (
            self.provider.session(readonly=True) as session,
            session.read_snapshot(),
            self.assertRaises(ResourceAuthorityError),
        ):
            session.conversations.list_private_sessions(self.first, limit=101)

    def test_all_adapter_batch_shapes_preserve_one_acquisition_and_page_bound(self):
        from dataclasses import replace

        with self.provider.session(readonly=True) as session, session.read_snapshot():
            ownership = session.ownership.get_owned(self.record.conversation_id, self.first)
        wanted = tuple(replace(ownership, resource_id=str(uuid4())) for _ in range(101))
        fixtures = (
            (
                "sqlite.substrate.identity.ownership",
                "SQLiteResourceOwnershipStore",
                "LIMIT 2",
                "LIMIT 4",
            ),
            (
                "postgresql.governance.identity.resource_ownership",
                "PostgreSQLResourceOwnershipStore",
                "LIMIT 2",
                "LIMIT 4",
            ),
            (
                "mysql.governance.identity.ownership",
                "MySQLResourceOwnershipStore",
                "LIMIT 2",
                "LIMIT 4",
            ),
            (
                "oracle.governance.identity.ownership",
                "OracleResourceOwnershipStore",
                "FETCH FIRST 2",
                "FETCH FIRST 4",
            ),
            (
                "sqlserver.governance.identity.ownership",
                "SQLServerResourceOwnershipStore",
                "TOP (2)",
                "TOP (4)",
            ),
        )
        for path, name, candidate_bound, participant_bound in fixtures:
            with self.subTest(adapter=path):
                module = import_module("branespace.data_layer." + path)
                adapter = object.__new__(getattr(module, name))
                adapter._connection = Mock()
                adapter._transactions = None
                records = [{"n_id": value.resource_id} for value in wanted for _ in range(3)]
                adapter._connection.execute.return_value.fetchall.return_value = records
                reader = (
                    patch.object(module, "rows", return_value=records)
                    if hasattr(module, "rows")
                    else patch.object(
                        adapter._connection, "execute", wraps=adapter._connection.execute
                    )
                )
                with (
                    reader as read,
                    patch.object(adapter, "_require_ownership_records") as validate,
                ):
                    adapter._require_ownership_facts(wanted)
                    read.assert_called_once()
                    self.assertEqual(validate.call_count, 101)
                    values = read.call_args.args[-1]
                    self.assertEqual(len(json.loads(values["wanted"])), 101)
                    self.assertIn(candidate_bound, module._BATCH_QUERY)
                    self.assertIn(participant_bound, module._BATCH_QUERY)
                    read.reset_mock()
                    for invalid in (list(wanted), wanted + (ownership,), (ownership, ownership)):
                        with self.assertRaises(ResourceAuthorityError):
                            adapter._require_ownership_facts(invalid)
                    adapter._require_ownership_facts(())
                    read.assert_not_called()


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLMetadataTests(MetadataContract, unittest.TestCase):
    reopen = base.PostgreSQLConversationStorageTests.reopen

    def setUp(self):
        base.PostgreSQLConversationStorageTests.setUp(self)
        self.prepare()


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleMetadataTests(MetadataContract, unittest.TestCase):
    def test_private_creation_and_receipt_isolation(self):
        base.ConversationStorageContract.test_two_principals_keep_private_metadata_and_receipts_separate(
            self
        )

    def setUp(self):
        from tests.support.substrate.oracle_conversations import prepare_conversations

        prepare_conversations(self)
        self.prepare()

    def reopen(self):
        from tests.support.substrate.oracle_conversations import OracleConversationFixtureProvider

        return OracleConversationFixtureProvider(self.native)

    def overwrite_projection(self, table, key, identity, **values):
        from branespace.data_layer.oracle.database.statements import execute

        if "archived" in values:
            values["archived"] = int(values["archived"])
        predicate = (
            f"DBMS_LOB.COMPARE({key},:identity)=0" if key == "command_name" else f"{key}=:identity"
        )
        with self.provider.session() as session, session.transaction():
            execute(
                session._connection,
                f"UPDATE {table} SET "
                + ", ".join(f"{name}=:{name}" for name in values)
                + " WHERE "
                + predicate,
                values | {"identity": identity},
            )

    def test_concurrent_creation_reopens_one_private_conversation_and_receipt(self):
        owner = self.provision_scope()

        def create(_):
            with self.provider.session() as session, session.transaction() as scope:
                return create_private_conversation_in_transaction(
                    session=session,
                    transaction_scope=scope,
                    principal_scope=owner,
                    clock=_CLOCK,
                    authority_scope="concurrent",
                    idempotency_key="same-command",
                )

        with ThreadPoolExecutor(max_workers=3) as workers:
            results = tuple(workers.map(create, range(3)))
        self.assertEqual(len({record.conversation_id for record, _ in results}), 1)
        self.assertEqual(sum(not duplicate for _, duplicate in results), 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(
                reader.conversations.list_private_sessions(owner, limit=1), (results[0][0],)
            )
        self.assertFalse(self.home.exists())

    def test_private_limit_follows_activity_order_and_excludes_foreign_rows_first(self):
        from branespace.app.services.agents.sessions.lifecycle.private_storage import (
            create_owned_conversation_in_transaction,
        )
        from tests.support.substrate.oracle_conversations import seed_activity_projection

        with self.provider.session() as session, session.transaction() as scope:
            own, _ = create_owned_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=self.first,
                clock=_CLOCK,
                authority_scope="ordering",
                idempotency_key="second",
                origin="local.cli",
                actor_id="fixture",
            )
            foreign, _ = create_private_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=self.second,
                clock=_CLOCK,
                authority_scope="ordering",
                idempotency_key="foreign",
            )
            old_turn, _ = seed_activity_projection(
                session,
                scope,
                self.record.conversation_id,
                state="failed",
                stamp="2090-01-01T00:00:00.000Z",
            )
            latest, _ = seed_activity_projection(
                session,
                scope,
                self.record.conversation_id,
                stamp="2091-01-01T00:00:00.000Z",
            )
            seed_activity_projection(
                session,
                scope,
                foreign.conversation_id,
                stamp="2092-01-01T00:00:00.000Z",
            )
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            result = reader.conversations.list_private_sessions(self.first, limit=1)[0]
            self.assertEqual(result.conversation_id, self.record.conversation_id)
            self.assertEqual(result.updated_at, "2091-01-01T00:00:00.000Z")
            self.assertEqual(result.turn_count, 2)
            self.assertEqual(result.first_submitted_content_object_id, "a" * 64)
            self.assertEqual((result.latest_turn_id, result.active_turn_id), (latest, latest))
            self.assertNotEqual(old_turn, latest)
            self.assertEqual(reader.conversations.get_session(result.conversation_id), result)
            self.assertEqual(
                reader.conversations.list_sessions(limit=1)[0].conversation_id,
                foreign.conversation_id,
            )
            oldest = reader.conversations.list_private_sessions(
                self.first, limit=1, order_by="created_asc"
            )
            expected = min(
                (self.record, own), key=lambda item: (item.created_at, item.conversation_id)
            )
            self.assertEqual(oldest[0].conversation_id, expected.conversation_id)

    def test_watermarks_use_exact_typed_runtime_facts_and_keep_feedback_separate(self):
        from branespace.data_layer.oracle.database.statements import execute
        from branespace.data_layer.oracle.extensions.runtime import _type_key
        from branespace.kernel.services.extensions.runtime.service import RuntimeService

        arguments = dict(
            event_types=("fixture.corpus",),
            feedback_event_type="fixture.feedback",
            projection_job_type="projection." + "界" * 14000,
        )
        with self.provider.session() as session, session.transaction() as scope:
            self.assertEqual(session.conversations.corpus_revision_watermarks(**arguments), (0, 0))
            fact = session.events.append(
                event_type="fixture.corpus", source="fixture", actor_id=None, payload={}
            )
            self.assertEqual(
                session.conversations.corpus_revision_watermarks(**arguments),
                (fact.sequence, fact.sequence),
            )
            feedback = session.events.append(
                event_type="fixture.feedback", source="fixture", actor_id=None, payload={}
            )
            self.assertEqual(
                session.conversations.corpus_revision_watermarks(**arguments),
                (feedback.sequence, fact.sequence),
            )
            runtime = RuntimeService(
                runtime=session.runtime, events=session.events, transactions=session.transactions
            )
            job = runtime.create_job_in_current_transaction(
                scope=scope, job_type=arguments["projection_job_type"], payload={}, actor_id=None
            )
            sequence = session.events.head_sequence()
            for source, payload in (
                ("plugin", {"job_id": job.id}),
                ("kernel.runtime", {"job_id": [job.id]}),
            ):
                session.events.append(
                    event_type="kernel.job.state_changed",
                    source=source,
                    actor_id=None,
                    payload=payload,
                )
            self.assertEqual(
                session.conversations.corpus_revision_watermarks(**arguments), (sequence, sequence)
            )
            other = runtime.create_job_in_current_transaction(
                scope=scope, job_type="other", payload={}, actor_id=None
            )
            execute(
                session._connection,
                "UPDATE jobs SET job_type_key=:type_key WHERE id=:id",
                {"type_key": _type_key(arguments["projection_job_type"]), "id": other.id},
            )
            self.assertEqual(
                session.conversations.corpus_revision_watermarks(**arguments), (sequence, sequence)
            )
            self.assertEqual(
                session.conversations.corpus_revision_watermarks(
                    **(arguments | {"event_types": (), "projection_job_type": "absent"})
                ),
                (feedback.sequence, 0),
            )

    def test_metadata_field_facts_ignore_array_and_case_neighbors(self):
        self.mutate()
        self.mutate("archive")
        with self.provider.session() as session, session.transaction():
            wanted = session.conversations.latest_metadata_events(self.record.conversation_id)
            for identity in ([self.record.conversation_id], self.record.conversation_id.upper()):
                session.events.append(
                    event_type=AGENT_SESSION_RESTORED_EVENT_TYPE,
                    source="kernel.conversation.runtime",
                    actor_id=self.first.principal_id,
                    payload={"session_id": identity, "archived": False, "schema_version": 1},
                )
            self.assertEqual(
                session.conversations.latest_metadata_events(self.record.conversation_id), wanted
            )
            self.assertEqual(session.conversations.list_private_sessions(self.first, limit=5), ())
            self.assertEqual(
                len(
                    session.conversations.list_private_sessions(
                        self.first, limit=5, include_archived=True
                    )
                ),
                1,
            )

    def test_existing_metadata_port_signatures_and_validation(self):
        import inspect

        from branespace.kernel.ports.agents.conversation_storage import ConversationMetadataStore

        def shape(method):
            return tuple(
                (name, value.kind, value.default)
                for name, value in inspect.signature(method).parameters.items()
                if name != "self"
            )

        with self.provider.session(readonly=True) as reader, reader.read_snapshot():
            for name, method in vars(ConversationMetadataStore).items():
                if not name.startswith("_") and callable(method):
                    self.assertEqual(shape(getattr(reader.conversations, name)), shape(method))
            for invalid in (True, 0, -1, 102, 1.0, "1"):
                with (
                    self.subTest(limit=invalid),
                    self.assertRaises(AgentSessionTurnValidationError),
                ):
                    reader.conversations.list_private_sessions(self.first, limit=invalid)
            with self.assertRaises(AgentSessionTurnValidationError):
                reader.conversations.list_private_sessions(
                    self.first, limit=1, order_by="created_asc; DROP TABLE events"
                )
            with self.assertRaises(AgentSessionTurnValidationError):
                reader.conversations.list_sessions(limit=1, include_archived=1)

    def test_message_candidates_scope_before_limit_and_use_exact_relation_type(self):
        from branespace.kernel.domain.substrate.branes import (
            RelationParticipant,
            RelationTargetType,
        )

        foreign = self.create(self.second)
        kind = "core.message.used_as_model_invocation_input"
        with self.provider.session() as session, session.transaction() as scope:
            fact = session.events.append(
                event_type="fixture.model", source="fixture", actor_id=None, payload={}
            )
            own = []
            for conversation in (foreign, self.record, self.record):
                message = session.service.create_brane_in_current_transaction(
                    scope=scope, brane_type="core.message", actor_id="fixture"
                )
                session.service.create_relation_in_current_transaction(
                    scope=scope,
                    relation_type="core.conversation.has_message",
                    actor_id="fixture",
                    participants=(
                        RelationParticipant(
                            "conversation",
                            RelationTargetType.BRANE,
                            conversation.conversation_id,
                            1,
                        ),
                        RelationParticipant("message", RelationTargetType.BRANE, message.id, 2),
                    ),
                )
                link = session.service.create_relation_in_current_transaction(
                    scope=scope,
                    relation_type=kind,
                    actor_id="fixture",
                    participants=(
                        RelationParticipant("message", RelationTargetType.BRANE, message.id, 1),
                        RelationParticipant(
                            "model_invocation_event", RelationTargetType.EVENT, fact.id, 2
                        ),
                    ),
                )
                if conversation is self.record:
                    own.append(link)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            result = reader.conversations.private_message_relation_ids(
                self.first, event_id=fact.id, relation_type=kind, limit=1
            )
            self.assertEqual(result, (min(own, key=lambda value: (value.created_at, value.id)).id,))
            self.assertEqual(
                len(
                    reader.conversations.private_message_relation_ids(
                        self.first, event_id=fact.id, relation_type=kind, limit=101
                    )
                ),
                2,
            )
            self.assertEqual(
                reader.conversations.private_message_relation_ids(
                    self.first, event_id=fact.id, relation_type=kind.upper(), limit=101
                ),
                (),
            )

    def test_restored_deletion_is_excluded_before_private_pagination(self):
        from uuid import uuid4

        from branespace.data_layer.oracle.runtime.exclusions import publish_exclusions
        from branespace.kernel.domain.agents.sessions.deletion import (
            ConversationDeletion,
            PermanentDeletionExclusion,
        )
        from tests.support.substrate.oracle_identity import anchor, transition

        with self.provider.session() as session, session.transaction() as scope:
            survivor, _ = create_private_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=self.first,
                clock=_CLOCK,
                authority_scope="restored",
                idempotency_key="survivor",
            )
        with (
            self.native.session(owner=True) as session,
            session.transactions.transaction() as scope,
        ):
            owned = session.ownership.get_owned(self.record.conversation_id, self.first)
            old = anchor(session, scope)
            # Already verified retained input from a departed tail; no backup claim.
            excluded = PermanentDeletionExclusion(
                old.history_id,
                ConversationDeletion(
                    owned.resource_id,
                    owned.principal_id,
                    owned.private_space_id,
                    self.record.source_event_id,
                    owned.ownership_relation_id,
                    owned.source_event_id,
                    str(uuid4()),
                    1,
                    "managed.http",
                ),
                session.events.head_sequence() + 1,
                "8" * 64,
            )
            value, retention = transition(session, scope, exclusions=(excluded,))
            session.history_operator.publish(value, scope=scope)
            publish_exclusions(session, scope, transition=value, retention=retention)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIsNotNone(reader.conversations.get_session(self.record.conversation_id))
            self.assertIsNone(
                reader.conversations.get_private_session(self.record.conversation_id, self.first)
            )
            for ordering in ("created_asc", "updated_desc"):
                listed = reader.conversations.list_private_sessions(
                    self.first, limit=1, order_by=ordering
                )
                self.assertEqual(
                    tuple(item.conversation_id for item in listed), (survivor.conversation_id,)
                )

    def test_large_validated_exclusion_input_is_not_truncated(self):
        from uuid import uuid4

        from branespace.data_layer.oracle.agents.conversations import metadata

        # Exercise the physical filter after its separately tested canonical reader.
        excluded = tuple(str(uuid4()) for _ in range(1100)) + (self.record.conversation_id,)
        with (
            patch.object(metadata, "excluded_conversation_ids", return_value=excluded),
            self.provider.session(readonly=True) as reader,
            reader.read_snapshot(),
        ):
            self.assertIsNone(
                reader.conversations.get_private_session(self.record.conversation_id, self.first)
            )
            self.assertEqual(reader.conversations.list_private_sessions(self.first, limit=1), ())

    def test_private_read_keeps_one_snapshot_across_concurrent_archive(self):
        from branespace.data_layer.oracle.agents.conversations import metadata

        original = metadata.rows
        with self.provider.session(readonly=True) as reader:
            changed = False

            def intervene(connection, statement, parameters=None, **options):
                nonlocal changed
                result = original(connection, statement, parameters, **options)
                if connection is reader._connection and statement.startswith(
                    metadata.SELECT_SESSION
                ):
                    changed = True
                    self.mutate("archive")
                return result

            with patch.object(metadata, "rows", side_effect=intervene):
                records = reader.conversations.list_private_sessions(self.first, limit=1)
            self.assertTrue(changed)
            self.assertEqual(records, (self.record,))
            self.assertEqual(reader.conversations.list_private_sessions(self.first, limit=1), ())

    def test_missing_owned_conversation_table_refuses_session_admission(self):
        owner = self.native.owner.namespace
        with self.native.admin() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"ALTER TABLE {owner}.conversation_agent_sessions RENAME TO missing_session_projection"
            )
        try:
            with (
                self.assertRaisesRegex(ConversationStorageError, "substrate is incomplete"),
                self.provider.session(),
            ):
                self.fail("a session admitted a missing owned table")
        finally:
            with self.native.admin() as connection, connection.cursor() as cursor:
                cursor.execute(
                    f"ALTER TABLE {owner}.missing_session_projection RENAME TO conversation_agent_sessions"
                )


class MetadataHttpContract:
    setUp = http.ManagedHttpTests.setUp
    command = http.ManagedHttpTests.command
    mount = http.ManagedHttpTests.mount
    headers = http.ManagedHttpTests.headers
    create = http.ManagedHttpTests.create

    def mutate(self, owner, conversation, action, body=None, key=None):
        return self.client.post(
            http.PREFIX + "/conversations/" + conversation + "/" + action,
            headers={**self.headers(owner), "Idempotency-Key": key or action},
            json={} if body is None else body,
        )

    def test_actual_private_http_mutations_and_revocation(self):
        conversation = self.create("alice").json()["conversation"]["conversation_id"]
        response = self.mutate("alice", conversation, "rename", {"title": "My private work"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["conversation"]["title"], "My private work")
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertTrue(
            self.mutate("alice", conversation, "rename", {"title": "My private work"}).json()[
                "duplicate"
            ]
        )
        for action in ("archive", "restore"):
            self.assertEqual(self.mutate("bob", conversation, action).status_code, 404)
            self.assertEqual(self.mutate("alice", conversation, action).status_code, 200)
        self.command("revoke", "alice", self.memberships["alice"].revision)
        self.assertEqual(
            self.mutate("alice", conversation, "rename", {"title": "My private work"}).status_code,
            403,
        )

    def test_http_payload_validation_and_draining_namespace(self):
        conversation = self.create("alice").json()["conversation"]["conversation_id"]
        for body in ({"title": ""}, {"title": "x" * 1000}, {"title": "x", "principal_id": "bob"}):
            self.assertEqual(self.mutate("alice", conversation, "rename", body).status_code, 422)
        self.assertEqual(
            self.mutate("alice", conversation, "archive", {"archived": True}).status_code, 422
        )
        self.namespace.drain()
        self.assertEqual(self.mutate("alice", conversation, "archive").status_code, 503)


class SQLiteMetadataHttpTests(MetadataHttpContract, unittest.TestCase):
    prepare_storage = http.ManagedHttpTests.prepare_storage


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLMetadataHttpTests(MetadataHttpContract, unittest.TestCase):
    prepare_storage = http.ManagedPostgreSQLHttpTests.prepare_storage
