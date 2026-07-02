# First Vault Backends And Combined Onboarding Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement ADR-076's first vault backend boundary, metadata-only secret lifecycle events, standalone trusted local secret commands, and combined trusted local connection onboarding.

**Architecture:** Keep secret values outside durable state. The kernel owns `SecretRef`, secret lifecycle payload contracts, abstract vault ports, and transaction-aware lifecycle helpers. Bootstrap/app adapters own concrete `os`, `env`, and `dotenv` backend behavior. App services compose trusted local command policy, activated connection type resolution, vault writes, metadata-only secret events, and connection lifecycle operations. CLI is only the first trusted local surface; HTTP, Web Shell, provider runtime secret reads, and provider SDK calls remain out of scope.

**Tech Stack:** Python 3.14, SQLite event ledger, unittest, ruff, macOS Security.framework via `ctypes` for the first concrete `os:` adapter, stdlib `os.environ` for `env:`, and a small stdlib dotenv parser for the host-configured `dotenv:` backend.

---

## Scope Guard

Implement only ADR-076:

- metadata-only secret lifecycle events;
- vault write/update/delete/has contracts;
- writable `os:` backend with no plaintext fallback;
- read-only `env:` and host-configured `dotenv:` readiness checks;
- standalone trusted local secret store/update/delete commands;
- combined trusted local connection create/onboarding;
- owned generated secret deletion during trusted local connection delete;
- CLI commands that read secret values from stdin, not argv.

Do not implement:

- runtime `context.get_secret`;
- provider plugin access to secret values;
- provider SDK calls;
- HTTP mutation;
- Web Shell onboarding UI;
- secret read audit events;
- enterprise vaults;
- secret value tables;
- plaintext fallback for `os:`.

## File Structure

Create:

- `branespace/app/services/secrets/__init__.py` exports secret command APIs.
- `branespace/app/services/secrets/commands.py` owns trusted local standalone secret commands.
- `branespace/app/services/secrets/dtos.py` owns sanitized app-service DTOs.
- `branespace/app/services/secrets/vault_registry.py` composes default backend registries.
- `branespace/bootstrap/adapters/secrets/dotenv.py` implements host-configured read-only dotenv readiness.
- `branespace/bootstrap/adapters/secrets/env.py` implements read-only environment readiness.
- `branespace/bootstrap/adapters/secrets/macos_keychain.py` implements macOS Keychain `os:` backend.
- `branespace/bootstrap/adapters/secrets/registry.py` implements namespace dispatch and unavailable/read-only wrappers.
- `branespace/app/services/connections/onboarding.py` owns combined connection onboarding.
- `tests/test_secret_lifecycle_domain.py` covers metadata-only event contracts.
- `tests/test_secret_vaults.py` covers vault ports, registry, env/dotenv, and macOS adapter with fake Security API.
- `tests/test_secret_commands.py` covers standalone app-service secret commands.
- `tests/test_connection_onboarding.py` covers combined onboarding and owned generated ref cleanup.

Modify:

- `branespace/kernel/domain/secrets.py` add secret material wrapper, lifecycle event constants, binding/origin payload validation.
- `branespace/kernel/ports/secrets.py` expand abstract vault operations and sanitized errors.
- `branespace/kernel/services/secrets/service.py` add store/update/delete/has orchestration over the vault port.
- `branespace/kernel/services/connections/service.py` add transaction-aware create/default/delete helpers so combined flows can append secret and connection events in one SQLite transaction.
- `branespace/app/services/connections/commands.py` route delete through owned generated secret cleanup when needed.
- `branespace/app/services/connections/__init__.py` export combined onboarding result.
- `branespace/app/cli/main.py` add `secrets` commands and `connections onboard`.
- `tests/test_connections_domain.py`, `tests/test_connection_lifecycle_service.py`, `tests/test_connection_commands.py`, `tests/test_cli.py`, and `tests/test_architecture.py` add coverage/guards.

## Task 1: Secret Lifecycle Domain Contract

**Files:**

- Modify: `branespace/kernel/domain/secrets.py`
- Test: `tests/test_secret_lifecycle_domain.py`
- Test: `tests/test_secrets.py`

- [ ] **Step 1: Write failing lifecycle payload tests**

Create `tests/test_secret_lifecycle_domain.py`:

```python
from __future__ import annotations

import unittest

from branespace.kernel.domain.secrets import (
    SECRET_DELETED_EVENT_TYPE,
    SECRET_EVENT_SOURCE,
    SECRET_STORED_EVENT_TYPE,
    SECRET_UPDATED_EVENT_TYPE,
    SecretLifecycleValidationError,
    SecretOrigin,
    SecretValue,
    parse_secret_deleted_payload,
    parse_secret_stored_payload,
    parse_secret_updated_payload,
    secret_deleted_payload,
    secret_stored_payload,
    secret_updated_payload,
)


class SecretLifecycleDomainTests(unittest.TestCase):
    def test_secret_event_constants_are_stable(self) -> None:
        self.assertEqual(SECRET_EVENT_SOURCE, "kernel.secrets")
        self.assertEqual(SECRET_STORED_EVENT_TYPE, "kernel.secret.stored")
        self.assertEqual(SECRET_UPDATED_EVENT_TYPE, "kernel.secret.updated")
        self.assertEqual(SECRET_DELETED_EVENT_TYPE, "kernel.secret.deleted")

    def test_secret_lifecycle_payload_round_trips_without_secret_values(self) -> None:
        origin = SecretOrigin(surface="cli", authority="trusted_local_command")

        payload = secret_stored_payload(
            secret_ref="os:conn_0123456789abcdef0123456789abcdef.api_key",
            connection_id="conn_0123456789abcdef0123456789abcdef",
            requirement_name="api_key",
            origin=origin,
        )

        self.assertEqual(
            payload,
            {
                "secret_ref": "os:conn_0123456789abcdef0123456789abcdef.api_key",
                "namespace": "os",
                "connection_binding": {
                    "connection_id": "conn_0123456789abcdef0123456789abcdef",
                    "requirement_name": "api_key",
                },
                "origin": {
                    "surface": "cli",
                    "authority": "trusted_local_command",
                },
            },
        )
        self.assertEqual(parse_secret_stored_payload(payload), payload)
        self.assertNotIn("secret_value", payload)
        self.assertNotIn("value", payload)

    def test_update_and_delete_payloads_reuse_metadata_only_shape(self) -> None:
        origin = SecretOrigin(surface="cli", authority="trusted_local_command")

        updated = parse_secret_updated_payload(
            secret_updated_payload(
                secret_ref="os:conn_0123456789abcdef0123456789abcdef.api_key",
                connection_id="conn_0123456789abcdef0123456789abcdef",
                requirement_name="api_key",
                origin=origin,
            )
        )
        deleted = parse_secret_deleted_payload(
            secret_deleted_payload(
                secret_ref="os:conn_0123456789abcdef0123456789abcdef.api_key",
                connection_id="conn_0123456789abcdef0123456789abcdef",
                requirement_name="api_key",
                origin=origin,
            )
        )

        self.assertEqual(updated["namespace"], "os")
        self.assertEqual(deleted["connection_binding"]["requirement_name"], "api_key")

    def test_secret_lifecycle_payload_rejects_secret_value_keys(self) -> None:
        origin = {"surface": "cli", "authority": "trusted_local_command"}
        payload = {
            "secret_ref": "os:conn_0123456789abcdef0123456789abcdef.api_key",
            "namespace": "os",
            "secret_value": "sk-raw",
            "origin": origin,
        }

        with self.assertRaisesRegex(SecretLifecycleValidationError, "unknown fields"):
            parse_secret_stored_payload(payload)

    def test_secret_value_repr_is_redacted(self) -> None:
        secret = SecretValue("sk-test")

        self.assertEqual(str(secret), "<secret>")
        self.assertEqual(repr(secret), "SecretValue(<redacted>)")
        self.assertEqual(secret.reveal(), "sk-test")


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run failing tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_secret_lifecycle_domain -v
```

