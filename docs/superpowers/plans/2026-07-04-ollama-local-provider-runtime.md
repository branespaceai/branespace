# Ollama Local Provider Runtime Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the first strict local-only Ollama model provider runtime through the existing plugin, connection, authority, trusted local invocation, and metadata-only event substrate.

**Architecture:** Keep Ollama protocol mapping inside `plugins/provider.ollama`; keep the kernel, data layer, app-service invocation path, HTTP surface, shell, and generic provider runtime loader provider-agnostic. The first slice uses a no-secret default runtime connection, exact model authority, stdlib direct HTTP to loopback `/api/generate`, deterministic fake-HTTP tests, and no model catalog, routing, daemon management, Web Shell, or chat behavior.

**Tech Stack:** Python 3.14, unittest, existing app-service plugin lifecycle/runtime loading, existing connection onboarding/default service, existing trusted local model authority/invocation commands, Python standard-library `urllib.request`, ruff.

---

## Source Documents

Read before implementing:

- `docs/superpowers/specs/2026-07-04-ollama-local-provider-runtime-boundary-design.md`
- `docs/adr/ADR-081-official-model-provider-runtime-boundary.md`
- `docs/adr/ADR-082-trusted-local-model-invocation-boundary.md`
- `docs/adr/ADR-083-trusted-local-model-authority-command-boundary.md`
- `docs/adr/ADR-084-local-model-caller-plugin-boundary.md`
- `docs/adr/ADR-085-trusted-local-openai-smoke-path-boundary.md`
- `plugins/provider.ollama/plugin.json`
- `plugins/provider.openai/openai_provider.py`
- `tests/test_openai_provider_runtime.py`
- `branespace/app/services/runtime_connection_context/queries.py`

Official Ollama references checked during the design pass:

- `https://docs.ollama.com/api/introduction`
- `https://docs.ollama.com/api/generate`
- `https://docs.ollama.com/api/authentication`

Use the native local Ollama generate API:

```text
POST http://localhost:11434/api/generate
```

with `stream: false`.

## Scope

Implement:

- ADR-086 documenting the strict local Ollama runtime boundary.
- `plugins/provider.ollama/ollama_provider.py` as the provider-local runtime module.
- `plugins/provider.ollama/plugin.json` runtime entrypoint, `model.infer` capability, and closed connection settings schema for:
  - `base_url`
  - `temperature`
  - `top_p`
- Deterministic unit tests for:
  - runtime registration and authority metadata;
  - request payload mapping;
  - local base URL normalization and rejection;
  - response translation and sanitized failures.
- Deterministic full-path smoke test using:
  - real source-only local model caller manifest;
  - real Ollama provider runtime;
  - no-secret connection onboarding with `set_default=True`;
  - exact model authority grant;
  - trusted local model inference command/app service;
  - fake Ollama HTTP response;
  - metadata-only durable invocation events.
- Architecture guards proving the Ollama runtime remains provider-local and local-only.

Do not implement:

- chat, conversations, messages, assistant identity, memory, agents, artifacts, or generated apps;
- model pull, create, copy, delete, tag listing, catalog discovery, defaults, ranking, or routing;
- Ollama daemon startup, shutdown, health checks, or process supervision;
- LAN, user-owned remote runtime, Ollama Cloud, or OpenAI-compatible Ollama endpoint support;
- API keys, secret requirements, environment-variable reads, or `.env` reads for Ollama;
- HTTP or Web Shell invocation routes;
- streaming output, tool calls, multimodal input, embeddings, semantic search, or cost accounting;
- third-party Ollama SDK, `requests`, `httpx`, subprocess calls, or new dependencies.

## File Structure

Create:

- `docs/adr/ADR-086-ollama-local-provider-runtime-boundary.md`
  - Accepted decision record for strict local-only Ollama runtime behavior.
- `plugins/provider.ollama/ollama_provider.py`
  - Provider-local runtime entrypoint, registration, request mapping, loopback URL validation, direct HTTP, response translation, and sanitized errors.
- `tests/test_ollama_provider_runtime.py`
  - Deterministic tests for provider registration, mapping, local-only URL policy, full trusted local smoke path, and metadata-only event boundaries.

Modify:

- `plugins/provider.ollama/plugin.json`
  - Add runtime entrypoint, provided `model.infer` capability, and connection settings properties.
- `tests/test_architecture.py`
  - Move Ollama out of the source-only connection manifest guard.
  - Add targeted guards for provider-local runtime ownership, no third-party/client/subprocess dependencies, no cloud/LAN URLs, and real local caller smoke-path usage.

Do not modify:

- `branespace/kernel/**`
- `branespace/data_layer/**`
- `branespace/surfaces/http/**`
- `shell/web/**`
- `plugins/core.local_model_caller/**`
- migrations
- `pyproject.toml`

## Constants

Use these exact ids:

```python
LOCAL_MODEL_CALLER_PLUGIN_ID = "ai.branespace.core.local_model_caller"
OLLAMA_PLUGIN_ID = "ai.branespace.provider.ollama"
OLLAMA_PROVIDER_ID = "ai.branespace.provider.ollama.local"
OLLAMA_CONNECTION_TYPE_ID = "ai.branespace.provider.ollama.connection.runtime"
OLLAMA_PROVIDER_CLASS = "local_runtime"
OLLAMA_DATA_EGRESS_CLASS = "local_process"
OLLAMA_DEFAULT_BASE_URL = "http://localhost:11434/api"
OLLAMA_GENERATE_TIMEOUT_SECONDS = 30
OLLAMA_TEST_MODEL_ID = "llama3.2:test"
```

`OLLAMA_TEST_MODEL_ID` is a deterministic test string. It must not imply a model catalog, model default, model pull, or local daemon availability guarantee.

## Task 1: ADR-086 Boundary

**Files:**

- Create: `docs/adr/ADR-086-ollama-local-provider-runtime-boundary.md`

- [ ] **Step 1: Verify ADR-086 is absent**

Run:

```bash
test ! -f docs/adr/ADR-086-ollama-local-provider-runtime-boundary.md
```

Expected: exit code `0`.

- [ ] **Step 2: Add ADR-086**

Create `docs/adr/ADR-086-ollama-local-provider-runtime-boundary.md`:

```markdown
# ADR-086: Ollama Local Provider Runtime Boundary

Date: 2026-07-04

## Status

Accepted

## Context

ADR-071 accepted `model.infer` as the provider-agnostic model inference
capability. ADR-073 accepted the first text-only request and response
contracts. ADR-079 accepted exact provider/model scoped authority. ADR-080
accepted metadata-only durable model invocation facts. ADR-081 accepted the
official provider runtime boundary. ADR-082 and ADR-083 accepted trusted local
model invocation and authority commands. ADR-084 accepted the source-only
first-party local model caller plugin. ADR-085 proved the production-shaped
OpenAI cloud smoke path through the real caller, provider, connection, secret,
authority, and event substrate.

The next provider boundary should prove local-first model execution without a
cloud API key or a provider SDK. Ollama is the narrowest useful candidate
because it exposes a local HTTP API on loopback and is commonly used for
privacy-sensitive or cost-sensitive local models.

## Problem Statement

branespace needs a deterministic first local model provider runtime that
preserves plugin, connection, authority, and event boundaries.

The runtime must answer this narrow question:

```text
How can an approved local caller invoke a selected local Ollama model through
the existing model.infer substrate?
```

It must not answer broader questions about model catalogs, model pulls,
remote local-network nodes, Ollama Cloud, chat, agents, routing, Web Shell
invocation, or conversation branes.

## Decision

Add a strict local-only Ollama provider runtime:

```text
provider plugin id: ai.branespace.provider.ollama
provider id: ai.branespace.provider.ollama.local
provider class: local_runtime
data egress class: local_process
connection type id: ai.branespace.provider.ollama.connection.runtime
```

The provider runtime registers `model.infer`, declares model inference
authority metadata, resolves its own default runtime connection through
`ProviderInvocationContext`, and calls native Ollama `POST /api/generate`
using Python standard-library HTTP.

The connection type has no required secrets. It may contain provider-owned
non-secret runtime settings:

```text
base_url
temperature
top_p
```

The default base URL is:

```text
http://localhost:11434/api
```

The first slice accepts only loopback HTTP API roots:

```text
http://localhost:<port>
http://localhost:<port>/
http://localhost:<port>/api
http://127.0.0.1:<port>
http://127.0.0.1:<port>/
http://127.0.0.1:<port>/api
http://[::1]:<port>
http://[::1]:<port>/
http://[::1]:<port>/api
```

It rejects non-HTTP schemes, non-loopback hosts, URL userinfo, query strings,
fragments, paths other than empty `/` `/api`, and `https://ollama.com/api`.

The provider maps `model.infer.request.v1` to non-streaming Ollama generate:

```json
{
  "model": "<selected model id>",
  "prompt": "<joined text input>",
  "stream": false
}
```

`generation.max_output_tokens` maps to `options.num_predict`. Connection
`temperature` and `top_p` map to Ollama `options` when present and valid.

The provider maps one non-streaming response object with a non-empty
`response` string to `model.infer.response.v1`. It does not expose raw Ollama
JSON, timings, token counts, thinking output, logprobs, or raw diagnostics.

## Consequences

This creates the first local model execution path while keeping the model
inference substrate provider-agnostic.

Connection setup does not grant authority. A caller still needs exact
authority for caller plugin id, provider id, provider class, model id, data
egress class, and connection type id.

Automated tests use fake HTTP and no real Ollama daemon. A live local smoke
run is optional, host-dependent, and outside the required suite.

## Non-Goals

This ADR does not add model pulls, model listing, model defaults, provider
routing, LAN runtime support, Ollama Cloud, OpenAI-compatible Ollama endpoints,
API keys, environment-variable reads, `.env` reads, HTTP/Web Shell invocation,
chat, conversations, assistant identity, memory, agents, artifacts, streaming,
tool calls, multimodal input, embeddings, semantic search, or cost accounting.

## Manual Live Smoke Recipe

A local operator can run a manual smoke only after installing and running
Ollama outside branespace and making the selected model available outside
branespace.

The sequence is:

```text
branespace init
install, enable, and activate ai.branespace.core.local_model_caller
install, enable, and activate ai.branespace.provider.ollama
onboard an ai.branespace.provider.ollama.connection.runtime connection with no secrets
set that connection as the global default for the Ollama connection type
grant exact model.infer authority for caller/provider/model
invoke trusted local model inference with explicit caller/provider/model/input
```

The manual recipe remains explicit: no implicit provider default, no implicit
model default, no model pull, and no daemon management.
```

- [ ] **Step 3: Verify docs formatting**

Run:

```bash
git add --intent-to-add docs/adr/ADR-086-ollama-local-provider-runtime-boundary.md
git diff --check -- docs/adr/ADR-086-ollama-local-provider-runtime-boundary.md
```

Expected: no output, exit code `0`.

- [ ] **Step 4: Commit ADR-086**

Run:

```bash
git add docs/adr/ADR-086-ollama-local-provider-runtime-boundary.md
git commit -m "Accept Ollama local provider runtime boundary"
```

Expected: commit succeeds.

## Task 2: Manifest And Runtime Registration Contract

**Files:**

- Create: `tests/test_ollama_provider_runtime.py`
- Create: `plugins/provider.ollama/ollama_provider.py`
- Modify: `plugins/provider.ollama/plugin.json`

- [ ] **Step 1: Add failing runtime registration and manifest tests**

Create `tests/test_ollama_provider_runtime.py` with this initial content:

```python
from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from branespace.app.services.plugin_runtime import load_plugin_runtime_providers
from branespace.app.services.plugins.commands import activate_plugin, enable_plugin, install_plugin
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.permissions import RiskClass
from tests.test_connection_commands import PLUGIN_SOURCE_ROOTS, initialized_home

OLLAMA_PLUGIN_ID = "ai.branespace.provider.ollama"
OLLAMA_PROVIDER_ID = "ai.branespace.provider.ollama.local"
OLLAMA_CONNECTION_TYPE_ID = "ai.branespace.provider.ollama.connection.runtime"
OLLAMA_PROVIDER_MODULE_PATH = PLUGIN_SOURCE_ROOTS[0] / "provider.ollama" / "ollama_provider.py"


