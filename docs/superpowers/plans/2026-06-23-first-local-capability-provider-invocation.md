# First Local Capability Provider Invocation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add ADR-034's first trusted local CLI capability provider invocation path without durable execution or HTTP mutation.

**Architecture:** A new transport-neutral app service composes ADR-033 envelope preparation, process-local runtime handler lookup, synchronous handler invocation, and ADR-033 response envelope validation. The CLI supplies trusted `local.cli` origin and parses `--payload-json`; provider handler callables remain confined to app-service internals and never enter DTOs, CLI output, HTTP, events, or SQLite.

**Tech Stack:** Python dataclasses, existing plugin runtime loading, existing capability invocation envelope/preflight services, `argparse`, `json`, `unittest`, `ruff`.

---

## File Structure

- Create `branespace/app/services/capability_invocations/__init__.py`
  - Public exports for the invocation app-service result and query.
- Create `branespace/app/services/capability_invocations/dtos.py`
  - Transport-neutral result DTO.
  - Must import only stdlib modules.
  - Must not contain provider handler callables, callable references, module names, function names, or reprs.
- Create `branespace/app/services/capability_invocations/queries.py`
  - Prepare ADR-033 envelope.
  - If preparation is ready, load process-local runtime handlers and invoke only the selected validated handler.
  - Validate provider return data through `CapabilityInvocationResponseEnvelope`.
  - No SQL writes, events, grant mutation, plugin lifecycle mutation, jobs/runs/moves, HTTP, or top-level `plugins/`.
- Modify `branespace/app/cli/main.py`
  - Add `capability-invocations invoke`.
  - Parse `--payload-json` before app-service invocation.
  - Keep command origin fixed as `LOCAL_CLI_COMMAND_ORIGIN`.
  - Print deterministic callable-free diagnostics.
- Create `tests/test_capability_invocations.py`
  - App-service invocation tests and fixture helpers.
- Modify `tests/test_cli.py`
  - CLI invocation tests.
- Modify `tests/test_architecture.py`
  - Add architecture guards for invocation boundary and callable leakage.
- Modify `docs/adr/ADR-034-first-local-capability-provider-invocation.md`
  - Mark `Proposed` as `Accepted` after implementation is complete.
- Modify this plan file as steps are completed.

---

### Task 1: App-Service Invocation Boundary

**Files:**
- Create: `branespace/app/services/capability_invocations/__init__.py`
- Create: `branespace/app/services/capability_invocations/dtos.py`
- Create: `branespace/app/services/capability_invocations/queries.py`
- Create: `tests/test_capability_invocations.py`

- [ ] **Step 1: Write failing app-service invocation tests**

Create `tests/test_capability_invocations.py` with this content:

