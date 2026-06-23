# Capability Invocation Envelope Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the ADR-033 process-local capability invocation envelope boundary without invoking providers or adding durable execution.

**Architecture:** Kernel domain owns the pure JSON-object envelope contracts. A new transport-neutral app service composes command admission, generic payload validation, and ADR-032 handler-aware preflight to prepare a request envelope only when all gates are ready. No HTTP, CLI, SQL, migration, event, grant mutation, lifecycle mutation, or provider execution code is added.

**Tech Stack:** Python dataclasses, existing `branespace.kernel.domain.json_values`, existing command policy and invocation preflight services, `unittest`, `ruff`.

---

## File Structure

- Create `branespace/kernel/domain/capability_invocations.py`
  - Pure domain contracts for request and response envelopes.
  - JSON-object freezing helper for invocation payloads and response data.
  - No imports from app, data-layer, HTTP, plugin runtime, or top-level `plugins/`.
- Create `branespace/app/services/capability_invocation_envelopes/__init__.py`
  - Public exports for the new app-service query and result DTO.
- Create `branespace/app/services/capability_invocation_envelopes/dtos.py`
  - Transport-neutral preparation result DTO.
  - May reference preflight DTOs and kernel envelope DTOs; must not contain handler callables.
- Create `branespace/app/services/capability_invocation_envelopes/queries.py`
  - Command-first envelope preparation flow.
  - Validates payload before runtime loading when command admission allows.
  - Calls ADR-032 preflight only after command and payload gates pass.
- Modify `branespace/app/services/capability_invocation_preflights/queries.py`
  - Extract a reusable `decide_capability_invocation_command(...)` helper so preflight and envelope preparation use exactly the same command policy.
- Modify `branespace/app/services/capability_invocation_preflights/__init__.py`
  - Export the command decision helper.
- Create `tests/test_capability_invocation_envelopes.py`
  - Kernel envelope tests and app-service envelope preparation tests.
- Modify `tests/test_architecture.py`
  - Add guard for the new envelope app-service package.
- Modify `docs/adr/ADR-033-capability-invocation-envelope-boundary.md`
  - Mark `Proposed` as `Accepted` after implementation is complete.
- Modify this plan file as steps are completed.

---

### Task 1: Kernel Envelope Contracts

**Files:**
- Create: `branespace/kernel/domain/capability_invocations.py`
- Create: `tests/test_capability_invocation_envelopes.py`

- [ ] **Step 1: Write failing kernel envelope tests**

Create `tests/test_capability_invocation_envelopes.py` with this initial content:

```python
from __future__ import annotations

import math
import tempfile
import unittest
from pathlib import Path
from types import MappingProxyType
from uuid import UUID

from branespace.kernel.domain.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
    CapabilityInvocationResponseEnvelope,
    CapabilityInvocationValidationError,
    freeze_invocation_json_object,
)


class CapabilityInvocationEnvelopeDomainTests(unittest.TestCase):
    def test_request_envelope_freezes_payload_and_preserves_host_metadata(self) -> None:
        payload = {"prompt": "observe", "nested": {"items": [1, True, None]}}
        envelope = CapabilityInvocationRequestEnvelope(
            invocation_id="invocation-1",
            command_name="kernel.capability_invocations.invoke",
            command_origin="local.cli",
            caller_plugin_id="ai.branespace.fixture.caller",
            capability_name="fixture.observe",
            requested_provider_id=None,
            selected_provider_id="ai.branespace.fixture.provider.default",
            selected_provider_plugin_id="ai.branespace.fixture.provider",
            selected_capability_name="fixture.observe",
            selected_risk_class="low",
            payload=payload,
        )

        payload["prompt"] = "mutated"
        payload["nested"]["items"].append("mutated")

        self.assertIsInstance(envelope.payload, MappingProxyType)
        self.assertEqual(envelope.payload["prompt"], "observe")
        self.assertEqual(envelope.payload["nested"]["items"], [1, True, None])
        with self.assertRaises(TypeError):
            envelope.payload["prompt"] = "blocked"

    def test_request_payload_keys_do_not_override_host_metadata(self) -> None:
        envelope = CapabilityInvocationRequestEnvelope(
            invocation_id="invocation-1",
            command_name="kernel.capability_invocations.invoke",
            command_origin="local.cli",
            caller_plugin_id="ai.branespace.fixture.caller",
            capability_name="fixture.observe",
            requested_provider_id="ai.branespace.fixture.provider.default",
            selected_provider_id="ai.branespace.fixture.provider.default",
            selected_provider_plugin_id="ai.branespace.fixture.provider",
            selected_capability_name="fixture.observe",
            selected_risk_class="low",
            payload={
                "selected_provider_id": "attacker.override",
                "command_origin": "local.http",
            },
        )

        self.assertEqual(
            envelope.selected_provider_id,
            "ai.branespace.fixture.provider.default",
        )
        self.assertEqual(envelope.command_origin, "local.cli")
        self.assertEqual(envelope.payload["selected_provider_id"], "attacker.override")

    def test_request_payload_must_be_json_object(self) -> None:
        invalid_payloads = (
            [],
            "text",
            1,
            True,
            None,
            {1: "non-string-key"},
            {"bad": math.nan},
            {"bad": math.inf},
            {"bad": b"bytes"},
            {"bad": {"set-value"}},
            {"bad": ("tuple",)},
            {"bad": object()},
            {"bad": lambda: None},
        )

        for payload in invalid_payloads:
            with self.subTest(payload=repr(payload)):
                with self.assertRaises(CapabilityInvocationValidationError):
                    CapabilityInvocationRequestEnvelope(
                        invocation_id="invocation-1",
                        command_name="kernel.capability_invocations.invoke",
                        command_origin="local.cli",
                        caller_plugin_id="ai.branespace.fixture.caller",
                        capability_name="fixture.observe",
                        requested_provider_id=None,
                        selected_provider_id="ai.branespace.fixture.provider.default",
                        selected_provider_plugin_id="ai.branespace.fixture.provider",
                        selected_capability_name="fixture.observe",
                        selected_risk_class="low",
                        payload=payload,
                    )

    def test_response_envelope_freezes_data_and_rejects_non_json_data(self) -> None:
        data = {"ok": True, "items": [{"value": 1}]}
        envelope = CapabilityInvocationResponseEnvelope(
            invocation_id="invocation-1",
            provider_id="ai.branespace.fixture.provider.default",
            provider_plugin_id="ai.branespace.fixture.provider",
            capability_name="fixture.observe",
            data=data,
        )
        data["items"][0]["value"] = 2

        self.assertEqual(envelope.data["items"][0]["value"], 1)
        self.assertIsInstance(envelope.data, MappingProxyType)

        with self.assertRaises(CapabilityInvocationValidationError):
            CapabilityInvocationResponseEnvelope(
                invocation_id="invocation-1",
                provider_id="ai.branespace.fixture.provider.default",
                provider_plugin_id="ai.branespace.fixture.provider",
                capability_name="fixture.observe",
                data=["not-object"],
            )

    def test_freeze_invocation_json_object_returns_immutable_copy(self) -> None:
        original = {"nested": {"items": [1, 2]}}
        frozen = freeze_invocation_json_object("payload", original)
        original["nested"]["items"].append(3)

        self.assertEqual(frozen["nested"]["items"], [1, 2])
        with self.assertRaises(TypeError):
            frozen["nested"] = {}
```

- [ ] **Step 2: Run kernel envelope tests to verify RED**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_invocation_envelopes
```

Expected: import failure for `branespace.kernel.domain.capability_invocations`.

- [ ] **Step 3: Add kernel envelope implementation**

Create `branespace/kernel/domain/capability_invocations.py`:

```python
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)


class CapabilityInvocationValidationError(ValueError):
    """Raised when capability invocation envelope data violates invariants."""


