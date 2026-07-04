# Trusted Local Model Invocation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the first serious trusted local `model.infer` invocation command without adding assistant identity, HTTP/Web Shell behavior, provider defaults, model catalogs, or prompt/output persistence.

**Architecture:** Add a thin transport-neutral app-service wrapper inside `branespace.app.services.model_inference` that builds `model.infer.request.v1` from one text input, delegates to `invoke_model_inference_with_trace`, and returns a sanitized DTO. Add a CLI wrapper `branespace model-inference invoke` that requires explicit caller, provider, and model ids, reads `--input-text` or stdin, prints validated response text, and returns non-zero for non-succeeded model invocations.

**Tech Stack:** Python 3.14, unittest, SQLite event ledger, existing branespace model inference app service, existing capability permission/scoped authority substrate, ruff.

---

## Scope

Implement:

- `branespace.app.services.model_inference.invoke_local_model_inference`.
- A small `LocalModelInferenceInvocationResult` DTO.
- `branespace model-inference invoke`.
- Text-only `model.infer.request.v1` construction.
- Explicit `--caller-plugin-id`, `--provider-id`, and `--model-id`.
- `--input-text` plus stdin fallback.
- Sanitized CLI output derived from `model.infer.response.v1`.
- Non-zero model command exit for non-succeeded invocations and trace failures.
- Architecture guards for ADR-082.

Do not implement:

- first-party assistant plugin;
- synthetic caller identity;
- provider defaults;
- model defaults;
- model aliases;
- model catalogs;
- OpenAI-specific CLI shortcuts;
- `--payload-json` on `model-inference invoke`;
- HTTP or Web Shell model invocation route;
- prompt persistence;
- output persistence;
- conversation, message, artifact, memory, or agent behavior;
- streaming, files, URLs, multimodal input, or tool calls.

## File Structure

Create:

- `tests/test_model_inference_local_invocation.py`
  - Tests the transport-neutral app-service wrapper, request construction,
    explicit model id handling, scoped-authority delegation, text-output
    extraction, and metadata-only durable events.

Modify:

- `branespace/app/services/model_inference/dtos.py`
  - Replace the current docstring with `LocalModelInferenceInvocationResult`.
- `branespace/app/services/model_inference/commands.py`
  - Add local request construction, local invocation wrapper, result shaping,
    and text-output extraction.
- `branespace/app/services/model_inference/__init__.py`
  - Export the local wrapper, request builder, and DTO.
- `branespace/app/cli/main.py`
  - Add `model-inference invoke`, runner, stdin handling, output printer, and
    action-oriented exit semantics.
- `tests/test_cli.py`
  - Add CLI tests for help, success, stdin, empty input, denial exit, and trace
    failure exit.
- `tests/test_architecture.py`
  - Add ADR-082 guards for no assistant/synthetic caller, no model-specific
    HTTP/Web Shell route, no model defaults/catalogs/stores, and no
    `--payload-json` on the model-specific CLI command.

Do not modify:

- `branespace/kernel/**`
- `branespace/data_layer/**`
- `branespace/surfaces/http/**`
- `plugins/**`
- `shell/web/**`
- `pyproject.toml`

## Constants

Use these literals:

```python
LOCAL_MODEL_INPUT_EMPTY_REASON = "model input text must be non-empty."
LOCAL_MODEL_RESPONSE_UNAVAILABLE_REASON = "model response data unavailable."
```

The existing command decision continues to use:

```python
CAPABILITY_INVOCATION_COMMAND = "kernel.capability_invocations.invoke"
```

Do not add a new kernel command descriptor in this slice.

## Task 1: App-Service Local Model Invocation Wrapper

**Files:**

- Create: `tests/test_model_inference_local_invocation.py`
- Modify: `branespace/app/services/model_inference/dtos.py`
- Modify: `branespace/app/services/model_inference/commands.py`
- Modify: `branespace/app/services/model_inference/__init__.py`

- [ ] **Step 1: Write failing app-service tests**

