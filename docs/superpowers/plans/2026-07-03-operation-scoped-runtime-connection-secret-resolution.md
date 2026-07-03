# Operation-Scoped Runtime Connection Secret Resolution Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement ADR-078's operation-scoped provider invocation context so selected provider handlers can resolve their own usable default connection and read declared secrets by requirement name during an approved capability invocation.

**Architecture:** Keep runtime connection and secret resolution in `branespace/app/services`, because it composes activated source contracts, SQLite connection projections, runtime invocation metadata, and host vault adapters. Extend vault backends with host-only read behavior, add a narrow provider invocation context, and wire context-aware provider handlers into the existing capability invocation path without changing active provider descriptors or exposing a generic secret API. Prove the behavior with deterministic local test providers only; do not add provider SDKs, HTTP secret read routes, Web Shell UI, streaming, or durable model invocation events.

**Tech Stack:** Python, unittest, SQLite connection projections, existing plugin runtime loader, existing capability invocation substrate, existing vault adapters, ruff.

---

## File Structure

Expected new files:

```text
branespace/app/services/runtime_connection_context/__init__.py
branespace/app/services/runtime_connection_context/context.py
branespace/app/services/runtime_connection_context/dtos.py

tests/test_runtime_connection_context.py
```

Expected modified files:

```text
branespace/kernel/ports/secrets.py
branespace/bootstrap/adapters/secrets/registry.py
branespace/bootstrap/adapters/secrets/env.py
branespace/bootstrap/adapters/secrets/dotenv.py
branespace/bootstrap/adapters/secrets/macos_keychain.py

branespace/app/services/plugin_runtime/dtos.py
branespace/app/services/capability_invocations/dtos.py
branespace/app/services/capability_invocations/queries.py

tests/test_secret_vaults.py
tests/test_plugin_runtime_loading.py
tests/test_capability_invocations.py
tests/test_capability_invocation_traces.py
tests/test_local_http_capability_invocations.py
tests/test_architecture.py
```

Do not modify:

```text
plugins/
shell/web/
branespace/kernel/services/capabilities/registry.py
branespace/kernel/services/permissions/broker.py
branespace/surfaces/http/routes/
branespace/surfaces/http/schemas/
```

Do not add:

```text
context.get_secret
generic vault object passed to plugins
HTTP secret read route
Web Shell secret read behavior
provider SDK dependency
OpenAI/Anthropic/Gemini/Ollama runtime call
provider/model scoped grants
durable secret read events
durable model invocation events
```

## Task 1: Add Host-Only Read Behavior To Vault Backends

**Files:**
- Modify: `branespace/kernel/ports/secrets.py`
- Modify: `branespace/bootstrap/adapters/secrets/registry.py`
- Modify: `branespace/bootstrap/adapters/secrets/env.py`
- Modify: `branespace/bootstrap/adapters/secrets/dotenv.py`
- Modify: `branespace/bootstrap/adapters/secrets/macos_keychain.py`
- Test: `tests/test_secret_vaults.py`

- [ ] **Step 1: Write failing registry read tests**

In `tests/test_secret_vaults.py`, update `RecordingSecretVault`:

```python
class RecordingSecretVault:
    def __init__(
        self,
        *,
        has_secret: bool = False,
        read_value: str = "read-secret",
    ) -> None:
        self._has_secret = has_secret
        self._read_value = read_value
        self.calls: list[tuple[str, SecretRef, SecretValue | None]] = []

    def has_secret(self, secret_ref: SecretRef) -> bool:
        self.calls.append(("has", secret_ref, None))
        return self._has_secret

    def read_secret(self, secret_ref: SecretRef) -> SecretValue:
        self.calls.append(("read", secret_ref, None))
        return SecretValue(self._read_value)

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.calls.append(("store", secret_ref, secret_value))

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.calls.append(("update", secret_ref, secret_value))

    def delete_secret(self, secret_ref: SecretRef) -> None:
        self.calls.append(("delete", secret_ref, None))
```

Extend `NamespaceSecretVaultRegistryTests.test_registry_routes_operations_by_secret_ref_namespace`:

```python
self.assertEqual(registry.read_secret(secret_ref).reveal(), "read-secret")

self.assertEqual(
    os_vault.calls,
    [
        ("has", secret_ref, None),
        ("read", secret_ref, None),
        ("store", secret_ref, secret_value),
        ("update", secret_ref, secret_value),
        ("delete", secret_ref, None),
    ],
)
```

Extend `test_registry_rejects_unknown_namespace_with_sanitized_error` so the operation tuple includes:

```python
lambda: registry.read_secret(secret_ref),
```

- [ ] **Step 2: Write failing read-only and unavailable vault tests**

In `ReadOnlySecretVaultTests.test_read_only_vault_delegates_presence_and_rejects_mutation`, add:

```python
self.assertEqual(vault.read_secret(secret_ref).reveal(), "read-secret")
```

In `ReadOnlySecretVaultTests.test_read_only_vault_rejects_wrong_namespace_with_sanitized_error`, add `vault.read_secret(secret_ref)` to the wrong-namespace assertion:

```python
for operation in (
    lambda: vault.has_secret(secret_ref),
    lambda: vault.read_secret(secret_ref),
):
    with (
        self.subTest(operation=operation),
        self.assertRaises(SecretBackendUnavailable) as context,
    ):
        operation()

    message = str(context.exception)
    self.assertIn("os", message)
    self.assertNotIn("API_KEY", message)
```

In `UnavailableSecretVaultTests.test_unavailable_vault_sanitizes_all_operation_errors`, add:

```python
lambda: vault.read_secret(secret_ref),
```

- [ ] **Step 3: Write failing environment and dotenv read tests**

In `EnvironmentSecretVaultTests.test_environment_vault_checks_presence_without_exposing_values`, add inside the patched environment block:

