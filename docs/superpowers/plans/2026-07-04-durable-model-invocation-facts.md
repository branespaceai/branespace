# Durable Model Invocation Facts Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement ADR-080 metadata-only durable model invocation lifecycle events around approved `model.infer` provider execution.

**Architecture:** Add a pure kernel/domain event payload contract for `kernel.model.invocation.*` events, move the pure model-id extractor into the existing model inference domain contract, and wire the app-service `model_inference` invocation path to append `started` before provider execution and one terminal event after provider execution or response-contract validation. Keep the implementation event-only: no provider SDKs, no model invocation projection table, no HTTP/Web Shell surface, no request/output persistence, and no streaming.

**Tech Stack:** Python 3.14, SQLite event ledger, dataclasses, unittest, ruff.

---

## Scope

Implement:

- `kernel.model.invocation.started`
- `kernel.model.invocation.completed`
- `kernel.model.invocation.failed`
- `kernel.model.invocation.response_invalid`
- closed metadata-only payload builders and parsers
- app-service event recording for approved `model.infer` invocations whose provider declares model authority metadata
- deterministic non-network tests for success, provider failure, model response invalidity, started append failure, and terminal append failure
- architecture guards that keep ADR-080 narrow

Do not implement:

- OpenAI, Anthropic, Gemini, Ollama, or other provider SDK calls
- provider SDK dependencies
- network clients
- model invocation projection tables
- model invocation query APIs
- HTTP routes
- Web Shell UI
- streaming chunks
- retries, cancellation, timeout, recovery, or reconciliation
- request content, output content, raw provider body, object payload, file path, header, secret ref, or secret value persistence

## File Structure

Create:

- `branespace/kernel/domain/model_invocations.py`
  - Event constants, schema version, terminal state validation, closed started/terminal payload builders, parser helpers, no-content persistence flag validation, empty usage/provider summary validation.
- `branespace/app/services/model_inference/invocation_events.py`
  - App-service-only event context derivation and event append helpers for model invocation facts.
- `tests/test_model_invocations_domain.py`
  - Pure domain payload contract tests.
- `tests/test_model_inference_invocation_events.py`
  - App-service event recording and integration tests.

Modify:

- `branespace/kernel/domain/model_inference.py`
  - Add the pure `selected_model_id(payload: Any) -> str | None` helper.
- `branespace/app/services/model_inference/commands.py`
  - Import `selected_model_id` from the domain module, remove the local duplicate, and wrap ready scoped-authority model provider execution with model invocation event recording.
- `tests/test_model_inference_contract.py`
  - Add direct tests for the domain `selected_model_id` helper.
- `tests/test_model_inference_scoped_authority.py`
  - Extend the deterministic scoped provider fixture with a provider-raises option.
- `tests/test_architecture.py`
  - Add ADR-080 guards for no model invocation projection/migration, no HTTP/Web Shell model invocation route, and no content-bearing model invocation event code.

## Boundary Invariants

- `started` is appended only after command admission, typed request validation, route selection, handler availability, and scoped model authority admission.
- The model invocation id is the existing capability invocation id from the request envelope.
- If `started` cannot be appended, the provider is not invoked and the result is sanitized as `model_invocation_record_failed`.
- After `started`, exactly one best-effort terminal event is attempted for provider execution outcomes.
- Terminal append failure must not change the provider result and must not synthesize a fake terminal event.
- The first implementation records durable model invocation facts only when provider authority metadata is available through `ModelInferenceProviderAuthorityDescriptor`; generic model test providers without that declaration remain generic capability trace-only.
- Payload builders must be called before appending events because the generic event ledger does not know the model invocation payload schema.

## Task 1: Add Pure Model Invocation Event Domain Contract

**Files:**

- Create `branespace/kernel/domain/model_invocations.py`
- Create `tests/test_model_invocations_domain.py`

- [ ] **Step 1: Write failing domain tests**

Create `tests/test_model_invocations_domain.py` with these test cases:

```python
from __future__ import annotations

import unittest

from branespace.kernel.domain.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    ModelInvocationValidationError,
    model_invocation_started_payload,
    model_invocation_terminal_payload,
    parse_model_invocation_started_payload,
    parse_model_invocation_terminal_payload,
)


class ModelInvocationEventDomainTests(unittest.TestCase):
    def test_event_constants_are_stable(self) -> None:
        self.assertEqual(MODEL_INVOCATION_EVENT_SOURCE, "kernel.model.invocation")
        self.assertEqual(MODEL_INVOCATION_STARTED_EVENT_TYPE, "kernel.model.invocation.started")
        self.assertEqual(MODEL_INVOCATION_COMPLETED_EVENT_TYPE, "kernel.model.invocation.completed")
        self.assertEqual(MODEL_INVOCATION_FAILED_EVENT_TYPE, "kernel.model.invocation.failed")
        self.assertEqual(
            MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
            "kernel.model.invocation.response_invalid",
        )

    def test_started_payload_round_trips_and_is_metadata_only(self) -> None:
        payload = started_payload()

        parsed = parse_model_invocation_started_payload(payload)

        self.assertEqual(parsed, payload)
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["capability_name"], "model.infer")
        self.assertEqual(payload["request_schema_id"], "model.infer.request.v1")
        self.assertEqual(payload["response_schema_id"], "model.infer.response.v1")
        self.assertFalse(payload["payload_persisted"])
        self.assertFalse(payload["response_data_persisted"])

    def test_terminal_payload_round_trips_and_is_metadata_only(self) -> None:
        payload = terminal_payload("completed")

        parsed = parse_model_invocation_terminal_payload(payload)

        self.assertEqual(parsed, payload)
        self.assertEqual(payload["terminal_state"], "completed")
        self.assertEqual(payload["usage_summary"], {})
        self.assertEqual(payload["provider_trace_summary"], {})
        self.assertFalse(payload["payload_persisted"])
        self.assertFalse(payload["response_data_persisted"])

    def test_terminal_payload_rejects_unsupported_state(self) -> None:
        with self.assertRaises(ModelInvocationValidationError):
            terminal_payload("timed_out")

    def test_parsers_reject_unknown_content_or_secret_reference_fields(self) -> None:
        for extra in (
            {"prompt": "hello"},
            {"input": [{"type": "text", "text": "hello"}]},
            {"output": [{"type": "text", "text": "hello"}]},
            {"secret_ref": "os:conn_0123456789abcdef0123456789abcdef.api_key"},
        ):
            with self.subTest(extra=extra):
                with self.assertRaises(ModelInvocationValidationError):
                    parse_model_invocation_started_payload(started_payload() | extra)

    def test_builders_reject_content_persistence_flags_and_non_empty_summaries(self) -> None:
        with self.assertRaises(ModelInvocationValidationError):
            model_invocation_started_payload(
                **{**started_kwargs(), "payload_persisted": True}
            )
        with self.assertRaises(ModelInvocationValidationError):
            model_invocation_terminal_payload(
                **{**terminal_kwargs("completed"), "response_data_persisted": True}
            )
        with self.assertRaises(ModelInvocationValidationError):
            model_invocation_terminal_payload(
                **{**terminal_kwargs("completed"), "usage_summary": {"tokens": 1}}
            )
        with self.assertRaises(ModelInvocationValidationError):
            model_invocation_terminal_payload(
                **{
                    **terminal_kwargs("completed"),
                    "provider_trace_summary": {"provider_request_id": "req-1"},
                }
            )
```

Add helper functions in the same test file:

```python
def started_kwargs() -> dict[str, object]:
    return {
        "invocation_id": "11111111-1111-4111-8111-111111111111",
        "command_name": "capability.invoke",
        "command_origin": "local_cli",
        "caller_plugin_id": "ai.branespace.test.caller",
        "capability_name": "model.infer",
        "selected_provider_id": "ai.branespace.test.provider.default",
        "selected_provider_plugin_id": "ai.branespace.test.provider",
        "selected_model_id": "deterministic.echo",
        "request_schema_id": "model.infer.request.v1",
        "response_schema_id": "model.infer.response.v1",
        "provider_class": "deterministic_test",
        "data_egress_class": "none",
        "connection_type_id": None,
        "authority_scope_schema_id": "model.infer.authority_scope.v1",
        "authority_scope_digest": "sha256:" + ("a" * 64),
        "payload_persisted": False,
        "response_data_persisted": False,
    }


def terminal_kwargs(terminal_state: str) -> dict[str, object]:
    return {
        "invocation_id": "11111111-1111-4111-8111-111111111111",
        "caller_plugin_id": "ai.branespace.test.caller",
        "capability_name": "model.infer",
        "selected_provider_id": "ai.branespace.test.provider.default",
        "selected_provider_plugin_id": "ai.branespace.test.provider",
        "selected_model_id": "deterministic.echo",
        "request_schema_id": "model.infer.request.v1",
        "response_schema_id": "model.infer.response.v1",
        "provider_class": "deterministic_test",
        "data_egress_class": "none",
        "connection_type_id": None,
        "authority_scope_schema_id": "model.infer.authority_scope.v1",
        "authority_scope_digest": "sha256:" + ("a" * 64),
        "terminal_state": terminal_state,
        "terminal_reason": terminal_state,
        "provider_error_type": None,
        "provider_error_reason": None,
        "response_error": None,
        "usage_summary": {},
        "provider_trace_summary": {},
        "payload_persisted": False,
        "response_data_persisted": False,
    }


def started_payload() -> dict[str, object]:
    return dict(model_invocation_started_payload(**started_kwargs()))


def terminal_payload(terminal_state: str) -> dict[str, object]:
    return dict(model_invocation_terminal_payload(**terminal_kwargs(terminal_state)))
```

