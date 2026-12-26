"""Context operation links retain exact raw graph and canonical validation."""

import unittest
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace

from branespace.app.services.models.context.journal import _link
from branespace.data_layer.common.agent_custody.context_journal.progress import _require_operation
from branespace.kernel.domain.governance.identity import ResourceAuthorityError
from branespace.kernel.domain.model_context.compaction import CompactionProgress
from branespace.kernel.domain.model_context.persistence import CONVERSATION_CONTEXT_OPERATION
from branespace.kernel.domain.substrate.branes import BraneValidationError
from branespace.kernel.ports.models.context_journal import ContextProgressCommand
from branespace.kernel.ports.substrate.relations import RelationReadError
from tests.integration.models.context import test_journal


class _Rollback(Exception):
    pass


class _CustomRelations:
    """A complete custom reader with matching point and bounded-set semantics."""

    def __init__(self, store, transform=lambda value: value, *, fail=False):
        self.store, self.transform, self.fail = store, transform, fail
        self.calls = []

    def read_adjacency_window(self, **values):
        return self.store.read_adjacency_window(**values)

    def get_relation(self, identity):
        self.calls.append((identity,))
        if self.fail:
            raise RelationReadError("Synthetic custom relation reader failure.")
        return self.transform(self.store.get_relation(identity))

    def get_relations(self, identities):
        self.calls.append(tuple(identities))
        if self.fail:
            raise RelationReadError("Synthetic custom relation reader failure.")
        return {
            identity: changed
            for identity, value in self.store.get_relations(identities).items()
            if (changed := self.transform(value)) is not None
        }


class ContextOperationLinkTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_journal.ContextJournalTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.journal = self.fixture.begin()
        self.command = ContextProgressCommand(
            self.fixture.principal,
            self.fixture.conversation,
            None,
            CompactionProgress(self.journal.operation_id, "compacting"),
        )
        with self.fixture.provider.session(readonly=True) as session, session.read_snapshot():
            identities = {
                entry.relation_id
                for entry in session.relations.read_adjacency_window(
                    anchor_target_type="brane",
                    anchor_target_id=self.journal.operation_id,
                    relation_type=CONVERSATION_CONTEXT_OPERATION,
                    limit=2,
                )
            }
            self.assertEqual(len(identities), 1)
            self.identity = next(iter(identities))
            self.original = session.relations.get_relation(self.identity)

    @contextmanager
    def rolled_back_writer(self):
        with (
            self.assertRaises(_Rollback),
            self.fixture.provider.session() as session,
            session.transaction() as scope,
        ):
            yield session, scope
            raise _Rollback()

    def require_both(self, session, error=None):
        for label, read in (
            ("fixed progress/publication", lambda: _require_operation(session, self.command)),
            ("journal read/settlement", lambda: self.journal._require_owned(session)),
        ):
            with self.subTest(owner=label):
                if error is None:
                    read()
                else:
                    with self.assertRaises(error):
                        read()

    def test_point_and_bounded_reader_preserve_complete_malformed_graphs(self):
        cases = (
            ("valid", None, (), None),
            (
                "missing relation",
                "DELETE FROM relations WHERE id=?",
                (self.identity,),
                ResourceAuthorityError,
            ),
            (
                "missing participant",
                "DELETE FROM relation_participants WHERE relation_id=? AND position=1",
                (self.identity,),
                RelationReadError,
            ),
            (
                "extra participant",
                "INSERT INTO relation_participants VALUES (?,3,?,?,?)",
                (self.identity, "extra", "brane", self.fixture.message),
                ResourceAuthorityError,
            ),
            (
                "participant position",
                "UPDATE relation_participants SET position=4 WHERE relation_id=? AND position=2",
                (self.identity,),
                BraneValidationError,
            ),
            (
                "participant role",
                "UPDATE relation_participants SET role='wrong' WHERE relation_id=? AND position=1",
                (self.identity,),
                RelationReadError,
            ),
            (
                "participant target",
                "UPDATE relation_participants SET target_id=? WHERE relation_id=? AND position=1",
                (self.fixture.message, self.identity),
                RelationReadError,
            ),
            (
                "relation type",
                "UPDATE relations SET relation_type='wrong' WHERE id=?",
                (self.identity,),
                RelationReadError,
            ),
            (
                "canonical event",
                "UPDATE relations SET source_event_id="
                "(SELECT source_event_id FROM branes WHERE id=?) WHERE id=?",
                (self.fixture.conversation, self.identity),
                RelationReadError,
            ),
            (
                "weight",
                "UPDATE relations SET weight=2 WHERE id=?",
                (self.identity,),
                ResourceAuthorityError,
            ),
            (
                "schema",
                "UPDATE relations SET schema_version=2 WHERE id=?",
                (self.identity,),
                ResourceAuthorityError,
            ),
        )
        for name, statement, parameters, error in cases:
            with self.subTest(case=name), self.rolled_back_writer() as (session, _):
                if statement is not None:
                    session.relations._connection.execute(statement, parameters)
                observed = []
                for read in (
                    lambda: session.relations.get_relation(self.identity),
                    lambda: session.relations.get_relations((self.identity,)).get(self.identity),
                ):
                    try:
                        observed.append((None, read()))
                    except BraneValidationError as failure:
                        observed.append((type(failure), None))
                self.assertEqual(observed[0], observed[1])
                self.require_both(session, error)
        self.assertEqual(self.journal.read_status().phase, "measuring")

    def test_zero_or_two_operation_links_refuse_before_materialization(self):
        for cardinality in (0, 2):
            with (
                self.subTest(cardinality=cardinality),
                self.rolled_back_writer() as (session, scope),
            ):
                if cardinality == 0:
                    session.relations._connection.execute(
                        "DELETE FROM relation_adjacency WHERE relation_id=?", (self.identity,)
                    )
                else:
                    _link(
                        session,
                        scope,
                        CONVERSATION_CONTEXT_OPERATION,
                        None,
                        ("conversation", "brane", self.fixture.conversation),
                        ("operation", "brane", self.journal.operation_id),
                    )
                custom = _CustomRelations(session.relations)
                view = SimpleNamespace(
                    ownership=session.ownership, relations=custom, events=session.events
                )
                self.require_both(view, ResourceAuthorityError)
                self.assertEqual(custom.calls, [])

    def test_custom_store_keeps_missing_identity_and_participant_failures(self):
        def malformed(relation, participants):
            changed = replace(relation)
            object.__setattr__(changed, "participants", participants)
            return changed

        participants = self.original.participants
        cases = (
            ("valid", lambda value: value, None),
            ("missing", lambda value: None, ResourceAuthorityError),
            (
                "wrong identity",
                lambda value: replace(value, id="foreign-link"),
                ResourceAuthorityError,
            ),
            (
                "missing participant",
                lambda value: malformed(value, participants[:1]),
                ResourceAuthorityError,
            ),
            (
                "duplicated participant",
                lambda value: malformed(value, participants * 2),
                ResourceAuthorityError,
            ),
            (
                "reordered participants",
                lambda value: malformed(value, participants[::-1]),
                ResourceAuthorityError,
            ),
        )
        with self.fixture.provider.session(readonly=True) as session, session.read_snapshot():
            for name, transform, error in cases:
                with self.subTest(case=name):
                    custom = _CustomRelations(session.relations, transform)
                    view = SimpleNamespace(
                        ownership=session.ownership, relations=custom, events=session.events
                    )
                    self.require_both(view, error)
                    self.assertEqual(custom.calls, [(self.identity,), (self.identity,)])
            custom = _CustomRelations(session.relations, fail=True)
            self.require_both(
                SimpleNamespace(
                    ownership=session.ownership, relations=custom, events=session.events
                ),
                RelationReadError,
            )

    def test_committed_same_head_damage_refuses_public_progress_and_readback(self):
        status = self.journal.read_status()
        self.assertEqual(status.phase, "measuring")
        with self.fixture.provider.session() as session, session.transaction():
            before = session.history.current()
            head = session.events.head_sequence()
            session.relations._connection.execute(
                "UPDATE relation_participants SET role='wrong' WHERE relation_id=? AND position=1",
                (self.identity,),
            )
            self.assertEqual(session.history.current(), before)
        # Fixed progress validates participants directly. Status reads check adjacency first.
        with self.assertRaises(ResourceAuthorityError):
            self.journal.record_progress(self.command.progress)
        with self.assertRaises(RelationReadError):
            self.journal.read_status()
        with self.fixture.provider.session() as session, session.transaction():
            self.assertEqual(session.events.head_sequence(), head)
            session.relations._connection.execute(
                "UPDATE relation_participants SET role='conversation' "
                "WHERE relation_id=? AND position=1",
                (self.identity,),
            )
        self.assertEqual(self.journal.read_status(), status)

    def test_typed_resource_ownership_still_refuses_wrong_resource_types(self):
        for identity in (self.fixture.conversation, self.journal.operation_id):
            with self.subTest(resource=identity), self.rolled_back_writer() as (session, _):
                session.relations._connection.execute(
                    "UPDATE branes SET brane_type='core.message' WHERE id=?", (identity,)
                )
                self.require_both(session, ResourceAuthorityError)