Expected: fail because secret lifecycle constants, `SecretOrigin`, `SecretValue`, and payload helpers do not exist.

- [ ] **Step 3: Implement domain contract**

In `branespace/kernel/domain/secrets.py`, add:

```python
SECRET_EVENT_SOURCE = "kernel.secrets"
SECRET_STORED_EVENT_TYPE = "kernel.secret.stored"
SECRET_UPDATED_EVENT_TYPE = "kernel.secret.updated"
SECRET_DELETED_EVENT_TYPE = "kernel.secret.deleted"

SECRET_ORIGIN_FIELDS = frozenset({"surface", "authority", "command_id"})
SECRET_BINDING_FIELDS = frozenset({"connection_id", "requirement_name"})
SECRET_LIFECYCLE_PAYLOAD_FIELDS = frozenset(
    {"secret_ref", "namespace", "connection_binding", "origin"}
)
ALLOWED_SECRET_ORIGIN_SURFACES = frozenset({"cli", "local_http", "web_shell", "runtime"})
ALLOWED_SECRET_ORIGIN_AUTHORITIES = frozenset({"trusted_local_command"})
```

Add imports:

```python
from branespace.kernel.domain.events import require_non_empty, validate_payload
```

Add the redacted secret wrapper:

```python
class SecretLifecycleValidationError(ValueError):
    """Raised when secret lifecycle metadata is malformed."""


@dataclass(frozen=True, repr=False)
class SecretValue:
    _value: str

    def __post_init__(self) -> None:
        if not isinstance(self._value, str):
            raise SecretValueValidationError("secret value must be a string.")
        if not self._value:
            raise SecretValueValidationError("secret value must not be empty.")

    def __str__(self) -> str:
        return "<secret>"

    def __repr__(self) -> str:
        return "SecretValue(<redacted>)"

    def reveal(self) -> str:
        return self._value
```

Add `SecretOrigin`, binding validation, lifecycle payload helpers, and parsers. Reuse existing `validate_secret_requirement_name` indirectly is not possible without importing `connections`; keep a local compact requirement validator using the same dotted identifier regex or a small local pattern. Do not import `branespace.kernel.domain.connections` into `secrets.py`.

Implementation shape:

```python
@dataclass(frozen=True)
class SecretOrigin:
    surface: str
    authority: str
    command_id: str | None = None

    def __post_init__(self) -> None:
        surface = _required_text("origin.surface", self.surface)
        if surface not in ALLOWED_SECRET_ORIGIN_SURFACES:
            raise SecretLifecycleValidationError("origin.surface is not supported.")
        authority = _required_text("origin.authority", self.authority)
        if authority not in ALLOWED_SECRET_ORIGIN_AUTHORITIES:
            raise SecretLifecycleValidationError("origin.authority is not supported.")
        object.__setattr__(self, "surface", surface)
        object.__setattr__(self, "authority", authority)
        object.__setattr__(
            self,
            "command_id",
            _optional_bounded_text("origin.command_id", self.command_id),
        )

    @classmethod
    def from_payload(cls, value: Any) -> SecretOrigin:
        if not isinstance(value, Mapping):
            raise SecretLifecycleValidationError("origin must be an object.")
        keys = frozenset(value.keys())
        missing = frozenset({"surface", "authority"}) - keys
        if missing:
            raise SecretLifecycleValidationError("origin is missing required fields.")
        unknown = keys - SECRET_ORIGIN_FIELDS
        if unknown:
            raise SecretLifecycleValidationError("origin contains unknown fields.")
        return cls(
            surface=value["surface"],
            authority=value["authority"],
            command_id=value.get("command_id"),
        )

    def to_payload(self) -> dict[str, str]:
        payload = {"surface": self.surface, "authority": self.authority}
        if self.command_id is not None:
            payload["command_id"] = self.command_id
        return payload
```

Keep helpers small:

```python
def secret_stored_payload(
    *,
    secret_ref: str,
    origin: SecretOrigin,
    connection_id: str | None = None,
    requirement_name: str | None = None,
) -> Mapping[str, Any]:
    return _secret_lifecycle_payload(
        secret_ref=secret_ref,
        origin=origin,
        connection_id=connection_id,
        requirement_name=requirement_name,
    )
```

Use the same helper for update/delete. `_secret_lifecycle_payload` should parse `SecretRef`, derive `namespace` from the parsed ref, include `connection_binding` only if both `connection_id` and `requirement_name` are provided, and call `validate_payload`.

