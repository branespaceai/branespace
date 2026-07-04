# OpenAI Direct HTTP Provider Runtime Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement the first official OpenAI `model.infer` provider runtime using plugin-local direct HTTP and the existing connection, scoped-authority, durable-invocation, and trace substrate.

**Architecture:** Activate `plugins/provider.openai` as an ordinary runtime provider for `model.infer`, with a context-aware handler that resolves the provider-owned default OpenAI connection and `api_key` secret. Keep OpenAI protocol mapping inside `plugins/provider.openai/openai_provider.py`, use Python stdlib `urllib.request`, return only `model.infer.response.v1`, and keep all tests deterministic with fake HTTP responses.

**Tech Stack:** Python 3.14, unittest, SQLite event ledger, stdlib `urllib.request`, stdlib `json`, existing branespace plugin runtime, existing connection/vault context, ruff.

---

## Source Check

Official OpenAI documentation was checked on 2026-07-04 before writing this
plan:

- Text generation guide shows direct curl usage for
  `https://api.openai.com/v1/responses` with `Content-Type: application/json`,
  `Authorization: Bearer $OPENAI_API_KEY`, and body fields `model` and
  `input`: <https://developers.openai.com/api/docs/guides/text>
- The same guide says generated content is in the `output` property and warns
  it is not safe to assume text is at `output[0].content[0].text`; SDK
  `output_text` is a convenience aggregation: <https://developers.openai.com/api/docs/guides/text>
- The API reference page for creating responses is:
  <https://developers.openai.com/api/reference/resources/responses/methods/create>

Before implementing Task 2, re-open those official docs. If the direct HTTP
endpoint, auth header, `model`, `input`, `max_output_tokens`, or output text
shape has changed materially, stop and update this plan before coding.

## Scope

Implement:

- `ai.branespace.provider.openai.default` as the first OpenAI provider id.
- Plugin-local runtime module: `plugins/provider.openai/openai_provider.py`.
- Direct HTTP POST to `https://api.openai.com/v1/responses`.
- Text-only request mapping from `model.infer.request.v1`.
- Text-only response mapping into `model.infer.response.v1`.
- Context-only default connection and `api_key` resolution.
- Deterministic fake-network tests.
- Architecture guards for ADR-081 boundaries.

Do not implement:

- OpenAI SDK dependency.
- Anthropic, Gemini, Ollama, Brave Search, Slack, or generic provider runtime.
- Custom `base_url`.
- Streaming.
- Retries.
- Provider model catalog.
- Provider defaults.
- HTTP/Web Shell model invocation route.
- Conversation, message, artifact, memory, or agent behavior.
- Raw provider request/response persistence.
- Usage normalization or cost ledger.

## File Structure

Create:

- `plugins/provider.openai/openai_provider.py`
  - Owns OpenAI provider constants, runtime registration, request translation,
    direct HTTP call, response translation, and sanitized provider errors.
- `tests/test_openai_provider_runtime.py`
  - Integration tests through the existing plugin runtime and
    `invoke_model_inference_with_trace`.

Modify:

- `plugins/provider.openai/plugin.json`
  - Add Python runtime entrypoint and declare `model.infer` high-risk
    capability provision. Keep existing connection type declaration.
- `tests/test_architecture.py`
  - Add ADR-081 guards for no provider SDK dependencies, no third-party HTTP
    client dependencies, no host-layer OpenAI protocol code, no custom
    `base_url` use by the runtime adapter, and no HTTP/Web Shell model route.

Do not modify:

- `branespace/kernel/**`
- `branespace/data_layer/**`
- `branespace/surfaces/http/**`
- `branespace/app/services/model_inference/commands.py`
- `branespace/app/services/capability_invocations/queries.py`
- `pyproject.toml`

## Constants

Use these stable ids and literals:

```python
OPENAI_PLUGIN_ID = "ai.branespace.provider.openai"
OPENAI_PROVIDER_ID = "ai.branespace.provider.openai.default"
OPENAI_CONNECTION_TYPE_ID = "ai.branespace.provider.openai.connection.account"
OPENAI_RESPONSES_URL = "https://api.openai.com/v1/responses"
OPENAI_TIMEOUT_SECONDS = 30
OPENAI_PROVIDER_CLASS = "cloud_api"
OPENAI_DATA_EGRESS_CLASS = "external_provider"
```

## Task 1: Activate OpenAI Runtime Registration

**Files:**

- Modify: `plugins/provider.openai/plugin.json`
- Create: `plugins/provider.openai/openai_provider.py`
- Create: `tests/test_openai_provider_runtime.py`