Create `tests/test_model_inference_local_invocation.py`:

```python
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.capability_invocation_traces import (
    list_capability_invocation_traces,
)
from branespace.app.services.model_inference import (
    invoke_local_model_inference,
    local_model_inference_request_payload,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.events.store import read_events_by_type
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from tests.test_model_inference_scoped_authority import (
    SCOPED_MODEL_CALLER_PLUGIN_ID,
    SCOPED_MODEL_PROVIDER_ID,
    grant_scoped_model_infer,
    scoped_fixture,
)


class LocalModelInferenceInvocationTests(unittest.TestCase):
    def test_request_payload_builds_text_only_contract(self) -> None:
        payload = local_model_inference_request_payload(
            input_text="hello local",
            model_id="deterministic.echo",
        )

        self.assertEqual(
            payload,
            {
                "schema_version": 1,
                "input": [
                    {
                        "type": "text",
                        "text": "hello local",
                    },
                ],
                "generation": {},
                "model": {
                    "requested_model_id": "deterministic.echo",
                },
                "metadata": {},
            },
        )

    def test_scoped_invocation_returns_text_outputs_and_metadata_only_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, call_log_path = scoped_fixture(root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")

            result = invoke_local_model_inference(
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                input_text="hello local",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(result.invocation_state, "succeeded")
            self.assertEqual(result.trace_state, "recorded")
            self.assertEqual(result.caller_plugin_id, SCOPED_MODEL_CALLER_PLUGIN_ID)
            self.assertEqual(result.requested_provider_id, SCOPED_MODEL_PROVIDER_ID)
            self.assertEqual(result.selected_provider_id, SCOPED_MODEL_PROVIDER_ID)
            self.assertEqual(result.selected_model_id, "deterministic.echo")
            self.assertEqual(result.text_outputs, ("scoped: hello local",))
            self.assertEqual(call_log_path.read_text(encoding="utf-8"), "called\n")

            traces = list_capability_invocation_traces(home=app_home)
            trace = traces.traces[-1]
            self.assertEqual(trace.invocation_state, "succeeded")
            self.assertFalse(trace.payload_persisted)
            self.assertFalse(trace.response_data_persisted)

            events = read_events_by_type(
                database_path(app_home),
                event_types=(
                    MODEL_INVOCATION_STARTED_EVENT_TYPE,
                    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                ),
            )
            self.assertEqual(
                [event.event_type for event in events],
                [
                    MODEL_INVOCATION_STARTED_EVENT_TYPE,
                    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                ],
            )
            for event in events:
                self.assertFalse(event.payload["payload_persisted"])
                self.assertFalse(event.payload["response_data_persisted"])
                self.assertNotIn("hello local", str(event.payload))
                self.assertNotIn("scoped: hello local", str(event.payload))

    def test_scoped_authority_denial_returns_no_text_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, call_log_path = scoped_fixture(root)

            result = invoke_local_model_inference(
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                input_text="blocked local",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(result.invocation_state, "admission_denied")
            self.assertEqual(result.invocation_reason, "scoped model authority grant required")
            self.assertEqual(result.trace_state, "recorded")
            self.assertEqual(result.text_outputs, ())
            self.assertFalse(call_log_path.exists())

    def test_empty_text_is_rejected_before_model_path(self) -> None:
        with self.assertRaisesRegex(ValueError, "model input text must be non-empty."):
            invoke_local_model_inference(
                home=None,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                input_text=" \n\t ",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(),
            )


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the failing app-service tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_model_inference_local_invocation -v
```

Expected: FAIL with an import error for `invoke_local_model_inference` or
`local_model_inference_request_payload`.

- [ ] **Step 3: Add the local model invocation DTO**

Replace `branespace/app/services/model_inference/dtos.py` with:

```python
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class LocalModelInferenceInvocationResult:
    app_home: Path | None
    invocation_state: str
    invocation_reason: str
    command_name: str
    command_origin: str
    caller_plugin_id: str
    requested_provider_id: str | None
    selected_provider_id: str | None
    selected_provider_plugin_id: str | None
    selected_model_id: str
    provider_error_type: str | None
    provider_error_reason: str | None
    response_error: str | None
    trace_state: str
    trace_reason: str
    trace_event_id: str | None
    trace_event_sequence: int | None
    text_outputs: tuple[str, ...]
```

- [ ] **Step 4: Add local request construction and result shaping**

Modify `branespace/app/services/model_inference/commands.py`.

Add these imports:

```python
from branespace.kernel.domain.json_values import to_json_compatible
```

Extend the existing `branespace.kernel.domain.model_inference` import to
include:

```python
MODEL_INFER_REQUEST_SCHEMA_VERSION,
```

Add this import:

```python
from .dtos import LocalModelInferenceInvocationResult
```

Add these constants near the existing reason constants:

```python
LOCAL_MODEL_INPUT_EMPTY_REASON = "model input text must be non-empty."
```

Add these functions above `invoke_model_inference_with_trace`:

```python
def local_model_inference_request_payload(
    *,
    input_text: str,
    model_id: str,
) -> dict[str, Any]:
    if not isinstance(input_text, str) or not input_text.strip():
        raise ValueError(LOCAL_MODEL_INPUT_EMPTY_REASON)

    payload = {
        "schema_version": MODEL_INFER_REQUEST_SCHEMA_VERSION,
        "input": [
            {
                "type": "text",
                "text": input_text,
            },
        ],
        "generation": {},
        "model": {
            "requested_model_id": model_id,
        },
        "metadata": {},
    }
    request = ModelInferenceRequest.from_payload(payload)
    compatible_payload = to_json_compatible(request.payload)
    if not isinstance(compatible_payload, dict):
        raise ValueError("model inference request payload must be a JSON object.")
    return compatible_payload


def invoke_local_model_inference(
    *,
    home: Path | None,
    caller_plugin_id: str,
    provider_id: str,
    model_id: str,
    input_text: str,
    command_origin: str,
    plugin_source_roots: Iterable[Path] = (),
    vault: SecretVault | None = None,
) -> LocalModelInferenceInvocationResult:
    payload = local_model_inference_request_payload(
        input_text=input_text,
        model_id=model_id,
    )
    traced = invoke_model_inference_with_trace(
        home=home,
        caller_plugin_id=caller_plugin_id,
        command_origin=command_origin,
        payload=payload,
        provider_id=provider_id,
        plugin_source_roots=plugin_source_roots,
        vault=vault,
    )
    return local_model_inference_result_from_trace(
        traced=traced,
        selected_model_id=model_id,
    )


def local_model_inference_result_from_trace(
    *,
    traced: CapabilityProviderTracedInvocationResult,
    selected_model_id: str,
) -> LocalModelInferenceInvocationResult:
    invocation = traced.invocation_result
    selected = selected_metadata_from_invocation(invocation)
    return LocalModelInferenceInvocationResult(
        app_home=invocation.app_home,
        invocation_state=invocation.invocation_state,
        invocation_reason=invocation.invocation_reason,
        command_name=invocation.command_name,
        command_origin=invocation.command_origin,
        caller_plugin_id=invocation.caller_plugin_id,
        requested_provider_id=invocation.requested_provider_id,
        selected_provider_id=selected["selected_provider_id"],
        selected_provider_plugin_id=selected["selected_provider_plugin_id"],
        selected_model_id=selected_model_id,
        provider_error_type=invocation.provider_error_type,
        provider_error_reason=invocation.provider_error_reason,
        response_error=invocation.response_error,
        trace_state=traced.trace_state,
        trace_reason=traced.trace_reason,
        trace_event_id=traced.trace_event_id,
        trace_event_sequence=traced.trace_event_sequence,
        text_outputs=text_outputs_from_invocation(invocation),
    )


def selected_metadata_from_invocation(
    result: CapabilityProviderInvocationResult,
) -> dict[str, str | None]:
    request = result.request_envelope
    if request is not None:
        return {
            "selected_provider_id": getattr(request, "selected_provider_id", None),
            "selected_provider_plugin_id": getattr(
                request,
                "selected_provider_plugin_id",
                None,
            ),
        }

    preflight = getattr(result.preparation, "preflight", None)
    return {
        "selected_provider_id": getattr(preflight, "selected_provider_id", None),
        "selected_provider_plugin_id": getattr(
            preflight,
            "selected_provider_plugin_id",
            None,
        ),
    }


def text_outputs_from_invocation(
    result: CapabilityProviderInvocationResult,
) -> tuple[str, ...]:
    if result.response_envelope is None:
        return ()
    try:
        response = ModelInferenceResponse.from_payload(result.response_envelope.data)
    except ModelInferenceContractValidationError:
        return ()
    return response.text_outputs
```

