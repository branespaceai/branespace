"""Canonical relation sets over every selected native storage adapter."""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.transactions import canonical_commands
from branespace.kernel.domain.substrate.branes import (
    RELATION_CREATED_EVENT_TYPE,
    RELATION_EVENT_SOURCE,
    BraneValidationError,
    RelationDraft,
    RelationParticipant,
    RelationTargetType,
    relation_participants_payload,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.substrate.home import initialized_home, sqlite_storage_provider


class CanonicalRelationCommandContract:
    def graph_inputs(self):
        provider = self.provider()
        with provider.session(readonly=True) as reader, reader.read_snapshot():
            self.command_history = reader.history.require_current(reader.admitted_history)
        with (
            provider.phase_session(expected_history=self.command_history) as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            endpoints = tuple(
                session.brane_commands.create_brane_in_current_transaction(
                    scope=scope,
                    brane_type="fixture.graph.endpoint",
                    actor_id=None,
                )
                for _ in range(2)
            )
        participants = tuple(
            RelationParticipant(
                "endpoint",
                RelationTargetType.BRANE,
                endpoint.id,
                position,
            )
            for position, endpoint in enumerate(endpoints, 1)
        )
        return provider, RelationDraft("fixture.graph.related", participants, 0.5, 2)

    def graph_state(self, provider):
        with provider.session(readonly=True) as session, session.read_snapshot():
            return (
                session.events.list_events_by_type(event_types=(RELATION_CREATED_EVENT_TYPE,)),
                session.relations.read_results_by_types(
                    relation_types=("fixture.graph.related",),
                    limit=101,
                ),
            )

    def assert_graph(self, provider, drafts, written):
        self.assertEqual(len(written), len(drafts))
        self.assertEqual(len({item.id for item in written}), len(drafts))
        with provider.session(readonly=True) as session, session.read_snapshot():
            events = tuple(session.events.get_event(item.source_event_id) for item in written)
            self.assertEqual(
                tuple(event.sequence for event in events),
                tuple(sorted(event.sequence for event in events)),
            )
            for draft, relation, event in zip(drafts, written, events, strict=True):
                self.assertEqual(session.relations.get_relation(relation.id), relation)
                self.assertEqual(relation.participants, draft.participants)
                self.assertEqual(
                    (relation.relation_type, relation.weight, relation.schema_version),
                    (draft.relation_type, draft.weight, draft.schema_version),
                )
                self.assertEqual(
                    (event.event_type, event.source),
                    (RELATION_CREATED_EVENT_TYPE, RELATION_EVENT_SOURCE),
                )
                self.assertEqual(
                    to_json_compatible(event.payload),
                    {
                        "relation_id": relation.id,
                        "relation_type": draft.relation_type,
                        "weight": draft.weight,
                        "schema_version": draft.schema_version,
                        "participants": relation_participants_payload(draft.participants),
                    },
                )
            peers = session.relations.read_adjacency_window(
                anchor_target_type="brane",
                anchor_target_id=drafts[0].participants[0].target_id,
                relation_type=drafts[0].relation_type,
                limit=101,
            )
            self.assertEqual(
                {(item.relation_id, item.peer_target_id) for item in peers},
                {
                    (relation.id, participant.target_id)
                    for relation in written
                    for participant in relation.participants[1:]
                },
            )

    def test_relation_set_preserves_canonical_order_duplicates_and_adjacency(self):
        provider, draft = self.graph_inputs()
        drafts = (draft, replace(draft, weight=0.25), draft)
        with (
            provider.phase_session(expected_history=self.command_history) as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            written = session.brane_commands.create_relations_in_current_transaction(
                scope=scope,
                relations=drafts,
                actor_id="local.node.operator",
            )
        self.assert_graph(provider, drafts, written)

    def test_single_and_set_commands_preserve_mixed_target_semantics(self):
        provider, draft = self.graph_inputs()
        draft = replace(draft, participants=(
            draft.participants[0],
            RelationParticipant("event", RelationTargetType.EVENT, str(uuid4()), 2),
            RelationParticipant("content", RelationTargetType.OBJECT, str(uuid4()), 3),
        ))
        with (
            provider.phase_session(expected_history=self.command_history) as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            single = session.brane_commands.create_relation_in_current_transaction(
                scope=scope, relation_type=draft.relation_type, participants=draft.participants,
                actor_id=None, weight=draft.weight, schema_version=draft.schema_version,
            )
            batch = session.brane_commands.create_relations_in_current_transaction(
                scope=scope, relations=(draft, draft), actor_id=None,
            )
        self.assert_graph(provider, (draft,) * 3, (single, *batch))

    def test_relation_set_preserves_every_row_at_its_declared_bounds(self):
        provider, draft = self.graph_inputs()
        draft = replace(
            draft,
            participants=(
                *draft.participants,
                *(
                    RelationParticipant(
                        "content", RelationTargetType.OBJECT, str(uuid4()), position
                    )
                    for position in range(3, 11)
                ),
            ),
        )
        drafts = (draft,) * 100
        with (
            provider.phase_session(expected_history=self.command_history) as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            written = session.brane_commands.create_relations_in_current_transaction(
                scope=scope,
                relations=drafts,
                actor_id=None,
            )
        self.assert_graph(provider, drafts, written)

    def test_invalid_scope_endpoint_and_values_append_nothing(self):
        provider, draft = self.graph_inputs()
        before = self.graph_state(provider)
        forged = replace(draft)
        object.__setattr__(forged, "schema_version", True)
        missing = replace(
            draft,
            participants=(
                draft.participants[0],
                replace(draft.participants[1], target_id=str(uuid4())),
            ),
        )
        wide = replace(
            draft,
            participants=tuple(
                RelationParticipant("item", RelationTargetType.OBJECT, str(index), index + 1)
                for index in range(1001)
            ),
        )
        cases = (
            ("foreign_scope", (draft,), TransactionScopeError),
            ("missing_endpoint", (missing,), BraneValidationError),
            ("invalid_version", (forged,), BraneValidationError),
            ("too_many_relations", (draft,) * 101, BraneValidationError),
            ("too_many_participants", (wide,), BraneValidationError),
        )
        for label, drafts, error in cases:
            with self.subTest(label=label):
                with (
                    self.assertRaises(error),
                    provider.phase_session(expected_history=self.command_history) as owner,
                    owner.admitted_transaction() as (session, scope, _),
                ):
                    session.brane_commands.create_relations_in_current_transaction(
                        scope=object() if label == "foreign_scope" else scope,
                        relations=drafts,
                        actor_id=None,
                    )
                self.assertEqual(self.graph_state(provider), before)

    def test_caught_partial_projection_failure_rolls_back_the_complete_set(self):
        provider, draft = self.graph_inputs()
        before, insert = self.graph_state(provider), canonical_commands._graph_insert
        reached = []

        def fail_after_relations(owner, table, columns, values):
            insert(owner, table, columns, values)
            if table == "relations":
                reached.append(True)
                raise RuntimeError("synthetic relation projection failure")

        with (
            patch.object(canonical_commands, "_graph_insert", fail_after_relations),
            provider.session() as session,
            session.transaction() as scope,
            self.assertRaisesRegex(RuntimeError, "synthetic relation"),
        ):
            session.brane_commands.create_relations_in_current_transaction(
                scope=scope,
                relations=(draft, draft),
                actor_id=None,
            )
        self.assertEqual(reached, [True])
        self.assertEqual(self.graph_state(provider), before)

        with (
            patch.object(canonical_commands, "_graph_insert", fail_after_relations),
            self.assertRaises(TransactionScopeError),
            provider.phase_session(expected_history=self.command_history) as owner,
            owner.admitted_transaction() as (session, scope, _),
            self.assertRaisesRegex(RuntimeError, "synthetic relation"),
        ):
            session.brane_commands.create_relations_in_current_transaction(
                scope=scope,
                relations=(draft, draft),
                actor_id=None,
            )
        self.assertEqual(reached, [True, True])
        self.assertEqual(self.graph_state(provider), before)

    def test_relation_command_cannot_acknowledge_input_callback_writes(self):
        provider, draft = self.graph_inputs()
        before = self.graph_state(provider)
        with (
            self.assertRaises(TransactionScopeError),
            provider.phase_session(expected_history=self.command_history) as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):

            def input_values():
                session.events.append(
                    event_type=RELATION_CREATED_EVENT_TYPE,
                    actor_id=None,
                    source="fixture",
                    payload={"unowned": True},
                )
                yield draft

            session.brane_commands.create_relations_in_current_transaction(
                scope=scope,
                relations=input_values(),
                actor_id=None,
            )
        self.assertEqual(self.graph_state(provider), before)


class SQLiteCanonicalRelationCommandTests(CanonicalRelationCommandContract, unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.selected_provider = sqlite_storage_provider(initialized_home(Path(directory)))

    def provider(self):
        return self.selected_provider


class PostgreSQLCanonicalRelationCommandTests(
    CanonicalRelationCommandContract, PostgreSQLRestoreFixture
):
    pass


class MySQLCanonicalRelationCommandTests(CanonicalRelationCommandContract, MySQLRestoreFixture):
    pass


class OracleCanonicalRelationCommandTests(CanonicalRelationCommandContract, OracleRestoreFixture):
    pass


class SQLServerCanonicalRelationCommandTests(
    CanonicalRelationCommandContract, SQLServerRestoreFixture
):
    pass
