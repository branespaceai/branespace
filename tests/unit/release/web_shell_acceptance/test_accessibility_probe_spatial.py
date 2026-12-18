from __future__ import annotations

import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from tests.unit.release.web_shell_acceptance.accessibility_phase_fixtures import (
    ordinary_safari_session,
    review_context,
    webdriver_session,
)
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


def _menu_probe(labels):
    driver = Mock()
    probe = FixedAccessibilityProbe(SimpleNamespace(driver=driver), motion_mode="ordinary_motion")
    driver.execute_script.return_value = True
    driver.find_css_all.return_value = [WebDriverElement(str(i), 0) for i in range(len(labels))]
    driver.element_text.side_effect = labels
    return probe


class AccessibilityMenuProbeTests(unittest.TestCase):
    def test_arrow_keys_focus_the_exact_action_in_the_open_menu(self) -> None:
        probe = _menu_probe(("Notification Center", "Modules", "Settings"))
        driver = probe.driver
        driver.active_element.side_effect = driver.find_css_all.return_value

        probe._focus_menu_item_by_keyboard(menu_name="System options", item_name="Settings")

        scope = ".system-menu__content[role='menu'][data-expanded][aria-label='System options']"
        driver.find_css_all.assert_called_once_with(f"{scope} [role='menuitem']")
        self.assertEqual(driver.execute_script.call_args.kwargs["arguments"], (scope,))
        self.assertEqual(driver.press_key.call_args_list, [call(WebDriverKey.ARROW_DOWN)] * 2)
        driver.click.assert_not_called()

    def test_missing_or_duplicate_submenu_action_cannot_select_another_item(self) -> None:
        for labels in (("Profiles", "Plugins"), ("All settings", "All settings")):
            with self.subTest(labels=labels):
                probe = _menu_probe(labels)
                driver = probe.driver
                with self.assertRaisesRegex(WebShellAcceptanceError, "menu action is unavailable"):
                    probe._focus_menu_item_by_keyboard(
                        menu_name="Settings", item_name="All settings"
                    )

                driver.press_key.assert_not_called()
                driver.click.assert_not_called()


def _reduced_probe() -> FixedAccessibilityProbe:
    return FixedAccessibilityProbe(
        SimpleNamespace(driver=Mock(), reduced_motion=True), motion_mode="reduced_motion"
    )


@contextmanager
def _related_probe(inventory, related, reader):
    probe = _reduced_probe()
    probe.driver.execute_script.return_value = {
        "related": [list(identity) for identity in related],
        "reader": [list(inventory.identities[i]) for i in reader],
    }
    with patch.object(probe, "_open_related_by_keyboard"):
        yield probe


class AccessibilitySpatialProbeTests(unittest.TestCase):
    def test_run_captures_real_response_after_navigation_before_parity(self) -> None:
        events: list[str] = []
        probe = _reduced_probe()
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
        probe = _reduced_probe()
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
        with _related_probe(inventory, inventory.identities, (0, 2, 5)) as probe:
            digest = probe._related_identity_order(inventory)

        self.assertRegex(digest, r"\Asha256:[0-9a-f]{64}\Z")
        self.assertNotIn("brane-0", digest)

    def test_related_parity_rejects_bounded_and_identity_order_false_passes(self) -> None:
        complete = _inventory()
        capped = _inventory(6)
        cases = {
            "fixture below decoration cap": (capped, capped.identities, ()),
            "missing Related target": (complete, complete.identities[:-1], ()),
            "reordered Related target": (complete, reversed(complete.identities), ()),
            "reordered decoration": (complete, complete.identities, (2, 0)),
        }
        for label, (inventory, related, reader) in cases.items():
            with (
                self.subTest(label=label),
                _related_probe(inventory, related, reader) as probe,
                self.assertRaisesRegex(WebShellAcceptanceError, "complete validated inventory"),
            ):
                probe._related_identity_order(inventory)


class AccessibilityPhaseCompositionTests(unittest.TestCase):
    def test_direct_row_prepares_the_same_complete_fixture_before_probe(self) -> None:
        review = SimpleNamespace(
            signature_sha256="sha256:" + ("b" * 64),
            signed_review_sessions=(
                {
                    **webdriver_session("sha256:" + ("c" * 64), reduced_motion=False),
                    "evidence_tier": "independent_signed_review",
                },
                {
                    **webdriver_session("sha256:" + ("d" * 64), reduced_motion=True),
                    "evidence_tier": "independent_signed_review",
                },
            ),
            probe_evidence_sha256=(
                "sha256:" + ("e" * 64),
                "sha256:" + ("f" * 64),
            ),
            reviewer_key_fingerprint="sha256:" + ("1" * 64),
        )
        context = review_context(review.signature_sha256, lock={})
        direct_session = webdriver_session(_DIGEST, reduced_motion=False)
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
            ordinary_safari_session(
                direct_session, completed_scenarios=len(ACCESSIBILITY_FIXTURE_SCENARIOS)
            ) as safari,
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
        self.assertEqual(prepare_fixture.call_args.kwargs, {})
        run_probe.assert_called_once_with(safari.browser, motion_mode="ordinary_motion")
        self.assertEqual(result["webdriver_sessions"], [direct_session])
        self.assertEqual(result["signed_review_sessions"], list(review.signed_review_sessions))

    def test_shared_fixture_reserves_two_focuses_after_more_than_six_seeds(self) -> None:
        self.assertGreater(len(ACCESSIBILITY_FIXTURE_SCENARIOS) - 2, 6)


if __name__ == "__main__":
    unittest.main()