- [ ] **Step 5: Export the local wrapper**

Modify `branespace/app/services/model_inference/__init__.py`.

Add these imported names:

```python
    invoke_local_model_inference,
    local_model_inference_request_payload,
```

Add this DTO import:

```python
from branespace.app.services.model_inference.dtos import LocalModelInferenceInvocationResult
```

Add these strings to `__all__`:

```python
    "LocalModelInferenceInvocationResult",
    "invoke_local_model_inference",
    "local_model_inference_request_payload",
```

- [ ] **Step 6: Run the app-service tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_model_inference_local_invocation -v
```

Expected: PASS.

- [ ] **Step 7: Run related model inference tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_model_inference_invocation tests.test_model_inference_scoped_authority tests.test_model_inference_invocation_events tests.test_model_inference_local_invocation -v
```

Expected: PASS.

- [ ] **Step 8: Commit Task 1**

Run:

```bash
git add branespace/app/services/model_inference/__init__.py branespace/app/services/model_inference/commands.py branespace/app/services/model_inference/dtos.py tests/test_model_inference_local_invocation.py
git commit -m "Add trusted local model invocation service"
```

## Task 2: CLI Model Inference Command

**Files:**

- Modify: `branespace/app/cli/main.py`
- Modify: `tests/test_cli.py`

- [ ] **Step 1: Add failing CLI tests**

Modify imports in `tests/test_cli.py`.

Change the model inference import to:

```python
from branespace.app.services.model_inference import LocalModelInferenceInvocationResult
```

Change the scoped authority import to include `grant_scoped_model_infer`:

```python
from tests.test_model_inference_scoped_authority import (
    SCOPED_MODEL_CALLER_PLUGIN_ID,
    SCOPED_MODEL_PROVIDER_ID,
    grant_scoped_model_infer,
    scoped_fixture,
)
```

Add these tests to `BranespaceCliTests` near the existing
`capability-invocations` tests:

```python
    def test_model_inference_help_describes_local_invoke(self) -> None:
        code, stdout, stderr = self.run_cli(["model-inference", "--help"])

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("Invoke models through trusted local model inference commands.", stdout)
        self.assertIn("invoke", stdout)

    def test_model_inference_invoke_reports_success_text_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")

            code, stdout, stderr = self.run_cli(
                [
                    "model-inference",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--input-text",
                    "hello cli",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            self.assertIn("Model inference: succeeded", stdout)
            self.assertIn(f"caller_plugin_id: {SCOPED_MODEL_CALLER_PLUGIN_ID}", stdout)
            self.assertIn(f"requested_provider_id: {SCOPED_MODEL_PROVIDER_ID}", stdout)
            self.assertIn(f"selected_provider_id: {SCOPED_MODEL_PROVIDER_ID}", stdout)
            self.assertIn("selected_model_id: deterministic.echo", stdout)
            self.assertIn("trace_state: recorded", stdout)
            self.assertRegex(stdout, r"(?m)^trace_event_sequence: [1-9][0-9]*$")
            self.assertIn("output_text:", stdout)
            self.assertIn("scoped: hello cli", stdout)
            self.assertNotIn("response_data_json:", stdout)

    def test_model_inference_invoke_reads_stdin_when_input_text_is_omitted(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")

            with patch("sys.stdin", io.StringIO("hello stdin")):
                code, stdout, stderr = self.run_cli(
                    [
                        "model-inference",
                        "invoke",
                        "--home",
                        str(app_home),
                        "--caller-plugin-id",
                        SCOPED_MODEL_CALLER_PLUGIN_ID,
                        "--provider-id",
                        SCOPED_MODEL_PROVIDER_ID,
                        "--model-id",
                        "deterministic.echo",
                        "--plugin-source-root",
                        str(plugin_source_root),
                    ]
                )

            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            self.assertIn("Model inference: succeeded", stdout)
            self.assertIn("scoped: hello stdin", stdout)

    def test_model_inference_invoke_denial_returns_nonzero(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)

            code, stdout, stderr = self.run_cli(
                [
                    "model-inference",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--input-text",
                    "blocked cli",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stderr, "")
            self.assertIn("Model inference: admission_denied", stdout)
            self.assertIn("scoped model authority grant required", stdout)
            self.assertIn("trace_state: recorded", stdout)
            self.assertIn("output_text: none", stdout)

    def test_model_inference_invoke_rejects_empty_input_before_home_creation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "model-inference",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--input-text",
                    " ",
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("model input text must be non-empty.", stderr)
            self.assertFalse(app_home.exists())

    def test_model_inference_invoke_returns_nonzero_for_trace_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            result = LocalModelInferenceInvocationResult(
                app_home=app_home,
                invocation_state="succeeded",
                invocation_reason="provider handler returned a JSON object.",
                command_name="kernel.capability_invocations.invoke",
                command_origin="local.cli",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                requested_provider_id=SCOPED_MODEL_PROVIDER_ID,
                selected_provider_id=SCOPED_MODEL_PROVIDER_ID,
                selected_provider_plugin_id="ai.branespace.fixture.scoped_model_provider",
                selected_model_id="deterministic.echo",
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
                trace_state="failed",
                trace_reason="trace event could not be recorded.",
                trace_event_id=None,
                trace_event_sequence=None,
                text_outputs=("scoped: trace failed",),
            )

            with patch("branespace.app.cli.main.invoke_local_model_inference") as invoke:
                invoke.return_value = result
                code, stdout, stderr = self.run_cli(
                    [
                        "model-inference",
                        "invoke",
                        "--home",
                        str(app_home),
                        "--caller-plugin-id",
                        SCOPED_MODEL_CALLER_PLUGIN_ID,
                        "--provider-id",
                        SCOPED_MODEL_PROVIDER_ID,
                        "--model-id",
                        "deterministic.echo",
                        "--input-text",
                        "trace failure",
                    ]
                )

            self.assertEqual(code, 1)
            self.assertEqual(stderr, "")
            self.assertIn("Model inference: succeeded", stdout)
            self.assertIn("trace_state: failed", stdout)
            self.assertIn("scoped: trace failed", stdout)
```