class OllamaProviderRuntimeTests(unittest.TestCase):
    def test_ollama_manifest_declares_runtime_entrypoint_capability_and_settings(self) -> None:
        manifest_path = PLUGIN_SOURCE_ROOTS[0] / "provider.ollama" / "plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

        self.assertEqual(manifest["id"], OLLAMA_PLUGIN_ID)
        self.assertEqual(manifest["entrypoints"], {"python": "ollama_provider:register"})
        self.assertEqual(
            manifest["capabilities"],
            {
                "provides": [{"name": MODEL_INFER_CAPABILITY_NAME, "risk_class": "high"}],
                "requires": [],
            },
        )
        self.assertEqual(manifest["settings_schema"], {})
        self.assertEqual(len(manifest["connection_types"]), 1)
        connection_type = manifest["connection_types"][0]
        self.assertEqual(connection_type["id"], OLLAMA_CONNECTION_TYPE_ID)
        self.assertEqual(connection_type["secret_requirements"], {})
        self.assertEqual(connection_type["advertised_roles"], ["model.infer"])
        self.assertTrue(connection_type["default_recommended"])
        self.assertEqual(
            connection_type["settings_schema"],
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "base_url": {"type": "string"},
                    "temperature": {"type": "number"},
                    "top_p": {"type": "number"},
                },
                "required": [],
            },
        )

    def test_ollama_runtime_registers_model_provider_handler_and_authority(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_ollama_plugin(app_home)

            runtime = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            )

        provider = next(
            descriptor
            for descriptor in runtime.active_capabilities.descriptors()
            if descriptor.provider_id == OLLAMA_PROVIDER_ID
        )
        handler = next(
            handler for handler in runtime.provider_handlers if handler.provider_id == OLLAMA_PROVIDER_ID
        )
        authority = next(
            authority
            for authority in runtime.model_inference_authorities
            if authority.provider_id == OLLAMA_PROVIDER_ID
        )
        self.assertEqual(provider.provider_plugin_id, OLLAMA_PLUGIN_ID)
        self.assertEqual(provider.capability_name, MODEL_INFER_CAPABILITY_NAME)
        self.assertIs(provider.risk_class, RiskClass.HIGH)
        self.assertTrue(handler.accepts_context)
        self.assertEqual(authority.provider_plugin_id, OLLAMA_PLUGIN_ID)
        self.assertEqual(authority.provider_class, "local_runtime")
        self.assertEqual(authority.data_egress_class, "local_process")
        self.assertEqual(authority.connection_type_id, OLLAMA_CONNECTION_TYPE_ID)