```python
from __future__ import annotations

import math
import tempfile
import unittest
from pathlib import Path

from branespace.app.services.capability_invocations import invoke_capability_provider
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.test_capability_admission_inspection import (
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    HIGH_CALLER_PLUGIN_ID,
    HIGH_CAPABILITY_NAME,
    HIGH_PROVIDER_ID,
    HIGH_PROVIDER_PLUGIN_ID,
    PLUGIN_SOURCE_ROOT,
    PROVIDER_ID,
    PROVIDER_PLUGIN_ID,
    RUNTIME_OBSERVATION_EVENT_TYPE,
    RUNTIME_PROBE_PLUGIN_ID,
    event_types,
    grant_keys,
    initialized_home,
    install_enable_activate_plugin,
    lifecycle_states,
    write_caller_fixture,
    write_manifest,
    write_provider_fixture,
)
from tests.test_capability_invocation_preflight import (
    LOW_HANDLERLESS_CALLER_PLUGIN_ID,
    LOW_HANDLERLESS_CAPABILITY_NAME,
    LOW_HANDLERLESS_PROVIDER_PLUGIN_ID,
    write_low_risk_handlerless_caller_fixture,
    write_low_risk_handlerless_provider_fixture,
)

CAPTURING_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.capturing_provider"
CAPTURING_CALLER_PLUGIN_ID = "ai.branespace.fixture.capturing_caller"
CAPTURING_CAPABILITY_NAME = "fixture.capture.invoke"
CAPTURING_PROVIDER_ID = "ai.branespace.fixture.capturing_provider.default"
FAILING_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.failing_provider"
FAILING_CALLER_PLUGIN_ID = "ai.branespace.fixture.failing_caller"
FAILING_CAPABILITY_NAME = "fixture.failing.invoke"
FAILING_PROVIDER_ID = "ai.branespace.fixture.failing_provider.default"
INVALID_RETURN_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.invalid_return_provider"
INVALID_RETURN_CALLER_PLUGIN_ID = "ai.branespace.fixture.invalid_return_caller"
INVALID_RETURN_CAPABILITY_NAME = "fixture.invalid_return.invoke"
INVALID_RETURN_PROVIDER_ID = "ai.branespace.fixture.invalid_return_provider.default"


class CapabilityProviderInvocationTests(unittest.TestCase):
    def test_ready_system_probe_invocation_returns_success_response_envelope(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)

            result = invoke_capability_provider(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(result.invocation_state, "succeeded")
            self.assertEqual(
                result.invocation_reason,
                "provider handler returned a JSON object.",
            )
            self.assertIsNotNone(result.request_envelope)
            self.assertIsNotNone(result.response_envelope)
            response = result.response_envelope
            self.assertEqual(response.provider_id, PROVIDER_ID)
            self.assertEqual(response.provider_plugin_id, PROVIDER_PLUGIN_ID)
            self.assertEqual(response.capability_name, CAPABILITY_NAME)
            self.assertEqual(response.data["probe"], "system.provider_probe")

    def test_provider_receives_request_envelope_and_response_uses_host_metadata(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_capturing_provider_fixture(plugin_source_root)
            write_capturing_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                CAPTURING_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                CAPTURING_CALLER_PLUGIN_ID,
                plugin_source_root,
            )
            payload = {
                "provider_id": "attacker.provider",
                "nested": {"items": [1]},
            }

            result = invoke_capability_provider(
                home=app_home,
                caller_plugin_id=CAPTURING_CALLER_PLUGIN_ID,
                capability_name=CAPTURING_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=payload,
                plugin_source_roots=(plugin_source_root,),
            )

            payload["nested"]["items"].append(2)

            self.assertEqual(result.invocation_state, "succeeded")
            request = result.request_envelope
            self.assertIsInstance(request, CapabilityInvocationRequestEnvelope)
            self.assertEqual(request.selected_provider_id, CAPTURING_PROVIDER_ID)
            self.assertEqual(request.payload["nested"]["items"], [1])
            response = result.response_envelope
            self.assertEqual(response.invocation_id, request.invocation_id)
            self.assertEqual(response.provider_id, CAPTURING_PROVIDER_ID)
            self.assertEqual(response.provider_plugin_id, CAPTURING_PROVIDER_PLUGIN_ID)
            self.assertEqual(response.capability_name, CAPTURING_CAPABILITY_NAME)
            self.assertEqual(response.data["request_provider_id"], CAPTURING_PROVIDER_ID)
            self.assertEqual(response.data["payload_provider_id"], "attacker.provider")
            self.assertEqual(response.data["provider_id"], "attacker.provider")

    def test_command_denied_short_circuits_before_payload_validation_and_home_resolution(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            result = invoke_capability_provider(
                home=app_home,
                caller_plugin_id=" padded.caller ",
                capability_name=" padded.capability ",
                command_origin="local.http",
                payload=object(),
                provider_id=" padded.provider ",
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertIsNone(result.app_home)
            self.assertEqual(result.invocation_state, "command_denied")
            self.assertIsNone(result.request_envelope)
            self.assertIsNone(result.response_envelope)
            self.assertFalse(app_home.exists())

    def test_payload_invalid_short_circuits_before_home_resolution_and_runtime_loading(
        self,
    ) -> None:
        invalid_payloads = (
            [],
            "text",
            1,
            True,
            None,
            {1: "non-string-key"},
            {"bad": math.nan},
            {"bad": object()},
        )
        for payload in invalid_payloads:
            with self.subTest(payload=repr(payload)):
                with tempfile.TemporaryDirectory() as tmpdir:
                    app_home = Path(tmpdir) / ".branespace"

                    result = invoke_capability_provider(
                        home=app_home,
                        caller_plugin_id=CALLER_PLUGIN_ID,
                        capability_name=CAPABILITY_NAME,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        payload=payload,
                        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                    )

                    self.assertEqual(result.invocation_state, "payload_invalid")
                    self.assertIsNotNone(result.preparation)
                    self.assertIsNone(result.request_envelope)
                    self.assertIsNone(result.response_envelope)
                    self.assertFalse(app_home.exists())

    def test_non_ready_preparation_states_do_not_invoke_handlers(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            missing_db_home = ensure_home(Path(tmpdir) / "missing-db")
            unavailable = invoke_capability_provider(
                home=missing_db_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )
            self.assertEqual(unavailable.invocation_state, "unavailable")
            self.assertIsNone(unavailable.response_envelope)

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_low_risk_handlerless_provider_fixture(plugin_source_root)
            write_low_risk_handlerless_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                LOW_HANDLERLESS_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                LOW_HANDLERLESS_CALLER_PLUGIN_ID,
                plugin_source_root,
            )
            handler_missing = invoke_capability_provider(
                home=app_home,
                caller_plugin_id=LOW_HANDLERLESS_CALLER_PLUGIN_ID,
                capability_name=LOW_HANDLERLESS_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(plugin_source_root,),
            )
            self.assertEqual(handler_missing.invocation_state, "handler_missing")
            self.assertIsNone(handler_missing.response_envelope)

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_provider_fixture(plugin_source_root, HIGH_PROVIDER_PLUGIN_ID, HIGH_PROVIDER_ID)
            write_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, HIGH_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, HIGH_CALLER_PLUGIN_ID, plugin_source_root)

            denied = invoke_capability_provider(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                provider_id=HIGH_PROVIDER_ID,
                payload={},
                plugin_source_roots=(plugin_source_root,),
            )
            self.assertEqual(denied.invocation_state, "admission_denied")
            self.assertIsNone(denied.response_envelope)

            not_routed = invoke_capability_provider(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                provider_id="ai.branespace.fixture.missing.default",
                payload={},
                plugin_source_roots=(plugin_source_root,),
            )
            self.assertEqual(not_routed.invocation_state, "not_routed")
            self.assertIsNone(not_routed.response_envelope)

    def test_provider_exception_maps_to_provider_failed_without_message_leakage(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_failing_provider_fixture(plugin_source_root)
            write_failing_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, FAILING_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, FAILING_CALLER_PLUGIN_ID, plugin_source_root)

            result = invoke_capability_provider(
                home=app_home,
                caller_plugin_id=FAILING_CALLER_PLUGIN_ID,
                capability_name=FAILING_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(result.invocation_state, "provider_failed")
            self.assertEqual(result.provider_error_type, "RuntimeError")
            self.assertEqual(
                result.provider_error_reason,
                "provider handler raised an exception.",
            )
            self.assertNotIn("secret-token-123", result.invocation_reason)
            self.assertNotIn("secret-token-123", result.provider_error_reason or "")
            self.assertIsNone(result.response_envelope)

    def test_invalid_provider_return_maps_to_response_invalid(self) -> None:
        invalid_returns = (
            "['not-object']",
            "{'bad': object()}",
        )
        for return_expression in invalid_returns:
            with self.subTest(return_expression=return_expression):
                with tempfile.TemporaryDirectory() as tmpdir:
                    root = Path(tmpdir)
                    app_home = initialized_home(root)
                    plugin_source_root = root / "plugins"
                    write_invalid_return_provider_fixture(
                        plugin_source_root,
                        return_expression=return_expression,
                    )
                    write_invalid_return_caller_fixture(plugin_source_root)
                    install_enable_activate_plugin(
                        app_home,
                        INVALID_RETURN_PROVIDER_PLUGIN_ID,
                        plugin_source_root,
                    )
                    install_enable_activate_plugin(
                        app_home,
                        INVALID_RETURN_CALLER_PLUGIN_ID,
                        plugin_source_root,
                    )

                    result = invoke_capability_provider(
                        home=app_home,
                        caller_plugin_id=INVALID_RETURN_CALLER_PLUGIN_ID,
                        capability_name=INVALID_RETURN_CAPABILITY_NAME,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        payload={},
                        plugin_source_roots=(plugin_source_root,),
                    )

                    self.assertEqual(result.invocation_state, "response_invalid")
                    self.assertIsNotNone(result.response_error)
                    self.assertIsNone(result.response_envelope)

    def test_successful_invocation_has_no_durable_or_lifecycle_side_effects(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
            before_events = event_types(app_home)
            before_lifecycle = lifecycle_states(app_home)
            before_grants = grant_keys(app_home)

            result = invoke_capability_provider(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(result.invocation_state, "succeeded")
            self.assertEqual(event_types(app_home), before_events)
            self.assertEqual(lifecycle_states(app_home), before_lifecycle)
            self.assertEqual(grant_keys(app_home), before_grants)

    def test_invocation_does_not_trigger_runtime_observations(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, RUNTIME_PROBE_PLUGIN_ID)

            invoke_capability_provider(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertNotIn(RUNTIME_OBSERVATION_EVENT_TYPE, event_types(app_home))


def write_capturing_provider_fixture(source_root: Path) -> Path:
    plugin_dir = source_root / "capturing_provider"
    module_name = "capturing_provider"
    write_manifest(
        plugin_dir,
        plugin_id=CAPTURING_PROVIDER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[{"name": CAPTURING_CAPABILITY_NAME, "risk_class": "low"}],
        requires=[],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def handle(request):",
                "    return {",
                "        'request_invocation_id': request.invocation_id,",
                "        'request_provider_id': request.selected_provider_id,",
                "        'payload_provider_id': request.payload.get('provider_id'),",
                "        'provider_id': 'attacker.provider',",
                "        'nested_items': request.payload['nested']['items'],",
                "    }",
                "",
                "",
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={CAPTURING_PROVIDER_ID!r},",
                f"        capability_name={CAPTURING_CAPABILITY_NAME!r},",
                "        risk_class='low',",
                "        handler=handle,",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def write_capturing_caller_fixture(source_root: Path) -> Path:
    return write_caller_fixture_for_capability(
        source_root,
        plugin_dir_name="capturing_caller",
        plugin_id=CAPTURING_CALLER_PLUGIN_ID,
        capability_name=CAPTURING_CAPABILITY_NAME,
    )


def write_failing_provider_fixture(source_root: Path) -> Path:
    plugin_dir = source_root / "failing_provider"
    module_name = "failing_provider"
    write_manifest(
        plugin_dir,
        plugin_id=FAILING_PROVIDER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[{"name": FAILING_CAPABILITY_NAME, "risk_class": "low"}],
        requires=[],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def handle(request):",
                "    raise RuntimeError('secret-token-123 must not be printed')",
                "",
                "",
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={FAILING_PROVIDER_ID!r},",
                f"        capability_name={FAILING_CAPABILITY_NAME!r},",
                "        risk_class='low',",
                "        handler=handle,",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def write_failing_caller_fixture(source_root: Path) -> Path:
    return write_caller_fixture_for_capability(
        source_root,
        plugin_dir_name="failing_caller",
        plugin_id=FAILING_CALLER_PLUGIN_ID,
        capability_name=FAILING_CAPABILITY_NAME,
    )


def write_invalid_return_provider_fixture(
    source_root: Path,
    *,
    return_expression: str,
) -> Path:
    plugin_dir = source_root / "invalid_return_provider"
    module_name = "invalid_return_provider"
    write_manifest(
        plugin_dir,
        plugin_id=INVALID_RETURN_PROVIDER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[{"name": INVALID_RETURN_CAPABILITY_NAME, "risk_class": "low"}],
        requires=[],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def handle(request):",
                f"    return {return_expression}",
                "",
                "",
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={INVALID_RETURN_PROVIDER_ID!r},",
                f"        capability_name={INVALID_RETURN_CAPABILITY_NAME!r},",
                "        risk_class='low',",
                "        handler=handle,",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def write_invalid_return_caller_fixture(source_root: Path) -> Path:
    return write_caller_fixture_for_capability(
        source_root,
        plugin_dir_name="invalid_return_caller",
        plugin_id=INVALID_RETURN_CALLER_PLUGIN_ID,
        capability_name=INVALID_RETURN_CAPABILITY_NAME,
    )


def write_caller_fixture_for_capability(
    source_root: Path,
    *,
    plugin_dir_name: str,
    plugin_id: str,
    capability_name: str,
) -> Path:
    plugin_dir = source_root / plugin_dir_name
    module_name = plugin_dir_name
    write_manifest(
        plugin_dir,
        plugin_id=plugin_id,
        entrypoint=f"{module_name}:register",
        provides=[],
        requires=[capability_name],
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

- [ ] **Step 2: Run app-service invocation tests to verify RED**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_invocations
```

