# Trusted Local Model Authority Command Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add trusted local `model-inference authority grant/revoke` commands that create exact `model.infer.authority_scope.v1` scoped grants from active model provider contracts.

**Architecture:** Add a transport-neutral model authority app-service under `branespace.app.services.model_inference`, then expose it through the existing CLI `model-inference` namespace. The service derives provider plugin id, risk class, provider class, data-egress class, and connection type id from active runtime/provider descriptors, then calls the existing `ScopedPermissionGrantService`; it never executes providers, resolves secrets, creates connections, or accepts raw authority JSON.

**Tech Stack:** Python 3.14, unittest, SQLite scoped permission projection, existing plugin runtime loader, existing model inference authority domain, ruff.

---

## Source Documents

Read before implementing:

- `docs/adr/ADR-083-trusted-local-model-authority-command-boundary.md`
- `docs/superpowers/specs/2026-07-04-trusted-local-model-authority-command-boundary-design.md`
- `docs/adr/ADR-079-provider-model-scoped-invocation-authority-boundary.md`
- `docs/adr/ADR-082-trusted-local-model-invocation-boundary.md`

## Scope

Implement:

- `branespace model-inference authority grant`
- `branespace model-inference authority revoke`
- a transport-neutral app-service command that derives exact
  `model.infer.authority_scope.v1` from active runtime/provider metadata
- sanitized grant/revoke result DTOs
- deterministic service and CLI tests
- architecture guards for ADR-083

Do not implement:

- generic `permission-grants grant-scoped`
- raw authority scope JSON input
- first-party assistant caller plugin
- provider defaults or model defaults
- model catalog or aliases
- HTTP/Web Shell model authority mutation
- provider execution inside authority commands
- connection creation/defaulting/inspection inside authority commands
- secret vault resolution inside authority commands
- prompt or output persistence

## File Structure

Create:

- `branespace/app/services/model_inference/authority_commands.py`
  - Owns command policy, authority derivation, scoped grant/revoke persistence,
    and sanitized result construction for model authority commands.
- `tests/test_model_inference_authority_commands.py`
  - Tests the app-service command with deterministic model provider fixtures.

Modify:

- `branespace/app/services/model_inference/dtos.py`
  - Add `ModelInferenceAuthorityCommandResult`.
- `branespace/app/services/model_inference/__init__.py`
  - Export the new grant/revoke service functions, DTO, and error type.
- `branespace/app/cli/main.py`
  - Add `model-inference authority grant/revoke`, runners, and output
    printers.
- `tests/test_cli.py`
  - Add CLI coverage for grant, revoke, idempotency, rejection paths, and
    sanitized output.
- `tests/test_architecture.py`
  - Add ADR-083 guards.

Do not modify:

- `branespace/kernel/**`
- `branespace/data_layer/**`
- `branespace/surfaces/http/**`
- `plugins/**`
- `shell/web/**`
- `pyproject.toml`

## Constants And Names

Use these command names:

```python
MODEL_INFERENCE_AUTHORITY_GRANT_COMMAND = "kernel.model_inference.authority.grant"
MODEL_INFERENCE_AUTHORITY_REVOKE_COMMAND = "kernel.model_inference.authority.revoke"
```

Use these user-facing error reasons where applicable:

```python
HOME_NOT_INITIALIZED_REASON = "Branespace home is not initialized; run `branespace init` first."
CALLER_INACTIVE_REASON = "caller plugin is not active for model inference authority."
CALLER_CAPABILITY_MISSING_REASON = "caller plugin does not require model.infer."
PROVIDER_UNAVAILABLE_REASON = "model provider is not active for model.infer."
PROVIDER_AUTHORITY_MISSING_REASON = "model provider does not declare model inference authority."
```

Use existing constants:

```python
MODEL_INFER_CAPABILITY_NAME = "model.infer"
MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID = "model.infer.authority_scope.v1"
```

## Task 1: App-Service Model Authority Command

**Files:**

- Create: `tests/test_model_inference_authority_commands.py`
- Create: `branespace/app/services/model_inference/authority_commands.py`
- Modify: `branespace/app/services/model_inference/dtos.py`
- Modify: `branespace/app/services/model_inference/__init__.py`

- [ ] **Step 1: Write failing service tests**

Create `tests/test_model_inference_authority_commands.py`:

```python
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.model_inference import (
    ModelInferenceAuthorityCommandError,
    grant_model_inference_authority,
    invoke_local_model_inference,
    revoke_model_inference_authority,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME
from tests.test_capability_admission_inspection import (
    install_enable_activate_plugin,
    write_manifest,
)
from tests.test_model_inference_scoped_authority import (
    SCOPED_MODEL_CALLER_PLUGIN_ID,
    SCOPED_MODEL_CONNECTION_TYPE_ID,
    SCOPED_MODEL_DATA_EGRESS_CLASS,
    SCOPED_MODEL_PROVIDER_CLASS,
    SCOPED_MODEL_PROVIDER_ID,
    SCOPED_MODEL_PROVIDER_PLUGIN_ID,
    scoped_fixture,
)

NON_MODEL_CALLER_PLUGIN_ID = "ai.branespace.fixture.non_model_caller"


class ModelInferenceAuthorityCommandTests(unittest.TestCase):
    def test_grant_derives_scope_and_authorizes_matching_model(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, call_log_path = scoped_fixture(root)

            result = grant_model_inference_authority(
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
                actor_id="local-user",
            )

            self.assertEqual(result.operation, "grant")
            self.assertEqual(result.caller_plugin_id, SCOPED_MODEL_CALLER_PLUGIN_ID)
            self.assertEqual(result.capability_name, MODEL_INFER_CAPABILITY_NAME)
            self.assertEqual(result.risk_class, "high")
            self.assertEqual(result.provider_id, SCOPED_MODEL_PROVIDER_ID)
            self.assertEqual(result.provider_plugin_id, SCOPED_MODEL_PROVIDER_PLUGIN_ID)
            self.assertEqual(result.provider_class, SCOPED_MODEL_PROVIDER_CLASS)
            self.assertEqual(result.model_id, "deterministic.echo")
            self.assertEqual(result.data_egress_class, SCOPED_MODEL_DATA_EGRESS_CLASS)
            self.assertEqual(result.connection_type_id, SCOPED_MODEL_CONNECTION_TYPE_ID)
            self.assertEqual(result.authority_scope_schema_id, "model.infer.authority_scope.v1")
            self.assertTrue(result.authority_scope_digest.startswith("sha256:"))
            self.assertEqual(result.status, "active")
            self.assertFalse(result.already_granted)
            self.assertFalse(result.reactivated)
            self.assertFalse(call_log_path.exists())

            invocation = invoke_local_model_inference(
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                input_text="authorized",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(invocation.invocation_state, "succeeded")
            self.assertEqual(invocation.text_outputs, ("scoped: authorized",))
            self.assertEqual(call_log_path.read_text(encoding="utf-8"), "called\n")

    def test_grant_is_model_exact_and_does_not_authorize_another_model(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, call_log_path = scoped_fixture(root)
            grant_model_inference_authority(
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )

            invocation = invoke_local_model_inference(
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.other",
                input_text="blocked",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(invocation.invocation_state, "admission_denied")
            self.assertEqual(invocation.invocation_reason, "scoped model authority grant required")
            self.assertFalse(call_log_path.exists())

    def test_grant_is_idempotent_and_reactivates_revoked_authority(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)

            first = grant_model_inference_authority(
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )
            second = grant_model_inference_authority(
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )
            revoked = revoke_model_inference_authority(
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )
            third = grant_model_inference_authority(
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertFalse(first.already_granted)
            self.assertFalse(first.reactivated)
            self.assertTrue(second.already_granted)
            self.assertFalse(second.reactivated)
            self.assertTrue(revoked.grant_found)
            self.assertFalse(revoked.already_revoked)
            self.assertFalse(third.already_granted)
            self.assertTrue(third.reactivated)

    def test_revoke_derives_same_scope_and_blocks_future_invocation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, call_log_path = scoped_fixture(root)
            granted = grant_model_inference_authority(
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )

            revoked = revoke_model_inference_authority(
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
                actor_id="local-user",
            )

            self.assertEqual(revoked.operation, "revoke")
            self.assertEqual(revoked.authority_scope_digest, granted.authority_scope_digest)
            self.assertEqual(revoked.status, "revoked")
            self.assertTrue(revoked.grant_found)
            self.assertFalse(revoked.already_revoked)
            self.assertFalse(call_log_path.exists())

            invocation = invoke_local_model_inference(
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                input_text="blocked after revoke",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(invocation.invocation_state, "admission_denied")
            self.assertFalse(call_log_path.exists())

    def test_revoke_missing_authority_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)

            result = revoke_model_inference_authority(
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(result.status, "revoked")
            self.assertFalse(result.grant_found)
            self.assertTrue(result.already_revoked)

    def test_grant_requires_active_caller_that_declares_model_infer(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)
            write_non_model_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, NON_MODEL_CALLER_PLUGIN_ID, plugin_source_root)

            with self.assertRaisesRegex(
                ModelInferenceAuthorityCommandError,
                "caller plugin does not require model.infer",
            ):
                grant_model_inference_authority(
                    home=app_home,
                    caller_plugin_id=NON_MODEL_CALLER_PLUGIN_ID,
                    provider_id=SCOPED_MODEL_PROVIDER_ID,
                    model_id="deterministic.echo",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=(plugin_source_root,),
                )

            with self.assertRaisesRegex(
                ModelInferenceAuthorityCommandError,
                "caller plugin is not active",
            ):
                grant_model_inference_authority(
                    home=app_home,
                    caller_plugin_id="ai.branespace.fixture.missing_caller",
                    provider_id=SCOPED_MODEL_PROVIDER_ID,
                    model_id="deterministic.echo",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=(plugin_source_root,),
                )

    def test_grant_rejects_provider_without_model_authority_descriptor(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)
            provider_id = "ai.branespace.fixture.no_authority_provider.default"
            plugin_id = "ai.branespace.fixture.no_authority_provider"
            write_model_provider_without_authority(plugin_source_root, plugin_id, provider_id)
            install_enable_activate_plugin(app_home, plugin_id, plugin_source_root)

            with self.assertRaisesRegex(
                ModelInferenceAuthorityCommandError,
                "model provider does not declare model inference authority",
            ):
                grant_model_inference_authority(
                    home=app_home,
                    caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                    provider_id=provider_id,
                    model_id="deterministic.echo",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=(plugin_source_root,),
                )


def write_non_model_caller_fixture(source_root: Path) -> Path:
    module_name = NON_MODEL_CALLER_PLUGIN_ID.rsplit(".", 1)[-1]
    plugin_dir = source_root / module_name
    write_manifest(
        plugin_dir,
        plugin_id=NON_MODEL_CALLER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[],
        requires=["system.provider_probe.observe"],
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


def write_model_provider_without_authority(
    source_root: Path,
    plugin_id: str,
    provider_id: str,
) -> Path:
    module_name = plugin_id.rsplit(".", 1)[-1]
    plugin_dir = source_root / module_name
    write_manifest(
        plugin_dir,
        plugin_id=plugin_id,
        entrypoint=f"{module_name}:register",
        provides=[{"name": MODEL_INFER_CAPABILITY_NAME, "risk_class": "high"}],
        requires=[],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME",
                "",
                "",
                "def handle_model_infer(request):",
                "    return {'ok': True}",
                "",
                "",
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={provider_id!r},",
                "        capability_name=MODEL_INFER_CAPABILITY_NAME,",
                "        risk_class='high',",
                "        handler=handle_model_infer,",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the failing service tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_model_inference_authority_commands -v
```

