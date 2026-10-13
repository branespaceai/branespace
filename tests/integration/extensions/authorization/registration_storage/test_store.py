"""Adapter contract: canonical history, exact scopes, coherent reads and repair.

Publication admission below is an explicit fixture seam. Actual plugin origin
admission and administrative commands are exercised in test_activation.
"""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from unittest.mock import patch
from uuid import UUID, uuid4, uuid5

from branespace.kernel.domain.external_authorizations.registrations import ExternalRegistrationSlot
from branespace.kernel.ports.external_authorizations.registrations import (
    RegistrationPersistenceUnavailable,
    RegistrationPublicationConflict,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope, TransactionScopeError
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_CLIENT_REGISTRATION_SOURCE_RELATION,
    OAuthClientRegistration,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.registration_events import (
    REGISTRATION_EVENTS,
)
from tests.contract.authorization.registrations.test_client_registrations import (
    operator_origin,
    registration_payload,
)
from tests.integration.extensions.authorization.registration_storage.fixture import (
    RegistrationFixture,
    storage,
)


class RegistrationStoreContract(RegistrationFixture):
    @staticmethod
    def fixture_execute(session, statement):
        return session._connection.execute(statement)

    def publish(self, record, expected=None, *, admit=None):
        with self.provider.session() as session, session.transaction() as scope:
            store = session.registration_store(
                require_origin_current=(lambda *_: None) if admit is None else admit
            )
            return store.publish(
                scope=scope,
                expected=ExternalRegistrationSlot(record.payload["slot_digest"])
                if expected is None
                else expected,
                registration=record,
                actor_id="local.node.operator",
            )

    def facts(self):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return session.events.list_events_by_type(event_types=REGISTRATION_EVENTS)

    def operator_record(self):
        origin = operator_origin()
        with self.provider.session() as session, session.transaction():
            event = session.events.append(
                event_type="fixture.source.created", source="fixture", actor_id=None, payload={}
            )
            session.branes.create_brane(
                brane_id=origin["remote_source_brane_id"],
                brane_type="agent.tool.remote_source.custom.v1",
                source_event_id=event.id,
            )
        return OAuthClientRegistration(registration_payload(origin))

    def test_replacement_and_historical_replay_never_restore_a_superseded_record(self):
        first, second = self.candidate(str(uuid4())), self.candidate(str(uuid4()))
        self.publish(first)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            predecessor = self.inspection(session).get_slot(first.payload["slot_digest"])
        self.publish(second, predecessor)
        # Identical historical replay is metadata readback, not a new admission.
        self.assertEqual(self.publish(first, admit=self.deny_admission), first)
        with self.assertRaises(RegistrationPublicationConflict):
            self.publish(self.candidate(str(uuid4())), predecessor)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            store = self.inspection(session)
            self.assertEqual(store.get_current(first.payload["slot_digest"]), second)
            self.assertEqual(store.get_registration(first.payload["registration_id"]), first)
            self.assertEqual(store.get_slot(first.payload["slot_digest"]).revision, 2)
        self.assertEqual(len(self.facts()), 2)

    def test_two_writers_with_one_predecessor_publish_exactly_one_replacement(self):
        first = self.candidate(str(uuid4()))
        self.publish(first)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            predecessor = self.inspection(session).get_slot(first.payload["slot_digest"])
        barrier = Barrier(2)
        candidates = [self.candidate(str(uuid4())), self.candidate(str(uuid4()))]

        def compete(candidate):
            barrier.wait(5)
            try:
                self.publish(candidate, predecessor)
                return candidate
            except RegistrationPublicationConflict:
                return None

        with ThreadPoolExecutor(max_workers=2) as workers:
            results = tuple(workers.map(compete, candidates))
        winners = tuple(item for item in results if item is not None)
        self.assertEqual(len(winners), 1)
        self.assertEqual(len(self.facts()), 2)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                self.inspection(session).get_current(predecessor.slot_digest), winners[0]
            )

    def test_reader_holds_one_registration_history_while_another_writer_replaces_it(self):
        first, second = self.candidate(str(uuid4())), self.candidate(str(uuid4()))
        self.publish(first)
        written = Event()

        def replace(predecessor):
            with self.provider.session() as writer, writer.transaction() as scope:
                store = writer.registration_store(require_origin_current=lambda *_: None)
                result = store.publish(
                    scope=scope,
                    expected=predecessor,
                    registration=second,
                    actor_id="local.node.operator",
                )
                written.set()
            return result

        with ThreadPoolExecutor(max_workers=1) as worker:
            with self.provider.session(readonly=True) as session, session.read_snapshot():
                store = self.inspection(session)
                predecessor = store.get_slot(first.payload["slot_digest"])
                outcome = worker.submit(replace, predecessor)
                self.assertTrue(written.wait(5))
                self.assertEqual(store.get_slot(predecessor.slot_digest), predecessor)
                self.assertEqual(store.get_current(predecessor.slot_digest), first)
                self.assertIsNone(store.get_registration(second.payload["registration_id"]))
            self.assertEqual(outcome.result(timeout=6), second)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(self.inspection(session).get_current(predecessor.slot_digest), second)

    def test_missing_and_corrupt_projection_fail_closed_and_rebuild_without_admission(self):
        saved = self.operator_record()
        self.publish(saved)
        for damage in (
            "DELETE FROM external_authorization_registration_slots",
            "UPDATE external_authorization_registration_slots SET revision=99",
            "DELETE FROM relations WHERE relation_type='connection.authorization.oauth.client_registration.source.v1'",
        ):
            with self.subTest(damage=damage):
                with self.provider.session() as session, session.transaction():
                    self.fixture_execute(session, damage)
                with self.reopen().session() as session:
                    store = self.inspection(session)
                    with self.assertRaises(RegistrationPersistenceUnavailable):
                        store.get_current(saved.payload["slot_digest"])
                    with session.transaction() as scope:
                        store.rebuild(scope=scope, slot_digest=saved.payload["slot_digest"])
                    self.assertEqual(store.get_current(saved.payload["slot_digest"]), saved)
        self.assertEqual(len(self.facts()), 1)

    def test_operator_relation_binds_the_exact_source_and_rejects_an_extra_relation(self):
        saved = self.operator_record()
        self.publish(saved)
        identity = saved.payload["registration_id"]
        relation_id = str(uuid5(UUID(identity), OAUTH_CLIENT_REGISTRATION_SOURCE_RELATION))
        with self.provider.session() as session:
            with session.read_snapshot():
                expected = session.relations.get_relation(relation_id)
                self.assertEqual(
                    [p.target_id for p in expected.participants],
                    [identity, saved.payload["origin"]["remote_source_brane_id"]],
                )
            with session.transaction():
                session.relations.create_relation(
                    relation_id=str(uuid4()),
                    relation_type=expected.relation_type,
                    source_event_id=expected.source_event_id,
                    participants=expected.participants,
                )
            with self.assertRaises(RegistrationPersistenceUnavailable):
                self.inspection(session).get_current(saved.payload["slot_digest"])

    def test_brane_provenance_cannot_be_substituted(self):
        saved = self.candidate(str(uuid4()))
        self.publish(saved)
        with self.provider.session() as session:
            with session.transaction():
                self.fixture_execute(
                    session,
                    "UPDATE branes SET brane_type='fixture.corrupt' "
                    "WHERE brane_type='connection.authorization.oauth.client_registration.v1'",
                )
            with self.assertRaises(RegistrationPersistenceUnavailable):
                self.inspection(session).get_current(saved.payload["slot_digest"])

    def test_foreign_forged_expired_and_readonly_scopes_cannot_publish(self):
        saved = self.candidate(str(uuid4()))
        command = dict(
            expected=ExternalRegistrationSlot(saved.payload["slot_digest"]),
            registration=saved,
            actor_id="local.node.operator",
        )
        with self.provider.session() as writer:
            store = writer.registration_store(require_origin_current=self.deny_admission)
            with writer.transaction() as scope:
                for invalid in (None, TransactionScope()):
                    with self.assertRaises(TransactionScopeError):
                        store.publish(scope=invalid, **command)
                with (
                    self.provider.session(readonly=True) as foreign,
                    foreign.read_snapshot(),
                    self.assertRaises(TransactionScopeError),
                ):
                    self.inspection(foreign).publish(scope=scope, **command)
            with self.assertRaises(TransactionScopeError):
                store.publish(scope=scope, **command)
            with writer.read_snapshot(), self.assertRaises(TransactionScopeError):
                store.publish(scope=TransactionScope(), **command)
        self.assertEqual(self.facts(), ())

    def test_origin_denial_and_wrong_actor_leave_no_registration_fact(self):
        saved = self.candidate(str(uuid4()))

        def deny(*_):
            raise RegistrationPublicationConflict

        with self.assertRaises(RegistrationPublicationConflict):
            self.publish(saved, admit=deny)
        with self.provider.session() as session, session.transaction() as scope:
            store = session.registration_store(require_origin_current=self.deny_admission)
            with self.assertRaises(RegistrationPublicationConflict):
                store.publish(
                    scope=scope,
                    expected=ExternalRegistrationSlot(saved.payload["slot_digest"]),
                    registration=saved,
                    actor_id="fixture.remote",
                )
        self.assertEqual(self.facts(), ())

    def test_failure_after_event_append_rolls_back_even_when_outer_writer_catches_it(self):
        saved = self.candidate(str(uuid4()))
        with self.provider.session() as session, session.transaction() as scope:
            store = session.registration_store(require_origin_current=lambda *_: None)
            with (
                patch.object(store._branes, "create_brane", side_effect=RuntimeError("synthetic")),
                self.assertRaises(RegistrationPersistenceUnavailable),
            ):
                store.publish(
                    scope=scope,
                    expected=ExternalRegistrationSlot(saved.payload["slot_digest"]),
                    registration=saved,
                    actor_id="local.node.operator",
                )
            session.events.append(
                event_type="fixture.survived", source="fixture", actor_id=None, payload={}
            )
        self.assertEqual(self.facts(), ())
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.branes.get_brane(saved.payload["registration_id"]))
            self.assertEqual(
                len(session.events.list_events_by_type(event_types=("fixture.survived",))), 1
            )

    def test_registration_identity_cannot_be_reused_for_another_slot(self):
        first = self.candidate(str(uuid4()))
        self.publish(first)
        other = self.operator_record()
        conflicting = OAuthClientRegistration(
            dict(other.payload) | {"registration_id": first.payload["registration_id"]}
        )
        with self.assertRaises(RegistrationPublicationConflict):
            self.publish(conflicting)
        self.assertEqual(len(self.facts()), 1)


class SQLiteRegistrationStoreTests(RegistrationStoreContract, unittest.TestCase):
    setUp = RegistrationFixture.sqlite_setup
    reopen = storage.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLRegistrationStoreTests(RegistrationStoreContract, unittest.TestCase):
    setUp = RegistrationFixture.postgres_setup
    reopen = storage.PostgreSQLConversationStorageTests.reopen
