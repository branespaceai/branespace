# Activation Preflight Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a read-only activation preflight report that explains whether enabled plugins are eligible to activate without activating, importing, migrating, or registering providers.

**Architecture:** Kernel code owns pure preflight report types and matching rules. `branespace/app/runtime` owns explicit source-root scanning and activation-phase manifest rereads. `branespace/app/runtime/status.py` composes lifecycle records, source discovery, activation preflight, and status checks while keeping HTTP and kernel boundaries unchanged.

**Tech Stack:** Python 3.14, unittest, Ruff, SQLite only inside `branespace/data_layer`.

---

## Scope Guardrails

Implement only activation preflight diagnostics.

Do not add:

- plugin activation command;
- runtime plugin imports;
- Python entrypoint loading;
- plugin migration execution;
- active capability provider registration;
- permission grants;
- lifecycle transitions to `activated`, `runtime_loaded`, or `failed`;
- Web Shell/frontend code;
- chat, models, artifacts, memory, scene, SSE/WebSocket, workers, or event bus expansion;
- implicit repository-root source scanning.

## File Structure

- Create `tests/test_plugin_activation_preflight.py`
  - Pure kernel report tests for eligibility, blockers, skipped records, and deterministic ordering.
- Create `branespace/kernel/services/plugins/activation_preflight.py`
  - Pure dataclasses and `build_activation_preflight_report(...)`.
  - No filesystem, SQLite, app/runtime, bootstrap, surfaces, or plugin imports.
- Modify `branespace/app/runtime/plugin_sources.py`
  - Add activation-phase manifest candidate discovery from an existing `SourcePluginDiscovery`.
  - Rereads `record.manifest_path` with `ManifestValidationPhase.ACTIVATION`.
  - Does not import runtime entrypoints.
- Modify `branespace/app/runtime/status.py`
  - Compose activation candidates and preflight report.
  - Add `activation preflight` status check before inert `activated plugins`.
- Modify `tests/test_plugin_source_catalog.py`
  - Add runtime/app discovery tests for activation-phase candidates and no runtime imports.
- Modify `tests/test_local_status.py`
  - Add status checks for no enabled plugins, eligible enabled plugin, and blocked enabled plugin.
- Modify `tests/test_cli.py`
  - Update doctor output expectations for the new `activation preflight` line.
- Do not modify SQLite schema.
- Do not modify HTTP route modules unless a failing test proves a serialization issue.

## Task 1: Pure Kernel Preflight Report

**Files:**
- Create: `tests/test_plugin_activation_preflight.py`
- Create: `branespace/kernel/services/plugins/activation_preflight.py`

- [ ] **Step 1: Write failing kernel tests**

Create `tests/test_plugin_activation_preflight.py`:

```python
from __future__ import annotations

import unittest

from branespace.kernel.domain.plugins import (
    PluginLifecycleRecord,
    PluginLifecycleState,
    PluginManifest,
)
from branespace.kernel.services.plugins.activation_preflight import (
    ACTIVATION_MANIFEST_INVALID,
    MANIFEST_VERSION_MISMATCH,
    SOURCE_MANIFEST_CONFLICT,
    SOURCE_MANIFEST_MISSING,
    ActivationManifestCandidate,
    build_activation_preflight_report,
)
from branespace.kernel.services.plugins.source_catalog import SourceManifestConflict


class PluginActivationPreflightTests(unittest.TestCase):
    def test_enabled_plugin_with_valid_activation_manifest_is_eligible(self) -> None:
        report = build_activation_preflight_report(
            lifecycle_records=(lifecycle_record("ai.branespace.fixture", state="enabled"),),
            activation_candidates=(
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.fixture",
                    manifest_path="/fixture/plugins/fixture/plugin.json",
                    manifest=plugin_manifest("ai.branespace.fixture"),
                ),
            ),
            source_conflicts=(),
        )

        self.assertEqual(report.eligible_count, 1)
        self.assertEqual(report.blocked_count, 0)
        self.assertEqual(report.skipped_count, 0)
        self.assertEqual(len(report.records), 1)
        record = report.records[0]
        self.assertEqual(record.plugin_id, "ai.branespace.fixture")
        self.assertTrue(record.eligible)
        self.assertEqual(record.blockers, ())
        self.assertEqual(record.lifecycle_version, "0.1.0")
        self.assertEqual(record.manifest_version, "0.1.0")
        self.assertEqual(record.manifest_path, "/fixture/plugins/fixture/plugin.json")

    def test_installed_and_disabled_plugins_are_skipped_not_blocked(self) -> None:
        report = build_activation_preflight_report(
            lifecycle_records=(
                lifecycle_record("ai.branespace.installed", state="installed"),
                lifecycle_record("ai.branespace.disabled", state="disabled"),
            ),
            activation_candidates=(),
            source_conflicts=(),
        )

        self.assertEqual(report.eligible_count, 0)
        self.assertEqual(report.blocked_count, 0)
        self.assertEqual(report.skipped_count, 2)
        self.assertEqual(
            [record.lifecycle_state for record in report.records],
            [PluginLifecycleState.DISABLED, PluginLifecycleState.INSTALLED],
        )
        self.assertEqual([record.plugin_id for record in report.records], [
            "ai.branespace.disabled",
            "ai.branespace.installed",
        ])
        self.assertFalse(report.records[0].eligible)
        self.assertEqual(report.records[0].blockers, ())

    def test_enabled_plugin_missing_source_manifest_is_blocked(self) -> None:
        report = build_activation_preflight_report(
            lifecycle_records=(lifecycle_record("ai.branespace.missing", state="enabled"),),
            activation_candidates=(),
            source_conflicts=(),
        )

        self.assertEqual(report.eligible_count, 0)
        self.assertEqual(report.blocked_count, 1)
        blocker = report.records[0].blockers[0]
        self.assertEqual(blocker.code, SOURCE_MANIFEST_MISSING)
        self.assertIn("ai.branespace.missing", blocker.detail)

    def test_enabled_plugin_with_source_conflict_is_blocked(self) -> None:
        report = build_activation_preflight_report(
            lifecycle_records=(lifecycle_record("ai.branespace.duplicate", state="enabled"),),
            activation_candidates=(),
            source_conflicts=(
                SourceManifestConflict(
                    canonical_id="ai.branespace.duplicate",
                    manifest_paths=(
                        "/fixture/plugins/a/plugin.json",
                        "/fixture/plugins/b/plugin.json",
                    ),
                ),
            ),
        )

        self.assertEqual(report.blocked_count, 1)
        blocker = report.records[0].blockers[0]
        self.assertEqual(blocker.code, SOURCE_MANIFEST_CONFLICT)
        self.assertIn("/fixture/plugins/a/plugin.json", blocker.detail)
        self.assertIn("/fixture/plugins/b/plugin.json", blocker.detail)

    def test_enabled_plugin_with_activation_validation_error_is_blocked(self) -> None:
        report = build_activation_preflight_report(
            lifecycle_records=(lifecycle_record("ai.branespace.invalid", state="enabled"),),
            activation_candidates=(
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.invalid",
                    manifest_path="/fixture/plugins/invalid/plugin.json",
                    validation_error="entrypoints must not be empty.",
                ),
            ),
            source_conflicts=(),
        )

        self.assertEqual(report.blocked_count, 1)
        record = report.records[0]
        self.assertFalse(record.eligible)
        self.assertEqual(record.manifest_version, None)
        self.assertEqual(record.manifest_path, "/fixture/plugins/invalid/plugin.json")
        blocker = record.blockers[0]
        self.assertEqual(blocker.code, ACTIVATION_MANIFEST_INVALID)
        self.assertIn("entrypoints must not be empty", blocker.detail)

    def test_enabled_plugin_with_version_mismatch_is_blocked(self) -> None:
        report = build_activation_preflight_report(
            lifecycle_records=(
                lifecycle_record("ai.branespace.fixture", state="enabled", version="0.1.0"),
            ),
            activation_candidates=(
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.fixture",
                    manifest_path="/fixture/plugins/fixture/plugin.json",
                    manifest=plugin_manifest("ai.branespace.fixture", version="0.2.0"),
                ),
            ),
            source_conflicts=(),
        )

        self.assertEqual(report.blocked_count, 1)
        record = report.records[0]
        self.assertEqual(record.lifecycle_version, "0.1.0")
        self.assertEqual(record.manifest_version, "0.2.0")
        blocker = record.blockers[0]
        self.assertEqual(blocker.code, MANIFEST_VERSION_MISMATCH)
        self.assertIn("0.1.0", blocker.detail)
        self.assertIn("0.2.0", blocker.detail)


def lifecycle_record(
    plugin_id: str,
    *,
    state: str,
    version: str = "0.1.0",
) -> PluginLifecycleRecord:
    return PluginLifecycleRecord(
        plugin_id=plugin_id,
        name=plugin_id,
        version=version,
        state=PluginLifecycleState(state),
        source_root="/fixture/plugins",
        manifest_path=f"/fixture/plugins/{plugin_id.rsplit('.', 1)[-1]}/plugin.json",
        installed_at="2026-06-13T00:00:00.000Z",
        updated_at="2026-06-13T00:00:00.000Z",
    )


def plugin_manifest(plugin_id: str, *, version: str = "0.1.0") -> PluginManifest:
    return PluginManifest.from_mapping(
        {
            "id": plugin_id,
            "name": plugin_id,
            "version": version,
            "type": "feature",
            "entrypoints": {"python": "fixture_runtime:Plugin"},
            "capabilities": {"provides": [], "requires": []},
            "brane_types": [],
            "relation_types": [],
            "event_types": [],
            "projections": [],
            "streams": [],
            "permissions": [],
            "migrations": [],
            "settings_schema": {},
        }
    )


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the new kernel tests and verify they fail**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_activation_preflight -v
```

