"""First stable Safari review selection and machine-only public evidence."""

from __future__ import annotations

import copy
import hashlib
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tests.unit.release.web_shell_scenarios.test_web_shell_acceptance_contract import (
    DIGEST,
    OTHER_DIGEST,
    _indexed_digest,
    _result_fixture,
    _webdriver_session,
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
        details = web_shell_details(result, raw=canonical_json_bytes(result))
        validate_schema_value(details, schema=schema, root=audit, path="$", depth=0)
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
                (_webdriver_session(_indexed_digest(i + 2), reduced_motion=False),)
                if row in BROWSER_PHASE_IDS
                else ()
            )
            records[row] = phase_evidence(row, facts, webdriver_sessions=sessions)
        summary = browser_session_summary_from_records(records)
        self.assertEqual(summary["session_count"], len(BROWSER_PHASE_IDS))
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
                        _webdriver_session(_indexed_digest(16), reduced_motion=False),
                    ),
                )
        with self.assertRaises(WebShellAcceptanceError):
            phase_evidence(
                "accessibility",
                observed,
                webdriver_sessions=(_webdriver_session(_indexed_digest(16), reduced_motion=True),),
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