```python
secret_value = vault.read_secret(
    SecretRef(namespace="env", name="BRANESPACE_PRESENT_SECRET")
)
self.assertEqual(secret_value.reveal(), "environment-secret")
self.assertNotIn("environment-secret", str(secret_value))
self.assertNotIn("environment-secret", repr(secret_value))

for missing_name in ("BRANESPACE_EMPTY_SECRET", "BRANESPACE_MISSING_SECRET"):
    with (
        self.subTest(missing_name=missing_name),
        self.assertRaises(SecretNotFound) as context,
    ):
        vault.read_secret(SecretRef(namespace="env", name=missing_name))

    message = str(context.exception)
    self.assertIn("secret ref is not configured", message)
    self.assertNotIn(missing_name, message)
    self.assertNotIn("environment-secret", message)
```

In `DotenvSecretVaultTests.test_dotenv_vault_checks_one_file_without_exposing_path_or_values`, add:

```python
self.assertEqual(
    vault.read_secret(SecretRef(namespace="dotenv", name="PLAIN")).reveal(),
    "plain-secret",
)
self.assertEqual(
    vault.read_secret(SecretRef(namespace="dotenv", name="DOUBLE_QUOTED")).reveal(),
    "double-secret",
)
self.assertEqual(
    vault.read_secret(SecretRef(namespace="dotenv", name="SINGLE_QUOTED")).reveal(),
    "single-secret",
)

for missing_name in ("EMPTY", "MISSING"):
    with (
        self.subTest(missing_name=missing_name),
        self.assertRaises(SecretNotFound) as context,
    ):
        vault.read_secret(SecretRef(namespace="dotenv", name=missing_name))

    message = str(context.exception)
    self.assertIn("secret ref is not configured", message)
    self.assertNotIn(str(dotenv_path), message)
    self.assertNotIn(missing_name, message)
    self.assertNotIn("plain-secret", message)
```

In `DotenvSecretVaultTests.test_dotenv_missing_file_error_is_sanitized`, call `read_secret` as well:

```python
for operation in (
    lambda: vault.has_secret(SecretRef(namespace="dotenv", name="API_KEY")),
    lambda: vault.read_secret(SecretRef(namespace="dotenv", name="API_KEY")),
):
    with (
        self.subTest(operation=operation),
        self.assertRaises(SecretNotFound) as context,
    ):
        operation()

    message = str(context.exception)
    self.assertIn("dotenv", message)
    self.assertNotIn(str(dotenv_path), message)
    self.assertNotIn("missing.env", message)
    self.assertNotIn("API_KEY", message)
```

- [ ] **Step 4: Write failing macOS keychain read tests**

In `MacOSKeychainSecretVaultTests.test_store_has_update_delete_with_injected_security_api`, after `has_secret`:

```python
self.assertEqual(vault.read_secret(secret_ref).reveal(), "initial-keychain-secret")
```

Update the expected call list to include:

```python
("read", vault.SERVICE_NAME, secret_ref.name, None),
```

after the first `"has"` call.

In `test_wrong_namespace_error_is_sanitized`, add:

```python
lambda: vault.read_secret(secret_ref),
```

In `test_missing_update_and_delete_raise_sanitized_not_found`, include read:

```python
lambda: vault.read_secret(secret_ref),
```

In `MacOSSecurityAPITests.test_non_darwin_operations_are_sanitized_unavailable`, include:

```python
lambda: api.read("ai.branespace.secrets", "api_key"),
```

Update `FakeSecurityAPI`:

```python
def read(self, service: str, account: str) -> str:
    self.calls.append(("read", service, account, None))
    try:
        return self.values[(service, account)]
    except KeyError:
        raise SecretNotFound("secret ref is not configured") from None
```

- [ ] **Step 5: Run tests to verify they fail**

Run:

```bash
.venv/bin/python -m unittest tests.test_secret_vaults -v
```

Expected: failures for missing `read_secret` and `MacOSSecurityAPI.read`.

- [ ] **Step 6: Implement readable vault contracts**

In `branespace/kernel/ports/secrets.py`, update `SecretVault`:

```python
class SecretVault(Protocol):
    def has_secret(self, secret_ref: SecretRef) -> bool: ...

    def read_secret(self, secret_ref: SecretRef) -> SecretValue: ...

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None: ...

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None: ...

    def delete_secret(self, secret_ref: SecretRef) -> None: ...
```

In `branespace/bootstrap/adapters/secrets/registry.py`, add dispatch:

```python
def read_secret(self, secret_ref: SecretRef) -> SecretValue:
    return self._vault_for(secret_ref).read_secret(secret_ref)
```

Add `read_secret` to `ReadOnlySecretVault`:

```python
def read_secret(self, secret_ref: SecretRef) -> SecretValue:
    self._require_namespace(secret_ref)
    return self._vault.read_secret(secret_ref)
```

Add `read_secret` to `UnavailableSecretVault`:

```python
def read_secret(self, secret_ref: SecretRef) -> SecretValue:
    self._raise_unavailable()
```

In `branespace/bootstrap/adapters/secrets/env.py`, add:

```python
def read_secret(self, secret_ref: SecretRef) -> SecretValue:
    self._require_namespace(secret_ref)
    value = os.environ.get(secret_ref.name)
    if not value:
        raise SecretNotFound("secret ref is not configured")
    return SecretValue(value)
```

Import `SecretNotFound`.

In `branespace/bootstrap/adapters/secrets/dotenv.py`, add:

```python
def read_secret(self, secret_ref: SecretRef) -> SecretValue:
    self._require_namespace(secret_ref)
    value = self._load_values().get(secret_ref.name)
    if not value:
        raise SecretNotFound("secret ref is not configured")
    return SecretValue(value)
```

In `branespace/bootstrap/adapters/secrets/macos_keychain.py`, add to `MacOSKeychainSecretVault`:

```python
def read_secret(self, secret_ref: SecretRef) -> SecretValue:
    self._require_namespace(secret_ref)
    return SecretValue(self._api.read(self.SERVICE_NAME, secret_ref.name))
```