- [ ] **Step 2: Run the failing domain tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_model_invocations_domain -v
```

Expected: FAIL with `ModuleNotFoundError: No module named 'branespace.kernel.domain.model_invocations'`.

- [ ] **Step 3: Implement the domain module**

Create `branespace/kernel/domain/model_invocations.py` with explicit function signatures. Do not accept `**kwargs` in public builders.

Required constants:

```python
MODEL_INVOCATION_EVENT_SOURCE = "kernel.model.invocation"
MODEL_INVOCATION_SCHEMA_VERSION = 1
MODEL_INVOCATION_STARTED_EVENT_TYPE = "kernel.model.invocation.started"
MODEL_INVOCATION_COMPLETED_EVENT_TYPE = "kernel.model.invocation.completed"
MODEL_INVOCATION_FAILED_EVENT_TYPE = "kernel.model.invocation.failed"
MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE = "kernel.model.invocation.response_invalid"
MODEL_INVOCATION_TERMINAL_STATES = frozenset(("completed", "failed", "response_invalid"))
```

Required public API:

- `ModelInvocationValidationError`
- `model_invocation_started_payload` with keyword-only fields from `started_kwargs()` in the test file
- `model_invocation_terminal_payload` with keyword-only fields from `terminal_kwargs()` in the test file
- `parse_model_invocation_started_payload(payload: Mapping[str, Any]) -> Mapping[str, Any]`
- `parse_model_invocation_terminal_payload(payload: Mapping[str, Any]) -> Mapping[str, Any]`

Implementation rules:

- Use closed field sets for started and terminal payloads.
- Use `validate_payload` from `branespace.kernel.domain.events` before returning.
- Return `freeze_json_like(payload)`.
- Require `payload_persisted is False` and `response_data_persisted is False`.
- Require `usage_summary == {}` and `provider_trace_summary == {}` for this first slice.
- Reject unsupported `terminal_state` values before event append.
- Parse helpers must compare `frozenset(payload)` to the exact field set before delegating to the builders.

- [ ] **Step 4: Run domain tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_model_invocations_domain -v
```

Expected: PASS.

- [ ] **Step 5: Commit the domain contract**

Run:

```bash
git add branespace/kernel/domain/model_invocations.py tests/test_model_invocations_domain.py
git commit -m "Add model invocation event domain"
```

## Task 2: Move The Pure Model Id Extractor Into The Domain Contract

**Files:**

- Modify `branespace/kernel/domain/model_inference.py`
- Modify `branespace/app/services/model_inference/commands.py`
- Modify `tests/test_model_inference_contract.py`

- [ ] **Step 1: Add failing model id tests**

Add these tests to `ModelInferenceContractTests` in `tests/test_model_inference_contract.py`:

```python
    def test_selected_model_id_extracts_requested_model_id(self) -> None:
        payload = text_request_payload()
        payload["model"] = {"requested_model_id": "deterministic.echo"}

        self.assertEqual(selected_model_id(payload), "deterministic.echo")

    def test_selected_model_id_returns_none_for_missing_or_invalid_model_id(self) -> None:
        cases = (
            {},
            {"model": {}},
            {"model": {"requested_model_id": ""}},
            {"model": {"requested_model_id": " padded "}},
            {"model": {"requested_model_id": 123}},
            {"model": []},
            [],
        )
        for payload in cases:
            with self.subTest(payload=payload):
                self.assertIsNone(selected_model_id(payload))
```