Expected: FAIL with an import error for `grant_model_inference_authority`.

- [ ] **Step 3: Add the authority command DTO**

Modify `branespace/app/services/model_inference/dtos.py` by appending:

```python
@dataclass(frozen=True)
class ModelInferenceAuthorityCommandResult:
    app_home: Path
    operation: str
    caller_plugin_id: str
    capability_name: str
    risk_class: str
    provider_id: str
    provider_plugin_id: str
    provider_class: str
    model_id: str
    data_egress_class: str
    connection_type_id: str | None
    authority_scope_schema_id: str
    authority_scope_digest: str
    status: str
    already_granted: bool = False
    reactivated: bool = False
    grant_found: bool = False
    already_revoked: bool = False
```

- [ ] **Step 4: Add the authority command service**

Create `branespace/app/services/model_inference/authority_commands.py`:

```python
from __future__ import annotations

from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from branespace.app.services.plugin_runtime import (
    ModelInferenceProviderAuthorityDescriptor,
    load_plugin_runtime_providers,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_OPERATION_ERRORS,
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.model_inference_authority import (
    ModelInferenceAuthorityScope,
    ModelInferenceAuthorityValidationError,
)
from branespace.kernel.domain.permissions import PermissionValidationError
from branespace.kernel.domain.scoped_permissions import ScopedPermissionGrantStatus
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.permissions.scoped_grants import (
    ScopedPermissionGrantService,
)

from .dtos import ModelInferenceAuthorityCommandResult

MODEL_INFERENCE_AUTHORITY_GRANT_COMMAND = "kernel.model_inference.authority.grant"
MODEL_INFERENCE_AUTHORITY_REVOKE_COMMAND = "kernel.model_inference.authority.revoke"

HOME_NOT_INITIALIZED_REASON = "Branespace home is not initialized; run `branespace init` first."
CALLER_INACTIVE_REASON = "caller plugin is not active for model inference authority."
CALLER_CAPABILITY_MISSING_REASON = "caller plugin does not require model.infer."
PROVIDER_UNAVAILABLE_REASON = "model provider is not active for model.infer."
PROVIDER_AUTHORITY_MISSING_REASON = "model provider does not declare model inference authority."

MODEL_INFERENCE_AUTHORITY_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=MODEL_INFERENCE_AUTHORITY_GRANT_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
        CommandDescriptor(
            name=MODEL_INFERENCE_AUTHORITY_REVOKE_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
    )
)


class ModelInferenceAuthorityCommandError(RuntimeError):
    """Raised when model authority grant/revoke cannot be attempted."""


@dataclass(frozen=True)
class DerivedModelInferenceAuthority:
    app_home: Path
    caller_plugin_id: str
    provider_descriptor: ActiveCapabilityProviderDescriptor
    authority: ModelInferenceProviderAuthorityDescriptor
    model_id: str
    scope: ModelInferenceAuthorityScope


def grant_model_inference_authority(
    *,
    home: Path | None,
    caller_plugin_id: str,
    provider_id: str,
    model_id: str,
    command_origin: str | None,
    plugin_source_roots: Iterable[Path] = (),
    actor_id: str | None = None,
) -> ModelInferenceAuthorityCommandResult:
    require_model_authority_command_allowed(
        MODEL_INFERENCE_AUTHORITY_GRANT_COMMAND,
        command_origin,
        actor_id,
    )
    derived = derive_model_inference_authority(
        home=home,
        caller_plugin_id=caller_plugin_id,
        provider_id=provider_id,
        model_id=model_id,
        plugin_source_roots=plugin_source_roots,
    )
    db_path = database_path(derived.app_home)
    try:
        with closing(connect_database(db_path)) as connection:
            grant_store = SQLiteScopedPermissionGrantStore(connection)
            existing = grant_store.get(
                caller_plugin_id=derived.caller_plugin_id,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class=derived.provider_descriptor.risk_class,
                authority_scope_schema_id=derived.scope.schema_id,
                authority_scope_digest=derived.scope.digest,
            )
            already_granted = (
                existing is not None and existing.status is ScopedPermissionGrantStatus.ACTIVE
            )
            reactivated = (
                existing is not None and existing.status is ScopedPermissionGrantStatus.REVOKED
            )
            record = ScopedPermissionGrantService(
                grants=grant_store,
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            ).grant(
                caller_plugin_id=derived.caller_plugin_id,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class=derived.provider_descriptor.risk_class,
                authority_scope_schema_id=derived.scope.schema_id,
                authority_scope=derived.scope.payload,
                authority_scope_digest=derived.scope.digest,
                actor_id=actor_id,
            )
    except PermissionValidationError as exc:
        raise ModelInferenceAuthorityCommandError(str(exc)) from exc
    except DATABASE_OPERATION_ERRORS as exc:
        raise ModelInferenceAuthorityCommandError(
            f"Model inference authority grant failed: {exc}"
        ) from exc

    return result_from_derived_authority(
        derived=derived,
        operation="grant",
        status=record.status.value,
        already_granted=already_granted,
        reactivated=reactivated,
    )


def revoke_model_inference_authority(
    *,
    home: Path | None,
    caller_plugin_id: str,
    provider_id: str,
    model_id: str,
    command_origin: str | None,
    plugin_source_roots: Iterable[Path] = (),
    actor_id: str | None = None,
) -> ModelInferenceAuthorityCommandResult:
    require_model_authority_command_allowed(
        MODEL_INFERENCE_AUTHORITY_REVOKE_COMMAND,
        command_origin,
        actor_id,
    )
    derived = derive_model_inference_authority(
        home=home,
        caller_plugin_id=caller_plugin_id,
        provider_id=provider_id,
        model_id=model_id,
        plugin_source_roots=plugin_source_roots,
    )
    db_path = database_path(derived.app_home)
    try:
        with closing(connect_database(db_path)) as connection:
            result = ScopedPermissionGrantService(
                grants=SQLiteScopedPermissionGrantStore(connection),
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            ).revoke(
                caller_plugin_id=derived.caller_plugin_id,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class=derived.provider_descriptor.risk_class,
                authority_scope_schema_id=derived.scope.schema_id,
                authority_scope_digest=derived.scope.digest,
                actor_id=actor_id,
            )
    except PermissionValidationError as exc:
        raise ModelInferenceAuthorityCommandError(str(exc)) from exc
    except DATABASE_OPERATION_ERRORS as exc:
        raise ModelInferenceAuthorityCommandError(
            f"Model inference authority revoke failed: {exc}"
        ) from exc

    status = (
        result.record.status.value
        if result.record is not None
        else ScopedPermissionGrantStatus.REVOKED.value
    )
    return result_from_derived_authority(
        derived=derived,
        operation="revoke",
        status=status,
        grant_found=result.grant_found,
        already_revoked=result.already_revoked,
    )


def require_model_authority_command_allowed(
    command_name: str,
    command_origin: str | None,
    actor_id: str | None,
) -> None:
    try:
        MODEL_INFERENCE_AUTHORITY_COMMAND_POLICY.require_allowed(
            CommandRequest(command_name=command_name, origin=command_origin, actor_id=actor_id)
        )
    except (CommandValidationError, CommandPolicyDenied) as exc:
        raise ModelInferenceAuthorityCommandError(str(exc)) from exc


def derive_model_inference_authority(
    *,
    home: Path | None,
    caller_plugin_id: str,
    provider_id: str,
    model_id: str,
    plugin_source_roots: Iterable[Path],
) -> DerivedModelInferenceAuthority:
    app_home = resolve_home(home)
    db_path = database_path(app_home)
    if not db_path.is_file():
        raise ModelInferenceAuthorityCommandError(HOME_NOT_INITIALIZED_REASON)

    runtime = load_plugin_runtime_providers(
        home=app_home,
        plugin_source_roots=plugin_source_roots,
    )
    registry = runtime.active_capabilities
    if not registry.has_plugin(caller_plugin_id):
        raise ModelInferenceAuthorityCommandError(CALLER_INACTIVE_REASON)
    if not registry.plugin_requires(caller_plugin_id, MODEL_INFER_CAPABILITY_NAME):
        raise ModelInferenceAuthorityCommandError(CALLER_CAPABILITY_MISSING_REASON)

    provider_descriptor = next(
        (
            descriptor
            for descriptor in registry.descriptors_for(MODEL_INFER_CAPABILITY_NAME)
            if descriptor.provider_id == provider_id
        ),
        None,
    )
    if provider_descriptor is None:
        raise ModelInferenceAuthorityCommandError(PROVIDER_UNAVAILABLE_REASON)

    authority = next(
        (
            descriptor
            for descriptor in runtime.model_inference_authorities
            if descriptor.provider_id == provider_descriptor.provider_id
            and descriptor.provider_plugin_id == provider_descriptor.provider_plugin_id
        ),
        None,
    )
    if authority is None:
        raise ModelInferenceAuthorityCommandError(PROVIDER_AUTHORITY_MISSING_REASON)

    try:
        scope = ModelInferenceAuthorityScope.from_parts(
            provider_id=provider_descriptor.provider_id,
            provider_plugin_id=provider_descriptor.provider_plugin_id,
            provider_class=authority.provider_class,
            model_id=model_id,
            data_egress_class=authority.data_egress_class,
            connection_type_id=authority.connection_type_id,
        )
    except ModelInferenceAuthorityValidationError as exc:
        raise ModelInferenceAuthorityCommandError(str(exc)) from exc

    return DerivedModelInferenceAuthority(
        app_home=app_home,
        caller_plugin_id=caller_plugin_id,
        provider_descriptor=provider_descriptor,
        authority=authority,
        model_id=model_id,
        scope=scope,
    )


def result_from_derived_authority(
    *,
    derived: DerivedModelInferenceAuthority,
    operation: str,
    status: str,
    already_granted: bool = False,
    reactivated: bool = False,
    grant_found: bool = False,
    already_revoked: bool = False,
) -> ModelInferenceAuthorityCommandResult:
    return ModelInferenceAuthorityCommandResult(
        app_home=derived.app_home,
        operation=operation,
        caller_plugin_id=derived.caller_plugin_id,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        risk_class=derived.provider_descriptor.risk_class.value,
        provider_id=derived.provider_descriptor.provider_id,
        provider_plugin_id=derived.provider_descriptor.provider_plugin_id,
        provider_class=derived.authority.provider_class,
        model_id=derived.model_id,
        data_egress_class=derived.authority.data_egress_class,
        connection_type_id=derived.authority.connection_type_id,
        authority_scope_schema_id=derived.scope.schema_id,
        authority_scope_digest=derived.scope.digest,
        status=status,
        already_granted=already_granted,
        reactivated=reactivated,
        grant_found=grant_found,
        already_revoked=already_revoked,
    )
```

