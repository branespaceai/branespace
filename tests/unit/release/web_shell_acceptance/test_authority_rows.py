from __future__ import annotations

import base64
import json
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.runtime_harness import http
from tools.web_shell.runtime_harness.http import (
    HttpObservation,
    ResponseSecretCustody,
    SecretText,
)
from tools.web_shell.runtime_harness.runtime import TrustedLaunch
from tools.web_shell_acceptance_phases import (
    initial_authority,
    reattachment,
    static_server_and_proxy,
)

_DIGEST = "sha256:" + "a" * 64
_ORIGIN = "http://127.0.0.1:8766"


class InitialAuthorityRowTests(unittest.TestCase):
    def test_each_initial_launch_opens_a_new_document(self) -> None:
        browser = Mock()
        with (
            patch.object(
                initial_authority, "installed_web_shell", return_value=_FakeProductContext()
            ),
            patch.object(initial_authority, "require_authority_state"),
            patch.object(initial_authority, "require_scrubbed_url"),
            patch.object(initial_authority, "_require_bootstrap_order"),
        ):
            refused = initial_authority._browser_fragment_cases(Mock(), browser)

        paths = [urlsplit(call.args[0]).path for call in browser.driver.navigate.call_args_list]
        self.assertEqual(paths, ["/missing.js", "/developer"] * (refused + 2))
        browser.clear_origin_storage.assert_called_once_with()

    def test_row_builds_only_derived_closed_evidence(self) -> None:
        browser = _FakeBrowser()
        product = _FakeProduct()
        with (
            patch.object(initial_authority, "safari_phase", return_value=nullcontext(browser)),
            patch.object(
                initial_authority,
                "installed_web_shell",
                return_value=nullcontext(product),
            ),
            patch.object(initial_authority, "_browser_fragment_cases", return_value=4),
            patch.object(initial_authority, "_direct_redemption_cases", return_value=4),
            patch.object(initial_authority, "_wrong_generation_case"),
            patch.object(initial_authority, "_wait_for_expiry"),
            patch.object(initial_authority, "require_authority_state"),
            patch.object(initial_authority, "require_scrubbed_url"),
        ):
            evidence = initial_authority.run(SimpleNamespace())

        self.assertEqual(evidence["phase_id"], "initial_authority")
        observations = {item["observation_id"]: item["value"] for item in evidence["observations"]}
        self.assertEqual(observations["initial_authority.shutdown_count"], 5)
        self.assertEqual(observations["initial_authority.fragment_rejection_count"], 4)
        self.assertEqual(len(evidence["webdriver_sessions"]), 1)

    def test_origin_cleanup_runs_when_a_browser_assertion_fails(self) -> None:
        browser = _FakeBrowser()
        product = _FakeProduct()
        with (
            self.assertRaisesRegex(RuntimeError, "private failure"),
            initial_authority._visited_origin(browser, product),
        ):
            raise RuntimeError("private failure")
        self.assertEqual(browser.preflighted, [_ORIGIN])
        self.assertEqual(browser.cleared, 1)

    def test_bootstrap_order_rejects_reordered_or_replayed_requests(self) -> None:
        browser = _FakeBrowser()
        expected = [
            "handoff",
            "presenter",
            "registration-challenges",
            "registrations",
            "renewal-challenges",
            "renewals",
        ]
        browser.driver.execute_script.return_value = expected
        initial_authority._require_bootstrap_order(browser)
        for observed in (
            expected[:-1],
            ["presenter", "handoff", *expected[2:]],
            [*expected, "renewals"],
            [*expected, "unexpected"],
        ):
            browser.driver.execute_script.return_value = observed
            with (
                self.subTest(count=len(observed)),
                self.assertRaisesRegex(WebShellAcceptanceError, "order was invalid"),
            ):
                initial_authority._require_bootstrap_order(browser)

    def test_rejection_body_must_not_reflect_handoff_or_bearer(self) -> None:
        response = HttpObservation(
            status=401,
            headers=(("Cache-Control", "no-store"),),
            body=b'{"detail":"AAAAAAAAAAAAAAAA"}',
        )
        with self.assertRaisesRegex(WebShellAcceptanceError, "disclosed"):
            initial_authority._require_rejection(
                response,
                expected_status=401,
                sensitive=("AAAAAAAAAAAAAAAA",),
            )

    def test_replay_body_must_not_reflect_prior_response_secret(self) -> None:
        custody = ResponseSecretCustody.parse(
            ("presenter-response-secret",),
            label="test presenter response",
        )
        response = HttpObservation(
            status=401,
            headers=(("Cache-Control", "no-store"),),
            body=b'{"detail":"presenter-response-secret"}',
        )
        with self.assertRaisesRegex(WebShellAcceptanceError, "disclosed"):
            initial_authority._require_rejection(
                response,
                expected_status=401,
                sensitive=("unrelated-sensitive-value",),
                response_secrets=custody,
            )

    def test_expiry_wait_observes_without_reaping_the_retained_launcher(self) -> None:
        product = SimpleNamespace(require_running=Mock())
        with (
            patch.object(initial_authority.time, "monotonic", return_value=10.0),
            patch.object(initial_authority.time, "sleep") as sleep,
        ):
            initial_authority._wait_for_expiry(10.0, product)
        product.require_running.assert_called_once_with()
        sleep.assert_not_called()


