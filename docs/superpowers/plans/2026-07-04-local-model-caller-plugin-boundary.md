# Local Model Caller Plugin Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the first-party manifest-only `ai.branespace.core.local_model_caller` plugin and let activated source-only callers contribute declared capability requirements without becoming runtime providers.

**Architecture:** Keep the kernel unchanged. The new caller plugin is a repo-local source catalog manifest with only `requires: ["model.infer"]`. App-service runtime loading composes active caller descriptors from activated manifests, while provider descriptors, handlers, model authority descriptors, and lifecycle hooks remain runtime-derived.

**Tech Stack:** Python 3.14, unittest, existing plugin lifecycle services, existing app-service plugin runtime loading, existing model inference authority/invocation services, ruff.

---

## Source Documents

Read before implementing:

- `docs/adr/ADR-084-local-model-caller-plugin-boundary.md`
- `docs/superpowers/specs/2026-07-04-local-model-caller-plugin-boundary-design.md`
- `docs/adr/ADR-082-trusted-local-model-invocation-boundary.md`
- `docs/adr/ADR-083-trusted-local-model-authority-command-boundary.md`

## Scope

Implement:

- `plugins/core.local_model_caller/plugin.json`
- activated source-only caller requirement contribution in `branespace/app/services/plugin_runtime/commands.py`
- deterministic tests proving the local model caller can be activated, authorized, and used with a fake model provider
- architecture guards for ADR-084

Do not implement:

- kernel changes
- data-layer migrations
- provider runtime changes
- no-op Python runtime module for the caller
- default caller behavior
- provider/model defaults or aliases
- assistant, chat, memory, agent, conversation, message, prompt, or output behavior
- HTTP/Web Shell model caller behavior
- automatic plugin install/enable/activate behavior

## File Structure

Create:

- `plugins/core.local_model_caller/plugin.json`
  - Source-catalog manifest for the first-party local model caller.
- `tests/test_local_model_caller_plugin.py`
  - Manifest, runtime loading, authority, and invocation tests for ADR-084.

Modify:

- `branespace/app/services/plugin_runtime/commands.py`
  - Compose active caller descriptors from all activated manifests.
  - Keep provider descriptors, handlers, model authority descriptors, and lifecycle hooks runtime-derived.
- `tests/test_architecture.py`
  - Add ADR-084 architecture guards.

Do not modify:

- `branespace/kernel/**`
- `branespace/data_layer/**`
- `branespace/surfaces/http/**`
- `shell/web/**`
- `plugins/provider.openai/**`
- migrations
- `pyproject.toml`

## Constants

Use this exact plugin id:

```python
LOCAL_MODEL_CALLER_PLUGIN_ID = "ai.branespace.core.local_model_caller"
```

Use this exact plugin source directory:

```text
plugins/core.local_model_caller/
```

Use this exact manifest name:

```text
Local Model Caller
```

## Task 1: Source Manifest

**Files:**

- Create: `tests/test_local_model_caller_plugin.py`
- Create: `plugins/core.local_model_caller/plugin.json`

- [ ] **Step 1: Write the failing manifest contract test**

Create `tests/test_local_model_caller_plugin.py`:

```python
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from branespace.app.services.model_inference import (
    grant_model_inference_authority,
    invoke_local_model_inference,
)
from branespace.app.services.plugin_runtime import (
    PluginRuntimeLoadState,
    load_plugin_runtime_providers,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME
from tests.test_capability_admission_inspection import (
    PLUGIN_SOURCE_ROOT,
    initialized_home,
    install_enable_activate_plugin,
)
from tests.test_model_inference_scoped_authority import (
    SCOPED_MODEL_DATA_EGRESS_CLASS,
    SCOPED_MODEL_PROVIDER_CLASS,
    SCOPED_MODEL_PROVIDER_ID,
    SCOPED_MODEL_PROVIDER_PLUGIN_ID,
    write_scoped_model_provider_fixture,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
LOCAL_MODEL_CALLER_PLUGIN_ID = "ai.branespace.core.local_model_caller"
LOCAL_MODEL_CALLER_PLUGIN_DIR = PROJECT_ROOT / "plugins" / "core.local_model_caller"


class LocalModelCallerPluginTests(unittest.TestCase):
    def test_repo_manifest_is_source_only_model_caller_contract(self) -> None:
        manifest_path = LOCAL_MODEL_CALLER_PLUGIN_DIR / "plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

        self.assertEqual(
            sorted(path.name for path in LOCAL_MODEL_CALLER_PLUGIN_DIR.iterdir()),
            ["plugin.json"],
        )
        self.assertEqual(manifest["id"], LOCAL_MODEL_CALLER_PLUGIN_ID)
        self.assertEqual(manifest["name"], "Local Model Caller")
        self.assertEqual(manifest["version"], "0.1.0")
        self.assertEqual(manifest["type"], "feature")
        self.assertEqual(manifest["entrypoints"], {})
        self.assertEqual(manifest["capabilities"]["provides"], [])
        self.assertEqual(manifest["capabilities"]["requires"], [MODEL_INFER_CAPABILITY_NAME])
        self.assertEqual(manifest["brane_types"], [])
        self.assertEqual(manifest["relation_types"], [])
        self.assertEqual(manifest["event_types"], [])
        self.assertEqual(manifest["projections"], [])
        self.assertEqual(manifest["streams"], [])
        self.assertEqual(manifest["migrations"], [])
        self.assertEqual(manifest["settings_schema"], {})
        self.assertNotIn("connection_types", manifest)


def write_local_model_caller_manifest(source_root: Path) -> Path:
    plugin_dir = source_root / "core.local_model_caller"
    plugin_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "id": LOCAL_MODEL_CALLER_PLUGIN_ID,
        "name": "Local Model Caller",
        "version": "0.1.0",
        "type": "feature",
        "entrypoints": {},
        "capabilities": {
            "provides": [],
            "requires": [MODEL_INFER_CAPABILITY_NAME],
        },
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }
    manifest_path = plugin_dir / "plugin.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest_path


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the manifest test to verify it fails**

Run:

```bash
.venv/bin/python -m unittest tests.test_local_model_caller_plugin.LocalModelCallerPluginTests.test_repo_manifest_is_source_only_model_caller_contract -v
```

Expected: FAIL with `FileNotFoundError` for `plugins/core.local_model_caller/plugin.json`.

- [ ] **Step 3: Add the source-only plugin manifest**

Create `plugins/core.local_model_caller/plugin.json`:

```json
{
  "id": "ai.branespace.core.local_model_caller",
  "name": "Local Model Caller",
  "version": "0.1.0",
  "type": "feature",
  "entrypoints": {},
  "capabilities": {
    "provides": [],
    "requires": ["model.infer"]
  },
  "brane_types": [],
  "relation_types": [],
  "event_types": [],
  "projections": [],
  "streams": [],
  "migrations": [],
  "settings_schema": {}
}
```

Do not add any other file under `plugins/core.local_model_caller/`.

- [ ] **Step 4: Run the manifest test to verify it passes**

Run:

```bash
.venv/bin/python -m unittest tests.test_local_model_caller_plugin.LocalModelCallerPluginTests.test_repo_manifest_is_source_only_model_caller_contract -v
```

Expected: PASS.

- [ ] **Step 5: Commit Task 1**

Run:

```bash
git add plugins/core.local_model_caller/plugin.json tests/test_local_model_caller_plugin.py
git commit -m "Add local model caller source manifest"
```

## Task 2: Activated Source-Only Caller Requirements

**Files:**

- Modify: `tests/test_local_model_caller_plugin.py`
- Modify: `branespace/app/services/plugin_runtime/commands.py`

- [ ] **Step 1: Add failing runtime and model path tests**

Append these tests inside `LocalModelCallerPluginTests` in `tests/test_local_model_caller_plugin.py`:

```python
    def test_activated_source_only_caller_contributes_model_infer_requirement(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(
                app_home,
                LOCAL_MODEL_CALLER_PLUGIN_ID,
                PLUGIN_SOURCE_ROOT,
            )

            runtime = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )
            caller_result = next(
                result
                for result in runtime.plugin_results
                if result.plugin_id == LOCAL_MODEL_CALLER_PLUGIN_ID
            )

            self.assertEqual(
                caller_result.state,
                PluginRuntimeLoadState.SKIPPED_NO_RUNTIME_ENTRYPOINT,
            )
            self.assertTrue(runtime.active_capabilities.has_plugin(LOCAL_MODEL_CALLER_PLUGIN_ID))
            self.assertTrue(
                runtime.active_capabilities.plugin_requires(
                    LOCAL_MODEL_CALLER_PLUGIN_ID,
                    MODEL_INFER_CAPABILITY_NAME,
                )
            )
            self.assertEqual(
                runtime.active_capabilities.required_by_plugin(LOCAL_MODEL_CALLER_PLUGIN_ID),
                (MODEL_INFER_CAPABILITY_NAME,),
            )

    def test_source_only_caller_does_not_contribute_runtime_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(
                app_home,
                LOCAL_MODEL_CALLER_PLUGIN_ID,
                PLUGIN_SOURCE_ROOT,
            )

            runtime = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(runtime.active_capabilities.provided_by_plugin(LOCAL_MODEL_CALLER_PLUGIN_ID), ())
            self.assertEqual(runtime.provider_handlers, ())
            self.assertEqual(runtime.model_inference_authorities, ())
            self.assertEqual(runtime.app_lifecycle_hooks, ())
            self.assertEqual(runtime.app_lifecycle_hook_handlers, ())

    def test_model_authority_grant_accepts_source_only_local_model_caller(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = local_model_caller_scoped_fixture(root)

            result = grant_model_inference_authority(
                home=app_home,
                caller_plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(result.operation, "grant")
            self.assertEqual(result.status, "active")
            self.assertEqual(result.caller_plugin_id, LOCAL_MODEL_CALLER_PLUGIN_ID)
            self.assertEqual(result.provider_id, SCOPED_MODEL_PROVIDER_ID)
            self.assertEqual(result.provider_plugin_id, SCOPED_MODEL_PROVIDER_PLUGIN_ID)
            self.assertEqual(result.provider_class, SCOPED_MODEL_PROVIDER_CLASS)
            self.assertEqual(result.data_egress_class, SCOPED_MODEL_DATA_EGRESS_CLASS)
            self.assertEqual(result.model_id, "deterministic.echo")
            self.assertFalse(result.already_granted)
            self.assertFalse(result.reactivated)

    def test_local_model_caller_invocation_requires_exact_model_authority(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, call_log_path = local_model_caller_scoped_fixture(root)

            invocation = invoke_local_model_inference(
                home=app_home,
                caller_plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                input_text="blocked",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(invocation.invocation_state, "admission_denied")
            self.assertEqual(invocation.invocation_reason, "scoped model authority grant required")
            self.assertFalse(call_log_path.exists())

    def test_exact_authority_allows_local_model_caller_invocation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, call_log_path = local_model_caller_scoped_fixture(root)
            grant_model_inference_authority(
                home=app_home,
                caller_plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )

            invocation = invoke_local_model_inference(
                home=app_home,
                caller_plugin_id=LOCAL_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                input_text="hello local caller",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(invocation.invocation_state, "succeeded")
            self.assertEqual(invocation.text_outputs, ("scoped: hello local caller",))
            self.assertEqual(call_log_path.read_text(encoding="utf-8"), "called\n")
```

Append this helper below `write_local_model_caller_manifest`:

```python
def local_model_caller_scoped_fixture(root: Path) -> tuple[Path, Path, Path]:
    app_home = initialized_home(root)
    plugin_source_root = root / "plugins"
    call_log_path = root / "local-model-caller-provider-calls.log"
    write_scoped_model_provider_fixture(
        plugin_source_root,
        call_log_path=call_log_path,
    )
    write_local_model_caller_manifest(plugin_source_root)
    install_enable_activate_plugin(
        app_home,
        SCOPED_MODEL_PROVIDER_PLUGIN_ID,
        plugin_source_root,
    )
    install_enable_activate_plugin(
        app_home,
        LOCAL_MODEL_CALLER_PLUGIN_ID,
        plugin_source_root,
    )
    return app_home, plugin_source_root, call_log_path
```

- [ ] **Step 2: Run the new tests to verify they fail before the runtime-loading change**

Run:

```bash
.venv/bin/python -m unittest tests.test_local_model_caller_plugin -v
```

Expected: FAIL. At least one failure must show that `runtime.active_capabilities.has_plugin(LOCAL_MODEL_CALLER_PLUGIN_ID)` is false or that model authority rejects the caller with `caller plugin is not active`.

- [ ] **Step 3: Add a helper for active plugin descriptors from activated manifests**

Modify `branespace/app/services/plugin_runtime/commands.py` near `RuntimeContribution`:

```python
def active_plugin_descriptor_from_activated_manifest(
    activated: ActivatedPluginManifest,
) -> ActivePluginDescriptor:
    return ActivePluginDescriptor(
        plugin_id=activated.plugin_id,
        required_capabilities=activated.manifest.capabilities.requires,
    )
```

- [ ] **Step 4: Pass activated manifest active plugins into runtime publication**

Modify `load_plugin_runtime_providers()` in `branespace/app/services/plugin_runtime/commands.py`.

After `activated_plugins` is assigned, add:

```python
    active_plugins = tuple(
        active_plugin_descriptor_from_activated_manifest(activated)
        for activated in activated_plugins
    )
```

Change the `publish_runtime_contributions` call to:

```python
    (
        plugin_results,
        active_capabilities,
        provider_handlers,
        model_inference_authorities,
        app_lifecycle_hooks,
        app_lifecycle_hook_handlers,
    ) = publish_runtime_contributions(
        plugin_results=plugin_results,
        active_plugins=active_plugins,
        contributions=contributions,
    )
```

Do not add source-only plugins to `contributions`.

- [ ] **Step 5: Update `publish_runtime_contributions` to accept active plugins**

Change the function signature in `branespace/app/services/plugin_runtime/commands.py`:

```python
def publish_runtime_contributions(
    *,
    plugin_results: list[PluginRuntimeLoadResult],
    active_plugins: tuple[ActivePluginDescriptor, ...],
    contributions: list[RuntimeContribution],
) -> tuple[
    list[PluginRuntimeLoadResult],
    ActiveCapabilityRegistry,
    tuple[ProviderHandlerReference, ...],
    tuple[ModelInferenceProviderAuthorityDescriptor, ...],
    tuple[AppLifecycleHookDescriptor, ...],
    tuple[AppLifecycleHookHandlerReference, ...],
]:
```

Update the provider validation call:

```python
    provider_validation_failures = provider_validation_failures_for(
        contributions,
        active_plugins=active_plugins,
    )
```

Update `ActiveCapabilityRegistry.from_descriptors(...)` to use all activated active plugins:

```python
        active_capabilities = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=active_plugins,
            providers=[
                provider
                for contribution in eligible_contributions
                for provider in contribution.provider_descriptors
            ],
        )
```

Leave provider handlers, model inference authorities, app lifecycle hooks, and hook handlers derived only from `eligible_contributions`.

- [ ] **Step 6: Update provider id conflict validation to see source-only active plugins**

Change `provider_validation_failures_for(...)` in `branespace/app/services/plugin_runtime/commands.py` to:

```python
def provider_validation_failures_for(
    contributions: Iterable[RuntimeContribution],
    *,
    active_plugins: Iterable[ActivePluginDescriptor],
) -> dict[str, str]:
    contributions = tuple(contributions)
    failures: dict[str, str] = {}
    active_plugin_ids = {active_plugin.plugin_id for active_plugin in active_plugins}
    provider_occurrences_by_provider_id: dict[str, list[str]] = {}
    for contribution in contributions:
        for provider in contribution.provider_descriptors:
            provider_occurrences_by_provider_id.setdefault(provider.provider_id, []).append(
                provider.provider_plugin_id
            )
            if provider.provider_id in active_plugin_ids:
                detail = f"provider id conflicts with active plugin: {provider.provider_id}."
                failures.setdefault(provider.provider_plugin_id, detail)

    for provider_id, plugin_ids in provider_occurrences_by_provider_id.items():
        if len(plugin_ids) < 2:
            continue
        detail = f"provider is already registered: {provider_id}."
        for plugin_id in set(plugin_ids):
            failures.setdefault(plugin_id, detail)

    return failures
```

- [ ] **Step 7: Run focused local model caller tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_local_model_caller_plugin -v
```

Expected: PASS.

- [ ] **Step 8: Run adjacent plugin runtime and model authority tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_runtime_loading tests.test_model_inference_authority_commands tests.test_model_inference_scoped_authority -v
```

Expected: PASS.

- [ ] **Step 9: Run ruff on touched files**

Run:

```bash
.venv/bin/python -m ruff check branespace/app/services/plugin_runtime/commands.py tests/test_local_model_caller_plugin.py
.venv/bin/python -m ruff format --check branespace/app/services/plugin_runtime/commands.py tests/test_local_model_caller_plugin.py
```

Expected: both commands pass. If format fails, run:

```bash
.venv/bin/python -m ruff format branespace/app/services/plugin_runtime/commands.py tests/test_local_model_caller_plugin.py
```

then rerun the two check commands.

- [ ] **Step 10: Commit Task 2**

Run:

```bash
git add branespace/app/services/plugin_runtime/commands.py tests/test_local_model_caller_plugin.py
git commit -m "Activate source-only caller requirements"
```

## Task 3: ADR-084 Architecture Guards

**Files:**

- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Add failing ADR-084 architecture tests**

Add this class near the existing model inference architecture tests in `tests/test_architecture.py`:

```python
class LocalModelCallerArchitectureTests(unittest.TestCase):
    def test_local_model_caller_manifest_remains_source_only(self) -> None:
        plugin_dir = PROJECT_ROOT / "plugins" / "core.local_model_caller"
        manifest_path = plugin_dir / "plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

        self.assertEqual(sorted(path.name for path in plugin_dir.iterdir()), ["plugin.json"])
        self.assertEqual(manifest["id"], "ai.branespace.core.local_model_caller")
        self.assertEqual(manifest["entrypoints"], {})
        self.assertEqual(manifest["capabilities"]["provides"], [])
        self.assertEqual(manifest["capabilities"]["requires"], ["model.infer"])
        self.assertEqual(manifest.get("connection_types", []), [])
        self.assertEqual(manifest["settings_schema"], {})
        self.assertEqual(manifest["migrations"], [])
        self.assertEqual(manifest["brane_types"], [])
        self.assertEqual(manifest["relation_types"], [])
        self.assertEqual(manifest["event_types"], [])
        self.assertEqual(manifest["projections"], [])
        self.assertEqual(manifest["streams"], [])

    def test_local_model_caller_identity_stays_out_of_kernel_data_http_shell_and_providers(
        self,
    ) -> None:
        forbidden_roots = (
            PACKAGE_ROOT / "kernel",
            PACKAGE_ROOT / "data_layer",
            PACKAGE_ROOT / "surfaces" / "http",
            PROJECT_ROOT / "shell" / "web",
            PROJECT_ROOT / "plugins" / "provider.openai",
        )
        forbidden_terms = (
            "ai.branespace.core.local_model_caller",
            "core.local_model_caller",
            "LOCAL_MODEL_CALLER_PLUGIN_ID",
        )
        offenders = []

        for root in forbidden_roots:
            if not root.exists():
                continue
            for path in sorted(root.rglob("*")):
                if not path.is_file() or "__pycache__" in path.parts:
                    continue
                if path.suffix not in {".py", ".json", ".ts", ".tsx", ".js", ".jsx", ".css"}:
                    continue
                source = path.read_text(encoding="utf-8", errors="ignore")
                for term in forbidden_terms:
                    if term in source:
                        offenders.append(f"{path.relative_to(PROJECT_ROOT)} contains {term}")

        self.assertEqual(offenders, [])

    def test_runtime_loading_keeps_source_only_callers_separate_from_runtime_outputs(
        self,
    ) -> None:
        source = (PACKAGE_ROOT / "app" / "services" / "plugin_runtime" / "commands.py").read_text(
            encoding="utf-8"
        )

        self.assertIn("active_plugin_descriptor_from_activated_manifest", source)
        self.assertIn("activated.manifest.capabilities.requires", source)
        self.assertIn("PluginRuntimeLoadState.SKIPPED_NO_RUNTIME_ENTRYPOINT", source)
        self.assertNotIn("core.local_model_caller", source)
        self.assertNotIn("ai.branespace.core.local_model_caller", source)

    def test_model_commands_still_require_explicit_caller_id(self) -> None:
        source = (PACKAGE_ROOT / "app" / "cli" / "main.py").read_text(encoding="utf-8")
        model_start = source.index(
            'model_inference_parser = subcommands.add_parser(\n        "model-inference",'
        )
        model_end = source.index(
            "capability_invocations_parser = subcommands.add_parser(",
            model_start,
        )
        model_block = source[model_start:model_end]
        forbidden_terms = (
            "default_caller",
            "local_model_caller_default",
            "ai.branespace.core.local_model_caller",
            "core.local_model_caller",
        )

        self.assertEqual([term for term in forbidden_terms if term in model_block], [])
        self.assertGreaterEqual(model_block.count('"--caller-plugin-id"'), 3)
```

- [ ] **Step 2: Run the ADR-084 architecture tests before implementation if Task 1 has not run**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture.LocalModelCallerArchitectureTests -v
```

Expected before Task 1: FAIL because `plugins/core.local_model_caller/plugin.json` is missing.

If Task 1 and Task 2 already ran, expected: PASS. Record the actual result in the task report.

- [ ] **Step 3: Run full architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture -v
```

Expected: PASS.

- [ ] **Step 4: Run ruff on architecture tests**

Run:

```bash
.venv/bin/python -m ruff check tests/test_architecture.py
.venv/bin/python -m ruff format --check tests/test_architecture.py
```

Expected: both commands pass. If format fails, run:

```bash
.venv/bin/python -m ruff format tests/test_architecture.py
```

then rerun both check commands.

- [ ] **Step 5: Commit Task 3**

Run:

```bash
git add tests/test_architecture.py
git commit -m "Guard local model caller boundary"
```

## Task 4: Final Verification

**Files:**

- No new files.
- Verify all files changed in Tasks 1 through 3.

- [ ] **Step 1: Run focused ADR-084 tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_local_model_caller_plugin tests.test_architecture.LocalModelCallerArchitectureTests -v
```

Expected: PASS.

- [ ] **Step 2: Run adjacent model/plugin tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_runtime_loading tests.test_model_inference_authority_commands tests.test_model_inference_scoped_authority tests.test_cli -v
```

Expected: PASS.

- [ ] **Step 3: Run full test suite**

Run:

```bash
.venv/bin/python -m unittest -q
```

Expected: PASS with zero failures and zero errors.

- [ ] **Step 4: Run lint and format checks**

Run:

```bash
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
```

Expected: both commands pass. If format fails, run:

```bash
.venv/bin/python -m ruff format .
```

then rerun both check commands and any focused tests for files reformatted.

- [ ] **Step 5: Run whitespace and status checks**

Run:

```bash
git diff --check HEAD~3..HEAD
git status --short --branch
git log --oneline -8
```

Expected:

- `git diff --check HEAD~3..HEAD` prints no output and exits zero.
- `git status --short --branch` shows the current feature branch with a clean worktree.
- `git log --oneline -8` includes:
  - `Guard local model caller boundary`
  - `Activate source-only caller requirements`
  - `Add local model caller source manifest`
  - `Accept local model caller plugin boundary`

- [ ] **Step 6: Request final code review**

Use a read-only reviewer for the complete branch. Ask the reviewer to check:

- no kernel changes;
- no data-layer migrations;
- no runtime entrypoint or Python runtime file under `plugins/core.local_model_caller/`;
- source-only activated caller requirements work;
- source-only callers do not become providers;
- model authority and invocation still require explicit caller id;
- no default caller, assistant, chat, conversation, prompt, output, HTTP, or Web Shell behavior.

Expected: reviewer reports no blocking findings.
