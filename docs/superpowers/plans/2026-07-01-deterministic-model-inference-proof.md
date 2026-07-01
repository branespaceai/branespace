# Deterministic Model Inference Proof Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the first executable `model.infer` proof through typed request/response validation, existing capability routing, permission admission, runtime provider handlers, and trace recording.

**Architecture:** Keep model inference behavior out of the generic capability substrate and out of runtime provider descriptors. The kernel owns pure `model.infer` contract validators; `app/services` composes those validators with the existing generic invocation path; the deterministic provider exists only as a test fixture. No provider SDK, network call, settings, secrets, HTTP route, Web Shell behavior, conversation contract, artifact behavior, streaming, or agentic engine behavior is added.

**Tech Stack:** Python `unittest`, dataclasses, existing capability invocation services, existing plugin runtime fixtures, existing permission grant command, existing trace query service, `ruff`, `git diff --check`.

---

## Boundary Summary

ADR-073 is accepted. The implementation must prove only this path:

```text
caller plugin
-> typed model.infer request payload
-> existing generic capability route and permission gate
-> process-local deterministic test provider handler
-> typed model.infer response data
-> existing metadata-only capability invocation trace
```

The first proof deliberately does not create a real model provider. It proves
the contract boundary and dogfoods the runtime/capability substrate with a
deterministic provider fixture that lives in tests.

## First Slice Contract Choices

The first request validator accepts exactly:

```text
schema_version: 1
input: non-empty list of {type: "text", text: non-empty string}
generation?: object with optional max_output_tokens only
model?: object with optional requested_model_id only
metadata?: empty object only
```

`temperature` is reserved by ADR-073 but rejected in this first deterministic
slice. This avoids introducing sampling semantics before a real provider
boundary exists.

The first response validator accepts exactly:

```text
schema_version: 1
output: non-empty list of {type: "text", text: string}
stop_reason?: one of complete, max_output_tokens, provider_stopped
usage?: empty object only
provider_trace?: provider_id, provider_plugin_id, request_schema, response_schema
```

The response may omit `usage` and `provider_trace`. If `provider_trace` is
present, all four fields above must be present and non-empty strings.

## File Structure

Create:

- `branespace/kernel/domain/model_inference.py`
  - Pure domain contract constants, value objects, and validators for
    `model.infer.request.v1` and `model.infer.response.v1`.

- `tests/test_model_inference_contract.py`
  - Unit tests for accepted request/response payloads, immutability, future
    multimodal rejection, strict field rejection, and no secret leakage in
    validation messages.

- `branespace/app/services/model_inference/__init__.py`
  - Public transport-neutral app-service exports.

- `branespace/app/services/model_inference/commands.py`
  - Model-specific app service that fixes capability name to `model.infer`,
    prepares the generic invocation, validates model request payloads before
    handler execution, invokes the prepared provider through the existing
    generic path, validates model response data, and records traces through
    existing trace code.

- `tests/test_model_inference_invocation.py`
  - Integration tests using temporary runtime plugin fixtures for a
    deterministic high-risk `model.infer` provider and caller.

Modify:

- `tests/test_architecture.py`
  - Add a narrow architecture guard preventing provider SDK and network client
    imports/dependencies in the first model inference proof.

Do not modify:

- `branespace/kernel/services/capabilities/registry.py`;
- `branespace/app/services/plugin_runtime`;
- `branespace/app/server`;
- `branespace/surfaces/http`;
- `branespace/data_layer`;
- `plugins/core.models/plugin.json`;
- `plugins/`;
- `shell/web`;
- `pyproject.toml` dependency lists;
- SQLite migrations.

---

### Task 1: Kernel `model.infer` Contract Validators

**Files:**

- Create: `branespace/kernel/domain/model_inference.py`
- Create: `tests/test_model_inference_contract.py`

- [ ] **Step 1: Write failing contract tests**

Create `tests/test_model_inference_contract.py` with this content:

```python
from __future__ import annotations

import unittest

from branespace.kernel.domain.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_REQUEST_SCHEMA_ID,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
    ModelInferenceContractValidationError,
    ModelInferenceRequest,
    ModelInferenceResponse,
)


def text_request_payload(text: str = "hello") -> dict[str, object]:
    return {
        "schema_version": 1,
        "input": [
            {
                "type": "text",
                "text": text,
            },
        ],
    }


def text_response_payload(text: str = "deterministic: hello") -> dict[str, object]:
    return {
        "schema_version": 1,
        "output": [
            {
                "type": "text",
                "text": text,
            },
        ],
        "stop_reason": "complete",
    }


class ModelInferenceContractTests(unittest.TestCase):
    def test_request_accepts_text_first_payload_and_freezes_it(self) -> None:
        payload = text_request_payload("hello model")
        payload["generation"] = {"max_output_tokens": 128}
        payload["model"] = {"requested_model_id": "deterministic.echo"}
        payload["metadata"] = {}

        request = ModelInferenceRequest.from_payload(payload)

        payload["input"][0]["text"] = "changed"  # type: ignore[index]

        self.assertEqual(MODEL_INFER_CAPABILITY_NAME, "model.infer")
        self.assertEqual(MODEL_INFER_REQUEST_SCHEMA_ID, "model.infer.request.v1")
        self.assertEqual(request.payload["schema_version"], 1)
        self.assertEqual(request.payload["input"][0]["type"], "text")
        self.assertEqual(request.payload["input"][0]["text"], "hello model")
        self.assertEqual(request.payload["generation"]["max_output_tokens"], 128)
        self.assertEqual(request.payload["model"]["requested_model_id"], "deterministic.echo")
        self.assertEqual(request.payload["metadata"], {})
        self.assertEqual(request.text_inputs, ("hello model",))
        with self.assertRaises(TypeError):
            request.payload["schema_version"] = 2

    def test_request_rejects_semantic_drift_without_echoing_values(self) -> None:
        invalid_payloads = (
            {},
            {"schema_version": 2, "input": [{"type": "text", "text": "hello"}]},
            {"schema_version": True, "input": [{"type": "text", "text": "hello"}]},
            {"schema_version": 1, "input": []},
            {"schema_version": 1, "input": [{"type": "image", "text": "secret-token-123"}]},
            {"schema_version": 1, "input": [{"type": "text", "text": ""}]},
            {
                "schema_version": 1,
                "input": [{"type": "text", "text": "secret-token-123", "extra": True}],
            },
            {
                "schema_version": 1,
                "input": [{"type": "text", "text": "hello"}],
                "generation": {"temperature": 0.0},
            },
            {
                "schema_version": 1,
                "input": [{"type": "text", "text": "hello"}],
                "metadata": {"correlation_id": "secret-token-123"},
            },
            {
                "schema_version": 1,
                "input": [{"type": "text", "text": "hello"}],
                "unexpected": "secret-token-123",
            },
        )

        for payload in invalid_payloads:
            with self.subTest(payload=payload), self.assertRaises(
                ModelInferenceContractValidationError,
            ) as raised:
                ModelInferenceRequest.from_payload(payload)

            self.assertNotIn("secret-token-123", str(raised.exception))

    def test_response_accepts_text_output_and_freezes_it(self) -> None:
        payload = text_response_payload()
        payload["provider_trace"] = {
            "provider_id": "ai.branespace.fixture.model_provider.default",
            "provider_plugin_id": "ai.branespace.fixture.model_provider",
            "request_schema": MODEL_INFER_REQUEST_SCHEMA_ID,
            "response_schema": MODEL_INFER_RESPONSE_SCHEMA_ID,
        }

        response = ModelInferenceResponse.from_payload(payload)

        payload["output"][0]["text"] = "changed"  # type: ignore[index]

        self.assertEqual(MODEL_INFER_RESPONSE_SCHEMA_ID, "model.infer.response.v1")
        self.assertEqual(response.payload["schema_version"], 1)
        self.assertEqual(response.payload["output"][0]["type"], "text")
        self.assertEqual(response.payload["output"][0]["text"], "deterministic: hello")
        self.assertEqual(response.payload["stop_reason"], "complete")
        self.assertEqual(response.text_outputs, ("deterministic: hello",))
        with self.assertRaises(TypeError):
            response.payload["schema_version"] = 2

    def test_response_rejects_semantic_drift_without_echoing_values(self) -> None:
        invalid_payloads = (
            {},
            {"schema_version": 2, "output": [{"type": "text", "text": "hello"}]},
            {"schema_version": 1, "output": []},
            {"schema_version": 1, "output": [{"type": "image", "text": "secret-token-123"}]},
            {
                "schema_version": 1,
                "output": [{"type": "text", "text": "hello", "extra": "secret-token-123"}],
            },
            {
                "schema_version": 1,
                "output": [{"type": "text", "text": "hello"}],
                "stop_reason": "secret-token-123",
            },
            {
                "schema_version": 1,
                "output": [{"type": "text", "text": "hello"}],
                "usage": {"raw_secret": "secret-token-123"},
            },
            {
                "schema_version": 1,
                "output": [{"type": "text", "text": "hello"}],
                "provider_trace": {"raw_header": "secret-token-123"},
            },
            {
                "schema_version": 1,
                "output": [{"type": "text", "text": "hello"}],
                "raw_secret": "secret-token-123",
            },
        )

        for payload in invalid_payloads:
            with self.subTest(payload=payload), self.assertRaises(
                ModelInferenceContractValidationError,
            ) as raised:
                ModelInferenceResponse.from_payload(payload)

            self.assertNotIn("secret-token-123", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the contract tests and verify they fail**

Run:

```sh
.venv/bin/python -m unittest tests.test_model_inference_contract
```

Expected: command exits non-zero because `branespace.kernel.domain.model_inference`
does not exist.

- [ ] **Step 3: Create the kernel domain contract module**

Create `branespace/kernel/domain/model_inference.py` with this content:

```python
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.capability_invocations import (
    CapabilityInvocationValidationError,
    freeze_invocation_json_object,
)

