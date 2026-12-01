from __future__ import annotations

import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from tools.web_shell.acceptance.accessibility_fixture import (
    ACCESSIBILITY_FIXTURE_SCENARIOS,
)
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.accessibility.web_shell_accessibility_probe import FixedAccessibilityProbe
from tools.web_shell.spatial_probe.spatial_semantics_inventory import (
    SpatialTargetInventory,
)
from tools.web_shell_acceptance_phases import accessibility as accessibility_phase
from tools.web_shell_browser_support.web_shell_browser import WebDriverElement, WebDriverKey

_DIGEST = "sha256:" + ("a" * 64)


def _inventory(count: int = 7) -> SpatialTargetInventory:
    return SpatialTargetInventory(
        tuple((f"brane-{index}", f"session-{index}", f"turn-{index}") for index in range(count))
    )


def _session(identifier: str, *, reduced_motion: bool) -> dict[str, object]:
    return {
        "session_id_sha256": identifier,
        "fresh_w3c_session": True,
        "origin_storage_preflight_empty": True,
        "origin_cache_storage_preflight_empty": True,
        "origin_storage_postcondition_empty": True,
        "origin_cache_storage_postcondition_empty": True,
        "reduced_motion": reduced_motion,
    }


class AccessibilityMenuProbeTests(unittest.TestCase):
    def test_arrow_keys_focus_the_exact_action_in_the_open_menu(self) -> None:
        driver = Mock()
        probe = FixedAccessibilityProbe(
            SimpleNamespace(driver=driver), motion_mode="ordinary_motion"
        )
        items = [WebDriverElement(str(index), 0) for index in range(3)]
        driver.find_css_all.return_value = items
        driver.element_text.side_effect = ("Notification Center", "Modules", "Settings")
        driver.active_element.side_effect = items
        driver.execute_script.return_value = True

        probe._focus_menu_item_by_keyboard(menu_name="System options", item_name="Settings")

        scope = ".system-menu__content[role='menu'][data-expanded][aria-label='System options']"
        driver.find_css_all.assert_called_once_with(f"{scope} [role='menuitem']")
        self.assertEqual(driver.execute_script.call_args.kwargs["arguments"], (scope,))
        self.assertEqual(driver.press_key.call_args_list, [call(WebDriverKey.ARROW_DOWN)] * 2)
        driver.click.assert_not_called()

    def test_missing_or_duplicate_submenu_action_cannot_select_another_item(self) -> None:
        for labels in (("Profiles", "Plugins"), ("All settings", "All settings")):
            with self.subTest(labels=labels):
                driver = Mock()
                probe = FixedAccessibilityProbe(
                    SimpleNamespace(driver=driver), motion_mode="ordinary_motion"
                )
                driver.execute_script.return_value = True
                driver.find_css_all.return_value = [WebDriverElement(str(i), 0) for i in range(2)]
                driver.element_text.side_effect = labels
                with self.assertRaisesRegex(WebShellAcceptanceError, "menu action is unavailable"):
                    probe._focus_menu_item_by_keyboard(
                        menu_name="Settings", item_name="All settings"
                    )

                driver.press_key.assert_not_called()
                driver.click.assert_not_called()


