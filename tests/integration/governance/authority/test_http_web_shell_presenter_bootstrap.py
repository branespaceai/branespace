from __future__ import annotations

import base64
import hmac
import json
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.server.application.main import (
    create_server_app,
    shell_authority_handoff_launch_url,
)
from branespace.app.services.governance.local_access.http_command_authority import (
    LocalHttpCommandAuthorityVerifier,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.status import (
    KernelStatus,
    StatusCheck,
    StatusState,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.governance.local_access.contracts import (
    WebShellPresenterSessionProjection,
)
from tests.support.http.fakes import StaticStatusService

SHELL_ORIGIN = "http://127.0.0.1:5173"
PRESENTER_HANDOFF_CODE = base64.urlsafe_b64encode(b"p" * 32).rstrip(b"=").decode("ascii")
PRESENTER_SESSION_KEY = base64.urlsafe_b64encode(b"k" * 32).rstrip(b"=").decode("ascii")
PRESENTER_BOOTSTRAP_BODY = {
    "schema_id": "agent.run.web_shell_presenter_bootstrap.v1",
    "schema_version": 1,
    "handoff_code": PRESENTER_HANDOFF_CODE,
}


class StubWebShellPresenterBootstrapCommand:
    def __init__(
        self,
        projection: WebShellPresenterSessionProjection | None,
        *,
        accepted_origin: str = SHELL_ORIGIN,
        failure: BaseException | None = None,
    ) -> None:
        self.projection = projection
        self.accepted_origin = accepted_origin
        self.failure = failure
        self.origin_checks: list[str] = []
        self.redemptions: list[dict[str, object]] = []

    def accepts_shell_origin(self, *, shell_origin: str) -> bool:
        self.origin_checks.append(shell_origin)
        return shell_origin == self.accepted_origin

    def redeem(
        self,
        *,
        authority_scope: str,
        shell_origin: str,
        bootstrap_payload: dict[str, object],
    ) -> WebShellPresenterSessionProjection | None:
        self.redemptions.append(
            {
                "authority_scope": authority_scope,
                "shell_origin": shell_origin,
                "bootstrap_payload": bootstrap_payload,
            }
        )
        if self.failure is not None:
            raise self.failure
        return self.projection


class HttpWebShellPresenterBootstrapTests(unittest.TestCase):
    def test_authenticated_exact_origin_bootstrap_returns_only_no_store_session(
        self,
    ) -> None:
        command = StubWebShellPresenterBootstrapCommand(_presenter_session_projection())
        client = TestClient(app_for_presenter_command(command))

        response = client.post(
            "/api/v1/shell/presenter-sessions",
            headers={"Authorization": "Bearer local-secret", "Origin": SHELL_ORIGIN},
            json=PRESENTER_BOOTSTRAP_BODY,
        )

        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            response.json(),
            {
                "schema_id": "agent.run.web_shell_presenter_session.v1",
                "schema_version": 1,
                "presenter_session_id": "20000000-0000-4000-8000-000000000002",
                "presenter_session_key": PRESENTER_SESSION_KEY,
                "shell_origin": SHELL_ORIGIN,
                "actor_id": "local.node.operator",
                "authority_scope": "app_home:/tmp/presenter",
                "issued_at": "2026-08-02T10:00:00Z",
                "expires_at": "2026-08-02T18:00:00Z",
            },
        )
        self.assertNotIn("authorization", response.text.lower())
        self.assertEqual(command.origin_checks, [SHELL_ORIGIN])
        self.assertEqual(
            command.redemptions,
            [
                {
                    "authority_scope": "app_home:/tmp/presenter",
                    "shell_origin": SHELL_ORIGIN,
                    "bootstrap_payload": PRESENTER_BOOTSTRAP_BODY,
                }
            ],
        )

    def test_malformed_session_projection_fails_after_single_redemption(self) -> None:
        valid = _presenter_session_projection()
        cases = (
            ("schema", replace(valid, schema_id="wrong.presenter.session")),
            ("version", replace(valid, schema_version=True)),
            ("session_id", replace(valid, presenter_session_id="not-a-uuid")),
            ("session_key", replace(valid, presenter_session_key="PRIVATE_SESSION_KEY")),
            ("origin", replace(valid, shell_origin="http://localhost:5173")),
            ("actor", replace(valid, actor_id="plugin.actor")),
            ("scope", replace(valid, authority_scope="app_home:/tmp/other")),
            ("issued", replace(valid, issued_at="2026-08-02T10:00:00.1Z")),
            ("ordering", replace(valid, expires_at="2026-08-02T09:00:00Z")),
            ("lifetime", replace(valid, expires_at="2026-08-02T17:59:59Z")),
        )

        command = StubWebShellPresenterBootstrapCommand(None)
        app = app_for_presenter_command(command)
        for label, malformed in cases:
            with self.subTest(label=label), closing(TestClient(app)) as client:
                command.projection = malformed
                command.redemptions.clear()
                command.origin_checks.clear()
                response = client.post(
                    "/api/v1/shell/presenter-sessions",
                    headers={
                        "Authorization": "Bearer local-secret",
                        "Origin": SHELL_ORIGIN,
                    },
                    json=PRESENTER_BOOTSTRAP_BODY,
                )

                self.assertEqual(response.status_code, 503, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertEqual(command.origin_checks, [SHELL_ORIGIN])
                self.assertEqual(len(command.redemptions), 1)
                self.assertNotIn(PRESENTER_HANDOFF_CODE, response.text)
                self.assertNotIn(PRESENTER_SESSION_KEY, response.text)
                self.assertNotIn("PRIVATE_SESSION_KEY", response.text)

    def test_authority_and_exact_origin_reject_before_redemption(self) -> None:
        command = StubWebShellPresenterBootstrapCommand(
            _presenter_session_projection(),
            failure=AssertionError("must not redeem"),
        )
        client = TestClient(app_for_presenter_command(command))

        missing_authority = client.post(
            "/api/v1/shell/presenter-sessions",
            headers={"Origin": SHELL_ORIGIN},
            content="PRIVATE_MALFORMED_BODY",
        )
        duplicate_authority = client.post(
            "/api/v1/shell/presenter-sessions",
            headers=[
                ("Authorization", "Bearer local-secret"),
                ("Authorization", "Bearer other"),
                ("Origin", SHELL_ORIGIN),
            ],
            json=PRESENTER_BOOTSTRAP_BODY,
        )
        missing_origin = client.post(
            "/api/v1/shell/presenter-sessions",
            headers={"Authorization": "Bearer local-secret"},
            content="PRIVATE_MALFORMED_BODY",
        )
        duplicate_origin = client.post(
            "/api/v1/shell/presenter-sessions",
            headers=[
                ("Authorization", "Bearer local-secret"),
                ("Origin", SHELL_ORIGIN),
                ("Origin", "http://localhost:5173"),
            ],
            json=PRESENTER_BOOTSTRAP_BODY,
        )
        wrong_origin = client.post(
            "/api/v1/shell/presenter-sessions",
            headers={
                "Authorization": "Bearer local-secret",
                "Origin": "http://localhost:5173",
            },
            content="PRIVATE_MALFORMED_BODY",
        )

        for response in (
            missing_authority,
            duplicate_authority,
            missing_origin,
            duplicate_origin,
            wrong_origin,
        ):
            self.assertEqual(response.status_code, 401, response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertNotIn("PRIVATE_MALFORMED_BODY", response.text)
            self.assertNotIn(PRESENTER_HANDOFF_CODE, response.text)
        self.assertEqual(command.origin_checks, ["http://localhost:5173"])
        self.assertEqual(command.redemptions, [])

    def test_bootstrap_body_is_manually_bounded_closed_and_canonical(self) -> None:
        command = StubWebShellPresenterBootstrapCommand(
            _presenter_session_projection(),
            failure=AssertionError("must not redeem"),
        )
        client = TestClient(app_for_presenter_command(command))
        headers = {"Authorization": "Bearer local-secret", "Origin": SHELL_ORIGIN}

        malformed = client.post(
            "/api/v1/shell/presenter-sessions",
            headers=headers,
            content="PRIVATE_MALFORMED_BODY",
        )
        duplicate_key = client.post(
            "/api/v1/shell/presenter-sessions",
            headers={**headers, "Content-Type": "application/json"},
            content=(
                '{"schema_id":"agent.run.web_shell_presenter_bootstrap.v1",'
                '"schema_version":1,"handoff_code":"'
                + PRESENTER_HANDOFF_CODE
                + '","handoff_code":"'
                + PRESENTER_HANDOFF_CODE
                + '"}'
            ),
        )
        extra = client.post(
            "/api/v1/shell/presenter-sessions",
            headers=headers,
            json={**PRESENTER_BOOTSTRAP_BODY, "approved": True},
        )
        wrong_schema = client.post(
            "/api/v1/shell/presenter-sessions",
            headers=headers,
            json={**PRESENTER_BOOTSTRAP_BODY, "schema_version": True},
        )
        malformed_code = client.post(
            "/api/v1/shell/presenter-sessions",
            headers=headers,
            json={**PRESENTER_BOOTSTRAP_BODY, "handoff_code": "p" * 43},
        )
        oversized = client.post(
            "/api/v1/shell/presenter-sessions",
            headers=headers,
            content=json.dumps({**PRESENTER_BOOTSTRAP_BODY, "padding": "x" * 16_384}),
        )

        self.assertEqual(malformed.status_code, 400)
        for response in (duplicate_key, extra, wrong_schema, malformed_code):
            self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(oversized.status_code, 413, oversized.text)
        for response in (
            malformed,
            duplicate_key,
            extra,
            wrong_schema,
            malformed_code,
            oversized,
        ):
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertNotIn("PRIVATE_MALFORMED_BODY", response.text)
            self.assertNotIn(PRESENTER_HANDOFF_CODE, response.text)
        self.assertEqual(command.redemptions, [])

    def test_stale_or_reused_handoff_is_a_bounded_non_oracular_rejection(self) -> None:
        command = StubWebShellPresenterBootstrapCommand(None)
        client = TestClient(app_for_presenter_command(command))

        response = client.post(
            "/api/v1/shell/presenter-sessions",
            headers={"Authorization": "Bearer local-secret", "Origin": SHELL_ORIGIN},
            json=PRESENTER_BOOTSTRAP_BODY,
        )

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            response.json(),
            {"detail": "Web Shell presenter bootstrap was rejected."},
        )
        self.assertNotIn(PRESENTER_HANDOFF_CODE, response.text)
        self.assertNotIn(PRESENTER_SESSION_KEY, response.text)
        self.assertEqual(len(command.redemptions), 1)

    def test_unconfigured_or_failed_bootstrap_is_no_store_and_non_disclosing(self) -> None:
        unconfigured = TestClient(app_for_presenter_command(None)).post(
            "/api/v1/shell/presenter-sessions",
            headers={"Authorization": "Bearer local-secret", "Origin": SHELL_ORIGIN},
            json=PRESENTER_BOOTSTRAP_BODY,
        )
        failed = TestClient(
            app_for_presenter_command(
                StubWebShellPresenterBootstrapCommand(
                    _presenter_session_projection(),
                    failure=RuntimeError(
                        f"handoff={PRESENTER_HANDOFF_CODE} key={PRESENTER_SESSION_KEY}"
                    ),
                )
            )
        ).post(
            "/api/v1/shell/presenter-sessions",
            headers={"Authorization": "Bearer local-secret", "Origin": SHELL_ORIGIN},
            json=PRESENTER_BOOTSTRAP_BODY,
        )

        for response in (unconfigured, failed):
            self.assertEqual(response.status_code, 503, response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertNotIn(PRESENTER_HANDOFF_CODE, response.text)
            self.assertNotIn(PRESENTER_SESSION_KEY, response.text)

    def test_presenter_session_has_no_list_recovery_or_refresh_route(self) -> None:
        client = TestClient(
            app_for_presenter_command(
                StubWebShellPresenterBootstrapCommand(_presenter_session_projection())
            )
        )

        listed = client.get(
            "/api/v1/shell/presenter-sessions",
            headers={"Authorization": "Bearer local-secret", "Origin": SHELL_ORIGIN},
        )
        recovered = client.get(
            "/api/v1/shell/presenter-sessions/20000000-0000-4000-8000-000000000002",
            headers={"Authorization": "Bearer local-secret", "Origin": SHELL_ORIGIN},
        )
        refreshed = client.post(
            "/api/v1/shell/presenter-sessions/20000000-0000-4000-8000-000000000002/refresh",
            headers={"Authorization": "Bearer local-secret", "Origin": SHELL_ORIGIN},
        )

        self.assertEqual(listed.status_code, 405)
        self.assertEqual(recovered.status_code, 404)
        self.assertEqual(refreshed.status_code, 404)
        for response in (listed, recovered, refreshed):
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertNotIn(PRESENTER_HANDOFF_CODE, response.text)
            self.assertNotIn(PRESENTER_SESSION_KEY, response.text)

    def test_trusted_launch_real_server_bootstrap_and_reload_reattachment(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            initialize_selected_core(app_home)
            with _patched_server_secrets():
                app = create_server_app(
                    app_home=app_home,
                    local_shell_authority_handoff_shell_url=(f"{SHELL_ORIGIN}/shell?dev=1#old"),
                )
            launch_url = app.state.shell_authority_handoff_launch_url
            fragment = parse_qs(urlsplit(launch_url).fragment, strict_parsing=True)
            self.assertEqual(
                fragment,
                {
                    "branespace_handoff": ["handoff-secret"],
                    "branespace_presenter_handoff": [PRESENTER_HANDOFF_CODE],
                },
            )

            with TestClient(app) as client:
                authority = client.post(
                    "/api/v1/shell/authority-handoff",
                    json={"handoff_code": fragment["branespace_handoff"][0]},
                )
                bearer = authority.json()["authority_token"]
                body = {
                    **PRESENTER_BOOTSTRAP_BODY,
                    "handoff_code": fragment["branespace_presenter_handoff"][0],
                }
                wrong_origin = client.post(
                    "/api/v1/shell/presenter-sessions",
                    headers={
                        "Authorization": f"Bearer {bearer}",
                        "Origin": "http://localhost:5173",
                    },
                    json=body,
                )
                created = client.post(
                    "/api/v1/shell/presenter-sessions",
                    headers={
                        "Authorization": f"Bearer {bearer}",
                        "Origin": SHELL_ORIGIN,
                    },
                    json=body,
                )
                replay = client.post(
                    "/api/v1/shell/presenter-sessions",
                    headers={
                        "Authorization": f"Bearer {bearer}",
                        "Origin": SHELL_ORIGIN,
                    },
                    json=body,
                )
                registration = client.post(
                    "/api/v1/shell/session-reattachments",
                    headers={
                        "Authorization": f"Bearer {bearer}",
                        "Origin": SHELL_ORIGIN,
                    },
                    json={
                        "schema_id": "shell.session_reattachment_registration.v1",
                        "schema_version": 1,
                        "presenter_session_id": created.json()["presenter_session_id"],
                    },
                )
                material = registration.json()
                issued = datetime.now(UTC).replace(microsecond=0)
                unsigned_proof = {
                    "schema_id": "shell.session_reattachment_proof.v1",
                    "schema_version": 1,
                    "reattachment_id": material["reattachment_id"],
                    "shell_origin": SHELL_ORIGIN,
                    "nonce": base64.urlsafe_b64encode(b"n" * 32).rstrip(b"=").decode("ascii"),
                    "issued_at": issued.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "expires_at": (issued + timedelta(seconds=30)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                }
                key = base64.urlsafe_b64decode(material["reattachment_key"] + "=")
                proof = {
                    **unsigned_proof,
                    "mac": "hmac-sha256:"
                    + hmac.digest(
                        key,
                        canonical_json_bytes(unsigned_proof),
                        "sha256",
                    ).hex(),
                }
                reattached = client.post(
                    "/api/v1/shell/session-reattachments/proofs",
                    headers={"Origin": SHELL_ORIGIN},
                    json=proof,
                )
                reattachment_replay = client.post(
                    "/api/v1/shell/session-reattachments/proofs",
                    headers={"Origin": SHELL_ORIGIN},
                    json=proof,
                )

            self.assertEqual(authority.status_code, 200, authority.text)
            self.assertEqual(wrong_origin.status_code, 401, wrong_origin.text)
            self.assertEqual(created.status_code, 201, created.text)
            self.assertEqual(created.headers["cache-control"], "no-store")
            self.assertEqual(created.json()["shell_origin"], SHELL_ORIGIN)
            self.assertEqual(created.json()["actor_id"], "local.node.operator")
            self.assertEqual(created.json()["authority_scope"], f"app_home:{app_home}")
            self.assertEqual(len(created.json()["presenter_session_key"]), 43)
            self.assertNotEqual(created.json()["presenter_session_key"], PRESENTER_HANDOFF_CODE)
            self.assertEqual(replay.status_code, 401, replay.text)
            self.assertEqual(replay.headers["cache-control"], "no-store")
            self.assertNotIn(PRESENTER_HANDOFF_CODE, replay.text)
            self.assertNotIn(created.json()["presenter_session_key"], replay.text)
            self.assertEqual(registration.status_code, 201, registration.text)
            self.assertEqual(registration.headers["cache-control"], "no-store")
            self.assertEqual(material["shell_origin"], SHELL_ORIGIN)
            self.assertEqual(len(material["reattachment_key"]), 43)
            self.assertEqual(reattached.status_code, 200, reattached.text)
            self.assertEqual(reattached.headers["cache-control"], "no-store")
            self.assertEqual(reattached.json()["authority_token"], bearer)
            self.assertNotEqual(
                reattached.json()["presenter_session"]["presenter_session_id"],
                created.json()["presenter_session_id"],
            )
            self.assertEqual(
                reattached.json()["presenter_session"]["expires_at"],
                created.json()["expires_at"],
            )
            self.assertNotEqual(
                reattached.json()["reattachment"]["reattachment_id"],
                material["reattachment_id"],
            )
            self.assertEqual(reattachment_replay.status_code, 401)
            self.assertNotIn(material["reattachment_key"], reattachment_replay.text)
            self.assertNotIn(proof["mac"], reattachment_replay.text)

    def test_restart_configuration_mints_no_launch_until_explicit_issue(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            initialize_selected_core(app_home)
            with _patched_server_secrets():
                app = create_server_app(
                    app_home=app_home,
                    local_shell_authority_handoff_shell_url=(f"{SHELL_ORIGIN}/"),
                    issue_initial_trusted_shell_launch=False,
                )

            self.assertFalse(hasattr(app.state, "shell_authority_handoff_launch_url"))
            with TestClient(app):
                issued = app.state.trusted_shell_launch_issuer.issue_launch()

            self.assertEqual(urlsplit(issued.url).scheme, "http")
            self.assertEqual(
                f"{urlsplit(issued.url).scheme}://{urlsplit(issued.url).netloc}",
                SHELL_ORIGIN,
            )
            self.assertNotIn(issued.url, repr(issued))

    def test_launch_fragment_rejects_malformed_or_conflated_presenter_code(self) -> None:
        launch_url = shell_authority_handoff_launch_url(
            shell_url=f"{SHELL_ORIGIN}/",
            handoff_code="handoff-secret",
            presenter_handoff_code=PRESENTER_HANDOFF_CODE,
        )
        self.assertEqual(
            parse_qs(urlsplit(launch_url).fragment, strict_parsing=True),
            {
                "branespace_handoff": ["handoff-secret"],
                "branespace_presenter_handoff": [PRESENTER_HANDOFF_CODE],
            },
        )
        for presenter_code, command_code in (
            ("presenter-secret", "handoff-secret"),
            (PRESENTER_HANDOFF_CODE, PRESENTER_HANDOFF_CODE),
        ):
            with (
                self.subTest(presenter_code=presenter_code),
                self.assertRaises(ValueError) as context,
            ):
                shell_authority_handoff_launch_url(
                    shell_url=f"{SHELL_ORIGIN}/",
                    handoff_code=command_code,
                    presenter_handoff_code=presenter_code,
                )
            self.assertNotIn(presenter_code, str(context.exception))


def _presenter_session_projection() -> WebShellPresenterSessionProjection:
    return WebShellPresenterSessionProjection(
        schema_id="agent.run.web_shell_presenter_session.v1",
        schema_version=1,
        presenter_session_id="20000000-0000-4000-8000-000000000002",
        presenter_session_key=PRESENTER_SESSION_KEY,
        shell_origin=SHELL_ORIGIN,
        actor_id="local.node.operator",
        authority_scope="app_home:/tmp/presenter",
        issued_at="2026-08-02T10:00:00Z",
        expires_at="2026-08-02T18:00:00Z",
    )


def app_for_presenter_command(command: object | None):
    status = KernelStatus(
        checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
    )
    return create_asgi_app(
        services=HttpServices(
            status_service=StaticStatusService(status),
            local_http_command_authority_verifier=LocalHttpCommandAuthorityVerifier(
                expected_token="local-secret",
                authority_scope="app_home:/tmp/presenter",
            ),
            web_shell_presenter_bootstrap_command=command,
        )
    )


@contextmanager
def _patched_server_secrets() -> Iterator[None]:
    with (
        patch(
            "branespace.app.server.application.main._generate_http_command_authority_secret",
            return_value="local-secret",
        ),
        patch(
            "branespace.app.server.application.main._generate_shell_handoff_secret",
            return_value="handoff-secret",
        ),
        patch(
            "branespace.app.server.application.main._generate_web_shell_presenter_handoff_secret",
            return_value=PRESENTER_HANDOFF_CODE,
        ),
    ):
        yield


if __name__ == "__main__":
    unittest.main()