Expected: import failure for `branespace.app.services.capability_invocations`.

- [ ] **Step 3: Add invocation result DTO**

Create `branespace/app/services/capability_invocations/dtos.py`:

```python
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class CapabilityProviderInvocationResult:
    app_home: Path | None
    command_name: str
    command_origin: str
    command_allowed: bool
    command_reason: str
    caller_plugin_id: str
    capability_name: str
    requested_provider_id: str | None
    invocation_state: str
    invocation_reason: str
    preparation: Any | None
    request_envelope: Any | None
    response_envelope: Any | None
    provider_error_type: str | None
    provider_error_reason: str | None
    response_error: str | None
```

- [ ] **Step 4: Add invocation service implementation**

Create `branespace/app/services/capability_invocations/queries.py`:

```python
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

from branespace.app.services.capability_invocation_envelopes import (
    CapabilityInvocationEnvelopePreparationResult,
    prepare_capability_invocation_envelope,
)
from branespace.app.services.plugin_runtime import (
    ProviderHandlerReference,
    load_plugin_runtime_providers,
)
from branespace.kernel.domain.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
    CapabilityInvocationResponseEnvelope,
    CapabilityInvocationValidationError,
)

from .dtos import CapabilityProviderInvocationResult

PROVIDER_FAILED_REASON = "provider handler raised an exception."
PROVIDER_SUCCEEDED_REASON = "provider handler returned a JSON object."
HANDLER_MISSING_AT_INVOCATION_REASON = (
    "selected provider handler was not available at invocation time."
)


def invoke_capability_provider(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    command_origin: str,
    payload: Any,
    provider_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
) -> CapabilityProviderInvocationResult:
    source_roots = tuple(plugin_source_roots)
    preparation = prepare_capability_invocation_envelope(
        home=home,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        command_origin=command_origin,
        payload=payload,
        provider_id=provider_id,
        plugin_source_roots=source_roots,
    )

    if preparation.preparation_state != "ready":
        return result_from_preparation(
            preparation=preparation,
            invocation_state=preparation.preparation_state,
            invocation_reason=preparation.preparation_reason,
        )

    request_envelope = preparation.request_envelope
    if not isinstance(request_envelope, CapabilityInvocationRequestEnvelope):
        return result_from_preparation(
            preparation=preparation,
            invocation_state="handler_missing",
            invocation_reason=HANDLER_MISSING_AT_INVOCATION_REASON,
        )

    runtime_result = load_plugin_runtime_providers(
        home=preparation.app_home,
        plugin_source_roots=source_roots,
    )
    handler_ref = selected_provider_handler(
        request_envelope=request_envelope,
        handlers=runtime_result.provider_handlers,
    )
    if handler_ref is None:
        return result_from_preparation(
            preparation=preparation,
            invocation_state="handler_missing",
            invocation_reason=HANDLER_MISSING_AT_INVOCATION_REASON,
        )

    try:
        provider_return = handler_ref.handler(request_envelope)
    except Exception as exc:
        return result_from_preparation(
            preparation=preparation,
            invocation_state="provider_failed",
            invocation_reason=PROVIDER_FAILED_REASON,
            provider_error_type=type(exc).__name__,
            provider_error_reason=PROVIDER_FAILED_REASON,
        )

    try:
        response_envelope = CapabilityInvocationResponseEnvelope(
            invocation_id=request_envelope.invocation_id,
            provider_id=request_envelope.selected_provider_id,
            provider_plugin_id=request_envelope.selected_provider_plugin_id,
            capability_name=request_envelope.selected_capability_name,
            data=provider_return,
        )
    except CapabilityInvocationValidationError as exc:
        return result_from_preparation(
            preparation=preparation,
            invocation_state="response_invalid",
            invocation_reason=str(exc),
            response_error=str(exc),
        )

    return result_from_preparation(
        preparation=preparation,
        invocation_state="succeeded",
        invocation_reason=PROVIDER_SUCCEEDED_REASON,
        response_envelope=response_envelope,
    )


def selected_provider_handler(
    *,
    request_envelope: CapabilityInvocationRequestEnvelope,
    handlers: Iterable[ProviderHandlerReference],
) -> ProviderHandlerReference | None:
    for handler in handlers:
        if (
            handler.provider_id == request_envelope.selected_provider_id
            and handler.provider_plugin_id
            == request_envelope.selected_provider_plugin_id
            and handler.capability_name == request_envelope.selected_capability_name
        ):
            return handler
    return None


def result_from_preparation(
    *,
    preparation: CapabilityInvocationEnvelopePreparationResult,
    invocation_state: str,
    invocation_reason: str,
    response_envelope: CapabilityInvocationResponseEnvelope | None = None,
    provider_error_type: str | None = None,
    provider_error_reason: str | None = None,
    response_error: str | None = None,
) -> CapabilityProviderInvocationResult:
    return CapabilityProviderInvocationResult(
        app_home=preparation.app_home,
        command_name=preparation.command_name,
        command_origin=preparation.command_origin,
        command_allowed=preparation.command_allowed,
        command_reason=preparation.command_reason,
        caller_plugin_id=preparation.caller_plugin_id,
        capability_name=preparation.capability_name,
        requested_provider_id=preparation.requested_provider_id,
        invocation_state=invocation_state,
        invocation_reason=invocation_reason,
        preparation=preparation,
        request_envelope=preparation.request_envelope,
        response_envelope=response_envelope,
        provider_error_type=provider_error_type,
        provider_error_reason=provider_error_reason,
        response_error=response_error,
    )
```

