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
    generate_local_http_command_authority_token,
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


if __name__ == "__main__":
    unittest.main()
