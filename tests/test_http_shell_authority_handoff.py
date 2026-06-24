from __future__ import annotations

import unittest

from fastapi.testclient import TestClient

from branespace.kernel.domain.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.contracts.services import HttpServices
from branespace.surfaces.http.contracts.shell_authority_handoff import (
    ShellAuthorityHandoffProjection,
)
from tests.test_http_status import StaticStatusService


class StubShellAuthorityHandoffCommand:
    def __init__(self, projection: ShellAuthorityHandoffProjection) -> None:
        self.projection = projection
        self.received_codes: list[str] = []

    def redeem(self, *, handoff_code: str) -> ShellAuthorityHandoffProjection:
        self.received_codes.append(handoff_code)
        return self.projection


class HttpShellAuthorityHandoffTests(unittest.TestCase):
    def test_route_returns_bounded_success_projection(self) -> None:
        command = StubShellAuthorityHandoffCommand(
            ShellAuthorityHandoffProjection(
                result_state="redeemed",
                result_reason="shell authority handoff redeemed.",
                authorization_scheme="Bearer",
                authority_token="local-secret",
            )
        )
        client = TestClient(app_for_command(command))

        response = client.post(
            "/api/v1/shell/authority-handoff",
            json={"handoff_code": "handoff-secret"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "authorization_scheme": "Bearer",
                "authority_token": "local-secret",
            },
        )
        self.assertEqual(command.received_codes, ["handoff-secret"])
        self.assertNotIn("handoff-secret", response.text)

    def test_invalid_handoff_projection_maps_to_401_without_secret_echo(self) -> None:
        client = TestClient(
            app_for_command(
                StubShellAuthorityHandoffCommand(
                    ShellAuthorityHandoffProjection(
                        result_state="invalid",
                        result_reason=(
                            "rejected handoff_code=wrong-secret "
                            "authority_token=local-secret authority_scope=app_home:/secret"
                        ),
                    )
                )
            )
        )

        response = client.post(
            "/api/v1/shell/authority-handoff",
            json={"handoff_code": "wrong-secret"},
        )

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json(), {"detail": "Shell authority handoff was rejected."})
        self.assertNotIn("wrong-secret", response.text)
        self.assertNotIn("local-secret", response.text)
        self.assertNotIn("app_home:/secret", response.text)

    def test_expired_handoff_projection_maps_to_410_without_secret_echo(self) -> None:
        client = TestClient(
            app_for_command(
                StubShellAuthorityHandoffCommand(
                    ShellAuthorityHandoffProjection(
                        result_state="expired",
                        result_reason=(
                            "expired handoff_code=handoff-secret "
                            "authority_token=local-secret authority_scope=app_home:/secret"
                        ),
                    )
                )
            )
        )

        response = client.post(
            "/api/v1/shell/authority-handoff",
            json={"handoff_code": "handoff-secret"},
        )

        self.assertEqual(response.status_code, 410)
        self.assertEqual(response.json(), {"detail": "Shell authority handoff expired."})
        self.assertNotIn("handoff-secret", response.text)
        self.assertNotIn("local-secret", response.text)
        self.assertNotIn("app_home:/secret", response.text)

    def test_consumed_handoff_projection_maps_to_410_without_token_echo(self) -> None:
        client = TestClient(
            app_for_command(
                StubShellAuthorityHandoffCommand(
                    ShellAuthorityHandoffProjection(
                        result_state="consumed",
                        result_reason=(
                            "consumed handoff_code=handoff-secret "
                            "authority_token=local-secret authority_scope=app_home:/secret"
                        ),
                    )
                )
            )
        )

        response = client.post(
            "/api/v1/shell/authority-handoff",
            json={"handoff_code": "handoff-secret"},
        )

        self.assertEqual(response.status_code, 410)
        self.assertEqual(
            response.json(),
            {"detail": "Shell authority handoff was already consumed."},
        )
        self.assertNotIn("handoff-secret", response.text)
        self.assertNotIn("local-secret", response.text)
        self.assertNotIn("app_home:/secret", response.text)

    def test_authority_token_in_request_body_is_not_accepted(self) -> None:
        command = StubShellAuthorityHandoffCommand(
            ShellAuthorityHandoffProjection(
                result_state="redeemed",
                result_reason="shell authority handoff redeemed.",
                authorization_scheme="Bearer",
                authority_token="local-secret",
            )
        )
        client = TestClient(app_for_command(command))

        response = client.post(
            "/api/v1/shell/authority-handoff",
            json={
                "handoff_code": "handoff-secret",
                "authority_token": "local-secret",
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(command.received_codes, [])
        self.assertNotIn("local-secret", response.text)
        self.assertNotIn("handoff-secret", response.text)

    def test_malformed_or_invalid_request_shape_returns_bounded_400(self) -> None:
        command = StubShellAuthorityHandoffCommand(
            ShellAuthorityHandoffProjection(
                result_state="redeemed",
                result_reason="shell authority handoff redeemed.",
                authorization_scheme="Bearer",
                authority_token="local-secret",
            )
        )
        client = TestClient(app_for_command(command))

        malformed = client.post("/api/v1/shell/authority-handoff", content="not-json")
        invalid_shape = client.post(
            "/api/v1/shell/authority-handoff",
            json={"handoff_code": " handoff-secret "},
        )

        self.assertEqual(malformed.status_code, 400)
        self.assertEqual(invalid_shape.status_code, 400)
        self.assertEqual(command.received_codes, [])
        self.assertNotIn("not-json", malformed.text)
        self.assertNotIn("handoff-secret", invalid_shape.text)

    def test_missing_handoff_service_returns_503(self) -> None:
        status = KernelStatus(
            checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
        )
        app = create_asgi_app(services=HttpServices(status_service=StaticStatusService(status)))

        response = TestClient(app).post(
            "/api/v1/shell/authority-handoff",
            json={"handoff_code": "handoff-secret"},
        )

        self.assertEqual(response.status_code, 503)
        self.assertNotIn("handoff-secret", response.text)


def app_for_command(command: object):
    status = KernelStatus(
        checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
    )
    return create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(status),
            shell_authority_handoff_command=command,
        )
    )


if __name__ == "__main__":
    unittest.main()