- [ ] **Step 2: Run the failing CLI tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli.BranespaceCliTests.test_model_inference_help_describes_local_invoke tests.test_cli.BranespaceCliTests.test_model_inference_invoke_reports_success_text_output tests.test_cli.BranespaceCliTests.test_model_inference_invoke_reads_stdin_when_input_text_is_omitted tests.test_cli.BranespaceCliTests.test_model_inference_invoke_denial_returns_nonzero tests.test_cli.BranespaceCliTests.test_model_inference_invoke_rejects_empty_input_before_home_creation tests.test_cli.BranespaceCliTests.test_model_inference_invoke_returns_nonzero_for_trace_failure -v
```

Expected: FAIL because `model-inference` is not a recognized command.

- [ ] **Step 3: Import the local model service in CLI**

Modify `branespace/app/cli/main.py`.

Add this import near the other app-service imports:

```python
from branespace.app.services.model_inference import (
    LocalModelInferenceInvocationResult,
    invoke_local_model_inference,
)
```

- [ ] **Step 4: Add the parser block**

In `build_parser`, add this block before the existing
`capability_invocations_parser = subcommands.add_parser(...)` block:

```python
    model_inference_parser = subcommands.add_parser(
        "model-inference",
        description="Invoke models through trusted local model inference commands.",
        help="Invoke models through trusted local model inference commands.",
    )
    model_inference_subcommands = model_inference_parser.add_subparsers(
        dest="model_inference_command",
        required=True,
    )
    model_inference_invoke_parser = model_inference_subcommands.add_parser(
        "invoke",
        help="Invoke a model provider through the trusted local CLI path.",
    )
    add_home_argument(model_inference_invoke_parser)
    add_plugin_source_roots_argument(model_inference_invoke_parser)
    model_inference_invoke_parser.add_argument(
        "--caller-plugin-id",
        required=True,
        help="Caller plugin id requesting model inference.",
    )
    model_inference_invoke_parser.add_argument(
        "--provider-id",
        required=True,
        help="Active model provider id to invoke.",
    )
    model_inference_invoke_parser.add_argument(
        "--model-id",
        required=True,
        help="Provider model id to request.",
    )
    model_inference_invoke_parser.add_argument(
        "--input-text",
        default=None,
        help="Text input to send. If omitted, stdin is read.",
    )
    model_inference_invoke_parser.set_defaults(func=run_model_inference_invoke)
