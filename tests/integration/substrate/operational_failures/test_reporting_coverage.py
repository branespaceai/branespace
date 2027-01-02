"""Exact, audited coverage acknowledgement never settles an operation."""

import os
import sys
import unittest
from contextlib import ExitStack, nullcontext
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from branespace.app.services.operational_failures import commands
from branespace.data_layer.common.native_files import windows, windows_api
from branespace.data_layer.sqlite.operational_failures import reporting_health
from branespace.data_layer.sqlite.operational_failures.reporting_health import (
    mark_reporting_unavailable,
    read_reporting_gap,
    require_reporting_complete,
)
from branespace.kernel.domain.substrate.operational_failures import (
    OperationalStatusUnavailable,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.surfaces.http.features.operational.contracts import OperationalRequestConflict
from tests.integration.substrate.operational.test_http_operational import (
    AUTHORIZATION,
    STATUS,
    _client,
)
from tests.integration.substrate.operational_failures import test_status as fixture


def _refused(code):
    error = PermissionError("marker replacement denied")
    error.winerror = code
    return error


class ReportingCoverageTests(unittest.TestCase):
    setUp = fixture.OperationalStatusTests.setUp
    endpoint = fixture.OperationalStatusTests.endpoint
    observe = fixture.OperationalStatusTests.observe

    def acknowledge(self, endpoint, coverage):
        return endpoint.acknowledge_reporting_gap(
            gap_id=coverage["gap_id"],
            history_digest=coverage["history_digest"],
        )

    def test_legacy_gap_keeps_current_failures_visible_and_unknown_outcomes_unchanged(self):
        failure = self.observe(replace(self.observation, outcome="outcome_unknown"))
        marker = self.home / "operational-status-unavailable"
        marker.write_bytes(b"")
        before_marker = marker.stat()
        endpoint = self.endpoint()
        before = self.events.list_events()
        current = endpoint.status()
        self.assertEqual(current["mode"], "incomplete")
        self.assertEqual(current["unresolved_count"], 1)
        self.assertEqual(current["failures"][0]["status"], "outcome_unknown")
        self.assertEqual(self.events.list_events(), before)
        result = self.acknowledge(endpoint, current["reporting_coverage"])
        self.assertEqual(result["mode"], "alternate")
        self.assertTrue(result["reporting_coverage"]["acknowledged"])
        self.assertEqual(self.store.get(failure.failure_id), failure)
        after = self.events.list_events()
        self.assertEqual(len(after), len(before) + 1)
        self.acknowledge(endpoint, current["reporting_coverage"])
        self.assertEqual(self.events.list_events(), after)
        reopened = self.endpoint().status()
        self.assertEqual(reopened["reporting_coverage"], result["reporting_coverage"])
        self.assertEqual(marker.stat().st_mtime_ns, before_marker.st_mtime_ns)
        self.assertEqual(marker.read_bytes(), b"")
        with self.assertRaises(OperationalStatusUnavailable):
            require_reporting_complete(self.home)

    def test_foreign_history_rejects_before_reconciliation(self):
        mark_reporting_unavailable(self.home)
        endpoint = self.endpoint()
        first = endpoint.status()["reporting_coverage"]
        with patch(
            "branespace.app.server.features.operational_status.composition.reconcile_existing_tool_failures"
        ) as reconcile:
            with self.assertRaises(OperationalRequestConflict):
                self.acknowledge(endpoint, {**first, "history_digest": "0" * 64})
            reconcile.assert_not_called()

    def test_corrupt_marker_cannot_be_acknowledged_or_appear_normal(self):
        endpoint = self.endpoint()
        (self.home / "operational-status-unavailable").write_text("private-invalid-input")
        with self.assertRaises(OperationalStatusUnavailable):
            endpoint.status()

    def test_acknowledgement_requires_its_canonical_brane_and_event(self):
        mark_reporting_unavailable(self.home)
        endpoint = self.endpoint()
        first = endpoint.status()["reporting_coverage"]
        result = self.acknowledge(endpoint, first)
        event_id = result["reporting_coverage"]["acknowledgement_event_id"]
        self.connection.execute("DELETE FROM branes WHERE source_event_id=?", (event_id,))
        with self.assertRaises(OperationalStatusUnavailable):
            endpoint.status()
        with self.assertRaises(OperationalStatusUnavailable):
            self.acknowledge(endpoint, first)

    def test_status_refresh_and_publication_keep_acknowledgement_bound_to_one_gap(self):
        endpoint = self.endpoint()
        with _client(endpoint) as client:
            for _ in range(2):
                response = client.get(STATUS + "?limit=50", headers=AUTHORIZATION)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["mode"], "normal")
            mark_reporting_unavailable(self.home)
            response = client.get(STATUS, headers=AUTHORIZATION)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["mode"], "incomplete")
            first = response.json()["reporting_coverage"]
            self.acknowledge(endpoint, first)
        reopened = self.endpoint().status()["reporting_coverage"]
        self.assertEqual(reopened["gap_id"], first["gap_id"])
        self.assertTrue(reopened["acknowledged"])
        mark_reporting_unavailable(self.home)
        current = self.endpoint().status()["reporting_coverage"]
        self.assertNotEqual(current["gap_id"], first["gap_id"])
        self.assertFalse(current["acknowledged"])

    def test_short_marker_read_does_not_become_a_legacy_empty_gap(self):
        mark_reporting_unavailable(self.home)
        with (
            patch.object(reporting_health.os, "read", return_value=b""),
            self.assertRaises(OperationalStatusUnavailable),
        ):
            read_reporting_gap(self.home)

    def _windows_handles(self):
        # Exercise the Windows branch without changing the host's os module.
        api = Mock(spec=windows_api.WindowsDatabaseApi)
        api.opened.side_effect = lambda parent, name, **kw: nullcontext(name)
        api.open.side_effect = lambda parent, name, **kw: os.open(self.home / name, os.O_RDONLY)
        api.close.side_effect = os.close
        crt = Mock()
        crt.open_osfhandle.side_effect = lambda handle, flags: handle
        windows_os = SimpleNamespace(
            name="nt",
            O_RDONLY=os.O_RDONLY,
            O_BINARY=0x8000,
            O_NOINHERIT=0x80,
            fsync=os.fsync,
            read=os.read,
            close=os.close,
            fstat=os.fstat,
            replace=os.replace,
        )
        self.enterContext(patch.object(reporting_health, "os", windows_os))
        self.enterContext(patch.object(windows_api, "WindowsDatabaseApi", return_value=api))
        self.enterContext(
            patch.object(
                windows, "_parts", return_value=("root", "home", "operational-status-unavailable")
            )
        )
        self.enterContext(patch.dict(sys.modules, {"msvcrt": crt}))
        return api, crt

    def test_windows_missing_leaf_publication_and_read_without_posix_flags(self):
        api, crt = self._windows_handles()
        self.assertIsNone(read_reporting_gap(self.home))
        mark_reporting_unavailable(self.home)
        api.flush.assert_called_once_with("home")
        self.assertIn(
            call("root", "home", directory=True, writable=True), api.opened.call_args_list
        )
        marker = read_reporting_gap(self.home)
        self.assertIsNotNone(marker)
        self.assertEqual(marker, read_reporting_gap(self.home))
        self.assertEqual(crt.open_osfhandle.call_args.args[1], 0x8080)
        self.assertEqual(api.no_named_streams.call_count, 2)
        api.close.assert_not_called()

    def test_windows_failed_publication_or_custody_is_never_an_absent_marker(self):
        api, crt = self._windows_handles()
        api.flush.side_effect = OSError
        with self.assertRaises(OSError):
            mark_reporting_unavailable(self.home)
        api.flush.assert_called_once_with("home")
        self.assertIsNotNone(read_reporting_gap(self.home))
        crt.open_osfhandle.side_effect = OSError
        with self.assertRaises(OperationalStatusUnavailable):
            read_reporting_gap(self.home)
        api.close.assert_called_once()
        api.open.side_effect = PermissionError
        with self.assertRaises(OperationalStatusUnavailable):
            read_reporting_gap(self.home)
        api.opened.side_effect = FileNotFoundError
        with self.assertRaises(OperationalStatusUnavailable):
            read_reporting_gap(self.home)
        with patch.object(windows, "_parts", side_effect=CoreStorageUnavailable):
            with self.assertRaises(OSError):
                mark_reporting_unavailable(self.home)
            with self.assertRaises(OperationalStatusUnavailable):
                read_reporting_gap(self.home)

    def _acknowledged_gap(self):
        mark_reporting_unavailable(self.home)
        endpoint = self.endpoint()
        first = endpoint.status()["reporting_coverage"]
        self.acknowledge(endpoint, first)
        self.assertTrue(endpoint.status()["reporting_coverage"]["acknowledged"])
        return first["gap_id"]

    def _assert_rotated(self, previous):
        status = self.endpoint().status()
        self.assertEqual(status["mode"], "incomplete")
        self.assertNotEqual(status["reporting_coverage"]["gap_id"], previous)
        self.assertFalse(status["reporting_coverage"]["acknowledged"])
        self.assertFalse(list(self.home.glob(".reporting-*")))

    @unittest.skipUnless(os.name == "nt", "requires native Windows NTFS sharing")
    def test_windows_reader_can_release_an_acknowledged_marker_during_publication(self):
        previous = self._acknowledged_gap()
        path = self.home / "operational-status-unavailable"
        with ExitStack() as held:
            api, parent = held.enter_context(reporting_health._windows_home(path, writable=False))
            held.enter_context(api.opened(parent, path.name, directory=False))
            # Release on the first refusal, without relying on thread scheduling.
            with patch.object(
                reporting_health, "sleep", side_effect=lambda _: held.close()
            ) as pause:
                mark_reporting_unavailable(self.home)
            pause.assert_called()
        self._assert_rotated(previous)

    def test_transient_windows_refusal_reuses_one_flushed_marker_after_acknowledgement(self):
        previous = self._acknowledged_gap()
        seen = []

        def replace(source, target):
            seen.append((source, source.read_bytes()))
            if len(seen) <= 2:
                raise _refused(5 if len(seen) == 1 else 32)
            os.replace(source, target)

        api = Mock()
        surface = SimpleNamespace(name="nt", fsync=Mock(wraps=os.fsync), replace=replace)
        with (
            patch.object(reporting_health, "os", surface),
            patch.object(
                reporting_health, "_windows_home", return_value=nullcontext((api, "home"))
            ),
            patch.object(reporting_health, "sleep"),
            self.assertNoLogs(commands.__name__, level="ERROR"),
        ):
            commands.mark_reporting_unavailable(self.home)
        self.assertEqual(len(seen), 3)
        self.assertEqual(len(set(seen)), 1)
        surface.fsync.assert_called_once()
        api.flush.assert_called_once_with("home")
        self._assert_rotated(previous)

    def test_windows_refusals_are_bounded_and_other_failures_are_not_retried(self):
        api, _ = self._windows_handles()
        for error, attempts in (
            (_refused(32), 5),
            (_refused(5), 5),
            (_refused(87), 1),
            (OSError(), 1),
        ):
            with (
                self.subTest(error=getattr(error, "winerror", None)),
                patch.object(reporting_health.os, "replace", side_effect=error) as replace,
                patch.object(reporting_health, "sleep") as pause,
            ):
                with self.assertRaises(OSError):
                    mark_reporting_unavailable(self.home)
                self.assertEqual(replace.call_count, attempts)
                self.assertEqual(pause.call_count, attempts - 1)
                self.assertLessEqual(sum(c.args[0] for c in pause.call_args_list), 0.05)
                self.assertFalse(list(self.home.glob(".reporting-*")))
        api.flush.assert_not_called()

    def test_uncertain_rename_does_not_retry_or_delete_a_different_file(self):
        self._windows_handles()

        def exercise(code, refusals, reused):
            seen = []

            def uncertain(source, target):
                seen.append(source)
                if len(seen) <= refusals:
                    raise _refused(32)
                os.replace(source, target)
                if reused:
                    source.write_bytes(b"other file")
                raise _refused(code)

            with (
                patch.object(reporting_health.os, "replace", side_effect=uncertain),
                patch.object(reporting_health, "sleep"),
                self.assertRaises(OSError),
            ):
                mark_reporting_unavailable(self.home)
            self.assertEqual(len(seen), refusals + 1)
            if reused:
                self.assertEqual(seen[-1].read_bytes(), b"other file")
            self.assertIsNotNone(read_reporting_gap(self.home))

        for code, refusals, reused in ((5, 0, False), (5, 0, True), (32, 4, True), (87, 0, True)):
            with self.subTest(code=code, refusals=refusals, reused=reused):
                exercise(code, refusals, reused)

    def test_posix_publication_does_not_retry_a_refused_rename(self):
        surface = SimpleNamespace(
            name="posix", fsync=os.fsync, replace=Mock(side_effect=_refused(5))
        )
        with patch.object(reporting_health, "os", surface), self.assertRaises(PermissionError):
            mark_reporting_unavailable(self.home)
        surface.replace.assert_called_once()
        self.assertFalse(list(self.home.glob(".reporting-*")))