Expected:

```text
ModuleNotFoundError: No module named 'branespace.kernel.services.plugins.activation_preflight'
```

- [ ] **Step 3: Add the pure preflight implementation**

Create `branespace/kernel/services/plugins/activation_preflight.py`:

```python
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from branespace.kernel.domain.plugins import (
    PluginLifecycleRecord,
    PluginLifecycleState,
    PluginManifest,
    validate_lifecycle_identifier,
    validate_lifecycle_string,
)
from branespace.kernel.services.plugins.source_catalog import SourceManifestConflict

SOURCE_MANIFEST_MISSING = "source_manifest_missing"
SOURCE_MANIFEST_CONFLICT = "source_manifest_conflict"
ACTIVATION_MANIFEST_INVALID = "activation_manifest_invalid"
MANIFEST_VERSION_MISMATCH = "manifest_version_mismatch"


@dataclass(frozen=True)
class ActivationManifestCandidate:
    plugin_id: str
    manifest_path: str
    manifest: PluginManifest | None = None
    validation_error: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "plugin_id",
            validate_lifecycle_identifier("plugin_id", self.plugin_id),
        )
        object.__setattr__(
            self,
            "manifest_path",
            validate_lifecycle_string("manifest_path", self.manifest_path),
        )
        if self.manifest is None and self.validation_error is None:
            raise ValueError("activation manifest candidate needs manifest or validation_error.")
        if self.manifest is not None and self.validation_error is not None:
            raise ValueError("activation manifest candidate cannot have manifest and error.")
        if self.validation_error is not None:
            object.__setattr__(
                self,
                "validation_error",
                validate_lifecycle_string("validation_error", self.validation_error),
            )


@dataclass(frozen=True)
class PluginActivationBlocker:
    code: str
    detail: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "code", validate_lifecycle_string("code", self.code))
        object.__setattr__(self, "detail", validate_lifecycle_string("detail", self.detail))


@dataclass(frozen=True)
class PluginActivationPreflightRecord:
    plugin_id: str
    lifecycle_state: PluginLifecycleState
    eligible: bool
    blockers: tuple[PluginActivationBlocker, ...]
    lifecycle_version: str
    manifest_version: str | None
    manifest_path: str | None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "plugin_id",
            validate_lifecycle_identifier("plugin_id", self.plugin_id),
        )
        object.__setattr__(
            self,
            "lifecycle_version",
            validate_lifecycle_string("lifecycle_version", self.lifecycle_version),
        )
        if self.manifest_version is not None:
            object.__setattr__(
                self,
                "manifest_version",
                validate_lifecycle_string("manifest_version", self.manifest_version),
            )
        if self.manifest_path is not None:
            object.__setattr__(
                self,
                "manifest_path",
                validate_lifecycle_string("manifest_path", self.manifest_path),
            )
        object.__setattr__(self, "blockers", tuple(self.blockers))

    @property
    def skipped(self) -> bool:
        return self.lifecycle_state is not PluginLifecycleState.ENABLED


@dataclass(frozen=True)
class PluginActivationPreflightReport:
    records: tuple[PluginActivationPreflightRecord, ...]

    @property
    def eligible_count(self) -> int:
        return sum(1 for record in self.records if record.eligible)

    @property
    def blocked_count(self) -> int:
        return sum(
            1
            for record in self.records
            if record.lifecycle_state is PluginLifecycleState.ENABLED and record.blockers
        )

    @property
    def skipped_count(self) -> int:
        return sum(1 for record in self.records if record.skipped)


def build_activation_preflight_report(
    *,
    lifecycle_records: Iterable[PluginLifecycleRecord],
    activation_candidates: Iterable[ActivationManifestCandidate],
    source_conflicts: Iterable[SourceManifestConflict],
) -> PluginActivationPreflightReport:
    candidates_by_id = {candidate.plugin_id: candidate for candidate in activation_candidates}
    conflicts_by_id = {conflict.canonical_id: conflict for conflict in source_conflicts}
    records = tuple(
        preflight_record_for_lifecycle_record(
            lifecycle_record,
            candidate=candidates_by_id.get(lifecycle_record.plugin_id),
            conflict=conflicts_by_id.get(lifecycle_record.plugin_id),
        )
        for lifecycle_record in sorted(lifecycle_records, key=lambda record: record.plugin_id)
    )
    return PluginActivationPreflightReport(records=records)


def preflight_record_for_lifecycle_record(
    lifecycle_record: PluginLifecycleRecord,
    *,
    candidate: ActivationManifestCandidate | None,
    conflict: SourceManifestConflict | None,
) -> PluginActivationPreflightRecord:
    if lifecycle_record.state is not PluginLifecycleState.ENABLED:
        return PluginActivationPreflightRecord(
            plugin_id=lifecycle_record.plugin_id,
            lifecycle_state=lifecycle_record.state,
            eligible=False,
            blockers=(),
            lifecycle_version=lifecycle_record.version,
            manifest_version=None,
            manifest_path=None,
        )

    blockers: list[PluginActivationBlocker] = []
    manifest_version = None
    manifest_path = None

    if conflict is not None:
        blockers.append(
            PluginActivationBlocker(
                code=SOURCE_MANIFEST_CONFLICT,
                detail=(
                    f"source manifest conflict for {lifecycle_record.plugin_id}: "
                    f"{', '.join(conflict.manifest_paths)}"
                ),
            )
        )
    elif candidate is None:
        blockers.append(
            PluginActivationBlocker(
                code=SOURCE_MANIFEST_MISSING,
                detail=f"source manifest missing for {lifecycle_record.plugin_id}.",
            )
        )
    elif candidate.validation_error is not None:
        manifest_path = candidate.manifest_path
        blockers.append(
            PluginActivationBlocker(
                code=ACTIVATION_MANIFEST_INVALID,
                detail=candidate.validation_error,
            )
        )
    elif candidate.manifest is not None:
        manifest_path = candidate.manifest_path
        manifest_version = candidate.manifest.version
        if candidate.manifest.version != lifecycle_record.version:
            blockers.append(
                PluginActivationBlocker(
                    code=MANIFEST_VERSION_MISMATCH,
                    detail=(
                        f"lifecycle version {lifecycle_record.version} does not match "
                        f"manifest version {candidate.manifest.version}."
                    ),
                )
            )

    return PluginActivationPreflightRecord(
        plugin_id=lifecycle_record.plugin_id,
        lifecycle_state=lifecycle_record.state,
        eligible=not blockers,
        blockers=tuple(blockers),
        lifecycle_version=lifecycle_record.version,
        manifest_version=manifest_version,
        manifest_path=manifest_path,
    )
```

