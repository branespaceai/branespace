from __future__ import annotations

import http.client
import importlib.util
import json
import sys
import unittest
import urllib.error
import urllib.request
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

import branespace.app.services.plugin_management.lifecycle.commands as plugin_commands
from branespace.app.runtime.plugin_runtime_snapshot_imports import (
    RuntimeArtifactModuleLoader,
)
from branespace.app.services.connections import (
    create_connection,
    set_global_default_connection,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.permissions.scoped_store import SQLiteScopedPermissionGrantStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference_authority import (
    ModelInferenceAuthorityScope,
)
from branespace.kernel.domain.substrate.secrets import (
    SecretRef,
    SecretValue,
)
from branespace.kernel.ports.secrets import SecretNotFound
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.support.connections.fixtures import (
    OPENAI_CONNECTION_TYPE_ID,
    OPENAI_PLUGIN_ID,
    PLUGIN_SOURCE_ROOTS,
)
from tests.support.plugins.lifecycle import LOCAL_MODEL_CALLER_PLUGIN_ID, write_manifest

OPENAI_PROVIDER_ID = "ai.branespace.provider.openai.default"

OPENAI_CALLER_PLUGIN_ID = "ai.branespace.fixture.openai_caller"

OPENAI_PROVIDER_MODULE_PATH = PLUGIN_SOURCE_ROOTS[0] / "provider.openai" / "openai_provider.py"
OPENAI_TRANSPORT_MODULE_NAME = "branespace_openai_http_transport"
OPENAI_TRANSPORT_MODULE_PATH = (
    PLUGIN_SOURCE_ROOTS[0] / "provider.openai" / "branespace_openai_http_transport.py"
)


def model_request(text: str = "hello openai", *, model_id: str = "gpt-5.5") -> dict[str, object]:
    return {
        "schema_version": 1,
        "input": [{"type": "text", "text": text}],
        "generation": {"max_output_tokens": 64},
        "model": {"requested_model_id": model_id},
        "metadata": {},
    }


def model_invocation_events(app_home: Path):
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(
            event
            for event in SQLiteEventStore(connection).list_events()
            if event.event_type.startswith("kernel.model.invocation.")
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


def assert_authorization_header_matches(
    testcase: unittest.TestCase,
    *,
    header: object,
    secret_value: str,
) -> None:
    testcase.assertTrue(isinstance(header, str), "authorization header must be a string")
    if not isinstance(header, str):
        return
    testcase.assertTrue(header == f"Bearer {secret_value}", "authorization header mismatch")


def assert_vault_read_refs(
    testcase: unittest.TestCase,
    *,
    vault: RecordingReadableVault,
    expected_ref: str,
) -> None:
    testcase.assertTrue(vault.read_refs == [expected_ref], "vault secret read refs mismatch")


def create_openai_connection_and_default(
    app_home: Path,
    *,
    settings: dict[str, object] | None = None,
) -> None:
    created = create_connection(
        home=app_home,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
        display_name="OpenAI default",
        settings={} if settings is None else settings,
        secret_refs={"api_key": "env:OPENAI_API_KEY"},
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    set_global_default_connection(
        home=app_home,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
        connection_id=created.connection_id,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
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


def activate_openai_caller_fixture(
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
) -> None:
    plugin_commands.install_plugin(
        home=app_home,
        plugin_id=OPENAI_CALLER_PLUGIN_ID,
        plugin_source_roots=plugin_source_roots,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    plugin_commands.enable_plugin(
        home=app_home,
        plugin_id=OPENAI_CALLER_PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    plugin_commands.activate_plugin(
        home=app_home,
        plugin_id=OPENAI_CALLER_PLUGIN_ID,
        plugin_source_roots=plugin_source_roots,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def grant_openai_model_infer(app_home: Path, *, model_id: str = "gpt-5.5") -> None:
    scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=OPENAI_PROVIDER_ID,
        provider_plugin_id=OPENAI_PLUGIN_ID,
        provider_class="cloud_api",
        model_id=model_id,
        data_egress_class="external_provider",
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
    )
    with closing(connect_database(database_path(app_home))) as connection:
        ScopedPermissionGrantService(
            grants=SQLiteScopedPermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        ).grant(
            caller_plugin_id=OPENAI_CALLER_PLUGIN_ID,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=scope.schema_id,
            authority_scope=scope.payload,
            authority_scope_digest=scope.digest,
            actor_id="test-user",
        )


def write_openai_caller_fixture(source_root: Path) -> Path:
    module_name = OPENAI_CALLER_PLUGIN_ID.rsplit(".", 1)[-1]
    plugin_dir = source_root / module_name
    write_manifest(
        plugin_dir,
        plugin_id=OPENAI_CALLER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[],
        requires=[MODEL_INFER_CAPABILITY_NAME],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def register(context):",
                "    return None",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def load_openai_provider_module(*, use_process_transport: bool = False):
    transport = _load_openai_transport_module()
    spec = importlib.util.spec_from_file_location(
        "test_openai_provider_runtime_openai_provider",
        OPENAI_PROVIDER_MODULE_PATH,
    )
    if spec is None or spec.loader is None:
        raise AssertionError("OpenAI provider module spec is unavailable")
    module = importlib.util.module_from_spec(spec)
    previous_transport = sys.modules.get(OPENAI_TRANSPORT_MODULE_NAME)
    sys.modules[OPENAI_TRANSPORT_MODULE_NAME] = transport
    try:
        spec.loader.exec_module(module)
    finally:
        if previous_transport is None:
            sys.modules.pop(OPENAI_TRANSPORT_MODULE_NAME, None)
        else:
            sys.modules[OPENAI_TRANSPORT_MODULE_NAME] = previous_transport
    if not use_process_transport:
        _install_in_process_openai_transport_test_double(module, transport)
    return module


def _load_openai_transport_module():
    spec = importlib.util.spec_from_file_location(
        OPENAI_TRANSPORT_MODULE_NAME,
        OPENAI_TRANSPORT_MODULE_PATH,
    )
    if spec is None or spec.loader is None:
        raise AssertionError("OpenAI transport module spec is unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _install_in_process_openai_transport_test_double(module, transport) -> None:
    class RejectRedirects(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, request, file_pointer, code, message, headers, new_url):
            file_pointer.close()
            raise module.OpenAIProviderRuntimeError("provider HTTP failure")

    def run(request, *, timeout):
        try:
            opener = urllib.request.build_opener(RejectRedirects())
            with opener.open(request, timeout=timeout) as response:
                return module._read_openai_response_body(response)
        except module.OpenAIProviderRuntimeError as exc:
            raise transport.OpenAIHttpTransportError(str(exc)) from None
        except TimeoutError as exc:
            raise transport.OpenAIHttpTransportError("provider timeout") from exc
        except urllib.error.HTTPError as exc:
            try:
                exc.close()
            finally:
                raise transport.OpenAIHttpTransportError("provider HTTP failure") from exc
        except urllib.error.URLError as exc:
            message = (
                "provider timeout"
                if isinstance(exc.reason, TimeoutError)
                else "provider network failure"
            )
            raise transport.OpenAIHttpTransportError(message) from exc
        except (http.client.HTTPException, OSError) as exc:
            raise transport.OpenAIHttpTransportError("provider network failure") from exc

    module._RejectOpenAIRedirects = RejectRedirects
    module._run_openai_http_transport_process = run


@contextmanager
def patched_snapshot_openai_transport(http: RecordingOpenAIHTTP):
    """Replace only the verified helper's private runner in one integration test."""

    original_exec_module = RuntimeArtifactModuleLoader.exec_module

    def exec_module(loader, module) -> None:
        original_exec_module(loader, module)
        if module.__name__ != OPENAI_TRANSPORT_MODULE_NAME:
            return

        def run(request, *, timeout):
            try:
                with http(request, timeout=timeout) as response:
                    return response.read(module.HTTP_MAX_RESPONSE_BYTES + 1)
            except module.OpenAIHttpTransportError:
                raise
            except BaseException as error:
                raise module.OpenAIHttpTransportError("provider network failure") from error

        module.run_openai_http_transport_process = run

    RuntimeArtifactModuleLoader.exec_module = exec_module
    try:
        yield
    finally:
        RuntimeArtifactModuleLoader.exec_module = original_exec_module


class RecordingReadWriteVault:
    def __init__(self) -> None:
        self._values: dict[str, str] = {}
        self.store_calls: list[tuple[str, str, str]] = []
        self.update_calls: list[tuple[str, str, str]] = []
        self.delete_calls: list[tuple[str, str]] = []
        self.read_refs: list[str] = []

    def has_secret(self, secret_ref: SecretRef) -> bool:
        return str(secret_ref) in self._values

    def read_secret(self, secret_ref: SecretRef) -> SecretValue:
        self.read_refs.append(str(secret_ref))
        try:
            return SecretValue(self._values[str(secret_ref)])
        except KeyError:
            raise SecretNotFound("secret ref is not configured") from None

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        ref = str(secret_ref)
        value = secret_value.reveal()
        self._values[ref] = value
        self.store_calls.append(("store", ref, value))

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        ref = str(secret_ref)
        value = secret_value.reveal()
        self._values[ref] = value
        self.update_calls.append(("update", ref, value))

    def delete_secret(self, secret_ref: SecretRef) -> None:
        ref = str(secret_ref)
        self._values.pop(ref, None)
        self.delete_calls.append(("delete", ref))


class RecordingReadableVault:
    def __init__(self, values: dict[str, str]) -> None:
        self._values = dict(values)
        self.read_refs: list[str] = []

    def has_secret(self, secret_ref: SecretRef) -> bool:
        return str(secret_ref) in self._values

    def read_secret(self, secret_ref: SecretRef) -> SecretValue:
        self.read_refs.append(str(secret_ref))
        try:
            return SecretValue(self._values[str(secret_ref)])
        except KeyError:
            raise SecretNotFound("secret ref is not configured") from None

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        raise AssertionError("provider runtime must not write secrets")

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        raise AssertionError("provider runtime must not update secrets")

    def delete_secret(self, secret_ref: SecretRef) -> None:
        raise AssertionError("provider runtime must not delete secrets")


class FakeHTTPResponse:
    def __init__(self, payload: dict[str, object]) -> None:
        self._body = json.dumps(payload).encode("utf-8")

    def __enter__(self) -> FakeHTTPResponse:
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False

    def read(self, amount: int = -1) -> bytes:
        return self._body if amount < 0 else self._body[:amount]


class FakeHTTPReadFailureResponse:
    def __init__(self, exception: http.client.HTTPException) -> None:
        self._exception = exception

    def __enter__(self) -> FakeHTTPReadFailureResponse:
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False

    def read(self, amount: int = -1) -> bytes:
        raise self._exception


class RecordingOpenAIHTTP:
    def __init__(self, response_payload: dict[str, object]) -> None:
        self.response_payload = response_payload
        self.calls: list[dict[str, Any]] = []

    def __call__(self, request, *, timeout: int):
        body = json.loads(request.data.decode("utf-8"))
        headers = {key.lower(): value for key, value in request.header_items()}
        self.calls.append(
            {
                "url": request.full_url,
                "timeout": timeout,
                "headers": headers,
                "body": body,
            }
        )
        return FakeHTTPResponse(self.response_payload)


class RecordingOpenAIOpener:
    def __init__(self, http: RecordingOpenAIHTTP) -> None:
        self._http = http

    def open(self, request, *, timeout: int):
        return self._http(request, timeout=timeout)


class ProcessGlobalURLopenOpener:
    def open(self, request, *, timeout: int):
        return urllib.request.urlopen(request, timeout=timeout)


def build_process_global_urlopen_opener(*handlers):
    return ProcessGlobalURLopenOpener()


class RedirectResponse:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


class SizedHTTPResponse:
    def __init__(self, body: bytes, *, headers: dict[str, str]) -> None:
        self._body = body
        self.headers = headers
        self.read_amounts: list[int] = []

    def read(self, amount: int) -> bytes:
        self.read_amounts.append(amount)
        return self._body[:amount]


class ClosableHTTPResponse:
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


class StaticOpenAIOpener:
    def __init__(self, response: ClosableHTTPResponse) -> None:
        self._response = response

    def open(self, request, *, timeout: int):
        return self._response


class RaisingOpenAIOpener:
    def __init__(self, error: Exception) -> None:
        self._error = error

    def open(self, request, *, timeout: int):
        raise self._error


class TrackingHTTPError(urllib.error.HTTPError):
    def __init__(self) -> None:
        super().__init__(
            "https://api.openai.com/v1/responses",
            500,
            "provider body marker",
            {},
            None,
        )
        self.was_closed = False

    def close(self) -> None:
        self.was_closed = True
        super().close()


class RecordingOpenAIHTTPReadFailure:
    def __init__(self, exception: http.client.HTTPException) -> None:
        self.exception = exception
        self.calls: list[dict[str, Any]] = []

    def __call__(self, request, *, timeout: int):
        body = json.loads(request.data.decode("utf-8"))
        headers = {key.lower(): value for key, value in request.header_items()}
        self.calls.append(
            {
                "url": request.full_url,
                "timeout": timeout,
                "headers": headers,
                "body": body,
            }
        )
        return FakeHTTPReadFailureResponse(self.exception)


class InvalidJSONHTTP:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, request, *, timeout: int):
        self.calls += 1
        return InvalidJSONHTTPResponse()


class InvalidJSONHTTPResponse:
    def __enter__(self) -> InvalidJSONHTTPResponse:
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False

    def read(self, amount: int = -1) -> bytes:
        return b"{not-json"


class RaisingHTTP:
    def __init__(self, error: Exception) -> None:
        self.error = error
        self.calls = 0

    def __call__(self, request, *, timeout: int):
        self.calls += 1
        raise self.error
