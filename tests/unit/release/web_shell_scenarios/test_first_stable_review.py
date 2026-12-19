"""First stable Safari review selection and machine-only public evidence."""

from __future__ import annotations

import copy
import hashlib
import json
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tests.unit.release.web_shell_acceptance.accessibility_phase_fixtures import webdriver_session
from tests.unit.release.web_shell_scenarios.test_web_shell_acceptance_contract import (
    DIGEST,
    OTHER_DIGEST,
    _indexed_digest,
    _result_fixture,
)
from tools.compatibility._compatibility_lock_procedures import validate_procedure_command
from tools.compatibility.compatibility_primitives import (
    CompatibilityLockError,
    canonical_json_bytes,
    validate_schema_value,
)
from tools.compatibility.schema_documents import load_release_schema
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.acceptance.web_shell_acceptance_contract import (
    ROW_IDS,
    WebShellAcceptanceError,
    validate_web_shell_acceptance_result_bytes,
    web_shell_details,
)
from tools.web_shell.acceptance.web_shell_acceptance_diagnostics import (
    BROWSER_PHASE_IDS,
    phase_evidence,
)
from tools.web_shell.acceptance.web_shell_acceptance_phase_evidence import (
    browser_session_summary_from_records,
)
from tools.web_shell.accessibility.first_stable_review import (
    DEFERRED_OBSERVATIONS,
    INTEGRATION_PATH,
    SCOPE_BYTES,
    SCOPE_DIGEST,
    SCOPE_PATH,
    deferred_review,
    review_input_digests,
)
from tools.web_shell.spatial_probe.spatial_semantics_probe import SpatialSemanticsProbe
from tools.web_shell_browser_support.web_shell_browser import WebDriverElement, WebDriverKey


def _chrome_history_session(pins=None, inputs=None):
    if pins is None:
        pins = {"core": {"commit": "1" * 40}}
    if inputs is None:
        inputs = {
            key: DIGEST
            for key in (
                "core_wheel_sha256",
                "shell_archive_sha256",
                "core_compatibility_lock_sha256",
            )
        }
    return {
        "browser_control_method": "playwright_chromium_cdp",
        "product": "Google Chrome",
        "version": "158.0.8127.38",
        "execution_host": "separate_macos_host",
        "browser_executable_sha256": _indexed_digest(60),
        "browser_framework_sha256": _indexed_digest(61),
        "playwright_sha256": _indexed_digest(62),
        "browser_context_id_sha256": _indexed_digest(63),
        "target_id_sha256": _indexed_digest(64),
        "fresh_context": True,
        "origin_storage_preflight_empty": True,
        "origin_cache_storage_preflight_empty": True,
        "origin_storage_postcondition_empty": True,
        "origin_cache_storage_postcondition_empty": True,
        "reduced_motion": False,
        "core_source_commit": pins["core"]["commit"],
        "core_wheel_sha256": inputs["core_wheel_sha256"],
        "shell_archive_sha256": inputs["shell_archive_sha256"],
        "compatibility_lock_sha256": inputs["core_compatibility_lock_sha256"],
    }


def _chrome_history_facts():
    return {
        "attachment_digest_drift_failed": True,
        "attachment_import_selected": True,
        "closed_completed_history_selected": True,
        "contextual_provider_completed": True,
        "persistent_context_authority_active": True,
        "history_and_attachment_conjunction_completed": True,
        "history_revoke_preserved_leaf_authority": True,
        "missing_contextual_authority_blocked": True,
        "per_turn_exclusion_available": True,
        "prior_attachment_reuse_count": 1,
        "silent_attachment_fallback_count": 0,
        "unsupported_media_failed": True,
        "fresh_product_process_count": 1,
        "orphan_child_count": 0,
        "orphan_listener_count": 0,
        "file_input_selection_count": 3,
        "presenter_accepted_turn_count": 7,
        "presenter_dispatched_turn_count": 7,
        "completed_turn_count": 5,
        "failed_turn_count": 2,
        "job_count": 6,
        "material_graph_count": 3,
    }