class AccessibilitySpatialProbeTests(unittest.TestCase):
    def test_run_captures_real_response_after_navigation_before_parity(self) -> None:
        events: list[str] = []
        driver = Mock()
        probe = FixedAccessibilityProbe(
            SimpleNamespace(driver=driver, reduced_motion=True),
            motion_mode="reduced_motion",
        )
        inventory = _inventory()
        observer = Mock()
        observer.install.side_effect = lambda: events.append("install")
        observer.configure.side_effect = lambda _mode: events.append("configure")

        def wait_projection(*, expected_state: str) -> SpatialTargetInventory:
            self.assertEqual(expected_state, "ready")
            events.append("response")
            return inventory

        observer.wait_projection.side_effect = wait_projection

        with (
            patch(
                "tools.web_shell.accessibility.web_shell_accessibility_probe.SpatialResponseObserver",
                return_value=observer,
            ),
            patch.object(probe, "_motion_preference", return_value=_DIGEST),
            patch.object(probe, "_primary_transcript", return_value=_DIGEST),
            patch.object(
                probe,
                "_target_navigation",
                side_effect=lambda: events.append("navigate") or _DIGEST,
            ),
            patch.object(
                probe,
                "_related_identity_order",
                side_effect=lambda value: (
                    events.append("parity") or (_DIGEST if value is inventory else "invalid")
                ),
            ),
            patch.object(probe, "_related_operability", return_value=_DIGEST),
            patch.object(probe, "_visible_focus", return_value=_DIGEST),
            patch.object(probe, "_live_status_region", return_value=_DIGEST),
            patch.object(probe, "_modal_focus", return_value=_DIGEST),
            patch.object(probe, "_spatial_entry_blocked", return_value=_DIGEST),
            patch.object(probe, "_reduced_linear_operation", return_value=_DIGEST),
        ):
            result = probe.run()

        self.assertEqual(events, ["install", "configure", "navigate", "response", "parity"])
        observer.configure.assert_called_once_with("capture")
        self.assertEqual(
            set(result),
            {
                "motion_preference_observed",
                "primary_transcript_operable",
                "related_target_identity_order",
                "related_targets_operable",
                "visible_focus",
                "live_status_region",
                "modal_focus_containment_restoration",
                "target_navigation",
                "spatial_entry_blocked",
                "acceleration_unavailable_linear_operation",
            },
        )

    def test_empty_post_navigation_projection_fails_before_claiming_parity(self) -> None:
        probe = FixedAccessibilityProbe(
            SimpleNamespace(driver=Mock(), reduced_motion=True),
            motion_mode="reduced_motion",
        )
        observer = Mock()
        observer.wait_projection.return_value = None
        with (
            patch(
                "tools.web_shell.accessibility.web_shell_accessibility_probe.SpatialResponseObserver",
                return_value=observer,
            ),
            patch.object(probe, "_motion_preference", return_value=_DIGEST),
            patch.object(probe, "_primary_transcript", return_value=_DIGEST),
            patch.object(probe, "_target_navigation", return_value=_DIGEST),
            patch.object(probe, "_related_identity_order") as parity,
            self.assertRaisesRegex(WebShellAcceptanceError, "projection was empty"),
        ):
            probe.run()
        parity.assert_not_called()

    def test_related_parity_uses_complete_response_and_allows_capped_decorations(self) -> None:
        inventory = _inventory()
        driver = Mock()
        driver.execute_script.return_value = {
            "related": [list(identity) for identity in inventory.identities],
            "reader": [list(inventory.identities[index]) for index in (0, 2, 5)],
        }
        probe = FixedAccessibilityProbe(
            SimpleNamespace(driver=driver, reduced_motion=True),
            motion_mode="reduced_motion",
        )
        with patch.object(probe, "_open_related_by_keyboard"):
            digest = probe._related_identity_order(inventory)

        self.assertRegex(digest, r"\Asha256:[0-9a-f]{64}\Z")
        self.assertNotIn("brane-0", digest)

    def test_related_parity_rejects_bounded_and_identity_order_false_passes(self) -> None:
        complete = _inventory()
        cases = {
            "fixture below decoration cap": (
                _inventory(6),
                [list(identity) for identity in _inventory(6).identities],
                [],
            ),
            "missing Related target": (
                complete,
                [list(identity) for identity in complete.identities[:-1]],
                [],
            ),
            "reordered Related target": (
                complete,
                [list(identity) for identity in reversed(complete.identities)],
                [],
            ),
            "reordered decoration": (
                complete,
                [list(identity) for identity in complete.identities],
                [list(complete.identities[index]) for index in (2, 0)],
            ),
        }
        for label, (inventory, related, reader) in cases.items():
            with self.subTest(label=label):
                driver = Mock()
                driver.execute_script.return_value = {
                    "related": related,
                    "reader": reader,
                }
                probe = FixedAccessibilityProbe(
                    SimpleNamespace(driver=driver, reduced_motion=True),
                    motion_mode="reduced_motion",
                )
                with (
                    patch.object(probe, "_open_related_by_keyboard"),
                    self.assertRaisesRegex(
                        WebShellAcceptanceError,
                        "complete validated inventory",
                    ),
                ):
                    probe._related_identity_order(inventory)


