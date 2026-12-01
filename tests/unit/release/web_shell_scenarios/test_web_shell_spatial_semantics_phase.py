from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.accessibility.web_shell_accessibility_review import (
    ValidatedAccessibilityReview,
)
from tools.web_shell.spatial_probe.conversation_permissions import _require_scope
from tools.web_shell.spatial_probe.spatial_semantics_inventory import (
    SpatialTargetInventory,
    identity_inventory,
    inventory_from_observer,
    is_ordered_identity_subset,
)
from tools.web_shell.spatial_probe.spatial_semantics_observer import (
    INSTALL_PROVIDER_LOSS_OBSERVER_SCRIPT,
    SpatialResponseObserver,
)
from tools.web_shell.spatial_probe.spatial_semantics_probe import (
    SPATIAL_BROWSER_SCRIPTS,
)
from tools.web_shell_acceptance_phases import spatial_semantics as phase

_DIGEST_A = "sha256:" + ("a" * 64)
_DIGEST_B = "sha256:" + ("b" * 64)
_DIGEST_C = "sha256:" + ("c" * 64)
_DIGEST_D = "sha256:" + ("d" * 64)
_DIGEST_E = "sha256:" + ("e" * 64)
_DIGEST_F = "sha256:" + ("f" * 64)
_REDUCED_CHECKS = (
    "motion_preference_observed",
    "primary_transcript_operable",
    "related_target_identity_order",
    "related_targets_operable",
    "spatial_entry_blocked",
    "acceleration_unavailable_linear_operation",
    "target_navigation",
)


def _identities(count: int = 7) -> tuple[tuple[str, str, str], ...]:
    return tuple((f"brane-{index}", f"session-{index}", f"turn-{index}") for index in range(count))


def _observer_snapshot(
    identities: tuple[tuple[str, str, str], ...] | None = None,
) -> dict[str, object]:
    retained = identities if identities is not None else _identities()
    return {
        "count": 1,
        "pending": False,
        "failure": None,
        "last": {
            "kind": "projection",
            "state": "ready",
            "providerId": "ai.branespace.relevance.local_vector.query",
            "providerPluginId": "ai.branespace.relevance.local_vector",
            "capabilityName": "relevance.query",
            "cacheNoStore": True,
            "nodeCount": len(retained) + 1,
            "edgeCount": len(retained),
            "identities": [list(identity) for identity in retained],
        },
    }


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


def _review() -> ValidatedAccessibilityReview:
    transcript = {
        name: {"outcome": "pass", "observation_sha256": _DIGEST_F} for name in _REDUCED_CHECKS
    }
    return ValidatedAccessibilityReview(
        value={
            "probe_runs": {
                "reduced_motion": {
                    "evidence_sha256": _DIGEST_D,
                    "transcript_sha256": _DIGEST_E,
                    "transcript": transcript,
                }
            }
        },
        signed_review_sessions=(
            _session(_DIGEST_A, reduced_motion=False),
            _session(_DIGEST_B, reduced_motion=True),
        ),
        probe_evidence_sha256=(_DIGEST_C, _DIGEST_D),
        signature_sha256=_DIGEST_C,
        reviewer_key_fingerprint=_DIGEST_A,
    )


