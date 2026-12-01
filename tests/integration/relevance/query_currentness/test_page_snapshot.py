"""Source-page continuation uses its original native disclosure snapshot."""

import unittest
from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.services.relevance.sources.query_access import RelevanceQuerySourceAccess
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.relevance.custody import test_selected_sources as fixture
from tests.integration.relevance.runtime import test_selected_retrieval as native_fixture


@contextmanager
def candidate_pages():
    with patch.object(
        RelevanceQuerySourceAccess,
        "_continuation_in_snapshot",
        RelevanceQuerySourceAccess._coherent_continuation,
    ):
        yield


class SourcePageSnapshotContract:
    def _cleanup_case(self):
        if self.case.doCleanups() is not True:
            self.fail("Nested selected fixture cleanup failed.")

    def setUp(self):
        self.case = self.fixture_type("runTest")
        self.addCleanup(self._cleanup_case)
        self.case.setUp()

    def test_all_bounded_pages_and_append_invalidation_are_preserved(self):
        with candidate_pages():
            self.case.test_selected_pages_cover_every_message_with_bounded_content()

    def test_authority_expiry_during_content_read_withholds_page(self):
        with candidate_pages():
            self.case.test_authority_expiry_during_content_read_discards_page()

    def test_native_exit_failure_after_materialization_withholds_page(self):
        self.case.arrange()
        self.case.message(self.case.focus)
        access = self.case.access()
        original = access._storage
        materialized = []
        decode = fixture.MessageContentReader.get_bounded

        def content(*args, **values):
            result = decode(*args, **values)
            materialized.append(True)
            return result

        @contextmanager
        def failed_exit():
            with original() as owner:
                yield owner
            raise CoreStorageUnavailable("Synthetic native cleanup failure")

        with (
            candidate_pages(),
            patch.object(access, "_storage", failed_exit),
            patch.object(fixture.MessageContentReader, "get_bounded", content),
            self.assertRaises(CoreStorageUnavailable),
        ):
            access.read_focus_page(include_text=True)
        self.assertTrue(materialized)

    def _pinned_source_fixture(self):
        self.case.arrange()
        self.case.message(self.case.focus)
        with self.case.storage.session(readonly=True) as session:
            self.case.history = session.admitted_history

    def test_false_source_cleanup_withholds_constructor_and_both_pages(self):
        self._pinned_source_fixture()
        provider = self.case.storage
        focus = self.case.focus_value()
        ordinary, phased = type(provider).session, type(provider).phase_session

        def construct(history):
            return RelevanceQuerySourceAccess(
                app_home=self.case.home,
                focus=focus.context_focus,
                query=focus.authority_query,
                require_authority=lambda: True,
                target_authority_id=fixture.AUTHORITY,
                storage_provider=provider,
                expected_history=history,
            )

        with (
            patch.object(type(provider), "session", side_effect=AssertionError("unexpected read")),
            patch.object(
                type(provider), "phase_session", side_effect=AssertionError("unexpected phase")
            ),
        ):
            access = construct(self.case.history)

        def unconfirm(session):
            receipt = session._fact_cleanup_receipt
            self.assertIs(receipt.confirmed, True)
            receipt.confirmed = False

        @contextmanager
        def unconfirmed_ordinary(selected, **kwargs):
            with ordinary(selected, **kwargs) as session:
                yield session
            unconfirm(session)

        cleanup_error = "Source read cleanup is unconfirmed"
        with (
            patch.object(type(provider), "session", unconfirmed_ordinary),
            self.assertRaisesRegex(CoreStorageUnavailable, cleanup_error),
        ):
            construct(None)

        @contextmanager
        def unconfirmed_phase(selected, **kwargs):
            with phased(selected, **kwargs) as phase:
                yield phase
            unconfirm(phase._session)

        original_storage = access._storage

        @contextmanager
        def source_unconfirmed():
            with (
                patch.object(type(provider), "phase_session", unconfirmed_phase),
                original_storage() as source,
            ):
                yield source

        decoded = []
        get = fixture.MessageContentReader.get_bounded

        def decode(*args, **kwargs):
            result = get(*args, **kwargs)
            decoded.append(True)
            return result

        with (
            patch.object(access, "_storage", source_unconfirmed),
            patch.object(fixture.MessageContentReader, "get_bounded", decode),
        ):
            with self.assertRaisesRegex(CoreStorageUnavailable, cleanup_error):
                access.read_focus_page(include_text=True)
            self.assertTrue(decoded)
            with self.assertRaisesRegex(CoreStorageUnavailable, cleanup_error):
                access.read_feedback_page()

    def test_source_identity_at_snapshot_edges_and_retirement_are_preserved(self):
        from contextlib import ExitStack
        from dataclasses import replace
        from uuid import uuid4

        from branespace.app.services.relevance.sources.storage import relevance_source_read
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        self._pinned_source_fixture()
        with relevance_source_read(
            provider=self.case.storage,
            expected_history=self.case.history,
        ) as source:
            identity = source.session.local_identity.read()
            changed = replace(identity, principal_id=str(uuid4()))
            with (
                patch.object(source.session.local_identity, "read", return_value=changed),
                self.assertRaises(CoreStorageUnavailable),
                source.snapshot(),
            ):
                self.fail("Changed identity admitted")
            with (
                self.assertRaises(CoreStorageUnavailable),
                ExitStack() as changed_read,
                source.snapshot(),
            ):
                changed_read.enter_context(
                    patch.object(
                        source.session.local_identity,
                        "read",
                        return_value=changed,
                    )
                )
            with source.snapshot():
                source.require_owned_conversation(self.case.focus)
        with self.assertRaises(TransactionScopeError), source.snapshot():
            self.fail("Retired source reused")

    def test_unpinned_source_chooses_original_before_phase_acquisition(self):
        self._pinned_source_fixture()
        provider = self.case.storage
        focus = self.case.focus_value()
        with patch.object(
            type(provider), "phase_session", side_effect=AssertionError("native phase")
        ):
            access = RelevanceQuerySourceAccess(
                app_home=self.case.home,
                focus=focus.context_focus,
                query=focus.authority_query,
                require_authority=lambda: True,
                target_authority_id=fixture.AUTHORITY,
                storage_provider=provider,
            )
        self.assertEqual(access._history, self.case.history)