- [ ] **Step 1: Write failing runtime registration tests**

Create `tests/test_openai_provider_runtime.py` with this initial content:

```python
from __future__ import annotations

import tempfile
import unittest

from branespace.app.services.plugin_runtime import load_plugin_runtime_providers
from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.permissions import RiskClass
from tests.test_connection_commands import (
    OPENAI_CONNECTION_TYPE_ID,
    OPENAI_PLUGIN_ID,
    PLUGIN_SOURCE_ROOTS,
    activate_openai_plugin,
    initialized_home,
)

OPENAI_PROVIDER_ID = "ai.branespace.provider.openai.default"


class OpenAIProviderRuntimeTests(unittest.TestCase):
    def test_openai_runtime_registers_model_provider_handler_and_authority(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)

            runtime = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            )

        provider = next(
            descriptor
            for descriptor in runtime.active_capabilities.descriptors()
            if descriptor.provider_id == OPENAI_PROVIDER_ID
        )
        handler = next(
            handler
            for handler in runtime.provider_handlers
            if handler.provider_id == OPENAI_PROVIDER_ID
        )
        authority = next(
            authority
            for authority in runtime.model_inference_authorities
            if authority.provider_id == OPENAI_PROVIDER_ID
        )
        self.assertEqual(provider.provider_plugin_id, OPENAI_PLUGIN_ID)
        self.assertEqual(provider.capability_name, MODEL_INFER_CAPABILITY_NAME)
        self.assertIs(provider.risk_class, RiskClass.HIGH)
        self.assertTrue(handler.accepts_context)
        self.assertEqual(authority.provider_plugin_id, OPENAI_PLUGIN_ID)
        self.assertEqual(authority.provider_class, "cloud_api")
        self.assertEqual(authority.data_egress_class, "external_provider")
        self.assertEqual(authority.connection_type_id, OPENAI_CONNECTION_TYPE_ID)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the failing registration test**

Run:

```bash
.venv/bin/python -m unittest tests.test_openai_provider_runtime.OpenAIProviderRuntimeTests.test_openai_runtime_registers_model_provider_handler_and_authority -v
```

Expected: FAIL because the OpenAI plugin has no runtime entrypoint and no
registered provider descriptor.

- [ ] **Step 3: Update OpenAI manifest**

Modify `plugins/provider.openai/plugin.json` to add the runtime entrypoint and
capability provision. Preserve every existing connection type field.

Expected full shape for the changed top-level sections:

```json
{
  "id": "ai.branespace.provider.openai",
  "name": "OpenAI Provider",
  "version": "0.1.0",
  "type": "provider",
  "entrypoints": {
    "python": "openai_provider:register"
  },
  "capabilities": {
    "provides": [
      {
        "name": "model.infer",
        "risk_class": "high"
      }
    ],
    "requires": []
  }
}
```

- [ ] **Step 4: Add minimal runtime registration module**

Create `plugins/provider.openai/openai_provider.py`:

```python
from __future__ import annotations

from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME

OPENAI_PLUGIN_ID = "ai.branespace.provider.openai"
OPENAI_PROVIDER_ID = "ai.branespace.provider.openai.default"
OPENAI_CONNECTION_TYPE_ID = "ai.branespace.provider.openai.connection.account"
OPENAI_PROVIDER_CLASS = "cloud_api"
OPENAI_DATA_EGRESS_CLASS = "external_provider"


def handle_model_infer(request, context):
    raise RuntimeError("OpenAI provider runtime is not implemented.")


def register(context) -> None:
    context.provide_capability(
        provider_id=OPENAI_PROVIDER_ID,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        risk_class="high",
        handler=handle_model_infer,
    )
    context.declare_model_inference_authority(
        provider_id=OPENAI_PROVIDER_ID,
        provider_class=OPENAI_PROVIDER_CLASS,
        data_egress_class=OPENAI_DATA_EGRESS_CLASS,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
    )
```

- [ ] **Step 5: Run the registration test**

Run:

```bash
.venv/bin/python -m unittest tests.test_openai_provider_runtime.OpenAIProviderRuntimeTests.test_openai_runtime_registers_model_provider_handler_and_authority -v
```

Expected: PASS.

- [ ] **Step 6: Commit Task 1**

```bash
git add plugins/provider.openai/plugin.json plugins/provider.openai/openai_provider.py tests/test_openai_provider_runtime.py
git commit -m "Register OpenAI model provider runtime"
```

## Task 2: Implement Direct HTTP Success Path

**Files:**

- Modify: `plugins/provider.openai/openai_provider.py`
- Modify: `tests/test_openai_provider_runtime.py`

- [ ] **Step 1: Add fake HTTP and scoped grant helpers to the test file**

Append these imports near the top of `tests/test_openai_provider_runtime.py`:

```python
import json
import urllib.request
from contextlib import closing
from pathlib import Path
from typing import Any

