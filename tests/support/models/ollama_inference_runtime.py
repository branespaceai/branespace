from __future__ import annotations

import http.client
import importlib.util
import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from collections.abc import Mapping
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import branespace.app.services.plugin_management.lifecycle.commands as plugin_commands
from branespace.app.runtime.plugin_runtime_snapshot_imports import (
    RuntimeArtifactModuleLoader,
)
from branespace.app.services.connections import onboard_connection
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.secrets import (
    SecretRef,
    SecretValue,
)
from branespace.kernel.ports.secrets import SecretNotFound
from tests.support.connections.fixtures import PLUGIN_SOURCE_ROOTS
from tests.support.models.ollama_runtime import (
    OLLAMA_CONNECTION_TYPE_ID,
)
from tests.support.plugins.lifecycle import LOCAL_MODEL_CALLER_PLUGIN_ID

OLLAMA_PROVIDER_ID = "ai.branespace.provider.ollama.local"

OLLAMA_PROVIDER_MODULE_PATH = PLUGIN_SOURCE_ROOTS[0] / "provider.ollama" / "ollama_provider.py"
OLLAMA_TRANSPORT_MODULE_NAME = "branespace_ollama_http_transport"
OLLAMA_TRANSPORT_MODULE_PATH = (
    PLUGIN_SOURCE_ROOTS[0] / "provider.ollama" / "branespace_ollama_http_transport.py"
)