```

- [ ] **Step 5: Add the runner and output helpers**

Add these functions near the existing capability invocation runners and
printers in `branespace/app/cli/main.py`:

```python
def run_model_inference_invoke(args: argparse.Namespace) -> int:
    try:
        result = invoke_local_model_inference(
            home=args.home,
            caller_plugin_id=args.caller_plugin_id,
            provider_id=args.provider_id,
            model_id=args.model_id,
            input_text=model_inference_input_text_from_args(args),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=plugin_source_roots_from_args(args),
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_local_model_inference_result(result)
    return 0 if local_model_inference_cli_succeeded(result) else 1


def model_inference_input_text_from_args(args: argparse.Namespace) -> str:
    if args.input_text is not None:
        return args.input_text
    return sys.stdin.read()


def local_model_inference_cli_succeeded(
    result: LocalModelInferenceInvocationResult,
) -> bool:
    return result.invocation_state == "succeeded" and result.trace_state != TRACE_FAILED_STATE


def print_local_model_inference_result(result: LocalModelInferenceInvocationResult) -> None:
    print(f"Branespace home: {result.app_home or 'none'}")
    print(f"Model inference: {result.invocation_state}")
    print(f"reason: {result.invocation_reason}")
    print(f"command_name: {result.command_name}")
    print(f"command_origin: {result.command_origin}")
    print(f"caller_plugin_id: {result.caller_plugin_id}")
    print(f"requested_provider_id: {result.requested_provider_id or 'none'}")
    print(f"selected_provider_id: {result.selected_provider_id or 'none'}")
    print(f"selected_provider_plugin_id: {result.selected_provider_plugin_id or 'none'}")
    print(f"selected_model_id: {result.selected_model_id}")
    print(f"provider_error_type: {result.provider_error_type or 'none'}")
    print(f"provider_error_reason: {result.provider_error_reason or 'none'}")
    print(f"response_error: {result.response_error or 'none'}")
    print(f"trace_state: {result.trace_state}")
    print(f"trace_reason: {result.trace_reason}")
    print(f"trace_event_id: {result.trace_event_id or 'none'}")
    print(f"trace_event_sequence: {result.trace_event_sequence or 'none'}")
    if not result.text_outputs:
        print("output_text: none")
        return
    print("output_text:")
    for text in result.text_outputs:
        print(text)
```

- [ ] **Step 6: Run the CLI tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli.BranespaceCliTests.test_model_inference_help_describes_local_invoke tests.test_cli.BranespaceCliTests.test_model_inference_invoke_reports_success_text_output tests.test_cli.BranespaceCliTests.test_model_inference_invoke_reads_stdin_when_input_text_is_omitted tests.test_cli.BranespaceCliTests.test_model_inference_invoke_denial_returns_nonzero tests.test_cli.BranespaceCliTests.test_model_inference_invoke_rejects_empty_input_before_home_creation tests.test_cli.BranespaceCliTests.test_model_inference_invoke_returns_nonzero_for_trace_failure -v
```

Expected: PASS.

- [ ] **Step 7: Run broader CLI regression tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli -v
```

Expected: PASS.

- [ ] **Step 8: Commit Task 2**

Run:

```bash
git add branespace/app/cli/main.py tests/test_cli.py
git commit -m "Add trusted local model inference CLI"
```

## Task 3: ADR-082 Architecture Guards

**Files:**

- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Add failing ADR-082 architecture tests**

Add this class near the existing model inference architecture tests in
`tests/test_architecture.py`:

```python
class TrustedLocalModelInvocationArchitectureTests(unittest.TestCase):
    def test_model_inference_cli_does_not_accept_raw_payload_or_defaults(self) -> None:
        cli_path = PACKAGE_ROOT / "app" / "cli" / "main.py"
        source = cli_path.read_text(encoding="utf-8")
        command_start = source.index(
            'model_inference_parser = subcommands.add_parser(\n        "model-inference",'
        )
        command_end = source.index(
            "capability_invocations_parser = subcommands.add_parser(",
            command_start,
        )
        command_block = source[command_start:command_end]
        forbidden_terms = (
            "--payload-json",
            "--provider-default",
            "--model-default",
            "--model-alias",
            "--connection-id",
        )

        offenders = [term for term in forbidden_terms if term in command_block]

        self.assertEqual(offenders, [])
        self.assertIn("--caller-plugin-id", command_block)
        self.assertIn("--provider-id", command_block)
        self.assertIn("--model-id", command_block)

    def test_trusted_local_model_invocation_adds_no_assistant_or_synthetic_caller(
        self,
    ) -> None:
        forbidden_terms = (
            "ai.branespace.core.local_assistant",
            "ai.branespace.core.assistant",
            "ai.branespace.host.local_cli",
            "synthetic_model_caller",
        )
        checked_roots = (
            PACKAGE_ROOT,
            PROJECT_ROOT / "plugins",
            PROJECT_ROOT / "shell",
        )
        offenders = []

        for root in checked_roots:
            if not root.exists():
                continue
            for path in sorted(root.rglob("*")):
                if not path.is_file() or "__pycache__" in path.parts:
                    continue
                if path.suffix not in {".py", ".json", ".js", ".ts", ".tsx", ".md"}:
                    continue
                if "generated" in path.parts:
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore")
                for term in forbidden_terms:
                    if term in text:
                        offenders.append(f"{path.relative_to(PROJECT_ROOT)} contains {term}")

        self.assertEqual(offenders, [])

    def test_trusted_local_model_invocation_adds_no_model_specific_http_or_web_shell_route(
        self,
    ) -> None:
        route_terms = (
            "model-inference",
            "model_inference",
            "model/inference",
            "model-infer",
            "model_infer",
            "model/infer",
        )
        web_shell_terms = (
            *route_terms,
            "invokeModelInference",
            "ModelInference",
            "modelInference",
        )
        offenders = []

        http_root = PACKAGE_ROOT / "surfaces" / "http"
        if http_root.exists():
            for path in sorted(http_root.rglob("*.py")):
                if "__pycache__" in path.parts:
                    continue
                for route_path, method in sorted(registered_http_route_path_methods(path)):
                    normalized_route_path = route_path.casefold()
                    if any(term in normalized_route_path for term in route_terms):
                        offenders.append(
                            f"{path.relative_to(PROJECT_ROOT)} registers {method} {route_path}"
                        )

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            if "generated" in Path(relative_path).parts:
                continue
            normalized_source = source.casefold()
            if any(term.casefold() in normalized_source for term in web_shell_terms):
                offenders.append(str(Path("shell") / "web" / "src" / relative_path))

        self.assertEqual(offenders, [])

    def test_trusted_local_model_invocation_adds_no_model_catalog_defaults_or_content_store(
        self,
    ) -> None:
        forbidden_terms = (
            "model_catalog",
            "model catalog",
            "default_model_id",
            "default provider",
            "prompt_store",
            "output_store",
            "conversation_id",
            "message_id",
        )
        checked_roots = (
            PACKAGE_ROOT,
            PROJECT_ROOT / "plugins",
        )
        offenders = []

        for root in checked_roots:
            for path in sorted(root.rglob("*.py")):
                if "__pycache__" in path.parts:
                    continue
                relative = path.relative_to(PROJECT_ROOT)
                if relative.parts[:2] == ("branespace", "kernel"):
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore")
                for term in forbidden_terms:
                    if term in text:
                        offenders.append(f"{relative} contains {term}")

        self.assertEqual(offenders, [])
```

- [ ] **Step 2: Run the new architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture.TrustedLocalModelInvocationArchitectureTests -v
```

Expected: PASS.

- [ ] **Step 3: Confirm guard source-scan assumptions**

Run:

```bash
rg -n "model_catalog|model catalog|default_model_id|default provider|prompt_store|output_store|conversation_id|message_id" branespace plugins -g '*.py'
```

Expected: no output. `rg` exits with code 1 when it finds no matches; that is
the expected result for this guard scan.

Run:

```bash
rg -n "ai\\.branespace\\.core\\.local_assistant|ai\\.branespace\\.core\\.assistant|ai\\.branespace\\.host\\.local_cli|synthetic_model_caller" branespace plugins shell -g '*.py' -g '*.json' -g '*.js' -g '*.ts' -g '*.tsx' -g '*.md'
```

Expected: no output. `rg` exits with code 1 when it finds no matches; that is
the expected result for this guard scan.

- [ ] **Step 4: Run all architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture -v
```

Expected: PASS.

- [ ] **Step 5: Commit Task 3**

Run:

```bash
git add tests/test_architecture.py
git commit -m "Guard trusted local model invocation boundary"
```

## Task 4: Final Verification

**Files:**

- No new files.

- [ ] **Step 1: Run focused model and CLI verification**

Run:

```bash
.venv/bin/python -m unittest tests.test_model_inference_local_invocation tests.test_model_inference_invocation tests.test_model_inference_scoped_authority tests.test_model_inference_invocation_events tests.test_cli tests.test_architecture -v
```

Expected: PASS.

- [ ] **Step 2: Run the full test suite**

Run:

```bash
.venv/bin/python -m unittest -q
```

Expected: PASS.

- [ ] **Step 3: Run lint and format checks**

Run:

```bash
.venv/bin/python -m ruff check branespace tests
```

Expected: PASS.

Run:

```bash
.venv/bin/python -m ruff format --check branespace tests
```

Expected: PASS.

- [ ] **Step 4: Check whitespace**

Run:

```bash
git diff --check
```

Expected: no output.

- [ ] **Step 5: Confirm branch state**

Run:

```bash
git status --short --branch
git log --oneline -5
```

Expected:

- branch is `codex/trusted-local-model-invocation-boundary`;
- worktree is clean after commits;
- recent commits include:
  - `Add trusted local model invocation service`
  - `Add trusted local model inference CLI`
  - `Guard trusted local model invocation boundary`

## Execution Notes

- Preserve the existing generic `capability-invocations invoke` command.
- Do not change `CAPABILITY_INVOCATION_COMMAND` in this slice.
- Do not add a new kernel command descriptor for `model-inference invoke`.
- Do not create or activate any first-party assistant plugin.
- Do not add HTTP/Web Shell model routes.
- Do not persist prompt text or output text.
- Keep all tests deterministic and network-free.