MODEL_INFER_CAPABILITY_NAME = "model.infer"
MODEL_INFER_REQUEST_SCHEMA_VERSION = 1
MODEL_INFER_RESPONSE_SCHEMA_VERSION = 1
MODEL_INFER_REQUEST_SCHEMA_ID = "model.infer.request.v1"
MODEL_INFER_RESPONSE_SCHEMA_ID = "model.infer.response.v1"

_REQUEST_REQUIRED_FIELDS = frozenset({"schema_version", "input"})
_REQUEST_OPTIONAL_FIELDS = frozenset({"generation", "model", "metadata"})
_RESPONSE_REQUIRED_FIELDS = frozenset({"schema_version", "output"})
_RESPONSE_OPTIONAL_FIELDS = frozenset({"stop_reason", "usage", "provider_trace"})
_REQUEST_GENERATION_FIELDS = frozenset({"max_output_tokens"})
_REQUEST_MODEL_FIELDS = frozenset({"requested_model_id"})
_PROVIDER_TRACE_FIELDS = frozenset(
    {
        "provider_id",
        "provider_plugin_id",
        "request_schema",
        "response_schema",
    }
)
_TEXT_BLOCK_FIELDS = frozenset({"type", "text"})
_STOP_REASONS = frozenset({"complete", "max_output_tokens", "provider_stopped"})


class ModelInferenceContractValidationError(ValueError):
    """Raised when model.infer request or response payload data violates ADR-073."""


@dataclass(frozen=True)
class ModelInferenceRequest:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_model_infer_request_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> ModelInferenceRequest:
        return cls(payload=payload)

    @property
    def text_inputs(self) -> tuple[str, ...]:
        return tuple(block["text"] for block in self.payload["input"])


@dataclass(frozen=True)
class ModelInferenceResponse:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_model_infer_response_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> ModelInferenceResponse:
        return cls(payload=payload)

    @property
    def text_outputs(self) -> tuple[str, ...]:
        return tuple(block["text"] for block in self.payload["output"])


def validate_model_infer_request_payload(payload: Any) -> Mapping[str, Any]:
    frozen = _freeze_model_object("model.infer request", payload)
    _require_exact_fields(
        "model.infer request",
        frozen,
        required=_REQUEST_REQUIRED_FIELDS,
        optional=_REQUEST_OPTIONAL_FIELDS,
    )
    _require_schema_version(
        "model.infer request schema_version",
        frozen["schema_version"],
        expected=MODEL_INFER_REQUEST_SCHEMA_VERSION,
    )
    _validate_text_blocks(
        field_name="model.infer request input",
        blocks=frozen["input"],
        require_non_empty_text=True,
    )
    if "generation" in frozen:
        _validate_request_generation(frozen["generation"])
    if "model" in frozen:
        _validate_request_model(frozen["model"])
    if "metadata" in frozen:
        _validate_empty_object("model.infer request metadata", frozen["metadata"])
    return frozen


