from __future__ import annotations

import hmac
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.server.application.main import create_server_app
from branespace.app.services.governance.local_access.http_command_authority import (
    LocalHttpCommandAuthorityVerifier,
    bearer_token_from_authorization_header,
    generate_local_http_command_authority_token,
)
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityValidationError,
)
from tests.support.architecture.http_routes import registered_http_mutating_route_path_methods
from tests.support.architecture.paths import HTTP_SURFACE_ROOT, http_route_source_paths


def _http_route_entries(app: object) -> list[tuple[str, set[str]]]:
    entries: list[tuple[str, set[str]]] = []
    routes = getattr(app, "routes", ())
    for route in routes:
        route_path = getattr(route, "path", None)
        route_methods = getattr(route, "methods", None)
        if isinstance(route_path, str) and route_methods is not None:
            entries.append((route_path, set(route_methods)))
            continue
        included_router = getattr(route, "original_router", None)
        for included_route in getattr(included_router, "routes", ()):
            included_path = getattr(included_route, "path", None)
            included_methods = getattr(included_route, "methods", None)
            if isinstance(included_path, str) and included_methods is not None:
                entries.append((included_path, set(included_methods)))
    return entries


def _declared_local_mutations() -> set[tuple[str, str]]:
    # The architecture suite independently allowlists every declaration. Compare
    # the composed local server against them, including its nested onboarding router.
    mutations = set()
    for source in http_route_source_paths():
        relative = source.relative_to(HTTP_SURFACE_ROOT)
        if relative.is_relative_to("features/governance/managed_access") or relative.is_relative_to(
            "features/governance/storage_setup"
        ):
            # These have separate server entry points.
            continue
        for path, method in registered_http_mutating_route_path_methods(source):
            if relative == Path("features/onboarding/runtime_setup_routes.py"):
                path = f"/api/v1/onboarding{path}"
            mutations.add((path, method.upper()))
    return mutations


