import unittest
from contextlib import contextmanager
from dataclasses import replace
from uuid import uuid4

from branespace.app.runtime.storage.managed_history import (
    HistoryBoundMaintenance,
    HistoryBoundNamespace,
    HistoryBoundStorage,
)
from branespace.bootstrap.storage.history import exclusive_history
from branespace.bootstrap.storage.runtime import personal_storage_maintenance
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.substrate.restore.custody import test_history_anchor as anchors


class _Native:
    def __init__(self):
        self.calls = []
        self.stamp = object()

    @contextmanager
    def session(self, *, readonly=False, wait_for_locks=True):
        self.calls.append(("session", readonly, wait_for_locks))
        yield self

    @contextmanager
    def admission(self, session):
        self.calls.append(("admission", session))
        yield

    def validate_transaction(self, session, scope):
        self.calls.append(("validate", session, scope))

    def preparation_reader(self):
        self.calls.append(("reader",))
        return self

    @contextmanager
    def oauth_refresh_session(self, *, readonly=False, wait_for_locks=True, expected_history=None):
        self.calls.append(("refresh", readonly, wait_for_locks, expected_history))
        yield self

    def oauth_refresh_confirmation_reader(self, *, expected_history=None):
        self.calls.append(("refresh_reader", expected_history))
        return self

    @contextmanager
    def oauth_resource_session(self, *, expected_history):
        self.calls.append(("resource", expected_history))
        try:
            yield self
        finally:
            self.close()

    def read_current(self, request):
        self.calls.append(("read_current", request))
        return self.stamp

    def oauth_source_confirmation_reader(self):
        self.calls.append(("source_reader",))
        return self

    def observe_phase(self, acquire, *, cursor=None):
        self.calls.append(("observe_phase", acquire, cursor))
        return self.stamp

    def read(self, **kwargs):
        self.calls.append(("read",))
        return object()

    def start_service(self):
        self.calls.append(("start",))
        return self

    def operator_admission(self):
        self.calls.append(("operator",))
        return self

    def close(self):
        self.calls.append(("close",))