def validate_model_infer_response_payload(payload: Any) -> Mapping[str, Any]:
    frozen = _freeze_model_object("model.infer response", payload)
    _require_exact_fields(
        "model.infer response",
        frozen,
        required=_RESPONSE_REQUIRED_FIELDS,
        optional=_RESPONSE_OPTIONAL_FIELDS,
    )
    _require_schema_version(
        "model.infer response schema_version",
        frozen["schema_version"],
        expected=MODEL_INFER_RESPONSE_SCHEMA_VERSION,
    )
    _validate_text_blocks(
        field_name="model.infer response output",
        blocks=frozen["output"],
        require_non_empty_text=False,
    )
    if "stop_reason" in frozen:
        _validate_stop_reason(frozen["stop_reason"])
    if "usage" in frozen:
        _validate_empty_object("model.infer response usage", frozen["usage"])
    if "provider_trace" in frozen:
        _validate_provider_trace(frozen["provider_trace"])
    return frozen


def _freeze_model_object(field_name: str, value: Any) -> Mapping[str, Any]:
    try:
        return freeze_invocation_json_object(field_name, value)
    except CapabilityInvocationValidationError as exc:
        raise ModelInferenceContractValidationError(str(exc)) from exc


def _require_exact_fields(
    label: str,
    value: Mapping[str, Any],
    *,
    required: frozenset[str],
    optional: frozenset[str],
) -> None:
    actual = frozenset(value)
    allowed = required | optional
    if not required.issubset(actual) or not actual.issubset(allowed):
        raise ModelInferenceContractValidationError(f"{label} fields do not match schema.")


def _require_schema_version(field_name: str, value: Any, *, expected: int) -> None:
    if type(value) is not int or value != expected:
        raise ModelInferenceContractValidationError(f"unsupported {field_name}.")


def _validate_text_blocks(
    *,
    field_name: str,
    blocks: Any,
    require_non_empty_text: bool,
) -> None:
    if not _is_json_array(blocks):
        raise ModelInferenceContractValidationError(f"{field_name} must be a JSON array.")
    if len(blocks) == 0:
        raise ModelInferenceContractValidationError(f"{field_name} must not be empty.")
    for block in blocks:
        if not isinstance(block, Mapping):
            raise ModelInferenceContractValidationError(
                f"{field_name} blocks must be JSON objects."
            )
        if frozenset(block) != _TEXT_BLOCK_FIELDS:
            raise ModelInferenceContractValidationError(
                f"{field_name} text block fields do not match schema."
            )
        if block["type"] != "text":
            raise ModelInferenceContractValidationError(f"{field_name} accepts only text blocks.")
        text = block["text"]
        if not isinstance(text, str):
            raise ModelInferenceContractValidationError(f"{field_name} text must be a string.")
        if require_non_empty_text and text == "":
            raise ModelInferenceContractValidationError(f"{field_name} text must not be empty.")


def _validate_request_generation(value: Any) -> None:
    if not isinstance(value, Mapping):
        raise ModelInferenceContractValidationError(
            "model.infer request generation must be a JSON object."
        )
    if not frozenset(value).issubset(_REQUEST_GENERATION_FIELDS):
        raise ModelInferenceContractValidationError(
            "model.infer request generation fields do not match schema."
        )
    if "max_output_tokens" in value:
        max_output_tokens = value["max_output_tokens"]
        if type(max_output_tokens) is not int or max_output_tokens < 1:
            raise ModelInferenceContractValidationError(
                "model.infer request generation max_output_tokens must be a positive integer."
            )


def _validate_request_model(value: Any) -> None:
    if not isinstance(value, Mapping):
        raise ModelInferenceContractValidationError(
            "model.infer request model must be a JSON object."
        )
    if not frozenset(value).issubset(_REQUEST_MODEL_FIELDS):
        raise ModelInferenceContractValidationError(
            "model.infer request model fields do not match schema."
        )
    if "requested_model_id" in value:
        _require_non_empty_unpadded_text(
            "model.infer request model requested_model_id",
            value["requested_model_id"],
        )


def _validate_stop_reason(value: Any) -> None:
    if not isinstance(value, str) or value not in _STOP_REASONS:
        raise ModelInferenceContractValidationError(
            "model.infer response stop_reason is not supported."
        )


def _validate_empty_object(field_name: str, value: Any) -> None:
    if not isinstance(value, Mapping):
        raise ModelInferenceContractValidationError(f"{field_name} must be a JSON object.")
    if len(value) != 0:
        raise ModelInferenceContractValidationError(f"{field_name} must be empty.")