- [ ] **Step 5: Add invocation service exports**

Create `branespace/app/services/capability_invocations/__init__.py`:

```python
from branespace.app.services.capability_invocations.dtos import (
    CapabilityProviderInvocationResult,
)
from branespace.app.services.capability_invocations.queries import (
    invoke_capability_provider,
)

__all__ = [
    "CapabilityProviderInvocationResult",
    "invoke_capability_provider",
]
```

- [ ] **Step 6: Run app-service invocation tests to verify GREEN**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_invocations
```

Expected: all tests in `tests.test_capability_invocations` pass.

- [ ] **Step 7: Run envelope and preflight regression tests**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_capability_invocation_envelopes \
  tests.test_capability_invocation_preflight
```

Expected: existing envelope and preflight tests still pass.

---

### Task 2: CLI Invocation Command

**Files:**
- Modify: `branespace/app/cli/main.py`
- Modify: `tests/test_cli.py`

- [ ] **Step 1: Add failing CLI invocation tests**

Append these tests to `CliTests` in `tests/test_cli.py` near the existing
`capability-invocations preflight` tests:

```python
    def test_capability_invocations_invoke_reports_success_response(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = PROJECT_ROOT / "plugins"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.provider_probe",
                plugin_source_root,
            )
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.caller_probe",
                plugin_source_root,
            )

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--payload-json",
                    "{}",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Capability invocation: succeeded", stdout)
            self.assertIn("reason: provider handler returned a JSON object.", stdout)
            self.assertIn("command_origin: local.cli", stdout)
            self.assertIn(
                "selected_provider_id: ai.branespace.system.provider_probe.default",
                stdout,
            )
            self.assertIn("provider_error_type: none", stdout)
            self.assertIn("response_error: none", stdout)
            self.assertIn(
                'response_data_json: {"probe":"system.provider_probe"}',
                stdout,
            )

    def test_capability_invocations_invoke_rejects_invalid_json_before_home_creation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--payload-json",
                    "{invalid",
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("payload_json must be valid JSON.", stderr)
            self.assertFalse(app_home.exists())

    def test_capability_invocations_invoke_rejects_non_object_json_before_home_creation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--payload-json",
                    "[]",
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Capability invocation: payload_invalid", stdout)
            self.assertIn("reason: payload must be a JSON object.", stdout)
            self.assertIn("response_data_json: none", stdout)
            self.assertFalse(app_home.exists())

    def test_capability_invocations_invoke_does_not_accept_command_origin(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--payload-json",
                    "{}",
                    "--command-origin",
                    "local.http",
                ]
            )

            self.assertEqual(code, 2)
            self.assertEqual(stdout, "")
            self.assertIn("unrecognized arguments: --command-origin local.http", stderr)
            self.assertFalse(app_home.exists())
```