from branespace.app.services.connections import create_connection, set_global_default_connection
from branespace.app.services.model_inference import invoke_model_inference_with_trace
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.permissions.scoped_store import SQLiteScopedPermissionGrantStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.model_inference_authority import ModelInferenceAuthorityScope
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.domain.secrets import SecretRef, SecretValue
from branespace.kernel.ports.secrets import SecretNotFound
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
```

Append these helpers below the test class or convert them to methods if the
implementer prefers:

```python
def model_request(text: str = "hello openai", *, model_id: str = "gpt-5.5") -> dict[str, object]:
    return {
        "schema_version": 1,
        "input": [{"type": "text", "text": text}],
        "generation": {"max_output_tokens": 64},
        "model": {"requested_model_id": model_id},
        "metadata": {},
    }


def create_openai_connection_and_default(app_home: Path) -> None:
    created = create_connection(
        home=app_home,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
        display_name="OpenAI default",
        settings={},
        secret_refs={"api_key": "env:OPENAI_API_KEY"},
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    set_global_default_connection(
        home=app_home,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
        connection_id=created.connection_id,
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
            caller_plugin_id="ai.branespace.fixture.openai_caller",
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=scope.schema_id,
            authority_scope=scope.payload,
            authority_scope_digest=scope.digest,
            actor_id="test-user",
        )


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

    def read(self) -> bytes:
        return self._body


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
```

- [ ] **Step 2: Add success-path test**

Add this test method to `OpenAIProviderRuntimeTests`:

```python
    def test_openai_runtime_invokes_responses_api_and_returns_model_response(self) -> None:
        fake_http = RecordingOpenAIHTTP(
            {
                "id": "resp_test",
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [
                            {
                                "type": "output_text",
                                "text": "OpenAI translated response.",
                                "annotations": [],
                            }
                        ],
                    }
                ],
            }
        )
        original_urlopen = urllib.request.urlopen
        urllib.request.urlopen = fake_http
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                app_home = initialized_home(tmpdir)
                activate_openai_plugin(app_home)
                create_openai_connection_and_default(app_home)
                grant_openai_model_infer(app_home, model_id="gpt-5.5")
                vault = RecordingReadableVault({"env:OPENAI_API_KEY": "sk-test-openai-key"})

                traced = invoke_model_inference_with_trace(
                    home=app_home,
                    caller_plugin_id="ai.branespace.fixture.openai_caller",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=model_request("Hello OpenAI", model_id="gpt-5.5"),
                    provider_id=OPENAI_PROVIDER_ID,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    vault=vault,
                )
        finally:
            urllib.request.urlopen = original_urlopen

        invocation = traced.invocation_result
        self.assertEqual(invocation.invocation_state, "succeeded")
        self.assertIsNotNone(invocation.response_envelope)
        assert invocation.response_envelope is not None
        self.assertEqual(
            invocation.response_envelope.data,
            {
                "schema_version": 1,
                "output": [{"type": "text", "text": "OpenAI translated response."}],
                "stop_reason": "complete",
                "usage": {},
                "provider_trace": {
                    "provider_id": OPENAI_PROVIDER_ID,
                    "provider_plugin_id": OPENAI_PLUGIN_ID,
                    "request_schema": "model.infer.request.v1",
                    "response_schema": "model.infer.response.v1",
                },
            },
        )
        self.assertEqual(vault.read_refs, ["env:OPENAI_API_KEY"])
        self.assertEqual(len(fake_http.calls), 1)
        call = fake_http.calls[0]
        self.assertEqual(call["url"], "https://api.openai.com/v1/responses")
        self.assertEqual(call["timeout"], 30)
        self.assertEqual(call["headers"]["content-type"], "application/json")
        self.assertEqual(call["headers"]["authorization"], "Bearer sk-test-openai-key")
        self.assertEqual(call["body"]["model"], "gpt-5.5")
        self.assertEqual(call["body"]["input"], "Hello OpenAI")
        self.assertEqual(call["body"]["max_output_tokens"], 64)
```

- [ ] **Step 3: Run the failing success-path test**

Run:

```bash
.venv/bin/python -m unittest tests.test_openai_provider_runtime.OpenAIProviderRuntimeTests.test_openai_runtime_invokes_responses_api_and_returns_model_response -v
```

Expected: FAIL because `handle_model_infer` still raises.

- [ ] **Step 4: Implement direct HTTP success path**

Replace `plugins/provider.openai/openai_provider.py` with this implementation:

```python
from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_REQUEST_SCHEMA_ID,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
    ModelInferenceContractValidationError,
    ModelInferenceRequest,
    ModelInferenceResponse,
    selected_model_id,
)

