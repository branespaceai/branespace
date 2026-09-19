from __future__ import annotations

import asyncio
import inspect
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.application.main import (
    SERVER_GRACEFUL_REQUEST_DRAIN_TIMEOUT_SECONDS,
    create_server_app,
    run_server,
)
from branespace.bootstrap.home.installed_runtime import load_installed_runtime_metadata
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.substrate.status import (
    KernelStatus,
    StatusCheck,
    StatusState,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.governance.local_access.contracts import (
    ShellAuthorityHandoffProjection,
)
from branespace.surfaces.http.features.governance.local_access.routes import (
    SHELL_AUTHORITY_HANDOFF_MAX_BODY_BYTES,
)
from tests.support.http.fakes import StaticStatusService


class StubShellAuthorityHandoffCommand:
    def __init__(self, projection: ShellAuthorityHandoffProjection) -> None:
        self.projection = projection
        self.received_codes: list[str] = []

    def redeem(self, *, handoff_code: str) -> ShellAuthorityHandoffProjection:
        self.received_codes.append(handoff_code)
        return self.projection


class StubRuntimeInspection:
    plugin_results: tuple[object, ...] = ()


class StubMountedRuntime:
    def __init__(self) -> None:
        self.runtime_inspection = StubRuntimeInspection()
        self.loading_result = None
        self.computer_resources = object()
        self.started = False

    async def start(self) -> None:
        self.started = True

    async def stop(self) -> None:
        pass


class StubMemoryRevectorizationWakeWorker:
    def submit_wake(self, *, job_id: str) -> None:
        del job_id
        raise AssertionError("unexpected Memory revectorization wake")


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
        self.assertEqual(response.headers["cache-control"], "no-store")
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
        self.assertEqual(response.headers["cache-control"], "no-store")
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
        self.assertEqual(response.headers["cache-control"], "no-store")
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
        self.assertEqual(response.headers["cache-control"], "no-store")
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
        self.assertEqual(response.headers["cache-control"], "no-store")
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
        oversized = client.post(
            "/api/v1/shell/authority-handoff",
            content=(b"[" * (SHELL_AUTHORITY_HANDOFF_MAX_BODY_BYTES * 25))
            + b"0"
            + (b"]" * (SHELL_AUTHORITY_HANDOFF_MAX_BODY_BYTES * 25)),
        )
        deeply_nested = client.post(
            "/api/v1/shell/authority-handoff",
            content=(b"[" * 1_500) + b"0" + (b"]" * 1_500),
        )
        with patch(
            "branespace.surfaces.http.features.governance.local_access.routes.json.loads",
            side_effect=RecursionError,
        ):
            recursive_parser_failure = client.post(
                "/api/v1/shell/authority-handoff",
                json={"handoff_code": "handoff-secret"},
            )

        self.assertEqual(malformed.status_code, 400)
        self.assertEqual(malformed.headers["cache-control"], "no-store")
        self.assertEqual(invalid_shape.status_code, 400)
        self.assertEqual(invalid_shape.headers["cache-control"], "no-store")
        self.assertEqual(oversized.status_code, 413)
        self.assertEqual(oversized.headers["cache-control"], "no-store")
        self.assertEqual(
            oversized.json(),
            {"detail": "Shell authority handoff body is too large."},
        )
        self.assertEqual(deeply_nested.status_code, 400)
        self.assertEqual(deeply_nested.headers["cache-control"], "no-store")
        self.assertLess(len(deeply_nested.content), 512)
        self.assertEqual(recursive_parser_failure.status_code, 400)
        self.assertEqual(
            recursive_parser_failure.headers["cache-control"],
            "no-store",
        )
        self.assertEqual(
            recursive_parser_failure.json(),
            {"detail": "Malformed JSON request body."},
        )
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
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn("handoff-secret", response.text)

    def test_create_server_app_without_handoff_code_leaves_service_unconfigured(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            response = TestClient(
                create_server_app_with_patched_generators(app_home=app_home)
            ).post(
                "/api/v1/shell/authority-handoff",
                json={"handoff_code": "handoff-secret"},
            )

            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertFalse(app_home.exists())
            self.assertFalse(database_path(app_home).exists())
            self.assertNotIn("handoff-secret", response.text)
            self.assertNotIn("local-secret", response.text)

    def test_create_server_app_redeems_valid_handoff_code_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            client = TestClient(
                create_server_app_with_patched_generators(
                    app_home=app_home,
                    enable_local_shell_authority_handoff=True,
                )
            )

            first = client.post(
                "/api/v1/shell/authority-handoff",
                json={"handoff_code": "handoff-secret"},
            )
            second = client.post(
                "/api/v1/shell/authority-handoff",
                json={"handoff_code": "handoff-secret"},
            )

            self.assertEqual(first.status_code, 200)
            self.assertEqual(first.headers["cache-control"], "no-store")
            self.assertEqual(
                first.json(),
                {
                    "authorization_scheme": "Bearer",
                    "authority_token": "local-secret",
                },
            )
            self.assertNotIn("handoff-secret", first.text)
            self.assertEqual(second.status_code, 410)
            self.assertEqual(second.headers["cache-control"], "no-store")
            self.assertNotIn("local-secret", second.text)

    def test_create_server_app_invalid_handoff_rejects_before_home_database_access(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            response = TestClient(
                create_server_app_with_patched_generators(
                    app_home=app_home,
                    enable_local_shell_authority_handoff=True,
                )
            ).post(
                "/api/v1/shell/authority-handoff",
                json={"handoff_code": "wrong-secret"},
            )

            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertFalse(app_home.exists())
            self.assertFalse(database_path(app_home).exists())
            self.assertNotIn("wrong-secret", response.text)
            self.assertNotIn("handoff-secret", response.text)
            self.assertNotIn("local-secret", response.text)

    def test_status_does_not_expose_handoff_code_or_authority_token(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            client = TestClient(
                create_server_app_with_patched_generators(
                    app_home=app_home,
                    enable_local_shell_authority_handoff=True,
                )
            )

            response = client.get("/api/v1/status")

            self.assertEqual(response.status_code, 200)
            self.assertNotIn("handoff-secret", response.text)
            self.assertNotIn("local-secret", response.text)

    def test_create_server_app_generates_secrets_after_runtime_load(self) -> None:
        events: list[str] = []
        runtime_load_stack_strings: list[str] = []

        def stack_string_values() -> tuple[str, ...]:
            values: list[str] = []
            frame = inspect.currentframe()
            while frame is not None:
                for value in frame.f_locals.values():
                    if isinstance(value, str):
                        values.append(value)
                frame = frame.f_back
            return tuple(values)

        def fake_load_and_mount_plugin_runtime(**_kwargs: object) -> StubMountedRuntime:
            events.append("runtime_load")
            runtime_load_stack_strings.extend(stack_string_values())
            return StubMountedRuntime()

        def generate_authority_token() -> str:
            events.append("generate_authority_token")
            return "local-secret"

        def generate_handoff_code() -> str:
            events.append("generate_handoff_code")
            return "handoff-secret"

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with (
                patch(
                    "branespace.app.server.application.main.load_and_mount_plugin_runtime",
                    side_effect=fake_load_and_mount_plugin_runtime,
                ),
                patch(
                    "branespace.app.server.application.main.MemoryRevectorizationWakeWorker",
                    return_value=StubMemoryRevectorizationWakeWorker(),
                ),
                patch(
                    "branespace.app.server.application.main.ProductionSequentialHttpChallengeOwnerFactory"
                ),
                patch(
                    "branespace.app.server.application.main.ProductionSequentialHttpResponseConstructionChallengeOwnerFactory"
                ),
                patch(
                    "branespace.app.server.application.main.generate_local_http_command_authority_token",
                    side_effect=generate_authority_token,
                ),
                patch(
                    "branespace.app.server.application.main.generate_shell_authority_handoff_code",
                    side_effect=generate_handoff_code,
                ),
            ):
                app = create_server_app(
                    app_home=app_home,
                    enable_local_shell_authority_handoff=True,
                )

            response = TestClient(app).post(
                "/api/v1/shell/authority-handoff",
                json={"handoff_code": "handoff-secret"},
            )

        self.assertEqual(
            events,
            ["runtime_load", "generate_authority_token", "generate_handoff_code"],
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["authority_token"], "local-secret")
        self.assertNotIn("local-secret", runtime_load_stack_strings)
        self.assertNotIn("handoff-secret", runtime_load_stack_strings)

    def test_run_server_prints_trusted_shell_launch_url_and_wires_same_code(
        self,
    ) -> None:
        class FlushTrackingStream(io.StringIO):
            def __init__(self) -> None:
                super().__init__()
                self.flush_count = 0

            def flush(self) -> None:
                self.flush_count += 1
                super().flush()

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            ensure_home(app_home)
            plugin_source_root = root / "plugin-sources"
            sentinel_app = SimpleNamespace(
                state=SimpleNamespace(
                    shell_authority_handoff_launch_url=(
                        "http://127.0.0.1:5173/#branespace_handoff=generated-code"
                    )
                )
            )
            stdout = FlushTrackingStream()
            events: list[str] = []

            def fake_create_server_app(**kwargs: object) -> object:
                events.append("create_server_app")
                return sentinel_app

            def fake_uvicorn_run(
                *,
                uvicorn: object,
                app: object,
                host: str,
                port: int,
                request_drain_signal: asyncio.Event,
                timeout_graceful_shutdown: int,
            ) -> None:
                events.append("uvicorn_run")
                self.assertEqual(stdout.flush_count, 1)
                self.assertIs(app, sentinel_app)
                self.assertEqual(uvicorn.__name__, "uvicorn")
                self.assertIs(
                    request_drain_signal,
                    create_app.call_args.kwargs["request_drain_signal"],
                )
                self.assertEqual(host, "127.0.0.1")
                self.assertEqual(port, 8765)
                self.assertEqual(
                    timeout_graceful_shutdown,
                    SERVER_GRACEFUL_REQUEST_DRAIN_TIMEOUT_SECONDS,
                )
                self.assertFalse(hasattr(sentinel_app.state, "shell_authority_handoff_launch_url"))

            with (
                patch(
                    "branespace.app.server.application.main.create_server_app",
                    side_effect=fake_create_server_app,
                ) as create_app,
                patch(
                    "branespace.app.server.application.main._run_uvicorn",
                    side_effect=fake_uvicorn_run,
                ) as uvicorn_run,
                redirect_stdout(stdout),
            ):
                code = run_server(
                    app_home=app_home,
                    plugin_source_roots=(plugin_source_root,),
                    shell_launch_url="http://127.0.0.1:5173/#old",
                )

            output = stdout.getvalue()
            self.assertEqual(code, 0)
            self.assertIn(
                "Trusted Web Shell launch URL: "
                "http://127.0.0.1:5173/#branespace_handoff=generated-code",
                output,
            )
            self.assertNotIn("authority_token", output)
            self.assertNotIn("local-secret", output)
            self.assertEqual(
                events,
                [
                    "create_server_app",
                    "uvicorn_run",
                ],
            )
            create_app.assert_called_once()
            metadata = load_installed_runtime_metadata(app_home)
            self.assertIsNotNone(metadata)
            self.assertEqual(
                create_app.call_args.kwargs["installed_runtime_installation_id"],
                metadata.installation_id,
            )
            self.assertIsNotNone(create_app.call_args.kwargs["supervisor_lifetime_id"])
            self.assertEqual(create_app.call_args.kwargs["app_home"], app_home)
            self.assertEqual(
                create_app.call_args.kwargs["plugin_source_roots"],
                (plugin_source_root,),
            )
            self.assertEqual(
                create_app.call_args.kwargs["local_shell_authority_handoff_shell_url"],
                "http://127.0.0.1:5173/#old",
            )
            self.assertNotIn(
                "local_shell_authority_handoff_code_factory",
                create_app.call_args.kwargs,
            )
            self.assertNotIn(
                "local_shell_authority_handoff_code",
                create_app.call_args.kwargs,
            )
            uvicorn_run.assert_called_once_with(
                uvicorn=unittest.mock.ANY,
                app=sentinel_app,
                host="127.0.0.1",
                port=8765,
                request_drain_signal=create_app.call_args.kwargs["request_drain_signal"],
                timeout_graceful_shutdown=(SERVER_GRACEFUL_REQUEST_DRAIN_TIMEOUT_SECONDS),
            )

    def test_shell_launch_url_preserves_path_and_query_while_replacing_fragment(
        self,
    ) -> None:
        from branespace.app.server.application.main import shell_authority_handoff_launch_url

        cases = (
            (
                "http://127.0.0.1:5173/#old",
                "http://127.0.0.1:5173/#branespace_handoff=handoff-secret",
            ),
            (
                "http://127.0.0.1:5173?dev=1#old",
                "http://127.0.0.1:5173?dev=1#branespace_handoff=handoff-secret",
            ),
            (
                "http://127.0.0.1:5173/shell/index.html?dev=1&mode=test#old",
                (
                    "http://127.0.0.1:5173/shell/index.html?dev=1&mode=test"
                    "#branespace_handoff=handoff-secret"
                ),
            ),
            (
                "http://127.0.0.1:5173/path?",
                "http://127.0.0.1:5173/path?#branespace_handoff=handoff-secret",
            ),
        )

        for shell_url, expected in cases:
            with self.subTest(shell_url=shell_url):
                launch_url = shell_authority_handoff_launch_url(
                    shell_url=shell_url,
                    handoff_code="handoff-secret",
                )

                self.assertEqual(launch_url, expected)
                self.assertNotIn("local-secret", launch_url)

    def test_shell_launch_url_accepts_loopback_shell_hosts(self) -> None:
        from branespace.app.server.application.main import shell_authority_handoff_launch_url

        cases = (
            (
                "http://localhost:5173/",
                "http://localhost:5173/#branespace_handoff=handoff-secret",
            ),
            (
                "http://[::1]:5173/path?dev=1#old",
                "http://[::1]:5173/path?dev=1#branespace_handoff=handoff-secret",
            ),
        )

        for shell_url, expected in cases:
            with self.subTest(shell_url=shell_url):
                launch_url = shell_authority_handoff_launch_url(
                    shell_url=shell_url,
                    handoff_code="handoff-secret",
                )

                self.assertEqual(launch_url, expected)

    def test_shell_launch_url_rejects_remote_shell_hosts_without_leaks(self) -> None:
        from branespace.app.server.application.main import shell_authority_handoff_launch_url

        cases = (
            ("remote", "https://example.com/", "example.com"),
            ("lan", "http://192.168.1.10:5173/", "192.168.1.10"),
            ("bind_all", "http://0.0.0.0:5173/", "0.0.0.0"),
        )

        for label, shell_url, hostname in cases:
            with self.subTest(label=label):
                with self.assertRaises(ValueError) as context:
                    shell_authority_handoff_launch_url(
                        shell_url=shell_url,
                        handoff_code="handoff-secret",
                    )
                message = str(context.exception)
                self.assertIn("shell_url", message)
                self.assertNotIn(shell_url, message)
                self.assertNotIn(hostname, message)
                self.assertNotIn("handoff-secret", message)
                self.assertNotIn("local-secret", message)

    def test_shell_launch_url_rejects_userinfo_without_leaks(self) -> None:
        from branespace.app.server.application.main import shell_authority_handoff_launch_url

        cases = (
            ("http://user@127.0.0.1:5173/", ("user", "127.0.0.1")),
            ("http://user:pass@localhost:5173/", ("user", "pass", "localhost")),
            ("http://user@[::1]:5173/", ("user", "::1")),
        )

        for shell_url, leaked_values in cases:
            with self.subTest(shell_url=shell_url):
                with self.assertRaises(ValueError) as context:
                    shell_authority_handoff_launch_url(
                        shell_url=shell_url,
                        handoff_code="handoff-secret",
                    )
                message = str(context.exception)
                self.assertIn("shell_url", message)
                self.assertNotIn(shell_url, message)
                for leaked_value in leaked_values:
                    self.assertNotIn(leaked_value, message)
                self.assertNotIn("handoff-secret", message)
                self.assertNotIn("local-secret", message)

    def test_shell_launch_url_rejects_empty_shell_url_or_handoff_code(self) -> None:
        from branespace.app.server.application.main import shell_authority_handoff_launch_url

        for kwargs in (
            {"shell_url": "", "handoff_code": "handoff-secret"},
            {"shell_url": " ", "handoff_code": "handoff-secret"},
            {"shell_url": "http://127.0.0.1:5173/", "handoff_code": ""},
            {"shell_url": "http://127.0.0.1:5173/", "handoff_code": " "},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError) as context:
                shell_authority_handoff_launch_url(**kwargs)
            message = str(context.exception)
            self.assertNotIn("handoff-secret", message)
            self.assertNotIn("local-secret", message)

    def test_shell_launch_url_rejects_padded_shell_url(self) -> None:
        from branespace.app.server.application.main import shell_authority_handoff_launch_url

        for shell_url in (
            " http://127.0.0.1:5173/",
            "http://127.0.0.1:5173/ ",
            "\thttp://127.0.0.1:5173/",
            "http://127.0.0.1:5173/\n",
        ):
            with self.subTest(shell_url=shell_url):
                with self.assertRaises(ValueError) as context:
                    shell_authority_handoff_launch_url(
                        shell_url=shell_url,
                        handoff_code="handoff-secret",
                    )
                message = str(context.exception)
                self.assertIn("shell_url", message)
                self.assertNotIn(shell_url, message)
                self.assertNotIn("127.0.0.1", message)
                self.assertNotIn("handoff-secret", message)
                self.assertNotIn("local-secret", message)

    def test_shell_launch_url_rejects_handoff_code_whitespace(self) -> None:
        from branespace.app.server.application.main import shell_authority_handoff_launch_url

        for handoff_code in (
            " handoff-secret",
            "handoff-secret ",
            "\thandoff-secret",
            "handoff-secret\n",
            "handoff secret",
            "handoff\tsecret",
        ):
            with self.subTest(handoff_code=handoff_code):
                with self.assertRaises(ValueError) as context:
                    shell_authority_handoff_launch_url(
                        shell_url="http://127.0.0.1:5173/",
                        handoff_code=handoff_code,
                    )
                message = str(context.exception)
                self.assertIn("handoff_code", message)
                self.assertNotIn(handoff_code, message)
                self.assertNotIn("handoff-secret", message)
                self.assertNotIn("handoff secret", message)
                self.assertNotIn("local-secret", message)

    def test_shell_launch_url_rejects_unsafe_handoff_code_characters(self) -> None:
        from branespace.app.server.application.main import shell_authority_handoff_launch_url

        cases = (
            ("nul", "handoff\x00secret"),
            ("escape", "handoff\x1bsecret"),
            ("delete", "handoff\x7fsecret"),
            ("backslash", "handoff\\secret"),
            ("fragment", "handoff#secret"),
            ("query", "handoff&next=1"),
            ("slash", "handoff/secret"),
            ("plus", "handoff+secret"),
            ("padding", "handoff="),
            ("percent", "handoff%secret"),
        )

        for label, handoff_code in cases:
            with self.subTest(label=label):
                with self.assertRaises(ValueError) as context:
                    shell_authority_handoff_launch_url(
                        shell_url="http://127.0.0.1:5173/",
                        handoff_code=handoff_code,
                    )
                message = str(context.exception)
                self.assertEqual(
                    message,
                    "handoff_code must be a non-empty URL-safe unpadded string.",
                )
                self.assertIn("handoff_code", message)
                self.assertNotIn("handoff", message.removeprefix("handoff_code"))
                self.assertNotIn("127.0.0.1", message)
                self.assertNotIn("local-secret", message)

    def test_shell_launch_url_rejects_malformed_or_unsupported_shell_url(self) -> None:
        from branespace.app.server.application.main import shell_authority_handoff_launch_url

        for shell_url in (
            "not-a-url",
            "://missing",
            "file:///tmp/index.html",
            "javascript:alert(1)",
            "http://exa mple.com/",
            "http://example.com/a b",
            "http://example.com:bad/path",
        ):
            with self.subTest(shell_url=shell_url):
                with self.assertRaises(ValueError) as context:
                    shell_authority_handoff_launch_url(
                        shell_url=shell_url,
                        handoff_code="handoff-secret",
                    )
                message = str(context.exception)
                self.assertIn("shell_url", message)
                self.assertNotIn(shell_url, message)
                self.assertNotIn("example.com", message)
                self.assertNotIn("bad", message)
                self.assertNotIn("handoff-secret", message)
                self.assertNotIn("local-secret", message)

    def test_shell_launch_url_rejects_explicitly_empty_loopback_ports(self) -> None:
        from branespace.app.server.application.main import shell_authority_handoff_launch_url

        for shell_url in (
            "http://localhost:/",
            "http://127.0.0.1:/path",
            "http://[::1]:/",
        ):
            with self.subTest(shell_url=shell_url):
                with self.assertRaises(ValueError) as context:
                    shell_authority_handoff_launch_url(
                        shell_url=shell_url,
                        handoff_code="handoff-secret",
                    )
                message = str(context.exception)
                self.assertIn("shell_url", message)
                self.assertNotIn(shell_url, message)
                self.assertNotIn("localhost", message)
                self.assertNotIn("127.0.0.1", message)
                self.assertNotIn("::1", message)
                self.assertNotIn("handoff-secret", message)
                self.assertNotIn("local-secret", message)

    def test_shell_launch_url_rejects_missing_or_zero_loopback_ports(self) -> None:
        from branespace.app.server.application.main import shell_authority_handoff_launch_url

        for shell_url in (
            "http://127.0.0.1/",
            "https://localhost/",
            "http://[::1]/",
            "http://127.0.0.1:0/",
        ):
            with self.subTest(shell_url=shell_url):
                with self.assertRaises(ValueError) as context:
                    shell_authority_handoff_launch_url(
                        shell_url=shell_url,
                        handoff_code="handoff-secret",
                    )
                message = str(context.exception)
                self.assertIn("shell_url", message)
                self.assertNotIn(shell_url, message)
                self.assertNotIn("127.0.0.1", message)
                self.assertNotIn("localhost", message)
                self.assertNotIn("::1", message)
                self.assertNotIn("handoff-secret", message)
                self.assertNotIn("local-secret", message)

    def test_shell_launch_url_rejects_control_characters_and_backslashes(self) -> None:
        from branespace.app.server.application.main import shell_authority_handoff_launch_url

        cases = (
            ("nul", "http://127.0.0.1:5173/\x00"),
            ("escape", "http://127.0.0.1:5173/\x1b[31m"),
            ("delete", "http://127.0.0.1:5173/\x7f"),
            ("backslash", "http://example.com\\@evil.com/path"),
        )

        for label, shell_url in cases:
            with self.subTest(label=label):
                with self.assertRaises(ValueError) as context:
                    shell_authority_handoff_launch_url(
                        shell_url=shell_url,
                        handoff_code="handoff-secret",
                    )
                message = str(context.exception)
                self.assertIn("shell_url", message)
                self.assertNotIn("127.0.0.1", message)
                self.assertNotIn("example.com", message)
                self.assertNotIn("evil.com", message)
                self.assertNotIn("handoff-secret", message)
                self.assertNotIn("local-secret", message)


def create_server_app_with_patched_generators(**kwargs: object):
    with (
        patch(
            "branespace.app.server.application.main.generate_local_http_command_authority_token",
            return_value="local-secret",
        ),
        patch(
            "branespace.app.server.application.main.generate_shell_authority_handoff_code",
            return_value="handoff-secret",
        ),
    ):
        return create_server_app(**kwargs)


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
