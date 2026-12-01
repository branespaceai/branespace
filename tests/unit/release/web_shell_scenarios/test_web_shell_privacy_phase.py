from __future__ import annotations

import os
import socket
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.runtime.web_shell.control import bind_installed_runtime_control
from tools.compatibility.compatibility_primitives import canonical_json_bytes, sha256_bytes
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.accessibility.first_stable_review import (
    INTEGRATION_PATH,
    SCOPE_DIGEST,
    SCOPE_PATH,
)
from tools.web_shell.distribution.web_shell_rollback_selection import (
    WebShellRollbackSelectionError,
    create_web_shell_rollback_selection_bytes,
    validate_web_shell_rollback_selection_bytes,
)
from tools.web_shell.runtime_harness import privacy_probe
from tools.web_shell.runtime_harness.privacy_probe import (
    CATEGORY_IDS,
    MarkerCustody,
    scan_payloads,
    scan_tree,
)
from tools.web_shell.runtime_harness.runtime_setup import installed_workspace_directory
from tools.web_shell_acceptance_phases import compatibility_closeout, privacy_and_recovery

_DIGEST = "sha256:" + ("1" * 64)


class WebShellPrivacyProbeTests(unittest.TestCase):
    def test_marker_custody_is_redacted_and_zeroes_retained_buffers(self) -> None:
        custody = MarkerCustody.create()
        retained = tuple(custody.categories.values())
        custody.add_sensitive("sensitive-authority-value")
        retained += tuple(custody.sensitive)

        self.assertEqual(tuple(custody.categories), CATEGORY_IDS)
        self.assertNotIn(custody.marker_strings()[0], repr(custody))
        custody.close()

        self.assertEqual(custody.categories, {})
        self.assertEqual(custody.sensitive, [])
        self.assertTrue(all(value and set(value) == {0} for value in retained))

    def test_exact_and_structural_disclosure_fail_closed(self) -> None:
        with self.assertRaises(WebShellAcceptanceError):
            scan_payloads("test", (b"prefix private-marker suffix",), (b"private-marker",))
        with self.assertRaises(WebShellAcceptanceError):
            scan_payloads(
                "test",
                (b"Authorization: Bearer abcdefghijklmnopqrstuvwxyz012345",),
                (),
            )
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            (root / "first").write_bytes(b"12345")
            (root / "second").write_bytes(b"abc")
            limits = {"_MAX_FILE_BYTES": 5, "_MAX_FILES": 2, "_MAX_TREE_BYTES": 8}
            with patch.multiple(privacy_probe, **limits):
                result = scan_tree("tree", root, ())
                self.assertEqual((result["payload_count"], result["byte_count"]), (2, 8))
                for name, value in limits.items():
                    with (
                        self.subTest(bound=name),
                        patch.object(privacy_probe, name, value - 1),
                        self.assertRaisesRegex(WebShellAcceptanceError, "safe boundary"),
                    ):
                        scan_tree("tree", root, ())
                with self.assertRaisesRegex(WebShellAcceptanceError, "sensitive material"):
                    scan_tree("tree", root, (b"abc",))

    def test_tree_scan_rejects_a_dangling_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            unsafe = root / "unsafe"
            unsafe.symlink_to(root / "absent")
            with self.assertRaises(WebShellAcceptanceError):
                scan_tree("tree", unsafe, ())

    def test_lifecycle_routes_every_loss_through_retained_product_custody(self) -> None:
        clean = SimpleNamespace(orphan_child_count=0, orphan_listener_count=0)
        core = SimpleNamespace(
            force_core_loss=Mock(return_value=clean),
            close=Mock(),
        )
        shell = SimpleNamespace(
            force_shell_loss=Mock(return_value=clean),
            close=Mock(),
        )
        forced = SimpleNamespace(
            force_parent_loss=Mock(return_value=clean),
            close=Mock(),
        )
        root = Path(self.enterContext(installed_workspace_directory())).resolve()
        home = root / "home"
        home.mkdir(mode=0o700)
        (home / "ordinary").write_bytes(b"one")
        if os.name == "posix":
            listener = bind_installed_runtime_control(home)
            self.addCleanup(listener.close)
            control = (listener.path, listener.path.lstat())
            with self.assertRaisesRegex(WebShellAcceptanceError, "did not settle"):
                privacy_probe._scan_tree("home", home, (), stopped_control=control)

            def lose_parent():
                listener.socket.close()
                return clean

            forced.force_parent_loss.side_effect = lose_parent
        products = iter((core, shell, forced))
        workspace = SimpleNamespace(
            root=root,
            home=home,
            launch=lambda: next(products),
            require_quiescent=lambda: clean,
        )
        failed_scan = scan_payloads("failed_start_output", (), ())
        with (
            patch.object(privacy_probe, "_failed_startup", return_value=failed_scan),
            patch.object(privacy_probe, "_require_no_workspace_process"),
        ):
            observed, scanned = privacy_probe.exercise_lifecycle(
                SimpleNamespace(),
                workspace,
                (),
            )

        core.force_core_loss.assert_called_once_with()
        shell.force_shell_loss.assert_called_once_with()
        forced.force_parent_loss.assert_called_once_with()
        for product in (core, shell, forced):
            product.close.assert_called_once_with()
        self.assertEqual(
            set(observed["scenarios"]),
            {
                "browser_closure",
                "core_loss",
                "failed_startup",
                "forced_shutdown",
                "shell_loss",
            },
        )
        self.assertEqual(observed["orphan_child_count"], 0)
        self.assertEqual((scanned["payload_count"], scanned["byte_count"]), (1, 3))
        if os.name == "posix":
            with self.assertRaisesRegex(WebShellAcceptanceError, "unsafe"):
                scan_tree("logs", home, ())
            with (
                patch.object(privacy_probe, "_MAX_FILES", 1),
                self.assertRaisesRegex(WebShellAcceptanceError, "safe boundary"),
            ):
                privacy_probe._scan_tree("home", home, (), stopped_control=control)
            with self.assertRaisesRegex(WebShellAcceptanceError, "sensitive material"):
                privacy_probe._scan_tree("home", home, (b"one",), stopped_control=control)
            with socket.socket(socket.AF_UNIX) as unrelated:
                unrelated.bind(str(home / "other.sock"))
            with self.assertRaisesRegex(WebShellAcceptanceError, "unsafe"):
                privacy_probe._scan_tree("home", home, (), stopped_control=control)
            (home / "other.sock").unlink()
            listener.path.rename(root / "previous")
            with socket.socket(socket.AF_UNIX) as replaced:
                replaced.bind(str(listener.path))
                listener.path.chmod(0o600)
            with self.assertRaisesRegex(WebShellAcceptanceError, "socket changed"):
                privacy_probe._scan_tree("home", home, (), stopped_control=control)

    def test_failed_start_helpers_never_destructively_signal_after_reap(self) -> None:
        terminal = SimpleNamespace(pid=201, poll=Mock(return_value=1), wait=Mock())
        with patch.object(privacy_probe.os, "killpg") as kill:
            privacy_probe._terminate_group(terminal)
        kill.assert_not_called()
        terminal.wait.assert_not_called()

        events: list[str] = []
        live = SimpleNamespace(
            pid=202,
            poll=Mock(side_effect=lambda: events.append("poll")),
            wait=Mock(side_effect=lambda **_kwargs: events.append("wait")),
        )
        with patch.object(
            privacy_probe.os,
            "killpg",
            side_effect=lambda *_args: events.append("kill"),
        ) as kill:
            privacy_probe._terminate_group(live)
        self.assertEqual(events, ["poll", "kill", "wait"])
        kill.assert_called_once_with(202, privacy_probe.signal.SIGKILL)

        with (
            patch.object(privacy_probe.os, "killpg", side_effect=ProcessLookupError) as probe,
        ):
            privacy_probe._require_group_absent(203)
        probe.assert_called_once_with(203, 0)

    def test_row_derives_required_aggregates_from_closed_scan_records(self) -> None:
        session = {
            "session_id_sha256": _DIGEST,
            "fresh_w3c_session": True,
            "origin_storage_preflight_empty": True,
            "origin_cache_storage_preflight_empty": True,
            "origin_storage_postcondition_empty": True,
            "origin_cache_storage_postcondition_empty": True,
            "reduced_motion": False,
        }
        surface = {
            "schema_id": "branespace.web_shell_privacy_surface_scan.v1",
            "schema_version": 1,
            "surface_id": "test",
            "payload_count": 0,
            "byte_count": 0,
            "exact_marker_hit_count": 0,
            "structural_secret_hit_count": 0,
        }
        lifecycle = {
            "schema_id": "branespace.web_shell_lifecycle_observation.v1",
            "schema_version": 1,
            "scenarios": {
                "browser_closure": "clean",
                "core_loss": "clean",
                "failed_startup": "clean",
                "forced_shutdown": "clean",
                "shell_loss": "clean",
            },
            "failed_start_output_scan_sha256": _DIGEST,
            "private_home_reused": True,
            "orphan_child_count": 0,
            "orphan_listener_count": 0,
            "unauthorized_retry_count": 0,
        }
        workspace = SimpleNamespace(
            home=Path("/not-read"),
            require_quiescent=lambda: SimpleNamespace(
                orphan_child_count=0,
                orphan_listener_count=0,
            ),
        )

        @contextmanager
        def workspace_custody(_context: object):
            yield workspace

        context = SimpleNamespace(diagnostics=SimpleNamespace(root=Path("/not-read")))
        with (
            patch.object(
                privacy_and_recovery,
                "installed_web_shell_workspace",
                workspace_custody,
            ),
            patch.object(
                privacy_and_recovery,
                "_browser_probe",
                return_value=(surface, surface, session),
            ),
            patch.object(
                privacy_and_recovery,
                "exercise_lifecycle",
                return_value=(lifecycle, surface),
            ),
            patch.object(privacy_and_recovery, "scan_tree", return_value=surface),
            patch.object(
                privacy_and_recovery,
                "artifact_payloads",
                return_value=(b"content-free-artifact",),
            ),
        ):
            evidence = privacy_and_recovery.run(context)

        observations = {
            item["observation_id"].removeprefix("privacy_and_recovery."): item["value"]
            for item in evidence["observations"]
        }
        self.assertTrue(observations["privacy_scan_sha256"].startswith("sha256:"))
        self.assertTrue(observations["lifecycle_evidence_sha256"].startswith("sha256:"))
        self.assertEqual(observations["orphan_child_count"], 0)
        self.assertEqual(observations["orphan_listener_count"], 0)
        self.assertEqual(observations["marker_category_count"], 7)
        self.assertEqual(evidence["webdriver_sessions"], [session])