Import `selected_model_id` from `branespace.kernel.domain.model_inference`.

- [ ] **Step 2: Run the failing model contract tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_model_inference_contract -v
```

Expected: FAIL because `selected_model_id` is not exported from the domain module.

- [ ] **Step 3: Move the helper**

Add this function to `branespace/kernel/domain/model_inference.py`:

```python
def selected_model_id(payload: Any) -> str | None:
    if not isinstance(payload, Mapping):
        return None
    model = payload.get("model", {})
    if not isinstance(model, Mapping):
        return None
    model_id = model.get("requested_model_id")
    if not isinstance(model_id, str):
        return None
    if not model_id or model_id != model_id.strip():
        return None
    return model_id
```

Then modify `branespace/app/services/model_inference/commands.py`:

- import `selected_model_id` from `branespace.kernel.domain.model_inference`;
- remove the local `selected_model_id` definition.

- [ ] **Step 4: Run model inference contract and scoped authority tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_model_inference_contract tests.test_model_inference_scoped_authority -v
```

Expected: PASS.

- [ ] **Step 5: Commit the extractor move**

Run:

```bash
git add branespace/kernel/domain/model_inference.py branespace/app/services/model_inference/commands.py tests/test_model_inference_contract.py
git commit -m "Move model id extraction to domain contract"
```

## Task 3: Add App-Service Event Recording Helpers

**Files:**

- Create `branespace/app/services/model_inference/invocation_events.py`
- Create `tests/test_model_inference_invocation_events.py`

- [ ] **Step 1: Write failing helper tests**

Create `tests/test_model_inference_invocation_events.py` with helper tests for context derivation and direct append:

```python
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.model_inference.invocation_events import (
    model_invocation_context_from_prepared,
    record_model_invocation_started_event,
    record_model_invocation_terminal_event,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.events.store import read_events_by_type
from branespace.kernel.domain.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from tests.test_model_inference_invocation import model_request
from tests.test_model_inference_scoped_authority import (
    SCOPED_MODEL_CALLER_PLUGIN_ID,
    SCOPED_MODEL_PROVIDER_ID,
    grant_scoped_model_infer,
    scoped_fixture,
)


class ModelInferenceInvocationEventHelperTests(unittest.TestCase):
    def test_context_derives_metadata_from_prepared_scoped_invocation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            prepared = prepared_scoped_invocation(app_home, plugin_source_root)

            context = model_invocation_context_from_prepared(prepared)

            self.assertIsNotNone(context)
            assert context is not None
            self.assertEqual(context.selected_model_id, "deterministic.echo")
            self.assertEqual(context.provider_class, "cloud_api")
            self.assertEqual(context.data_egress_class, "external_provider")
            self.assertEqual(context.authority_scope_schema_id, "model.infer.authority_scope.v1")
            self.assertTrue(context.authority_scope_digest.startswith("sha256:"))

    def test_started_and_terminal_events_are_appended_as_metadata_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            prepared = prepared_scoped_invocation(app_home, plugin_source_root)
            context = model_invocation_context_from_prepared(prepared)
            assert context is not None

            started = record_model_invocation_started_event(app_home=app_home, context=context)
            completed = record_model_invocation_terminal_event(
                app_home=app_home,
                context=context,
                terminal_state="completed",
                terminal_reason="provider handler returned a valid model response.",
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            )

            self.assertEqual(started.source, MODEL_INVOCATION_EVENT_SOURCE)
            self.assertEqual(completed.source, MODEL_INVOCATION_EVENT_SOURCE)
            events = read_events_by_type(
                database_path(app_home),
                event_types=(MODEL_INVOCATION_STARTED_EVENT_TYPE, MODEL_INVOCATION_COMPLETED_EVENT_TYPE),
            )
            self.assertEqual(
                [event.event_type for event in events],
                [MODEL_INVOCATION_STARTED_EVENT_TYPE, MODEL_INVOCATION_COMPLETED_EVENT_TYPE],
            )
            self.assertFalse(events[0].payload["payload_persisted"])
            self.assertFalse(events[1].payload["response_data_persisted"])
            self.assertNotIn("prompt", str(events[0].payload))
            self.assertNotIn("scoped:", str(events[1].payload))


def prepared_scoped_invocation(app_home: Path, plugin_source_root: Path):
    from branespace.app.services.model_inference import prepare_model_inference_provider_invocation

    return prepare_model_inference_provider_invocation(
        home=app_home,
        caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
        command_origin="local_cli",
        payload=model_request("hello"),
        provider_id=SCOPED_MODEL_PROVIDER_ID,
        plugin_source_roots=(plugin_source_root,),
    )
```