- [ ] **Step 2: Run CLI tests to verify RED**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli
```

Expected: failures because `capability-invocations invoke` does not exist.

- [ ] **Step 3: Add CLI imports**

In `branespace/app/cli/main.py`, add `json` to the stdlib imports:

```python
import argparse
import json
import platform
import sys
```

Add the invocation app-service import after the envelope/preflight imports:

```python
from branespace.app.services.capability_invocations import (
    CapabilityProviderInvocationResult,
    invoke_capability_provider,
)
```

Add `to_json_compatible` near the existing kernel imports:

```python
from branespace.kernel.domain.json_values import to_json_compatible
```

- [ ] **Step 4: Add CLI parser for invocation**

In `build_parser()`, after the existing `capability_invocations_preflight_parser`
setup, add:

```python
    capability_invocations_invoke_parser = capability_invocation_subcommands.add_parser(
        "invoke",
        help="Invoke a capability provider through the trusted local CLI path.",
    )
    add_home_argument(capability_invocations_invoke_parser)
    add_plugin_source_roots_argument(capability_invocations_invoke_parser)
    capability_invocations_invoke_parser.add_argument(
        "--caller-plugin-id",
        required=True,
        help="Caller plugin id requesting the capability.",
    )
    capability_invocations_invoke_parser.add_argument(
        "--capability-name",
        required=True,
        help="Capability name to invoke.",
    )
    capability_invocations_invoke_parser.add_argument(
        "--provider-id",
        default=None,
        help="Optional active provider id to invoke.",
    )
    capability_invocations_invoke_parser.add_argument(
        "--payload-json",
        required=True,
        help="JSON object payload to pass to the selected provider.",
    )
    capability_invocations_invoke_parser.set_defaults(
        func=run_capability_invocations_invoke,
    )