class WebShellCompatibilityCloseoutTests(unittest.TestCase):
    def test_closeout_binds_signed_review_and_first_public_selection(self) -> None:
        context = _closeout_context()
        signed = SimpleNamespace(
            signature_sha256=context.captures["accessibility_review_signature"].sha256,
            reviewer_key_fingerprint=_DIGEST,
        )
        with (
            patch.object(compatibility_closeout, "_require_installed_release"),
            patch.object(compatibility_closeout, "_compatibility_record", return_value={}),
            patch.object(compatibility_closeout, "_manifest_digest", return_value=_DIGEST),
            patch.object(compatibility_closeout, "_require_browser_coordinate"),
            patch.object(
                compatibility_closeout,
                "accessibility_review_coordinates",
                return_value={"artifact_manifest_sha256": _DIGEST},
            ),
            patch.object(
                compatibility_closeout,
                "validate_signed_accessibility_owner_review_bytes",
                return_value=signed,
            ) as validate_review,
            patch.object(
                compatibility_closeout,
                "validate_web_shell_rollback_selection_bytes",
            ),
            patch.object(
                compatibility_closeout,
                "_coordinate",
                return_value={"implementation": "cpython"},
            ),
        ):
            evidence = compatibility_closeout.run(context)
            scope_evidence = compatibility_closeout.run(_closeout_context(deferred=True))

        validate_review.assert_called_once_with(
            b"review",
            b"signature",
            expected_coordinates={"artifact_manifest_sha256": _DIGEST},
        )
        observations = {
            item["observation_id"].removeprefix("compatibility_closeout."): item["value"]
            for item in evidence["observations"]
        }
        self.assertIs(observations["binary_rollback_available"], False)
        self.assertIs(observations["same_release_restore_required"], True)
        self.assertEqual(
            observations["accessibility_review_signature_sha256"], signed.signature_sha256
        )
        self.assertEqual(
            observations["accessibility_reviewer_key_fingerprint"], signed.reviewer_key_fingerprint
        )
        self.assertNotIn("independent_review_scope_sha256", observations)
        self.assertEqual(evidence["webdriver_sessions"], [])

        scoped = {
            item["observation_id"].removeprefix("compatibility_closeout."): item["value"]
            for item in scope_evidence["observations"]
        }
        self.assertEqual(scoped["independent_review_scope_sha256"], SCOPE_DIGEST)
        self.assertFalse(any(key.startswith("accessibility_review") for key in scoped))
        self.assertNotEqual(scoped["complete_tuple_sha256"], observations["complete_tuple_sha256"])
        self.assertEqual(
            scoped["integration_contract_sha256"], observations["integration_contract_sha256"]
        )

    def test_bootstrap_selection_is_canonical_and_cannot_invent_rollback(self) -> None:
        inputs = {
            "compatibility_record_bytes": b"compatibility",
            "compatibility_lock_bytes": b"lock",
            "shell_archive_bytes": b"archive",
            "integration_contract_bytes": b"contract",
        }
        raw = create_web_shell_rollback_selection_bytes(**inputs)
        value = validate_web_shell_rollback_selection_bytes(raw, **inputs)
        self.assertEqual(raw, canonical_json_bytes(value))
        self.assertIs(value["binary_rollback_available"], False)

        invented = dict(value)
        invented["binary_rollback_available"] = True
        with self.assertRaises(WebShellRollbackSelectionError):
            validate_web_shell_rollback_selection_bytes(
                canonical_json_bytes(invented),
                **inputs,
            )