OPENAI_PLUGIN_ID = "ai.branespace.provider.openai"
OPENAI_PROVIDER_ID = "ai.branespace.provider.openai.default"
OPENAI_CONNECTION_TYPE_ID = "ai.branespace.provider.openai.connection.account"
OPENAI_PROVIDER_CLASS = "cloud_api"
OPENAI_DATA_EGRESS_CLASS = "external_provider"
OPENAI_RESPONSES_URL = "https://api.openai.com/v1/responses"
OPENAI_TIMEOUT_SECONDS = 30


class OpenAIProviderRuntimeError(RuntimeError):
    """Raised for sanitized OpenAI provider runtime failures."""


def handle_model_infer(request, context):
    model_request = ModelInferenceRequest.from_payload(request.payload)
    api_key = (
        context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)
        .require_secret("api_key")
        .reveal()
    )
    provider_payload = _openai_request_payload(model_request)
    provider_response = _post_openai_json(
        url=OPENAI_RESPONSES_URL,
        payload=provider_payload,
        api_key=api_key,
        timeout=OPENAI_TIMEOUT_SECONDS,
    )
    return _model_response_from_openai_response(provider_response)


def _openai_request_payload(model_request: ModelInferenceRequest) -> dict[str, object]:
    model_id = selected_model_id(model_request.payload)
    if model_id is None:
        raise OpenAIProviderRuntimeError("selected model id is unavailable")
    payload: dict[str, object] = {
        "model": model_id,
        "input": "\n\n".join(model_request.text_inputs),
    }
    generation = model_request.payload.get("generation")
    if isinstance(generation, Mapping) and "max_output_tokens" in generation:
        payload["max_output_tokens"] = generation["max_output_tokens"]
    return payload