- [ ] **Step 2: Run the failing helper tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_model_inference_invocation_events -v
```

Expected: FAIL with `ModuleNotFoundError` for `branespace.app.services.model_inference.invocation_events`.

- [ ] **Step 3: Implement helper module without importing `commands.py`**

Create `branespace/app/services/model_inference/invocation_events.py`.

Required public API:

```text
MODEL_INVOCATION_RECORD_FAILED_REASON = "model_invocation_record_failed"
MODEL_RESPONSE_VALID_REASON = "provider handler returned a valid model response."

ModelInvocationEventContext dataclass fields:
  invocation_id: str
  command_name: str
  command_origin: str
  caller_plugin_id: str
  capability_name: str
  selected_provider_id: str
  selected_provider_plugin_id: str
  selected_model_id: str
  provider_class: str
  data_egress_class: str
  connection_type_id: str | None
  authority_scope_schema_id: str
  authority_scope_digest: str

model_invocation_context_from_prepared(
  prepared: PreparedCapabilityProviderInvocation,
) -> ModelInvocationEventContext | None

record_model_invocation_started_event(
  app_home: Path,
  context: ModelInvocationEventContext,
) -> Event

record_model_invocation_terminal_event(
  app_home: Path,
  context: ModelInvocationEventContext,
  terminal_state: str,
  terminal_reason: str,
  provider_error_type: str | None,
  provider_error_reason: str | None,
  response_error: str | None,
) -> Event

record_terminal_event_best_effort(
  app_home: Path,
  context: ModelInvocationEventContext,
  result: CapabilityProviderInvocationResult,
  terminal_reason: str | None = None,
) -> None
```

Implementation rules:

- Do not import from `branespace.app.services.model_inference.commands`.
- Import `selected_model_id` from `branespace.kernel.domain.model_inference`.
- Use `load_plugin_runtime_providers` directly to find the matching `ModelInferenceProviderAuthorityDescriptor`.
- Return `None` when preparation is not ready, the app home is missing, the request envelope is missing, the provider has no model authority descriptor, or the selected model id is unavailable.
- Use `ModelInferenceAuthorityScope.from_parts` to compute `authority_scope_schema_id` and `authority_scope_digest`.
- Append events through `SQLiteEventStore(connect_existing_database(database_path(app_home)))`.
- Build payloads through `model_invocation_started_payload` and `model_invocation_terminal_payload` before calling `SQLiteEventStore.append`.
- Map terminal event types from terminal states:

```python
_TERMINAL_EVENT_TYPES = {
    "completed": MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    "failed": MODEL_INVOCATION_FAILED_EVENT_TYPE,
    "response_invalid": MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
}
```

- Map invocation results to terminal states:

```python
def terminal_state_from_result(result: CapabilityProviderInvocationResult) -> str:
    if result.invocation_state == "succeeded":
        return "completed"
    if result.invocation_state == "response_invalid":
        return "response_invalid"
    return "failed"
```

- `record_terminal_event_best_effort` catches all exceptions from terminal recording and returns `None`.

- [ ] **Step 4: Run helper tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_model_inference_invocation_events -v
```

Expected: PASS for the direct helper tests.

- [ ] **Step 5: Commit event helpers**

Run:

```bash
git add branespace/app/services/model_inference/invocation_events.py tests/test_model_inference_invocation_events.py
git commit -m "Add model invocation event helpers"
```

## Task 4: Wire Events Into The Model Inference Invocation Path

**Files:**

- Modify `branespace/app/services/model_inference/commands.py`
- Modify `tests/test_model_inference_invocation_events.py`
- Modify `tests/test_model_inference_scoped_authority.py`

- [ ] **Step 1: Add failing integration tests**

Add a second test class to `tests/test_model_inference_invocation_events.py`:

```python
class ModelInferenceInvocationEventIntegrationTests(unittest.TestCase):
    def test_scoped_model_success_records_started_and_completed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, call_log_path = scoped_fixture(Path(tmpdir))
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")

            result = invoke_scoped_model(app_home, plugin_source_root, "hello")

            self.assertEqual(result.invocation_result.invocation_state, "succeeded")
            self.assertEqual(call_log_path.read_text(encoding="utf-8"), "called\n")
            self.assert_model_event_types(
                app_home,
                [MODEL_INVOCATION_STARTED_EVENT_TYPE, MODEL_INVOCATION_COMPLETED_EVENT_TYPE],
            )

    def test_scoped_model_provider_failure_records_started_and_failed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir), provider_raises=True)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")

            result = invoke_scoped_model(app_home, plugin_source_root, "hello")

            self.assertEqual(result.invocation_result.invocation_state, "provider_failed")
            self.assert_model_event_types(
                app_home,
                [MODEL_INVOCATION_STARTED_EVENT_TYPE, MODEL_INVOCATION_FAILED_EVENT_TYPE],
            )

    def test_scoped_model_response_invalid_records_started_and_response_invalid(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir), invalid_response=True)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")

            result = invoke_scoped_model(app_home, plugin_source_root, "hello")

            self.assertEqual(result.invocation_result.invocation_state, "response_invalid")
            self.assert_model_event_types(
                app_home,
                [MODEL_INVOCATION_STARTED_EVENT_TYPE, MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE],
            )

    def test_denied_scoped_model_records_no_model_invocation_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, call_log_path = scoped_fixture(Path(tmpdir))

            result = invoke_scoped_model(app_home, plugin_source_root, "blocked")

            self.assertEqual(result.invocation_result.invocation_state, "admission_denied")
            self.assertFalse(call_log_path.exists())
            self.assert_model_event_types(app_home, [])

    def assert_model_event_types(self, app_home: Path, expected: list[str]) -> None:
        events = read_events_by_type(
            database_path(app_home),
            event_types=(
                MODEL_INVOCATION_STARTED_EVENT_TYPE,
                MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                MODEL_INVOCATION_FAILED_EVENT_TYPE,
                MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
            ),
        )
        self.assertEqual([event.event_type for event in events], expected)
```

Add this helper:

```python
def invoke_scoped_model(app_home: Path, plugin_source_root: Path, text: str):
    from branespace.app.services.model_inference import invoke_model_inference_with_trace

    return invoke_model_inference_with_trace(
        home=app_home,
        caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
        command_origin="local_cli",
        payload=model_request(text),
        provider_id=SCOPED_MODEL_PROVIDER_ID,
        plugin_source_roots=(plugin_source_root,),
    )
```

Extend `scoped_fixture` in `tests/test_model_inference_scoped_authority.py` to accept `provider_raises: bool = False`, pass it through to `write_scoped_model_provider_fixture`, and make the generated handler raise `RuntimeError("deterministic provider failure")` after writing the call log when that flag is true.

- [ ] **Step 2: Run failing integration tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_model_inference_invocation_events -v
```

Expected: FAIL because `commands.py` does not record model invocation events yet.

- [ ] **Step 3: Wire `commands.py`**

Modify `invoke_prepared_model_inference_provider` in `branespace/app/services/model_inference/commands.py`:

1. Keep the existing `prepare_model_inference_provider_invocation_result` call first.
2. Keep non-ready results delegated to `_invoke_untyped_prepared_capability_provider(prepared)`.
3. Build a model invocation context for ready prepared invocations.
4. Append `started` before invoking the provider.
5. Return `model_invocation_record_failed_result(prepared)` when `started` append raises.
6. Invoke `_invoke_untyped_prepared_capability_provider(prepared)` exactly once after `started`.
7. Append a terminal event for provider failure or generic response invalidity.
8. Validate `ModelInferenceResponse.from_payload` for succeeded generic responses.
9. Convert model response contract failures into `_model_response_invalid_result` and append `response_invalid`.
10. Append `completed` after model response validation succeeds.

The body shape should be:

```python
prepared = prepare_model_inference_provider_invocation_result(
    prepared=prepared,
    original_payload=model_request_payload(prepared, {}),
)

if prepared.preparation.preparation_state != "ready":
    return _invoke_untyped_prepared_capability_provider(prepared)

