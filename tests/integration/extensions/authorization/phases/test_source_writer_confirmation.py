"""Initial sign-in keeps complete source confirmation inside its serialized writer."""

import os
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from branespace.data_layer.common.authorization_journal.phase.source_confirmation import (
    ClosedSourceConfirmationReader,
)
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangesUnavailable,
)
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.integration.extensions.authorization.registration_storage.fixture import storage
from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
    SelectionFixture,
)
from tests.integration.extensions.authorization.registration_storage.test_discovery_writer import (
    DiscoveryWriterContract,
)


class SourceWriterConfirmationContract(SelectionFixture):
    presenter = DiscoveryWriterContract.presenter
    documents = DiscoveryWriterContract.documents
    network = DiscoveryWriterContract.network
    attempt = DiscoveryWriterContract.attempt
    select_current = DiscoveryWriterContract.select_current
    inspect = DiscoveryWriterContract.inspect
    complete_initial_sign_in = DiscoveryWriterContract.complete_initial_sign_in

    def test_confirmation_eligibility_does_not_invoke_self_restoring_descriptor(self):
        original = ClosedSourceConfirmationReader.observe_phase
        calls = []

        class Refused(Exception):
            pass

        class Replacement:
            def __get__(self, instance, owner):
                calls.append(instance)
                owner.observe_phase = original

                def refuse(request, *, cursor=None):
                    raise Refused

                return refuse

        self.select_current()
        with self.presenter(), self.network(), self.attempt() as attempt:
            before = self.inspect()
            with (
                patch.object(ClosedSourceConfirmationReader, "observe_phase", Replacement()),
                self.assertRaises(Refused),
            ):
                attempt._writer(lambda store, effects, admission, scope, resolve: resolve())
            self.assertEqual(calls, [attempt._source_confirmation])
            self.assertEqual(self.inspect(), before)
            self.assertFalse(self.sockets)

    def test_native_reader_eligibility_does_not_invoke_self_restoring_descriptor(self):
        calls = []

        class Refused(Exception):
            pass

        self.select_current()
        with self.presenter(), self.network(), self.attempt() as attempt:
            reader = attempt._source_confirmation._reader
            dialect = attempt._source_reader._components.dialect
            name = (
                "observe_oauth_confirmation"
                if dialect in ("mysql", "oracle", "sqlserver")
                else "observe_phase"
            )
            original = getattr(type(reader), name)

            class Replacement:
                def __get__(self, instance, owner):
                    calls.append(instance)
                    setattr(owner, name, original)

                    def refuse(request, *, cursor=None):
                        raise Refused

                    return refuse

            before = self.inspect()
            with patch.object(type(reader), name, Replacement()), self.assertRaises(Refused):
                attempt._writer(lambda store, effects, admission, scope, resolve: resolve())
            self.assertEqual(calls, [reader])
            self.assertEqual(self.inspect(), before)
            self.assertFalse(self.sockets)

    def test_closed_confirmation_reader_cannot_confirm_from_an_open_writer(self):
        self.select_current()
        with self.presenter(), self.network(), self.attempt() as attempt:
            before = self.inspect()
            attempt._source_confirmation.close()
            with self.assertRaises(ProfilePreparationChangesUnavailable):
                attempt._writer(lambda store, effects, admission, scope, resolve: resolve())
            self.assertEqual(self.inspect(), before)
            self.assertFalse(self.sockets)

    def test_owned_confirmation_does_not_release_after_lost_commit_acknowledgement(self):
        from branespace.app.services.governance.authorizations.ceremony.discovery import (
            OAuthDiscoveryOutcomeUnknown,
            OAuthDiscoveryUnavailable,
        )

        phase_session = type(self.provider).phase_session

        @contextmanager
        def lose_reply(provider, **options):
            with phase_session(provider, **options) as owner:

                class LostReplyOwner:
                    def __getattr__(self, name):
                        return getattr(owner, name)

                    @contextmanager
                    def observation_phase(self, acquire, confirm, *, writer=False):
                        with owner.observation_phase(acquire, confirm, writer=writer) as result:
                            yield result
                        if writer:
                            raise TransactionCommitOutcomeUnknownError("synthetic lost reply")

                yield LostReplyOwner()

        self.select_current()
        with self.presenter(), self.network(), self.attempt() as attempt:
            before = self.inspect()
            with (
                patch.object(type(self.provider), "phase_session", lose_reply),
                self.assertRaises(OAuthDiscoveryOutcomeUnknown),
            ):
                attempt._writer(lambda store, effects, admission, scope, resolve: resolve())
            self.assertTrue(attempt._uncertain)
            with self.assertRaises(OAuthDiscoveryUnavailable):
                attempt._check_current()
            self.assertEqual(self.inspect(), before)
            self.assertFalse(self.sockets)


class SQLiteSourceWriterConfirmationTests(SourceWriterConfirmationContract, unittest.TestCase):
    setUp = SelectionFixture.sqlite_setup
    reopen = storage.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSourceWriterConfirmationTests(SourceWriterConfirmationContract, unittest.TestCase):
    setUp = SelectionFixture.postgres_setup
    reopen = storage.PostgreSQLConversationStorageTests.reopen