def _post_openai_json(
    *,
    url: str,
    payload: Mapping[str, object],
    api_key: str,
    timeout: int,
) -> Mapping[str, object]:
    request = urllib.request.Request(
        url,
        data=json.dumps(dict(payload), separators=(",", ":")).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw_body = response.read()
    except TimeoutError as exc:
        raise OpenAIProviderRuntimeError("provider timeout") from exc
    except urllib.error.HTTPError as exc:
        raise OpenAIProviderRuntimeError("provider HTTP failure") from exc
    except urllib.error.URLError as exc:
        raise OpenAIProviderRuntimeError("provider network failure") from exc
    except OSError as exc:
        raise OpenAIProviderRuntimeError("provider network failure") from exc

    try:
        decoded = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OpenAIProviderRuntimeError("provider returned invalid JSON") from exc
    if not isinstance(decoded, Mapping):
        raise OpenAIProviderRuntimeError("provider response was not an object")
    return decoded


def _model_response_from_openai_response(response: Mapping[str, object]) -> Mapping[str, object]:
    text = _aggregate_output_text(response)
    stop_reason = "complete" if response.get("status") == "completed" else "provider_stopped"
    payload = {
        "schema_version": 1,
        "output": [{"type": "text", "text": text}],
        "stop_reason": stop_reason,
        "usage": {},
        "provider_trace": {
            "provider_id": OPENAI_PROVIDER_ID,
            "provider_plugin_id": OPENAI_PLUGIN_ID,
            "request_schema": MODEL_INFER_REQUEST_SCHEMA_ID,
            "response_schema": MODEL_INFER_RESPONSE_SCHEMA_ID,
        },
    }
    try:
        return ModelInferenceResponse.from_payload(payload).payload
    except ModelInferenceContractValidationError as exc:
        raise OpenAIProviderRuntimeError("provider response translation failed") from exc


def _aggregate_output_text(response: Mapping[str, object]) -> str:
    output_items = response.get("output")
    if not isinstance(output_items, list):
        raise OpenAIProviderRuntimeError("provider response missing output")
    texts: list[str] = []
    for output_item in output_items:
        if not isinstance(output_item, Mapping):
            continue
        content_items = output_item.get("content")
        if not isinstance(content_items, list):
            continue
        for content_item in content_items:
            if not isinstance(content_item, Mapping):
                continue
            if content_item.get("type") != "output_text":
                continue
            text = content_item.get("text")
            if isinstance(text, str):
                texts.append(text)
    if not texts:
        raise OpenAIProviderRuntimeError("provider response contained no output text")
    return "\n".join(texts)


def register(context) -> None:
    context.provide_capability(
        provider_id=OPENAI_PROVIDER_ID,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        risk_class="high",
        handler=handle_model_infer,
    )
    context.declare_model_inference_authority(
        provider_id=OPENAI_PROVIDER_ID,
        provider_class=OPENAI_PROVIDER_CLASS,
        data_egress_class=OPENAI_DATA_EGRESS_CLASS,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
    )
```

- [ ] **Step 5: Run focused runtime tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_openai_provider_runtime -v
```

Expected: PASS.

- [ ] **Step 6: Commit Task 2**

```bash
git add plugins/provider.openai/openai_provider.py tests/test_openai_provider_runtime.py
git commit -m "Add OpenAI direct HTTP success path"
```

## Task 3: Add Sanitized Failure And Secret-Leak Tests

**Files:**

- Modify: `tests/test_openai_provider_runtime.py`
- Modify: `plugins/provider.openai/openai_provider.py`

- [ ] **Step 1: Add fake failure helpers**

Add these helpers to `tests/test_openai_provider_runtime.py`:

```python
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

    def read(self) -> bytes:
        return b"{not-json"


class RaisingHTTP:
    def __init__(self, error: Exception) -> None:
        self.error = error
        self.calls = 0

    def __call__(self, request, *, timeout: int):
        self.calls += 1
        raise self.error
```

- [ ] **Step 2: Add missing connection and missing secret tests**

Add these tests to `OpenAIProviderRuntimeTests`:

```python
    def test_openai_runtime_missing_default_connection_fails_without_http(self) -> None:
        fake_http = RecordingOpenAIHTTP({"output": []})
        original_urlopen = urllib.request.urlopen
        urllib.request.urlopen = fake_http
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                app_home = initialized_home(tmpdir)
                activate_openai_plugin(app_home)
                grant_openai_model_infer(app_home, model_id="gpt-5.5")

                traced = invoke_model_inference_with_trace(
                    home=app_home,
                    caller_plugin_id="ai.branespace.fixture.openai_caller",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=model_request("no connection", model_id="gpt-5.5"),
                    provider_id=OPENAI_PROVIDER_ID,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    vault=RecordingReadableVault({"env:OPENAI_API_KEY": "sk-test-openai-key"}),
                )
        finally:
            urllib.request.urlopen = original_urlopen

        self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
        self.assertEqual(fake_http.calls, [])
        self.assertNotIn("OPENAI_API_KEY", traced.invocation_result.invocation_reason)
        self.assertNotIn("sk-test-openai-key", traced.invocation_result.invocation_reason)

    def test_openai_runtime_missing_secret_fails_without_http(self) -> None:
        fake_http = RecordingOpenAIHTTP({"output": []})
        original_urlopen = urllib.request.urlopen
        urllib.request.urlopen = fake_http
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                app_home = initialized_home(tmpdir)
                activate_openai_plugin(app_home)
                create_openai_connection_and_default(app_home)
                grant_openai_model_infer(app_home, model_id="gpt-5.5")

                traced = invoke_model_inference_with_trace(
                    home=app_home,
                    caller_plugin_id="ai.branespace.fixture.openai_caller",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=model_request("no secret", model_id="gpt-5.5"),
                    provider_id=OPENAI_PROVIDER_ID,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    vault=RecordingReadableVault({}),
                )
        finally:
            urllib.request.urlopen = original_urlopen

        self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
        self.assertEqual(fake_http.calls, [])
        self.assertNotIn("OPENAI_API_KEY", traced.invocation_result.invocation_reason)
```

- [ ] **Step 3: Add HTTP failure, invalid JSON, and no text tests**

Add these tests:

```python
    def test_openai_runtime_http_failure_is_sanitized(self) -> None:
        fake_http = RaisingHTTP(urllib.error.URLError("leaked sk-test-openai-key prompt text"))
        original_urlopen = urllib.request.urlopen
        urllib.request.urlopen = fake_http
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                app_home = initialized_home(tmpdir)
                activate_openai_plugin(app_home)
                create_openai_connection_and_default(app_home)
                grant_openai_model_infer(app_home, model_id="gpt-5.5")

                traced = invoke_model_inference_with_trace(
                    home=app_home,
                    caller_plugin_id="ai.branespace.fixture.openai_caller",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=model_request("secret prompt text", model_id="gpt-5.5"),
                    provider_id=OPENAI_PROVIDER_ID,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    vault=RecordingReadableVault({"env:OPENAI_API_KEY": "sk-test-openai-key"}),
                )
        finally:
            urllib.request.urlopen = original_urlopen

        self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
        self.assertEqual(fake_http.calls, 1)
        self.assertNotIn("sk-test-openai-key", traced.invocation_result.invocation_reason)
        self.assertNotIn("secret prompt text", traced.invocation_result.invocation_reason)

    def test_openai_runtime_invalid_provider_json_is_sanitized(self) -> None:
        fake_http = InvalidJSONHTTP()
        original_urlopen = urllib.request.urlopen
        urllib.request.urlopen = fake_http
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                app_home = initialized_home(tmpdir)
                activate_openai_plugin(app_home)
                create_openai_connection_and_default(app_home)
                grant_openai_model_infer(app_home, model_id="gpt-5.5")

                traced = invoke_model_inference_with_trace(
                    home=app_home,
                    caller_plugin_id="ai.branespace.fixture.openai_caller",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=model_request("invalid json", model_id="gpt-5.5"),
                    provider_id=OPENAI_PROVIDER_ID,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    vault=RecordingReadableVault({"env:OPENAI_API_KEY": "sk-test-openai-key"}),
                )
        finally:
            urllib.request.urlopen = original_urlopen

        self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
        self.assertEqual(fake_http.calls, 1)
        self.assertNotIn("invalid json", traced.invocation_result.invocation_reason)

    def test_openai_runtime_provider_response_without_text_is_sanitized(self) -> None:
        fake_http = RecordingOpenAIHTTP({"id": "resp_empty", "status": "completed", "output": []})
        original_urlopen = urllib.request.urlopen
        urllib.request.urlopen = fake_http
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                app_home = initialized_home(tmpdir)
                activate_openai_plugin(app_home)
                create_openai_connection_and_default(app_home)
                grant_openai_model_infer(app_home, model_id="gpt-5.5")

                traced = invoke_model_inference_with_trace(
                    home=app_home,
                    caller_plugin_id="ai.branespace.fixture.openai_caller",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=model_request("empty output", model_id="gpt-5.5"),
                    provider_id=OPENAI_PROVIDER_ID,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    vault=RecordingReadableVault({"env:OPENAI_API_KEY": "sk-test-openai-key"}),
                )
        finally:
            urllib.request.urlopen = original_urlopen

        self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
        self.assertEqual(len(fake_http.calls), 1)
        self.assertIsNone(traced.invocation_result.response_envelope)
```

- [ ] **Step 4: Add secret-leak rejection test**

Add this test:

```python
    def test_openai_runtime_rejects_provider_output_that_contains_revealed_secret(self) -> None:
        fake_http = RecordingOpenAIHTTP(
            {
                "id": "resp_secret",
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [
                            {
                                "type": "output_text",
                                "text": "leaked sk-test-openai-key",
                                "annotations": [],
                            }
                        ],
                    }
                ],
            }
        )
        original_urlopen = urllib.request.urlopen
        urllib.request.urlopen = fake_http
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                app_home = initialized_home(tmpdir)
                activate_openai_plugin(app_home)
                create_openai_connection_and_default(app_home)
                grant_openai_model_infer(app_home, model_id="gpt-5.5")

                traced = invoke_model_inference_with_trace(
                    home=app_home,
                    caller_plugin_id="ai.branespace.fixture.openai_caller",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=model_request("secret leak", model_id="gpt-5.5"),
                    provider_id=OPENAI_PROVIDER_ID,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    vault=RecordingReadableVault({"env:OPENAI_API_KEY": "sk-test-openai-key"}),
                )
        finally:
            urllib.request.urlopen = original_urlopen

        self.assertEqual(traced.invocation_result.invocation_state, "response_invalid")
        self.assertIsNone(traced.invocation_result.response_envelope)
        self.assertNotIn("sk-test-openai-key", traced.invocation_result.invocation_reason)
```

- [ ] **Step 5: Run failure tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_openai_provider_runtime -v
```

Expected: PASS after the Task 2 implementation. If any error includes raw
exception text, update `plugins/provider.openai/openai_provider.py` so
`OpenAIProviderRuntimeError` messages are one of the sanitized strings already
shown in Task 2.

- [ ] **Step 6: Commit Task 3**

```bash
git add plugins/provider.openai/openai_provider.py tests/test_openai_provider_runtime.py
git commit -m "Harden OpenAI provider failure handling"
```

## Task 4: Prove Durable Invocation Facts Around OpenAI Runtime

**Files:**

- Modify: `tests/test_openai_provider_runtime.py`

- [ ] **Step 1: Add model invocation event imports and helper**

Add these imports:

```python
from branespace.kernel.domain.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
```

Add helper:

```python
def model_invocation_events(app_home: Path):
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(
            event
            for event in SQLiteEventStore(connection).list_events()
            if event.event_type.startswith("kernel.model.invocation.")
        )
```

- [ ] **Step 2: Add event ordering and metadata-only test**

Add this test:

```python
    def test_openai_runtime_records_started_before_http_and_completed_after_success(self) -> None:
        observed_started_before_http: list[bool] = []

        class EventCheckingHTTP(RecordingOpenAIHTTP):
            def __call__(self, request, *, timeout: int):
                events = model_invocation_events(current_app_home)
                observed_started_before_http.append(
                    any(event.event_type == MODEL_INVOCATION_STARTED_EVENT_TYPE for event in events)
                )
                return super().__call__(request, timeout=timeout)

        fake_http = EventCheckingHTTP(
            {
                "id": "resp_test",
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [
                            {
                                "type": "output_text",
                                "text": "event checked",
                                "annotations": [],
                            }
                        ],
                    }
                ],
            }
        )
        original_urlopen = urllib.request.urlopen
        urllib.request.urlopen = fake_http
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                app_home = initialized_home(tmpdir)
                current_app_home = app_home
                activate_openai_plugin(app_home)
                create_openai_connection_and_default(app_home)
                grant_openai_model_infer(app_home, model_id="gpt-5.5")

                traced = invoke_model_inference_with_trace(
                    home=app_home,
                    caller_plugin_id="ai.branespace.fixture.openai_caller",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=model_request("do not persist this prompt", model_id="gpt-5.5"),
                    provider_id=OPENAI_PROVIDER_ID,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    vault=RecordingReadableVault({"env:OPENAI_API_KEY": "sk-test-openai-key"}),
                )
                events = model_invocation_events(app_home)
        finally:
            urllib.request.urlopen = original_urlopen

        self.assertEqual(traced.invocation_result.invocation_state, "succeeded")
        self.assertEqual(observed_started_before_http, [True])
        self.assertEqual(
            [event.event_type for event in events],
            [MODEL_INVOCATION_STARTED_EVENT_TYPE, MODEL_INVOCATION_COMPLETED_EVENT_TYPE],
        )
        for event in events:
            event_text = json.dumps(event.payload, sort_keys=True)
            self.assertFalse(event.payload["payload_persisted"])
            self.assertFalse(event.payload["response_data_persisted"])
            self.assertNotIn("do not persist this prompt", event_text)
            self.assertNotIn("event checked", event_text)
            self.assertNotIn("OPENAI_API_KEY", event_text)
            self.assertNotIn("sk-test-openai-key", event_text)
            self.assertEqual(event.payload["selected_provider_id"], OPENAI_PROVIDER_ID)
            self.assertEqual(event.payload["selected_provider_plugin_id"], OPENAI_PLUGIN_ID)
            self.assertEqual(event.payload["selected_model_id"], "gpt-5.5")