def activate_local_model_caller(app_home: Path) -> None:
    plugin_commands.install_plugin(
        home=app_home,
        plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    plugin_commands.enable_plugin(
        home=app_home,
        plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    plugin_commands.activate_plugin(
        home=app_home,
        plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def onboard_ollama_default_connection(
    app_home: Path,
    *,
    settings: dict[str, object],
    vault: FailingVault | None = None,
):
    return onboard_connection(
        home=app_home,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        connection_type_id=OLLAMA_CONNECTION_TYPE_ID,
        display_name="Local Ollama",
        settings=settings,
        secret_values={},
        explicit_secret_refs={},
        set_default=True,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        actor_id="test-user",
        vault=vault,
    )


def model_invocation_events(app_home: Path) -> list[Event]:
    with closing(connect_database(database_path(app_home))) as connection:
        return [
            event
            for event in SQLiteEventStore(connection).list_events()
            if event.event_type.startswith("kernel.model.invocation.")
        ]


def assert_model_invocation_event_types(
    testcase: unittest.TestCase,
    *,
    events: list[Event],
    expected: tuple[str, ...],
) -> None:
    testcase.assertEqual([event.event_type for event in events], list(expected))


def assert_model_invocation_events_do_not_contain(
    testcase: unittest.TestCase,
    *,
    events: list[Event],
    forbidden: str,
    label: str,
) -> None:
    for event in events:
        testcase.assertFalse(event.payload["payload_persisted"])
        testcase.assertFalse(event.payload["response_data_persisted"])
        assert_text_does_not_contain(
            testcase,
            text=str(event.payload),
            forbidden=forbidden,
            label=label,
        )


def assert_text_does_not_contain(
    testcase: unittest.TestCase,
    *,
    text: str | None,
    forbidden: str,
    label: str,
) -> None:
    testcase.assertFalse(forbidden in (text or ""), f"unexpected {label} leakage")


def assert_invocation_result_does_not_contain(
    testcase: unittest.TestCase,
    *,
    invocation_result: Any,
    forbidden: str,
    label: str,
) -> None:
    assert_text_does_not_contain(
        testcase,
        text=invocation_result.invocation_reason,
        forbidden=forbidden,
        label=f"{label} in invocation reason",
    )
    assert_text_does_not_contain(
        testcase,
        text=invocation_result.provider_error_reason,
        forbidden=forbidden,
        label=f"{label} in provider error reason",
    )


def load_ollama_provider_module(*, use_process_transport: bool = False):
    transport = _load_ollama_transport_module()
    spec = importlib.util.spec_from_file_location(
        "branespace_test_ollama_provider",
        OLLAMA_PROVIDER_MODULE_PATH,
    )
    if spec is None or spec.loader is None:
        raise AssertionError("Unable to load Ollama provider runtime module.")
    module = importlib.util.module_from_spec(spec)
    previous_transport = sys.modules.get(OLLAMA_TRANSPORT_MODULE_NAME)
    sys.modules[OLLAMA_TRANSPORT_MODULE_NAME] = transport
    try:
        spec.loader.exec_module(module)
    finally:
        if previous_transport is None:
            sys.modules.pop(OLLAMA_TRANSPORT_MODULE_NAME, None)
        else:
            sys.modules[OLLAMA_TRANSPORT_MODULE_NAME] = previous_transport
    if not use_process_transport:
        _install_in_process_ollama_transport_test_double(module, transport)
    return module


def _load_ollama_transport_module():
    spec = importlib.util.spec_from_file_location(
        OLLAMA_TRANSPORT_MODULE_NAME,
        OLLAMA_TRANSPORT_MODULE_PATH,
    )
    if spec is None or spec.loader is None:
        raise AssertionError("Unable to load Ollama transport runtime module.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _install_in_process_ollama_transport_test_double(module, transport) -> None:
    class RejectRedirects(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, request, file_pointer, code, message, headers, new_url):
            file_pointer.close()
            raise module.OllamaProviderRuntimeError("provider HTTP failure")

    def run(request, *, timeout):
        try:
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({}),
                RejectRedirects(),
            )
            with opener.open(request, timeout=timeout) as response:
                return module._read_ollama_response_body(response)
        except module.OllamaProviderRuntimeError as exc:
            raise transport.OllamaHttpTransportError(str(exc)) from None
        except TimeoutError as exc:
            raise transport.OllamaHttpTransportError("provider timeout") from exc
        except urllib.error.HTTPError as exc:
            try:
                exc.close()
            finally:
                raise transport.OllamaHttpTransportError("provider HTTP failure") from exc
        except urllib.error.URLError as exc:
            message = (
                "provider timeout"
                if isinstance(exc.reason, TimeoutError)
                else "provider network failure"
            )
            raise transport.OllamaHttpTransportError(message) from exc
        except (http.client.HTTPException, OSError) as exc:
            raise transport.OllamaHttpTransportError("provider network failure") from exc

    module._RejectOllamaRedirects = RejectRedirects
    module._run_ollama_http_transport_process = run


@contextmanager
def patched_snapshot_ollama_transport(http):
    """Replace only the verified helper's private runner in one integration test."""

    original_exec_module = RuntimeArtifactModuleLoader.exec_module

    def exec_module(loader, module) -> None:
        original_exec_module(loader, module)
        if module.__name__ != OLLAMA_TRANSPORT_MODULE_NAME:
            return

        def run(request, *, timeout):
            try:
                with http(request, timeout=timeout) as response:
                    return response.read(module.HTTP_MAX_RESPONSE_BYTES + 1)
            except module.OllamaHttpTransportError:
                raise
            except TimeoutError as error:
                raise module.OllamaHttpTransportError("provider timeout") from error
            except urllib.error.HTTPError as error:
                error.close()
                raise module.OllamaHttpTransportError("provider HTTP failure") from error
            except BaseException as error:
                raise module.OllamaHttpTransportError("provider network failure") from error

        module.run_ollama_http_transport_process = run

    RuntimeArtifactModuleLoader.exec_module = exec_module
    try:
        yield
    finally:
        RuntimeArtifactModuleLoader.exec_module = original_exec_module


class FakeModelInferRequest:
    def __init__(self, payload: dict[str, object]) -> None:
        self.payload = payload


class FakeRuntimeConnection:
    def __init__(self, settings: dict[str, object]) -> None:
        self.settings = settings


class FakeOllamaContext:
    def __init__(self, *, settings: dict[str, object]) -> None:
        self.connection = FakeRuntimeConnection(settings)
        self.requested_connection_type_ids: list[str] = []

    def require_default_connection(self, connection_type_id: str) -> FakeRuntimeConnection:
        self.requested_connection_type_ids.append(connection_type_id)
        if connection_type_id != OLLAMA_CONNECTION_TYPE_ID:
            raise AssertionError(f"unexpected connection type id: {connection_type_id}")
        return self.connection


class RecordingOllamaHTTP:
    def __init__(
        self,
        response: dict[str, object] | bytes,
        *,
        show_response: dict[str, object] | None = None,
        tags_response: dict[str, object] | None = None,
    ) -> None:
        self._response = response
        self._show_response = show_response or {
            "capabilities": ["completion"],
            "model_info": {},
        }
        self._tags_response = (
            tags_response
            if tags_response is not None
            else {
                "models": [
                    {
                        "name": "llama3.2:test",
                        "model": "llama3.2:test",
                        "digest": "a" * 64,
                    }
                ]
            }
        )
        self.calls: list[Mapping[str, object]] = []

    def __call__(self, request, *, timeout: int):
        body = None if request.data is None else json.loads(request.data.decode("utf-8"))
        headers = {key.lower(): value for key, value in request.header_items()}
        self.calls.append(
            {
                "url": request.full_url,
                "method": request.get_method(),
                "timeout": timeout,
                "headers": headers,
                "body": body,
            }
        )
        if request.full_url.endswith("/tags"):
            response: dict[str, object] | bytes = self._tags_response
        elif request.full_url.endswith("/show"):
            response = self._show_response
        else:
            response = self._response
        response_body = (
            response if isinstance(response, bytes) else json.dumps(response).encode("utf-8")
        )
        return FakeHTTPResponse(response_body)


class RecordingOllamaOpener:
    def __init__(self, http: RecordingOllamaHTTP) -> None:
        self._http = http

    def open(self, request, *, timeout: int):
        return self._http(request, timeout=timeout)


class RedirectResponse:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


class RecordingJSONServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, response_body: bytes) -> None:
        self.response_body = response_body
        self.request_bodies: list[bytes] = []
        super().__init__(("127.0.0.1", 0), RecordingJSONHandler)

    @property
    def url(self) -> str:
        host, port = self.server_address
        return f"http://{host}:{port}"


class RecordingJSONHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        content_length = int(self.headers.get("Content-Length", "0"))
        self.server.request_bodies.append(self.rfile.read(content_length))
        response_body = self.server.response_body
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(response_body)))
        self.end_headers()
        self.wfile.write(response_body)

    def log_message(self, format, *args) -> None:
        return


