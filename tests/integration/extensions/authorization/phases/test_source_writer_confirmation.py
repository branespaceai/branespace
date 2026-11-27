"""Initial sign-in keeps complete source confirmation inside its serialized writer."""

import os
import sys
import unittest
from contextlib import ExitStack, contextmanager
from unittest.mock import patch

from branespace.data_layer.common.authorization_journal.ceremony.projection.access import (
    ProjectionAccess,
)
from branespace.data_layer.common.authorization_journal.phase.source_confirmation import (
    ClosedSourceConfirmationReader,
)
from branespace.data_layer.common.authorization_journal.phase.source_observation import (
    SourcePhaseReader,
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

    def test_complete_sign_in_reacquires_sources_on_each_original_writer(self):
        reads = []
        read_code = SourcePhaseReader._read.__code__
        previous = sys.getprofile()

        def observe(frame, event, argument):
            if event == "call" and frame.f_code is read_code:
                reads.append(frame.f_locals["connection"])
            if previous is not None:
                previous(frame, event, argument)

        sys.setprofile(observe)
        try:
            self.complete_initial_sign_in(allow_refresh=True)
        finally:
            sys.setprofile(previous)
        # Every one of the twenty live journal writers acquires its complete
        # source facts and freshly confirms them; no confirmation query is lost.
        self.assertEqual(len(reads), 40)
        for index in range(0, len(reads), 2):
            self.assertIs(reads[index], reads[index + 1], f"source writer {index // 2 + 1}")

    def test_explicit_confirmation_keeps_its_refusal_for_writers_and_reads(self):
        calls = []

        class Refused(Exception):
            pass

        class Confirmation:
            def observe_phase(self, request, *, cursor=None):
                calls.append(cursor)
                raise Refused

        self.select_current()
        with self.presenter(), self.network(), self.attempt() as attempt:
            before = self.inspect()
            with patch.object(attempt, "_source_confirmation", Confirmation()):
                for execute in (attempt._writer, attempt._reader):
                    with self.assertRaises(Refused):
                        execute(lambda store, effects, admission, scope, resolve: resolve())
            self.assertEqual(len(calls), 2)
            self.assertTrue(all(cursor is not None for cursor in calls))
            self.assertEqual(self.inspect(), before)
            self.assertFalse(self.sockets)

    def test_replaced_native_confirmation_reader_keeps_its_refusal(self):
        calls = []

        class Refused(Exception):
            pass

        def refuse(request, *, cursor=None):
            calls.append(cursor)
            raise Refused

        self.select_current()
        with self.presenter(), self.network(), self.attempt() as attempt:
            reader = attempt._source_confirmation._reader
            dialect = attempt._source_reader._components.dialect
            name = (
                "observe_oauth_confirmation"
                if dialect in ("mysql", "oracle", "sqlserver")
                else "observe_phase"
            )
            before = self.inspect()
            with patch.object(reader, name, refuse), self.assertRaises(Refused):
                attempt._writer(lambda store, effects, admission, scope, resolve: resolve())
            self.assertEqual(len(calls), 1)
            self.assertEqual(self.inspect(), before)
            self.assertFalse(self.sockets)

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

    def test_source_reader_replaced_after_acquisition_keeps_independent_failure(self):
        calls = []

        def refuse(*args, **kwargs):
            calls.append(True)
            raise ValueError("synthetic source reader refusal")

        self.select_current()
        with self.presenter(), self.network(), self.attempt() as attempt:
            before = self.inspect()
            with ExitStack() as patches:

                def replace_reader(store, effects, admission, scope, resolve):
                    resolve()
                    patches.enter_context(patch.object(SourcePhaseReader, "_read", refuse))

                with self.assertRaises(ProfilePreparationChangesUnavailable):
                    attempt._writer(replace_reader)
            self.assertEqual(calls, [True])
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

    def test_confirmation_reacquires_and_rejects_missing_canonical_source(self):
        read, removed = ProjectionAccess.read, []

        def omit_connection(access, *args, **kwargs):
            rows = read(access, *args, **kwargs)
            result = []
            for row in rows:
                if row.get("record_role") == "input_connection":
                    removed.append(True)
                else:
                    result.append(row)
            return tuple(result)

        self.select_current()
        with self.presenter(), self.network(), self.attempt() as attempt:
            before = self.inspect()
            with ExitStack() as patches:

                def remove_witness(store, effects, admission, scope, resolve):
                    resolve()
                    patches.enter_context(patch.object(ProjectionAccess, "read", omit_connection))

                with self.assertRaises(ProfilePreparationChangesUnavailable):
                    attempt._writer(remove_witness)
            self.assertEqual(removed, [True])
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