- [ ] **Step 4: Run kernel tests and architecture tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_activation_preflight tests.test_architecture -v
```

Expected:

```text
OK
```

- [ ] **Step 5: Commit Task 1**

Run:

```sh
git add tests/test_plugin_activation_preflight.py branespace/kernel/services/plugins/activation_preflight.py
git commit -m "Add plugin activation preflight report"
```

## Task 2: App Runtime Activation Manifest Candidates

**Files:**
- Modify: `branespace/app/runtime/plugin_sources.py`
- Modify: `tests/test_plugin_source_catalog.py`

- [ ] **Step 1: Add failing runtime/source tests**

Append tests to `PluginSourceCatalogTests` in `tests/test_plugin_source_catalog.py`:

```python
    def test_activation_candidate_revalidates_source_manifest_for_activation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "plugins"
            write_manifest(
                root / "settings.plugin" / "plugin.json",
                plugin_id="ai.branespace.settings",
                entrypoints={},
            )

            discovery = discover_source_plugins([root])
            candidates = discover_activation_manifest_candidates(discovery)

        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].plugin_id, "ai.branespace.settings")
        self.assertIsNone(candidates[0].manifest)
        self.assertIn("entrypoints must not be empty", candidates[0].validation_error)

    def test_activation_candidate_does_not_import_runtime_entrypoint(self) -> None:
        module_name = "fixture_activation_runtime_should_not_import"
        sys.modules.pop(module_name, None)
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "plugins"
            runtime_module = Path(tmpdir) / f"{module_name}.py"
            runtime_module.write_text(
                "raise AssertionError('runtime imported')\n",
                encoding="utf-8",
            )
            write_manifest(
                root / "runtime.plugin" / "plugin.json",
                plugin_id="ai.branespace.runtime_activation",
                entrypoints={"python": f"{module_name}:Plugin"},
            )
            sys.path.insert(0, tmpdir)
            try:
                discovery = discover_source_plugins([root])
                candidates = discover_activation_manifest_candidates(discovery)
            finally:
                sys.path.remove(tmpdir)

        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].plugin_id, "ai.branespace.runtime_activation")
        self.assertIsNotNone(candidates[0].manifest)
        self.assertIsNone(candidates[0].validation_error)
        self.assertNotIn(module_name, sys.modules)