def _validate_provider_trace(value: Any) -> None:
    if not isinstance(value, Mapping):
        raise ModelInferenceContractValidationError(
            "model.infer response provider_trace must be a JSON object."
        )
    if frozenset(value) != _PROVIDER_TRACE_FIELDS:
        raise ModelInferenceContractValidationError(
            "model.infer response provider_trace fields do not match schema."
        )
    for field_name in _PROVIDER_TRACE_FIELDS:
        _require_non_empty_unpadded_text(
            f"model.infer response provider_trace {field_name}",
            value[field_name],
        )


def _require_non_empty_unpadded_text(field_name: str, value: Any) -> str:
    if not isinstance(value, str):
        raise ModelInferenceContractValidationError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise ModelInferenceContractValidationError(f"{field_name} must not be empty or padded.")
    return value


def _is_json_array(value: Any) -> bool:
    return isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray)
```

- [ ] **Step 4: Run the contract tests and verify they pass**

Run:

```sh
.venv/bin/python -m unittest tests.test_model_inference_contract
```

Expected: all tests pass.

- [ ] **Step 5: Commit the domain contract**

Run:

```sh
git add branespace/kernel/domain/model_inference.py tests/test_model_inference_contract.py
git commit -m "Add model inference contract validators"
```

---

### Task 2: Transport-Neutral Model Inference App Service

**Files:**

- Create: `branespace/app/services/model_inference/__init__.py`
- Create: `branespace/app/services/model_inference/commands.py`
- Create: `tests/test_model_inference_invocation.py`

- [ ] **Step 1: Write failing invocation tests with deterministic runtime fixtures**

Create `tests/test_model_inference_invocation.py` with this content:

```python
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.capability_invocation_traces import (
    list_capability_invocation_traces,
)
from branespace.app.services.model_inference import invoke_model_inference_with_trace
from branespace.app.services.permissions.commands import grant_permission
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_REQUEST_SCHEMA_ID,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
)
from tests.test_capability_admission_inspection import (
    initialized_home,
    install_enable_activate_plugin,
    write_manifest,
)

MODEL_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.model_provider"
MODEL_PROVIDER_ID = "ai.branespace.fixture.model_provider.default"
MODEL_CALLER_PLUGIN_ID = "ai.branespace.fixture.model_caller"


def model_request(text: str = "hello") -> dict[str, object]:
    return {
        "schema_version": 1,
        "input": [
            {
                "type": "text",
                "text": text,
            },
        ],
        "generation": {
            "max_output_tokens": 64,
        },
        "model": {
            "requested_model_id": "deterministic.echo",
        },
        "metadata": {},
    }