class HistoryAdmissionTests(unittest.TestCase):
    setUp = anchors.HistoryAnchorTests.setUp
    settle = anchors.HistoryAnchorTests.settle

    def test_context_begin_holds_original_external_history_through_cleanup(self):
        self.settle()
        case, calls, receipt, command = self, [], object(), object()

        class Native:
            def begin_context_operation(self, value, *, expected_history):
                calls.append((value, expected_history))
                with case.assertRaises(CoreStorageUnavailable):
                    case.close_anchor()
                return receipt

        provider = HistoryBoundStorage(self.binding, Native())
        self.assertIs(provider.begin_context_operation(command), receipt)
        self.assertEqual(calls, [(command, self.binding.admission)])
        with self.assertRaises(CoreStorageUnavailable):
            provider.begin_context_operation(command, expected_history=object())
        self.close_anchor()
        with self.assertRaises(CoreStorageUnavailable):
            provider.begin_context_operation(command)
        self.assertEqual(len(calls), 1)

    def test_context_begin_external_cleanup_failure_retains_unknown_outcome(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        from branespace.app.runtime.storage import managed_history
        from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

        self.settle()
        admission, calls = managed_history.admitted_history, []

        @contextmanager
        def failed_cleanup(binding):
            with admission(binding):
                yield
            raise RuntimeError("synthetic external history cleanup failure")

        native = SimpleNamespace(begin_context_operation=lambda *args, **kwargs: calls.append(args))
        provider = HistoryBoundStorage(self.binding, native)
        with (
            patch.object(managed_history, "admitted_history", failed_cleanup),
            self.assertRaises(TransactionOutcomeUnknownError),
        ):
            provider.begin_context_operation(object())
        self.assertEqual(len(calls), 1)

    def test_context_progress_holds_original_external_history_through_cleanup(self):
        self.settle()
        case, calls, receipt, command = self, [], object(), object()

        class Native:
            def record_context_progress(self, value, *, expected_history):
                calls.append((value, expected_history))
                with case.assertRaises(CoreStorageUnavailable):
                    case.close_anchor()
                return receipt

        provider = HistoryBoundStorage(self.binding, Native())
        self.assertIs(provider.record_context_progress(command), receipt)
        self.assertEqual(calls, [(command, self.binding.admission)])
        with self.assertRaises(CoreStorageUnavailable):
            provider.record_context_progress(command, expected_history=object())
        self.close_anchor()
        with self.assertRaises(CoreStorageUnavailable):
            provider.record_context_progress(command)
        self.assertEqual(len(calls), 1)

    def test_context_progress_external_cleanup_failure_retains_unknown_outcome(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        from branespace.app.runtime.storage import managed_history
        from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

        self.settle()
        admission, calls = managed_history.admitted_history, []

        @contextmanager
        def failed_cleanup(binding):
            with admission(binding):
                yield
            raise RuntimeError("synthetic external history cleanup failure")

        native = SimpleNamespace(record_context_progress=lambda *args, **kwargs: calls.append(args))
        provider = HistoryBoundStorage(self.binding, native)
        with (
            patch.object(managed_history, "admitted_history", failed_cleanup),
            self.assertRaises(TransactionOutcomeUnknownError),
        ):
            provider.record_context_progress(object())
        self.assertEqual(len(calls), 1)

    def close_anchor(self):
        with (
            personal_storage_maintenance(self.home) as custody,
            exclusive_history(self.home, custody=custody, binding=self.binding) as lease,
        ):
            lease.close_admission(restore_id=str(uuid4()), intent_digest="a" * 64)

    def test_maintenance_holds_external_exclusion_and_rejects_closed_history(self):
        self.settle()
        calls = []
        test = self

        class Native:
            def require_recorded_revision(self):
                calls.append("revision")
                with test.assertRaises(CoreStorageUnavailable):
                    test.close_anchor()

            def maintain(self, before, migration_digest, *, repair=False):
                calls.append((before, migration_digest, repair))
                with test.assertRaises(CoreStorageUnavailable):
                    test.close_anchor()
                return 2

        maintenance = HistoryBoundMaintenance(self.binding, Native())
        maintenance.require_recorded_revision()
        self.assertEqual(maintenance.maintain("before", "digest", repair=True), 2)
        self.assertEqual(calls, ["revision", ("before", "digest", True)])
        self.close_anchor()
        with self.assertRaises(CoreStorageUnavailable):
            maintenance.require_recorded_revision()
        with self.assertRaises(CoreStorageUnavailable):
            maintenance.maintain("before", "digest")
        self.assertEqual(len(calls), 2)

    def test_selected_session_retains_exclusion_and_denies_before_native_open_after_close(self):
        self.settle()
        native = _Native()
        provider = HistoryBoundStorage(self.binding, native)
        with provider.session(readonly=True) as session:
            self.assertIs(session, native)
            with self.assertRaises(CoreStorageUnavailable):
                self.close_anchor()
        self.close_anchor()
        before = tuple(native.calls)
        with self.assertRaises(CoreStorageUnavailable), provider.session():
            self.fail("Closed external history reached a native connection.")
        self.assertEqual(tuple(native.calls), before)

    def test_nonblocking_selected_session_retains_external_history_exclusion(self):
        self.settle()
        native = _Native()
        provider = HistoryBoundStorage(self.binding, native)
        with provider.session(wait_for_locks=False):
            self.assertEqual(native.calls, [("session", False, False)])
            with self.assertRaises(CoreStorageUnavailable):
                self.close_anchor()
        self.close_anchor()
        with self.assertRaises(CoreStorageUnavailable), provider.session(wait_for_locks=False):
            self.fail("Closed history admitted optional observation.")
        self.assertEqual(len(native.calls), 1)

    def test_projection_operation_retains_exact_history_until_native_exit(self):
        self.settle()
        test, calls, request, acquired = self, [], object(), (object(), object(), object())

        class Native:
            @contextmanager
            def projection_operation_session(self, value, *, readonly, expected_history):
                test.assertIs(value, request)
                test.assertIs(expected_history, test.binding.admission)
                calls.append(readonly)
                try:
                    yield acquired
                finally:
                    with test.assertRaises(CoreStorageUnavailable):
                        test.close_anchor()

        provider = HistoryBoundStorage(self.binding, Native())
        with provider.projection_operation_session(request, readonly=True) as result:
            self.assertIs(result, acquired)
            with self.assertRaises(CoreStorageUnavailable):
                self.close_anchor()
        with provider.projection_operation_session(
            request, expected_history=self.binding.admission
        ) as result:
            self.assertIs(result, acquired)
        with (
            self.assertRaises(CoreStorageUnavailable),
            provider.projection_operation_session(request, expected_history=object()),
        ):
            self.fail("A different history reached the native operation.")
        self.close_anchor()
        with (
            self.assertRaises(CoreStorageUnavailable),
            provider.projection_operation_session(request),
        ):
            self.fail("A closed history reached the native operation.")
        self.assertEqual(calls, [True, False])

    def test_projection_operation_external_cleanup_withholds_success(self):
        from unittest.mock import patch

        from branespace.app.runtime.storage import managed_history
        from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

        self.settle()
        admission, calls = managed_history.admitted_history, []

        @contextmanager
        def failed_cleanup(binding):
            with admission(binding):
                yield
            raise RuntimeError("External cleanup failed")

        class Native:
            @contextmanager
            def projection_operation_session(self, request, *, readonly, expected_history):
                yield object(), object(), object()
                calls.append(readonly)

        provider = HistoryBoundStorage(self.binding, Native())
        with patch.object(managed_history, "admitted_history", failed_cleanup):
            with (
                self.assertRaises(TransactionOutcomeUnknownError),
                provider.projection_operation_session(object()),
            ):
                pass
            with (
                self.assertRaisesRegex(RuntimeError, "External cleanup failed"),
                provider.projection_operation_session(object(), readonly=True),
            ):
                pass
            with (
                self.assertRaisesRegex(ValueError, "Body failed"),
                provider.projection_operation_session(object()),
            ):
                raise ValueError("Body failed")
        self.assertEqual(calls, [False, True])

    def test_projection_operation_preserves_uncertainty_during_external_close(self):
        from unittest.mock import patch

        from branespace.app.runtime.storage import managed_history
        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
            TransactionCommittedCleanupError,
            TransactionOutcomeUnknownError,
        )

        self.settle()
        admission = managed_history.admitted_history

        @contextmanager
        def failed_cleanup(binding):
            with admission(binding):
                try:
                    yield
                finally:
                    raise OSError("External cleanup failed")

        class Native:
            @contextmanager
            def projection_operation_session(self, failure, **kwargs):
                yield object(), object(), object()
                raise failure

        provider = HistoryBoundStorage(self.binding, Native())
        with patch.object(managed_history, "admitted_history", failed_cleanup):
            for failure in (
                TransactionCommitOutcomeUnknownError(),
                TransactionCommittedCleanupError(),
            ):
                with (
                    self.assertRaises(TransactionOutcomeUnknownError) as caught,
                    provider.projection_operation_session(failure),
                ):
                    pass
                if isinstance(failure, TransactionOutcomeUnknownError):
                    self.assertIs(caught.exception, failure)
                else:
                    self.assertIs(caught.exception.__cause__, failure)

    def test_projection_query_retains_history_through_native_cleanup_and_failure(self):
        self.settle()
        test, calls = self, []
        coordinates = {
            key: object()
            for key in ("generation", "authorization_digest", "vector_space", "expected_history")
        }

        class Native:
            fail_cleanup = False

            @contextmanager
            def projection_query_session(self, **received):
                test.assertEqual(received, coordinates)
                calls.append("enter")
                with test.assertRaises(CoreStorageUnavailable):
                    test.close_anchor()
                try:
                    yield self
                finally:
                    calls.append("cleanup")
                    with test.assertRaises(CoreStorageUnavailable):
                        test.close_anchor()
                    if self.fail_cleanup:
                        raise RuntimeError("Synthetic native cleanup failure")

        native = Native()
        provider = HistoryBoundStorage(self.binding, native)
        with provider.projection_query_session(**coordinates) as session:
            self.assertIs(session, native)
            with self.assertRaises(CoreStorageUnavailable):
                self.close_anchor()
        with (
            self.assertRaisesRegex(RuntimeError, "body failure"),
            provider.projection_query_session(**coordinates),
        ):
            raise RuntimeError("Synthetic body failure")
        native.fail_cleanup = True
        with (
            self.assertRaisesRegex(RuntimeError, "cleanup failure"),
            provider.projection_query_session(**coordinates),
        ):
            pass
        self.assertEqual(calls, ["enter", "cleanup"] * 3)
        self.close_anchor()
        with (
            self.assertRaises(CoreStorageUnavailable),
            provider.projection_query_session(**coordinates),
        ):
            self.fail("Closed history admitted a native projection query.")
        self.assertEqual(calls, ["enter", "cleanup"] * 3)

    def test_retained_preparation_reader_rechecks_anchor_before_disclosure(self):
        self.settle()
        native = _Native()
        reader = HistoryBoundStorage(self.binding, native).preparation_reader()
        reader.read()
        self.close_anchor()
        before = tuple(native.calls)
        with self.assertRaises(CoreStorageUnavailable):
            reader.read()
        self.assertEqual(tuple(native.calls), before)
        reader.close()
        self.assertEqual(native.calls[-1], ("close",))

    def test_existing_namespace_handles_fence_every_admission_but_allow_cleanup(self):
        self.settle()
        native = _Native()
        namespace = HistoryBoundNamespace(self.binding, native)
        service, operator = namespace.start_service(), namespace.operator_admission()
        self.assertIs(service.stamp, native.stamp)
        with service.admission(native):
            with self.assertRaises(CoreStorageUnavailable):
                self.close_anchor()
            service.validate_transaction(native, "scope")
        self.close_anchor()
        before = tuple(native.calls)
        for handle in (service, operator):
            with self.assertRaises(CoreStorageUnavailable), handle.admission(native):
                self.fail("Old handle bypassed restore closure.")
            with self.assertRaises(CoreStorageUnavailable):
                handle.validate_transaction(native, "scope")
        for operation in (namespace.start_service, namespace.operator_admission):
            with self.assertRaises(CoreStorageUnavailable):
                operation()
        self.assertEqual(tuple(native.calls), before)
        service.close()
        operator.close()
        self.assertEqual(native.calls[-2:], [("close",), ("close",)])

    def test_canonical_append_holds_original_external_history_through_receipt(self):
        from types import SimpleNamespace

        self.settle()
        case, calls, receipt = self, [], object()

        class Native:
            def append_canonical_event(self, command, *, wait_for_locks):
                calls.append((command, wait_for_locks))
                with case.assertRaises(CoreStorageUnavailable):
                    case.close_anchor()
                return receipt

        provider = HistoryBoundStorage(self.binding, Native())
        command = SimpleNamespace(expected_history=self.binding.admission)
        self.assertIs(provider.append_canonical_event(command, wait_for_locks=False), receipt)
        self.assertEqual(calls, [(command, False)])
        with self.assertRaises(CoreStorageUnavailable):
            provider.append_canonical_event(SimpleNamespace(expected_history=object()))
        self.close_anchor()
        with self.assertRaises(CoreStorageUnavailable):
            provider.append_canonical_event(command)
        self.assertEqual(len(calls), 1)

    def test_context_and_planning_facts_keep_exact_external_history_through_cleanup(self):
        from types import SimpleNamespace

        self.settle()
        case, calls, result, fixed = self, [], object(), object()

        class Native:
            def context_currentness_facts(self, request):
                calls.append(("context", request))
                with case.assertRaises(CoreStorageUnavailable):
                    case.close_anchor()
                return result

            def projection_planning_currentness_facts(self, request, *, expected_fixed):
                calls.append(("planning", request, expected_fixed))
                with case.assertRaises(CoreStorageUnavailable):
                    case.close_anchor()
                return result

        provider = HistoryBoundStorage(self.binding, Native())
        request = SimpleNamespace(history=self.binding.admission)
        self.assertIs(provider.context_currentness_facts(request), result)
        self.assertIs(
            provider.projection_planning_currentness_facts(
                request,
                expected_fixed=fixed,
            ),
            result,
        )
        self.assertEqual(calls, [("context", request), ("planning", request, fixed)])
        foreign = SimpleNamespace(history=object())
        for operation in (
            provider.context_currentness_facts,
            provider.projection_planning_currentness_facts,
        ):
            with self.assertRaises(CoreStorageUnavailable):
                operation(foreign)
        self.close_anchor()
        for operation in (
            provider.context_currentness_facts,
            provider.projection_planning_currentness_facts,
        ):
            with self.assertRaises(CoreStorageUnavailable):
                operation(request)
        self.assertEqual(len(calls), 2)

    def test_closed_refresh_owner_preserves_external_exclusion_and_nonblocking_admission(self):
        self.settle()
        native = _Native()
        provider = HistoryBoundStorage(self.binding, native)
        with provider.oauth_refresh_session(readonly=True, wait_for_locks=False) as owner:
            self.assertIs(owner, native)
            self.assertEqual(native.calls, [("refresh", True, False, self.binding.admission)])
            with self.assertRaises(CoreStorageUnavailable):
                self.close_anchor()
        self.close_anchor()
        before = tuple(native.calls)
        with self.assertRaises(CoreStorageUnavailable), provider.oauth_refresh_session():
            self.fail("Closed history admitted a refresh owner.")
        self.assertEqual(tuple(native.calls), before)

    def test_refresh_confirmation_rechecks_history_without_exposing_generic_reads(self):
        self.settle()
        native = _Native()
        provider = HistoryBoundStorage(self.binding, native)
        reader = provider.oauth_refresh_confirmation_reader()
        self.assertEqual(native.calls, [("refresh_reader", self.binding.admission)])
        acquire, cursor = object(), object()
        self.assertIs(reader.observe_phase(acquire, cursor=cursor), native.stamp)
        self.assertEqual(native.calls[-1], ("observe_phase", acquire, cursor))
        self.assertFalse(hasattr(reader, "read"))
        self.close_anchor()
        before = tuple(native.calls)
        with self.assertRaises(CoreStorageUnavailable):
            reader.observe_phase(acquire, cursor=cursor)
        with self.assertRaises(CoreStorageUnavailable):
            provider.oauth_refresh_confirmation_reader()
        self.assertEqual(tuple(native.calls), before)
        reader.close()
        self.assertEqual(native.calls[-1], ("close",))

    def test_source_confirmation_cannot_outlive_its_admitted_history(self):
        self.settle()
        native = _Native()
        provider = HistoryBoundStorage(self.binding, native)
        reader = provider.oauth_source_confirmation_reader()
        request, cursor = object(), object()
        self.assertIs(reader.observe_phase(request, cursor=cursor), native.stamp)
        self.assertFalse(hasattr(reader, "read"))
        self.close_anchor()
        before = tuple(native.calls)
        with self.assertRaises(CoreStorageUnavailable):
            reader.observe_phase(request, cursor=cursor)
        with self.assertRaises(CoreStorageUnavailable):
            provider.oauth_source_confirmation_reader()
        self.assertEqual(tuple(native.calls), before)
        reader.close()

    def test_resource_owner_rechecks_exact_history_for_every_closed_acquisition(self):
        self.settle()
        test, native = self, _Native()
        provider = HistoryBoundStorage(self.binding, native)
        request = object()
        original = native.read_current

        def read_current(value):
            with test.assertRaises(CoreStorageUnavailable):
                test.close_anchor()
            return original(value)

        native.read_current = read_current
        with (
            self.assertRaises(CoreStorageUnavailable),
            provider.oauth_resource_session(
                expected_history=replace(self.binding.admission, history_id=str(uuid4()))
            ),
        ):
            self.fail("Another history opened a logical resource owner.")
        self.assertEqual(native.calls, [])
        with provider.oauth_resource_session(expected_history=self.binding.admission) as owner:
            self.assertIs(owner.read_current(request), native.stamp)
            self.assertIs(owner.read_current(request), native.stamp)
            # No filesystem custody survives a completed fixed acquisition.
            self.close_anchor()
            before = tuple(native.calls)
            with self.assertRaises(CoreStorageUnavailable):
                owner.read_current(request)
            self.assertEqual(tuple(native.calls), (*before, ("close",)))
        before = tuple(native.calls)
        with (
            self.assertRaises(CoreStorageUnavailable),
            provider.oauth_resource_session(expected_history=self.binding.admission),
        ):
            self.fail("Closed external history opened a logical resource owner.")
        self.assertEqual(tuple(native.calls), before)