Add constants:

```python
ERR_SEC_SUCCESS = 0
ERR_SEC_DUPLICATE_ITEM = -25299
ERR_SEC_ITEM_NOT_FOUND = -25300
```

Keep existing constants if already present. In `MacOSSecurityAPI._configure_security_api`, add:

```python
security.SecKeychainItemFreeContent.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
security.SecKeychainItemFreeContent.restype = ctypes.c_int32
```

Add `MacOSSecurityAPI.read`:

```python
def read(self, service: str, account: str) -> str:
    security = self._require_security()
    service_bytes = service.encode("utf-8")
    account_bytes = account.encode("utf-8")
    password_length = ctypes.c_uint32()
    password_data = ctypes.c_void_p()

    status = security.SecKeychainFindGenericPassword(
        None,
        len(service_bytes),
        service_bytes,
        len(account_bytes),
        account_bytes,
        ctypes.byref(password_length),
        ctypes.byref(password_data),
        None,
    )
    self._raise_for_status(status)
    if not password_data.value:
        raise SecretBackendUnavailable("secret backend is unavailable: os")
    try:
        return ctypes.string_at(password_data, password_length.value).decode("utf-8")
    finally:
        security.SecKeychainItemFreeContent(None, password_data)
```

- [ ] **Step 7: Run focused secret vault tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_secret_vaults -v
```

Expected: OK.

- [ ] **Step 8: Commit**

```bash
git add branespace/kernel/ports/secrets.py \
  branespace/bootstrap/adapters/secrets/registry.py \
  branespace/bootstrap/adapters/secrets/env.py \
  branespace/bootstrap/adapters/secrets/dotenv.py \
  branespace/bootstrap/adapters/secrets/macos_keychain.py \
  tests/test_secret_vaults.py