- [ ] **Step 5: Export service symbols**

Modify `branespace/app/services/model_inference/__init__.py` to export:

```python
from .authority_commands import (
    ModelInferenceAuthorityCommandError,
    grant_model_inference_authority,
    revoke_model_inference_authority,
)
from .dtos import (
    LocalModelInferenceInvocationResult,
    ModelInferenceAuthorityCommandResult,
)
```

Keep existing exports intact.

- [ ] **Step 6: Run service tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_model_inference_authority_commands tests.test_model_inference_local_invocation tests.test_model_inference_scoped_authority -v
```

Expected: PASS.

- [ ] **Step 7: Commit Task 1**

Run:

```bash
git add branespace/app/services/model_inference tests/test_model_inference_authority_commands.py
git commit -m "Add trusted local model authority service"
```

## Task 2: CLI Model Authority Commands

**Files:**

- Modify: `branespace/app/cli/main.py`
- Modify: `tests/test_cli.py`

- [ ] **Step 1: Write failing CLI tests**

Append tests to `tests/test_cli.py` near the existing `model-inference invoke`
tests:

```python
    def test_model_inference_authority_grant_authorizes_matching_model(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)

            code, stdout, stderr = self.run_cli(
                [
                    "model-inference",
                    "authority",
                    "grant",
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
                    "--actor-id",
                    "local-user",
                ]
            )

            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            self.assertIn("Model authority grant: active", stdout)
            self.assertIn(f"caller_plugin_id: {SCOPED_MODEL_CALLER_PLUGIN_ID}", stdout)
            self.assertIn(f"provider_id: {SCOPED_MODEL_PROVIDER_ID}", stdout)
            self.assertIn("provider_class: cloud_api", stdout)
            self.assertIn("model_id: deterministic.echo", stdout)
            self.assertIn("data_egress_class: external_provider", stdout)
            self.assertIn("authority_scope_schema_id: model.infer.authority_scope.v1", stdout)
            self.assertRegex(stdout, r"authority_scope_digest: sha256:[0-9a-f]{64}")
            self.assertIn("already_granted: no", stdout)
            self.assertIn("reactivated: no", stdout)
            self.assertNotIn("authority_scope:", stdout)
            self.assertNotIn("secret", stdout.lower())

            invoke_code, invoke_stdout, invoke_stderr = self.run_cli(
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
                    "hello authority",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(invoke_code, 0, invoke_stdout + invoke_stderr)
            self.assertEqual(invoke_stderr, "")
            self.assertIn("Model inference: succeeded", invoke_stdout)
            self.assertIn("scoped: hello authority", invoke_stdout)

    def test_model_inference_authority_grant_reports_idempotent_regrant(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)
            args = [
                "model-inference",
                "authority",
                "grant",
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

            first_code, first_stdout, first_stderr = self.run_cli(args)
            second_code, second_stdout, second_stderr = self.run_cli(args)

            self.assertEqual(first_code, 0, first_stdout + first_stderr)
            self.assertEqual(second_code, 0, second_stdout + second_stderr)
            self.assertIn("already_granted: no", first_stdout)
            self.assertIn("already_granted: yes", second_stdout)
            self.assertIn("reactivated: no", second_stdout)

    def test_model_inference_authority_revoke_blocks_future_invocation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, call_log_path = scoped_fixture(root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")

            code, stdout, stderr = self.run_cli(
                [
                    "model-inference",
                    "authority",
                    "revoke",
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
            self.assertIn("Model authority revoke: revoked", stdout)
            self.assertIn("grant_found: yes", stdout)
            self.assertIn("already_revoked: no", stdout)

            invoke_code, invoke_stdout, invoke_stderr = self.run_cli(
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
                    "blocked after revoke",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertNotEqual(invoke_code, 0)
            self.assertEqual(invoke_stderr, "")
            self.assertIn("Model inference: admission_denied", invoke_stdout)
            self.assertFalse(call_log_path.exists())

    def test_model_inference_authority_grant_rejects_non_model_caller(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)

            code, stdout, stderr = self.run_cli(
                [
                    "model-inference",
                    "authority",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.fixture.missing_caller",
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("caller plugin is not active", stderr)

    def test_model_inference_authority_help_describes_grant_and_revoke(self) -> None:
        code, stdout, stderr = self.run_cli(["model-inference", "authority", "--help"])

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("grant", stdout)
        self.assertIn("revoke", stdout)
```

- [ ] **Step 2: Run the failing CLI tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli.BranespaceCliTests.test_model_inference_authority_grant_authorizes_matching_model tests.test_cli.BranespaceCliTests.test_model_inference_authority_grant_reports_idempotent_regrant tests.test_cli.BranespaceCliTests.test_model_inference_authority_revoke_blocks_future_invocation tests.test_cli.BranespaceCliTests.test_model_inference_authority_grant_rejects_non_model_caller tests.test_cli.BranespaceCliTests.test_model_inference_authority_help_describes_grant_and_revoke -v
```

Expected: FAIL because the `authority` subcommand does not exist.

- [ ] **Step 3: Import service symbols in CLI**

Modify the model-inference imports in `branespace/app/cli/main.py` to include:

```python
from branespace.app.services.model_inference import (
    LOCAL_MODEL_INPUT_EMPTY_REASON,
    ModelInferenceAuthorityCommandError,
    ModelInferenceAuthorityCommandResult,
    invoke_local_model_inference,
    grant_model_inference_authority,
    revoke_model_inference_authority,
)
```

Keep existing model inference imports intact.

- [ ] **Step 4: Add CLI parser for authority grant/revoke**

Inside the existing `model_inference_parser` block, after creating
`model_inference_subcommands`, add:

```python
    model_inference_authority_parser = model_inference_subcommands.add_parser(
        "authority",
        help="Grant or revoke exact model provider authority.",
    )
    model_inference_authority_subcommands = model_inference_authority_parser.add_subparsers(
        dest="model_inference_authority_command",
        required=True,
    )

    model_inference_authority_grant_parser = model_inference_authority_subcommands.add_parser(
        "grant",
        help="Grant exact authority for one caller, provider, and model.",
    )
    add_home_argument(model_inference_authority_grant_parser)
    add_plugin_source_roots_argument(model_inference_authority_grant_parser)
    model_inference_authority_grant_parser.add_argument(
        "--caller-plugin-id",
        required=True,
        help="Caller plugin id receiving model authority.",
    )
    model_inference_authority_grant_parser.add_argument(
        "--provider-id",
        required=True,
        help="Active model provider id to authorize.",
    )
    model_inference_authority_grant_parser.add_argument(
        "--model-id",
        required=True,
        help="Exact provider model id to authorize.",
    )
    model_inference_authority_grant_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who granted model authority.",
    )
    model_inference_authority_grant_parser.set_defaults(
        func=run_model_inference_authority_grant,
    )

    model_inference_authority_revoke_parser = model_inference_authority_subcommands.add_parser(
        "revoke",
        help="Revoke exact authority for one caller, provider, and model.",
    )
    add_home_argument(model_inference_authority_revoke_parser)
    add_plugin_source_roots_argument(model_inference_authority_revoke_parser)
    model_inference_authority_revoke_parser.add_argument(
        "--caller-plugin-id",
        required=True,
        help="Caller plugin id losing model authority.",
    )
    model_inference_authority_revoke_parser.add_argument(
        "--provider-id",
        required=True,
        help="Active model provider id to revoke.",
    )
    model_inference_authority_revoke_parser.add_argument(
        "--model-id",
        required=True,
        help="Exact provider model id to revoke.",
    )
    model_inference_authority_revoke_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who revoked model authority.",
    )
    model_inference_authority_revoke_parser.set_defaults(
        func=run_model_inference_authority_revoke,
    )
```

- [ ] **Step 5: Add CLI runners and printers**

Add near `run_model_inference_invoke` in `branespace/app/cli/main.py`:

```python
def run_model_inference_authority_grant(args: argparse.Namespace) -> int:
    try:
        result = grant_model_inference_authority(
            home=args.home,
            caller_plugin_id=args.caller_plugin_id,
            provider_id=args.provider_id,
            model_id=args.model_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=plugin_source_roots_from_args(args),
            actor_id=args.actor_id,
        )
    except ModelInferenceAuthorityCommandError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_model_inference_authority_result(result)
    return 0


def run_model_inference_authority_revoke(args: argparse.Namespace) -> int:
    try:
        result = revoke_model_inference_authority(
            home=args.home,
            caller_plugin_id=args.caller_plugin_id,
            provider_id=args.provider_id,
            model_id=args.model_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=plugin_source_roots_from_args(args),
            actor_id=args.actor_id,
        )
    except ModelInferenceAuthorityCommandError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_model_inference_authority_result(result)
    return 0


def print_model_inference_authority_result(
    result: ModelInferenceAuthorityCommandResult,
) -> None:
    title = (
        "Model authority grant"
        if result.operation == "grant"
        else "Model authority revoke"
    )
    print(f"{title}: {result.status}")
    print(f"app_home: {result.app_home}")
    print(f"caller_plugin_id: {result.caller_plugin_id}")
    print(f"capability_name: {result.capability_name}")
    print(f"risk_class: {result.risk_class}")
    print(f"provider_id: {result.provider_id}")
    print(f"provider_plugin_id: {result.provider_plugin_id}")
    print(f"provider_class: {result.provider_class}")
    print(f"model_id: {result.model_id}")
    print(f"data_egress_class: {result.data_egress_class}")
    print(f"connection_type_id: {result.connection_type_id or 'none'}")
    print(f"authority_scope_schema_id: {result.authority_scope_schema_id}")
    print(f"authority_scope_digest: {result.authority_scope_digest}")
    if result.operation == "grant":
        print(f"already_granted: {yes_no(result.already_granted)}")
        print(f"reactivated: {yes_no(result.reactivated)}")
    else:
        print(f"grant_found: {yes_no(result.grant_found)}")
        print(f"already_revoked: {yes_no(result.already_revoked)}")
```

This follows the existing CLI style used by nearby permission and model
inference printers.

- [ ] **Step 6: Run CLI tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli -v
```

Expected: PASS.

- [ ] **Step 7: Run service and CLI model authority tests together**

Run:

```bash
.venv/bin/python -m unittest tests.test_model_inference_authority_commands tests.test_cli -v
```

Expected: PASS.

- [ ] **Step 8: Commit Task 2**

Run:

```bash
git add branespace/app/cli/main.py tests/test_cli.py
git commit -m "Add trusted local model authority CLI"
```

## Task 3: Architecture Guards

**Files:**

- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Add failing ADR-083 architecture guards**

Add a new test class near the other model-inference architecture tests in
`tests/test_architecture.py`:

```python
class TrustedLocalModelAuthorityArchitectureTests(unittest.TestCase):
    def test_model_authority_command_does_not_accept_raw_scope_or_derived_fields(self) -> None:
        source = (PACKAGE_ROOT / "app" / "cli" / "main.py").read_text(encoding="utf-8")
        forbidden_terms = (
            "grant-scoped",
            "authority-scope-json",
            "authority_scope_json",
            "authority-scope-digest",
            "authority_scope_digest_argument",
            "--provider-plugin-id",
            "--provider-class",
            "--data-egress-class",
            "--connection-type-id",
            "--risk-class",
            "--connection-id",
            "--secret-ref",
        )

        offenders = [term for term in forbidden_terms if term in source]

        self.assertEqual(offenders, [])

    def test_model_authority_service_does_not_execute_providers_or_resolve_secrets(self) -> None:
        source = (
            PACKAGE_ROOT
            / "app"
            / "services"
            / "model_inference"
            / "authority_commands.py"
        ).read_text(encoding="utf-8")
        forbidden_terms = (
            "invoke_model_inference",
            "invoke_local_model_inference",
            "invoke_capability_provider",
            "ProviderRuntimeConnectionContext",
            "require_default_connection",
            "require_secret",
            ".reveal(",
            "SecretVault",
            "vault",
            "handler(",
        )

        offenders = [term for term in forbidden_terms if term in source]

        self.assertEqual(offenders, [])

    def test_model_authority_adds_no_http_or_web_shell_mutation_surface(self) -> None:
        route_terms = (
            "model-inference-authority",
            "model_authority",
            "model-authority",
            "authority/grant",
            "authority/revoke",
            "grant-model-authority",
            "revoke-model-authority",
        )
        offenders = []

        for path in sorted((PACKAGE_ROOT / "surfaces" / "http").rglob("*.py")):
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
            if any(term in normalized_source for term in route_terms):
                offenders.append(str(Path("shell") / "web" / "src" / relative_path))

        self.assertEqual(offenders, [])

    def test_model_authority_adds_no_assistant_defaults_catalogs_or_prompt_output_store(
        self,
    ) -> None:
        forbidden_terms = (
            "assistant_caller",
            "assistant caller",
            "default_caller",
            "default_provider_id",
            "provider_default",
            "default_model_id",
            "model_catalog",
            "model catalog",
            "prompt_store",
            "output_store",
            "conversation_id",
            "message_id",
        )
        checked_roots = (
            (PACKAGE_ROOT, {".py"}),
            (PROJECT_ROOT / "plugins", {".py", ".json"}),
        )
        offenders = []

        for root, suffixes in checked_roots:
            if not root.exists():
                continue
            for path in sorted(root.rglob("*")):
                if not path.is_file() or path.suffix not in suffixes:
                    continue
                if "__pycache__" in path.parts:
                    continue
                if "generated" in path.parts:
                    continue
                relative = path.relative_to(PROJECT_ROOT)
                text = path.read_text(encoding="utf-8", errors="ignore").casefold()
                for term in forbidden_terms:
                    if term in text:
                        offenders.append(f"{relative} contains {term}")

        self.assertEqual(offenders, [])
```

- [ ] **Step 2: Run failing architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture.TrustedLocalModelAuthorityArchitectureTests -v
```

Expected: PASS if the implementation already respects the boundary. If any
guard fails because a forbidden term is too broad and catches accepted older
code, narrow the guard to the new model authority files or route inventory
instead of weakening ADR-083.

- [ ] **Step 3: Run full architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture -v
```

Expected: PASS.

- [ ] **Step 4: Commit Task 3**

Run:

```bash
git add tests/test_architecture.py
git commit -m "Guard trusted local model authority boundary"
```

## Task 4: Final Verification

**Files:**

- No source changes expected.

- [ ] **Step 1: Run focused model authority and model inference tests**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_model_inference_authority_commands \
  tests.test_model_inference_local_invocation \
  tests.test_model_inference_scoped_authority \
  tests.test_model_inference_invocation_events \
  tests.test_openai_provider_runtime \
  tests.test_cli \
  tests.test_architecture \
  -v
```

Expected: PASS.

- [ ] **Step 2: Run full test suite**

Run:

```bash
.venv/bin/python -m unittest -q
```

Expected: PASS.

- [ ] **Step 3: Run lint and format checks**

Run:

```bash
.venv/bin/python -m ruff check branespace tests
.venv/bin/python -m ruff format --check branespace tests
```

Expected:

```text
All checks passed!
429 files already formatted
```

The formatted file count may increase if new files are added; a different
count is acceptable when the command exits `0`.

- [ ] **Step 4: Run whitespace and status checks**

Run:

```bash
git diff --check
git status --short --branch
git log --oneline -8
```

Expected:

- `git diff --check` exits `0`;
- worktree is clean except while preparing the final commit;
- latest commits include the three implementation commits from this plan.

- [ ] **Step 5: Request final code review**

Use a read-only reviewer over the full implementation range. Ask the reviewer
to check:

- the command is model-specific under `model-inference`;
- the command derives authority metadata from active runtime/provider
  descriptors;
- no raw scoped JSON command was added;
- no provider execution, connection inspection, or secret resolution occurs
  during authority grant/revoke;
- no HTTP/Web Shell mutation surface was added;
- tests are deterministic and cover revoke/idempotency/error paths.

Fix Critical and Important findings before finishing the branch.

## Manual Real OpenAI Smoke Path

Do not put this in CI. After implementation, a local operator can manually
exercise the real provider path with a user-owned secret and selected model:

```text
branespace init
branespace plugins install/enable/activate <explicit caller plugin that requires model.infer>
branespace plugins install/enable/activate ai.branespace.provider.openai
branespace connections onboard ... OpenAI api_key ...
branespace connections default-set ...
branespace model-inference authority grant \
  --caller-plugin-id <explicit caller plugin> \
  --provider-id ai.branespace.provider.openai.default \
  --model-id <selected OpenAI model>
branespace model-inference invoke \
  --caller-plugin-id <explicit caller plugin> \
  --provider-id ai.branespace.provider.openai.default \
  --model-id <selected OpenAI model> \
  --input-text "Say hello in one sentence."
```

This manual path proves the first real provider loop without creating a
first-party assistant plugin or browser-facing model UX.
