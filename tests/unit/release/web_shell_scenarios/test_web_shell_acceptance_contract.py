from __future__ import annotations

import copy
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tools.compatibility.compatibility_primitives import canonical_json_bytes
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_gate_runner.execution import private_diagnostic_directory
from tools.release_gate_runner.web_shell import _create_diagnostic_directory
from tools.web_shell.acceptance.web_shell_acceptance_aggregate import _build_equality
from tools.web_shell.acceptance.web_shell_acceptance_contract import (
    ROW_IDS,
    WebShellAcceptanceError,
    publish_web_shell_acceptance_result,
    source_pins_from_lock,
    validate_web_shell_acceptance_result_bytes,
    web_shell_details,
)
from tools.web_shell.acceptance.web_shell_acceptance_diagnostics import (
    BROWSER_PHASE_IDS,
    WebShellDiagnosticSession,
    browser_session_summary,
    diagnostic_tree_sha256,
    phase_evidence,
)
from tools.web_shell.distribution.web_shell_rollback_selection import (
    WebShellRollbackSelectionError,
    create_web_shell_rollback_selection_bytes,
    validate_web_shell_rollback_selection_bytes,
)
from tools.web_shell_acceptance_phases import (
    PHASE_IMPLEMENTATIONS,
    compatibility_closeout,
)

DIGEST = "sha256:" + ("a" * 64)
OTHER_DIGEST = "sha256:" + ("b" * 64)
CORE_COMMIT = "1" * 40


def _indexed_digest(value: int) -> str:
    return f"sha256:{value:064x}"


def _webdriver_session(
    identity: str,
    *,
    reduced_motion: bool,
) -> dict[str, object]:
    return {
        "session_id_sha256": identity,
        "fresh_w3c_session": True,
        "origin_storage_preflight_empty": True,
        "origin_cache_storage_preflight_empty": True,
        "origin_storage_postcondition_empty": True,
        "origin_cache_storage_postcondition_empty": True,
        "reduced_motion": reduced_motion,
    }


def _signed_review_session(
    identity: str,
    *,
    reduced_motion: bool,
) -> dict[str, object]:
    return {
        **_webdriver_session(identity, reduced_motion=reduced_motion),
        "evidence_tier": "independent_signed_review",
    }


class WebShellAcceptanceResultContractTests(unittest.TestCase):
    def test_closed_canonical_result_derives_path_free_dedicated_details(self) -> None:
        value = _result_fixture()
        raw = canonical_json_bytes(value)

        self.assertEqual(validate_web_shell_acceptance_result_bytes(raw), value)
        details = web_shell_details(value, raw=raw)

        self.assertEqual(
            details["schema_id"],
            "branespace.release_web_shell_gate_details.v1",
        )
        self.assertEqual(details["diagnostic_tree_sha256"], DIGEST)
        self.assertEqual(tuple(details["rows"]), tuple(sorted(ROW_IDS)))
        self.assertNotIn("path", canonical_json_bytes(details).decode("utf-8"))

        for role, pin in value["source_pins"].items():
            if role != "core":
                pin["source_subpath"] = pin["repository_id"]
                pin["repository_id"] = "branespace_plugins"
        locked = source_pins_from_lock(value)
        self.assertEqual(locked, value["source_pins"])
        self.assertEqual(
            web_shell_details(value, raw=canonical_json_bytes(value))["source_pins"], locked
        )

    def test_result_rejects_noncanonical_unknown_skipped_and_build_drift(self) -> None:
        value = _result_fixture()
        mutations = []
        unknown = copy.deepcopy(value)
        unknown["unexpected"] = True
        mutations.append(canonical_json_bytes(unknown))
        skipped = copy.deepcopy(value)
        skipped["rows"]["system"]["skipped"] = 1
        mutations.append(canonical_json_bytes(skipped))
        drift = copy.deepcopy(value)
        drift["builds"]["b"]["archive_sha256"] = OTHER_DIGEST
        mutations.append(canonical_json_bytes(drift))
        package_drift = copy.deepcopy(value)
        package_drift["builds"]["b"]["package_json_sha256"] = OTHER_DIGEST
        mutations.append(canonical_json_bytes(package_drift))
        disclosed = copy.deepcopy(value)
        disclosed["source_pins"]["core"]["repository_path"] = "/private/source"
        mutations.append(canonical_json_bytes(disclosed))
        for project in (None, "provider.openai", "/private/source/memory", "../memory"):
            invalid = copy.deepcopy(value)
            pin = invalid["source_pins"]["memory"]
            pin["repository_id"] = "branespace_plugins"
            if project is not None:
                pin["source_subpath"] = project
            mutations.append(canonical_json_bytes(invalid))
            with self.subTest(project=project), self.assertRaises(WebShellAcceptanceError):
                source_pins_from_lock(invalid)
        session_drift = copy.deepcopy(value)
        session_drift["host"]["safari"]["session_count"] = 3
        mutations.append(canonical_json_bytes(session_drift))

        for raw in mutations:
            with self.subTest(raw=raw[:80]), self.assertRaises(WebShellAcceptanceError):
                validate_web_shell_acceptance_result_bytes(raw)
        with self.assertRaises(WebShellAcceptanceError):
            validate_web_shell_acceptance_result_bytes(canonical_json_bytes(value) + b"\n")

    def test_aggregate_rejects_package_json_drift(self) -> None:
        value = _result_fixture()
        first = value["builds"]["a"]
        second = copy.deepcopy(value["builds"]["b"])
        second["package_json_sha256"] = OTHER_DIGEST
        equality = _build_equality(first, second)
        self.assertFalse(equality["package_json"])
        self.assertFalse(equality["all_equal"])

    def test_result_publication_is_private_atomic_and_no_replace(self) -> None:
        value = _result_fixture()
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            os.chmod(root, 0o700)
            output = root / "result.json"

            self.assertEqual(publish_web_shell_acceptance_result(output, value), output)
            self.assertEqual(output.stat().st_mode & 0o777, 0o600)
            self.assertEqual(output.read_bytes(), canonical_json_bytes(value))
            with self.assertRaises(WebShellAcceptanceError):
                publish_web_shell_acceptance_result(output, value)


