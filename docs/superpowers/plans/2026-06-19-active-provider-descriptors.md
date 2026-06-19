# Active Provider Descriptors Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace manifest-derived active capability registration with explicit in-memory provider descriptors.

**Architecture:** `ActiveCapabilityRegistry` remains a kernel in-memory primitive, but its inputs become explicit runtime-style descriptors instead of `PluginManifest`. Permission broker behavior stays the same from a policy perspective: it checks active providers, active caller registration, declared caller requirements, durable grants, and provider risk. No runtime loading, routing, persistence, HTTP mutation, settings validation, or plugin SQL is introduced.

**Tech Stack:** Python 3.14, dataclasses, unittest, existing kernel permission and capability services.

---

## File Structure

- Modify `docs/adr/ADR-015-active-capability-providers-come-from-runtime-provider-descriptors.md`: mark the reviewed ADR accepted.
- Modify `branespace/kernel/services/capabilities/registry.py`: introduce explicit active provider/plugin descriptors and remove manifest-derived registration APIs.
- Modify `branespace/kernel/services/permissions/broker.py`: depend on the new provider descriptor name.
- Modify `tests/test_capability_registry.py`: replace manifest-based registry tests with descriptor-based tests.
- Modify `tests/test_permission_broker.py`: construct explicit active descriptors instead of manifests.
- Modify `tests/test_permission_grants_sqlite.py`: construct explicit active descriptors for broker integration.
- Modify `tests/test_architecture.py`: add guardrails preventing the active registry from accepting manifests or exposing manifest-derived active registration helpers.

---

### Task 1: Accept ADR-015

**Files:**
- Modify: `docs/adr/ADR-015-active-capability-providers-come-from-runtime-provider-descriptors.md`

- [ ] **Step 1: Confirm ADR status is accepted**

Verify the status block reads:

```markdown
## Status

Accepted
```

- [ ] **Step 2: Run focused doc checks**

Run:

```bash
.venv/bin/python -m unittest tests.test_project_metadata
git diff --check
```

Expected:

- metadata tests pass;
- `git diff --check` prints no output.

- [ ] **Step 3: Commit Task 1**

Run:

```bash
git add docs/adr/ADR-015-active-capability-providers-come-from-runtime-provider-descriptors.md
git commit -m "Accept active provider descriptor boundary"
```

---

### Task 2: Descriptor-Based Active Capability Registry

**Files:**
- Modify: `branespace/kernel/services/capabilities/registry.py`
- Test: `tests/test_capability_registry.py`

- [ ] **Step 1: Write failing registry tests**

Rewrite `tests/test_capability_registry.py` so it no longer imports `PluginManifest` and no longer calls `from_active_manifests`.

The tests should cover these behaviors:

```python
from __future__ import annotations

import unittest

from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
    CapabilityAmbiguityError,
    CapabilityNotFoundError,
    CapabilityRegistrationError,
)


class ActiveCapabilityRegistryTests(unittest.TestCase):
    def test_provider_descriptor_validates_contract_fields(self) -> None:
        descriptor = ActiveCapabilityProviderDescriptor(
            provider_id="core.filesystem.default",
            provider_plugin_id="core.filesystem",
            capability_name="filesystem.read",
            risk_class="low",  # type: ignore[arg-type]
        )

        self.assertIs(descriptor.risk_class, RiskClass.LOW)

        invalid_descriptors = (
            {
                "provider_id": " core.filesystem.default ",
                "provider_plugin_id": "core.filesystem",
                "capability_name": "filesystem.read",
                "risk_class": RiskClass.LOW,
            },
            {
                "provider_id": "core.filesystem.default",
                "provider_plugin_id": "",
                "capability_name": "filesystem.read",
                "risk_class": RiskClass.LOW,
            },
            {
                "provider_id": "core.filesystem.default",
                "provider_plugin_id": "core.filesystem",
                "capability_name": " filesystem.read ",
                "risk_class": RiskClass.LOW,
            },
            {
                "provider_id": "core.filesystem.default",
                "provider_plugin_id": "core.filesystem",
                "capability_name": "filesystem.read",
                "risk_class": "low ",  # type: ignore[dict-item]
            },
        )

        for kwargs in invalid_descriptors:
            with self.subTest(kwargs=kwargs), self.assertRaises(CapabilityRegistrationError):
                ActiveCapabilityProviderDescriptor(**kwargs)  # type: ignore[arg-type]

    def test_active_plugin_descriptor_validates_required_capabilities(self) -> None:
        descriptor = ActivePluginDescriptor(
            plugin_id="core.chat",
            required_capabilities=("model.infer", "memory.retrieve"),
        )

        self.assertEqual(descriptor.plugin_id, "core.chat")
        self.assertEqual(
            descriptor.required_capabilities,
            ("memory.retrieve", "model.infer"),
        )

        invalid_descriptors = (
            {"plugin_id": " core.chat ", "required_capabilities": ()},
            {"plugin_id": "core.chat", "required_capabilities": (" model.infer ",)},
            {"plugin_id": "core.chat", "required_capabilities": ("model.infer", "model.infer")},
        )

        for kwargs in invalid_descriptors:
            with self.subTest(kwargs=kwargs), self.assertRaises(CapabilityRegistrationError):
                ActivePluginDescriptor(**kwargs)  # type: ignore[arg-type]

    def test_registers_active_plugins_and_provider_descriptors(self) -> None:
        registry = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=(
                ActivePluginDescriptor(
                    plugin_id="core.chat",
                    required_capabilities=("model.infer", "memory.retrieve"),
                ),
                ActivePluginDescriptor(plugin_id="core.models.openai"),
            ),
            providers=(
                ActiveCapabilityProviderDescriptor(
                    provider_id="openai.default",
                    provider_plugin_id="core.models.openai",
                    capability_name="model.infer",
                    risk_class=RiskClass.LOW,
                ),
            ),
        )

        self.assertEqual(registry.providers_for("model.infer"), ("openai.default",))
        descriptor = registry.descriptor_for("model.infer")
        self.assertEqual(descriptor.provider_id, "openai.default")
        self.assertEqual(descriptor.provider_plugin_id, "core.models.openai")
        self.assertEqual(descriptor.capability_name, "model.infer")
        self.assertEqual(descriptor.risk_class, RiskClass.LOW)
        self.assertEqual(registry.providers_for("memory.retrieve"), ())
        self.assertEqual(registry.required_by("model.infer"), ("core.chat",))
        self.assertEqual(registry.required_by("memory.retrieve"), ("core.chat",))
        self.assertEqual(registry.provided_by_plugin("core.models.openai"), ("model.infer",))
        self.assertEqual(
            registry.required_by_plugin("core.chat"),
            ("memory.retrieve", "model.infer"),
        )
        self.assertTrue(registry.has_plugin("core.chat"))
        self.assertFalse(registry.has_plugin("missing.plugin"))
        self.assertTrue(registry.plugin_requires("core.chat", "model.infer"))
        self.assertFalse(registry.plugin_requires("core.chat", "filesystem.read"))

    def test_registering_provider_requires_active_provider_plugin(self) -> None:
        registry = ActiveCapabilityRegistry()

        with self.assertRaises(CapabilityRegistrationError):
            registry.register_provider(
                ActiveCapabilityProviderDescriptor(
                    provider_id="openai.default",
                    provider_plugin_id="core.models.openai",
                    capability_name="model.infer",
                    risk_class=RiskClass.LOW,
                )
            )

    def test_duplicate_active_plugin_or_provider_ids_are_rejected(self) -> None:
        registry = ActiveCapabilityRegistry()
        registry.register_active_plugin(ActivePluginDescriptor(plugin_id="core.chat"))

        with self.assertRaises(CapabilityRegistrationError):
            registry.register_active_plugin(ActivePluginDescriptor(plugin_id="core.chat"))

        registry.register_active_plugin(ActivePluginDescriptor(plugin_id="core.models.openai"))
        registry.register_provider(
            ActiveCapabilityProviderDescriptor(
                provider_id="openai.default",
                provider_plugin_id="core.models.openai",
                capability_name="model.infer",
                risk_class=RiskClass.LOW,
            )
        )

        with self.assertRaises(CapabilityRegistrationError):
            registry.register_provider(
                ActiveCapabilityProviderDescriptor(
                    provider_id="openai.default",
                    provider_plugin_id="core.models.openai",
                    capability_name="model.embed",
                    risk_class=RiskClass.LOW,
                )
            )

    def test_multiple_providers_are_explicitly_represented_not_chosen_accidentally(self) -> None:
        registry = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=(
                ActivePluginDescriptor(plugin_id="core.models.openai"),
                ActivePluginDescriptor(plugin_id="core.models.ollama"),
            ),
            providers=(
                ActiveCapabilityProviderDescriptor(
                    provider_id="openai.default",
                    provider_plugin_id="core.models.openai",
                    capability_name="model.infer",
                    risk_class=RiskClass.LOW,
                ),
                ActiveCapabilityProviderDescriptor(
                    provider_id="ollama.local",
                    provider_plugin_id="core.models.ollama",
                    capability_name="model.infer",
                    risk_class=RiskClass.LOW,
                ),
            ),
        )

        self.assertEqual(
            registry.providers_for("model.infer"),
            ("ollama.local", "openai.default"),
        )
        with self.assertRaises(CapabilityAmbiguityError):
            registry.provider_for("model.infer")
        with self.assertRaises(CapabilityAmbiguityError):
            registry.descriptor_for("model.infer")

    def test_single_provider_lookup_returns_provider_id(self) -> None:
        registry = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=(ActivePluginDescriptor(plugin_id="core.models.openai"),),
            providers=(
                ActiveCapabilityProviderDescriptor(
                    provider_id="openai.default",
                    provider_plugin_id="core.models.openai",
                    capability_name="model.infer",
                    risk_class=RiskClass.LOW,
                ),
            ),
        )

        self.assertEqual(registry.provider_for("model.infer"), "openai.default")

    def test_missing_provider_lookup_fails_cleanly(self) -> None:
        registry = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=(ActivePluginDescriptor(plugin_id="core.chat"),)
        )

        with self.assertRaises(CapabilityNotFoundError):
            registry.provider_for("model.infer")
```