class SQLiteSourcePageSnapshotTests(SourcePageSnapshotContract, unittest.TestCase):
    fixture_type = fixture.SQLiteSelectedSourcesTests


@unittest.skipIf(
    getattr(fixture.PostgreSQLSelectedSourcesTests, "__unittest_skip__", False),
    getattr(
        fixture.PostgreSQLSelectedSourcesTests,
        "__unittest_skip_why__",
        "native fixture unavailable",
    ),
)
class PostgreSQLSourcePageSnapshotTests(SourcePageSnapshotContract, unittest.TestCase):
    fixture_type = fixture.PostgreSQLSelectedSourcesTests


def _native_source_fixture(retrieval_fixture):
    return type(
        "SelectedSourcePageFixture",
        (fixture.SelectedSourcesContract, unittest.TestCase),
        {"setUp": retrieval_fixture.setUp},
    )


@unittest.skipUnless(native_fixture.MYSQL_AVAILABLE, native_fixture.MYSQL_REQUIRED)
class MySQLSourcePageSnapshotTests(SourcePageSnapshotContract, unittest.TestCase):
    fixture_type = _native_source_fixture(native_fixture.MySQLSelectedRetrievalTests)


@unittest.skipUnless(native_fixture.ORACLE_AVAILABLE, native_fixture.ORACLE_REQUIRED)
class OracleSourcePageSnapshotTests(SourcePageSnapshotContract, unittest.TestCase):
    fixture_type = _native_source_fixture(native_fixture.OracleSelectedRetrievalTests)


@unittest.skipUnless(native_fixture.SQLSERVER_AVAILABLE, native_fixture.SQLSERVER_REQUIRED)
class SQLServerSourcePageSnapshotTests(SourcePageSnapshotContract, unittest.TestCase):
    fixture_type = _native_source_fixture(native_fixture.SQLServerSelectedRetrievalTests)