@dataclass(frozen=True)
class CapabilityInvocationRequestEnvelope:
    invocation_id: str
    command_name: str
    command_origin: str
    caller_plugin_id: str
    capability_name: str
    requested_provider_id: str | None
    selected_provider_id: str
    selected_provider_plugin_id: str
    selected_capability_name: str
    selected_risk_class: str
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "invocation_id",
            require_non_empty("invocation_id", self.invocation_id),
        )
        object.__setattr__(
            self,
            "command_name",
            require_non_empty("command_name", self.command_name),
        )
        object.__setattr__(
            self,
            "command_origin",
            require_non_empty("command_origin", self.command_origin),
        )
        object.__setattr__(
            self,
            "caller_plugin_id",
            require_non_empty("caller_plugin_id", self.caller_plugin_id),
        )
        object.__setattr__(
            self,
            "capability_name",
            require_non_empty("capability_name", self.capability_name),
        )
        if self.requested_provider_id is not None:
            object.__setattr__(
                self,
                "requested_provider_id",
                require_non_empty("requested_provider_id", self.requested_provider_id),
            )
        object.__setattr__(
            self,
            "selected_provider_id",
            require_non_empty("selected_provider_id", self.selected_provider_id),
        )
        object.__setattr__(
            self,
            "selected_provider_plugin_id",
            require_non_empty(
                "selected_provider_plugin_id",
                self.selected_provider_plugin_id,
            ),
        )
        object.__setattr__(
            self,
            "selected_capability_name",
            require_non_empty("selected_capability_name", self.selected_capability_name),
        )
        object.__setattr__(
            self,
            "selected_risk_class",
            require_non_empty("selected_risk_class", self.selected_risk_class),
        )
        object.__setattr__(
            self,
            "payload",
            freeze_invocation_json_object("payload", self.payload),
        )


@dataclass(frozen=True)
class CapabilityInvocationResponseEnvelope:
    invocation_id: str
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    data: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "invocation_id",
            require_non_empty("invocation_id", self.invocation_id),
        )
        object.__setattr__(
            self,
            "provider_id",
            require_non_empty("provider_id", self.provider_id),
        )
        object.__setattr__(
            self,
            "provider_plugin_id",
            require_non_empty("provider_plugin_id", self.provider_plugin_id),
        )
        object.__setattr__(
            self,
            "capability_name",
            require_non_empty("capability_name", self.capability_name),
        )
        object.__setattr__(
            self,
            "data",
            freeze_invocation_json_object("data", self.data),
        )


def freeze_invocation_json_object(field_name: str, value: Any) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise CapabilityInvocationValidationError(f"{field_name} must be a JSON object.")
    try:
        compatible_value = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise CapabilityInvocationValidationError(
            f"{field_name} must be JSON-compatible: {exc}"
        ) from exc
    if not isinstance(compatible_value, dict):
        raise CapabilityInvocationValidationError(f"{field_name} must be a JSON object.")
    return freeze_json_like(compatible_value)


def require_non_empty(field_name: str, value: str) -> str:
    if not isinstance(value, str):
        raise CapabilityInvocationValidationError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise CapabilityInvocationValidationError(
            f"{field_name} must not be empty or padded."
        )
    return value
```

- [ ] **Step 4: Run kernel envelope tests to verify GREEN**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_invocation_envelopes
```

Expected: all tests in `tests.test_capability_invocation_envelopes` pass.

---

### Task 2: App-Service Envelope Preparation

**Files:**
- Modify: `branespace/app/services/capability_invocation_preflights/queries.py`
- Modify: `branespace/app/services/capability_invocation_preflights/__init__.py`
- Create: `branespace/app/services/capability_invocation_envelopes/__init__.py`
- Create: `branespace/app/services/capability_invocation_envelopes/dtos.py`
- Create: `branespace/app/services/capability_invocation_envelopes/queries.py`
- Modify: `tests/test_capability_invocation_envelopes.py`

- [ ] **Step 1: Add failing app-service tests**

Append these imports near the top of `tests/test_capability_invocation_envelopes.py`:

```python
from branespace.app.services.capability_invocation_envelopes import (
    prepare_capability_invocation_envelope,
)
from branespace.app.services.capability_invocation_preflights import (
    CAPABILITY_INVOCATION_COMMAND,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.test_capability_admission_inspection import (
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    HIGH_CALLER_PLUGIN_ID,
    HIGH_CAPABILITY_NAME,
    HIGH_PROVIDER_ID,
    HIGH_PROVIDER_PLUGIN_ID,
    HIGH_RISK_REASON,
    LOW_RISK_REASON,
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
    write_provider_fixture,
)
from tests.test_capability_invocation_preflight import (
    LOW_HANDLERLESS_CALLER_PLUGIN_ID,
    LOW_HANDLERLESS_CAPABILITY_NAME,
    LOW_HANDLERLESS_PROVIDER_PLUGIN_ID,
    write_low_risk_handlerless_caller_fixture,
    write_low_risk_handlerless_provider_fixture,
)
```

Append this test class below `CapabilityInvocationEnvelopeDomainTests`:

```python
class CapabilityInvocationEnvelopePreparationTests(unittest.TestCase):
    def test_command_denied_short_circuits_before_payload_validation_and_home_resolution(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            result = prepare_capability_invocation_envelope(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin="local.http",
                payload=object(),
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertIsNone(result.app_home)
            self.assertEqual(result.command_name, CAPABILITY_INVOCATION_COMMAND)
            self.assertEqual(result.command_origin, "local.http")
            self.assertFalse(result.command_allowed)
            self.assertEqual(result.preparation_state, "command_denied")
            self.assertEqual(result.preparation_reason, result.command_reason)
            self.assertIsNone(result.payload_error)
            self.assertIsNone(result.preflight)
            self.assertIsNone(result.request_envelope)
            self.assertFalse(app_home.exists())

    def test_payload_invalid_short_circuits_before_home_resolution_and_runtime_loading(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            result = prepare_capability_invocation_envelope(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=["not-object"],
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertIsNone(result.app_home)
            self.assertTrue(result.command_allowed)
            self.assertEqual(result.preparation_state, "payload_invalid")
            self.assertEqual(result.payload_error, "payload must be a JSON object.")
            self.assertEqual(result.preparation_reason, "payload must be a JSON object.")
            self.assertIsNone(result.preflight)
            self.assertIsNone(result.request_envelope)
            self.assertFalse(app_home.exists())

    def test_payload_invalid_rejects_non_json_object_content(self) -> None:
        invalid_payloads = (
            {1: "non-string-key"},
            {"bad": math.nan},
            {"bad": math.inf},
            {"bad": b"bytes"},
            {"bad": {"set-value"}},
            {"bad": ("tuple",)},
            {"bad": object()},
            {"bad": lambda: None},
        )

        for payload in invalid_payloads:
            with self.subTest(payload=repr(payload)):
                result = prepare_capability_invocation_envelope(
                    home=None,
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    capability_name=CAPABILITY_NAME,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=payload,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )

                self.assertEqual(result.preparation_state, "payload_invalid")
                self.assertIsNotNone(result.payload_error)
                self.assertIsNone(result.preflight)
                self.assertIsNone(result.request_envelope)

    def test_ready_preflight_produces_request_envelope_with_host_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
            payload = {
                "selected_provider_id": "attacker.override",
                "nested": {"items": [1]},
            }

            result = prepare_capability_invocation_envelope(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=payload,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(result.preparation_state, "ready")
            self.assertEqual(result.preparation_reason, LOW_RISK_REASON)
            self.assertIsNotNone(result.preflight)
            self.assertIsNotNone(result.request_envelope)
            envelope = result.request_envelope
            self.assertIsNotNone(envelope)
            UUID(envelope.invocation_id)
            self.assertEqual(envelope.command_name, CAPABILITY_INVOCATION_COMMAND)
            self.assertEqual(envelope.command_origin, LOCAL_CLI_COMMAND_ORIGIN)
            self.assertEqual(envelope.caller_plugin_id, CALLER_PLUGIN_ID)
            self.assertEqual(envelope.capability_name, CAPABILITY_NAME)
            self.assertIsNone(envelope.requested_provider_id)
            self.assertEqual(envelope.selected_provider_id, PROVIDER_ID)
            self.assertEqual(envelope.selected_provider_plugin_id, PROVIDER_PLUGIN_ID)
            self.assertEqual(envelope.selected_capability_name, CAPABILITY_NAME)
            self.assertEqual(envelope.selected_risk_class, "low")
            self.assertEqual(envelope.payload["selected_provider_id"], "attacker.override")

            payload["nested"]["items"].append(2)
            self.assertEqual(envelope.payload["nested"]["items"], [1])

    def test_non_ready_preflight_states_do_not_produce_request_envelope(self) -> None:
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

            result = prepare_capability_invocation_envelope(
                home=app_home,
                caller_plugin_id=LOW_HANDLERLESS_CALLER_PLUGIN_ID,
                capability_name=LOW_HANDLERLESS_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(result.preparation_state, "handler_missing")
            self.assertIsNotNone(result.preflight)
            self.assertIsNone(result.request_envelope)

    def test_unavailable_not_routed_and_admission_denied_do_not_produce_envelopes(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            missing_db_home = ensure_home(Path(tmpdir) / "missing-db")
            unavailable = prepare_capability_invocation_envelope(
                home=missing_db_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )
            self.assertEqual(unavailable.preparation_state, "unavailable")
            self.assertIsNone(unavailable.request_envelope)

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_provider_fixture(plugin_source_root, HIGH_PROVIDER_PLUGIN_ID, HIGH_PROVIDER_ID)
            write_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, HIGH_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, HIGH_CALLER_PLUGIN_ID, plugin_source_root)

            denied = prepare_capability_invocation_envelope(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                provider_id=HIGH_PROVIDER_ID,
                payload={},
                plugin_source_roots=(plugin_source_root,),
            )
            self.assertEqual(denied.preparation_state, "admission_denied")
            self.assertEqual(denied.preparation_reason, HIGH_RISK_REASON)
            self.assertIsNone(denied.request_envelope)

            not_routed = prepare_capability_invocation_envelope(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                provider_id="ai.branespace.fixture.missing.default",
                payload={},
                plugin_source_roots=(plugin_source_root,),
            )
            self.assertEqual(not_routed.preparation_state, "not_routed")
            self.assertIsNone(not_routed.request_envelope)

    def test_envelope_preparation_has_no_durable_or_lifecycle_side_effects(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
            before_events = event_types(app_home)
            before_lifecycle = lifecycle_states(app_home)
            before_grants = grant_keys(app_home)

            prepare_capability_invocation_envelope(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(event_types(app_home), before_events)
            self.assertEqual(lifecycle_states(app_home), before_lifecycle)
            self.assertEqual(grant_keys(app_home), before_grants)

    def test_envelope_preparation_does_not_trigger_runtime_observations(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, RUNTIME_PROBE_PLUGIN_ID)

            prepare_capability_invocation_envelope(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertNotIn(RUNTIME_OBSERVATION_EVENT_TYPE, event_types(app_home))
```