- [ ] **Step 2: Run the registry tests and verify failure**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_registry
```

Expected: failures or import errors because the descriptor API does not exist yet.

- [ ] **Step 3: Implement descriptor-based registry**

In `branespace/kernel/services/capabilities/registry.py`:

- remove the `PluginManifest` import;
- replace `CapabilityDescriptor` with `ActiveCapabilityProviderDescriptor`;
- add `ActivePluginDescriptor`;
- remove `from_active_manifests` and `register_active_manifest`;
- add `from_descriptors`, `register_active_plugin`, and `register_provider`;
- have `providers_for` and `provider_for` return provider ids;
- have `descriptors_for` and `descriptor_for` return provider descriptors sorted by provider id;
- keep `required_by`, `has_plugin`, `provided_by_plugin`, `required_by_plugin`, and `plugin_requires` behavior.

Use this shape:

```python
@dataclass(frozen=True)
class ActiveCapabilityProviderDescriptor:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    risk_class: RiskClass | str


@dataclass(frozen=True)
class ActivePluginDescriptor:
    plugin_id: str
    required_capabilities: tuple[str, ...] = ()
```

`register_provider` must reject a provider whose `provider_plugin_id` is not already registered through `register_active_plugin`.

- [ ] **Step 4: Run registry tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_registry
```

Expected: pass.

- [ ] **Step 5: Commit Task 2**

Run:

```bash
git add branespace/kernel/services/capabilities/registry.py tests/test_capability_registry.py
git commit -m "Use explicit active provider descriptors"
```

---

### Task 3: Update Permission Broker Tests And Integration Fixtures

**Files:**
- Modify: `branespace/kernel/services/permissions/broker.py`
- Modify: `tests/test_permission_broker.py`
- Modify: `tests/test_permission_grants_sqlite.py`

- [ ] **Step 1: Update permission broker tests first**

Rewrite `tests/test_permission_broker.py` to:

- remove `PluginManifest` imports and manifest helpers;
- import `ActiveCapabilityProviderDescriptor` and `ActivePluginDescriptor`;
- build active registries from descriptors.

Use this helper:

```python
def capability_registry(
    capability_name: str,
    *,
    risk_class: RiskClass = RiskClass.LOW,
    caller_requires: tuple[str, ...] = (),
) -> ActiveCapabilityRegistry:
    return ActiveCapabilityRegistry.from_descriptors(
        active_plugins=(
            ActivePluginDescriptor(plugin_id="core.provider"),
            ActivePluginDescriptor(
                plugin_id="core.chat",
                required_capabilities=caller_requires,
            ),
        ),
        providers=(
            ActiveCapabilityProviderDescriptor(
                provider_id=f"core.provider.{capability_name}",
                provider_plugin_id="core.provider",
                capability_name=capability_name,
                risk_class=risk_class,
            ),
        ),
    )
```

Update the ambiguous-provider test to register two active provider plugins and two provider descriptors with distinct `provider_id` values for the same capability.

- [ ] **Step 2: Update permission grant integration test fixture**

