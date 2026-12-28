"""Adapter contract: canonical history, exact scopes, coherent reads and repair.

Publication admission below is an explicit fixture seam. Actual plugin origin
admission and administrative commands are exercised in test_activation.
"""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from uuid import uuid4

from branespace.kernel.domain.external_authorizations.registrations import ExternalRegistrationSlot
from branespace.kernel.ports.external_authorizations.registrations import (
    RegistrationPersistenceUnavailable,
    RegistrationPublicationConflict,
)
from branespace.kernel.services.connections.oauth._journals.registration_events import (
    REGISTRATION_EVENTS,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthClientRegistration,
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