- [ ] **Step 2: Run app-service tests to verify RED**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_invocation_envelopes
```

Expected: import failure for `branespace.app.services.capability_invocation_envelopes`.

- [ ] **Step 3: Extract reusable command decision helper**

In `branespace/app/services/capability_invocation_preflights/queries.py`, add this helper below `CAPABILITY_INVOCATION_COMMAND_POLICY`:

```python
def decide_capability_invocation_command(
    *,
    command_origin: str,
    caller_plugin_id: str,
) -> CommandDecision:
    return CAPABILITY_INVOCATION_COMMAND_POLICY.decide(
        CommandRequest(
            command_name=CAPABILITY_INVOCATION_COMMAND,
            origin=command_origin,
            caller_plugin_id=caller_plugin_id,
        )
    )
```

Then replace the inline `CAPABILITY_INVOCATION_COMMAND_POLICY.decide(...)` call in
`inspect_capability_invocation_preflight` with:

```python
    command_decision = decide_capability_invocation_command(
        command_origin=command_origin,
        caller_plugin_id=permission_request.caller_plugin_id,
    )
```

In `branespace/app/services/capability_invocation_preflights/__init__.py`, import and export the helper:

```python
from branespace.app.services.capability_invocation_preflights.queries import (
    CAPABILITY_INVOCATION_COMMAND,
    decide_capability_invocation_command,
    inspect_capability_invocation_preflight,
)
```

and add `"decide_capability_invocation_command"` to `__all__`.

- [ ] **Step 4: Add envelope service DTOs**

Create `branespace/app/services/capability_invocation_envelopes/dtos.py`:

```python
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from branespace.app.services.capability_invocation_preflights import (
    CapabilityInvocationPreflightInspectionResult,
)
from branespace.kernel.domain.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)


@dataclass(frozen=True)
class CapabilityInvocationEnvelopePreparationResult:
    app_home: Path | None
    command_name: str
    command_origin: str
    command_allowed: bool
    command_reason: str
    caller_plugin_id: str
    capability_name: str
    requested_provider_id: str | None
    preparation_state: str
    preparation_reason: str
    payload_error: str | None
    preflight: CapabilityInvocationPreflightInspectionResult | None
    request_envelope: CapabilityInvocationRequestEnvelope | None
```

- [ ] **Step 5: Add envelope service implementation**

Create `branespace/app/services/capability_invocation_envelopes/queries.py`:

```python
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any
from uuid import uuid4