```

- [ ] **Step 3: Add failed terminal event test**

Add this test:

```python
    def test_openai_runtime_records_failed_terminal_event_for_provider_failure(self) -> None:
        fake_http = RaisingHTTP(urllib.error.URLError("leaked prompt and sk-test-openai-key"))
        original_urlopen = urllib.request.urlopen
        urllib.request.urlopen = fake_http
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                app_home = initialized_home(tmpdir)
                activate_openai_plugin(app_home)
                create_openai_connection_and_default(app_home)
                grant_openai_model_infer(app_home, model_id="gpt-5.5")

                traced = invoke_model_inference_with_trace(
                    home=app_home,
                    caller_plugin_id="ai.branespace.fixture.openai_caller",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=model_request("failed prompt", model_id="gpt-5.5"),
                    provider_id=OPENAI_PROVIDER_ID,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    vault=RecordingReadableVault({"env:OPENAI_API_KEY": "sk-test-openai-key"}),
                )
                events = model_invocation_events(app_home)
        finally:
            urllib.request.urlopen = original_urlopen

        self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
        self.assertEqual(
            [event.event_type for event in events],
            [MODEL_INVOCATION_STARTED_EVENT_TYPE, MODEL_INVOCATION_FAILED_EVENT_TYPE],
        )
        failed_payload_text = json.dumps(events[-1].payload, sort_keys=True)
        self.assertNotIn("failed prompt", failed_payload_text)
        self.assertNotIn("sk-test-openai-key", failed_payload_text)