class AccessibilityPhaseCompositionTests(unittest.TestCase):
    def test_direct_row_prepares_the_same_complete_fixture_before_probe(self) -> None:
        review = SimpleNamespace(
            signature_sha256="sha256:" + ("b" * 64),
            signed_review_sessions=(
                {
                    **_session("sha256:" + ("c" * 64), reduced_motion=False),
                    "evidence_tier": "independent_signed_review",
                },
                {
                    **_session("sha256:" + ("d" * 64), reduced_motion=True),
                    "evidence_tier": "independent_signed_review",
                },
            ),
            probe_evidence_sha256=(
                "sha256:" + ("e" * 64),
                "sha256:" + ("f" * 64),
            ),
            reviewer_key_fingerprint="sha256:" + ("1" * 64),
        )
        context = SimpleNamespace(
            lock={},
            captures={
                "accessibility_review": SimpleNamespace(contents=b"review"),
                "accessibility_review_signature": SimpleNamespace(
                    contents=b"signature",
                    sha256=review.signature_sha256,
                ),
            },
        )
        peer = Mock(base_url="http://127.0.0.1:1")
        peer.observation.return_value = SimpleNamespace(
            completed_scenario_count=len(ACCESSIBILITY_FIXTURE_SCENARIOS)
        )
        workspace = Mock()
        workspace.prepare_ollama_agentic_profile.return_value = SimpleNamespace(
            model_id="locked-model",
            endpoint_kind="scripted_loopback",
        )
        workspace.require_quiescent.return_value = SimpleNamespace(
            orphan_child_count=0,
            orphan_listener_count=0,
        )
        workspace.launch.return_value = nullcontext(SimpleNamespace(launch=object()))
        browser = SimpleNamespace(reduced_motion=False)
        product_ui = Mock()
        direct_session = _session("sha256:" + ("a" * 64), reduced_motion=False)
        product_ui.finish_session.return_value = direct_session
        fixture_sessions = tuple(f"session-{index}" for index in range(9))

        with (
            patch.object(
                accessibility_phase,
                "accessibility_review_coordinates",
                return_value={"coordinate": _DIGEST},
            ),
            patch.object(
                accessibility_phase,
                "validate_signed_accessibility_owner_review_bytes",
                return_value=review,
            ),
            patch.object(
                accessibility_phase,
                "_locked_inference_coordinate",
                return_value=("locked-model", "1" * 64),
            ),
            patch.object(
                accessibility_phase,
                "scripted_ollama",
                return_value=nullcontext(peer),
            ),
            patch.object(
                accessibility_phase,
                "installed_web_shell_workspace",
                return_value=nullcontext(workspace),
            ),
            patch.object(
                accessibility_phase,
                "safari_phase",
                return_value=nullcontext(browser),
            ),
            patch.object(accessibility_phase, "ProductUi", return_value=product_ui),
            patch.object(accessibility_phase, "AgenticUi", return_value=Mock()),
            patch.object(
                accessibility_phase,
                "prepare_accessibility_semantic_fixture",
                return_value=fixture_sessions,
            ) as prepare_fixture,
            patch.object(
                accessibility_phase,
                "run_fixed_accessibility_probe",
                return_value={"complete_related_parity": _DIGEST},
            ) as run_probe,
        ):
            result = accessibility_phase.run(context)

        prepare_fixture.assert_called_once()
        self.assertEqual(prepare_fixture.call_args.kwargs, {"model_id": "locked-model"})
        run_probe.assert_called_once_with(browser, motion_mode="ordinary_motion")
        self.assertEqual(result["webdriver_sessions"], [direct_session])
        self.assertEqual(result["signed_review_sessions"], list(review.signed_review_sessions))

    def test_shared_fixture_reserves_two_focuses_after_more_than_six_seeds(self) -> None:
        self.assertGreater(len(ACCESSIBILITY_FIXTURE_SCENARIOS) - 2, 6)


if __name__ == "__main__":
    unittest.main()