class ReattachmentRowTests(unittest.TestCase):
    def test_row_separates_live_browser_and_source_unit_evidence(self) -> None:
        browser = _FakeBrowser()
        with (
            patch.object(
                reattachment,
                "require_webcrypto_unavailable_conformance",
                return_value=_DIGEST,
            ),
            patch.object(
                reattachment,
                "require_same_origin_generation_conformance",
                return_value="sha256:" + "b" * 64,
            ),
            patch.object(reattachment, "safari_phase", return_value=nullcontext(browser)),
            patch.object(reattachment, "_ordinary_reload_and_key_loss"),
            patch.object(reattachment, "_proof_negatives"),
            patch.object(reattachment, "_genuine_storage_unavailability"),
            patch.object(reattachment, "_same_home_restart"),
        ):
            evidence = reattachment.run(
                SimpleNamespace(
                    lock={}, captures={"integration_contract": SimpleNamespace(sha256=_DIGEST)}
                )
            )

        observations = {item["observation_id"]: item["value"] for item in evidence["observations"]}
        self.assertTrue(observations["reattachment.consumed_challenge_rejected"])
        self.assertTrue(observations["reattachment.binding_preserved_on_same_home_restart"])
        self.assertEqual(observations["reattachment.source_unit_negative_count"], 2)
        self.assertEqual(
            observations["reattachment.legacy_webcrypto_unavailable_unit_sha256"],
            _DIGEST,
        )
        self.assertNotIn("webcrypto_unavailable", evidence["webdriver_sessions"][0])

    def test_first_stable_runs_installed_denials_and_preserves_every_safari_case(self) -> None:
        browser = _FakeBrowser()
        context = SimpleNamespace(
            lock={
                "release": {"product": "branespace", "channel": "stable", "version": "0.1.0"},
                "operator_documents": {
                    "web_shell_integration": {
                        "bundle_path": "docs/release/0.1.0-web-shell-integration-v2.md",
                        "sha256": _DIGEST,
                    }
                },
            },
            captures={"integration_contract": SimpleNamespace(sha256=_DIGEST)},
        )
        receipt = {
            "installed_verifier_denial_http_status": 401,
            "installed_preconsumed_http_status": 409,
        }
        with (
            patch.object(
                reattachment, "require_webcrypto_unavailable_conformance", return_value=_DIGEST
            ),
            patch.object(
                reattachment,
                "require_same_origin_generation_conformance",
                return_value="sha256:" + "b" * 64,
            ),
            patch.object(
                reattachment, "require_installed_binding_denials", return_value=receipt
            ) as endpoint,
            patch.object(reattachment, "safari_phase", return_value=nullcontext(browser)),
            patch.object(reattachment, "_ordinary_reload_and_key_loss") as ordinary,
            patch.object(reattachment, "_proof_negatives") as origin,
            patch.object(reattachment, "_genuine_storage_unavailability") as storage,
            patch.object(reattachment, "_same_home_restart") as restart,
        ):
            result = reattachment.run(context)
            endpoint.assert_called_once_with(context)
            ordinary.assert_called_once_with(context, browser)
            origin.assert_called_once_with(context, browser, browser_proofs=False)
            storage.assert_called_once_with(context, browser)
            restart.assert_called_once_with(context, browser)
            observations = {
                item["observation_id"]: item["value"] for item in result["observations"]
            }
            self.assertEqual(observations["reattachment.installed_preconsumed_http_status"], 409)
            self.assertNotIn("reattachment.invalid_proof_rejected", observations)
            endpoint.side_effect = WebShellAcceptanceError("worker failed")
            with self.assertRaisesRegex(WebShellAcceptanceError, "worker failed"):
                reattachment.run(context)
            self.assertEqual(ordinary.call_count, 1)

    def test_first_stable_retains_the_original_wrong_origin_http_check(self) -> None:
        browser = _FakeBrowser()
        browser.require_storage_postcondition = Mock()
        with (
            patch.object(
                reattachment, "installed_web_shell", return_value=nullcontext(_FakeProduct())
            ),
            patch.object(reattachment, "_open_paired"),
            patch.object(reattachment, "request") as http_request,
            patch.object(reattachment, "_require_wrong_origin") as require_wrong_origin,
        ):
            reattachment._proof_negatives(SimpleNamespace(), browser, browser_proofs=False)
            require_wrong_origin.assert_called_once_with(http_request.return_value)
            browser.driver.execute_async_script.assert_not_called()
        self.assertEqual(browser.cleared, 1)

    def test_caller_asserted_webcrypto_unit_pass_cannot_replace_digest(self) -> None:
        with (
            patch.object(
                reattachment,
                "require_webcrypto_unavailable_conformance",
                return_value=True,
            ),
            patch.object(
                reattachment,
                "require_same_origin_generation_conformance",
                return_value=_DIGEST,
            ),
            self.assertRaisesRegex(WebShellAcceptanceError, "digest"),
        ):
            reattachment.run(SimpleNamespace())

    def test_two_source_unit_cases_require_distinct_digests(self) -> None:
        with (
            patch.object(
                reattachment,
                "require_webcrypto_unavailable_conformance",
                return_value=_DIGEST,
            ),
            patch.object(
                reattachment,
                "require_same_origin_generation_conformance",
                return_value=_DIGEST,
            ),
            self.assertRaisesRegex(WebShellAcceptanceError, "digest"),
        ):
            reattachment.run(SimpleNamespace())

    def test_renewal_refuses_a_replaced_or_unobserved_binding(self) -> None:
        browser = _FakeBrowser()
        browser.require_storage_postcondition = Mock(
            return_value=SimpleNamespace(binding_digest=_DIGEST)
        )
        launch = _FakeProduct().launch
        with (
            patch.object(reattachment, "require_authority_state"),
            patch.object(reattachment, "require_scrubbed_url"),
            patch.object(reattachment, "require_requests") as requests,
        ):
            reattachment._require_renewed(browser, launch, _DIGEST)
            for before in (None, "sha256:" + "b" * 64):
                with (
                    self.subTest(before=before is None),
                    self.assertRaisesRegex(WebShellAcceptanceError, "changed"),
                ):
                    reattachment._require_renewed(browser, launch, before)
            requests.assert_called_with(browser, ("renewal-challenges", "renewals"))

    def test_wrong_origin_rejection_requires_exact_credential_free_error(self) -> None:
        body = {
            "schema": "shell.browser_binding.error.v2",
            "version": 2,
            "code": "origin_mismatch",
            "message": "The trusted Shell origin is required.",
            "retryable": False,
        }
        headers = (("Cache-Control", "no-store"),)
        reattachment._require_wrong_origin(HttpObservation(403, headers, json.dumps(body).encode()))
        for extra in (
            {"message": "private-response-value"},
            {"authority_token": "fixture"},
            {"retryable": 0},
        ):
            with self.subTest(extra=next(iter(extra))), self.assertRaises(WebShellAcceptanceError):
                reattachment._require_wrong_origin(
                    HttpObservation(403, headers, json.dumps({**body, **extra}).encode())
                )

    def test_proof_refusal_is_required_before_emitting_the_row(self) -> None:
        browser = _FakeBrowser()
        browser.require_storage_postcondition = Mock()
        browser.driver.execute_async_script.return_value = {"passed": True}
        with (
            patch.object(
                reattachment, "installed_web_shell", return_value=nullcontext(_FakeProduct())
            ),
            patch.object(reattachment, "_open_paired"),
            patch.object(reattachment, "request"),
            patch.object(reattachment, "_require_wrong_origin"),
            self.assertRaisesRegex(WebShellAcceptanceError, "proof refusal failed"),
        ):
            reattachment._proof_negatives(SimpleNamespace(), browser)
        self.assertEqual(browser.cleared, 1)