class SpatialBrowserScriptTests(unittest.TestCase):
    def test_desktop_reader_checks_the_real_viewport_before_model_work(self) -> None:
        for widths, resize, accepted in (
            ([1440], False, True),
            ([1040], False, True),
            ([800, 1280], True, True),
            ([800, 1024], True, False),
            ([True], False, False),
        ):
            with self.subTest(widths=widths):
                driver = Mock()
                driver.execute_script.side_effect = widths
                if accepted:
                    phase._prepare_desktop_reader_window(driver)
                else:
                    with self.assertRaises(WebShellAcceptanceError):
                        phase._prepare_desktop_reader_window(driver)
                if resize:
                    driver.set_window_size.assert_called_once_with(width=1440, height=900)
                else:
                    driver.set_window_size.assert_not_called()
                self.assertEqual(driver.execute_script.call_count, len(widths))

    def test_every_embedded_script_parses_as_a_function_body(self) -> None:
        node = shutil.which("node")
        if node is None:
            self.skipTest("Node.js is unavailable")

        self.assertEqual(len(SPATIAL_BROWSER_SCRIPTS), 11)
        for index, script in enumerate(SPATIAL_BROWSER_SCRIPTS):
            checked = subprocess.run(
                [node, "--check"],
                input=f"function spatialAcceptanceProbe() {{\n{script}\n}}\n",
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(
                checked.returncode,
                0,
                msg=f"embedded Spatial script {index} failed: {checked.stderr}",
            )

    def test_provider_loss_observes_only_the_original_selected_responses(self) -> None:
        node = shutil.which("node")
        if node is None:
            self.skipTest("Node.js is unavailable")
        # Use the product observer verbatim. The original transport remains the only sender.
        checks = """
        const assert = require('node:assert/strict');
        const {readFileSync} = require('node:fs');
        const install = new Function(JSON.parse(readFileSync(0, 'utf8')));
        global.window = global;
        global.location = new URL('http://127.0.0.1:42/');
        const endpoint = location.origin + '/api/v1/spatial-semantic-neighborhoods/paged-query';
        const post = id => ({method:'POST', body:JSON.stringify({focus_session_id:id})});
        const response = new Response('body', {status:503});
        Object.defineProperty(response, 'url', {value:endpoint});
        let sends = 0;
        window.fetch = async () => { sends += 1; return response; };
        (async () => {
          assert.equal(install('initial'), true);
          assert.equal(install('initial'), false);
          await fetch(endpoint);
          await fetch(endpoint + '?unrelated=true', post('target'));
          await fetch('http://127.0.0.1:43' + new URL(endpoint).pathname, post('target'));
          await fetch(endpoint, post('initial'));
          assert.deepEqual(window.__branespaceSpatialLoss.statuses, []);
          assert.equal(await fetch(new Request(endpoint, post('target'))), response);
          assert.equal(await fetch(endpoint, post('target')), response);
          assert.equal(window.__branespaceSpatialLoss.focus, 'target');
          assert.deepEqual(window.__branespaceSpatialLoss.statuses, [503,503]);
          assert.equal(window.__branespaceSpatialLoss.invalid, false);
          assert.equal(await fetch(endpoint, post('target')), response);
          assert.equal(window.__branespaceSpatialLoss.invalid, true);
          assert.equal(await response.text(), 'body');
          assert.equal(sends, 7);
          for (const [url, redirected] of [[endpoint + '/elsewhere', false], [endpoint, true]]) {
            delete window.__branespaceSpatialLoss;
            const unrelated = new Response('other', {status:503});
            Object.defineProperties(unrelated, {url:{value:url}, redirected:{value:redirected}});
            window.fetch = async () => unrelated;
            assert.equal(install('initial'), true);
            assert.equal(await fetch(endpoint, post('target')), unrelated);
            assert.equal(window.__branespaceSpatialLoss.invalid, true);
          }
        })().catch(error => { console.error(error); process.exitCode = 1; });
        """
        checked = subprocess.run(
            [node, "-e", checks],
            input=json.dumps(INSTALL_PROVIDER_LOSS_OBSERVER_SCRIPT),
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(checked.returncode, 0, checked.stderr)


class SpatialInventoryTests(unittest.TestCase):
    def test_observer_inventory_preserves_exact_order(self) -> None:
        expected = _identities(16)
        snapshot = _observer_snapshot(expected)
        snapshot["count"] = 4  # Three pending index refreshes preceded the accepted page.

        observed = inventory_from_observer(
            snapshot,
            expected_state="ready",
        )

        self.assertIsInstance(observed, SpatialTargetInventory)
        assert observed is not None
        self.assertEqual(observed.identities, expected)
        self.assertTrue(observed.sha256.startswith("sha256:"))
        self.assertNotIn("brane-0", repr(observed))

    def test_observer_inventory_rejects_contract_drift(self) -> None:
        mutations = (
            ("no request", lambda value: value.__setitem__("count", 0)),
            ("coerced count", lambda value: value.__setitem__("count", True)),
            ("surplus nodes", lambda value: value["last"].__setitem__("nodeCount", 49)),
            ("surplus edges", lambda value: value["last"].__setitem__("edgeCount", 25)),
            ("dropped edge", lambda value: value["last"].__setitem__("edgeCount", 0)),
            ("pending type", lambda value: value.__setitem__("pending", 0)),
            ("observer failure", lambda value: value.__setitem__("failure", "closed")),
            (
                "provider identity",
                lambda value: value["last"].__setitem__("providerId", "other"),
            ),
            (
                "plugin identity",
                lambda value: value["last"].__setitem__("providerPluginId", "other"),
            ),
            (
                "capability identity",
                lambda value: value["last"].__setitem__("capabilityName", "other"),
            ),
            (
                "cache policy",
                lambda value: value["last"].__setitem__("cacheNoStore", False),
            ),
            (
                "node count type",
                lambda value: value["last"].__setitem__("nodeCount", True),
            ),
            (
                "projection state",
                lambda value: value["last"].__setitem__("state", "empty"),
            ),
        )
        for label, mutate in mutations:
            with self.subTest(label=label):
                snapshot = _observer_snapshot()
                mutate(snapshot)
                with self.assertRaisesRegex(
                    WebShellAcceptanceError,
                    "validated provider response changed|empty response contained targets|cardinality changed",
                ):
                    inventory_from_observer(snapshot, expected_state="ready")

        driver = Mock()
        probe = SpatialResponseObserver(driver)
        with patch("tools.web_shell.spatial_probe.spatial_semantics_observer.time.sleep"):
            driver.execute_script.side_effect = (
                [],
                ["pending"],
                [503],
                [503, "pending"],
                [503, 503],
            )
            self.assertEqual(probe.require_provider_unavailable("target"), 2)
            for statuses in (None, [403], [200, 503], [None], [True], [503] * 3):
                with self.subTest(statuses=statuses), self.assertRaises(WebShellAcceptanceError):
                    driver.execute_script.side_effect = (statuses,)
                    probe.require_provider_unavailable("target")

        expected = {
            "Embedding provider": "ai.branespace.provider.ollama.embedding",
            "Embedding model": "selected-model",
            "Embedding data sharing": "This device",
        }
        observed = {"Module": "Core Conversations", **expected}
        _require_scope(observed, expected)
        for key in observed:
            with (
                self.subTest(changed_permission_field=key),
                self.assertRaises(WebShellAcceptanceError),
            ):
                _require_scope({**observed, key: "another selection"}, expected)

    def test_empty_observer_projection_is_the_only_empty_inventory(self) -> None:
        snapshot = _observer_snapshot(())
        last = snapshot["last"]
        assert isinstance(last, dict)
        last["state"] = "empty"

        self.assertIsNone(inventory_from_observer(snapshot, expected_state="empty"))
        last["identities"] = [["brane", "session", "turn"]]
        last["edgeCount"] = 1
        with self.assertRaisesRegex(WebShellAcceptanceError, "contained targets"):
            inventory_from_observer(snapshot, expected_state="empty")

    def test_identity_inventory_is_strict_and_duplicate_brane_ids_are_rejected(self) -> None:
        values = [["brane-a", "session-a", "turn-a"]]
        self.assertEqual(
            identity_inventory(values),
            (("brane-a", "session-a", "turn-a"),),
        )
        for invalid in (
            None,
            (("brane-a", "session-a", "turn-a"),),
            [["brane-a", "session-a"]],
            [["brane-a", "session-a", 1]],
        ):
            with (
                self.subTest(invalid=invalid),
                self.assertRaisesRegex(WebShellAcceptanceError, "inventory is invalid"),
            ):
                identity_inventory(invalid)

        with self.assertRaisesRegex(WebShellAcceptanceError, "inventory is invalid"):
            SpatialTargetInventory(
                (
                    ("brane-a", "session-a", "turn-a"),
                    ("brane-a", "session-b", "turn-b"),
                )
            )

    def test_reader_decorations_must_be_a_unique_ordered_subset(self) -> None:
        complete = _identities(4)

        self.assertTrue(is_ordered_identity_subset((complete[0], complete[2]), complete))
        self.assertTrue(is_ordered_identity_subset((), complete))
        self.assertFalse(is_ordered_identity_subset((complete[2], complete[0]), complete))
        self.assertFalse(is_ordered_identity_subset((complete[0], complete[0]), complete))
        self.assertFalse(
            is_ordered_identity_subset(
                (("unknown", "unknown-session", "unknown-turn"),),
                complete,
            )
        )


class SpatialStaleInventoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.inventory = SpatialTargetInventory(_identities())
        related = [list(identity) for identity in self.inventory.identities]
        self.degraded = {
            "rootPresent": True,
            "projectionState": "degraded",
            "fullSpatial": False,
            "related": related,
            "readerTargets": related,
            "visibleReaderTargetCount": len(related),
            "allNativeButtons": True,
            "allRelatedVisible": True,
            "allRelatedDisabled": True,
            "allRelatedNamed": True,
            "allRelatedSummariesBounded": True,
            "readerOperable": True,
            "composerOperable": True,
        }
        self.driver = Mock()
        self.probe = phase.SpatialSemanticsProbe(
            SimpleNamespace(driver=self.driver, reduced_motion=False),
        )

    def test_stale_identity_and_actions_come_from_the_snapshot_that_observed_the_state(
        self,
    ) -> None:
        # The next rendered frame can legitimately have already moved back to current.
        frames = iter(
            [
                {**self.degraded, "projectionState": "refreshing"},
                self.degraded,
                {**self.degraded, "projectionState": "current", "allRelatedDisabled": False},
            ]
        )

        def observe(script, **_):
            frame = next(frames)
            if script.startswith("return document.querySelector"):
                return frame["projectionState"]
            return frame

        self.driver.execute_script.side_effect = observe
        self.assertRegex(
            self.probe.require_stale_inventory(self.inventory, state="degraded"),
            r"^sha256:[0-9a-f]{64}$",
        )
        self.assertEqual(self.driver.execute_script.call_count, 2)
        self.assertEqual(next(frames)["projectionState"], "current")

    def test_wrong_eligible_snapshot_stops_before_a_later_valid_render(self) -> None:
        ids = self.degraded["related"]
        for change in (
            {"related": ids[:-1]},
            {"related": list(reversed(ids))},
            {"readerTargets": [ids[-1], ids[0]]},
            {"allRelatedDisabled": False},
            {"allRelatedVisible": False},
            {"visibleReaderTargetCount": len(ids) + 1},
            {"allNativeButtons": False},
            {"allRelatedNamed": False},
            {"readerOperable": False},
            {"composerOperable": False},
        ):
            with self.subTest(field=tuple(change)):
                self.driver.execute_script.reset_mock()
                self.driver.execute_script.side_effect = [
                    {**self.degraded, **change},
                    self.degraded,
                ]
                with self.assertRaises(WebShellAcceptanceError):
                    self.probe.require_stale_inventory(self.inventory, state="degraded")
                self.assertEqual(self.driver.execute_script.call_count, 1)


class SpatialSignedReviewBindingTests(unittest.TestCase):
    def test_binds_only_signed_reduced_review_digests(self) -> None:
        observations = phase._reduced_review_observations(_review())

        self.assertEqual(
            set(observations),
            {
                "signed_reduced_motion_probe_sha256",
                "signed_reduced_motion_session_sha256",
                "signed_reduced_motion_transcript_sha256",
                "signed_review_signature_sha256",
                "signed_reviewer_key_fingerprint",
                *(f"signed_reduced_{name}_sha256" for name in _REDUCED_CHECKS),
            },
        )
        self.assertTrue(all(value.startswith("sha256:") for value in observations.values()))
        self.assertNotIn("signed_review_sessions", observations)
        self.assertNotIn("transcript", observations)

    def test_rejects_missing_reduced_session_or_required_check(self) -> None:
        review = _review()
        missing_session = ValidatedAccessibilityReview(
            value=review.value,
            signed_review_sessions=(review.signed_review_sessions[0],),
            probe_evidence_sha256=review.probe_evidence_sha256,
            signature_sha256=review.signature_sha256,
            reviewer_key_fingerprint=review.reviewer_key_fingerprint,
        )
        with self.assertRaisesRegex(WebShellAcceptanceError, "review is incomplete"):
            phase._reduced_review_observations(missing_session)

        reduced = review.value["probe_runs"]["reduced_motion"]
        value = {
            "probe_runs": {
                "reduced_motion": {
                    **reduced,
                    "transcript": {
                        name: {"outcome": "pass", "observation_sha256": _DIGEST_F}
                        for name in _REDUCED_CHECKS[:-1]
                    },
                }
            }
        }
        missing_check = ValidatedAccessibilityReview(
            value=value,
            signed_review_sessions=review.signed_review_sessions,
            probe_evidence_sha256=review.probe_evidence_sha256,
            signature_sha256=review.signature_sha256,
            reviewer_key_fingerprint=review.reviewer_key_fingerprint,
        )
        with self.assertRaisesRegex(WebShellAcceptanceError, "review is incomplete"):
            phase._reduced_review_observations(missing_check)

    def test_rejects_probe_binding_drift_and_malformed_check_digest(self) -> None:
        review = _review()
        drifted = ValidatedAccessibilityReview(
            value=review.value,
            signed_review_sessions=review.signed_review_sessions,
            probe_evidence_sha256=(review.probe_evidence_sha256[0], _DIGEST_E),
            signature_sha256=review.signature_sha256,
            reviewer_key_fingerprint=review.reviewer_key_fingerprint,
        )
        with self.assertRaisesRegex(WebShellAcceptanceError, "binding changed"):
            phase._reduced_review_observations(drifted)

        reduced = review.value["probe_runs"]["reduced_motion"]
        transcript = dict(reduced["transcript"])
        transcript[_REDUCED_CHECKS[0]] = {
            "outcome": "pass",
            "observation_sha256": "sha256:" + ("0" * 64),
        }
        malformed = ValidatedAccessibilityReview(
            value={"probe_runs": {"reduced_motion": {**reduced, "transcript": transcript}}},
            signed_review_sessions=review.signed_review_sessions,
            probe_evidence_sha256=review.probe_evidence_sha256,
            signature_sha256=review.signature_sha256,
            reviewer_key_fingerprint=review.reviewer_key_fingerprint,
        )
        with self.assertRaisesRegex(WebShellAcceptanceError, "check changed"):
            phase._reduced_review_observations(malformed)


class SpatialPhaseCompositionTests(unittest.TestCase):
    def test_retirement_keeps_the_same_binding_until_strict_cleanup(self) -> None:
        ui = Mock()
        ui.driver = ui.browser.driver
        origin = "http://127.0.0.1:23456"
        launch = Mock(origin=origin)
        launch.plain_url.return_value = origin + "/missing.js"
        ui.driver.current_url.return_value = launch.plain_url.return_value
        ui.driver.execute_script.return_value = {
            "routeAdmitted": True,
            "hashEmpty": True,
            "resourceFragmentFree": True,
        }
        order = Mock()
        order.attach_mock(ui.browser.require_storage_postcondition, "binding")
        order.attach_mock(ui.driver.navigate, "retire")
        order.attach_mock(ui.finish_session, "cleanup")
        expected = ui.finish_session.return_value
        result = phase._finish_before_cold_launch(ui, SimpleNamespace(launch=launch))
        self.assertIs(result, expected)
        self.assertEqual(
            order.mock_calls,
            [
                call.binding(record_required=True),
                call.retire(origin + "/missing.js"),
                call.binding(record_required=True),
                call.cleanup(),
            ],
        )
        launch.plain_url.assert_called_once_with(path="/missing.js")

        for observations, final_url, error in (
            (
                [WebShellAcceptanceError("unrelated storage")],
                ui.driver.current_url.return_value,
                "unrelated storage",
            ),
            (["binding-one", "binding-two"], ui.driver.current_url.return_value, "binding changed"),
            (
                ["binding-one", WebShellAcceptanceError("unrelated storage")],
                ui.driver.current_url.return_value,
                "unrelated storage",
            ),
            (["binding-one"], "http://127.0.0.1:23457/missing.js", "retained trusted"),
        ):
            with self.subTest(error=error, observations=len(observations)):
                order.reset_mock()
                ui.browser.require_storage_postcondition.side_effect = observations
                ui.driver.current_url.return_value = final_url
                with self.assertRaisesRegex(WebShellAcceptanceError, error):
                    phase._finish_before_cold_launch(ui, SimpleNamespace(launch=launch))
                ui.finish_session.assert_not_called()
                if isinstance(observations[0], BaseException):
                    ui.driver.navigate.assert_not_called()

    def _run_fixture(
        self,
        *,
        reduced_motion: bool = False,
        exercise_failure: BaseException | None = None,
    ) -> tuple[object, dict[str, object]]:
        events: list[str] = []
        review = _review()
        coordinates = {"coordinate": _DIGEST_A}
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
        browser = SimpleNamespace(reduced_motion=reduced_motion)
        peer = Mock(base_url="http://127.0.0.1:1")
        peer.observation.return_value = SimpleNamespace(completed_scenario_count=8)
        workspace = Mock()
        workspace.prepare_ollama_agentic_profile.return_value = SimpleNamespace(
            model_id="locked-model",
            endpoint_kind="scripted_loopback",
        )
        cleanup = SimpleNamespace(orphan_child_count=0, orphan_listener_count=0)
        workspace.require_quiescent.side_effect = (cleanup, cleanup)
        origin = "http://127.0.0.1:23456"
        first_launch = Mock(origin=origin)
        first_launch.plain_url.return_value = origin + "/missing.js"
        products = (
            SimpleNamespace(launch=first_launch),
            SimpleNamespace(launch=Mock(origin=origin)),
        )
        workspace.launch.side_effect = (
            nullcontext(products[0]),
            nullcontext(products[1]),
        )
        direct_session = _session(_DIGEST_E, reduced_motion=False)
        product_uis = (Mock(), Mock())
        product_uis[0].driver = product_uis[0].browser.driver
        product_uis[0].driver.current_url.return_value = origin + "/missing.js"
        product_uis[0].driver.execute_script.return_value = {
            "routeAdmitted": True,
            "hashEmpty": True,
            "resourceFragmentFree": True,
        }
        product_uis[0].finish_session.return_value = direct_session
        product_uis[1].finish_session.return_value = direct_session
        provider_probe = Mock()
        provider_probe.provider_unavailable_after_restart.return_value = (_DIGEST_F, 2)
        second_ui = Mock()
        initially_selected = "11111111-2222-4333-8444-555555555555"
        restored_session = "22222222-2222-4333-8444-555555555555"
        second_ui.wait_session.side_effect = (initially_selected, restored_session)
        second_ui.transcript.return_value = SimpleNamespace(states=("completed",))

        def validate_review(*args: object, **kwargs: object) -> ValidatedAccessibilityReview:
            events.append("review")
            self.assertEqual(args, (b"review", b"signature"))
            self.assertEqual(kwargs, {"expected_coordinates": coordinates})
            return review

        def safari(_context: object) -> object:
            events.append("safari")
            return nullcontext(browser)

        exercise = Mock()
        if exercise_failure is None:
            exercise.return_value = (
                {"direct_spatial_sha256": _DIGEST_A},
                {initially_selected, restored_session},
            )
        else:
            exercise.side_effect = exercise_failure

        with (
            patch.object(
                phase,
                "accessibility_review_coordinates",
                return_value=coordinates,
            ) as coordinates_mock,
            patch.object(
                phase,
                "validate_signed_accessibility_owner_review_bytes",
                side_effect=validate_review,
            ) as review_mock,
            patch.object(
                phase,
                "_locked_inference_coordinate",
                return_value=("locked-model", "1" * 64),
            ),
            patch.object(phase, "scripted_ollama", return_value=nullcontext(peer)),
            patch.object(
                phase,
                "installed_web_shell_workspace",
                return_value=nullcontext(workspace),
            ),
            patch.object(phase, "safari_phase", side_effect=safari) as safari_mock,
            patch.object(phase, "ProductUi", side_effect=product_uis),
            patch.object(phase, "AgenticUi", return_value=second_ui),
            patch.object(phase, "SpatialSemanticsProbe", return_value=provider_probe),
            patch.object(phase, "_exercise_current_spatial_product", exercise),
            patch.object(phase, "_disable_spatial_provider"),
        ):
            try:
                result: object = phase.run(context)
            except BaseException as exc:
                result = exc

        return result, {
            "coordinates_mock": coordinates_mock,
            "direct_session": direct_session,
            "events": events,
            "peer": peer,
            "product_uis": product_uis,
            "review_mock": review_mock,
            "safari_mock": safari_mock,
            "second_ui": second_ui,
            "provider_probe": provider_probe,
            "workspace": workspace,
        }

    def test_composes_one_ordinary_direct_session_and_digest_only_reduced_binding(self) -> None:
        result, fixture = self._run_fixture()

        self.assertIsInstance(result, dict)
        assert isinstance(result, dict)
        self.assertEqual(result["phase_id"], "spatial_semantics")
        self.assertEqual(result["webdriver_sessions"], [fixture["direct_session"]])
        self.assertEqual(result["signed_review_sessions"], [])
        observation_ids = {
            item["observation_id"] for item in result["observations"] if isinstance(item, dict)
        }
        self.assertIn(
            "spatial_semantics.signed_reduced_motion_probe_sha256",
            observation_ids,
        )
        self.assertNotIn("spatial_semantics.signed_review_sessions", observation_ids)
        self.assertEqual(fixture["events"], ["review", "safari"])
        fixture["review_mock"].assert_called_once()
        fixture["safari_mock"].assert_called_once()
        fixture["workspace"].launch.assert_has_calls([call(), call()])
        self.assertEqual(fixture["workspace"].launch.call_count, 2)
        self.assertEqual(fixture["workspace"].require_quiescent.call_count, 2)
        self.assertEqual(fixture["peer"].enqueue.call_count, 8)
        fixture["provider_probe"].observe_provider_loss.assert_called_once_with(
            "11111111-2222-4333-8444-555555555555"
        )
        fixture["second_ui"].driver.click.assert_called_once_with(
            fixture["product_uis"][1].wait_element.return_value
        )
        fixture["provider_probe"].provider_unavailable_after_restart.assert_called_once_with(
            "22222222-2222-4333-8444-555555555555"
        )
        for product_ui in fixture["product_uis"]:
            product_ui.finish_session.assert_called_once_with()

    def test_rejects_reduced_direct_safari_before_any_installed_launch(self) -> None:
        result, fixture = self._run_fixture(reduced_motion=True)

        self.assertIsInstance(result, WebShellAcceptanceError)
        self.assertIn("genuine ordinary motion", str(result))
        fixture["workspace"].launch.assert_not_called()
        for product_ui in fixture["product_uis"]:
            product_ui.open.assert_not_called()
            product_ui.finish_session.assert_not_called()

    def test_finishes_first_browser_session_when_direct_exercise_fails(self) -> None:
        result, fixture = self._run_fixture(
            exercise_failure=WebShellAcceptanceError("probe failed")
        )

        self.assertIsInstance(result, WebShellAcceptanceError)
        self.assertEqual(str(result), "probe failed")
        fixture["product_uis"][0].finish_session.assert_called_once_with()
        fixture["product_uis"][1].finish_session.assert_not_called()
        self.assertEqual(fixture["workspace"].launch.call_count, 1)

    def test_review_failure_prevents_safari_and_workspace_entry(self) -> None:
        context = SimpleNamespace(
            lock={},
            captures={
                "accessibility_review": SimpleNamespace(contents=b"review"),
                "accessibility_review_signature": SimpleNamespace(
                    contents=b"signature",
                    sha256=_DIGEST_A,
                ),
            },
        )
        safari = Mock()
        workspace = Mock()
        with (
            patch.object(
                phase,
                "accessibility_review_coordinates",
                return_value={"coordinate": _DIGEST_A},
            ),
            patch.object(
                phase,
                "validate_signed_accessibility_owner_review_bytes",
                side_effect=WebShellAcceptanceError("invalid signed review"),
            ),
            patch.object(phase, "safari_phase", safari),
            patch.object(phase, "installed_web_shell_workspace", workspace),
            self.assertRaisesRegex(WebShellAcceptanceError, "invalid signed review"),
        ):
            phase.run(context)

        safari.assert_not_called()
        workspace.assert_not_called()


if __name__ == "__main__":
    unittest.main()