from branespace.app.services.capability_invocation_preflights import (
    CAPABILITY_INVOCATION_COMMAND,
    CapabilityInvocationPreflightInspectionResult,
    decide_capability_invocation_command,
    inspect_capability_invocation_preflight,
)
from branespace.kernel.domain.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
    CapabilityInvocationValidationError,
    freeze_invocation_json_object,
)
from branespace.kernel.domain.capability_routing import CapabilityRouteRequest
from branespace.kernel.domain.permissions import PermissionRequest

from .dtos import CapabilityInvocationEnvelopePreparationResult


def prepare_capability_invocation_envelope(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    command_origin: str,
    payload: Any,
    provider_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
) -> CapabilityInvocationEnvelopePreparationResult:
    permission_request = PermissionRequest(
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
    )
    route_request = CapabilityRouteRequest(
        capability_name=capability_name,
        provider_id=provider_id,
    )
    command_decision = decide_capability_invocation_command(
        command_origin=command_origin,
        caller_plugin_id=permission_request.caller_plugin_id,
    )

    if not command_decision.allowed:
        return CapabilityInvocationEnvelopePreparationResult(
            app_home=None,
            command_name=command_decision.command_name,
            command_origin=command_decision.origin,
            command_allowed=False,
            command_reason=command_decision.reason,
            caller_plugin_id=permission_request.caller_plugin_id,
            capability_name=permission_request.capability_name,
            requested_provider_id=route_request.provider_id,
            preparation_state="command_denied",
            preparation_reason=command_decision.reason,
            payload_error=None,
            preflight=None,
            request_envelope=None,
        )

    try:
        frozen_payload = freeze_invocation_json_object("payload", payload)
    except CapabilityInvocationValidationError as exc:
        return CapabilityInvocationEnvelopePreparationResult(
            app_home=None,
            command_name=command_decision.command_name,
            command_origin=command_decision.origin,
            command_allowed=True,
            command_reason=command_decision.reason,
            caller_plugin_id=permission_request.caller_plugin_id,
            capability_name=permission_request.capability_name,
            requested_provider_id=route_request.provider_id,
            preparation_state="payload_invalid",
            preparation_reason=str(exc),
            payload_error=str(exc),
            preflight=None,
            request_envelope=None,
        )

    preflight = inspect_capability_invocation_preflight(
        home=home,
        caller_plugin_id=permission_request.caller_plugin_id,
        capability_name=permission_request.capability_name,
        command_origin=command_decision.origin,
        provider_id=route_request.provider_id,
        plugin_source_roots=plugin_source_roots,
    )

    if preflight.preflight_state != "ready":
        return result_without_envelope(
            command_reason=command_decision.reason,
            preflight=preflight,
        )

    request_envelope = request_envelope_from_preflight(
        preflight=preflight,
        payload=frozen_payload,
    )
    return CapabilityInvocationEnvelopePreparationResult(
        app_home=preflight.app_home,
        command_name=preflight.command_name,
        command_origin=preflight.command_origin,
        command_allowed=True,
        command_reason=command_decision.reason,
        caller_plugin_id=preflight.caller_plugin_id,
        capability_name=preflight.capability_name,
        requested_provider_id=preflight.requested_provider_id,
        preparation_state="ready",
        preparation_reason=preflight.preflight_reason,
        payload_error=None,
        preflight=preflight,
        request_envelope=request_envelope,
    )


def result_without_envelope(
    *,
    command_reason: str,
    preflight: CapabilityInvocationPreflightInspectionResult,
) -> CapabilityInvocationEnvelopePreparationResult:
    return CapabilityInvocationEnvelopePreparationResult(
        app_home=preflight.app_home,
        command_name=preflight.command_name,
        command_origin=preflight.command_origin,
        command_allowed=preflight.command_allowed,
        command_reason=command_reason,
        caller_plugin_id=preflight.caller_plugin_id,
        capability_name=preflight.capability_name,
        requested_provider_id=preflight.requested_provider_id,
        preparation_state=preflight.preflight_state,
        preparation_reason=preflight.preflight_reason,
        payload_error=None,
        preflight=preflight,
        request_envelope=None,
    )