In `tests/test_permission_grants_sqlite.py`:

- remove import of `plugin_manifest` from `tests.test_permission_broker`;
- import `ActiveCapabilityProviderDescriptor` and `ActivePluginDescriptor`;
- build the broker registry with explicit descriptors:

```python
active_capabilities=ActiveCapabilityRegistry.from_descriptors(
    active_plugins=(
        ActivePluginDescriptor(plugin_id="core.filesystem"),
        ActivePluginDescriptor(
            plugin_id="core.chat",
            required_capabilities=("filesystem.write",),
        ),
    ),
    providers=(
        ActiveCapabilityProviderDescriptor(
            provider_id="core.filesystem.default",
            provider_plugin_id="core.filesystem",
            capability_name="filesystem.write",
            risk_class=RiskClass.HIGH,
        ),
    ),
)
```

- [ ] **Step 3: Update broker type import**

In `branespace/kernel/services/permissions/broker.py`, replace `CapabilityDescriptor` with `ActiveCapabilityProviderDescriptor` in imports and `matching_grant` typing.

- [ ] **Step 4: Run focused permission tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_permission_broker tests.test_permission_grants_sqlite
```

Expected: pass.

- [ ] **Step 5: Commit Task 3**

Run:

```bash
git add branespace/kernel/services/permissions/broker.py tests/test_permission_broker.py tests/test_permission_grants_sqlite.py
git commit -m "Use active provider descriptors in permission tests"
```

---

### Task 4: Architecture Guardrails

**Files:**
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Add registry manifest-input guardrail**

Add a test to `ArchitectureBoundaryTests`:

```python
def test_active_capability_registry_does_not_accept_plugin_manifests(self) -> None:
    registry_path = PACKAGE_ROOT / "kernel" / "services" / "capabilities" / "registry.py"
    text = registry_path.read_text(encoding="utf-8")
    forbidden_symbols = (
        "PluginManifest",
        "from_active_manifests",
        "register_active_manifest",
    )

    offenders = [symbol for symbol in forbidden_symbols if symbol in text]

    self.assertEqual(offenders, [])
```

- [ ] **Step 2: Confirm descriptor boundary guardrails for source/activation paths**

Confirm the existing source, activation, and activated-contract guardrail symbol
sets reject all of these symbols:

- `from_active_manifests`;
- `register_active_manifest`;
- `ActiveCapabilityRegistry`.

If any of those symbols is absent from a current guardrail that covers source,
activation, or activated-contract paths, add it. Do not broaden these tests
beyond the current boundary paths.

- [ ] **Step 3: Run architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture
```

Expected: pass.

- [ ] **Step 4: Commit Task 4**

Run:

```bash
git add tests/test_architecture.py
git commit -m "Guard active provider descriptor boundary"
```

---

### Task 5: Full Verification

**Files:**
- No planned file changes.

- [ ] **Step 1: Check for obsolete manifest-derived active registry references**

Run:

```bash
rg "from_active_manifests|register_active_manifest|CapabilityDescriptor|PluginManifest" branespace/kernel/services/capabilities branespace/kernel/services/permissions tests/test_capability_registry.py tests/test_permission_broker.py tests/test_permission_grants_sqlite.py
```

Expected:

- no `from_active_manifests`;
- no `register_active_manifest`;
- no `CapabilityDescriptor`;
- no `PluginManifest` in the active registry or the updated permission tests.

- [ ] **Step 2: Run full verification**

Run:

```bash
.venv/bin/python -m unittest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
git diff --check
```

Expected:

- all unittest tests pass;
- ruff check reports `All checks passed!`;
- ruff format reports all files already formatted;
- `git diff --check` prints no output.

- [ ] **Step 3: Commit only if verification required file changes**

If verification required no file changes, do not create an empty commit. Report the final verification output instead.

---

## Self-Review

- ADR-015 requires active providers to come from descriptors, not manifests. Tasks 2 and 3 remove manifest-derived active registry APIs and update tests.
- ADR-015 keeps active provider state process-local and in-memory. No task adds SQLite tables, migrations, events, or persistent provider state.
- ADR-015 keeps routing out of scope. No task adds provider selection defaults, role bindings, cost/privacy/modality routing, or invocation APIs.
- ADR-015 keeps runtime loading out of scope. No task imports plugin runtime modules or implements `runtime_loaded`.
- Permission broker behavior remains policy-equivalent while deriving risk from an explicit active provider descriptor.
- Architecture guardrails make the descriptor boundary harder to regress.