model_event_context = model_invocation_context_from_prepared(prepared)
if model_event_context is not None:
    try:
        record_model_invocation_started_event(
            app_home=prepared.preparation.app_home,
            context=model_event_context,
        )
    except Exception:
        return model_invocation_record_failed_result(prepared)

result = _invoke_untyped_prepared_capability_provider(prepared)
if result.invocation_state != "succeeded" or result.response_envelope is None:
    if model_event_context is not None:
        record_terminal_event_best_effort(
            app_home=prepared.preparation.app_home,
            context=model_event_context,
            result=result,
        )
    return result

try:
    ModelInferenceResponse.from_payload(result.response_envelope.data)
except ModelInferenceContractValidationError as exc:
    invalid_result = _model_response_invalid_result(result=result, reason=str(exc))
    if model_event_context is not None:
        record_terminal_event_best_effort(
            app_home=prepared.preparation.app_home,
            context=model_event_context,
            result=invalid_result,
        )
    return invalid_result

if model_event_context is not None:
    record_terminal_event_best_effort(
        app_home=prepared.preparation.app_home,
        context=model_event_context,
        result=replace(result, invocation_reason=MODEL_RESPONSE_VALID_REASON),
    )
return result
```

Add the sanitized helper:

```python
def model_invocation_record_failed_result(
    prepared: PreparedCapabilityProviderInvocation,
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
        invocation_state="unavailable",
        invocation_reason=MODEL_INVOCATION_RECORD_FAILED_REASON,
        preparation=preparation,
        request_envelope=prepared.request_envelope,
        response_envelope=None,
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
    )
```

- [ ] **Step 4: Run integration tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_model_inference_invocation_events -v
```

Expected: PASS.