def request_envelope_from_preflight(
    *,
    preflight: CapabilityInvocationPreflightInspectionResult,
    payload: Any,
) -> CapabilityInvocationRequestEnvelope:
    if (
        preflight.selected_provider_id is None
        or preflight.selected_provider_plugin_id is None
        or preflight.selected_capability_name is None
        or preflight.selected_risk_class is None
    ):
        raise CapabilityInvocationValidationError(
            "ready preflight must include selected provider metadata."
        )
    return CapabilityInvocationRequestEnvelope(
        invocation_id=str(uuid4()),
        command_name=preflight.command_name,
        command_origin=preflight.command_origin,
        caller_plugin_id=preflight.caller_plugin_id,
        capability_name=preflight.capability_name,
        requested_provider_id=preflight.requested_provider_id,
        selected_provider_id=preflight.selected_provider_id,
        selected_provider_plugin_id=preflight.selected_provider_plugin_id,
        selected_capability_name=preflight.selected_capability_name,
        selected_risk_class=preflight.selected_risk_class,
        payload=payload,
    )
```

- [ ] **Step 6: Add envelope service exports**

Create `branespace/app/services/capability_invocation_envelopes/__init__.py`:

```python
from branespace.app.services.capability_invocation_envelopes.dtos import (
    CapabilityInvocationEnvelopePreparationResult,
)
from branespace.app.services.capability_invocation_envelopes.queries import (
    prepare_capability_invocation_envelope,
)

__all__ = [
    "CapabilityInvocationEnvelopePreparationResult",
    "prepare_capability_invocation_envelope",
]
```

- [ ] **Step 7: Run envelope service tests to verify GREEN**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_invocation_envelopes
```

Expected: all tests in `tests.test_capability_invocation_envelopes` pass.

- [ ] **Step 8: Run existing preflight tests for regression coverage**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_invocation_preflight
```

Expected: existing ADR-032 preflight tests still pass.

---

### Task 3: Architecture Guards And ADR Status

**Files:**
- Modify: `tests/test_architecture.py`
- Modify: `docs/adr/ADR-033-capability-invocation-envelope-boundary.md`

- [ ] **Step 1: Add envelope architecture guard**

In `tests/test_architecture.py`, add this test method after
`test_capability_invocation_preflight_does_not_import_provider_invocation_or_mutation_paths`:

```python
    def test_capability_invocation_envelopes_do_not_import_invocation_or_mutation_paths(
        self,
    ) -> None:
        envelope_paths = tuple(
            sorted(
                (
                    PACKAGE_ROOT
                    / "app"
                    / "services"
                    / "capability_invocation_envelopes"
                ).rglob("*.py")
            )
        ) + (PACKAGE_ROOT / "kernel" / "domain" / "capability_invocations.py",)
        forbidden_import_roots = (
            "branespace.app.server",
            "branespace.app.services.permissions.commands",
            "branespace.app.services.plugins.commands",
            "branespace.app.services.plugin_runtime",
            "branespace.data_layer",
            "branespace.surfaces.http",
            "plugins",
        )
        forbidden_symbols = (
            "SQLiteEventStore",
            "SQLitePermissionGrantStore",
            "SQLitePluginLifecycleStore",
            "activate_plugin",
            "append_event",
            "create_job",
            "disable_plugin",
            "enable_plugin",
            "grant_permission",
            "install_plugin",
            "invoke_provider",
            "CallableProvider",
            "ProviderHandler",
            "ProviderHandlerReference",
            "ProviderInvocation",
            "provider_handlers",
        )
        offenders = []

        for path in envelope_paths:
            for reference in import_references(path):
                if imports_forbidden_prefix(reference.module_name, forbidden_import_roots):
                    offenders.append(
                        f"{path.relative_to(PACKAGE_ROOT)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )
            offenders.extend(text_symbol_references(path, forbidden_symbols))

        self.assertEqual(offenders, [])
```

- [ ] **Step 2: Mark ADR-033 accepted**

In `docs/adr/ADR-033-capability-invocation-envelope-boundary.md`, change:

```text
Proposed
```

to:

```text
Accepted
```

- [ ] **Step 3: Run targeted verification**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_capability_invocation_envelopes \
  tests.test_capability_invocation_preflight \
  tests.test_architecture
```

Expected: targeted tests pass.

---

### Task 4: Full Verification And Commit

**Files:**
- Modify: `docs/superpowers/plans/2026-06-23-capability-invocation-envelope-boundary.md`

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
git commit -m "Add capability invocation envelope boundary"
```

Expected: commit includes the kernel envelope contracts, app-service preparation boundary, tests, ADR accepted status, and this completed plan.