```

- [ ] **Step 4: Run event tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_openai_provider_runtime -v
```

Expected: PASS.

- [ ] **Step 5: Commit Task 4**

```bash
git add tests/test_openai_provider_runtime.py
git commit -m "Verify OpenAI provider invocation facts"
```

## Task 5: Add ADR-081 Architecture Guards

**Files:**

- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Add OpenAI runtime architecture test class**

Add this class near the existing model inference architecture tests in
`tests/test_architecture.py`:

```python
class OfficialModelProviderRuntimeArchitectureTests(unittest.TestCase):
    def test_openai_runtime_does_not_import_provider_sdks_or_third_party_http_clients(self) -> None:
        runtime_path = PROJECT_ROOT / "plugins" / "provider.openai" / "openai_provider.py"
        forbidden_prefixes = (
            "openai",
            "anthropic",
            "google.genai",
            "google.generativeai",
            "google.cloud.aiplatform",
            "requests",
            "httpx",
            "aiohttp",
            "vertexai",
        )
        offenders = [
            imported_name
            for imported_name in imported_module_names(runtime_path)
            if imports_forbidden_prefix(imported_name, forbidden_prefixes)
        ]

        self.assertEqual(offenders, [])

    def test_openai_protocol_code_stays_in_openai_plugin_runtime(self) -> None:
        allowed = Path("plugins/provider.openai/openai_provider.py")
        endpoint_literal = "api." + "openai.com/v1/responses"
        constant_literal = "OPENAI_" + "RESPONSES_URL"
        offenders = []
        for path in sorted(PROJECT_ROOT.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            relative = path.relative_to(PROJECT_ROOT)
            if relative.parts[0] == "tests":
                continue
            if relative == allowed:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            if endpoint_literal in text or constant_literal in text:
                offenders.append(str(relative))

        self.assertEqual(offenders, [])

    def test_openai_runtime_does_not_use_custom_base_url_setting(self) -> None:
        runtime_path = PROJECT_ROOT / "plugins" / "provider.openai" / "openai_provider.py"
        text = runtime_path.read_text(encoding="utf-8")

        self.assertNotIn("base_url", text)

    def test_openai_runtime_does_not_add_http_or_web_shell_model_surface(self) -> None:
        route_terms = ("openai", "model-infer", "model_infer", "model/infer")
        offenders = []
        for root in (PACKAGE_ROOT / "surfaces" / "http", PROJECT_ROOT / "shell" / "web"):
            if not root.exists():
                continue
            for path in sorted(root.rglob("*")):
                if not path.is_file() or "__pycache__" in path.parts:
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore").lower()
                if any(term in text for term in route_terms):
                    offenders.append(str(path.relative_to(PROJECT_ROOT)))

        self.assertEqual(offenders, [])
```

