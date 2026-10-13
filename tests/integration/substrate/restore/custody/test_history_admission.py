import unittest
from contextlib import contextmanager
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