- [ ] **Step 4: Run focused domain tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_secret_lifecycle_domain tests.test_secrets -v
```

Expected: pass.

- [ ] **Step 5: Commit**

```bash
git add branespace/kernel/domain/secrets.py tests/test_secret_lifecycle_domain.py tests/test_secrets.py
git commit -m "Add secret lifecycle domain contract"
```

## Task 2: Vault Ports, Registry, And Read-Only Backends

**Files:**

- Modify: `branespace/kernel/ports/secrets.py`
- Modify: `branespace/kernel/services/secrets/service.py`
- Create: `branespace/bootstrap/adapters/secrets/registry.py`
- Create: `branespace/bootstrap/adapters/secrets/env.py`
- Create: `branespace/bootstrap/adapters/secrets/dotenv.py`
- Test: `tests/test_secret_vaults.py`

- [ ] **Step 1: Write failing vault tests**

Create `tests/test_secret_vaults.py`:

```python
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from unittest.mock import patch

from branespace.bootstrap.adapters.secrets.dotenv import DotenvSecretVault
from branespace.bootstrap.adapters.secrets.env import EnvironmentSecretVault
from branespace.bootstrap.adapters.secrets.registry import (
    NamespaceSecretVaultRegistry,
    ReadOnlySecretVault,
    UnavailableSecretVault,
)
from branespace.kernel.domain.secrets import SecretRef, SecretValue
from branespace.kernel.ports.secrets import (
    SecretBackendUnavailable,
    SecretNamespaceReadOnly,
    SecretNotFound,
)
from branespace.kernel.services.secrets.service import SecretService