```

Add this import at the top:

```python
from branespace.app.runtime.plugin_sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
```

Replace the existing single-line import of `discover_source_plugins`.

- [ ] **Step 2: Run source catalog tests and verify failure**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_source_catalog -v
```

Expected:

```text
ImportError: cannot import name 'discover_activation_manifest_candidates'
```

- [ ] **Step 3: Implement activation candidate discovery**

Modify `branespace/app/runtime/plugin_sources.py`:

```python
from branespace.kernel.services.plugins.activation_preflight import ActivationManifestCandidate
```

Add this function after `discover_source_plugins(...)`:

```python
def discover_activation_manifest_candidates(
    source_discovery: SourcePluginDiscovery,
) -> tuple[ActivationManifestCandidate, ...]:
    candidates: list[ActivationManifestCandidate] = []
    for record in source_discovery.records:
        try:
            manifest = load_plugin_manifest(
                Path(record.manifest_path),
                phase=ManifestValidationPhase.ACTIVATION,
            )
        except (OSError, PluginManifestValidationError) as exc:
            candidates.append(
                ActivationManifestCandidate(
                    plugin_id=record.manifest.id,
                    manifest_path=record.manifest_path,
                    validation_error=str(exc),
                )
            )
            continue

        candidates.append(
            ActivationManifestCandidate(
                plugin_id=record.manifest.id,
                manifest_path=record.manifest_path,
                manifest=manifest,
            )
        )
    return tuple(candidates)
```