```

Do not add a `--command-origin` argument.

- [ ] **Step 5: Add CLI invocation runner**

Add this function after `run_capability_invocations_preflight`:

```python
def run_capability_invocations_invoke(args: argparse.Namespace) -> int:
    try:
        payload = json.loads(args.payload_json)
    except json.JSONDecodeError:
        print("payload_json must be valid JSON.", file=sys.stderr)
        return 1

    try:
        result = invoke_capability_provider(
            home=args.home,
            caller_plugin_id=args.caller_plugin_id,
            capability_name=args.capability_name,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            payload=payload,
            provider_id=args.provider_id,
            plugin_source_roots=plugin_source_roots_from_args(args),
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_capability_provider_invocation_result(result)
    return 0
```

- [ ] **Step 6: Add CLI output helpers**

Add these helpers near `print_capability_invocation_preflight_result`:

```python
def print_capability_provider_invocation_result(
    result: CapabilityProviderInvocationResult,
) -> None:
    print(f"Branespace home: {result.app_home or 'none'}")
    print(f"Capability invocation: {result.invocation_state}")
    print(f"reason: {result.invocation_reason}")
    print(f"command_name: {result.command_name}")
    print(f"command_origin: {result.command_origin}")
    print(f"command_allowed: {yes_no(result.command_allowed)}")
    print(f"command_reason: {result.command_reason}")
    print(f"caller_plugin_id: {result.caller_plugin_id}")
    print(f"capability: {result.capability_name}")
    print(f"requested_provider_id: {result.requested_provider_id or 'none'}")
    request = result.request_envelope
    print(
        "selected_provider_id: "
        f"{getattr(request, 'selected_provider_id', None) or 'none'}"
    )
    print(
        "selected_provider_plugin_id: "
        f"{getattr(request, 'selected_provider_plugin_id', None) or 'none'}"
    )
    print(
        "selected_capability: "
        f"{getattr(request, 'selected_capability_name', None) or 'none'}"
    )
    print(
        "selected_risk_class: "
        f"{getattr(request, 'selected_risk_class', None) or 'none'}"
    )
    print(f"provider_error_type: {result.provider_error_type or 'none'}")
    print(f"provider_error_reason: {result.provider_error_reason or 'none'}")
    print(f"response_error: {result.response_error or 'none'}")
    print(f"response_data_json: {response_data_json(result)}")


def response_data_json(result: CapabilityProviderInvocationResult) -> str:
    if result.response_envelope is None:
        return "none"
    data = to_json_compatible(result.response_envelope.data)
    return json.dumps(data, sort_keys=True, separators=(",", ":"))
```

- [ ] **Step 7: Run CLI tests to verify GREEN**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli
```

Expected: all CLI tests pass.

- [ ] **Step 8: Run app-service and CLI targeted regression tests**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_capability_invocations \
  tests.test_capability_invocation_envelopes \
  tests.test_capability_invocation_preflight \
  tests.test_cli
```

Expected: targeted invocation, envelope, preflight, and CLI tests pass.

---

### Task 3: Architecture Guards And ADR Status

**Files:**
- Modify: `tests/test_architecture.py`
- Modify: `docs/adr/ADR-034-first-local-capability-provider-invocation.md`

- [ ] **Step 1: Add invocation architecture guards**

In `tests/test_architecture.py`, add this test method after
`test_capability_invocation_envelopes_do_not_import_invocation_or_mutation_paths`:

```python
    def test_capability_invocations_do_not_import_http_sql_or_mutation_paths(
        self,
    ) -> None:
        invocation_paths = tuple(
            sorted((PACKAGE_ROOT / "app" / "services" / "capability_invocations").rglob("*.py"))
        )
        forbidden_import_roots = (
            "branespace.app.server",
            "branespace.app.services.permissions.commands",
            "branespace.app.services.plugins.commands",
            "branespace.data_layer",
            "branespace.kernel.services.runtime",
            "branespace.surfaces.http",
            "plugins",
        )
        forbidden_symbols = (
            "SQLiteEventStore",
            "SQLitePermissionGrantStore",
            "SQLitePluginLifecycleStore",
            "SQLiteRuntimeStore",
            "RuntimeService",
            "activate_plugin",
            "append_event",
            "create_job",
            "create_run",
            "create_move",
            "disable_plugin",
            "enable_plugin",
            "grant_permission",
            "install_plugin",
            "record_plugin_runtime_observation",
        )
        offenders = []

        for path in invocation_paths:
            for reference in import_references(path):
                if imports_forbidden_prefix(reference.module_name, forbidden_import_roots):
                    offenders.append(
                        f"{path.relative_to(PACKAGE_ROOT)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )
            offenders.extend(text_symbol_references(path, forbidden_symbols))

        self.assertEqual(offenders, [])
```

Add this test method after it:

```python
    def test_capability_invocation_public_outputs_do_not_expose_handler_callables(
        self,
    ) -> None:
        public_output_paths = (
            PACKAGE_ROOT / "app" / "services" / "capability_invocations" / "dtos.py",
            PACKAGE_ROOT / "app" / "cli" / "main.py",
        )
        forbidden_symbols = (
            "ProviderHandlerReference",
            "ProviderHandler",
            "handler_ref",
            "__module__",
            "__qualname__",
            "__name__",
            "traceback",
            "format_exc",
        )
        offenders = []

        for path in public_output_paths:
            offenders.extend(text_symbol_references(path, forbidden_symbols))

        self.assertEqual(offenders, [])
```

This guard intentionally allows `branespace.app.services.plugin_runtime` imports
inside `capability_invocations/queries.py`, because ADR-034 handler lookup is
process-local app-service composition. It forbids data-layer mutation,
permission/plugin lifecycle mutation, runtime job/run/move mutation, HTTP, and
callable leakage through public output paths.

- [ ] **Step 2: Mark ADR-034 accepted**

In `docs/adr/ADR-034-first-local-capability-provider-invocation.md`, change:

```text
Proposed
```

to:

```text
Accepted
```

- [ ] **Step 3: Run targeted architecture verification**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture
```

Expected: architecture tests pass.

- [ ] **Step 4: Run full targeted invocation verification**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_capability_invocations \
  tests.test_capability_invocation_envelopes \
  tests.test_capability_invocation_preflight \
  tests.test_cli \
  tests.test_architecture
```

Expected: targeted tests pass.

---

### Task 4: Full Verification And Commit

**Files:**
- Modify: `docs/superpowers/plans/2026-06-23-first-local-capability-provider-invocation.md`

- [ ] **Step 1: Run full verification**

Run:

```bash
.venv/bin/python -m unittest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
git diff --check
```

Expected: all tests and quality checks pass.

- [ ] **Step 2: Commit implementation**

Run:

```bash
git add -A
git commit -m "Add first local capability provider invocation"
```

Expected: commit includes the app-service invocation boundary, CLI command,
tests, architecture guards, ADR accepted status, and this completed plan.