- [ ] **Step 2: Run architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture.OfficialModelProviderRuntimeArchitectureTests tests.test_architecture.ModelInferenceArchitectureTests -v
```

Expected: PASS.

- [ ] **Step 3: Commit Task 5**

```bash
git add tests/test_architecture.py
git commit -m "Guard OpenAI provider runtime boundaries"
```

## Task 6: Final Verification

**Files:**

- No planned source changes.

- [ ] **Step 1: Run focused suites**

Run:

```bash
.venv/bin/python -m unittest tests.test_openai_provider_runtime tests.test_model_inference_scoped_authority tests.test_model_inference_invocation_events tests.test_runtime_connection_context -v
```

Expected: PASS.

- [ ] **Step 2: Run architecture and metadata suites**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture tests.test_project_metadata -v
```

Expected: PASS.

- [ ] **Step 3: Run ruff and whitespace checks**

Run:

```bash
.venv/bin/python -m ruff check branespace tests
.venv/bin/python -m ruff format --check branespace tests
git diff --check
```

Expected:

```text
All checks passed!
```

`ruff format --check` exits 0 with a message ending in
`files already formatted`, and `git diff --check` prints no output.

- [ ] **Step 4: Run full test suite**

Run:

```bash
.venv/bin/python -m unittest -q
```

Expected: PASS.

- [ ] **Step 5: Dispatch final review**

Use a read-only final reviewer with this brief:

```text
Review the OpenAI direct HTTP provider runtime implementation against ADR-081.
Focus on: provider runtime is plugin-local; no provider SDK or third-party
HTTP client dependency was added; no custom base_url behavior exists; no
HTTP/Web Shell model route exists; OpenAI calls require scoped authority,
started model invocation facts, provider-owned default connection, and api_key
secret resolution through ProviderInvocationContext; tests use fake HTTP only;
raw provider JSON, prompt text, output text, secret refs, and secret values are
not persisted in events or traces. Return findings first with file/line refs,
or state no findings.
```

- [ ] **Step 6: Final status**

Run:

```bash
git status --short --branch
git log --oneline -12
```

Expected: clean worktree on the implementation branch.
