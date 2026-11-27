"""Real selected transactions around the callback/authority/effect boundary."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from threading import Event, get_ident
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.memory.provider_databases.commands import (
    _MemoryProviderSessionAuthority,
)
from branespace.app.services.memory.provider_databases.corpus_controller import (
    SelectedMemoryCorpusController,
    _ReadCompletion,
)
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseSessionOutcome as Outcome,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionCommitOutcomeUnknownError,
    TransactionOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.plugin_api.memory.corpus_v1 import MemoryCorpusUnavailable
from tests.integration.memory.provider_database.test_selected_corpus import MemoryCorpusContract
from tests.integration.relevance.storage.fixture import (
    SelectedMySQLRecordFixture,
    SelectedOracleRecordFixture,
    SelectedPostgreSQLRecordFixture,
    SelectedSQLServerRecordFixture,
    SQLiteVectorFixture,
)


class CorpusControllerTests(SQLiteVectorFixture, unittest.TestCase):
    facts = MemoryCorpusContract.facts
    publish = MemoryCorpusContract.publish

    def controller(
        self,
        facts,
        *,
        purpose="observe",
        pin=None,
        authority=lambda: None,
        provider=None,
        session_authority=None,
    ):
        owner, observation, _generation, _items = facts
        return SelectedMemoryCorpusController(
            storage_provider=provider or self.provider,
            owner=owner,
            purpose=purpose,
            generation_pin=pin,
            causal_exclusion_id=observation.causal_exclusion_id,
            observation=observation if purpose == "observe" else None,
            require_authority=authority,
            require_session_authority=session_authority,
        )

    def test_session_authority_uses_callback_transaction_and_retires_with_it(self):
        facts, sessions, receipts = self.facts(), [], []

        def authority(session):
            session.require_coherent_read()
            sessions.append(session)
            receipts.append(
                session.memory_corpus.read_receipt(
                    owner=facts[0], observation_id=facts[1].observation_id
                )
            )

        with self.controller(facts, session_authority=authority) as operation:
            operation.provider_context.with_transaction(lambda view: view.reserve())
        self.assertEqual(len(sessions), 1)
        self.assertIsNone(receipts[0])
        with self.assertRaises(TransactionScopeError):
            sessions[0].require_coherent_read()
        self.assertEqual(operation.freeze_and_revoke().sessions[0].outcome, Outcome.KNOWN_COMMITTED)

    def test_generic_session_authority_keeps_full_outer_guard(self):
        outside, inside = [], []

        class GenericCheck:
            def require_selected_provider(self, provider):
                raise AssertionError("A generic callback cannot opt into the closed guard")

            def __call__(self, session):
                session.require_coherent_read()
                inside.append(True)

        with self.controller(
            self.facts(), authority=lambda: outside.append(True), session_authority=GenericCheck()
        ) as operation:
            operation.provider_context.with_transaction(lambda view: view.reserve())
        self.assertEqual((len(outside), len(inside)), (4, 1))

    def test_session_authority_rejection_after_callback_rolls_back(self):
        facts, calls, allowed = self.facts(), [], [True]

        def authority(session):
            session.require_coherent_read()
            calls.append(True)

        def fresh_authority():
            if not allowed[0]:
                raise PermissionError("synthetic current authority changed")

        def work(view):
            view.reserve()
            allowed[0] = False

        with (
            self.controller(
                facts, authority=fresh_authority, session_authority=authority
            ) as operation,
            self.assertRaises(MemoryCorpusUnavailable),
        ):
            operation.provider_context.with_transaction(work)
        self.assertEqual(len(calls), 1)
        self.assertEqual(
            operation.freeze_and_revoke().sessions[0].outcome, Outcome.KNOWN_ROLLED_BACK
        )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(
                session.memory_corpus.read_receipt(
                    owner=facts[0], observation_id=facts[1].observation_id
                )
            )

    def test_session_authority_keeps_fresh_post_commit_rejection(self):
        facts, outside, inside = self.facts(), [], []

        def outside_authority():
            outside.append(True)
            if len(outside) == 4:
                raise PermissionError("synthetic post-commit denial")

        def inside_authority(session):
            session.require_coherent_read()
            inside.append(True)

        with (
            self.controller(
                facts, authority=outside_authority, session_authority=inside_authority
            ) as operation,
            self.assertRaises(MemoryCorpusUnavailable),
        ):
            operation.provider_context.with_transaction(lambda view: view.reserve())
        self.assertEqual((len(outside), len(inside)), (4, 1))
        self.assertEqual(operation.freeze_and_revoke().sessions[0].outcome, Outcome.KNOWN_COMMITTED)

    def test_committed_state_reopens_without_sql_or_owner_selection(self):
        facts = self.facts()
        with self.controller(facts) as operation:
            context = operation.provider_context

            def retain(view):
                for name in ("execute", "fetch_one", "connection", "owner"):
                    self.assertFalse(hasattr(view, name))
                view.reserve()
                return view.retain(generation=facts[2], items=facts[3])

            receipt = context.with_transaction(retain)
        self.assertEqual(operation.freeze_and_revoke().sessions[0].outcome, Outcome.KNOWN_COMMITTED)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.memory_corpus.read_receipt(
                    owner=facts[0], observation_id=facts[1].observation_id
                ),
                receipt,
            )
        with self.assertRaises(MemoryCorpusUnavailable):
            context.with_transaction(lambda view: view.snapshot())

    def test_view_expires_and_cannot_cross_threads_or_reenter(self):
        facts = self.facts()
        with self.controller(facts) as operation:

            def work(view):
                with ThreadPoolExecutor(1) as executor, self.assertRaises(MemoryCorpusUnavailable):
                    executor.submit(view.snapshot).result()
                with self.assertRaises(MemoryCorpusUnavailable):
                    operation.provider_context.with_transaction(lambda inner: inner.snapshot())
                with self.assertRaises(MemoryCorpusUnavailable):
                    operation.require_outside_transaction()
                return view

            stale = operation.provider_context.with_transaction(work)
            with self.assertRaises(MemoryCorpusUnavailable):
                stale.snapshot()
            operation.require_outside_transaction()

    def test_failed_callback_rolls_back_and_revokes(self):
        facts = self.facts()
        with self.controller(facts) as operation:

            def fail(view):
                view.reserve()
                view.retain(generation=facts[2], items=facts[3])
                raise ValueError("synthetic private marker")

            with self.assertRaises(MemoryCorpusUnavailable) as caught:
                operation.provider_context.with_transaction(fail)
            self.assertNotIn("private marker", str(caught.exception))
        self.assertEqual(
            operation.freeze_and_revoke().sessions[0].outcome, Outcome.KNOWN_ROLLED_BACK
        )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(
                session.memory_corpus.read_receipt(
                    owner=facts[0], observation_id=facts[1].observation_id
                )
            )

    def test_lost_commit_acknowledgement_stays_unknown_without_retry(self):
        facts = self.facts()
        calls = []

        @contextmanager
        def session(**kwargs):
            with self.provider.session(**kwargs) as native:

                @contextmanager
                def transaction():
                    with native.transaction() as scope:
                        yield scope
                    calls.append("commit")
                    raise TransactionCommitOutcomeUnknownError("synthetic lost acknowledgement")

                yield SimpleNamespace(
                    transaction=transaction,
                    memory_corpus=native.memory_corpus,
                    require_rolled_back=native.require_rolled_back,
                )

        with (
            self.controller(facts, provider=SimpleNamespace(session=session)) as operation,
            self.assertRaises(MemoryCorpusUnavailable),
        ):
            operation.provider_context.with_transaction(lambda view: view.reserve())
        snapshot = operation.freeze_and_revoke()
        self.assertTrue(snapshot.outcome_unknown)
        self.assertEqual(calls, ["commit"])
        with self.provider.session(readonly=True) as native, native.read_snapshot():
            self.assertEqual(
                native.memory_corpus.read_receipt(
                    owner=facts[0], observation_id=facts[1].observation_id
                ).disposition,
                "reserved",
            )

    def test_authority_loss_before_commit_rolls_back(self):
        facts, allowed = self.facts(), [True]

        def authority():
            if not allowed[0]:
                raise PermissionError("synthetic authority changed")

        with self.controller(facts, authority=authority) as operation:

            def work(view):
                view.reserve()
                allowed[0] = False

            with self.assertRaises(MemoryCorpusUnavailable):
                operation.provider_context.with_transaction(work)
        self.assertEqual(
            operation.freeze_and_revoke().sessions[0].outcome, Outcome.KNOWN_ROLLED_BACK
        )

    def test_authority_loss_after_commit_preserves_commit_evidence(self):
        facts, calls = self.facts(), []

        def authority():
            calls.append(True)
            if len(calls) == 5:
                raise PermissionError("synthetic post-commit denial")

        with (
            self.controller(facts, authority=authority) as operation,
            self.assertRaises(MemoryCorpusUnavailable),
        ):
            operation.provider_context.with_transaction(lambda view: view.reserve())
        self.assertEqual(operation.freeze_and_revoke().sessions[0].outcome, Outcome.KNOWN_COMMITTED)

    def test_async_or_generator_results_do_not_escape_transaction(self):
        for kind in ("coroutine", "generator"):
            with self.subTest(kind=kind):
                facts = self.facts()

                async def deferred():
                    return None

                def stream():
                    yield None

                with self.controller(facts) as operation:

                    def work(view, result_kind=kind):
                        view.reserve()
                        return deferred() if result_kind == "coroutine" else stream()

                    with self.assertRaises(MemoryCorpusUnavailable):
                        operation.provider_context.with_transaction(work)
                self.assertEqual(
                    operation.freeze_and_revoke().sessions[0].outcome, Outcome.KNOWN_ROLLED_BACK
                )

    def test_recall_and_pin_cannot_write_or_read_other_observations(self):
        facts = self.facts()
        self.publish(facts)
        for purpose, method in (
            ("pin", "reserve"),
            ("pin", "observation"),
            ("pin", "read_page"),
            ("recall", "reserve"),
            ("recall", "observation"),
        ):
            with (
                self.subTest(purpose=purpose, method=method),
                self.controller(
                    facts,
                    purpose=purpose,
                    pin=None if purpose == "pin" else facts[2].generation_pin,
                ) as operation,
            ):
                self.assertEqual(
                    operation.provider_context.with_transaction(
                        lambda view: view.snapshot()
                    ).generation,
                    facts[2],
                )
                with self.assertRaises(MemoryCorpusUnavailable):
                    operation.provider_context.with_transaction(
                        lambda view, action=method: getattr(view, action)()
                    )

    def test_changed_pin_is_rejected(self):
        facts = self.facts()
        self.publish(facts)
        with (
            self.controller(facts, purpose="recall", pin="stale") as operation,
            self.assertRaises(MemoryCorpusUnavailable),
        ):
            operation.provider_context.with_transaction(lambda view: view.snapshot())

    def test_interrupt_during_callback_fences_writes_and_records_uncertainty(self):
        facts = self.facts()
        with self.controller(facts) as operation:

            def interrupted(view):
                view.reserve()
                frozen = operation.interrupt_and_revoke()
                self.assertTrue(frozen.outcome_unknown)
                view.decline()

            with self.assertRaises(MemoryCorpusUnavailable):
                operation.provider_context.with_transaction(interrupted)
        self.assertTrue(operation.freeze_and_revoke().outcome_unknown)

    def test_cross_thread_idle_revocation_leaves_no_native_session_open(self):
        for make_callback in (False, True):
            with self.subTest(make_callback=make_callback):
                self._assert_idle_revocation_closes_session(make_callback)

    def _assert_idle_revocation_closes_session(self, make_callback):
        opened, closed, operations = [], [], []
        ready, release = Event(), Event()

        @contextmanager
        def session(**kwargs):
            with self.provider.session(**kwargs) as native:
                opened.append(get_ident())
                try:
                    yield native
                finally:
                    closed.append(get_ident())

        def worker():
            operation = self.controller(self.facts(), provider=SimpleNamespace(session=session))
            operation.__enter__()
            try:
                if make_callback:
                    operation.provider_context.with_transaction(lambda view: view.snapshot())
                operations.append(operation)
                ready.set()
                if not release.wait(5):
                    raise AssertionError("Idle owner thread was not released")
            finally:
                operation.freeze_and_revoke()

        with ThreadPoolExecutor(max_workers=1) as executor:
            result = executor.submit(worker)
            try:
                self.assertTrue(ready.wait(3))
                snapshot = operations[0].interrupt_and_revoke()
                self.assertEqual(len(snapshot.sessions), int(make_callback))
                self.assertFalse(snapshot.outcome_unknown)
                self.assertEqual(closed, opened)
            finally:
                release.set()
                result.result(timeout=3)

    def test_initial_and_between_callback_denials_are_sanitized_and_revoke(self):
        for deny_initially in (True, False):
            with self.subTest(deny_initially=deny_initially):
                allowed = [not deny_initially]

                def authority(current=allowed):
                    if not current[0]:
                        raise PermissionError("synthetic private authority marker")

                operation = self.controller(self.facts(), authority=authority)
                if not deny_initially:
                    operation.__enter__()
                    allowed[0] = False
                with self.assertRaises(MemoryCorpusUnavailable) as caught:
                    if deny_initially:
                        operation.__enter__()
                    else:
                        operation.provider_context.with_transaction(lambda view: view.snapshot())
                self.assertNotIn("private authority", str(caught.exception))
                allowed[0] = True
                with self.assertRaises(MemoryCorpusUnavailable):
                    operation.provider_context.with_transaction(lambda view: view.snapshot())
                self.assertEqual(operation.freeze_and_revoke().sessions, ())

    def test_proven_writer_admission_contention_is_not_unknown(self):
        @contextmanager
        def session(**kwargs):
            with self.provider.session(**kwargs) as native:

                @contextmanager
                def transaction():
                    raise TransactionAdmissionBusy("synthetic busy admission")
                    yield

                yield SimpleNamespace(transaction=transaction, memory_corpus=native.memory_corpus)

        operation = self.controller(self.facts(), provider=SimpleNamespace(session=session))
        with operation, self.assertRaises(MemoryCorpusUnavailable):
            operation.provider_context.with_transaction(lambda view: self.fail("Body must not run"))
        self.assertFalse(operation.freeze_and_revoke().outcome_unknown)
        self.assertEqual(
            operation.freeze_and_revoke().sessions[0].outcome, Outcome.KNOWN_ROLLED_BACK
        )

    def test_committed_reads_and_frozen_high_water_survive_a_concurrent_writer(self):
        facts = self.facts()
        self.publish(facts)
        incoming = self.facts(owner=facts[0], generation=facts[2], count=1)
        # Recall excludes the current operation, not the previously retained facts.
        reader_facts = (facts[0], replace(facts[1], causal_exclusion_id="reader"), *facts[2:])
        started, release = Event(), Event()

        def write():
            with self.provider.session() as session, session.transaction() as scope:
                store = session.memory_corpus
                store.reserve(
                    owner=incoming[0],
                    observation=incoming[1],
                    expected_generation_pin=facts[2].generation_pin,
                    scope=scope,
                )
                store.retain(
                    owner=incoming[0],
                    observation=incoming[1],
                    expected_generation_pin=facts[2].generation_pin,
                    generation=incoming[2],
                    items=incoming[3],
                    scope=scope,
                )
                started.set()
                if not release.wait(5):
                    raise AssertionError("Selected reader did not release fixture writer")

        def read(operation):
            return operation.provider_context.with_transaction(lambda view: view.read_page())

        def independent_read():
            with self.controller(
                reader_facts, purpose="recall", pin=facts[2].generation_pin
            ) as operation:
                return read(operation)

        with ThreadPoolExecutor(max_workers=3) as executor:
            writer = executor.submit(write)
            try:
                self.assertTrue(started.wait(3))
                with self.controller(
                    reader_facts, purpose="recall", pin=facts[2].generation_pin
                ) as operation:
                    first = read(operation)
                    readers = [executor.submit(independent_read) for _ in range(2)]
                    for reader in readers:
                        self.assertEqual(reader.result(timeout=2), first)
                    self.assertEqual({row.item for row in first}, set(facts[3]))
                    release.set()
                    writer.result(timeout=3)
                    self.assertEqual(read(operation), first)
                self.assertTrue(
                    all(
                        session.outcome is Outcome.KNOWN_READ
                        for session in operation.freeze_and_revoke().sessions
                    )
                )
            finally:
                release.set()
                writer.result(timeout=3)
        self.assertEqual({row.item for row in independent_read()}, set((*facts[3], *incoming[3])))

    def test_interrupt_after_commit_keeps_frozen_uncertainty(self):
        facts = self.facts()
        committed, release = Event(), Event()
        operations = []

        @contextmanager
        def session(**kwargs):
            with self.provider.session(**kwargs) as native:

                @contextmanager
                def transaction():
                    with native.transaction() as scope:
                        yield scope
                    committed.set()
                    if not release.wait(5):
                        raise AssertionError("Fixture commit finalization was not released")

                yield SimpleNamespace(
                    memory_corpus=native.memory_corpus,
                    transaction=transaction,
                    require_rolled_back=native.require_rolled_back,
                )

        def write():
            with self.controller(facts, provider=SimpleNamespace(session=session)) as operation:
                operations.append(operation)

                def decline(view):
                    view.reserve()
                    return view.decline()

                with self.assertRaises(MemoryCorpusUnavailable):
                    operation.provider_context.with_transaction(decline)

        with ThreadPoolExecutor(max_workers=1) as executor:
            writer = executor.submit(write)
            try:
                self.assertTrue(committed.wait(3))
                snapshot = operations[0].interrupt_and_revoke()
                self.assertTrue(snapshot.outcome_unknown)
                self.assertEqual(snapshot.sessions[0].outcome, Outcome.OUTCOME_UNKNOWN)
            finally:
                release.set()
                writer.result(timeout=3)
        self.assertIs(operations[0].freeze_and_revoke(), snapshot)
        with self.provider.session(readonly=True) as native, native.read_snapshot():
            self.assertEqual(
                native.memory_corpus.read_receipt(
                    owner=facts[0], observation_id=facts[1].observation_id
                ).disposition,
                "declined",
            )

    def test_fatal_callback_rolls_back_and_preserves_control_flow(self):
        class StopProbe(BaseException):
            pass

        facts, failure = self.facts(), StopProbe()
        with self.controller(facts) as operation:

            def stop(view):
                view.reserve()
                raise failure

            with self.assertRaises(StopProbe) as caught:
                operation.provider_context.with_transaction(stop)
        self.assertIs(caught.exception, failure)
        self.assertEqual(
            operation.freeze_and_revoke().sessions[0].outcome, Outcome.KNOWN_ROLLED_BACK
        )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(
                session.memory_corpus.read_receipt(
                    owner=facts[0], observation_id=facts[1].observation_id
                )
            )

    def test_native_query_scope_is_captured_and_view_expires(self):
        from unittest.mock import patch

        from branespace.data_layer.common.memory_corpus.store import SelectedMemoryCorpusStore
        from branespace.kernel.ports.memory.corpus import MemoryNativeSearchProfile

        facts = self.facts()
        self.publish(facts)
        profile = MemoryNativeSearchProfile(
            "test.ivf.v1", "sha256:" + "a" * 64, "ivf", "float32", "cosine"
        )
        with self.controller(facts, purpose="recall", pin=facts[2].generation_pin) as operation:
            context = operation.provider_context
            self.assertIsNone(context.with_transaction(lambda view: view.native_search_profile()))
            snapshot = context.with_transaction(lambda view: view.snapshot())
            with patch.object(
                SelectedMemoryCorpusStore, "search_native", return_value=()
            ) as search:

                def work(view):
                    self.assertEqual(
                        view.search_native(
                            profile=profile, query_f32le=facts[3][0].vector_f32le, limit=8
                        ),
                        (),
                    )
                    return view

                stale = context.with_transaction(work)
                search.assert_called_once_with(
                    owner=facts[0],
                    generation_pin=facts[2].generation_pin,
                    high_water_sequence=snapshot.high_water_sequence,
                    exclude_causal_id=facts[1].causal_exclusion_id,
                    profile=profile,
                    query_f32le=facts[3][0].vector_f32le,
                    limit=8,
                )
            with self.assertRaises(MemoryCorpusUnavailable):
                stale.native_search_profile()

    def test_native_profile_and_search_are_recall_only(self):
        facts = self.facts()
        self.publish(facts)
        for purpose in ("observe", "pin"):
            for action in (
                lambda view: view.native_search_profile(),
                lambda view: view.search_native(profile=None, query_f32le=b""),
            ):
                with (
                    self.subTest(purpose=purpose),
                    self.controller(
                        facts, purpose=purpose, pin=facts[2].generation_pin
                    ) as operation,
                    self.assertRaises(MemoryCorpusUnavailable),
                ):
                    operation.provider_context.with_transaction(action)

    def test_read_transport_release_failure_withholds_result(self):
        self._release_failure("pin")

    def test_committed_transport_release_failure_withholds_continuation_without_retry(self):
        self._release_failure("observe")

    def test_primary_interrupt_survives_release_interrupt_and_preserves_rollback(self):
        class Primary(BaseException):
            pass

        class Cleanup(BaseException):
            pass

        primary = Primary()

        @contextmanager
        def session(**kwargs):
            with self.provider.session(**kwargs) as native:
                yield native
            raise Cleanup()

        def work(view):
            view.snapshot()
            raise primary

        with (
            self.controller(self.facts(), provider=SimpleNamespace(session=session)) as operation,
            self.assertRaises(Primary) as caught,
        ):
            operation.provider_context.with_transaction(work)
        self.assertIs(caught.exception, primary)
        snapshot = operation.freeze_and_revoke()
        self.assertEqual(snapshot.sessions[0].outcome, Outcome.KNOWN_ROLLED_BACK)
        self.assertFalse(snapshot.sessions[0].cleanup_confirmed)
        with self.assertRaises(MemoryCorpusUnavailable):
            operation.provider_context.with_transaction(work)

    def test_release_interrupt_is_preserved_and_known_commit_cannot_continue(self):
        class Cleanup(BaseException):
            pass

        failure = Cleanup()

        @contextmanager
        def session(**kwargs):
            with self.provider.session(**kwargs) as native:
                yield native
            raise failure

        with (
            self.controller(self.facts(), provider=SimpleNamespace(session=session)) as operation,
            self.assertRaises(Cleanup) as caught,
        ):
            operation.provider_context.with_transaction(lambda view: view.reserve())
        self.assertIs(caught.exception, failure)
        snapshot = operation.freeze_and_revoke()
        self.assertEqual(snapshot.sessions[0].outcome, Outcome.KNOWN_COMMITTED)
        self.assertFalse(snapshot.sessions[0].cleanup_confirmed)
        with self.assertRaises(MemoryCorpusUnavailable):
            operation.provider_context.with_transaction(lambda view: view.reserve())

    def _release_failure(self, purpose):
        called = []

        @contextmanager
        def session(**kwargs):
            with self.provider.session(**kwargs) as native:
                yield native
            raise RuntimeError("synthetic native release acknowledgement failure")

        def work(view):
            called.append(True)
            return view.reserve() if purpose == "observe" else view.snapshot()

        with (
            self.controller(
                self.facts(), purpose=purpose, provider=SimpleNamespace(session=session)
            ) as operation,
            self.assertRaises(MemoryCorpusUnavailable),
        ):
            operation.provider_context.with_transaction(work)
        self.assertEqual(called, [True])

        snapshot = operation.freeze_and_revoke()
        self.assertEqual(
            snapshot.sessions[0].outcome,
            Outcome.KNOWN_COMMITTED if purpose == "observe" else Outcome.KNOWN_READ,
        )
        self.assertFalse(snapshot.sessions[0].cleanup_confirmed)
        with self.assertRaises(MemoryCorpusUnavailable):
            operation.provider_context.with_transaction(work)
        self.assertEqual(called, [True])


class AdmittedReadCleanupContract:
    """Use real native read/transport owners; isolate the already-tested binding gate."""

    def read_authority(self):
        provider = self.storage if hasattr(self, "storage") else self.provider
        with provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        publication = SimpleNamespace(storage_provider=provider, history=history)
        runtime = SimpleNamespace(_publication_metadata=publication)
        authority = object.__new__(_MemoryProviderSessionAuthority)
        authority._runtime, authority._publication = runtime, publication
        authority._prepared = SimpleNamespace(
            _mounted_runtime=SimpleNamespace(loading_result=runtime),
        )
        self.enterContext(
            patch.object(
                _MemoryProviderSessionAuthority,
                "require_selected_provider",
                return_value=None,
            )
        )
        return authority, provider

    def test_failed_callback_retains_confirmed_native_cleanup(self):
        for family in (RuntimeError, BaseException):
            with self.subTest(family=family.__name__):
                self.failed_read(family("private callback failure"), cleanup="confirmed")

    def test_failed_callback_requires_an_affirmative_cleanup_receipt(self):
        for cleanup in ("unconfirmed", "missing"):
            with self.subTest(cleanup=cleanup):
                self.failed_read(RuntimeError("private callback failure"), cleanup=cleanup)

    def test_transport_cleanup_failure_preserves_original_callback(self):
        for family in (RuntimeError, BaseException):
            with self.subTest(family=family.__name__):
                self.failed_read(RuntimeError("private callback failure"), cleanup=family())

    def test_phase_cleanup_failure_preserves_original_callback(self):
        self.failed_read(RuntimeError("private callback failure"), cleanup="phase_error")

    def failed_read(self, primary, *, cleanup):
        authority, provider = self.read_authority()
        completion, calls = _ReadCompletion(), []
        acquire = authority.session_owner

        @contextmanager
        def selected(_authority, selected_provider, **values):
            with acquire(selected_provider, **values) as owner:
                if cleanup == "phase_error":
                    read = type(owner).admitted_read

                    @contextmanager
                    def failed_phase(current):
                        try:
                            with read(current) as value:
                                yield value
                        finally:
                            raise RuntimeError("private phase cleanup failure")

                    with patch.object(type(owner), "admitted_read", failed_phase):
                        yield owner
                else:
                    yield owner
            if cleanup == "unconfirmed":
                owner._session._fact_cleanup_receipt.confirmed = False
            elif cleanup == "missing":
                del owner._session._fact_cleanup_receipt
            elif isinstance(cleanup, BaseException):
                raise cleanup

        with (
            patch.object(_MemoryProviderSessionAuthority, "session_owner", selected),
            self.assertRaises(type(primary)) as raised,
            authority.read_session(provider, completion=completion) as session,
        ):
            session.require_coherent_read()
            calls.append(True)
            raise primary
        self.assertIs(raised.exception, primary)
        self.assertEqual(calls, [True])
        self.assertIs(completion.owner_closed, cleanup == "confirmed")

    def test_successful_callback_cannot_hide_transport_cleanup_failure(self):
        authority, provider = self.read_authority()
        acquire = authority.session_owner
        completion, calls = _ReadCompletion(), []

        @contextmanager
        def broken(_authority, selected_provider, **values):
            with acquire(selected_provider, **values) as owner:
                yield owner
            raise RuntimeError("private cleanup failure")

        with (
            patch.object(_MemoryProviderSessionAuthority, "session_owner", broken),
            self.assertRaises(TransactionOutcomeUnknownError),
            authority.read_session(provider, completion=completion),
        ):
            calls.append(True)
        self.assertEqual(calls, [True])
        self.assertFalse(completion.owner_closed)


class SQLiteAdmittedReadCleanupTests(
    AdmittedReadCleanupContract,
    SQLiteVectorFixture,
    unittest.TestCase,
):
    pass


class PostgreSQLAdmittedReadCleanupTests(
    AdmittedReadCleanupContract,
    SelectedPostgreSQLRecordFixture,
    unittest.TestCase,
):
    pass


class MySQLAdmittedReadCleanupTests(
    AdmittedReadCleanupContract,
    SelectedMySQLRecordFixture,
    unittest.TestCase,
):
    pass


class OracleAdmittedReadCleanupTests(
    AdmittedReadCleanupContract,
    SelectedOracleRecordFixture,
    unittest.TestCase,
):
    pass


class SQLServerAdmittedReadCleanupTests(
    AdmittedReadCleanupContract,
    SelectedSQLServerRecordFixture,
    unittest.TestCase,
):
    pass