def _closeout_context(*, deferred: bool = False) -> SimpleNamespace:
    def captured(contents: bytes) -> SimpleNamespace:
        return SimpleNamespace(contents=contents, sha256="sha256:" + sha256_bytes(contents))

    root = Path(__file__).resolve().parents[4]
    contract = captured((root / INTEGRATION_PATH).read_bytes())
    lock = {
        "release": {"product": "branespace", "channel": "stable", "version": "0.1.0"},
        "operator_documents": {
            "web_shell_integration": {"bundle_path": INTEGRATION_PATH, "sha256": contract.sha256}
        },
    }
    review = (
        {"accessibility_review": captured((root / SCOPE_PATH).read_bytes())}
        if deferred
        else {
            "accessibility_review": captured(b"review"),
            "accessibility_review_signature": captured(b"signature"),
        }
    )
    return SimpleNamespace(
        lock=lock,
        installed_python=Path("/installed/python"),
        spec=SimpleNamespace(),
        safari=SimpleNamespace(),
        source_pins={"core": {"repository_id": "branespace", "commit": "1" * 40}},
        captures={
            **review,
            "compatibility_record": captured(b"compatibility"),
            "compatibility_lock": captured(canonical_json_bytes(lock)),
            "core_wheel": captured(b"wheel"),
            "integration_contract": contract,
            "rollback_record": captured(b"rollback"),
            "shell_archive": captured(b"archive"),
        },
    )


if __name__ == "__main__":
    unittest.main()