class SecretVaultTests(unittest.TestCase):
    def test_registry_routes_by_namespace_and_rejects_unknown_namespace(self) -> None:
        vault = RecordingVault()
        registry = NamespaceSecretVaultRegistry({"os": vault})
        service = SecretService(vault=registry)

        self.assertFalse(service.has_secret("os:openai.personal"))
        with self.assertRaisesRegex(SecretBackendUnavailable, "unknown secret namespace"):
            service.has_secret("missing:name")

    def test_read_only_vault_rejects_mutation(self) -> None:
        service = SecretService(vault=ReadOnlySecretVault(namespace="env", readable=RecordingVault()))

        with self.assertRaises(SecretNamespaceReadOnly):
            service.store_secret("env:OPENAI_API_KEY", SecretValue("sk-test"))

    def test_unavailable_vault_sanitizes_errors(self) -> None:
        service = SecretService(vault=UnavailableSecretVault(namespace="os"))

        with self.assertRaisesRegex(SecretBackendUnavailable, "secret backend is unavailable: os"):
            service.store_secret("os:key", SecretValue("sk-test"))

    def test_environment_vault_checks_presence_without_exposing_value(self) -> None:
        with patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test"}, clear=True):
            vault = EnvironmentSecretVault()
            self.assertTrue(vault.has_secret(SecretRef.parse("env:OPENAI_API_KEY")))
            self.assertFalse(vault.has_secret(SecretRef.parse("env:MISSING")))

    def test_dotenv_vault_checks_single_host_file_without_exposing_path_or_value(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / ".env"
            path.write_text("OPENAI_API_KEY=sk-test\nEMPTY=\n# comment\n", encoding="utf-8")
            vault = DotenvSecretVault(path)

            self.assertTrue(vault.has_secret(SecretRef.parse("dotenv:OPENAI_API_KEY")))
            self.assertFalse(vault.has_secret(SecretRef.parse("dotenv:EMPTY")))
            self.assertFalse(vault.has_secret(SecretRef.parse("dotenv:MISSING")))

    def test_dotenv_vault_sanitizes_missing_file_error(self) -> None:
        vault = DotenvSecretVault(Path("/definitely/not/a/real/path"))

        with self.assertRaisesRegex(SecretNotFound, "dotenv backend is not configured"):
            vault.has_secret(SecretRef.parse("dotenv:OPENAI_API_KEY"))


class RecordingVault:
    def __init__(self) -> None:
        self.stored: list[tuple[str, str]] = []

    def has_secret(self, secret_ref: SecretRef) -> bool:
        return False

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.stored.append((str(secret_ref), secret_value.reveal()))

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.stored.append((str(secret_ref), secret_value.reveal()))

    def delete_secret(self, secret_ref: SecretRef) -> None:
        self.stored.append((str(secret_ref), "deleted"))


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run failing tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_secret_vaults -v
```

Expected: fail because ports and adapters are not implemented.

- [ ] **Step 3: Expand vault port and service**

In `branespace/kernel/ports/secrets.py`, replace the one-method protocol with:

```python
from __future__ import annotations

from typing import Protocol

from branespace.kernel.domain.secrets import SecretRef, SecretValue


class SecretVaultError(RuntimeError):
    """Raised when a secret vault operation fails safely."""


class SecretBackendUnavailable(SecretVaultError):
    """Raised when a namespace has no usable backend."""


class SecretNamespaceReadOnly(SecretVaultError):
    """Raised when a mutation is attempted against a read-only backend."""


class SecretNotFound(SecretVaultError):
    """Raised when a configured secret ref is not present."""


class SecretVault(Protocol):
    def has_secret(self, secret_ref: SecretRef) -> bool: ...

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None: ...

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None: ...

    def delete_secret(self, secret_ref: SecretRef) -> None: ...
```

In `branespace/kernel/services/secrets/service.py`, add `store_secret`, `update_secret`, and `delete_secret`, normalizing refs and wrapping raw strings in `SecretValue`:

```python
    def store_secret(self, value: Any, secret_value: SecretValue | str) -> SecretRef:
        secret_ref = self.normalize_ref(value)
        self._vault.store_secret(secret_ref, self.normalize_secret_value(secret_value))
        return secret_ref
```

- [ ] **Step 4: Add namespace registry and read-only adapters**

In `branespace/bootstrap/adapters/secrets/registry.py`, implement `NamespaceSecretVaultRegistry`, `ReadOnlySecretVault`, and `UnavailableSecretVault`. Each must accept `SecretRef` and route by `secret_ref.namespace`; mutation of read-only/unavailable backends raises sanitized errors.

In `branespace/bootstrap/adapters/secrets/env.py`, implement `EnvironmentSecretVault`:

```python
class EnvironmentSecretVault:
    def has_secret(self, secret_ref: SecretRef) -> bool:
        if secret_ref.namespace != "env":
            raise SecretBackendUnavailable("secret backend is unavailable: env")
        return bool(os.environ.get(secret_ref.name))
```

Mutation methods raise `SecretNamespaceReadOnly("secret namespace is read-only: env")`.

In `branespace/bootstrap/adapters/secrets/dotenv.py`, implement a tiny parser that reads one host path, ignores blank lines and comments, handles `NAME=value`, strips optional single or double quotes around the full value, treats empty values as absent, and never includes the path or value in errors.

- [ ] **Step 5: Run focused tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_secret_vaults tests.test_secrets -v
```

Expected: pass.

- [ ] **Step 6: Commit**

```bash
git add branespace/kernel/ports/secrets.py branespace/kernel/services/secrets/service.py branespace/bootstrap/adapters/secrets tests/test_secret_vaults.py tests/test_secrets.py
git commit -m "Add secret vault port and read-only backends"
```

## Task 3: macOS `os:` Keychain Backend

**Files:**

- Create: `branespace/bootstrap/adapters/secrets/macos_keychain.py`
- Modify: `branespace/bootstrap/adapters/secrets/registry.py`
- Test: `tests/test_secret_vaults.py`

- [ ] **Step 1: Add failing fake Security API tests**

Append to `tests/test_secret_vaults.py`:

```python
from branespace.bootstrap.adapters.secrets.macos_keychain import MacOSKeychainSecretVault


class MacOSKeychainSecretVaultTests(unittest.TestCase):
    def test_macos_keychain_store_update_delete_uses_api_without_exposing_value(self) -> None:
        api = FakeSecurityAPI()
        vault = MacOSKeychainSecretVault(api=api)
        secret_ref = SecretRef.parse("os:conn_0123456789abcdef0123456789abcdef.api_key")

        vault.store_secret(secret_ref, SecretValue("sk-test"))
        self.assertTrue(vault.has_secret(secret_ref))
        vault.update_secret(secret_ref, SecretValue("sk-updated"))
        vault.delete_secret(secret_ref)
        self.assertFalse(vault.has_secret(secret_ref))

        self.assertEqual(api.values, {})


class FakeSecurityAPI:
    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def add_generic_password(self, *, service: str, account: str, value: str) -> None:
        self.values[(service, account)] = value

    def update_generic_password(self, *, service: str, account: str, value: str) -> None:
        if (service, account) not in self.values:
            raise SecretNotFound("secret ref is not configured")
        self.values[(service, account)] = value

    def delete_generic_password(self, *, service: str, account: str) -> None:
        if (service, account) not in self.values:
            raise SecretNotFound("secret ref is not configured")
        del self.values[(service, account)]

    def has_generic_password(self, *, service: str, account: str) -> bool:
        return (service, account) in self.values
```

- [ ] **Step 2: Run failing test**

Run:

```bash
.venv/bin/python -m unittest tests.test_secret_vaults.MacOSKeychainSecretVaultTests -v
```

Expected: fail because `macos_keychain.py` is missing.

- [ ] **Step 3: Implement adapter with injectable API**

Create `branespace/bootstrap/adapters/secrets/macos_keychain.py`.

Implement public adapter:

```python
class MacOSKeychainSecretVault:
    SERVICE_NAME = "ai.branespace.secrets"

    def __init__(self, *, api: MacOSSecurityAPI | None = None) -> None:
        self._api = api if api is not None else MacOSSecurityAPI()

    def has_secret(self, secret_ref: SecretRef) -> bool:
        self._require_os_ref(secret_ref)
        return self._api.has_generic_password(
            service=self.SERVICE_NAME,
            account=secret_ref.name,
        )

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self._require_os_ref(secret_ref)
        self._api.add_generic_password(
            service=self.SERVICE_NAME,
            account=secret_ref.name,
            value=secret_value.reveal(),
        )
```

`update_secret` and `delete_secret` call corresponding API methods. `_require_os_ref` rejects non-`os` refs with `SecretBackendUnavailable("secret backend is unavailable: os")`.

Implement `MacOSSecurityAPI` using `ctypes` and Security.framework. It should:

- raise `SecretBackendUnavailable("secret backend is unavailable: os")` when not on Darwin;
- use `SecKeychainAddGenericPassword` for store;
- treat duplicate store as update;
- use `SecKeychainFindGenericPassword` + `SecKeychainItemModifyAttributesAndData` for update;
- use `SecKeychainFindGenericPassword` + `SecKeychainItemDelete` for delete;
- use `SecKeychainFindGenericPassword` for has;
- free item refs with `CoreFoundation.CFRelease` when an item ref is returned;
- never pass secret values through shell commands or argv.

Define constants:

```python
ERR_SEC_SUCCESS = 0
ERR_SEC_DUPLICATE_ITEM = -25299
ERR_SEC_ITEM_NOT_FOUND = -25300
```

Use sanitized error mapping:

```python
def _raise_for_status(self, status: int) -> None:
    if status == ERR_SEC_SUCCESS:
        return
    if status == ERR_SEC_ITEM_NOT_FOUND:
        raise SecretNotFound("secret ref is not configured")
    raise SecretBackendUnavailable("secret backend is unavailable: os")
```

- [ ] **Step 4: Add default registry composition**

In `branespace/bootstrap/adapters/secrets/registry.py`, add:

```python
def default_secret_vault_registry(*, dotenv_path: Path | None = None) -> NamespaceSecretVaultRegistry:
    os_backend: SecretVault
    if sys.platform == "darwin":
        os_backend = MacOSKeychainSecretVault()
    else:
        os_backend = UnavailableSecretVault(namespace="os")
    return NamespaceSecretVaultRegistry(
        {
            "os": os_backend,
            "env": ReadOnlySecretVault(namespace="env", readable=EnvironmentSecretVault()),
            "dotenv": ReadOnlySecretVault(
                namespace="dotenv",
                readable=DotenvSecretVault(dotenv_path),
            ),
        }
    )
```

Do not call a real keychain in unit tests. Use fake API tests only.

- [ ] **Step 5: Run tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_secret_vaults -v
```

Expected: pass.

- [ ] **Step 6: Commit**

```bash
git add branespace/bootstrap/adapters/secrets tests/test_secret_vaults.py
git commit -m "Add macOS keychain secret backend"
```

## Task 4: Standalone Secret App-Service Commands

**Files:**

- Create: `branespace/app/services/secrets/__init__.py`
- Create: `branespace/app/services/secrets/commands.py`
- Create: `branespace/app/services/secrets/dtos.py`
- Create: `branespace/app/services/secrets/vault_registry.py`
- Test: `tests/test_secret_commands.py`

- [ ] **Step 1: Write failing app-service tests**

Create `tests/test_secret_commands.py`:

```python
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.secrets import (
    SecretCommandError,
    delete_secret,
    store_secret,
    update_secret,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import database_path, initialize_database
from branespace.data_layer.sqlite.events.store import read_events_by_type
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.secrets import (
    SECRET_DELETED_EVENT_TYPE,
    SECRET_STORED_EVENT_TYPE,
    SECRET_UPDATED_EVENT_TYPE,
)
from branespace.kernel.domain.secrets import SecretRef, SecretValue


class SecretCommandTests(unittest.TestCase):
    def test_store_update_delete_append_metadata_only_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            vault = RecordingVault()

            stored = store_secret(
                home=app_home,
                secret_ref="os:openai.personal",
                secret_value="sk-store",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                vault=vault,
            )
            updated = update_secret(
                home=app_home,
                secret_ref="os:openai.personal",
                secret_value="sk-update",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                vault=vault,
            )
            deleted = delete_secret(
                home=app_home,
                secret_ref="os:openai.personal",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                vault=vault,
            )
            events = read_events_by_type(
                database_path(app_home),
                event_types=(
                    SECRET_STORED_EVENT_TYPE,
                    SECRET_UPDATED_EVENT_TYPE,
                    SECRET_DELETED_EVENT_TYPE,
                ),
            )

        self.assertEqual(stored.event_type, SECRET_STORED_EVENT_TYPE)
        self.assertEqual(updated.event_type, SECRET_UPDATED_EVENT_TYPE)
        self.assertEqual(deleted.event_type, SECRET_DELETED_EVENT_TYPE)
        self.assertEqual([event.event_type for event in events], [
            SECRET_STORED_EVENT_TYPE,
            SECRET_UPDATED_EVENT_TYPE,
            SECRET_DELETED_EVENT_TYPE,
        ])
        self.assertNotIn("sk-store", repr(events))
        self.assertNotIn("sk-update", repr(events))

    def test_secret_commands_require_trusted_local_origin(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)

            with self.assertRaisesRegex(SecretCommandError, "not allowed"):
                store_secret(
                    home=app_home,
                    secret_ref="os:openai.personal",
                    secret_value="sk-test",
                    command_origin=None,
                    vault=RecordingVault(),
                )


def initialized_home(tmpdir: str) -> Path:
    app_home = ensure_home(Path(tmpdir) / ".branespace")
    initialize_database(app_home)
    return app_home


class RecordingVault:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def has_secret(self, secret_ref: SecretRef) -> bool:
        return str(secret_ref) in self.values

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.values[str(secret_ref)] = secret_value.reveal()

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.values[str(secret_ref)] = secret_value.reveal()

    def delete_secret(self, secret_ref: SecretRef) -> None:
        self.values.pop(str(secret_ref), None)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run failing tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_secret_commands -v
```

Expected: fail because app-service commands do not exist.

- [ ] **Step 3: Implement app-service DTOs and policy**

In `branespace/app/services/secrets/dtos.py`:

```python
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class SecretCommandResult:
    app_home: Path
    secret_ref: str
    namespace: str
    event_type: str
```

In `branespace/app/services/secrets/commands.py`, add command names and policy:

```python
SECRET_STORE_COMMAND = "kernel.secrets.store"
SECRET_UPDATE_COMMAND = "kernel.secrets.update"
SECRET_DELETE_COMMAND = "kernel.secrets.delete"
```

Use `CommandPolicy` with `LOCAL_CLI_COMMAND_ORIGIN`, matching connection commands.

- [ ] **Step 4: Implement store/update/delete commands**

Each command should:

1. require trusted local command policy;
2. resolve and require initialized home;
3. normalize `SecretRef`;
4. call vault operation first;
5. append exactly one metadata-only secret event in a SQLite transaction;
6. return `SecretCommandResult`;
7. map domain, vault, and SQLite errors to `SecretCommandError` with sanitized messages.

Use `SQLiteEventStore` and `SQLiteUnitOfWork` directly because there is no secret projection table.

- [ ] **Step 5: Run focused tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_secret_commands tests.test_secret_lifecycle_domain tests.test_secret_vaults -v
```

Expected: pass.

- [ ] **Step 6: Commit**

```bash
git add branespace/app/services/secrets tests/test_secret_commands.py
git commit -m "Add trusted secret lifecycle commands"
```

## Task 5: Transaction-Aware Connection Lifecycle Helpers

**Files:**

- Modify: `branespace/kernel/services/connections/service.py`
- Test: `tests/test_connection_lifecycle_service.py`

- [ ] **Step 1: Write failing service tests**

Add to `tests/test_connection_lifecycle_service.py`:

```python
def test_create_in_transaction_appends_event_without_starting_nested_transaction(self) -> None:
    events = RecordingEventStore()
    connections = InMemoryConnectionStore()
    transactions = RecordingTransactionManager()
    service = ConnectionLifecycleService(
        connections=connections,
        events=events,
        transactions=transactions,
    )
    origin = ConnectionOrigin(surface="cli", authority="trusted_local_command")

    with transactions.transaction():
        record = service.create_in_current_transaction(
            connection_id="conn_0123456789abcdef0123456789abcdef",
            display_name="OpenAI personal",
            connection_type_id="ai.branespace.provider.openai.connection.account",
            declaring_plugin_id="ai.branespace.provider.openai",
            connection_type_digest="sha256:" + "a" * 64,
            settings={},
            secret_refs={"api_key": "os:conn_0123456789abcdef0123456789abcdef.api_key"},
            origin=origin,
            actor_id=None,
        )

    self.assertEqual(record.connection_id, "conn_0123456789abcdef0123456789abcdef")
    self.assertEqual(transactions.started, 1)
    self.assertEqual(events.appended[0]["event_type"], "kernel.connection.created")
```

- [ ] **Step 2: Run failing tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_connection_lifecycle_service -v
```

Expected: fail because `create_in_current_transaction` does not exist.

- [ ] **Step 3: Refactor service without behavior change**

In `branespace/kernel/services/connections/service.py`, extract each transaction body into a public transaction-aware method:

```python
def create(...):
    self._validate_actor_id(actor_id)
    payload = connection_created_payload(...)
    with self._transactions.transaction():
        return self._create_payload_in_current_transaction(payload=payload, actor_id=actor_id)

def create_in_current_transaction(...):
    self._validate_actor_id(actor_id)
    payload = connection_created_payload(...)
    return self._create_payload_in_current_transaction(payload=payload, actor_id=actor_id)
```

The private `_create_payload_in_current_transaction` should contain the existing store/event append logic and must not call `self._transactions.transaction()`.

Add equivalent transaction-aware helpers only where needed by ADR-076:

- `create_in_current_transaction`;
- `set_global_default_in_current_transaction`;
- `delete_in_current_transaction`.

Keep existing public `create`, `set_global_default`, and `delete` behavior unchanged.

- [ ] **Step 4: Run service tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_connection_lifecycle_service tests.test_connection_commands -v
```

Expected: pass.

- [ ] **Step 5: Commit**

```bash
git add branespace/kernel/services/connections/service.py tests/test_connection_lifecycle_service.py
git commit -m "Expose connection lifecycle transaction helpers"
```

## Task 6: Combined Connection Onboarding App Service

**Files:**

- Create: `branespace/app/services/connections/onboarding.py`
- Modify: `branespace/app/services/connections/__init__.py`
- Modify: `branespace/app/services/connections/dtos.py`
- Test: `tests/test_connection_onboarding.py`

- [ ] **Step 1: Write failing combined onboarding tests**

Create `tests/test_connection_onboarding.py`:

```python
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.connections import onboard_connection
from branespace.app.services.secrets.commands import SecretCommandError
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import database_path, initialize_database
from branespace.data_layer.sqlite.events.store import read_events_by_type
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.connections import CONNECTION_CREATED_EVENT_TYPE
from branespace.kernel.domain.secrets import SECRET_STORED_EVENT_TYPE, SecretRef, SecretValue
from tests.test_connection_commands import (
    OPENAI_CONNECTION_TYPE_ID,
    OPENAI_PLUGIN_ID,
    PLUGIN_SOURCE_ROOTS,
    activate_openai_plugin,
)


class ConnectionOnboardingTests(unittest.TestCase):
    def test_onboard_connection_stores_secret_and_creates_connection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            vault = RecordingVault()

            result = onboard_connection(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="OpenAI personal",
                settings={},
                secret_values={"api_key": "sk-test"},
                explicit_secret_refs={},
                set_default=True,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                vault=vault,
            )
            events = read_events_by_type(
                database_path(app_home),
                event_types=(SECRET_STORED_EVENT_TYPE, CONNECTION_CREATED_EVENT_TYPE),
            )

        expected_ref = f"os:{result.connection_id}.api_key"
        self.assertEqual(result.secret_refs, {"api_key": expected_ref})
        self.assertEqual(vault.values, {expected_ref: "sk-test"})
        self.assertEqual([event.event_type for event in events], [
            SECRET_STORED_EVENT_TYPE,
            CONNECTION_CREATED_EVENT_TYPE,
        ])
        self.assertNotIn("sk-test", repr(events))

    def test_onboard_connection_accepts_existing_env_ref_without_secret_value(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            vault = RecordingVault(existing={"env:OPENAI_API_KEY"})

            result = onboard_connection(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="OpenAI env",
                settings={},
                secret_values={},
                explicit_secret_refs={"api_key": "env:OPENAI_API_KEY"},
                set_default=False,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                vault=vault,
            )

        self.assertEqual(result.secret_refs, {"api_key": "env:OPENAI_API_KEY"})
        self.assertEqual(vault.values, {})

    def test_onboard_connection_cleans_generated_secret_after_event_append_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_openai_plugin(app_home)
            vault = RecordingVault()

            with patch(
                "branespace.app.services.connections.onboarding.SQLiteEventStore",
                FailingEventStore,
            ):
                with self.assertRaises(SecretCommandError):
                    onboard_connection(
                        home=app_home,
                        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                        display_name="OpenAI personal",
                        settings={},
                        secret_values={"api_key": "sk-test"},
                        explicit_secret_refs={},
                        set_default=False,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        vault=vault,
                    )

        self.assertEqual(vault.values, {})


def initialized_home(tmpdir: str) -> Path:
    app_home = ensure_home(Path(tmpdir) / ".branespace")
    initialize_database(app_home)
    return app_home


class RecordingVault:
    def __init__(self, *, existing: set[str] | None = None) -> None:
        self.values: dict[str, str] = {}
        self.existing = existing or set()

    def has_secret(self, secret_ref: SecretRef) -> bool:
        return str(secret_ref) in self.existing or str(secret_ref) in self.values

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.values[str(secret_ref)] = secret_value.reveal()

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.values[str(secret_ref)] = secret_value.reveal()

    def delete_secret(self, secret_ref: SecretRef) -> None:
        self.values.pop(str(secret_ref), None)


class FailingEventStore:
    def __init__(self, connection) -> None:
        self.connection = connection

    def append(self, **kwargs):
        raise RuntimeError("simulated event append failure")


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run failing tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_connection_onboarding -v
```

Expected: fail because `onboard_connection` does not exist.

- [ ] **Step 3: Add DTO**

In `branespace/app/services/connections/dtos.py`, add:

```python
@dataclass(frozen=True)
class ConnectionOnboardingResult(ConnectionCommandResult):
    secret_event_types: tuple[str, ...]
    default_set: bool
```

- [ ] **Step 4: Implement ref derivation and combined command**

Create `branespace/app/services/connections/onboarding.py`.

The command signature should be:

```python
def onboard_connection(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    connection_type_id: str,
    display_name: str,
    settings: Mapping[str, Any],
    secret_values: Mapping[str, str],
    explicit_secret_refs: Mapping[str, str],
    set_default: bool,
    command_origin: str | None,
    actor_id: str | None = None,
    vault: SecretVault | None = None,
) -> ConnectionOnboardingResult:
```

Implementation order:

1. require `kernel.connections.onboard` trusted local command policy;
2. resolve activated connection type;
3. validate settings;
4. validate secret requirement names;
5. generate `connection_id`;
6. derive `secret_refs`:
   - explicit ref + no value: require `vault.has_secret`;
   - explicit writable ref + value: store/update explicit ref;
   - explicit read-only ref + value: reject;
   - value without explicit ref: generate `os:<connection_id>.<requirement_name>`;
   - missing required: reject;
7. write vault values before database transaction;
8. in one SQLite transaction append secret events and connection create/default events using transaction-aware helpers;
9. on failure after generated writes, best-effort delete generated refs;
10. return sanitized DTO.

Use `SecretValue` for all raw secret values and never include those values in exceptions.

- [ ] **Step 5: Run combined tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_connection_onboarding tests.test_connection_commands tests.test_secret_commands -v
```

Expected: pass.

- [ ] **Step 6: Commit**

```bash
git add branespace/app/services/connections tests/test_connection_onboarding.py
git commit -m "Add combined connection onboarding service"
```

## Task 7: Owned Generated Secret Cleanup On Connection Delete

**Files:**

- Modify: `branespace/app/services/connections/commands.py`
- Test: `tests/test_connection_commands.py`
- Test: `tests/test_connection_onboarding.py`

- [ ] **Step 1: Write failing delete cleanup test**

Add to `tests/test_connection_onboarding.py`:

```python
def test_delete_connection_removes_owned_generated_secret_ref(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(tmpdir)
        activate_openai_plugin(app_home)
        vault = RecordingVault()
        created = onboard_connection(
            home=app_home,
            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            connection_type_id=OPENAI_CONNECTION_TYPE_ID,
            display_name="OpenAI personal",
            settings={},
            secret_values={"api_key": "sk-test"},
            explicit_secret_refs={},
            set_default=False,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            vault=vault,
        )

        from branespace.app.services.connections import delete_connection

        result = delete_connection(
            home=app_home,
            connection_id=created.connection_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            vault=vault,
        )

    self.assertEqual(result.status, "deleted")
    self.assertEqual(vault.values, {})
```

- [ ] **Step 2: Run failing test**

Run:

```bash
.venv/bin/python -m unittest tests.test_connection_onboarding -v
```

Expected: fail because `delete_connection` does not accept/use `vault`.

- [ ] **Step 3: Implement owned ref detection**

In `branespace/app/services/connections/commands.py`, add:

```python
def is_owned_generated_secret_ref(*, connection_id: str, secret_ref: str) -> bool:
    return secret_ref.startswith(f"os:{connection_id}.")
```

`delete_connection` should:

1. load current record before deletion;
2. identify generated owned `os:<connection_id>.<requirement>` refs;
3. delete those vault refs before tombstoning connection;
4. append `kernel.secret.deleted` events and `kernel.connection.deleted` in one SQLite transaction;
5. never delete explicit/shared refs;
6. never delete `env:` or `dotenv:` refs.

Keep idempotent delete behavior for already deleted connections.

- [ ] **Step 4: Run delete and existing connection tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_connection_onboarding tests.test_connection_commands tests.test_connections_sqlite -v
```

Expected: pass.

- [ ] **Step 5: Commit**

```bash
git add branespace/app/services/connections tests/test_connection_onboarding.py tests/test_connection_commands.py
git commit -m "Delete owned generated connection secrets"
```

## Task 8: CLI Secret And Onboarding Commands

**Files:**

- Modify: `branespace/app/cli/main.py`
- Test: `tests/test_cli.py`

- [ ] **Step 1: Write failing CLI tests**

Add to `tests/test_cli.py`:

```python
def test_connections_onboard_reads_secret_values_from_stdin_and_does_not_echo_them(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = Path(tmpdir) / ".branespace"
        plugin_source_root = PROJECT_ROOT / "plugins"
        connection_type_id = "ai.branespace.provider.openai.connection.account"
        init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
        self.assertEqual(init_code, 0, init_stdout + init_stderr)
        self.install_enable_activate(
            app_home,
            "ai.branespace.provider.openai",
            plugin_source_root,
        )

        stdin = io.StringIO('{"api_key":"sk-test"}')
        with patch("sys.stdin", stdin):
            code, stdout, stderr = self.run_cli(
                [
                    "connections",
                    "onboard",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--connection-type-id",
                    connection_type_id,
                    "--display-name",
                    "OpenAI personal",
                    "--settings-json",
                    "{}",
                    "--secret-values-json-stdin",
                ]
            )

    self.assertEqual(code, 0, stdout + stderr)
    self.assertEqual(stderr, "")
    self.assertIn("Created connection", stdout)
    self.assertIn("os:conn_", stdout)
    self.assertNotIn("sk-test", stdout)
    self.assertNotIn("sk-test", stderr)
```

Add a standalone secret command test using `sys.stdin` for value input.

- [ ] **Step 2: Run failing CLI tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli.CliTests.test_connections_onboard_reads_secret_values_from_stdin_and_does_not_echo_them -v
```

Expected: fail because CLI commands do not exist.

- [ ] **Step 3: Add CLI parsers and stdin helper**

In `branespace/app/cli/main.py`, add:

```python
def read_json_object_from_stdin(*, label: str) -> Mapping[str, Any]:
    return parse_json_object_argument(sys.stdin.read(), label=label)
```

Add `secrets store`, `secrets update`, `secrets delete`.

Add `connections onboard` with:

- `--secret-values-json-stdin`;
- `--secret-refs-json` for explicit refs;
- `--set-default`;
- no raw secret value argv option.

- [ ] **Step 4: Implement CLI handlers**

Handlers should call app-service commands and print sanitized DTOs. Do not print secret values. Print generated refs as addresses only.

For local testability, the CLI may use default registry composition. If the real `os:` backend is unavailable in CI, CLI tests should patch the app-service vault builder or call app-service tests with fake vaults; do not make CLI tests write to the real OS keychain.

- [ ] **Step 5: Run CLI tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli -v
```

Expected: pass.

- [ ] **Step 6: Commit**

```bash
git add branespace/app/cli/main.py tests/test_cli.py
git commit -m "Add trusted secret onboarding CLI"
```

## Task 9: Architecture Guards

**Files:**

- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Add failing architecture guard tests**

Add this class near `ConnectionLifecycleArchitectureTests`:

```python
class SecretLifecycleArchitectureTests(unittest.TestCase):
    def test_secret_lifecycle_paths_do_not_import_provider_runtime_or_plugins(self) -> None:
        forbidden_prefixes = (
            "openai",
            "anthropic",
            "google.generativeai",
            "google.genai",
            "plugins",
            "plugins.",
            "branespace.app.runtime",
        )
        offenders = []

        for path in self._secret_lifecycle_paths():
            for reference in import_references_with_package_context(path, PACKAGE_ROOT):
                if imports_forbidden_prefix(reference.module_name, forbidden_prefixes):
                    offenders.append(
                        f"{display_path(path)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )
            offenders.extend(runtime_loading_symbol_references(path))

        self.assertEqual(offenders, [])

    def test_secret_lifecycle_does_not_add_http_or_web_shell_mutation(self) -> None:
        http_paths = tuple(sorted((PACKAGE_ROOT / "surfaces" / "http").rglob("*.py")))
        shell_paths = tuple(sorted((PROJECT_ROOT / "shell" / "web").rglob("*")))
        forbidden_symbols = (
            '@router.post("/secrets',
            '@router.put("/secrets',
            '@router.patch("/secrets',
            '@router.delete("/secrets',
            '@router.post("/connections/onboard',
            "context.get_secret",
        )
        offenders = []

        for path in (*http_paths, *(p for p in shell_paths if p.is_file())):
            if path.suffix not in {".py", ".ts", ".tsx", ".js", ".jsx"}:
                continue
            text = path.read_text(encoding="utf-8")
            for symbol in forbidden_symbols:
                if symbol in text:
                    offenders.append(f"{display_path(path)} references {symbol}")

        self.assertEqual(offenders, [])

    def test_sqlite_migrations_do_not_store_secret_values(self) -> None:
        forbidden_symbols = (
            "secret_value",
            "secret_values",
            "decrypted",
            "credential_value",
        )
        offenders = []

        for path in (PACKAGE_ROOT / "data_layer" / "sqlite" / "migrations").glob("*.sql"):
            text = path.read_text(encoding="utf-8")
            for symbol in forbidden_symbols:
                if symbol in text:
                    offenders.append(f"{display_path(path)} references {symbol}")

        self.assertEqual(offenders, [])

    @staticmethod
    def _secret_lifecycle_paths() -> tuple[Path, ...]:
        direct_paths = (
            PACKAGE_ROOT / "kernel" / "domain" / "secrets.py",
            PACKAGE_ROOT / "kernel" / "ports" / "secrets.py",
            PACKAGE_ROOT / "kernel" / "services" / "secrets" / "service.py",
            PACKAGE_ROOT / "app" / "services" / "connections" / "onboarding.py",
            PACKAGE_ROOT / "app" / "cli" / "main.py",
        )
        app_secret_paths = tuple(
            sorted((PACKAGE_ROOT / "app" / "services" / "secrets").glob("*.py"))
        )
        bootstrap_secret_paths = tuple(
            sorted((PACKAGE_ROOT / "bootstrap" / "adapters" / "secrets").glob("*.py"))
        )
        return (*direct_paths, *app_secret_paths, *bootstrap_secret_paths)
```

Do not forbid `ctypes`, `sys.platform`, or Security.framework symbols in
`branespace/bootstrap/adapters/secrets/macos_keychain.py`; that file is the
accepted OS-native adapter boundary.

- [ ] **Step 2: Run failing architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture -v
```

Expected: fail only if a forbidden import, symbol, route, or migration token is present.

- [ ] **Step 3: Fix any legitimate architecture violations**

If the new tests fail, change production code rather than weakening the guard,
unless the failure is a path typo in `_secret_lifecycle_paths`. The accepted
exceptions are only:

- `branespace/bootstrap/adapters/secrets/macos_keychain.py` may use `ctypes`,
  `sys.platform`, and Security.framework symbols;
- test files may use fake secret values such as `sk-test`.

- [ ] **Step 4: Run architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture -v
```

Expected: pass.

- [ ] **Step 5: Commit**

```bash
git add tests/test_architecture.py
git commit -m "Guard first vault backend boundaries"
```

## Task 10: Final Verification And Review

**Files:**

- No planned source edits.

- [ ] **Step 1: Run focused tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_secret_lifecycle_domain tests.test_secret_vaults tests.test_secret_commands tests.test_connection_onboarding tests.test_connection_commands tests.test_cli tests.test_architecture
```

Expected: all tests pass.

- [ ] **Step 2: Run full test suite**

Run:

```bash
.venv/bin/python -m unittest discover -s tests
```

Expected: all tests pass.

- [ ] **Step 3: Run formatting and lint checks**

Run:

```bash
.venv/bin/python -m ruff format --check branespace tests
.venv/bin/python -m ruff check branespace tests
git diff --check
```

Expected: all checks pass.

- [ ] **Step 4: Run final security/architecture review**

Use the Subagent-Driven final review gate. Ask the reviewer to inspect ADR-076 implementation for:

- raw secret leakage in events, settings, SQLite, logs, CLI output, exceptions, and tests;
- provider SDK or provider runtime overreach;
- HTTP/Web Shell mutation overreach;
- runtime `context.get_secret` overreach;
- incorrect `connection_binding` authority semantics;
- unsafe argv handling in CLI;
- non-atomic partial failure behavior without cleanup.

- [ ] **Step 5: Final status check**

Run:

```bash
git status --short --branch
git log --oneline -10
```

Expected: clean on `main`, with the ADR-076 implementation commits at HEAD.