class LocalHttpCommandAuthorityTests(unittest.TestCase):
    def test_bearer_token_parser_accepts_only_authorization_header(self) -> None:
        self.assertEqual(
            bearer_token_from_authorization_header("Bearer local-secret"),
            "local-secret",
        )
        invalid_headers = (
            None,
            "",
            " ",
            "Basic local-secret",
            "Bearer",
            "Bearer ",
            "Bearer  padded",
            "Bearer padded ",
            "Bearer two words",
            "bearer local-secret",
            "Bearer\tlocal-secret",
        )
        for header in invalid_headers:
            with (
                self.subTest(header=header),
                self.assertRaises(
                    LocalHttpCommandAuthorityValidationError,
                ),
            ):
                bearer_token_from_authorization_header(header)

    def test_verifier_allows_only_matching_bearer_token_without_exposing_secret(
        self,
    ) -> None:
        verifier = LocalHttpCommandAuthorityVerifier(
            expected_token="local-secret",
            authority_scope="app_home:/tmp/branespace",
        )

        allowed = verifier.verify(authorization_header="Bearer local-secret")
        denied = verifier.verify(authorization_header="Bearer wrong-secret")

        self.assertTrue(allowed.allowed)
        self.assertEqual(allowed.reason, "local HTTP command authority accepted.")
        self.assertEqual(allowed.authority_scope, "app_home:/tmp/branespace")
        self.assertFalse(denied.allowed)
        self.assertEqual(denied.reason, "local HTTP command authority rejected.")
        self.assertIsNone(denied.authority_scope)
        self.assertNotIn("local-secret", repr(verifier))
        self.assertNotIn("wrong-secret", repr(denied))

    def test_verifier_rejects_non_ascii_bearer_without_exposing_input(self) -> None:
        verifier = LocalHttpCommandAuthorityVerifier(
            expected_token="local-secret",
            authority_scope="app_home:/tmp/branespace",
        )

        denied = verifier.verify(authorization_header="Bearer private-żądanie")

        self.assertFalse(denied.allowed)
        self.assertEqual(denied.reason, "local HTTP command authority rejected.")
        self.assertIsNone(denied.authority_scope)
        self.assertNotIn("private-żądanie", repr(denied))
        self.assertNotIn("local-secret", repr(verifier))

    def test_verifier_detects_authority_idempotency_collisions_without_disclosure(
        self,
    ) -> None:
        verifier = LocalHttpCommandAuthorityVerifier(
            expected_token="local-secret",
            authority_scope="app_home:/tmp/branespace",
        )

        with patch(
            "branespace.app.services.governance.local_access.http_command_authority.service.hmac.compare_digest",
            wraps=hmac.compare_digest,
        ) as compare_digest:
            raw_collision = verifier.idempotency_key_collides_with_authority(
                idempotency_key="local-secret",
            )
            header_collision = verifier.idempotency_key_collides_with_authority(
                idempotency_key="Bearer local-secret",
            )
            distinct = verifier.idempotency_key_collides_with_authority(
                idempotency_key="independent-attempt",
            )

        self.assertTrue(raw_collision)
        self.assertTrue(header_collision)
        self.assertFalse(distinct)
        self.assertEqual(compare_digest.call_count, 6)
        self.assertNotIn("local-secret", repr(verifier))

    def test_non_ascii_idempotency_key_does_not_collide_with_authority(self) -> None:
        verifier = LocalHttpCommandAuthorityVerifier(
            expected_token="local-secret",
            authority_scope="app_home:/tmp/branespace",
        )

        with patch(
            "branespace.app.services.governance.local_access.http_command_authority.service.hmac.compare_digest",
            wraps=hmac.compare_digest,
        ) as compare_digest:
            collision = verifier.idempotency_key_collides_with_authority(
                idempotency_key="żądanie-1",
            )

        self.assertFalse(collision)
        self.assertEqual(compare_digest.call_count, 2)
        self.assertTrue(
            all(
                isinstance(value, bytes)
                for call in compare_digest.call_args_list
                for value in call.args
            )
        )
        self.assertNotIn("żądanie-1", repr(verifier))
        self.assertNotIn("local-secret", repr(verifier))

    def test_sequential_route_handles_non_ascii_authority_inputs_without_disclosure(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            initialize_selected_core(app_home)
            with patch(
                "branespace.app.server.application.main._generate_http_command_authority_secret",
                return_value="local-secret",
            ):
                app = create_server_app(app_home=app_home)

            with TestClient(app) as client:
                non_ascii_authorization = "Bearer private-żądanie"
                non_ascii_idempotency_key = "żądanie-1"
                denied = client.post(
                    "/api/v1/agent-runs/sequential",
                    headers=[
                        (
                            b"Authorization",
                            non_ascii_authorization.encode("utf-8"),
                        )
                    ],
                    content=b"PRIVATE_NOT_JSON",
                )
                distinct = client.post(
                    "/api/v1/agent-runs/sequential",
                    headers=[
                        (b"Authorization", b"Bearer local-secret"),
                        (b"Idempotency-Key", non_ascii_idempotency_key.encode("utf-8")),
                    ],
                    content=b"PRIVATE_NOT_JSON",
                )

        self.assertEqual(denied.status_code, 401, denied.text)
        self.assertEqual(denied.headers["cache-control"], "no-store")
        self.assertEqual(
            denied.json(),
            {"detail": "local HTTP command authority rejected."},
        )
        self.assertEqual(distinct.status_code, 400, distinct.text)
        self.assertEqual(distinct.headers["cache-control"], "no-store")
        self.assertEqual(distinct.json(), {"detail": "Malformed JSON request body."})
        for response in (denied, distinct):
            self.assertNotIn("PRIVATE_NOT_JSON", response.text)
            self.assertNotIn("private-żądanie", response.text)
            self.assertNotIn("local-secret", response.text)

    def test_generated_authority_token_is_non_empty_and_unpadded(self) -> None:
        token = generate_local_http_command_authority_token()

        self.assertIsInstance(token, str)
        self.assertEqual(token, token.strip())
        self.assertGreaterEqual(len(token), 32)

    def test_server_composes_authority_verifier_with_explicit_mutating_routes(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            initialize_selected_core(app_home)
            with patch(
                "branespace.app.server.application.main._generate_http_command_authority_secret",
                return_value="local-secret",
            ):
                app = create_server_app(app_home=app_home)

            with TestClient(app) as client:
                verifier = app.state.services.local_http_command_authority_verifier
                decision = verifier.verify(authorization_header="Bearer local-secret")
                status_response = client.get("/api/v1/status")

        self.assertTrue(decision.allowed)
        self.assertEqual(decision.authority_scope, f"app_home:{app_home}")
        self.assertEqual(status_response.status_code, 200)
        self.assertNotIn("local-secret", status_response.text)
        route_entries = _http_route_entries(app)
        invocation_path = "/api/v1/capability-invocations"
        invocation_entries = [
            (path, methods) for path, methods in route_entries if path == invocation_path
        ]
        self.assertEqual(len(invocation_entries), 1)
        self.assertEqual(invocation_entries[0][1], {"POST"})
        handoff_path = "/api/v1/shell/authority-handoff"
        handoff_entries = [
            (path, methods) for path, methods in route_entries if path == handoff_path
        ]
        self.assertEqual(len(handoff_entries), 1)
        self.assertEqual(handoff_entries[0][1], {"POST"})

        mutating_methods = {"POST", "PUT", "PATCH", "DELETE"}
        expected_mutating_routes = {
            "/api/v1/agent-runs": {"POST"},
            "/api/v1/agent-runs/memory-aware": {"POST"},
            "/api/v1/agent-runs/sequential": {"POST"},
            "/api/v1/agent-runs/sequential/challenges": {"POST"},
            "/api/v1/agent-runs/sequential/challenges/{challenge_id}/approval-decisions": {"POST"},
            (
                "/api/v1/agent-runs/sequential/challenges/{challenge_id}/"
                "computer-operation-approvals/{approval_id}/decisions"
            ): {"POST"},
            "/api/v1/agent-runs/sequential/{job_id}/cancellations": {"POST"},
            "/api/v1/capability-invocations": {"POST"},
            "/api/v1/connection-defaults/global": {"PUT"},
            "/api/v1/connections": {"POST"},
            "/api/v1/connections/default-credential": {"PUT"},
            "/api/v1/connections/onboard": {"POST"},
            "/api/v1/connections/{connection_id}": {"DELETE", "PUT"},
            "/api/v1/connections/{connection_id}/disable": {"POST"},
            "/api/v1/computer-execution-challenges": {"POST"},
            "/api/v1/computer-executions": {"POST"},
            "/api/v1/memory-revectorizations": {"POST"},
            "/api/v1/memory-revectorizations/{job_id}/cancel": {"POST"},
            "/api/v1/plugin-settings/{plugin_id}": {"PUT"},
            "/api/v1/permission-recovery/system-gate": {"POST"},
            "/api/v1/secrets/delete": {"POST"},
            "/api/v1/secrets/store": {"POST"},
            "/api/v1/secrets/update": {"POST"},
            handoff_path: {"POST"},
            "/api/v1/shell/presenter-sessions": {"POST"},
        }
        observed_mutating_routes: dict[str, set[str]] = {}
        for path, methods in route_entries:
            path_mutating_methods = methods & mutating_methods
            if path_mutating_methods:
                observed_mutating_routes.setdefault(path, set()).update(path_mutating_methods)
        for path, methods in expected_mutating_routes.items():
            with self.subTest(path=path):
                self.assertEqual(observed_mutating_routes.get(path), methods)
        self.assertEqual(
            {
                (path, method)
                for path, methods in observed_mutating_routes.items()
                for method in methods
            },
            _declared_local_mutations(),
        )


if __name__ == "__main__":
    unittest.main()