class FirstStableSafariReviewTests(unittest.TestCase):
    def test_first_stable_review_is_selected_only_by_its_exact_release_and_contract(self) -> None:
        root = Path(__file__).resolve().parents[4]

        def captured(content):
            return SimpleNamespace(
                contents=content, sha256="sha256:" + hashlib.sha256(content).hexdigest()
            )

        contract = captured((root / INTEGRATION_PATH).read_bytes())
        scope = captured((root / SCOPE_PATH).read_bytes())
        self.assertEqual(scope.contents, SCOPE_BYTES)
        lock = {
            "release": {"version": "0.1.0", "product": "branespace", "channel": "stable"},
            "operator_documents": {
                "web_shell_integration": {
                    "bundle_path": INTEGRATION_PATH,
                    "sha256": contract.sha256,
                }
            },
        }
        inputs = {"accessibility_review": scope, "integration_contract": contract}
        self.assertTrue(deferred_review(lock, inputs))
        self.assertEqual(
            review_input_digests(lock, inputs),
            {"independent_accessibility_review_scope_sha256": SCOPE_DIGEST},
        )
        for altered in (
            {**inputs, "accessibility_review": captured(SCOPE_BYTES + b" ")},
            {**inputs, "accessibility_review_signature": captured(b"pretend signature")},
            {**inputs, "integration_contract": captured(b"unselected old full review")},
        ):
            with self.assertRaises(ReleaseValidationError):
                deferred_review(lock, altered)
        for key, bad in (
            ("product", "other"),
            ("version", "0.1.1"),
            ("version", "0.1.0rc1"),
            ("channel", "preview"),
        ):
            with self.subTest(field=key, bad=bad), self.assertRaises(ReleaseValidationError):
                deferred_review({**lock, "release": {**lock["release"], key: bad}}, inputs)
        stable = json.loads(
            (root / "docs/release/qualification/0.1.0-acceptance-procedures.json").read_bytes()
        )["procedures"]["web_shell_presenter_contract"]
        historical = json.loads(
            (root / "docs/release/qualification/0.1.0rc1-acceptance-procedures.json").read_bytes()
        )["procedures"]["web_shell_presenter_contract"]
        validate_procedure_command(stable, release_version="0.1.0")
        validate_procedure_command(historical, release_version="0.1.0rc1")
        with self.assertRaises(CompatibilityLockError):
            validate_procedure_command(stable, release_version="0.1.1")
        self.assertNotIn("--accessibility-review-signature", stable["command_template"])
        self.assertIn("--accessibility-review-signature", historical["command_template"])

    def test_first_stable_public_receipt_discloses_deferrals_and_rejects_mixed_claims(self) -> None:
        root = Path(__file__).resolve().parents[4]
        audit = load_release_schema(
            root / "docs/release/schemas/0.1.0/acceptance-audit-v1.schema.json"
        )
        result = _result_fixture()
        raw = canonical_json_bytes(result)
        signed = web_shell_details(result, raw=raw)
        schema = audit["$defs"]["web_shell_evidence_details"]
        validate_schema_value(signed, schema=schema, root=audit, path="$", depth=0)
        inputs = result["inputs"]
        del (
            inputs["accessibility_owner_review_sha256"],
            inputs["accessibility_owner_review_signature_sha256"],
        )
        inputs["independent_accessibility_review_scope_sha256"] = SCOPE_DIGEST
        row = result["rows"]["accessibility"]
        row.update(
            status="machine_verified", independent_owner_observations=dict(DEFERRED_OBSERVATIONS)
        )
        safari = result["host"]["safari"]
        safari["ordinary_motion_session_count"] = safari["session_count"]
        safari["reduced_motion_session_count"] = 0
        with self.assertRaises(WebShellAcceptanceError):
            validate_web_shell_acceptance_result_bytes(canonical_json_bytes(result))
        result["host"]["chrome"] = _chrome_history_session(result["source_pins"], result["inputs"])
        result["rows"]["history_and_attachments"]["browser_control_method"] = (
            "playwright_chromium_cdp"
        )
        details = web_shell_details(result, raw=canonical_json_bytes(result))
        validate_schema_value(details, schema=schema, root=audit, path="$", depth=0)
        for key in (
            "core_source_commit",
            "core_wheel_sha256",
            "shell_archive_sha256",
            "compatibility_lock_sha256",
            "target_id_sha256",
        ):
            bad = copy.deepcopy(result)
            bad["host"]["chrome"][key] = (
                bad["host"]["chrome"]["browser_context_id_sha256"]
                if key == "target_id_sha256"
                else ("b" * 40 if key == "core_source_commit" else OTHER_DIGEST)
            )
            with self.subTest(key=key), self.assertRaises(WebShellAcceptanceError):
                validate_web_shell_acceptance_result_bytes(canonical_json_bytes(bad))
        for mode in ("claim_safari", "claim_old_profile", "move_row", "omit_chrome"):
            bad = copy.deepcopy(result)
            if mode == "claim_safari":
                bad["host"]["safari"]["chrome"] = bad["host"].pop("chrome")
            elif mode == "claim_old_profile":
                bad["inputs"] = copy.deepcopy(_result_fixture()["inputs"])
                bad["rows"]["accessibility"] = copy.deepcopy(
                    _result_fixture()["rows"]["accessibility"]
                )
                bad["host"]["safari"] = copy.deepcopy(_result_fixture()["host"]["safari"])
            elif mode == "move_row":
                bad["rows"]["live_activity"], bad["rows"]["history_and_attachments"] = (
                    bad["rows"]["history_and_attachments"],
                    bad["rows"]["live_activity"],
                )
            else:
                del bad["host"]["chrome"]
            with self.subTest(mode=mode), self.assertRaises(WebShellAcceptanceError):
                validate_web_shell_acceptance_result_bytes(canonical_json_bytes(bad))
        for group, key, value in (
            ("inputs", "accessibility_owner_review_signature_sha256", DIGEST),
            ("inputs", "independent_accessibility_review_scope_sha256", OTHER_DIGEST),
            ("row", "status", "passed"),
            (
                "row",
                "independent_owner_observations",
                {**DEFERRED_OBSERVATIONS, "voiceover": "passed"},
            ),
            ("host", "reduced_motion_session_count", 1),
        ):
            bad = copy.deepcopy(result)
            target = {
                "inputs": bad["inputs"],
                "row": bad["rows"]["accessibility"],
                "host": bad["host"]["safari"],
            }[group]
            target[key] = value
            with self.subTest(group=group, key=key), self.assertRaises(WebShellAcceptanceError):
                validate_web_shell_acceptance_result_bytes(canonical_json_bytes(bad))
            wrong = copy.deepcopy(details)
            public_target = (
                wrong
                if group == "inputs"
                else (wrong["rows"]["accessibility"] if group == "row" else wrong["host"]["safari"])
            )
            public_target[key] = value
            with self.assertRaises(CompatibilityLockError):
                validate_schema_value(wrong, schema=schema, root=audit, path="$", depth=0)

    def test_first_stable_diagnostics_require_disjoint_real_sessions_and_one_scope(self) -> None:
        observed = {
            "direct_completed_conversations": 9,
            "direct_final_answers_checked": 9,
            "ordinary_motion_observed": True,
            "independent_review_scope_sha256": SCOPE_DIGEST,
            "orphan_child_count": 0,
            "orphan_listener_count": 0,
            "provider_scenario_count": 9,
        }
        records = {}
        for i, row in enumerate(ROW_IDS):
            facts = observed if row == "accessibility" else {"measured": True}
            if row in ("spatial_semantics", "compatibility_closeout"):
                facts = {**facts, "independent_review_scope_sha256": SCOPE_DIGEST}
            sessions = (
                (webdriver_session(_indexed_digest(i + 2), reduced_motion=False),)
                if row in BROWSER_PHASE_IDS
                else ()
            )
            records[row] = phase_evidence(row, facts, webdriver_sessions=sessions)
        history = "history_and_attachments"
        with self.assertRaisesRegex(WebShellAcceptanceError, "first-stable"):
            browser_session_summary_from_records(records)
        chrome = _chrome_history_session()
        facts = _chrome_history_facts()
        records[history] = phase_evidence(history, facts, chrome_session=chrome)
        summary = browser_session_summary_from_records(records)
        self.assertEqual(summary["chrome"], chrome)
        self.assertEqual(summary["session_count"], len(BROWSER_PHASE_IDS) - 1)
        w3c = sorted(
            s["session_id_sha256"]
            for value in records.values()
            for s in value["webdriver_sessions"]
        )
        self.assertEqual(
            summary["webdriver_session_set_sha256"],
            "sha256:" + hashlib.sha256(canonical_json_bytes(w3c)).hexdigest(),
        )
        for wrong in ("webdriver", "signed_review"):
            with self.subTest(wrong=wrong), self.assertRaises(WebShellAcceptanceError):
                phase_evidence(
                    history,
                    facts,
                    chrome_session=chrome,
                    **{wrong + "_sessions": records["system"]["webdriver_sessions"]},
                )
        for key in chrome:
            with self.subTest(missing=key), self.assertRaises(WebShellAcceptanceError):
                phase_evidence(
                    history, facts, chrome_session={k: v for k, v in chrome.items() if k != key}
                )
        for key, value in (
            ("product", "Chromium"),
            ("browser_control_method", "safari"),
            ("execution_host", "presenter_host"),
            ("version", "158.0"),
            ("fresh_context", 1),
            ("reduced_motion", True),
            ("origin_storage_preflight_empty", False),
            ("origin_cache_storage_postcondition_empty", False),
            ("playwright_sha256", "invalid"),
            ("core_source_commit", "heads/main"),
            ("target_id_sha256", chrome["browser_context_id_sha256"]),
        ):
            with self.subTest(key=key), self.assertRaises(WebShellAcceptanceError):
                phase_evidence(history, facts, chrome_session={**chrome, key: value})
        for field, measured in facts.items():
            value = (not measured) if type(measured) is bool else measured + 1
            with self.subTest(fact=field), self.assertRaises(WebShellAcceptanceError):
                phase_evidence(history, {**facts, field: value}, chrome_session=chrome)
        for name in set(ROW_IDS) - {history}:
            with self.subTest(phase_id=name), self.assertRaises(WebShellAcceptanceError):
                phase_evidence(name, facts, chrome_session=chrome)
        duplicate = copy.deepcopy(records)
        duplicate["system"]["webdriver_sessions"][0]["session_id_sha256"] = chrome[
            "target_id_sha256"
        ]
        with self.assertRaises(WebShellAcceptanceError):
            browser_session_summary_from_records(duplicate)
        self._check_frozen_chrome_intake(records[history])
        self.assertEqual(summary["reduced_motion_session_count"], 0)
        for altered in (
            {**observed, "manual_review_passed": True},
            {**observed, "direct_completed_conversations": 8},
            {**observed, "ordinary_motion_observed": False},
            {**observed, "ordinary_motion_observed": 1},
            {**observed, "orphan_child_count": False},
            {**observed, "independent_review_scope_sha256": OTHER_DIGEST},
        ):
            with self.assertRaises(WebShellAcceptanceError):
                phase_evidence(
                    "accessibility",
                    altered,
                    webdriver_sessions=(
                        webdriver_session(_indexed_digest(16), reduced_motion=False),
                    ),
                )
        with self.assertRaises(WebShellAcceptanceError):
            phase_evidence(
                "accessibility",
                observed,
                webdriver_sessions=(webdriver_session(_indexed_digest(16), reduced_motion=True),),
            )
        for row in ("spatial_semantics", "compatibility_closeout"):
            mixed = copy.deepcopy(records)
            mixed[row]["observations"] = [
                part
                for part in mixed[row]["observations"]
                if "independent_review_scope" not in part["observation_id"]
            ]
            with self.assertRaises(WebShellAcceptanceError):
                browser_session_summary_from_records(mixed)

    def _check_frozen_chrome_intake(self, row):
        from tools.web_shell.acceptance import web_shell_acceptance as acceptance
        from tools.web_shell.acceptance.web_shell_acceptance import _selected_chrome_history
        from tools.web_shell.acceptance.web_shell_acceptance_contract import (
            browser_sessions_match_host,
        )

        raw = canonical_json_bytes(row)
        digest = "sha256:" + hashlib.sha256(raw).hexdigest()
        capture = SimpleNamespace(contents=raw, sha256=digest)
        captures = {
            "chrome_history_row": capture,
            **{
                k: SimpleNamespace(sha256=DIGEST)
                for k in ("compatibility_lock", "core_wheel", "shell_archive")
            },
        }
        spec = SimpleNamespace(expected_chrome_history_row_sha256=digest)
        pins = {"core": {"commit": "1" * 40}}
        self.assertEqual(canonical_json_bytes(_selected_chrome_history(spec, captures, pins)), raw)
        # Only the one previously executed phase is imported. The other callbacks still run.
        implementations = {phase_id: Mock(return_value={}) for phase_id in ROW_IDS}
        context = SimpleNamespace(
            spec=spec, captures=captures, source_pins=pins, diagnostics=Mock()
        )
        with (
            patch.object(acceptance, "PHASE_IMPLEMENTATIONS", tuple(implementations.items())),
            patch.object(acceptance, "_installed_core_context", return_value=nullcontext(context)),
            patch.object(acceptance, "qualification_outcome") as complete,
        ):
            acceptance._run_fixed_internal_phases(context)
        self.assertEqual(context.diagnostics.phase_started.call_count, len(ROW_IDS))
        self.assertEqual(context.diagnostics.phase_passed.call_count, len(ROW_IDS))
        context.diagnostics.phase_failed.assert_not_called()
        for phase_id, implementation in implementations.items():
            if phase_id == "history_and_attachments":
                implementation.assert_not_called()
            else:
                implementation.assert_called_once_with(context)
        self.assertEqual(
            complete.call_args.kwargs["evidence_by_phase"]["history_and_attachments"], row
        )
        for key, wrong in (("skipped", False), ("schema_version", True)):
            altered = canonical_json_bytes({**row, key: wrong})
            selected = "sha256:" + hashlib.sha256(altered).hexdigest()
            with self.subTest(key=key), self.assertRaises(WebShellAcceptanceError):
                _selected_chrome_history(
                    SimpleNamespace(expected_chrome_history_row_sha256=selected),
                    {
                        **captures,
                        "chrome_history_row": SimpleNamespace(contents=altered, sha256=selected),
                    },
                    pins,
                )
        self.assertTrue(
            browser_sessions_match_host(
                {"safari": {"session_count": 9}, "chrome": row["chrome_session"]},
                {"session_count": 9, "chrome": row["chrome_session"]},
            )
        )
        self.assertFalse(
            browser_sessions_match_host(
                {"safari": {"session_count": 10, "chrome": row["chrome_session"]}},
                {"session_count": 9, "chrome": row["chrome_session"]},
            )
        )
        with self.assertRaises(WebShellAcceptanceError):
            _selected_chrome_history(
                SimpleNamespace(expected_chrome_history_row_sha256=OTHER_DIGEST), captures, pins
            )
        for key in ("compatibility_lock", "core_wheel", "shell_archive"):
            with self.subTest(key=key), self.assertRaises(WebShellAcceptanceError):
                _selected_chrome_history(
                    spec, {**captures, key: SimpleNamespace(sha256=OTHER_DIGEST)}, pins
                )
        with self.assertRaises(WebShellAcceptanceError):
            _selected_chrome_history(spec, captures, {"core": {"commit": "3" * 40}})

    def test_functional_related_uses_the_same_native_controls_as_the_full_review(self) -> None:
        driver = Mock()
        browser = SimpleNamespace(driver=driver, reduced_motion=False)
        native = WebDriverElement("native-related-row", 1)
        for ordinary in (True, False):
            with self.subTest(first_stable_ordinary=ordinary):
                probe = SpatialSemanticsProbe(browser, first_stable_ordinary=ordinary)
                driver.reset_mock()
                with patch.object(probe, "_focus_by_keyboard") as focus:
                    probe._activate(native)
                    if ordinary:
                        driver.click.assert_called_once_with(native)
                        driver.press_key.assert_not_called()
                        focus.assert_not_called()
                    else:
                        driver.click.assert_not_called()
                        focus.assert_called_once_with(native)
                        driver.press_key.assert_called_once_with(WebDriverKey.ENTER)