@contextmanager
def running_json_server(response: dict[str, object]):
    try:
        server = RecordingJSONServer(json.dumps(response, separators=(",", ":")).encode("utf-8"))
    except PermissionError as exc:
        raise unittest.SkipTest("loopback sockets are unavailable") from exc
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


class FailingVault:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def has_secret(self, secret_ref: SecretRef) -> bool:
        self.calls.append(("has", str(secret_ref)))
        return False

    def read_secret(self, secret_ref: SecretRef) -> SecretValue:
        self.calls.append(("read", str(secret_ref)))
        raise SecretNotFound("secret ref is not configured")

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.calls.append(("store", str(secret_ref)))
        raise AssertionError("Ollama smoke path must not store secrets")

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.calls.append(("update", str(secret_ref)))
        raise AssertionError("Ollama smoke path must not update secrets")

    def delete_secret(self, secret_ref: SecretRef) -> None:
        self.calls.append(("delete", str(secret_ref)))
        raise AssertionError("Ollama smoke path must not delete secrets")


class FakeHTTPResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback) -> bool:
        return False

    def read(self, amount: int = -1) -> bytes:
        return self._body if amount < 0 else self._body[:amount]


class SizedOllamaHTTPResponse:
    def __init__(self, body: bytes, *, headers: dict[str, str]) -> None:
        self._body = body
        self.headers = headers
        self.read_amounts: list[int] = []

    def read(self, amount: int) -> bytes:
        self.read_amounts.append(amount)
        return self._body[:amount]


class ClosableOllamaHTTPResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback) -> bool:
        self.close()
        return False

    def close(self) -> None:
        self.closed = True

    def read(self, amount: int) -> bytes:
        return self._body[:amount]


class StaticOllamaOpener:
    def __init__(self, response: ClosableOllamaHTTPResponse) -> None:
        self._response = response

    def open(self, request, *, timeout: int):
        return self._response


class RaisingOllamaOpener:
    def __init__(self, error: Exception) -> None:
        self._error = error

    def open(self, request, *, timeout: int):
        raise self._error


class TrackingOllamaHTTPError(urllib.error.HTTPError):
    def __init__(self) -> None:
        super().__init__(
            "http://127.0.0.1:11434/api/generate",
            500,
            "provider body marker",
            {},
            None,
        )
        self.was_closed = False

    def close(self) -> None:
        self.was_closed = True
        super().close()


def model_request_payload(
    input_text: tuple[str, ...],
    model_id: str,
    max_output_tokens: int | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "schema_version": 1,
        "input": [{"type": "text", "text": text} for text in input_text],
        "model": {"requested_model_id": model_id},
        "metadata": {},
    }
    if max_output_tokens is not None:
        generation: dict[str, Any] = {"max_output_tokens": max_output_tokens}
        payload["generation"] = generation
    return payload