- [ ] **Step 5: Run adjacent regression tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_model_inference_invocation tests.test_model_inference_scoped_authority tests.test_http_capability_invocations -v
```

Expected: PASS. Existing generic capability trace expectations remain unchanged.

- [ ] **Step 6: Commit model invocation integration**

Run:

```bash
git add branespace/app/services/model_inference/commands.py tests/test_model_inference_invocation_events.py tests/test_model_inference_scoped_authority.py
git commit -m "Record durable model invocation facts"
```

## Task 5: Prove Started And Terminal Append Failure Semantics

**Files:**

- Modify `tests/test_model_inference_invocation_events.py`

- [ ] **Step 1: Add failure-semantics tests**

Add these tests to `ModelInferenceInvocationEventIntegrationTests`:

```python
    def test_started_append_failure_prevents_provider_call(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, call_log_path = scoped_fixture(Path(tmpdir))
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")

            from unittest.mock import patch

            with patch(
                "branespace.app.services.model_inference.commands."
                "record_model_invocation_started_event",
                side_effect=RuntimeError("event store unavailable"),
            ):
                result = invoke_scoped_model(app_home, plugin_source_root, "hello")

            self.assertEqual(result.invocation_result.invocation_state, "unavailable")
            self.assertEqual(
                result.invocation_result.invocation_reason,
                "model_invocation_record_failed",
            )
            self.assertFalse(call_log_path.exists())
            self.assert_model_event_types(app_home, [])

    def test_terminal_append_failure_returns_provider_result_without_fake_terminal(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, call_log_path = scoped_fixture(Path(tmpdir))
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")

            from unittest.mock import patch

            with patch(
                "branespace.app.services.model_inference.invocation_events."
                "record_model_invocation_terminal_event",
                side_effect=RuntimeError("terminal write failed"),
            ):
                result = invoke_scoped_model(app_home, plugin_source_root, "hello")

            self.assertEqual(result.invocation_result.invocation_state, "succeeded")
            self.assertEqual(result.trace_state, "recorded")
            self.assertEqual(call_log_path.read_text(encoding="utf-8"), "called\n")
            self.assert_model_event_types(app_home, [MODEL_INVOCATION_STARTED_EVENT_TYPE])
```

- [ ] **Step 2: Run the failure-semantics tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_model_inference_invocation_events -v
```

Expected: PASS.

- [ ] **Step 3: Commit failure semantics**

Run:

```bash
git add tests/test_model_inference_invocation_events.py
git commit -m "Test model invocation event failure semantics"
```

## Task 6: Add ADR-080 Architecture Guards

**Files:**

- Modify `tests/test_architecture.py`

- [ ] **Step 1: Add architecture guard tests**

Add this class near the existing model inference architecture guard:

```python
class DurableModelInvocationFactsArchitectureTests(unittest.TestCase):
    def test_adr_080_adds_no_model_invocation_projection_or_migration(self) -> None:
        offenders = []
        for path in sorted((PACKAGE_ROOT / "data_layer" / "sqlite").rglob("*")):
            if "__pycache__" in path.parts or not path.is_file():
                continue
            relative_path = path.relative_to(PACKAGE_ROOT)
            text = path.read_text(encoding="utf-8", errors="ignore").lower()
            if "model_invocation" in text or "model invocation" in text:
                offenders.append(str(relative_path))

        self.assertEqual(offenders, [])

    def test_adr_080_adds_no_http_model_invocation_routes(self) -> None:
        route_terms = ("model-invocation", "model_invocation", "model/invocation")
        offenders = []
        for path in sorted((PACKAGE_ROOT / "surfaces" / "http" / "routes").rglob("*.py")):
            for route_path, method in sorted(registered_http_route_path_methods(path)):
                if any(term in route_path for term in route_terms):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} registers {method} {route_path}")

        self.assertEqual(offenders, [])

    def test_adr_080_model_invocation_event_code_has_no_content_persistence_terms(self) -> None:
        checked_paths = (
            PACKAGE_ROOT / "kernel" / "domain" / "model_invocations.py",
            PACKAGE_ROOT / "app" / "services" / "model_inference" / "invocation_events.py",
        )
        forbidden_terms = (
            "prompt",
            "secret_ref",
            "api_key",
            "raw_secret",
            "provider_request",
            "provider_response",
            "response_body",
            "request_body",
            "headers",
            "credential_path",
        )
        offenders = []
        for path in checked_paths:
            source = path.read_text(encoding="utf-8")
            for term in forbidden_terms:
                if term in source:
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} contains {term}")

        self.assertEqual(offenders, [])
```

The existing `test_model_inference_first_slice_uses_no_provider_sdk_or_network_clients` already guards provider SDK imports and dependency declarations. Do not duplicate that dependency scan.

- [ ] **Step 2: Run architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture -v
```

Expected: PASS.

- [ ] **Step 3: Commit architecture guards**

Run:

```bash
git add tests/test_architecture.py
git commit -m "Guard durable model invocation boundaries"
```

## Task 7: Final Verification And Review

- [ ] **Step 1: Run focused suites**

Run:

```bash
.venv/bin/python -m unittest tests.test_model_invocations_domain tests.test_model_inference_contract tests.test_model_inference_invocation_events tests.test_model_inference_invocation tests.test_model_inference_scoped_authority -v
```

Expected: PASS.

- [ ] **Step 2: Run adjacent event, trace, HTTP, and architecture suites**

Run:

```bash
.venv/bin/python -m unittest tests.test_events tests.test_capability_invocation_traces tests.test_http_capability_invocations tests.test_architecture -v
```

Expected: PASS.

- [ ] **Step 3: Run style checks**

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

for `ruff check`; success output for `ruff format --check`; no output from `git diff --check`.

- [ ] **Step 4: Run the full unittest suite**

Run:

```bash
.venv/bin/python -m unittest -v
```

Expected: PASS.

- [ ] **Step 5: Request Subagent-Driven review**

Spawn a read-only review subagent with this brief:

```text
Review the ADR-080 implementation for durable model invocation facts.
Focus on: no provider call when started append fails; exactly one terminal
event is attempted after provider execution or response-contract failure; no
request content, output content, raw provider data, secret refs, or secret
values are persisted; generic capability traces are unchanged; no provider
SDKs, network clients, projection tables, HTTP routes, or Web Shell behavior
were added. Return findings first with file/line references, or state no
findings.
```

- [ ] **Step 6: Resolve review findings**

Run focused tests for any review fix, then rerun the relevant verification commands from this task.

- [ ] **Step 7: Final status check**

Run:

```bash
git status --short --branch
git log --oneline -8
```

Expected:

```text
## <current-branch>
```

with no modified or untracked files after the implementation commits are complete.

## Post-Implementation Notes

After this plan is implemented and merged, the next design should be the first trusted provider runtime slice. The likely order is:

1. one OpenAI provider implementation slice;
2. sibling Anthropic and Gemini provider slices after the OpenAI path proves the adapter pattern;
3. Ollama/local-runtime boundary separately, because local runtime availability and data egress semantics differ from cloud API calls.