git commit -m "Add host-only secret vault reads"
```

## Task 2: Add Runtime Connection Context Service

**Files:**
- Create: `branespace/app/services/runtime_connection_context/__init__.py`
- Create: `branespace/app/services/runtime_connection_context/dtos.py`
- Create: `branespace/app/services/runtime_connection_context/context.py`
- Test: `tests/test_runtime_connection_context.py`

- [ ] **Step 1: Write failing successful resolution test**

Create `tests/test_runtime_connection_context.py`:

```python
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.connections import (
    create_connection,
    set_global_default_connection,
)
from branespace.app.services.runtime_connection_context import (
    ProviderInvocationContext,
    RuntimeConnectionResolutionError,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.secrets import SecretRef, SecretValue
from branespace.kernel.ports.secrets import SecretNotFound
from tests.test_connection_commands import (
    OPENAI_CONNECTION_TYPE_ID,
    OPENAI_PLUGIN_ID,
    PLUGIN_SOURCE_ROOTS,
    activate_openai_plugin,
    initialized_home,
)


class RuntimeConnectionContextTests(unittest.TestCase):
    def test_provider_context_resolves_own_default_connection_and_secret(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            created = create_connection(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="OpenAI default",
                settings={},
                secret_refs={"api_key": "env:OPENAI_API_KEY"},
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            set_global_default_connection(
                home=app_home,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                connection_id=created.connection_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            vault = RecordingReadableVault({"env:OPENAI_API_KEY": "runtime-secret"})
            context = ProviderInvocationContext(
                app_home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                selected_provider_plugin_id=OPENAI_PLUGIN_ID,
                vault=vault,
            )

            connection = context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)
            secret = connection.require_secret("api_key")

        self.assertEqual(connection.connection_id, created.connection_id)
        self.assertEqual(connection.connection_type_id, OPENAI_CONNECTION_TYPE_ID)
        self.assertEqual(connection.declaring_plugin_id, OPENAI_PLUGIN_ID)
        self.assertEqual(secret.reveal(), "runtime-secret")
        self.assertEqual(vault.read_refs, ["env:OPENAI_API_KEY"])
        self.assertNotIn("runtime-secret", str(secret))
        self.assertNotIn("runtime-secret", repr(secret))
```

Add the recording vault at the bottom:

```python
class RecordingReadableVault:
    def __init__(self, values: dict[str, str]) -> None:
        self._values = dict(values)
        self.read_refs: list[str] = []

    def has_secret(self, secret_ref: SecretRef) -> bool:
        return str(secret_ref) in self._values

    def read_secret(self, secret_ref: SecretRef) -> SecretValue:
        self.read_refs.append(str(secret_ref))
        try:
            return SecretValue(self._values[str(secret_ref)])
        except KeyError:
            raise SecretNotFound("secret ref is not configured") from None

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        raise AssertionError("runtime context must not write secrets")

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        raise AssertionError("runtime context must not update secrets")

    def delete_secret(self, secret_ref: SecretRef) -> None:
        raise AssertionError("runtime context must not delete secrets")
```

- [ ] **Step 2: Write failing ownership and unavailable tests**

Add to `RuntimeConnectionContextTests`:

```python
def test_provider_context_rejects_connection_type_declared_by_other_plugin(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(tmpdir)
        activate_openai_plugin(app_home)
        context = ProviderInvocationContext(
            app_home=app_home,
            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            selected_provider_plugin_id="ai.branespace.other.provider",
            vault=RecordingReadableVault({}),
        )

        with self.assertRaises(RuntimeConnectionResolutionError) as error:
            context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)

    message = str(error.exception)
    self.assertIn("connection type not owned by selected provider plugin", message)
    self.assertNotIn("runtime-secret", message)


def test_provider_context_rejects_missing_default(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(tmpdir)
        activate_openai_plugin(app_home)
        context = ProviderInvocationContext(
            app_home=app_home,
            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            selected_provider_plugin_id=OPENAI_PLUGIN_ID,
            vault=RecordingReadableVault({}),
        )

        with self.assertRaises(RuntimeConnectionResolutionError) as error:
            context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)

    self.assertIn("default connection missing", str(error.exception))
```

- [ ] **Step 3: Write failing disabled/deleted/secret-missing tests**

Import:

```python
from branespace.app.services.connections import delete_connection, disable_connection
```

Add:

```python
def test_provider_context_rejects_disabled_default_connection(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(tmpdir)
        activate_openai_plugin(app_home)
        created = create_openai_default_connection(app_home)
        disable_connection(
            home=app_home,
            connection_id=created.connection_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        context = openai_context(app_home, RecordingReadableVault({"env:OPENAI_API_KEY": "x"}))

        with self.assertRaises(RuntimeConnectionResolutionError) as error:
            context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)

    self.assertIn("default connection unavailable", str(error.exception))


def test_provider_context_rejects_deleted_default_connection(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(tmpdir)
        activate_openai_plugin(app_home)
        created = create_openai_default_connection(app_home)
        delete_connection(
            home=app_home,
            connection_id=created.connection_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        context = openai_context(app_home, RecordingReadableVault({"env:OPENAI_API_KEY": "x"}))

        with self.assertRaises(RuntimeConnectionResolutionError) as error:
            context.require_default_connection(OPENAI_CONNECTION_TYPE_ID)

    self.assertIn("default connection unavailable", str(error.exception))


def test_runtime_connection_rejects_missing_secret_requirement(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(tmpdir)
        activate_openai_plugin(app_home)
        create_openai_default_connection(app_home)
        connection = openai_context(app_home, RecordingReadableVault({})).require_default_connection(
            OPENAI_CONNECTION_TYPE_ID
        )

        with self.assertRaises(RuntimeConnectionResolutionError) as error:
            connection.require_secret("missing")

    self.assertIn("secret requirement missing", str(error.exception))


def test_runtime_connection_rejects_missing_secret_value_without_leaking_ref(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(tmpdir)
        activate_openai_plugin(app_home)
        create_openai_default_connection(app_home)
        connection = openai_context(app_home, RecordingReadableVault({})).require_default_connection(
            OPENAI_CONNECTION_TYPE_ID
        )

        with self.assertRaises(RuntimeConnectionResolutionError) as error:
            connection.require_secret("api_key")

    message = str(error.exception)
    self.assertIn("secret value not found", message)
    self.assertNotIn("OPENAI_API_KEY", message)
```

Add helpers:

```python
def create_openai_default_connection(app_home: Path):
    created = create_connection(
        home=app_home,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
        display_name="OpenAI default",
        settings={},
        secret_refs={"api_key": "env:OPENAI_API_KEY"},
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    set_global_default_connection(
        home=app_home,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
        connection_id=created.connection_id,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    return created


def openai_context(app_home: Path, vault: RecordingReadableVault) -> ProviderInvocationContext:
    return ProviderInvocationContext(
        app_home=app_home,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        selected_provider_plugin_id=OPENAI_PLUGIN_ID,
        vault=vault,
    )
```

- [ ] **Step 4: Run tests to verify they fail**

Run:

```bash
.venv/bin/python -m unittest tests.test_runtime_connection_context -v
```

Expected: import failure for missing `branespace.app.services.runtime_connection_context`.

- [ ] **Step 5: Implement runtime connection context DTOs**

Create `branespace/app/services/runtime_connection_context/dtos.py`:

```python
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from branespace.kernel.domain.secrets import SecretRef, SecretValue
from branespace.kernel.ports.secrets import SecretNotFound, SecretVault, SecretVaultError


class RuntimeConnectionResolutionError(RuntimeError):
    """Raised when an invocation-scoped runtime connection cannot be used."""


@dataclass(frozen=True)
class RuntimeConnection:
    connection_id: str
    connection_type_id: str
    declaring_plugin_id: str
    settings: Mapping[str, Any]
    secret_refs: Mapping[str, str]
    vault: SecretVault

    def __post_init__(self) -> None:
        object.__setattr__(self, "settings", MappingProxyType(dict(self.settings)))
        object.__setattr__(self, "secret_refs", MappingProxyType(dict(self.secret_refs)))

    def require_secret(self, requirement_name: str) -> SecretValue:
        try:
            raw_ref = self.secret_refs[requirement_name]
        except KeyError as exc:
            raise RuntimeConnectionResolutionError("secret requirement missing") from exc
        try:
            return self.vault.read_secret(SecretRef.parse(raw_ref))
        except SecretNotFound as exc:
            raise RuntimeConnectionResolutionError("secret value not found") from exc
        except SecretVaultError as exc:
            raise RuntimeConnectionResolutionError("secret backend unavailable") from exc
```

- [ ] **Step 6: Implement provider invocation context**

Create `branespace/app/services/runtime_connection_context/context.py`:

```python
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.connections import resolve_global_default_connection
from branespace.app.services.connections.contract_resolution import (
    ConnectionContractResolutionError,
    resolve_activated_connection_type,
)
from branespace.kernel.ports.secrets import SecretVault

from .dtos import RuntimeConnection, RuntimeConnectionResolutionError


class ProviderInvocationContext:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[Path],
        selected_provider_plugin_id: str,
        vault: SecretVault,
    ) -> None:
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._selected_provider_plugin_id = selected_provider_plugin_id
        self._vault = vault

    def require_default_connection(self, connection_type_id: str) -> RuntimeConnection:
        try:
            resolved_type = resolve_activated_connection_type(
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                connection_type_id=connection_type_id,
            )
        except ConnectionContractResolutionError as exc:
            raise RuntimeConnectionResolutionError("connection unavailable") from exc

        if resolved_type.plugin_id != self._selected_provider_plugin_id:
            raise RuntimeConnectionResolutionError(
                "connection type not owned by selected provider plugin"
            )

        default = resolve_global_default_connection(
            home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            connection_type_id=connection_type_id,
        )
        if not default.available or default.connection is None:
            if default.default_connection_id is None:
                raise RuntimeConnectionResolutionError("default connection missing")
            raise RuntimeConnectionResolutionError("default connection unavailable")

        connection = default.connection
        return RuntimeConnection(
            connection_id=connection.connection_id,
            connection_type_id=connection.connection_type_id,
            declaring_plugin_id=connection.declaring_plugin_id,
            settings=connection.settings,
            secret_refs=connection.secret_refs,
            vault=self._vault,
        )
```

Create `branespace/app/services/runtime_connection_context/__init__.py`:

```python
from branespace.app.services.runtime_connection_context.context import ProviderInvocationContext
from branespace.app.services.runtime_connection_context.dtos import (
    RuntimeConnection,
    RuntimeConnectionResolutionError,
)

__all__ = [
    "ProviderInvocationContext",
    "RuntimeConnection",
    "RuntimeConnectionResolutionError",
]
```

- [ ] **Step 7: Run runtime connection context tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_runtime_connection_context -v
```

Expected: OK.

- [ ] **Step 8: Commit**

```bash
git add branespace/app/services/runtime_connection_context tests/test_runtime_connection_context.py
git commit -m "Add runtime connection context"
```

## Task 3: Validate Context-Aware Provider Handler Shape

**Files:**
- Modify: `branespace/app/services/plugin_runtime/dtos.py`
- Test: `tests/test_plugin_runtime_loading.py`

- [ ] **Step 1: Write failing handler mode tests**

In `tests/test_plugin_runtime_loading.py`, add to the registration context tests:

```python
def test_registration_context_marks_two_argument_provider_handler_context_aware(self) -> None:
    from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

    def handle(request, context):
        raise AssertionError("provider handler must not be invoked")

    context = RuntimeRegistrationContext(plugin_id="ai.branespace.models.openai")

    context.provide_capability(
        provider_id="openai.gpt_4o.chat",
        capability_name="model.chat.infer",
        risk_class="medium",
        handler=handle,
    )

    self.assertEqual(len(context.provider_handlers), 1)
    self.assertTrue(context.provider_handlers[0].accepts_context)


def test_registration_context_marks_one_argument_provider_handler_legacy(self) -> None:
    from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

    def handle(request):
        raise AssertionError("provider handler must not be invoked")

    context = RuntimeRegistrationContext(plugin_id="ai.branespace.models.openai")

    context.provide_capability(
        provider_id="openai.gpt_4o.chat",
        capability_name="model.chat.infer",
        risk_class="medium",
        handler=handle,
    )

    self.assertFalse(context.provider_handlers[0].accepts_context)
```

Add invalid-shape tests:

```python
def test_registration_context_rejects_provider_handler_with_no_request_argument(self) -> None:
    from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

    def handle():
        return {}

    context = RuntimeRegistrationContext(plugin_id="ai.branespace.models.openai")

    with self.assertRaises(TypeError):
        context.provide_capability(
            provider_id="openai.gpt_4o.chat",
            capability_name="model.chat.infer",
            risk_class="medium",
            handler=handle,
        )

    self.assertEqual(context.provider_handlers, ())


def test_registration_context_rejects_provider_handler_with_too_many_required_arguments(
    self,
) -> None:
    from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

    def handle(request, context, extra):
        return {}

    context = RuntimeRegistrationContext(plugin_id="ai.branespace.models.openai")

    with self.assertRaises(TypeError):
        context.provide_capability(
            provider_id="openai.gpt_4o.chat",
            capability_name="model.chat.infer",
            risk_class="medium",
            handler=handle,
        )

    self.assertEqual(context.provider_handlers, ())
```

- [ ] **Step 2: Run tests to verify they fail**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_runtime_loading -v
```

Expected: failures for missing `accepts_context`.

- [ ] **Step 3: Add handler shape validation**

In `branespace/app/services/plugin_runtime/dtos.py`, import `inspect`:

```python
import inspect
```

Update `ProviderHandlerReference`:

```python
@dataclass(frozen=True)
class ProviderHandlerReference:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    handler: ProviderHandler
    accepts_context: bool = False

    def __post_init__(self) -> None:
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
        if not callable(self.handler):
            raise TypeError("provider handler must be callable.")
        object.__setattr__(
            self,
            "accepts_context",
            provider_handler_accepts_context(self.handler),
        )
```

Add below `validate_app_lifecycle_signal`:

```python
def provider_handler_accepts_context(handler: ProviderHandler) -> bool:
    try:
        signature = inspect.signature(handler)
    except (TypeError, ValueError) as exc:
        raise TypeError("provider handler signature must be inspectable.") from exc

    positional = [
        parameter
        for parameter in signature.parameters.values()
        if parameter.kind
        in {
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        }
    ]
    required_positional = [
        parameter
        for parameter in positional
        if parameter.default is inspect.Parameter.empty
    ]
    has_varargs = any(
        parameter.kind is inspect.Parameter.VAR_POSITIONAL
        for parameter in signature.parameters.values()
    )

    if has_varargs:
        return False
    if len(required_positional) == 1 and len(positional) >= 1:
        return False
    if len(required_positional) == 2 and len(positional) >= 2:
        return True
    raise TypeError("provider handler must accept request or request and context.")
```

This preserves existing `*args, **kwargs` fixture compatibility by treating varargs handlers as legacy one-argument handlers.

- [ ] **Step 4: Run plugin runtime loading tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_runtime_loading -v
```

Expected: OK.

- [ ] **Step 5: Commit**

```bash
git add branespace/app/services/plugin_runtime/dtos.py \
  tests/test_plugin_runtime_loading.py
git commit -m "Validate provider handler context mode"
```

## Task 4: Wire Provider Invocation Context Into Capability Invocation

**Files:**
- Modify: `branespace/app/services/capability_invocations/dtos.py`
- Modify: `branespace/app/services/capability_invocations/queries.py`
- Test: `tests/test_capability_invocations.py`

- [ ] **Step 1: Write failing context-aware invocation test**

In `tests/test_capability_invocations.py`, add constants:

```python
import json

CONTEXT_PROVIDER_PLUGIN_ID = "ai.branespace.provider.openai"
CONTEXT_CALLER_PLUGIN_ID = "ai.branespace.fixture.context_caller"
CONTEXT_CAPABILITY_NAME = "fixture.context.invoke"
CONTEXT_PROVIDER_ID = "ai.branespace.provider.openai.context_fixture"
OPENAI_CONNECTION_TYPE_ID = "ai.branespace.provider.openai.connection.account"
```

Add this import near the other domain imports:

```python
from branespace.kernel.domain.secrets import SecretValue
```

Add test:

```python
def test_context_aware_provider_receives_runtime_connection_context(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        app_home = initialized_home(root)
        plugin_source_root = root / "plugins"
        write_context_aware_provider_fixture(plugin_source_root)
        write_context_aware_caller_fixture(plugin_source_root)
        install_enable_activate_plugin(app_home, CONTEXT_PROVIDER_PLUGIN_ID, plugin_source_root)
        install_enable_activate_plugin(app_home, CONTEXT_CALLER_PLUGIN_ID, plugin_source_root)
        create_context_default_connection(app_home, plugin_source_root)
        vault = InvocationRecordingVault({"env:OPENAI_API_KEY": "runtime-secret"})

        result = invoke_capability_provider(
            home=app_home,
            caller_plugin_id=CONTEXT_CALLER_PLUGIN_ID,
            capability_name=CONTEXT_CAPABILITY_NAME,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            payload={},
            plugin_source_roots=(plugin_source_root,),
            vault=vault,
        )

    self.assertEqual(result.invocation_state, "succeeded")
    self.assertEqual(result.response_envelope.data["connection_type_id"], OPENAI_CONNECTION_TYPE_ID)
    self.assertEqual(result.response_envelope.data["secret"], "runtime-secret")
    self.assertEqual(vault.read_refs, ["env:OPENAI_API_KEY"])
```

Add helper fixture:

```python
def write_context_aware_provider_fixture(source_root: Path) -> Path:
    plugin_dir = source_root / "openai_context_provider"
    module_name = "openai_context_provider"
    manifest = {
        "id": CONTEXT_PROVIDER_PLUGIN_ID,
        "name": "OpenAI Context Provider",
        "version": "0.1.0",
        "type": "provider",
        "entrypoints": {"python": f"{module_name}:register"},
        "capabilities": {
            "provides": [{"name": CONTEXT_CAPABILITY_NAME, "risk_class": "low"}],
            "requires": [],
        },
        "connection_types": [
            {
                "id": OPENAI_CONNECTION_TYPE_ID,
                "display_name": "OpenAI Account",
                "settings_schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {},
                    "required": [],
                },
                "secret_requirements": {
                    "api_key": {
                        "kind": "api_key",
                        "required": True,
                        "display_name": "API key",
                    }
                },
            }
        ],
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }
    plugin_dir.mkdir(parents=True, exist_ok=True)
    (plugin_dir / "plugin.json").write_text(
        json.dumps(manifest, indent=2) + "\n",
        encoding="utf-8",
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                f"CONNECTION_TYPE_ID = {OPENAI_CONNECTION_TYPE_ID!r}",
                "",
                "",
                "def handle(request, context):",
                "    connection = context.require_default_connection(CONNECTION_TYPE_ID)",
                "    secret = connection.require_secret('api_key')",
                "    return {",
                "        'connection_id': connection.connection_id,",
                "        'connection_type_id': connection.connection_type_id,",
                "        'secret': secret.reveal(),",
                "    }",
                "",
                "",
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={CONTEXT_PROVIDER_ID!r},",
                f"        capability_name={CONTEXT_CAPABILITY_NAME!r},",
                "        risk_class='low',",
                "        handler=handle,",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"
```

Add caller and connection helpers:

```python
def write_context_aware_caller_fixture(source_root: Path) -> Path:
    return write_caller_fixture_for_capability(
        source_root,
        plugin_dir_name="context_caller",
        plugin_id=CONTEXT_CALLER_PLUGIN_ID,
        capability_name=CONTEXT_CAPABILITY_NAME,
    )


def create_context_default_connection(app_home: Path, plugin_source_root: Path) -> None:
    from branespace.app.services.connections import create_connection, set_global_default_connection

    created = create_connection(
        home=app_home,
        plugin_source_roots=(plugin_source_root,),
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
        display_name="OpenAI runtime default",
        settings={},
        secret_refs={"api_key": "env:OPENAI_API_KEY"},
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    set_global_default_connection(
        home=app_home,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
        connection_id=created.connection_id,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


class InvocationRecordingVault:
    def __init__(self, values: dict[str, str]) -> None:
        self._values = dict(values)
        self.read_refs: list[str] = []

    def has_secret(self, secret_ref):
        return str(secret_ref) in self._values

    def read_secret(self, secret_ref):
        self.read_refs.append(str(secret_ref))
        return SecretValue(self._values[str(secret_ref)])

    def store_secret(self, secret_ref, secret_value):
        raise AssertionError("invocation must not store secrets")

    def update_secret(self, secret_ref, secret_value):
        raise AssertionError("invocation must not update secrets")

    def delete_secret(self, secret_ref):
        raise AssertionError("invocation must not delete secrets")
```

Import `SecretValue`.

- [ ] **Step 2: Run test to verify it fails**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_invocations.CapabilityProviderInvocationTests.test_context_aware_provider_receives_runtime_connection_context -v
```

Expected: failure because `invoke_capability_provider` does not accept `vault` or does not pass context.

- [ ] **Step 3: Thread vault through prepared invocation DTO**

In `branespace/app/services/capability_invocations/dtos.py`, import `SecretVault`:

```python
from branespace.kernel.ports.secrets import SecretVault
```

Update `PreparedCapabilityProviderInvocation`:

```python
@dataclass(frozen=True)
class PreparedCapabilityProviderInvocation:
    preparation: Any
    request_envelope: Any | None
    response_envelope: None
    plugin_source_roots: tuple[Path, ...]
    vault: SecretVault | None = None
```

- [ ] **Step 4: Create context only for ready selected invocation**

In `branespace/app/services/capability_invocations/queries.py`, import:

```python
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.app.services.runtime_connection_context import ProviderInvocationContext
from branespace.kernel.ports.secrets import SecretVault
```

Update public functions:

```python
def invoke_capability_provider(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    command_origin: str,
    payload: Any,
    provider_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
    vault: SecretVault | None = None,
) -> CapabilityProviderInvocationResult:
    prepared = prepare_capability_provider_invocation(
        home=home,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        command_origin=command_origin,
        payload=payload,
        provider_id=provider_id,
        plugin_source_roots=plugin_source_roots,
        vault=vault,
    )
    return invoke_prepared_capability_provider(prepared)
```

Update `prepare_capability_provider_invocation` signature and return:

```python
def prepare_capability_provider_invocation(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    command_origin: str,
    payload: Any,
    provider_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
    vault: SecretVault | None = None,
) -> PreparedCapabilityProviderInvocation:
    ...
    return PreparedCapabilityProviderInvocation(
        preparation=preparation,
        request_envelope=preparation.request_envelope,
        response_envelope=None,
        plugin_source_roots=source_roots,
        vault=vault,
    )
```

In `invoke_provider_handler`, create context only for handlers that need it:

```python
def invoke_provider_handler(
    *,
    preparation: Any,
    request_envelope: CapabilityInvocationRequestEnvelope,
    handler_ref: ProviderHandlerReference,
    plugin_source_roots: tuple[Path, ...],
    vault: SecretVault | None,
) -> CapabilityProviderInvocationResult:
    try:
        if handler_ref.accepts_context:
            context = ProviderInvocationContext(
                app_home=preparation.app_home,
                plugin_source_roots=plugin_source_roots,
                selected_provider_plugin_id=request_envelope.selected_provider_plugin_id,
                vault=vault if vault is not None else default_secret_vault_registry(),
            )
            provider_return = handler_ref.handler(request_envelope, context)
        else:
            provider_return = handler_ref.handler(request_envelope)
    except Exception as exc:
        ...
```

Update the call site in `invoke_prepared_capability_provider`:

```python
return invoke_provider_handler(
    preparation=preparation,
    request_envelope=request_envelope,
    handler_ref=handler_ref,
    plugin_source_roots=prepared.plugin_source_roots,
    vault=prepared.vault,
)
```

- [ ] **Step 5: Run capability invocation tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_invocations -v
```

Expected: OK.

- [ ] **Step 6: Run local HTTP capability invocation tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_local_http_capability_invocations -v
```

Expected: OK. These tests prove the existing local HTTP invocation path still works with the new prepared invocation DTO.

- [ ] **Step 7: Commit**

```bash
git add branespace/app/services/capability_invocations/dtos.py \
  branespace/app/services/capability_invocations/queries.py \
  tests/test_capability_invocations.py
git commit -m "Pass operation context to provider handlers"
```

## Task 5: Prove Failure Redaction And Trace Safety

**Files:**
- Modify: `tests/test_capability_invocations.py`
- Modify: `tests/test_capability_invocation_traces.py`

- [ ] **Step 1: Add context failure redaction test**

In `tests/test_capability_invocations.py`, add:

```python
def test_context_connection_failure_maps_to_provider_failed_without_secret_ref_leakage(
    self,
) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        app_home = initialized_home(root)
        plugin_source_root = root / "plugins"
        write_context_aware_provider_fixture(plugin_source_root)
        write_context_aware_caller_fixture(plugin_source_root)
        install_enable_activate_plugin(app_home, CONTEXT_PROVIDER_PLUGIN_ID, plugin_source_root)
        install_enable_activate_plugin(app_home, CONTEXT_CALLER_PLUGIN_ID, plugin_source_root)
        create_context_default_connection(app_home, plugin_source_root)

        result = invoke_capability_provider(
            home=app_home,
            caller_plugin_id=CONTEXT_CALLER_PLUGIN_ID,
            capability_name=CONTEXT_CAPABILITY_NAME,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            payload={},
            plugin_source_roots=(plugin_source_root,),
            vault=InvocationRecordingVault({}),
        )

    self.assertEqual(result.invocation_state, "provider_failed")
    self.assertEqual(result.provider_error_reason, "provider handler raised an exception.")
    self.assertNotIn("OPENAI_API_KEY", result.invocation_reason)
    self.assertNotIn("OPENAI_API_KEY", result.provider_error_reason or "")
```

- [ ] **Step 2: Add trace safety test**

In `tests/test_capability_invocation_traces.py`, add a test near the provider-failure trace tests:

```python
def test_context_secret_resolution_failure_trace_is_secret_free(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        app_home = initialized_home(root)
        plugin_source_root = root / "plugins"
        write_context_aware_provider_fixture(plugin_source_root)
        write_context_aware_caller_fixture(plugin_source_root)
        install_enable_activate_plugin(app_home, CONTEXT_PROVIDER_PLUGIN_ID, plugin_source_root)
        install_enable_activate_plugin(app_home, CONTEXT_CALLER_PLUGIN_ID, plugin_source_root)
        create_context_default_connection(app_home, plugin_source_root)

        result = invoke_capability_provider_with_trace(
            home=app_home,
            caller_plugin_id=CONTEXT_CALLER_PLUGIN_ID,
            capability_name=CONTEXT_CAPABILITY_NAME,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            payload={},
            plugin_source_roots=(plugin_source_root,),
            vault=InvocationRecordingVault({}),
        )

    self.assertEqual(result.invocation_state, "provider_failed")
    self.assertEqual(result.trace_state, "recorded")
    self.assertNotIn("OPENAI_API_KEY", result.trace_reason or "")
    self.assertNotIn("runtime-secret", result.trace_reason or "")
```

Import the helpers from `tests.test_capability_invocations` rather than duplicating fixture writers.

- [ ] **Step 3: Update traced invocation signature**

Modify `branespace/app/services/capability_invocation_traces/commands.py` so `invoke_capability_provider_with_trace` accepts:

```python
vault: SecretVault | None = None,
```

and passes it to `invoke_capability_provider`.

Import:

```python
from branespace.kernel.ports.secrets import SecretVault
```

- [ ] **Step 4: Run focused tests**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_capability_invocations \
  tests.test_capability_invocation_traces \
  -v
```

Expected: OK.

- [ ] **Step 5: Commit**

```bash
git add branespace/app/services/capability_invocation_traces/commands.py \
  tests/test_capability_invocations.py \
  tests/test_capability_invocation_traces.py
git commit -m "Keep runtime secret failures trace safe"
```

## Task 6: Add Architecture Guards For ADR-078

**Files:**
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Update stale ADR-077 runtime secret guard**

Rename `LocalHttpConnectionOnboardingArchitectureTests.test_no_runtime_secret_reads_or_provider_sdks_were_added` to:

```python
def test_no_provider_sdks_or_generic_secret_read_api_were_added(self) -> None:
```

Keep the provider SDK forbidden-prefix check. Keep the `context.get_secret` check across Python source files. Do not forbid `require_secret`, because ADR-078 accepts `RuntimeConnection.require_secret`.

- [ ] **Step 2: Add exact ADR-078 accepted status guard**

Add a new test class near the local HTTP onboarding architecture tests:

```python
class RuntimeConnectionSecretResolutionArchitectureTests(unittest.TestCase):
    def test_adr_078_is_accepted_before_runtime_context_exists(self) -> None:
        adr_path = (
            PROJECT_ROOT
            / "docs"
            / "adr"
            / "ADR-078-operation-scoped-runtime-connection-secret-resolution-boundary.md"
        )

        self.assertIn("## Status\n\nAccepted", adr_path.read_text(encoding="utf-8"))
```

- [ ] **Step 3: Add HTTP secret read route guard**

In the same class, add:

```python
def test_http_routes_do_not_expose_secret_read_routes(self) -> None:
    forbidden_route_paths = (
        "/api/v1/secrets/read",
        "/api/v1/connection-secret-read",
    )
    all_route_paths = frozenset(
        route_path
        for path in sorted((PACKAGE_ROOT / "surfaces" / "http" / "routes").glob("*.py"))
        for route_path, _method in registered_http_route_path_methods(path)
    )
    offenders = sorted(
        route_path
        for route_path in all_route_paths
        for forbidden_route_path in forbidden_route_paths
        if route_path == forbidden_route_path
        or route_path.startswith(f"{forbidden_route_path}/")
        or (route_path.startswith("/api/v1/connections/") and "secrets/read" in route_path)
    )

    self.assertEqual(offenders, [])
```

- [ ] **Step 4: Add runtime context placement guard**

Add:

```python
def test_runtime_connection_context_stays_out_of_kernel_and_http_surfaces(self) -> None:
    forbidden_prefixes = (
        "branespace.surfaces",
        "branespace.app.server",
        "plugins",
        "branespace.plugins",
    )
    context_root = PACKAGE_ROOT / "app" / "services" / "runtime_connection_context"
    offenders = []

    for path in sorted(context_root.glob("*.py")):
        for reference in import_references_with_package_context(path, PACKAGE_ROOT):
            if imports_forbidden_prefix(reference.module_name, forbidden_prefixes):
                offenders.append(
                    f"{display_path(path)} imports {reference.module_name} on line {reference.lineno}"
                )
            if imports_forbidden_prefix(reference.module_name, ("branespace.data_layer",)):
                offenders.append(
                    f"{display_path(path)} imports {reference.module_name} on line {reference.lineno}"
                )

    self.assertEqual(offenders, [])
```

- [ ] **Step 5: Run architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture -v
```

Expected: OK.

- [ ] **Step 6: Commit**

```bash
git add tests/test_architecture.py
git commit -m "Guard runtime connection secret boundary"
```

## Task 7: Focused Verification Sweep

**Files:**
- No source edits expected.

- [ ] **Step 1: Run focused ADR-078 suite**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_secret_vaults \
  tests.test_runtime_connection_context \
  tests.test_plugin_runtime_loading \
  tests.test_capability_invocations \
  tests.test_capability_invocation_traces \
  tests.test_local_http_capability_invocations \
  tests.test_architecture \
  -v
```

Expected: OK.

- [ ] **Step 2: Run model inference and connection regression suite**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_model_inference_invocation \
  tests.test_connection_commands \
  tests.test_connection_onboarding \
  tests.test_secret_commands \
  tests.test_http_connections \
  tests.test_http_secrets \
  -v
```

Expected: OK.

- [ ] **Step 3: Run formatting and lint checks**

Run:

```bash
.venv/bin/python -m ruff format --check branespace tests
.venv/bin/python -m ruff check branespace tests
```

Expected: both commands pass.

- [ ] **Step 4: Run full unittest suite**

Run:

```bash
.venv/bin/python -m unittest discover -s tests
```

Expected: OK.

- [ ] **Step 5: Run final diff check**

Run:

```bash
git diff --check HEAD~1..HEAD
```

Expected: no output.

- [ ] **Step 6: Commit verification note only if source changed**

If verification required source changes, commit them:

```bash
git add -A
git commit -m "Verify runtime connection secret context"
```

If no source changed, do not create an empty commit.

## Execution Notes

- Use Subagent-Driven execution by default. Each task is independent enough for a fresh worker, but the reviewer must check cross-task consistency before moving on.
- Do not broaden the first runtime resolver beyond global default per connection type.
- Do not pass `SecretVault` or a generic vault registry into provider handlers.
- Do not add a public `get_secret` method to the provider context.
- Do not persist secret read attempts.
- Do not include raw secret refs or values in trace or public output fields.
- Do not add provider SDK dependencies, even optional ones.