class StaticServerAndProxyRowTests(unittest.TestCase):
    def test_created_session_requires_matching_canonical_utc_milliseconds(self) -> None:
        session_id = "00000000-0000-4000-8000-000000000001"
        session = {
            "session_id": session_id,
            "title": "New session",
            "turn_count": 0,
            "latest_turn_id": None,
            "latest_turn_state": None,
            "active_turn_id": None,
            "active_turn_state": None,
            "archived": False,
            "revision": 1,
        }

        def observe(created, updated):
            payload = {
                "session": session | {"created_at": created, "updated_at": updated},
                "duplicate": False,
            }
            response = HttpObservation(
                status=201,
                headers=(("Cache-Control", "no-store"),),
                body=json.dumps(payload).encode(),
            )
            with patch.object(http, "request", return_value=response):
                return http.create_agent_session(
                    SimpleNamespace(origin=_ORIGIN), SecretText.parse("A" * 43, label="test")
                )[0]

        timestamp = "2026-12-01T06:02:45.627Z"
        for valid in (timestamp, "2024-02-29T00:00:00.000Z"):
            with self.subTest(valid=valid):
                self.assertEqual(observe(valid, valid), session_id)
        for invalid in (
            None,
            1796104965,
            "2026-12-01T06:02:45Z",
            "2026-12-01T06:02:45.62Z",
            "2026-12-01T06:02:45.6270Z",
            "2026-12-01T06:02:45.627+00:00",
            "2026-02-30T06:02:45.627Z",
            "2026-12-1T06:02:45.627Z",
            "2026-12-01 06:02:45.627Z",
        ):
            with self.subTest(invalid=invalid):
                with self.assertRaisesRegex(WebShellAcceptanceError, "creation timestamp"):
                    observe(invalid, timestamp)
                with self.assertRaisesRegex(WebShellAcceptanceError, "update timestamp"):
                    observe(timestamp, invalid)
        with self.assertRaisesRegex(WebShellAcceptanceError, "agent session creation failed"):
            observe(timestamp, "2026-12-01T06:02:45.628Z")

    def test_row_closes_installed_product_before_emitting_evidence(self) -> None:
        product = _FakeProductContext()
        with (
            patch.object(static_server_and_proxy, "_artifact_asset", return_value="asset.js"),
            patch.object(
                static_server_and_proxy,
                "installed_web_shell",
                return_value=product,
            ),
            patch.object(static_server_and_proxy, "_require_static_semantics", return_value=3),
            patch.object(static_server_and_proxy, "_require_request_rejections", return_value=9),
            patch.object(
                static_server_and_proxy,
                "redeem_command_handoff",
                return_value=SecretText.parse("A" * 43, label="test"),
            ),
            patch.object(static_server_and_proxy, "_require_proxy_semantics", return_value=4),
        ):
            evidence = static_server_and_proxy.run(SimpleNamespace())
        self.assertTrue(product.closed)
        self.assertEqual(evidence["phase_id"], "static_server_and_proxy")
        self.assertEqual(evidence["webdriver_sessions"], [])

    def test_static_failure_still_closes_installed_product(self) -> None:
        product = _FakeProductContext()
        with (
            patch.object(static_server_and_proxy, "_artifact_asset", return_value="asset.js"),
            patch.object(
                static_server_and_proxy,
                "installed_web_shell",
                return_value=product,
            ),
            patch.object(
                static_server_and_proxy,
                "_require_static_semantics",
                side_effect=WebShellAcceptanceError("static failed"),
            ),
            self.assertRaisesRegex(WebShellAcceptanceError, "static failed"),
        ):
            static_server_and_proxy.run(SimpleNamespace())
        self.assertTrue(product.closed)

    def test_artifact_asset_uses_qualified_strict_workspace_custody(self) -> None:
        context = _artifact_context()
        identity = SimpleNamespace(manifest_bytes=b"manifest")
        context.artifact_workspace.validate_selected_artifact.return_value = identity
        manifest = {"assets": {"files": [{"path": "assets/app-ABCDEFGH.js"}]}}
        with (
            patch.object(
                static_server_and_proxy,
                "validate_manifest_bytes",
                return_value=manifest,
            ),
        ):
            self.assertEqual(
                static_server_and_proxy._artifact_asset(context),
                "assets/app-ABCDEFGH.js",
            )
        context.artifact_workspace.validate_selected_artifact.assert_called_once_with(
            b"captured-archive"
        )

    def test_artifact_asset_rejects_unknown_mime_despite_hashed_name(self) -> None:
        context = _artifact_context()
        identity = SimpleNamespace(manifest_bytes=b"manifest")
        context.artifact_workspace.validate_selected_artifact.return_value = identity
        manifest = {"assets": {"files": [{"path": "assets/app-ABCDEFGH.unknown"}]}}
        with (
            patch.object(
                static_server_and_proxy,
                "validate_manifest_bytes",
                return_value=manifest,
            ),
            self.assertRaisesRegex(WebShellAcceptanceError, "hashed asset"),
        ):
            static_server_and_proxy._artifact_asset(context)

    def test_artifact_asset_rejects_unqualified_workspace(self) -> None:
        context = SimpleNamespace(artifact_workspace=None)
        with self.assertRaisesRegex(WebShellAcceptanceError, "workspace"):
            static_server_and_proxy._artifact_asset(context)