class ModelInferenceInvocationTests(unittest.TestCase):
    def test_denies_high_risk_model_infer_before_grant(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            write_model_provider_fixture(plugin_source_root, call_log_path=call_log_path)
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("blocked"),
                provider_id=MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(traced.invocation_result.invocation_state, "admission_denied")
            self.assertEqual(traced.trace_state, "recorded")
            self.assertFalse(call_log_path.exists())

    def test_valid_model_infer_request_invokes_provider_and_records_trace(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            write_model_provider_fixture(plugin_source_root, call_log_path=call_log_path)
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("hello model"),
                provider_id=MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            invocation = traced.invocation_result
            self.assertEqual(traced.trace_state, "recorded")
            self.assertEqual(invocation.invocation_state, "succeeded")
            self.assertEqual(invocation.capability_name, MODEL_INFER_CAPABILITY_NAME)
            self.assertIsNotNone(invocation.response_envelope)
            assert invocation.response_envelope is not None
            self.assertEqual(
                invocation.response_envelope.data["output"][0]["text"],
                "deterministic: hello model",
            )
            self.assertEqual(
                invocation.response_envelope.data["provider_trace"],
                {
                    "provider_id": MODEL_PROVIDER_ID,
                    "provider_plugin_id": MODEL_PROVIDER_PLUGIN_ID,
                    "request_schema": MODEL_INFER_REQUEST_SCHEMA_ID,
                    "response_schema": MODEL_INFER_RESPONSE_SCHEMA_ID,
                },
            )
            self.assertEqual(call_log_path.read_text(encoding="utf-8"), "called\n")

            traces = list_capability_invocation_traces(home=app_home)
            self.assertEqual(traces.database_error, None)
            self.assertEqual(traces.invalid_trace_count, 0)
            trace = traces.traces[-1]
            self.assertEqual(trace.capability_name, MODEL_INFER_CAPABILITY_NAME)
            self.assertEqual(trace.invocation_state, "succeeded")
            self.assertFalse(trace.payload_persisted)
            self.assertFalse(trace.response_data_persisted)

    def test_invalid_model_infer_payload_short_circuits_before_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            write_model_provider_fixture(plugin_source_root, call_log_path=call_log_path)
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)
            payload = {
                "schema_version": 1,
                "input": [
                    {
                        "type": "image",
                        "text": "secret-token-123",
                    },
                ],
            }

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=payload,
                provider_id=MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            invocation = traced.invocation_result
            self.assertEqual(invocation.invocation_state, "payload_invalid")
            self.assertEqual(traced.trace_state, "skipped")
            self.assertIsNone(invocation.response_envelope)
            self.assertFalse(call_log_path.exists())
            self.assertNotIn("secret-token-123", invocation.invocation_reason)

    def test_invalid_model_infer_response_maps_to_response_invalid_without_secret_leakage(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            call_log_path = root / "model-provider-calls.log"
            write_model_provider_fixture(
                plugin_source_root,
                call_log_path=call_log_path,
                invalid_response=True,
            )
            write_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
            grant_model_infer(app_home)

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("hello model"),
                provider_id=MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            invocation = traced.invocation_result
            self.assertEqual(invocation.invocation_state, "response_invalid")
            self.assertEqual(traced.trace_state, "recorded")
            self.assertEqual(call_log_path.read_text(encoding="utf-8"), "called\n")
            self.assertIsNone(invocation.response_envelope)
            self.assertIsNotNone(invocation.response_error)
            self.assertNotIn("secret-token-123", invocation.invocation_reason)
            self.assertNotIn("secret-token-123", invocation.response_error or "")
            traces = list_capability_invocation_traces(home=app_home)
            trace = traces.traces[-1]
            self.assertEqual(trace.invocation_state, "response_invalid")
            self.assertNotIn("secret-token-123", trace.response_error or "")
            self.assertFalse(trace.payload_persisted)
            self.assertFalse(trace.response_data_persisted)


def grant_model_infer(app_home: Path) -> None:
    grant_permission(
        home=app_home,
        caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        risk_class="high",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def write_model_provider_fixture(
    source_root: Path,
    *,
    call_log_path: Path,
    invalid_response: bool = False,
) -> Path:
    plugin_dir = source_root / "model_provider"
    module_name = "model_provider"
    write_manifest(
        plugin_dir,
        plugin_id=MODEL_PROVIDER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[{"name": MODEL_INFER_CAPABILITY_NAME, "risk_class": "high"}],
        requires=[],
    )
    if invalid_response:
        response_lines = (
            "    return {",
            "        'schema_version': 1,",
            "        'output': [{'type': 'text', 'text': 'secret-token-123'}],",
            "        'raw_secret': 'secret-token-123',",
            "    }",
        )
    else:
        response_lines = (
            "    input_text = ' '.join(block['text'] for block in request.payload['input'])",
            "    return {",
            "        'schema_version': 1,",
            "        'output': [{'type': 'text', 'text': f'deterministic: {input_text}'}],",
            "        'stop_reason': 'complete',",
            "        'provider_trace': {",
            "            'provider_id': request.selected_provider_id,",
            "            'provider_plugin_id': request.selected_provider_plugin_id,",
            f"            'request_schema': {MODEL_INFER_REQUEST_SCHEMA_ID!r},",
            f"            'response_schema': {MODEL_INFER_RESPONSE_SCHEMA_ID!r},",
            "        },",
            "    }",
        )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                f"CALL_LOG_PATH = {str(call_log_path)!r}",
                "",
                "",
                "def handle(request):",
                "    with open(CALL_LOG_PATH, 'a', encoding='utf-8') as call_log:",
                "        call_log.write('called\\n')",
                *response_lines,
                "",
                "",
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={MODEL_PROVIDER_ID!r},",
                f"        capability_name={MODEL_INFER_CAPABILITY_NAME!r},",
                "        risk_class='high',",
                "        handler=handle,",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def write_model_caller_fixture(source_root: Path) -> Path:
    plugin_dir = source_root / "model_caller"
    module_name = "model_caller"
    write_manifest(
        plugin_dir,
        plugin_id=MODEL_CALLER_PLUGIN_ID,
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


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the invocation tests and verify they fail**

Run:

```sh
.venv/bin/python -m unittest tests.test_model_inference_invocation
```

Expected: command exits non-zero because `branespace.app.services.model_inference`
does not exist.

- [ ] **Step 3: Create the model inference app-service exports**

Create `branespace/app/services/model_inference/__init__.py` with this content:

```python
from branespace.app.services.model_inference.commands import (
    invoke_model_inference,
    invoke_model_inference_with_trace,
)

__all__ = [
    "invoke_model_inference",
    "invoke_model_inference_with_trace",
]
```

- [ ] **Step 4: Create the model inference app service**

Create `branespace/app/services/model_inference/commands.py` with this content:

```python
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

from branespace.app.services.capability_invocation_traces import (
    CapabilityProviderTracedInvocationResult,
    trace_capability_provider_invocation_result,
)
from branespace.app.services.capability_invocations import (
    CapabilityProviderInvocationResult,
    PreparedCapabilityProviderInvocation,
    invoke_prepared_capability_provider,
    prepare_capability_provider_invocation,
)
from branespace.kernel.domain.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    ModelInferenceContractValidationError,
    ModelInferenceRequest,
    ModelInferenceResponse,
)


def invoke_model_inference_with_trace(
    *,
    home: Path | None,
    caller_plugin_id: str,
    command_origin: str,
    payload: Any,
    provider_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
) -> CapabilityProviderTracedInvocationResult:
    invocation_result = invoke_model_inference(
        home=home,
        caller_plugin_id=caller_plugin_id,
        command_origin=command_origin,
        payload=payload,
        provider_id=provider_id,
        plugin_source_roots=plugin_source_roots,
    )
    return trace_capability_provider_invocation_result(invocation_result)


def invoke_model_inference(
    *,
    home: Path | None,
    caller_plugin_id: str,
    command_origin: str,
    payload: Any,
    provider_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
) -> CapabilityProviderInvocationResult:
    prepared = prepare_capability_provider_invocation(
        home=home,
        caller_plugin_id=caller_plugin_id,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        command_origin=command_origin,
        payload=payload,
        provider_id=provider_id,
        plugin_source_roots=plugin_source_roots,
    )
    if prepared.preparation.preparation_state != "ready":
        return invoke_prepared_capability_provider(prepared)

    request_envelope = prepared.request_envelope
    if request_envelope is None:
        return invoke_prepared_capability_provider(prepared)

    try:
        ModelInferenceRequest.from_payload(request_envelope.payload)
    except ModelInferenceContractValidationError as exc:
        return _model_request_invalid_result(prepared=prepared, reason=str(exc))

    result = invoke_prepared_capability_provider(prepared)
    if result.invocation_state != "succeeded" or result.response_envelope is None:
        return result

    try:
        ModelInferenceResponse.from_payload(result.response_envelope.data)
    except ModelInferenceContractValidationError as exc:
        return _model_response_invalid_result(result=result, reason=str(exc))

    return result


def _model_request_invalid_result(
    *,
    prepared: PreparedCapabilityProviderInvocation,
    reason: str,
) -> CapabilityProviderInvocationResult:
    preparation = prepared.preparation
    return CapabilityProviderInvocationResult(
        app_home=preparation.app_home,
        command_name=preparation.command_name,
        command_origin=preparation.command_origin,
        command_allowed=preparation.command_allowed,
        command_reason=preparation.command_reason,
        caller_plugin_id=preparation.caller_plugin_id,
        capability_name=preparation.capability_name,
        requested_provider_id=preparation.requested_provider_id,
        invocation_state="payload_invalid",
        invocation_reason=reason,
        preparation=preparation,
        request_envelope=prepared.request_envelope,
        response_envelope=None,
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
    )


def _model_response_invalid_result(
    *,
    result: CapabilityProviderInvocationResult,
    reason: str,
) -> CapabilityProviderInvocationResult:
    return CapabilityProviderInvocationResult(
        app_home=result.app_home,
        command_name=result.command_name,
        command_origin=result.command_origin,
        command_allowed=result.command_allowed,
        command_reason=result.command_reason,
        caller_plugin_id=result.caller_plugin_id,
        capability_name=result.capability_name,
        requested_provider_id=result.requested_provider_id,
        invocation_state="response_invalid",
        invocation_reason=reason,
        preparation=result.preparation,
        request_envelope=result.request_envelope,
        response_envelope=None,
        provider_error_type=None,
        provider_error_reason=None,
        response_error=reason,
    )
```

- [ ] **Step 5: Run the invocation tests and verify they pass**

Run:

```sh
.venv/bin/python -m unittest tests.test_model_inference_invocation
```

Expected: all tests pass. The successful path records a metadata-only trace,
the denied path records a metadata-only denial trace, typed request rejection
skips trace as `payload_invalid`, and typed response rejection records a
`response_invalid` trace without raw response data.

- [ ] **Step 6: Commit the app-service proof**

Run:

```sh
git add branespace/app/services/model_inference tests/test_model_inference_invocation.py
git commit -m "Route model inference through typed app service"
```

---

### Task 3: Deterministic Boundary Guard

**Files:**

- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Add a standard-library TOML import**

In `tests/test_architecture.py`, add `tomllib` near the existing imports:

```python
import ast
import json
import re
import tempfile
import tomllib
import unittest
```

- [ ] **Step 2: Add the no-provider-SDK architecture guard**

In `tests/test_architecture.py`, add this test after
`test_http_framework_imports_are_confined_to_surfaces_or_app_server`:

```python
    def test_model_inference_first_slice_uses_no_provider_sdk_or_network_clients(
        self,
    ) -> None:
        forbidden_import_prefixes = (
            "openai",
            "anthropic",
            "google.genai",
            "google.generativeai",
            "requests",
            "httpx",
            "aiohttp",
        )
        forbidden_dependency_names = frozenset(
            {
                "openai",
                "anthropic",
                "google-genai",
                "google-generativeai",
                "google-cloud-aiplatform",
                "requests",
                "httpx",
                "aiohttp",
            }
        )
        offenders = []

        for path in python_source_files():
            relative_path = path.relative_to(PACKAGE_ROOT)
            for imported_name in imported_module_names(path):
                if imports_forbidden_prefix(imported_name, forbidden_import_prefixes):
                    offenders.append(f"{relative_path} imports {imported_name}")

        pyproject = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        dependencies = list(pyproject["project"].get("dependencies", ()))
        for group_dependencies in pyproject["project"].get("optional-dependencies", {}).values():
            dependencies.extend(group_dependencies)

        for dependency in dependencies:
            dependency_name = normalized_dependency_name(dependency)
            if dependency_name in forbidden_dependency_names:
                offenders.append(f"pyproject.toml declares dependency {dependency_name}")

        self.assertEqual(offenders, [])
```

Add this helper near `imported_module_names`:

```python
def normalized_dependency_name(dependency: str) -> str:
    normalized = dependency
    for separator in ("[", "<", ">", "=", "~", "!", ";"):
        normalized = normalized.split(separator, 1)[0]
    return normalized.strip().casefold().replace("_", "-")
```

- [ ] **Step 3: Run the architecture guard**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_model_inference_first_slice_uses_no_provider_sdk_or_network_clients
```

Expected: the guard passes. It should fail only if the implementation imports
provider SDKs/network clients from package code or adds provider SDK/network
client dependencies to `pyproject.toml`.

- [ ] **Step 4: Commit the boundary guard**

Run:

```sh
git add tests/test_architecture.py
git commit -m "Guard deterministic model inference boundary"
```

---

### Task 4: Focused Regression Verification

**Files:**

- No new files.

- [ ] **Step 1: Run focused model inference tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_model_inference_contract tests.test_model_inference_invocation
```

Expected: all tests pass.

- [ ] **Step 2: Run related capability substrate tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_capability_invocations tests.test_capability_invocation_traces tests.test_capability_invocation_preflight tests.test_capability_admission_inspection
```

Expected: all tests pass.

- [ ] **Step 3: Run the architecture suite**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture
```

Expected: all tests pass.

- [ ] **Step 4: Run formatting and lint checks**

Run:

```sh
.venv/bin/python -m ruff format --check branespace tests
.venv/bin/python -m ruff check branespace tests
```

Expected: both commands exit zero.

- [ ] **Step 5: Run diff hygiene checks**

Run:

```sh
git diff --check
git status --short --branch
git log --oneline -8
```

Expected: `git diff --check` exits zero, status shows the expected branch and
no accidental untracked files, and the recent commits show the three focused
implementation commits from this plan.

## Self-Review Checklist

Before requesting review, confirm:

- `model.infer` stays high-risk and uses existing grants.
- Invalid semantic requests do not reach provider handlers.
- Provider responses are validated after generic JSON response wrapping.
- No raw model input or output is persisted in trace events.
- No provider SDK, network client, secret storage, settings mutation, HTTP
  route, Web Shell behavior, conversation brane, message brane, artifact
  behavior, streaming, cancellation, background worker, or agentic engine
  behavior appears in the diff.
- `plugins/core.models/plugin.json` remains source-only and unchanged.
- `ActiveCapabilityProviderDescriptor` remains unchanged.