class WebShellAcceptanceDiagnosticTests(unittest.TestCase):
    def test_outer_runner_creates_one_exact_private_child_namespace(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            os.chmod(root, 0o700)
            with private_diagnostic_directory(root) as diagnostics:
                child = _create_diagnostic_directory(diagnostics)
                child.require_current()
                self.assertEqual(child.path.parent, root)
                self.assertEqual(child.path.stat().st_mode & 0o777, 0o700)
                with self.assertRaises(ReleaseValidationError):
                    _create_diagnostic_directory(diagnostics)

    def test_phase_catalog_is_exact_parallel_and_executable(self) -> None:
        self.assertEqual(
            tuple(phase_id for phase_id, _implementation in PHASE_IMPLEMENTATIONS),
            ROW_IDS,
        )
        self.assertEqual(
            len({implementation.__module__ for _phase_id, implementation in PHASE_IMPLEMENTATIONS}),
            len(ROW_IDS),
        )
        self.assertEqual(
            dict(PHASE_IMPLEMENTATIONS)["spatial_semantics"].__module__,
            "tools.web_shell_acceptance_phases.spatial_semantics",
        )

    def test_failure_preserves_fixed_private_progress_without_exception_content(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            os.chmod(root, 0o700)
            session = WebShellDiagnosticSession.open_new(root)
            try:
                session.phase_started("artifact_custody")
                session.phase_failed(
                    "artifact_custody",
                    WebShellAcceptanceError("/private/secret token=not-recorded"),
                )
            finally:
                session.close()

            names = sorted(path.name for path in root.iterdir())
            self.assertEqual(
                names,
                [
                    "00-run-started.json",
                    "01-artifact_custody-failed.json",
                    "01-artifact_custody-started.json",
                ],
            )
            joined = b"".join(path.read_bytes() for path in sorted(root.iterdir()))
            self.assertNotIn(b"/private/secret", joined)
            self.assertNotIn(b"not-recorded", joined)
            self.assertTrue(diagnostic_tree_sha256(root).startswith("sha256:"))

    def test_artifact_pass_evidence_is_immutable_and_reuse_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            os.chmod(root, 0o700)
            session = WebShellDiagnosticSession.open_new(root)
            try:
                session.phase_started("artifact_custody")
                observed = session.phase_passed(
                    "artifact_custody",
                    phase_evidence(
                        "artifact_custody",
                        {
                            "shell_archive_sha256": DIGEST,
                            "artifact_manifest_sha256": DIGEST,
                            "qualified_build_receipt_sha256": DIGEST,
                            "asset_tree_sha256": DIGEST,
                        },
                    ),
                )
                self.assertTrue(observed.startswith("sha256:"))
                with self.assertRaises(WebShellAcceptanceError):
                    session.phase_started("artifact_custody")
            finally:
                session.close()

            for path in root.iterdir():
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(WebShellAcceptanceError):
                WebShellDiagnosticSession.open_new(root)

    def test_phase_evidence_is_closed_content_free_and_row_generic(self) -> None:
        evidence = phase_evidence(
            "initial_authority",
            {
                "failure_cases": 8,
                "fragment_scrubbed_before_network": True,
                "observation_record_sha256": DIGEST,
            },
            webdriver_sessions=[_webdriver_session(DIGEST, reduced_motion=False)],
        )
        self.assertEqual(evidence["phase_id"], "initial_authority")
        self.assertEqual(evidence["skipped"], 0)
        self.assertEqual(
            [item["kind"] for item in evidence["observations"]],
            ["count", "boolean", "digest"],
        )
        with self.assertRaises(WebShellAcceptanceError):
            phase_evidence("initial_authority", {"trusted_url": "https://secret"})

    def test_spatial_row_owns_exactly_one_ordinary_direct_session(self) -> None:
        evidence = phase_evidence(
            "spatial_semantics",
            {"ordinary_spatial_passed": True},
            webdriver_sessions=[_webdriver_session(DIGEST, reduced_motion=False)],
        )
        self.assertEqual(len(evidence["webdriver_sessions"]), 1)
        self.assertEqual(evidence["signed_review_sessions"], [])
        with self.assertRaisesRegex(WebShellAcceptanceError, "ordinary-motion"):
            phase_evidence(
                "spatial_semantics",
                {"ordinary_spatial_passed": True},
                webdriver_sessions=[_webdriver_session(DIGEST, reduced_motion=True)],
            )
        with self.assertRaisesRegex(WebShellAcceptanceError, "ordinary-motion"):
            phase_evidence(
                "spatial_semantics",
                {"ordinary_spatial_passed": True},
                webdriver_sessions=[
                    _webdriver_session(DIGEST, reduced_motion=False),
                    _webdriver_session(OTHER_DIGEST, reduced_motion=True),
                ],
            )

    def test_browser_session_aggregate_is_derived_from_exact_row_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            os.chmod(root, 0o700)
            session = WebShellDiagnosticSession.open_new(root)
            try:
                session_number = 1
                for phase_id in ROW_IDS:
                    sessions = []
                    signed_sessions = []
                    if phase_id in BROWSER_PHASE_IDS:
                        sessions.append(
                            _webdriver_session(
                                _indexed_digest(session_number),
                                reduced_motion=False,
                            )
                        )
                        session_number += 1
                        if phase_id == "accessibility":
                            signed_sessions.extend(
                                (
                                    _signed_review_session(
                                        _indexed_digest(session_number),
                                        reduced_motion=False,
                                    ),
                                    _signed_review_session(
                                        _indexed_digest(session_number + 1),
                                        reduced_motion=True,
                                    ),
                                )
                            )
                            session_number += 2
                    session.phase_started(phase_id)
                    session.phase_passed(
                        phase_id,
                        phase_evidence(
                            phase_id,
                            {"direct_observation_count": 1},
                            webdriver_sessions=sessions,
                            signed_review_sessions=signed_sessions,
                        ),
                    )
                summary = browser_session_summary(root)
            finally:
                session.close()

        self.assertEqual(summary["session_count"], 12)
        self.assertEqual(summary["ordinary_motion_session_count"], 11)
        self.assertEqual(summary["reduced_motion_session_count"], 1)
        self.assertTrue(summary["all_sessions_fresh"])
        self.assertTrue(summary["webdriver_session_set_sha256"].startswith("sha256:"))


def _result_fixture() -> dict[str, object]:
    build = {
        "source_commit": CORE_COMMIT,
        "package_json_sha256": DIGEST,
        "package_lock_sha256": DIGEST,
        "authenticated_cache_inventory_sha256": DIGEST,
        "installed_lock_closure_tree_sha256": DIGEST,
        "dist_tree_sha256": DIGEST,
        "legal_bundle_manifest_sha256": DIGEST,
        "qualified_build_receipt_sha256": DIGEST,
        "archive_sha256": DIGEST,
        "manifest_sha256": DIGEST,
    }
    repositories = {
        "core": "branespace",
        "ollama_provider": "provider.ollama",
        "openai_provider": "provider.openai",
        "public_text_link_filter": "provider.public_text_link_filter",
        "spatial_local_lexical": "spatial.local_lexical",
        "agentic_engine": "agentic_engine",
        "memory": "memory",
        "macos_computer_resource": "agentic_computer_resource_local",
    }
    return {
        "schema_id": "branespace.web_shell_acceptance_result.v1",
        "schema_version": 1,
        "status": "passed",
        "inputs": {
            "compatibility_record_sha256": DIGEST,
            "shell_archive_sha256": DIGEST,
            "artifact_manifest_sha256": DIGEST,
            "qualified_build_receipt_sha256": DIGEST,
            "core_compatibility_lock_sha256": DIGEST,
            "core_wheel_sha256": DIGEST,
            "integration_contract_sha256": DIGEST,
            "accessibility_owner_review_sha256": DIGEST,
            "accessibility_owner_review_signature_sha256": DIGEST,
            "accessibility_probe_source_sha256": DIGEST,
            "rollback_record_sha256": DIGEST,
        },
        "builds": {
            "a": copy.deepcopy(build),
            "b": copy.deepcopy(build),
            "equality": {
                "source": True,
                "package_json": True,
                "lock": True,
                "authenticated_inventory": True,
                "installed_closure": True,
                "dist": True,
                "legal_bundle": True,
                "build_receipt": True,
                "archive": True,
                "manifest": True,
                "all_equal": True,
            },
        },
        "source_pins": {
            role: {
                "repository_id": repository,
                "commit": CORE_COMMIT if role == "core" else "2" * 40,
            }
            for role, repository in repositories.items()
        },
        "host": {
            "operating_system": "macos",
            "operating_system_version": "27.0.1",
            "operating_system_build": "26A434",
            "architecture": "arm64",
            "safari": {
                "product": "Safari",
                "channel": "stable",
                "version": "27.0.1",
                "build": "22625.1.29.11.28",
                "bundle_identifier": "com.apple.Safari",
                "safari_executable_sha256": DIGEST,
                "safaridriver_version": "27.0.1",
                "safaridriver_binary_sha256": DIGEST,
                "safaridriver_version_output_sha256": DIGEST,
                "safari_info_plist_sha256": DIGEST,
                "profile": "isolated_webdriver_automation",
                "webdriver_session_set_sha256": DIGEST,
                "session_count": 2,
                "all_sessions_fresh": True,
                "all_origin_storage_preflight_empty": True,
                "all_origin_cache_storage_preflight_empty": True,
                "all_origin_storage_postcondition_empty": True,
                "all_origin_cache_storage_postcondition_empty": True,
                "reduced_motion_session_count": 1,
                "ordinary_motion_session_count": 1,
            },
        },
        "rows": {
            row_id: {
                "status": "passed",
                "evidence_sha256": DIGEST,
                "skipped": 0,
            }
            for row_id in ROW_IDS
        },
        "diagnostic_tree_sha256": DIGEST,
        "privacy_scan_sha256": DIGEST,
        "lifecycle": {
            "outcome": "clean",
            "orphan_child_count": 0,
            "orphan_listener_count": 0,
            "evidence_sha256": DIGEST,
        },
        "publication": {
            "profile_id": "branespace.atomic_no_replace.v1",
            "target_preexisting": False,
        },
    }


class WebShellRollbackSelectionContractTests(unittest.TestCase):
    def test_first_public_selection_is_closed_canonical_and_input_bound(self) -> None:
        inputs = _rollback_input_bytes()
        raw = create_web_shell_rollback_selection_bytes(**inputs)

        value = validate_web_shell_rollback_selection_bytes(raw, **inputs)

        self.assertEqual(value["status"], "unavailable_first_public_release")
        self.assertIs(value["binary_rollback_available"], False)
        self.assertIsNone(value["prior_selection"])
        self.assertEqual(
            value["future_release_requirement"],
            "select_prior_qualified_complete_tuple",
        )
        self.assertEqual(raw, canonical_json_bytes(value))

    def test_selection_rejects_coordinate_drift_future_reuse_and_template(self) -> None:
        inputs = _rollback_input_bytes()
        raw = create_web_shell_rollback_selection_bytes(**inputs)
        value = validate_web_shell_rollback_selection_bytes(raw, **inputs)
        mutations = []
        future = copy.deepcopy(value)
        future["release_version"] = "0.1.0rc2"
        mutations.append(canonical_json_bytes(future))
        invented = copy.deepcopy(value)
        invented["binary_rollback_available"] = True
        mutations.append(canonical_json_bytes(invented))
        reason = copy.deepcopy(value)
        reason["reason"] = "no prior release"
        mutations.append(canonical_json_bytes(reason))

        for candidate in mutations:
            with (
                self.subTest(candidate=candidate[:80]),
                self.assertRaises(WebShellRollbackSelectionError),
            ):
                validate_web_shell_rollback_selection_bytes(candidate, **inputs)
        with self.assertRaises(WebShellRollbackSelectionError):
            validate_web_shell_rollback_selection_bytes(
                raw,
                **{**inputs, "shell_archive_bytes": b"changed archive"},
            )
        template = Path(
            "docs/release/web-shell/0.1.0rc1-web-shell-rollback-selection-template.json"
        ).read_bytes()
        with self.assertRaises(WebShellRollbackSelectionError):
            validate_web_shell_rollback_selection_bytes(template, **inputs)


class WebShellCompatibilityCloseoutPhaseTests(unittest.TestCase):
    def test_closeout_binds_installed_tuple_review_and_honest_recovery(self) -> None:
        context = _compatibility_closeout_context()
        with (
            patch.object(compatibility_closeout, "_require_installed_release") as installed,
            patch.object(
                compatibility_closeout,
                "accessibility_review_coordinates",
                return_value={"artifact_manifest_sha256": DIGEST},
            ),
            patch.object(
                compatibility_closeout,
                "validate_signed_accessibility_owner_review_bytes",
            ) as accessibility,
            patch.object(
                compatibility_closeout,
                "validate_web_shell_rollback_selection_bytes",
            ) as rollback,
        ):
            accessibility.return_value = SimpleNamespace(
                signature_sha256=DIGEST,
                reviewer_key_fingerprint=DIGEST,
            )
            evidence = compatibility_closeout.run(context)

        installed.assert_called_once_with(context)
        accessibility.assert_called_once()
        rollback.assert_called_once()
        observations = {
            item["observation_id"].removeprefix("compatibility_closeout."): item["value"]
            for item in evidence["observations"]
        }
        self.assertIs(observations["binary_rollback_available"], False)
        self.assertIs(observations["same_release_restore_required"], True)
        self.assertIs(observations["tuple_revalidated_with_installed_core"], True)
        self.assertEqual(evidence["webdriver_sessions"], [])

    def test_closeout_rejects_browser_coordinate_drift(self) -> None:
        context = _compatibility_closeout_context()
        context.safari.safari_build = "changed"
        with (
            patch.object(compatibility_closeout, "_require_installed_release"),
            self.assertRaises(WebShellAcceptanceError),
        ):
            compatibility_closeout.run(context)


def _rollback_input_bytes() -> dict[str, bytes]:
    return {
        "compatibility_record_bytes": b"compatibility",
        "compatibility_lock_bytes": b"lock",
        "shell_archive_bytes": b"archive",
        "integration_contract_bytes": b"integration",
    }


def _compatibility_closeout_context() -> SimpleNamespace:
    safari = SimpleNamespace(
        safari_version="27.0.1",
        safari_build="22625.1.29.11.28",
        safari_bundle_identifier="com.apple.Safari",
        safari_executable_sha256=DIGEST,
        safaridriver_version="Included with Safari 27.0.1",
        safaridriver_binary_sha256=DIGEST,
        safaridriver_version_output_sha256=DIGEST,
        safari_info_plist_sha256=DIGEST,
    )
    record = {
        "shell": {"artifact": {"manifest_sha256": DIGEST}},
        "envelope": {
            "runtime": {
                "implementation": "cpython",
                "version": "3.14.0",
                "platform": "darwin",
                "architecture": "arm64",
                "server_tree_sha256": DIGEST,
            },
            "browser": {
                "name": "safari",
                "version": safari.safari_version,
                "build": safari.safari_build,
                "bundle_identifier": safari.safari_bundle_identifier,
                "safari_executable_sha256": safari.safari_executable_sha256,
                "safaridriver_version": safari.safaridriver_version,
                "safaridriver_binary_sha256": safari.safaridriver_binary_sha256,
                "safaridriver_version_output_sha256": (safari.safaridriver_version_output_sha256),
                "safari_info_plist_sha256": safari.safari_info_plist_sha256,
            },
        },
    }

    def captured(contents: bytes) -> SimpleNamespace:
        return SimpleNamespace(contents=contents, sha256=DIGEST)

    return SimpleNamespace(
        lock={},
        installed_python=Path("/installed/python"),
        spec=SimpleNamespace(),
        safari=safari,
        source_pins={"core": {"repository_id": "branespace", "commit": CORE_COMMIT}},
        captures={
            "accessibility_review": captured(b"review"),
            "accessibility_review_signature": captured(b"signature"),
            "compatibility_record": captured(canonical_json_bytes(record)),
            "compatibility_lock": captured(b"lock"),
            "core_wheel": captured(b"wheel"),
            "integration_contract": captured(b"contract"),
            "rollback_record": captured(b"rollback"),
            "shell_archive": captured(b"archive"),
        },
    )


if __name__ == "__main__":
    unittest.main()