class _FakeBrowser:
    def __init__(self) -> None:
        self.driver = Mock()
        self.preflighted: list[str] = []
        self.cleared = 0

    def preflight_origin(self, origin: str) -> None:
        self.preflighted.append(origin)

    def clear_origin_storage(self) -> None:
        self.cleared += 1

    def evidence(self) -> dict[str, object]:
        return {
            "session_id_sha256": _DIGEST,
            "fresh_w3c_session": True,
            "origin_storage_preflight_empty": True,
            "origin_cache_storage_preflight_empty": True,
            "origin_storage_postcondition_empty": True,
            "origin_cache_storage_postcondition_empty": True,
            "reduced_motion": False,
        }


class _FakeProduct:
    def __init__(self) -> None:
        self.launch = TrustedLaunch.parse(
            "".join(
                (
                    f"{_ORIGIN}/#branespace_handoff={_base64url_key(0)}",
                    f"&branespace_presenter_handoff={_base64url_key(1)}",
                )
            )
        )
        self.require_running = Mock()


class _FakeProductContext(_FakeProduct):
    def __init__(self) -> None:
        super().__init__()
        self.closed = False

    def __enter__(self) -> _FakeProductContext:
        return self

    def __exit__(self, *_ignored: object) -> bool:
        self.closed = True
        return False


def _base64url_key(fill: int) -> str:
    return base64.urlsafe_b64encode(bytes([fill]) * 32).rstrip(b"=").decode("ascii")


def _artifact_context() -> SimpleNamespace:
    return SimpleNamespace(
        artifact_workspace=Mock(),
        captures={
            "shell_archive": SimpleNamespace(contents=b"captured-archive"),
        },
    )


if __name__ == "__main__":
    unittest.main()