- [ ] **Step 4: Run source catalog tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_source_catalog -v
```

Expected:

```text
OK
```

- [ ] **Step 5: Commit Task 2**

Run:

```sh
git add branespace/app/runtime/plugin_sources.py tests/test_plugin_source_catalog.py
git commit -m "Add activation manifest candidate discovery"
```

## Task 3: Status Composition For Activation Preflight

**Files:**
- Modify: `branespace/app/runtime/status.py`
- Modify: `tests/test_local_status.py`
- Modify: `tests/test_cli.py`

- [ ] **Step 1: Add failing local status tests**

In `tests/test_local_status.py`, add these tests to `LocalNodeStatusProbeTests`:

```python
    def test_activation_preflight_passes_when_no_plugins_are_enabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            status = local_kernel_status(app_home)
            activation_preflight = check_named(status.checks, "activation preflight")

        self.assertTrue(status.healthy)
        self.assertEqual(activation_preflight.state, StatusState.PASS)
        self.assertEqual(activation_preflight.detail, "0 eligible, 0 blocked")

    def test_activation_preflight_reports_eligible_enabled_plugin(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            initialize_database(app_home)
            plugin_source_root = root / "plugin-sources"
            write_manifest(
                plugin_source_root / "fixture.provider" / "plugin.json",
                plugin_id="ai.branespace.fixture.provider",
                entrypoints={"python": "fixture_runtime:Plugin"},
            )

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLitePluginLifecycleStore(connection)
                enabled = store.install(
                    plugin_id="ai.branespace.fixture.provider",
                    name="Fixture Provider",
                    version="0.1.0",
                    source_root=str(plugin_source_root),
                    manifest_path=str(plugin_source_root / "fixture.provider" / "plugin.json"),
                )
                store.update_state(plugin_id=enabled.plugin_id, state=PluginLifecycleState.ENABLED)

            status = local_kernel_status(app_home, plugin_source_roots=[plugin_source_root])
            activation_preflight = check_named(status.checks, "activation preflight")
            active_providers = check_named(status.checks, "active capability providers")

        self.assertTrue(status.healthy)
        self.assertEqual(activation_preflight.state, StatusState.PASS)
        self.assertEqual(activation_preflight.detail, "1 eligible, 0 blocked")
        self.assertEqual(active_providers.detail, "0 active providers")

    def test_activation_preflight_blocks_enabled_plugin_without_activation_entrypoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            initialize_database(app_home)
            plugin_source_root = root / "plugin-sources"
            write_manifest(
                plugin_source_root / "fixture.provider" / "plugin.json",
                plugin_id="ai.branespace.fixture.provider",
                entrypoints={},
            )

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLitePluginLifecycleStore(connection)
                enabled = store.install(
                    plugin_id="ai.branespace.fixture.provider",
                    name="Fixture Provider",
                    version="0.1.0",
                    source_root=str(plugin_source_root),
                    manifest_path=str(plugin_source_root / "fixture.provider" / "plugin.json"),
                )
                store.update_state(plugin_id=enabled.plugin_id, state=PluginLifecycleState.ENABLED)

            status = local_kernel_status(app_home, plugin_source_roots=[plugin_source_root])
            activation_preflight = check_named(status.checks, "activation preflight")
            activated_plugins = check_named(status.checks, "activated plugins")
            runtime_loaded_plugins = check_named(status.checks, "runtime-loaded plugins")

        self.assertFalse(status.healthy)
        self.assertEqual(activation_preflight.state, StatusState.FAIL)
        self.assertEqual(activation_preflight.detail, "0 eligible, 1 blocked")
        self.assertEqual(activated_plugins.detail, "0 activated")
        self.assertEqual(runtime_loaded_plugins.detail, "0 runtime loaded")
```

Update the `write_manifest(...)` helper signature and body:

```python
def write_manifest(
    path: Path,
    *,
    plugin_id: str,
    provides: tuple[str, ...] = (),
    requires: tuple[str, ...] = (),
    entrypoints: dict[str, str] | None = None,
) -> None:
```

Set the manifest field:

```python
"entrypoints": entrypoints if entrypoints is not None else {},
```

- [ ] **Step 2: Update CLI expected output tests first**

In `tests/test_cli.py`, add this assertion in `test_doctor_reports_blank_kernel_status_after_init` after enabled plugins:

```python
self.assertIn("activation preflight: pass (0 eligible, 0 blocked)", stdout)
```

No production code is implemented yet, so this test should fail with the local status tests.

- [ ] **Step 3: Run status and CLI tests and verify failure**

Run:

```sh
.venv/bin/python -m unittest tests.test_local_status tests.test_cli -v
```

Expected:

```text
AssertionError: status check not found: activation preflight
```

or missing CLI output for `activation preflight`.

- [ ] **Step 4: Wire preflight into status composition**

Modify imports in `branespace/app/runtime/status.py`:

```python
from branespace.app.runtime.plugin_sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.kernel.services.plugins.activation_preflight import (
    PluginActivationPreflightReport,
    build_activation_preflight_report,
)
```

In `LocalNodeStatusProbe.checks`, after `source_discovery` and lifecycle records:

```python
activation_candidates = discover_activation_manifest_candidates(source_discovery)
activation_preflight = build_activation_preflight_report(
    lifecycle_records=lifecycle_records,
    activation_candidates=activation_candidates,
    source_conflicts=source_discovery.conflicts,
)
```

Add the status check after `enabled_plugins_check(...)`:

```python
activation_preflight_check(
    db.exists,
    db.reachable,
    db.tables,
    lifecycle_error,
    activation_preflight,
),
```

Add this helper below `enabled_plugins_check(...)`:

```python
def activation_preflight_check(
    exists: bool,
    reachable: bool,
    tables: frozenset[str],
    lifecycle_error: str | None,
    report: PluginActivationPreflightReport,
) -> StatusCheck:
    if not exists or not reachable:
        return StatusCheck(
            name="activation preflight",
            state=StatusState.FAIL,
            detail="database unavailable",
        )
    if PLUGIN_LIFECYCLE_TABLE not in tables:
        return StatusCheck(
            name="activation preflight",
            state=StatusState.FAIL,
            detail="table missing",
        )
    if lifecycle_error is not None:
        return StatusCheck(
            name="activation preflight",
            state=StatusState.FAIL,
            detail=f"registry invalid: {lifecycle_error}",
        )
    state = StatusState.FAIL if report.blocked_count else StatusState.PASS
    return StatusCheck(
        name="activation preflight",
        state=state,
        detail=f"{report.eligible_count} eligible, {report.blocked_count} blocked",
    )
```

- [ ] **Step 5: Run status and CLI tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_local_status tests.test_cli -v
```

Expected:

```text
OK
```

- [ ] **Step 6: Commit Task 3**

Run:

```sh
git add branespace/app/runtime/status.py tests/test_local_status.py tests/test_cli.py
git commit -m "Report plugin activation preflight status"
```

## Task 4: Integration Gaps And Boundary Verification

**Files:**
- Modify only if failures reveal gaps:
  - `tests/test_http_status.py`
  - `tests/test_project_metadata.py`
  - `README.md`
  - `BRANESPACE_PROJECT_BLUEPRINT.md`

- [ ] **Step 1: Run full tests**

Run:

```sh
.venv/bin/python -m unittest discover -s tests
```

Expected:

```text
OK
```

If `tests/test_http_status.py` fails because the status check count changed, update the expected count or add an assertion for `activation preflight`:

```python
self.assertIn(
    {
        "name": "activation preflight",
        "state": "pass",
        "detail": "0 eligible, 0 blocked",
    },
    data["checks"],
)
```

- [ ] **Step 2: Run architecture and lint checks**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture -v
.venv/bin/ruff check .
.venv/bin/ruff format --check .
git diff --check
```

Expected:

```text
OK
All checks passed!
124 files already formatted
```

The exact formatted file count may differ after new files are added. Treat any non-zero exit as a blocker.

- [ ] **Step 3: Run package health check**

Run:

```sh
.venv/bin/python -m pip check
```

Expected:

```text
No broken requirements found.
```

The existing pip cache ownership warning is acceptable if followed by `No broken requirements found.`

- [ ] **Step 4: Run CLI smoke checks**

Run:

```sh
.venv/bin/python -m branespace init --home /private/tmp/branespace-activation-preflight-smoke
.venv/bin/python -m branespace doctor --home /private/tmp/branespace-activation-preflight-smoke
.venv/bin/python -m branespace serve --help
```

Expected doctor output includes:

```text
Kernel status: healthy
  - activation preflight: pass (0 eligible, 0 blocked)
  - activated plugins: pass (0 activated)
  - runtime-loaded plugins: pass (0 runtime loaded)
```

- [ ] **Step 5: Run HTTP status smoke check**

Start the server:

```sh
.venv/bin/python -m branespace serve --home /private/tmp/branespace-activation-preflight-smoke --host 127.0.0.1 --port 8773
```

In another command, query status:

```sh
.venv/bin/python -c 'import json, urllib.request; data=json.load(urllib.request.urlopen("http://127.0.0.1:8773/api/v1/status", timeout=5)); print(data["healthy"]); print(next(check for check in data["checks"] if check["name"] == "activation preflight"))'
```

Expected:

```text
True
{'name': 'activation preflight', 'state': 'pass', 'detail': '0 eligible, 0 blocked'}
```

Stop the server with `Ctrl-C` and verify no server session remains active.

- [ ] **Step 6: Commit Task 4 fixes if any**

If Task 4 required changes, commit them:

```sh
git add tests/test_http_status.py tests/test_project_metadata.py README.md BRANESPACE_PROJECT_BLUEPRINT.md
git commit -m "Verify activation preflight integration"
```

If Task 4 required no changes, do not create an empty commit.

## Task 5: Final Review

**Files:**
- No planned file changes.

- [ ] **Step 1: Inspect final branch diff**

Run:

```sh
git status --short --branch
git log --oneline --max-count=5
git diff --stat main..HEAD
git diff --name-status main..HEAD
```

Expected:

```text
## codex/m1-prelude-activation-preflight-design
```

or the active implementation branch name, with a clean worktree.

- [ ] **Step 2: Confirm non-goals by search**

Run:

```sh
rg -n "importlib|__import__|entry_points|runtime_loaded|activated|ActiveCapabilityRegistry\\(|register_active_manifest|migrations/" branespace tests
```

Expected:

- No new runtime import/loading path in activation preflight code.
- No active capability provider registration from preflight.
- No state transition to `activated` or `runtime_loaded`.
- Existing manifest test fixtures may still contain migration strings; that is acceptable.

- [ ] **Step 3: Final verification commands**

Run:

```sh
.venv/bin/python -m unittest discover -s tests
.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/python -m pip check
git diff --check
```

Expected:

```text
OK
All checks passed!
No broken requirements found.
```

- [ ] **Step 4: Report completion with evidence**

Summarize:

- commits created;
- key files changed;
- verification commands and results;
- explicit non-goals preserved.

Do not claim completion unless Step 3 has passed after the last code change.