def activate_ollama_plugin(app_home: Path) -> None:
    install_plugin(
        home=app_home,
        plugin_id=OLLAMA_PLUGIN_ID,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    enable_plugin(
        home=app_home,
        plugin_id=OLLAMA_PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    activate_plugin(
        home=app_home,
        plugin_id=OLLAMA_PLUGIN_ID,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def load_ollama_provider_module():
    spec = importlib.util.spec_from_file_location("ollama_provider_runtime_test", OLLAMA_PROVIDER_MODULE_PATH)
    if spec is None or spec.loader is None:
        raise AssertionError("Ollama provider module spec must load")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the new tests to verify they fail**

Run:

```bash
.venv/bin/python -m unittest tests.test_ollama_provider_runtime -q
```

Expected: fails because `plugins/provider.ollama/plugin.json` has no runtime entrypoint/capability/settings properties and `plugins/provider.ollama/ollama_provider.py` is absent.

- [ ] **Step 3: Update the Ollama manifest**

Replace `plugins/provider.ollama/plugin.json` with:

```json
{
  "id": "ai.branespace.provider.ollama",
  "name": "Ollama Provider",
  "version": "0.1.0",
  "type": "provider",
  "entrypoints": {
    "python": "ollama_provider:register"
  },
  "capabilities": {
    "provides": [
      {
        "name": "model.infer",
        "risk_class": "high"
      }
    ],
    "requires": []
  },
  "brane_types": [],
  "relation_types": [],
  "event_types": [],
  "projections": [],
  "streams": [],
  "migrations": [],
  "settings_schema": {},
  "connection_types": [
    {
      "id": "ai.branespace.provider.ollama.connection.runtime",
      "display_name": "Ollama",
      "aliases": [
        "ollama"
      ],
      "settings_schema": {
        "type": "object",
        "additionalProperties": false,
        "properties": {
          "base_url": {
            "type": "string"
          },
          "temperature": {
            "type": "number"
          },
          "top_p": {
            "type": "number"
          }
        },
        "required": []
      },
      "secret_requirements": {},
      "advertised_roles": [
        "model.infer"
      ],
      "default_recommended": true
    }
  ]
}
```

- [ ] **Step 4: Add minimal runtime registration**

Create `plugins/provider.ollama/ollama_provider.py`:

```python
from __future__ import annotations

from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME

OLLAMA_PLUGIN_ID = "ai.branespace.provider.ollama"
OLLAMA_PROVIDER_ID = "ai.branespace.provider.ollama.local"
OLLAMA_CONNECTION_TYPE_ID = "ai.branespace.provider.ollama.connection.runtime"
OLLAMA_PROVIDER_CLASS = "local_runtime"
OLLAMA_DATA_EGRESS_CLASS = "local_process"


class OllamaProviderRuntimeError(RuntimeError):
    """Raised for sanitized Ollama provider runtime failures."""


def handle_model_infer(request, context):
    raise OllamaProviderRuntimeError("provider runtime unavailable")


def register(context) -> None:
    context.provide_capability(
        provider_id=OLLAMA_PROVIDER_ID,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        risk_class="high",
        handler=handle_model_infer,
    )
    context.declare_model_inference_authority(
        provider_id=OLLAMA_PROVIDER_ID,
        provider_class=OLLAMA_PROVIDER_CLASS,
        data_egress_class=OLLAMA_DATA_EGRESS_CLASS,
        connection_type_id=OLLAMA_CONNECTION_TYPE_ID,
    )
```

- [ ] **Step 5: Run the new tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_ollama_provider_runtime -q
```

Expected: `OK`.

- [ ] **Step 6: Commit runtime registration contract**

Run:

```bash
git add plugins/provider.ollama/plugin.json plugins/provider.ollama/ollama_provider.py tests/test_ollama_provider_runtime.py
git commit -m "Declare Ollama local provider runtime contract"
```

Expected: commit succeeds.

## Task 3: Request Mapping, Response Mapping, And Local URL Policy

**Files:**

- Modify: `tests/test_ollama_provider_runtime.py`
- Modify: `plugins/provider.ollama/ollama_provider.py`

- [ ] **Step 1: Add failing unit tests for mapping and URL policy**

Add these imports to `tests/test_ollama_provider_runtime.py`:

```python
import urllib.request
from typing import Any
```

Add these test methods to `OllamaProviderRuntimeTests`:

```python
    def test_ollama_request_payload_maps_text_model_generation_and_connection_options(self) -> None:
        module = load_ollama_provider_module()
        model_request = module.ModelInferenceRequest.from_payload(
            model_request_payload(
                input_text=("hello", "local model"),
                model_id="llama3.2:test",
                max_output_tokens=42,
            )
        )

        payload = module._ollama_request_payload(
            model_request,
            settings={"temperature": 0.2, "top_p": 0.9},
        )

        self.assertEqual(
            payload,
            {
                "model": "llama3.2:test",
                "prompt": "hello\n\nlocal model",
                "stream": False,
                "options": {
                    "num_predict": 42,
                    "temperature": 0.2,
                    "top_p": 0.9,
                },
            },
        )

    def test_ollama_request_payload_omits_options_when_not_supplied(self) -> None:
        module = load_ollama_provider_module()
        model_request = module.ModelInferenceRequest.from_payload(
            model_request_payload(input_text=("hello",), model_id="llama3.2:test")
        )

        payload = module._ollama_request_payload(model_request, settings={})

        self.assertEqual(
            payload,
            {
                "model": "llama3.2:test",
                "prompt": "hello",
                "stream": False,
            },
        )

    def test_ollama_request_payload_rejects_invalid_numeric_connection_options(self) -> None:
        module = load_ollama_provider_module()
        model_request = module.ModelInferenceRequest.from_payload(
            model_request_payload(input_text=("hello",), model_id="llama3.2:test")
        )

        invalid_settings = (
            {"temperature": -0.01},
            {"temperature": 2.01},
            {"top_p": 0.0},
            {"top_p": 1.01},
        )
        for settings in invalid_settings:
            with self.subTest(settings=settings):
                with self.assertRaisesRegex(module.OllamaProviderRuntimeError, "invalid provider option"):
                    module._ollama_request_payload(model_request, settings=settings)

    def test_ollama_base_url_normalization_accepts_loopback_api_roots(self) -> None:
        module = load_ollama_provider_module()
        accepted = {
            None: "http://localhost:11434/api",
            "http://localhost:11434": "http://localhost:11434/api",
            "http://localhost:11434/": "http://localhost:11434/api",
            "http://localhost:11434/api": "http://localhost:11434/api",
            "http://127.0.0.1:11434": "http://127.0.0.1:11434/api",
            "http://127.0.0.1:11434/": "http://127.0.0.1:11434/api",
            "http://127.0.0.1:11434/api": "http://127.0.0.1:11434/api",
            "http://[::1]:11434": "http://[::1]:11434/api",
            "http://[::1]:11434/": "http://[::1]:11434/api",
            "http://[::1]:11434/api": "http://[::1]:11434/api",
        }

        for raw_url, expected in accepted.items():
            with self.subTest(raw_url=raw_url):
                settings = {} if raw_url is None else {"base_url": raw_url}
                self.assertEqual(module._ollama_base_url(settings), expected)

    def test_ollama_base_url_rejects_cloud_remote_and_ambiguous_urls(self) -> None:
        module = load_ollama_provider_module()
        rejected = (
            "https://ollama.com/api",
            "https://localhost:11434/api",
            "http://ollama.com/api",
            "http://localhost/api",
            "http://127.0.0.1/api",
            "http://[::1]/api",
            "http://192.168.1.10:11434/api",
            "http://10.0.0.2:11434/api",
            "http://example.test:11434/api",
            "http://user:pass@localhost:11434/api",
            "http://localhost:11434/api/generate",
            "http://localhost:11434/api?x=1",
            "http://localhost:11434/api#fragment",
        )

        for raw_url in rejected:
            with self.subTest(raw_url=raw_url):
                with self.assertRaisesRegex(module.OllamaProviderRuntimeError, "invalid local Ollama base URL"):
                    module._ollama_base_url({"base_url": raw_url})

    def test_ollama_response_mapping_returns_model_infer_response(self) -> None:
        module = load_ollama_provider_module()

        response = module._model_response_from_ollama_response({"response": "local answer"})

        self.assertEqual(
            response,
            {
                "schema_version": 1,
                "output": [{"type": "text", "text": "local answer"}],
                "stop_reason": "complete",
                "usage": {},
                "provider_trace": {
                    "provider_id": OLLAMA_PROVIDER_ID,
                    "provider_plugin_id": OLLAMA_PLUGIN_ID,
                    "request_schema": "model.infer.request.v1",
                    "response_schema": "model.infer.response.v1",
                },
            },
        )

    def test_ollama_response_mapping_rejects_missing_or_empty_text(self) -> None:
        module = load_ollama_provider_module()

        for provider_response in ({}, {"response": ""}, {"response": ["not text"]}):
            with self.subTest(provider_response=provider_response):
                with self.assertRaisesRegex(module.OllamaProviderRuntimeError, "provider response contained no output text"):
                    module._model_response_from_ollama_response(provider_response)
```

Add this helper near the bottom of `tests/test_ollama_provider_runtime.py`:

```python
def model_request_payload(
    *,
    input_text: tuple[str, ...],
    model_id: str,
    max_output_tokens: int | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "schema_version": 1,
        "input": [{"type": "text", "text": text} for text in input_text],
        "model": {"requested_model_id": model_id},
    }
    if max_output_tokens is not None:
        payload["generation"] = {"max_output_tokens": max_output_tokens}
    return payload
```

- [ ] **Step 2: Run the focused tests to verify they fail**

Run:

```bash
.venv/bin/python -m unittest tests.test_ollama_provider_runtime -q
```

Expected: fails because `_ollama_request_payload`, `_ollama_base_url`, `_model_response_from_ollama_response`, and imported model inference contract symbols are not implemented.

- [ ] **Step 3: Replace the minimal Ollama runtime with mapping and URL policy**

Replace `plugins/provider.ollama/ollama_provider.py` with:

```python
from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.parse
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

OLLAMA_PLUGIN_ID = "ai.branespace.provider.ollama"
OLLAMA_PROVIDER_ID = "ai.branespace.provider.ollama.local"
OLLAMA_CONNECTION_TYPE_ID = "ai.branespace.provider.ollama.connection.runtime"
OLLAMA_PROVIDER_CLASS = "local_runtime"
OLLAMA_DATA_EGRESS_CLASS = "local_process"
OLLAMA_DEFAULT_BASE_URL = "http://localhost:11434/api"
OLLAMA_GENERATE_TIMEOUT_SECONDS = 30
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class OllamaProviderRuntimeError(RuntimeError):
    """Raised for sanitized Ollama provider runtime failures."""


def handle_model_infer(request, context):
    connection = context.require_default_connection(OLLAMA_CONNECTION_TYPE_ID)
    base_url = _ollama_base_url(connection.settings)
    model_request = ModelInferenceRequest.from_payload(request.payload)
    provider_payload = _ollama_request_payload(model_request, settings=connection.settings)
    provider_response = _post_ollama_json(
        url=f"{base_url}/generate",
        payload=provider_payload,
        timeout=OLLAMA_GENERATE_TIMEOUT_SECONDS,
    )
    return _model_response_from_ollama_response(provider_response)


def _ollama_request_payload(
    model_request: ModelInferenceRequest,
    *,
    settings: Mapping[str, Any],
) -> dict[str, object]:
    model_id = selected_model_id(model_request.payload)
    if model_id is None:
        raise OllamaProviderRuntimeError("selected model id is unavailable")
    payload: dict[str, object] = {
        "model": model_id,
        "prompt": "\n\n".join(model_request.text_inputs),
        "stream": False,
    }
    options: dict[str, object] = {}
    generation = model_request.payload.get("generation")
    if isinstance(generation, Mapping) and "max_output_tokens" in generation:
        options["num_predict"] = generation["max_output_tokens"]
    if "temperature" in settings:
        options["temperature"] = _bounded_number_option(
            settings["temperature"],
            option_name="temperature",
            minimum=0.0,
            maximum=2.0,
            include_minimum=True,
            include_maximum=True,
        )
    if "top_p" in settings:
        options["top_p"] = _bounded_number_option(
            settings["top_p"],
            option_name="top_p",
            minimum=0.0,
            maximum=1.0,
            include_minimum=False,
            include_maximum=True,
        )
    if options:
        payload["options"] = options
    return payload


def _bounded_number_option(
    value: object,
    *,
    option_name: str,
    minimum: float,
    maximum: float,
    include_minimum: bool,
    include_maximum: bool,
) -> int | float:
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise OllamaProviderRuntimeError("invalid provider option")
    below_minimum = value < minimum if include_minimum else value <= minimum
    above_maximum = value > maximum if include_maximum else value >= maximum
    if below_minimum or above_maximum:
        raise OllamaProviderRuntimeError("invalid provider option")
    return value


def _ollama_base_url(settings: Mapping[str, Any]) -> str:
    raw_base_url = settings.get("base_url", OLLAMA_DEFAULT_BASE_URL)
    if not isinstance(raw_base_url, str) or not raw_base_url:
        raise OllamaProviderRuntimeError("invalid local Ollama base URL")
    parsed = urllib.parse.urlsplit(raw_base_url)
    try:
        parsed_port = parsed.port
    except ValueError as exc:
        raise OllamaProviderRuntimeError("invalid local Ollama base URL") from exc
    if parsed.scheme != "http":
        raise OllamaProviderRuntimeError("invalid local Ollama base URL")
    if parsed.username is not None or parsed.password is not None:
        raise OllamaProviderRuntimeError("invalid local Ollama base URL")
    if parsed.hostname not in _LOOPBACK_HOSTS:
        raise OllamaProviderRuntimeError("invalid local Ollama base URL")
    if parsed_port is None:
        raise OllamaProviderRuntimeError("invalid local Ollama base URL")
    if parsed.query or parsed.fragment:
        raise OllamaProviderRuntimeError("invalid local Ollama base URL")
    if parsed.path not in ("", "/", "/api"):
        raise OllamaProviderRuntimeError("invalid local Ollama base URL")

    path = "/api"
    host = parsed.hostname
    if host == "::1":
        netloc = f"[::1]:{parsed_port}"
    else:
        netloc = parsed.netloc
    return urllib.parse.urlunsplit(("http", netloc, path, "", ""))


def _post_ollama_json(
    *,
    url: str,
    payload: Mapping[str, object],
    timeout: int,
) -> Mapping[str, object]:
    request = urllib.request.Request(
        url,
        data=json.dumps(dict(payload), separators=(",", ":")).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw_body = response.read()
    except TimeoutError as exc:
        raise OllamaProviderRuntimeError("provider timeout") from exc
    except urllib.error.HTTPError as exc:
        raise OllamaProviderRuntimeError("provider HTTP failure") from exc
    except urllib.error.URLError as exc:
        raise OllamaProviderRuntimeError("provider network failure") from exc
    except http.client.HTTPException as exc:
        raise OllamaProviderRuntimeError("provider network failure") from exc
    except OSError as exc:
        raise OllamaProviderRuntimeError("provider network failure") from exc

    try:
        decoded = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OllamaProviderRuntimeError("provider returned invalid JSON") from exc
    if not isinstance(decoded, Mapping):
        raise OllamaProviderRuntimeError("provider response was not an object")
    return decoded


def _model_response_from_ollama_response(response: Mapping[str, object]) -> Mapping[str, object]:
    text = response.get("response")
    if not isinstance(text, str) or not text:
        raise OllamaProviderRuntimeError("provider response contained no output text")
    payload = {
        "schema_version": 1,
        "output": [{"type": "text", "text": text}],
        "stop_reason": "complete",
        "usage": {},
        "provider_trace": {
            "provider_id": OLLAMA_PROVIDER_ID,
            "provider_plugin_id": OLLAMA_PLUGIN_ID,
            "request_schema": MODEL_INFER_REQUEST_SCHEMA_ID,
            "response_schema": MODEL_INFER_RESPONSE_SCHEMA_ID,
        },
    }
    try:
        return ModelInferenceResponse.from_payload(payload).payload
    except ModelInferenceContractValidationError as exc:
        raise OllamaProviderRuntimeError("provider response translation failed") from exc


def register(context) -> None:
    context.provide_capability(
        provider_id=OLLAMA_PROVIDER_ID,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        risk_class="high",
        handler=handle_model_infer,
    )
    context.declare_model_inference_authority(
        provider_id=OLLAMA_PROVIDER_ID,
        provider_class=OLLAMA_PROVIDER_CLASS,
        data_egress_class=OLLAMA_DATA_EGRESS_CLASS,
        connection_type_id=OLLAMA_CONNECTION_TYPE_ID,
    )
```

- [ ] **Step 4: Run the focused tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_ollama_provider_runtime -q
```

Expected: `OK`.

- [ ] **Step 5: Commit mapping and local URL policy**

Run:

```bash
git add plugins/provider.ollama/ollama_provider.py tests/test_ollama_provider_runtime.py
git commit -m "Implement Ollama local provider mapping"
```

Expected: commit succeeds.

## Task 4: Deterministic Trusted Local Ollama Smoke Path

**Files:**

- Modify: `tests/test_ollama_provider_runtime.py`

- [ ] **Step 1: Add failing smoke-path tests and fake HTTP helpers**

Add these imports to `tests/test_ollama_provider_runtime.py`:

```python
from collections.abc import Mapping
from contextlib import closing

from branespace.app.services.connections import onboard_connection
from branespace.app.services.model_inference import (
    grant_model_inference_authority,
    invoke_local_model_inference,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.kernel.domain.events import Event
from branespace.kernel.domain.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from branespace.kernel.domain.secrets import SecretRef, SecretValue
from branespace.kernel.ports.secrets import SecretNotFound
from tests.test_local_model_caller_plugin import LOCAL_MODEL_CALLER_PLUGIN_ID
```

Add this test method to `OllamaProviderRuntimeTests`:

```python
    def test_local_model_caller_ollama_smoke_path_uses_connection_authority_and_events(
        self,
    ) -> None:
        fake_http = RecordingOllamaHTTP({"response": "Ollama smoke response."})
        original_urlopen = urllib.request.urlopen
        urllib.request.urlopen = fake_http
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                app_home = initialized_home(tmpdir)
                vault = FailingVault()
                activate_ollama_plugin(app_home)
                activate_local_model_caller(app_home)

                onboarded = onboard_connection(
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    connection_type_id=OLLAMA_CONNECTION_TYPE_ID,
                    display_name="Local Ollama",
                    settings={
                        "base_url": "http://localhost:11434",
                        "temperature": 0.25,
                        "top_p": 0.95,
                    },
                    secret_values={},
                    explicit_secret_refs={},
                    set_default=True,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    actor_id="test-user",
                    vault=vault,
                )
                authority = grant_model_inference_authority(
                    home=app_home,
                    caller_plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
                    provider_id=OLLAMA_PROVIDER_ID,
                    model_id="llama3.2:test",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    actor_id="test-user",
                )

                result = invoke_local_model_inference(
                    home=app_home,
                    caller_plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
                    provider_id=OLLAMA_PROVIDER_ID,
                    model_id="llama3.2:test",
                    input_text="Hello local Ollama",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    vault=vault,
                )
                events = model_invocation_events(app_home)
        finally:
            urllib.request.urlopen = original_urlopen

        self.assertEqual(onboarded.connection_type_id, OLLAMA_CONNECTION_TYPE_ID)
        self.assertEqual(onboarded.declaring_plugin_id, OLLAMA_PLUGIN_ID)
        self.assertEqual(onboarded.secret_refs, {})
        self.assertTrue(onboarded.default_set)
        self.assertEqual(vault.calls, [])

        self.assertEqual(authority.status, "active")
        self.assertEqual(authority.caller_plugin_id, LOCAL_MODEL_CALLER_PLUGIN_ID)
        self.assertEqual(authority.provider_id, OLLAMA_PROVIDER_ID)
        self.assertEqual(authority.provider_plugin_id, OLLAMA_PLUGIN_ID)
        self.assertEqual(authority.model_id, "llama3.2:test")

        self.assertEqual(result.invocation_state, "succeeded")
        self.assertEqual(result.caller_plugin_id, LOCAL_MODEL_CALLER_PLUGIN_ID)
        self.assertEqual(result.requested_provider_id, OLLAMA_PROVIDER_ID)
        self.assertEqual(result.selected_provider_id, OLLAMA_PROVIDER_ID)
        self.assertEqual(result.selected_provider_plugin_id, OLLAMA_PLUGIN_ID)
        self.assertEqual(result.selected_model_id, "llama3.2:test")
        self.assertEqual(result.text_outputs, ("Ollama smoke response.",))

        self.assertEqual(len(fake_http.calls), 1)
        call = fake_http.calls[0]
        self.assertEqual(call["url"], "http://localhost:11434/api/generate")
        self.assertEqual(call["timeout"], 30)
        self.assertEqual(call["headers"]["content-type"], "application/json")
        self.assertNotIn("authorization", call["headers"])
        self.assertEqual(
            call["body"],
            {
                "model": "llama3.2:test",
                "prompt": "Hello local Ollama",
                "stream": False,
                "options": {
                    "temperature": 0.25,
                    "top_p": 0.95,
                },
            },
        )

        self.assertEqual(
            [event.event_type for event in events],
            [MODEL_INVOCATION_STARTED_EVENT_TYPE, MODEL_INVOCATION_COMPLETED_EVENT_TYPE],
        )
        for event in events:
            event_text = str(event.payload)
            self.assertFalse(event.payload["payload_persisted"])
            self.assertFalse(event.payload["response_data_persisted"])
            assert_text_does_not_contain(
                self,
                text=event_text,
                forbidden="Hello local Ollama",
                label="prompt text in Ollama invocation event",
            )
            assert_text_does_not_contain(
                self,
                text=event_text,
                forbidden="Ollama smoke response.",
                label="provider output in Ollama invocation event",
            )
```

Add these failure tests:

```python
    def test_ollama_invocation_without_default_connection_fails_before_http(self) -> None:
        fake_http = RecordingOllamaHTTP({"response": "unused"})
        original_urlopen = urllib.request.urlopen
        urllib.request.urlopen = fake_http
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                app_home = initialized_home(tmpdir)
                activate_ollama_plugin(app_home)
                activate_local_model_caller(app_home)
                grant_model_inference_authority(
                    home=app_home,
                    caller_plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
                    provider_id=OLLAMA_PROVIDER_ID,
                    model_id="llama3.2:test",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    actor_id="test-user",
                )

                result = invoke_local_model_inference(
                    home=app_home,
                    caller_plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
                    provider_id=OLLAMA_PROVIDER_ID,
                    model_id="llama3.2:test",
                    input_text="missing default",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    vault=FailingVault(),
                )
                events = model_invocation_events(app_home)
        finally:
            urllib.request.urlopen = original_urlopen

        self.assertEqual(result.invocation_state, "failed")
        self.assertEqual(result.provider_error_reason, "default connection missing")
        self.assertEqual(fake_http.calls, [])
        self.assertEqual(
            [event.event_type for event in events],
            [MODEL_INVOCATION_STARTED_EVENT_TYPE, MODEL_INVOCATION_FAILED_EVENT_TYPE],
        )

    def test_ollama_invalid_base_url_fails_before_http_and_sanitizes_failure(self) -> None:
        fake_http = RecordingOllamaHTTP({"response": "unused"})
        original_urlopen = urllib.request.urlopen
        urllib.request.urlopen = fake_http
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                app_home = initialized_home(tmpdir)
                activate_ollama_plugin(app_home)
                activate_local_model_caller(app_home)
                onboard_connection(
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    connection_type_id=OLLAMA_CONNECTION_TYPE_ID,
                    display_name="Invalid Ollama",
                    settings={"base_url": "https://ollama.com/api"},
                    secret_values={},
                    explicit_secret_refs={},
                    set_default=True,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    actor_id="test-user",
                    vault=FailingVault(),
                )
                grant_model_inference_authority(
                    home=app_home,
                    caller_plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
                    provider_id=OLLAMA_PROVIDER_ID,
                    model_id="llama3.2:test",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    actor_id="test-user",
                )

                result = invoke_local_model_inference(
                    home=app_home,
                    caller_plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
                    provider_id=OLLAMA_PROVIDER_ID,
                    model_id="llama3.2:test",
                    input_text="invalid base url",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    vault=FailingVault(),
                )
        finally:
            urllib.request.urlopen = original_urlopen

        self.assertEqual(result.invocation_state, "failed")
        self.assertEqual(result.provider_error_reason, "invalid local Ollama base URL")
        self.assertEqual(fake_http.calls, [])
        assert_invocation_result_does_not_contain(
            self,
            invocation_result=result,
            forbidden="https://ollama.com/api",
            label="rejected base URL",
        )

    def test_ollama_malformed_provider_response_fails_with_sanitized_error(self) -> None:
        fake_http = RecordingOllamaHTTP({"response": ""})
        original_urlopen = urllib.request.urlopen
        urllib.request.urlopen = fake_http
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                app_home = initialized_home(tmpdir)
                activate_ollama_plugin(app_home)
                activate_local_model_caller(app_home)
                onboard_ollama_default_connection(app_home, settings={})
                grant_model_inference_authority(
                    home=app_home,
                    caller_plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
                    provider_id=OLLAMA_PROVIDER_ID,
                    model_id="llama3.2:test",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    actor_id="test-user",
                )

                result = invoke_local_model_inference(
                    home=app_home,
                    caller_plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
                    provider_id=OLLAMA_PROVIDER_ID,
                    model_id="llama3.2:test",
                    input_text="malformed response",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    vault=FailingVault(),
                )
        finally:
            urllib.request.urlopen = original_urlopen

        self.assertEqual(result.invocation_state, "failed")
        self.assertEqual(
            result.provider_error_reason,
            "provider response contained no output text",
        )
        assert_invocation_result_does_not_contain(
            self,
            invocation_result=result,
            forbidden="malformed response",
            label="prompt text",
        )
```

Add these helpers near the bottom of the file:

```python
def activate_local_model_caller(app_home: Path) -> None:
    install_plugin(
        home=app_home,
        plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    enable_plugin(
        home=app_home,
        plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    activate_plugin(
        home=app_home,
        plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def onboard_ollama_default_connection(app_home: Path, *, settings: dict[str, object]):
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
        vault=FailingVault(),
    )


def model_invocation_events(app_home: Path) -> list[Event]:
    with closing(connect_database(database_path(app_home))) as connection:
        return [
            event
            for event in SQLiteEventStore(connection).list_events()
            if event.event_type
            in {
                MODEL_INVOCATION_STARTED_EVENT_TYPE,
                MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                MODEL_INVOCATION_FAILED_EVENT_TYPE,
            }
        ]


def assert_text_does_not_contain(
    testcase: unittest.TestCase,
    *,
    text: str | None,
    forbidden: str,
    label: str,
) -> None:
    testcase.assertIsNotNone(text, f"{label} should be present for redaction assertion")
    if text is None:
        return
    testcase.assertNotIn(forbidden, text, f"{label} leaked forbidden text")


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


class RecordingOllamaHTTP:
    def __init__(self, response_payload: Mapping[str, object] | object) -> None:
        self._response_payload = response_payload
        self.calls: list[dict[str, object]] = []

    def __call__(self, request, *, timeout: int):
        body = json.loads(request.data.decode("utf-8"))
        headers = {name.lower(): value for name, value in request.header_items()}
        self.calls.append(
            {
                "url": request.full_url,
                "timeout": timeout,
                "headers": headers,
                "body": body,
            }
        )
        return FakeHTTPResponse(self._response_payload)


class FakeHTTPResponse:
    def __init__(self, payload: object) -> None:
        self._payload = payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def read(self) -> bytes:
        return json.dumps(self._payload).encode("utf-8")


class FailingVault:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str | None]] = []

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.calls.append(("store", str(secret_ref), secret_value.reveal()))
        raise AssertionError("Ollama runtime connection must not store secrets")

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.calls.append(("update", str(secret_ref), secret_value.reveal()))
        raise AssertionError("Ollama runtime connection must not update secrets")

    def delete_secret(self, secret_ref: SecretRef) -> None:
        self.calls.append(("delete", str(secret_ref), None))
        raise AssertionError("Ollama runtime connection must not delete secrets")

    def read_secret(self, secret_ref: SecretRef) -> SecretValue:
        self.calls.append(("read", str(secret_ref), None))
        raise SecretNotFound(str(secret_ref))
```

- [ ] **Step 2: Run the focused tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_ollama_provider_runtime -q
```

Expected: `OK`. The runtime implementation from Task 3 should already satisfy these tests.

- [ ] **Step 3: Commit smoke-path tests**

Run:

```bash
git add tests/test_ollama_provider_runtime.py
git commit -m "Prove trusted local Ollama smoke path"
```

Expected: commit succeeds.

## Task 5: Architecture Guards And Full Verification

**Files:**

- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Update the source-only connection manifest guard**

In `tests/test_architecture.py`, remove the `provider.ollama` entry from `test_first_party_connection_type_manifests_remain_source_only`.

The `expected` mapping should retain:

```python
        expected = {
            "provider.anthropic": {
                "id": "ai.branespace.provider.anthropic",
                "connection_type_id": "ai.branespace.provider.anthropic.connection.account",
            },
            "provider.gemini": {
                "id": "ai.branespace.provider.gemini",
                "connection_type_id": "ai.branespace.provider.gemini.connection.account",
            },
            "search.brave": {
                "id": "ai.branespace.search.brave",
                "connection_type_id": "ai.branespace.search.brave.connection.account",
            },
            "channel.slack": {
                "id": "ai.branespace.channel.slack",
                "connection_type_id": "ai.branespace.channel.slack.connection.workspace",
            },
        }
```

- [ ] **Step 2: Add targeted Ollama architecture guards**

Add this test class near `LocalModelCallerArchitectureTests` or another model-provider guard block in `tests/test_architecture.py`:

```python
class OllamaProviderArchitectureTests(unittest.TestCase):
    def test_ollama_provider_runtime_stays_provider_local_and_local_only(self) -> None:
        plugin_dir = PROJECT_ROOT / "plugins" / "provider.ollama"
        plugin_files = sorted(
            str(path.relative_to(plugin_dir))
            for path in plugin_dir.rglob("*")
            if path.is_file() and "__pycache__" not in path.parts
        )
        self.assertEqual(plugin_files, ["ollama_provider.py", "plugin.json"])

        manifest = json.loads((plugin_dir / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["id"], "ai.branespace.provider.ollama")
        self.assertEqual(manifest["entrypoints"], {"python": "ollama_provider:register"})
        self.assertEqual(
            manifest["capabilities"],
            {
                "provides": [{"name": "model.infer", "risk_class": "high"}],
                "requires": [],
            },
        )
        self.assertEqual(manifest["settings_schema"], {})
        self.assertEqual(len(manifest["connection_types"]), 1)
        connection_type = manifest["connection_types"][0]
        self.assertEqual(
            connection_type["id"],
            "ai.branespace.provider.ollama.connection.runtime",
        )
        self.assertEqual(connection_type["secret_requirements"], {})
        self.assertEqual(connection_type["advertised_roles"], ["model.infer"])

        runtime_source = (plugin_dir / "ollama_provider.py").read_text(encoding="utf-8")
        forbidden_runtime_fragments = (
            "import requests",
            "import httpx",
            "import ollama",
            "subprocess",
            "OLLAMA_HOST",
            "OLLAMA_API_KEY",
            "os.environ",
            "https://ollama.com",
            "0.0.0.0",
            "192.168.",
            "10.",
        )
        offenders = [
            fragment for fragment in forbidden_runtime_fragments if fragment in runtime_source
        ]
        self.assertEqual(offenders, [])
        self.assertIn("http://localhost:11434/api", runtime_source)
        self.assertIn("local_process", runtime_source)
        self.assertIn("local_runtime", runtime_source)

    def test_ollama_runtime_identity_stays_out_of_kernel_data_http_and_shell(self) -> None:
        forbidden_roots = (
            PACKAGE_ROOT / "kernel",
            PACKAGE_ROOT / "data_layer",
            PACKAGE_ROOT / "surfaces",
            PROJECT_ROOT / "shell",
        )
        offenders = []
        for root in forbidden_roots:
            if not root.exists():
                continue
            for path in root.rglob("*"):
                if not path.is_file() or path.suffix not in {".py", ".json", ".md", ".ts", ".tsx", ".js"}:
                    continue
                text = path.read_text(encoding="utf-8")
                if (
                    "ai.branespace.provider.ollama.local" in text
                    or "ai.branespace.provider.ollama.connection.runtime" in text
                ):
                    offenders.append(str(path.relative_to(PROJECT_ROOT)))
        self.assertEqual(offenders, [])

    def test_ollama_smoke_path_uses_real_local_model_caller_and_connection_onboarding(self) -> None:
        source = (PROJECT_ROOT / "tests" / "test_ollama_provider_runtime.py").read_text(
            encoding="utf-8"
        )
        self.assertIn("LOCAL_MODEL_CALLER_PLUGIN_ID", source)
        self.assertIn("onboard_connection", source)
        self.assertIn("grant_model_inference_authority", source)
        self.assertIn("invoke_local_model_inference", source)
        self.assertNotIn("write_ollama_caller_fixture", source)
        self.assertNotIn("OLLAMA_CALLER_PLUGIN_ID", source)
        self.assertNotIn("invoke_model_inference_with_trace", source)
```

- [ ] **Step 3: Run focused architecture and runtime tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture tests.test_ollama_provider_runtime -q
```

Expected: `OK`.

- [ ] **Step 4: Run full verification**

Run:

```bash
.venv/bin/python -m unittest -q
```

Expected: all tests pass.

Run:

```bash
git diff --check
```

Expected: no output, exit code `0`.

- [ ] **Step 5: Commit architecture guards**

Run:

```bash
git add tests/test_architecture.py
git commit -m "Guard Ollama local provider boundary"
```

Expected: commit succeeds.

## Final Verification

After all tasks are complete, run:

```bash
git status --short --branch
git log --oneline -8
.venv/bin/python -m unittest -q
git diff --check HEAD~5..HEAD
```

Expected:

- branch is the execution branch until merge time;
- worktree is clean;
- latest commits include the ADR, runtime contract, mapping, smoke path, and architecture guard commits;
- full unittest suite passes;
- diff check is clean.

## Execution Notes

- Use `superpowers:subagent-driven-development` for implementation. Dispatch one fresh worker per task and review before moving to the next task.
- Keep commits frequent and scoped exactly to each task.
- If a test expectation conflicts with existing app-service behavior, stop and inspect the behavior before broadening the implementation.
- Do not add new generic plugin settings runtime paths for Ollama in this slice. Ollama user-facing runtime settings are connection settings resolved through `ProviderInvocationContext`.
- Do not add imports from top-level `plugins/` anywhere under `branespace/`.
- Do not add mutation routes or Web Shell behavior.
