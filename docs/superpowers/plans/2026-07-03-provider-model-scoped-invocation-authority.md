# Provider Model Scoped Invocation Authority Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add exact scoped authority grants for real `model.infer` provider calls without adding official provider SDK behavior.

**Architecture:** Implement scoped permission as a generic kernel permission primitive, then dogfood it through `model.infer.authority_scope.v1`. Runtime model providers may publish a small model-authority descriptor separate from `ActiveCapabilityProviderDescriptor`; providers that publish one use scoped model authority, while existing providers without one keep the current generic capability path. The first proof uses a deterministic non-network provider classified as `cloud_api`/`external_provider` so scoped denial/admission is proven without external calls.

**Tech Stack:** Python 3.14, SQLite migrations, dataclasses, unittest, ruff.

---

## Scope

Implement:

- `model.infer.authority_scope.v1` validation and digesting;
- generic scoped permission grant domain objects;
- SQLite projection table for current scoped grants;
- scoped grant/revoke service with metadata-only durable events;
- runtime registration of model inference provider authority descriptors;
- model-specific invocation preparation that uses scoped grants for providers
  declaring model authority;
- focused architecture guards.

Do not implement:

- OpenAI, Anthropic, Gemini, Ollama, or other SDK calls;
- HTTP routes;
- CLI parser commands;
- Web Shell behavior;
- model catalogs, model defaults, model families, model roles, or routing
  policy;
- durable model invocation events, streaming, cancellation, retries, cost
  ledgers, or provider request/response persistence.

## File Structure

Create:

- `branespace/kernel/domain/scoped_permissions.py`
  Generic scoped grant records, lifecycle constants, exact key validation, and
  scoped event payload parsing.

- `branespace/kernel/domain/model_inference_authority.py`
  Closed `model.infer.authority_scope.v1` validation, provider/data-egress enum
  checks, and deterministic `sha256:` scope digesting.

- `branespace/kernel/ports/scoped_permissions.py`
  Protocol for scoped grant stores.

- `branespace/kernel/services/permissions/scoped_grants.py`
  Event-first grant/revoke service mirroring `PermissionGrantService`.

- `branespace/data_layer/sqlite/migrations/0007_scoped_permission_grants.sql`
  Current scoped grant projection table and lifecycle triggers.

- `branespace/data_layer/sqlite/permissions/scoped_store.py`
  SQLite scoped grant projection store and read helpers.

- `branespace/app/services/model_inference/authority.py`
  Runtime model authority lookup, scope derivation from selected provider and
  validated request payload, scoped grant lookup, and sanitized denial reasons.

- `tests/test_model_inference_authority.py`
  Domain tests for `model.infer.authority_scope.v1`.

- `tests/test_scoped_permission_grants_sqlite.py`
  SQLite store and migration tests.

- `tests/test_scoped_permission_grant_service.py`
  Kernel service tests with fakes.

- `tests/test_model_inference_scoped_authority.py`
  End-to-end non-network provider proof.

Modify:

- `branespace/app/services/plugin_runtime/dtos.py`
  Add `ModelInferenceProviderAuthorityDescriptor`.

- `branespace/app/services/plugin_runtime/commands.py`
  Add `RuntimeRegistrationContext.declare_model_inference_authority(...)`,
  carry descriptors through loading, and keep active provider descriptors
  unchanged.

- `branespace/app/services/model_inference/commands.py`
  Validate request payload before generic preparation, then use a model-specific
  preparation path when the selected provider declares model authority.

- `branespace/app/services/model_inference/__init__.py`
  Export only stable model inference command functions; keep new authority
  helpers internal unless tests need direct imports.

- `branespace/data_layer/sqlite/permissions/__init__.py`
  Keep empty unless existing package exports require an update.

- `branespace/kernel/services/permissions/__init__.py`
  Export scoped service classes if current package style expects service
  exports.

- `tests/test_database.py`
  Add the `scoped_permission_grants` table to expected initialized schema.

- `tests/test_architecture.py`
  Add ADR-079 guards for descriptor minimality, absence of HTTP scoped-grant
  mutation routes, and absence of provider SDK imports in provider plugin
  source.

## Task 1: Add Authority Scope Domain Objects

**Files:**
- Create: `branespace/kernel/domain/model_inference_authority.py`
- Create: `branespace/kernel/domain/scoped_permissions.py`
- Test: `tests/test_model_inference_authority.py`
- Test: `tests/test_scoped_permission_grant_service.py`

- [ ] **Step 1: Write failing model authority tests**

Add this to `tests/test_model_inference_authority.py`:

```python
from __future__ import annotations

import unittest

from branespace.kernel.domain.model_inference_authority import (
    MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
    ModelInferenceAuthorityScope,
    ModelInferenceAuthorityValidationError,
    model_inference_authority_scope_digest,
)


class ModelInferenceAuthorityScopeTests(unittest.TestCase):
    def test_scope_digest_is_stable_for_equivalent_objects(self) -> None:
        original = ModelInferenceAuthorityScope.from_parts(
            provider_id="ai.branespace.provider.openai.default",
            provider_plugin_id="ai.branespace.provider.openai",
            provider_class="cloud_api",
            model_id="gpt-4.1-mini",
            data_egress_class="external_provider",
            connection_type_id="ai.branespace.provider.openai.connection.account",
        )
        equivalent_payload = {
            "schema_version": 1,
            "connection": {
                "connection_type_id": "ai.branespace.provider.openai.connection.account",
            },
            "data_egress": {"class": "external_provider"},
            "model": {"model_id": "gpt-4.1-mini"},
            "provider": {
                "provider_class": "cloud_api",
                "provider_id": "ai.branespace.provider.openai.default",
                "provider_plugin_id": "ai.branespace.provider.openai",
            },
        }
        equivalent = ModelInferenceAuthorityScope.from_payload(equivalent_payload)

        self.assertEqual(original.schema_id, MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID)
        self.assertEqual(original.payload, equivalent.payload)
        self.assertEqual(
            model_inference_authority_scope_digest(original),
            model_inference_authority_scope_digest(equivalent),
        )
        self.assertTrue(model_inference_authority_scope_digest(original).startswith("sha256:"))

    def test_scope_rejects_unknown_fields_and_unsupported_classes(self) -> None:
        valid = ModelInferenceAuthorityScope.from_parts(
            provider_id="provider.default",
            provider_plugin_id="provider.plugin",
            provider_class="cloud_api",
            model_id="model-1",
            data_egress_class="external_provider",
            connection_type_id=None,
        ).payload
        invalid_payloads = (
            valid | {"extra": True},
            valid | {"provider": valid["provider"] | {"extra": True}},
            valid | {"provider": valid["provider"] | {"provider_class": "unknown"}},
            valid | {"data_egress": {"class": "unknown"}},
            valid | {"model": {"model_id": " padded "}},
            valid | {"connection": {"connection_type_id": " padded "}},
        )

        for payload in invalid_payloads:
            with self.subTest(payload=payload), self.assertRaises(
                ModelInferenceAuthorityValidationError
            ):
                ModelInferenceAuthorityScope.from_payload(payload)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the failing authority tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_model_inference_authority -v
```

Expected: FAIL with `ModuleNotFoundError` for
`branespace.kernel.domain.model_inference_authority`.

- [ ] **Step 3: Implement `model.infer.authority_scope.v1`**

Create `branespace/kernel/domain/model_inference_authority.py`:

```python
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)

MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID = "model.infer.authority_scope.v1"
MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_VERSION = 1

MODEL_INFER_PROVIDER_CLASSES = frozenset(
    ("deterministic_test", "cloud_api", "local_runtime", "user_owned_remote_runtime")
)
MODEL_INFER_DATA_EGRESS_CLASSES = frozenset(
    ("none", "external_provider", "local_process", "local_network", "user_owned_remote")
)

_SCOPE_FIELDS = frozenset(("schema_version", "provider", "model", "data_egress", "connection"))
_PROVIDER_FIELDS = frozenset(("provider_id", "provider_plugin_id", "provider_class"))
_MODEL_FIELDS = frozenset(("model_id",))
_DATA_EGRESS_FIELDS = frozenset(("class",))
_CONNECTION_FIELDS = frozenset(("connection_type_id",))


class ModelInferenceAuthorityValidationError(ValueError):
    """Raised when model inference authority scope data is invalid."""


@dataclass(frozen=True)
class ModelInferenceAuthorityScope:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_model_infer_authority_scope(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> ModelInferenceAuthorityScope:
        return cls(payload)

    @classmethod
    def from_parts(
        cls,
        *,
        provider_id: str,
        provider_plugin_id: str,
        provider_class: str,
        model_id: str,
        data_egress_class: str,
        connection_type_id: str | None,
    ) -> ModelInferenceAuthorityScope:
        return cls(
            {
                "schema_version": MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_VERSION,
                "provider": {
                    "provider_id": provider_id,
                    "provider_plugin_id": provider_plugin_id,
                    "provider_class": provider_class,
                },
                "model": {"model_id": model_id},
                "data_egress": {"class": data_egress_class},
                "connection": {"connection_type_id": connection_type_id},
            }
        )

    @property
    def schema_id(self) -> str:
        return MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID

    @property
    def digest(self) -> str:
        return model_inference_authority_scope_digest(self)


def validate_model_infer_authority_scope(payload: Any) -> Mapping[str, Any]:
    scope = _json_object(payload, "authority scope")
    _require_exact_fields(scope, _SCOPE_FIELDS, "authority scope")
    if scope["schema_version"] != MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_VERSION:
        raise ModelInferenceAuthorityValidationError("authority scope schema_version is unsupported.")
    provider = _json_object(scope["provider"], "authority provider")
    _require_exact_fields(provider, _PROVIDER_FIELDS, "authority provider")
    _require_class(provider["provider_class"], MODEL_INFER_PROVIDER_CLASSES, "provider_class")
    _require_text(provider["provider_id"], "provider_id")
    _require_text(provider["provider_plugin_id"], "provider_plugin_id")
    model = _json_object(scope["model"], "authority model")
    _require_exact_fields(model, _MODEL_FIELDS, "authority model")
    _require_text(model["model_id"], "model_id")
    data_egress = _json_object(scope["data_egress"], "authority data_egress")
    _require_exact_fields(data_egress, _DATA_EGRESS_FIELDS, "authority data_egress")
    _require_class(data_egress["class"], MODEL_INFER_DATA_EGRESS_CLASSES, "data_egress.class")
    connection = _json_object(scope["connection"], "authority connection")
    _require_exact_fields(connection, _CONNECTION_FIELDS, "authority connection")
    connection_type_id = connection["connection_type_id"]
    if connection_type_id is not None:
        _require_text(connection_type_id, "connection_type_id")
    return freeze_json_like(scope)


def model_inference_authority_scope_digest(scope: ModelInferenceAuthorityScope) -> str:
    payload = json.dumps(scope.payload, allow_nan=False, separators=(",", ":"), sort_keys=True)
    return f"sha256:{hashlib.sha256(payload.encode('utf-8')).hexdigest()}"


def _json_object(value: Any, field_name: str) -> Mapping[str, Any]:
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise ModelInferenceAuthorityValidationError(f"{field_name} must be JSON-compatible.") from exc
    if not isinstance(compatible, Mapping):
        raise ModelInferenceAuthorityValidationError(f"{field_name} must be a JSON object.")
    return compatible


def _require_exact_fields(
    value: Mapping[str, Any],
    fields: frozenset[str],
    field_name: str,
) -> None:
    if set(value) != fields:
        raise ModelInferenceAuthorityValidationError(f"{field_name} fields are invalid.")


def _require_text(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or value != value.strip() or not value:
        raise ModelInferenceAuthorityValidationError(f"{field_name} must not be empty or padded.")
    return value


def _require_class(value: Any, accepted: frozenset[str], field_name: str) -> str:
    text = _require_text(value, field_name)
    if text not in accepted:
        raise ModelInferenceAuthorityValidationError(f"{field_name} is unsupported.")
    return text
```

- [ ] **Step 4: Run the authority tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_model_inference_authority -v
```

Expected: PASS.

- [ ] **Step 5: Add generic scoped permission domain tests**

Append these tests to `tests/test_scoped_permission_grant_service.py` before
service tests are added in Task 3:

```python
from __future__ import annotations

import unittest

from branespace.kernel.domain.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
    ScopedPermissionGrantStatus,
    ScopedPermissionValidationError,
)
from branespace.kernel.domain.permissions import RiskClass


class ScopedPermissionGrantRecordDomainTests(unittest.TestCase):
    def test_scoped_grant_rejects_invalid_digest(self) -> None:
        with self.assertRaises(ScopedPermissionValidationError):
            ScopedPermissionGrant(
                caller_plugin_id="core.chat",
                capability_name="model.infer",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id="model.infer.authority_scope.v1",
                authority_scope_digest="sha256:" + "g" * 64,
            )

    def test_active_scoped_record_rejects_revoke_metadata(self) -> None:
        with self.assertRaises(ScopedPermissionValidationError):
            ScopedPermissionGrantRecord(
                caller_plugin_id="core.chat",
                capability_name="model.infer",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id="model.infer.authority_scope.v1",
                authority_scope={"schema_version": 1},
                authority_scope_digest="sha256:" + "a" * 64,
                granted_by="grant-user",
                granted_at="2026-07-03T00:00:00.000Z",
                status=ScopedPermissionGrantStatus.ACTIVE,
                revoked_by="revoke-user",
                revoked_at=None,
            )

    def test_revoked_scoped_record_to_grant_fails(self) -> None:
        record = ScopedPermissionGrantRecord(
            caller_plugin_id="core.chat",
            capability_name="model.infer",
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id="model.infer.authority_scope.v1",
            authority_scope={"schema_version": 1},
            authority_scope_digest="sha256:" + "a" * 64,
            granted_by="grant-user",
            granted_at="2026-07-03T00:00:00.000Z",
            status=ScopedPermissionGrantStatus.REVOKED,
            revoked_by="revoke-user",
            revoked_at="2026-07-03T00:00:01.000Z",
        )

        with self.assertRaises(ScopedPermissionValidationError):
            record.to_grant()
```

- [ ] **Step 6: Run the failing scoped domain tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_scoped_permission_grant_service -v
```

Expected: FAIL with `ModuleNotFoundError` for
`branespace.kernel.domain.scoped_permissions`.

- [ ] **Step 7: Implement generic scoped permission domain**

Create `branespace/kernel/domain/scoped_permissions.py`:

```python
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from branespace.kernel.domain.json_values import freeze_json_like, to_json_compatible
from branespace.kernel.domain.permissions import RiskClass, require_non_empty, validate_risk_class

SCOPED_PERMISSION_EVENT_SOURCE = "kernel.permissions"
SCOPED_PERMISSION_GRANTED_EVENT_TYPE = "kernel.permission.scoped_granted"
SCOPED_PERMISSION_REVOKED_EVENT_TYPE = "kernel.permission.scoped_revoked"
SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")


class ScopedPermissionGrantStatus(StrEnum):
    ACTIVE = "active"
    REVOKED = "revoked"


class ScopedPermissionValidationError(ValueError):
    """Raised when scoped permission data violates invariants."""


@dataclass(frozen=True)
class ScopedPermissionGrant:
    caller_plugin_id: str
    capability_name: str
    risk_class: RiskClass
    authority_scope_schema_id: str
    authority_scope_digest: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "caller_plugin_id", require_non_empty("caller_plugin_id", self.caller_plugin_id))
        object.__setattr__(self, "capability_name", require_non_empty("capability_name", self.capability_name))
        object.__setattr__(self, "risk_class", validate_risk_class(self.risk_class))
        object.__setattr__(
            self,
            "authority_scope_schema_id",
            require_non_empty("authority_scope_schema_id", self.authority_scope_schema_id),
        )
        object.__setattr__(
            self,
            "authority_scope_digest",
            validate_scope_digest(self.authority_scope_digest),
        )


@dataclass(frozen=True)
class ScopedPermissionGrantRecord:
    caller_plugin_id: str
    capability_name: str
    risk_class: RiskClass
    authority_scope_schema_id: str
    authority_scope: Mapping[str, Any]
    authority_scope_digest: str
    granted_by: str | None
    granted_at: str
    status: ScopedPermissionGrantStatus = ScopedPermissionGrantStatus.ACTIVE
    revoked_by: str | None = None
    revoked_at: str | None = None

    def __post_init__(self) -> None:
        grant = ScopedPermissionGrant(
            caller_plugin_id=self.caller_plugin_id,
            capability_name=self.capability_name,
            risk_class=self.risk_class,
            authority_scope_schema_id=self.authority_scope_schema_id,
            authority_scope_digest=self.authority_scope_digest,
        )
        object.__setattr__(self, "caller_plugin_id", grant.caller_plugin_id)
        object.__setattr__(self, "capability_name", grant.capability_name)
        object.__setattr__(self, "risk_class", grant.risk_class)
        object.__setattr__(self, "authority_scope_schema_id", grant.authority_scope_schema_id)
        object.__setattr__(self, "authority_scope_digest", grant.authority_scope_digest)
        object.__setattr__(self, "authority_scope", freeze_json_like(to_json_compatible(self.authority_scope)))
        if self.granted_by is not None:
            require_non_empty("granted_by", self.granted_by)
        require_non_empty("granted_at", self.granted_at)
        object.__setattr__(self, "status", validate_scoped_grant_status(self.status))
        if self.revoked_by is not None:
            require_non_empty("revoked_by", self.revoked_by)
        if self.revoked_at is not None:
            require_non_empty("revoked_at", self.revoked_at)
        if self.status is ScopedPermissionGrantStatus.ACTIVE and (
            self.revoked_by is not None or self.revoked_at is not None
        ):
            raise ScopedPermissionValidationError(
                "active scoped permission grants must not have revoke metadata."
            )
        if self.status is ScopedPermissionGrantStatus.REVOKED and self.revoked_at is None:
            raise ScopedPermissionValidationError("revoked scoped permission grants require revoked_at.")

    def to_grant(self) -> ScopedPermissionGrant:
        if self.status is not ScopedPermissionGrantStatus.ACTIVE:
            raise ScopedPermissionValidationError("revoked scoped permission grants are not effective.")
        return ScopedPermissionGrant(
            caller_plugin_id=self.caller_plugin_id,
            capability_name=self.capability_name,
            risk_class=self.risk_class,
            authority_scope_schema_id=self.authority_scope_schema_id,
            authority_scope_digest=self.authority_scope_digest,
        )


def validate_scope_digest(value: Any) -> str:
    if not isinstance(value, str):
        raise ScopedPermissionValidationError("authority_scope_digest must be a string.")
    if SHA256_DIGEST_PATTERN.fullmatch(value) is None:
        raise ScopedPermissionValidationError(
            "authority_scope_digest must use sha256: plus 64 lowercase hex chars."
        )
    return value


def validate_scoped_grant_status(value: ScopedPermissionGrantStatus | str) -> ScopedPermissionGrantStatus:
    if isinstance(value, ScopedPermissionGrantStatus):
        return value
    if isinstance(value, str):
        try:
            return ScopedPermissionGrantStatus(value)
        except ValueError as exc:
            raise ScopedPermissionValidationError("scoped permission grant status is not supported.") from exc
    raise ScopedPermissionValidationError("scoped permission grant status must be a string.")
```

- [ ] **Step 8: Run domain tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_model_inference_authority tests.test_scoped_permission_grant_service -v
```

Expected: PASS for the domain tests present so far.

- [ ] **Step 9: Commit Task 1**

```bash
git add branespace/kernel/domain/model_inference_authority.py branespace/kernel/domain/scoped_permissions.py tests/test_model_inference_authority.py tests/test_scoped_permission_grant_service.py
git commit -m "Add model inference authority domain"
```

## Task 2: Add SQLite Scoped Grant Projection

**Files:**
- Create: `branespace/data_layer/sqlite/migrations/0007_scoped_permission_grants.sql`
- Create: `branespace/data_layer/sqlite/permissions/scoped_store.py`
- Modify: `tests/test_database.py`
- Test: `tests/test_scoped_permission_grants_sqlite.py`

- [ ] **Step 1: Write failing SQLite tests**

Create `tests/test_scoped_permission_grants_sqlite.py`:

```python
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
    read_scoped_permission_grants,
)
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.domain.scoped_permissions import ScopedPermissionGrantStatus

DIGEST = "sha256:" + "a" * 64
SCOPE = {"schema_version": 1, "provider": {"provider_id": "provider.default"}}


class ScopedPermissionGrantSQLiteTests(unittest.TestCase):
    def test_scoped_grant_round_trip_and_revoke(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLiteScopedPermissionGrantStore(connection)
                granted = store.grant(
                    caller_plugin_id="core.chat",
                    capability_name="model.infer",
                    risk_class=RiskClass.HIGH,
                    authority_scope_schema_id="model.infer.authority_scope.v1",
                    authority_scope=SCOPE,
                    authority_scope_digest=DIGEST,
                    granted_by="user",
                )
                revoked = store.revoke(
                    caller_plugin_id="core.chat",
                    capability_name="model.infer",
                    risk_class=RiskClass.HIGH,
                    authority_scope_schema_id="model.infer.authority_scope.v1",
                    authority_scope_digest=DIGEST,
                    revoked_by="user",
                )
                retained = store.list_grants()
                active = store.list_active_grants()

        self.assertEqual(granted.authority_scope_digest, DIGEST)
        self.assertIs(revoked.status, ScopedPermissionGrantStatus.REVOKED)
        self.assertEqual(len(retained), 1)
        self.assertEqual(active, ())

    def test_read_scoped_grants_filters_by_scope_digest(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                SQLiteScopedPermissionGrantStore(connection).grant(
                    caller_plugin_id="core.chat",
                    capability_name="model.infer",
                    risk_class=RiskClass.HIGH,
                    authority_scope_schema_id="model.infer.authority_scope.v1",
                    authority_scope=SCOPE,
                    authority_scope_digest=DIGEST,
                    granted_by="user",
                )

            records = read_scoped_permission_grants(
                database_path(app_home),
                caller_plugin_id="core.chat",
                capability_name="model.infer",
                authority_scope_schema_id="model.infer.authority_scope.v1",
                authority_scope_digest=DIGEST,
                status=ScopedPermissionGrantStatus.ACTIVE,
            )

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].caller_plugin_id, "core.chat")

    def test_scoped_grant_schema_rejects_invalid_direct_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                with self.assertRaises(sqlite3.IntegrityError):
                    connection.execute(
                        """
                        INSERT INTO scoped_permission_grants (
                            caller_plugin_id,
                            capability_name,
                            risk_class,
                            authority_scope_schema_id,
                            authority_scope_json,
                            authority_scope_digest,
                            granted_by,
                            status
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            "core.chat",
                            "model.infer",
                            "high",
                            "model.infer.authority_scope.v1",
                            "{}",
                            "sha256:" + "g" * 64,
                            "user",
                            "active",
                        ),
                    )


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run failing SQLite tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_scoped_permission_grants_sqlite -v
```

Expected: FAIL with `ModuleNotFoundError` for
`branespace.data_layer.sqlite.permissions.scoped_store`.

- [ ] **Step 3: Add migration**

Create `branespace/data_layer/sqlite/migrations/0007_scoped_permission_grants.sql`:

```sql
CREATE TABLE scoped_permission_grants (
    caller_plugin_id TEXT NOT NULL CHECK (
        length(trim(caller_plugin_id)) > 0
        AND caller_plugin_id = trim(caller_plugin_id)
    ),
    capability_name TEXT NOT NULL CHECK (
        length(trim(capability_name)) > 0
        AND capability_name = trim(capability_name)
    ),
    risk_class TEXT NOT NULL CHECK (
        risk_class IN (
            'low',
            'medium',
            'high',
            'critical',
            'physical.observe',
            'physical.simulate',
            'physical.actuate',
            'physical.emergency_stop'
        )
    ),
    authority_scope_schema_id TEXT NOT NULL CHECK (
        length(trim(authority_scope_schema_id)) > 0
        AND authority_scope_schema_id = trim(authority_scope_schema_id)
    ),
    authority_scope_json TEXT NOT NULL CHECK (
        json_valid(authority_scope_json)
    ),
    authority_scope_digest TEXT NOT NULL CHECK (
        typeof(authority_scope_digest) = 'text'
        AND length(authority_scope_digest) = 71
        AND substr(authority_scope_digest, 1, 7) = 'sha256:'
        AND substr(authority_scope_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    granted_by TEXT CHECK (
        granted_by IS NULL
        OR (
            typeof(granted_by) = 'text'
            AND length(granted_by) > 0
            AND granted_by = trim(granted_by)
        )
    ),
    granted_at TEXT NOT NULL CHECK (
        length(trim(granted_at)) > 0
        AND granted_at = trim(granted_at)
    )
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    status TEXT NOT NULL
        DEFAULT 'active'
        CHECK (status IN ('active', 'revoked')),
    revoked_by TEXT CHECK (
        revoked_by IS NULL
        OR (
            typeof(revoked_by) = 'text'
            AND length(revoked_by) > 0
            AND revoked_by = trim(revoked_by)
        )
    ),
    revoked_at TEXT CHECK (
        revoked_at IS NULL
        OR (
            typeof(revoked_at) = 'text'
            AND length(revoked_at) > 0
            AND revoked_at = trim(revoked_at)
        )
    ),
    PRIMARY KEY (
        caller_plugin_id,
        capability_name,
        risk_class,
        authority_scope_schema_id,
        authority_scope_digest
    )
);

CREATE INDEX scoped_permission_grants_status_idx
ON scoped_permission_grants (
    status,
    capability_name,
    risk_class,
    authority_scope_schema_id,
    authority_scope_digest
);

CREATE TRIGGER scoped_permission_grants_lifecycle_insert_check
BEFORE INSERT ON scoped_permission_grants
WHEN (
    NEW.status = 'active'
    AND (NEW.revoked_by IS NOT NULL OR NEW.revoked_at IS NOT NULL)
) OR (
    NEW.status = 'revoked'
    AND NEW.revoked_at IS NULL
)
BEGIN
    SELECT RAISE(ABORT, 'invalid scoped permission grant lifecycle state');
END;

CREATE TRIGGER scoped_permission_grants_lifecycle_update_check
BEFORE UPDATE ON scoped_permission_grants
WHEN (
    NEW.status = 'active'
    AND (NEW.revoked_by IS NOT NULL OR NEW.revoked_at IS NOT NULL)
) OR (
    NEW.status = 'revoked'
    AND NEW.revoked_at IS NULL
)
BEGIN
    SELECT RAISE(ABORT, 'invalid scoped permission grant lifecycle state');
END;
```

- [ ] **Step 4: Implement SQLite scoped store**

Create `branespace/data_layer/sqlite/permissions/scoped_store.py` using the
existing `permissions/store.py` style. The file must include these public
symbols:

```python
SCOPED_PERMISSION_GRANTS_TABLE = "scoped_permission_grants"

class ScopedPermissionGrantReadError(RuntimeError):
    """Raised when persisted scoped permission grants cannot be read safely."""

class SQLiteScopedPermissionGrantStore:
    def grant(...) -> ScopedPermissionGrantRecord: ...
    def revoke(...) -> ScopedPermissionGrantRecord: ...
    def get(...) -> ScopedPermissionGrantRecord | None: ...
    def list_grants(self) -> tuple[ScopedPermissionGrantRecord, ...]: ...
    def list_active_grants(self) -> tuple[ScopedPermissionGrantRecord, ...]: ...

def read_scoped_permission_grants(...) -> tuple[ScopedPermissionGrantRecord, ...]: ...
```

Use `branespace.data_layer.sqlite.serialization.json_codec.encode_canonical_json`
when writing `authority_scope_json`, and use
`branespace.data_layer.sqlite.serialization.json_codec.decode_json` when
reading rows. Catch `JsonCodecError` alongside `sqlite3.Error` and
`ScopedPermissionValidationError`, then wrap it in
`ScopedPermissionGrantReadError` for read helpers.

- [ ] **Step 5: Update database schema expectation**

In `tests/test_database.py`, add `"scoped_permission_grants"` to the table set
inside `test_initialize_database_creates_kernel_schema`.

- [ ] **Step 6: Run SQLite tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_database tests.test_scoped_permission_grants_sqlite -v
```

Expected: PASS.

- [ ] **Step 7: Commit Task 2**

```bash
git add branespace/data_layer/sqlite/migrations/0007_scoped_permission_grants.sql branespace/data_layer/sqlite/permissions/scoped_store.py tests/test_database.py tests/test_scoped_permission_grants_sqlite.py
git commit -m "Add scoped permission grant projection"
```

## Task 3: Add Scoped Grant Service

**Files:**
- Create: `branespace/kernel/ports/scoped_permissions.py`
- Create: `branespace/kernel/services/permissions/scoped_grants.py`
- Modify: `tests/test_scoped_permission_grant_service.py`

- [ ] **Step 1: Add failing service tests**

Append to `tests/test_scoped_permission_grant_service.py`:

```python
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from branespace.kernel.domain.events import Event
from branespace.kernel.domain.scoped_permissions import (
    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
    SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService


class ScopedPermissionGrantServiceTests(unittest.TestCase):
    def test_grant_appends_scoped_event_once(self) -> None:
        store = FakeScopedPermissionGrantStore()
        events = FakeEventAppender()
        service = ScopedPermissionGrantService(
            grants=store,
            events=events,
            transactions=FakeTransactionManager(),
        )

        scope = {"schema_version": 1}
        first = service.grant(
            caller_plugin_id="core.chat",
            capability_name="model.infer",
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id="model.infer.authority_scope.v1",
            authority_scope=scope,
            authority_scope_digest="sha256:" + "a" * 64,
            actor_id="user",
        )
        second = service.grant(
            caller_plugin_id="core.chat",
            capability_name="model.infer",
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id="model.infer.authority_scope.v1",
            authority_scope=scope,
            authority_scope_digest="sha256:" + "a" * 64,
            actor_id="user",
        )

        self.assertEqual(first, second)
        self.assertEqual([event["event_type"] for event in events.appended], [SCOPED_PERMISSION_GRANTED_EVENT_TYPE])
        self.assertEqual(
            events.appended[0]["payload"],
            {
                "caller_plugin_id": "core.chat",
                "capability_name": "model.infer",
                "risk_class": "high",
                "authority_scope_schema_id": "model.infer.authority_scope.v1",
                "authority_scope": scope,
                "authority_scope_digest": "sha256:" + "a" * 64,
            },
        )

    def test_revoke_active_scoped_grant_appends_event_once(self) -> None:
        store = FakeScopedPermissionGrantStore()
        events = FakeEventAppender()
        service = ScopedPermissionGrantService(
            grants=store,
            events=events,
            transactions=FakeTransactionManager(),
        )
        scope = {"schema_version": 1}

        service.grant(
            caller_plugin_id="core.chat",
            capability_name="model.infer",
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id="model.infer.authority_scope.v1",
            authority_scope=scope,
            authority_scope_digest="sha256:" + "a" * 64,
            actor_id="grant-user",
        )
        first = service.revoke(
            caller_plugin_id="core.chat",
            capability_name="model.infer",
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id="model.infer.authority_scope.v1",
            authority_scope_digest="sha256:" + "a" * 64,
            actor_id="revoke-user",
        )
        second = service.revoke(
            caller_plugin_id="core.chat",
            capability_name="model.infer",
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id="model.infer.authority_scope.v1",
            authority_scope_digest="sha256:" + "a" * 64,
            actor_id="revoke-user",
        )

        self.assertTrue(first.grant_found)
        self.assertFalse(first.already_revoked)
        self.assertTrue(second.already_revoked)
        self.assertEqual(
            [event["event_type"] for event in events.appended],
            [SCOPED_PERMISSION_GRANTED_EVENT_TYPE, SCOPED_PERMISSION_REVOKED_EVENT_TYPE],
        )
```

Also add fake store/event/transaction helpers that mirror
`tests/test_permission_grant_service.py`, but key records by:

```python
(caller_plugin_id, capability_name, risk_class, authority_scope_schema_id, authority_scope_digest)
```

- [ ] **Step 2: Run failing service tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_scoped_permission_grant_service -v
```

Expected: FAIL with `ModuleNotFoundError` for
`branespace.kernel.services.permissions.scoped_grants`.

- [ ] **Step 3: Add scoped store port**

Create `branespace/kernel/ports/scoped_permissions.py`:

```python
from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.domain.scoped_permissions import ScopedPermissionGrantRecord


class ScopedPermissionGrantStore(Protocol):
    def grant(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
        authority_scope_schema_id: str,
        authority_scope: Mapping[str, Any],
        authority_scope_digest: str,
        granted_by: str | None,
    ) -> ScopedPermissionGrantRecord: ...

    def revoke(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
        authority_scope_schema_id: str,
        authority_scope_digest: str,
        revoked_by: str | None,
    ) -> ScopedPermissionGrantRecord: ...

    def get(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
        authority_scope_schema_id: str,
        authority_scope_digest: str,
    ) -> ScopedPermissionGrantRecord | None: ...
```

- [ ] **Step 4: Implement scoped grant service**

Create `branespace/kernel/services/permissions/scoped_grants.py`. Mirror
`PermissionGrantService` and use these event constants from
`scoped_permissions.py`:

```python
SCOPED_PERMISSION_GRANTED_EVENT_TYPE
SCOPED_PERMISSION_REVOKED_EVENT_TYPE
SCOPED_PERMISSION_EVENT_SOURCE
```

The grant event payload must be exactly:

```python
{
    "caller_plugin_id": record.caller_plugin_id,
    "capability_name": record.capability_name,
    "risk_class": record.risk_class.value,
    "authority_scope_schema_id": record.authority_scope_schema_id,
    "authority_scope": record.authority_scope,
    "authority_scope_digest": record.authority_scope_digest,
}
```

The revoke event payload must use the same keys from the revoked record.

- [ ] **Step 5: Run service tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_scoped_permission_grant_service -v
```

Expected: PASS.

- [ ] **Step 6: Commit Task 3**

```bash
git add branespace/kernel/ports/scoped_permissions.py branespace/kernel/services/permissions/scoped_grants.py tests/test_scoped_permission_grant_service.py
git commit -m "Add scoped permission grant service"
```

## Task 4: Add Runtime Model Authority Declarations

**Files:**
- Modify: `branespace/app/services/plugin_runtime/dtos.py`
- Modify: `branespace/app/services/plugin_runtime/commands.py`
- Test: `tests/test_plugin_runtime_loading.py`

- [ ] **Step 1: Write failing runtime declaration test**

Add a test to `tests/test_plugin_runtime_loading.py` that creates a runtime
provider fixture with:

```python
def register(context):
    context.provide_capability(
        provider_id="ai.branespace.fixture.scoped_model_provider.default",
        capability_name="model.infer",
        risk_class="high",
        handler=handle,
    )
    context.declare_model_inference_authority(
        provider_id="ai.branespace.fixture.scoped_model_provider.default",
        provider_class="cloud_api",
        data_egress_class="external_provider",
        connection_type_id="ai.branespace.provider.openai.connection.account",
    )
```

Assert:

```python
self.assertEqual(len(result.model_inference_authorities), 1)
self.assertEqual(
    result.model_inference_authorities[0].provider_plugin_id,
    "ai.branespace.fixture.scoped_model_provider",
)
self.assertEqual(result.model_inference_authorities[0].provider_class, "cloud_api")
```

- [ ] **Step 2: Run failing runtime declaration test**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_runtime_loading -v
```

Expected: FAIL because `RuntimeRegistrationContext` has no
`declare_model_inference_authority`.

- [ ] **Step 3: Add runtime authority descriptor**

In `branespace/app/services/plugin_runtime/dtos.py`, add:

```python
@dataclass(frozen=True)
class ModelInferenceProviderAuthorityDescriptor:
    provider_id: str
    provider_plugin_id: str
    provider_class: str
    data_egress_class: str
    connection_type_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "provider_id", require_non_empty("provider_id", self.provider_id))
        object.__setattr__(
            self,
            "provider_plugin_id",
            require_non_empty("provider_plugin_id", self.provider_plugin_id),
        )
        object.__setattr__(self, "provider_class", require_non_empty("provider_class", self.provider_class))
        object.__setattr__(
            self,
            "data_egress_class",
            require_non_empty("data_egress_class", self.data_egress_class),
        )
        if self.connection_type_id is not None:
            object.__setattr__(
                self,
                "connection_type_id",
                require_non_empty("connection_type_id", self.connection_type_id),
            )
```

Keep this descriptor out of `ActiveCapabilityProviderDescriptor`.

- [ ] **Step 4: Carry runtime authorities through loading**

In `branespace/app/services/plugin_runtime/commands.py`:

- add `_model_inference_authorities` to `RuntimeRegistrationContext`;
- add a `model_inference_authorities` property;
- add `declare_model_inference_authority(...)`;
- validate that the provider id has already been registered by the same
  context before accepting the declaration;
- add `model_inference_authorities` to `RuntimeContribution` and
  `PluginRuntimeLoadingResult`.

The declaration method should have this signature:

```python
def declare_model_inference_authority(
    self,
    *,
    provider_id: str,
    provider_class: str,
    data_egress_class: str,
    connection_type_id: str | None = None,
) -> None:
```

Validation should reject duplicate declarations for the same provider id.

- [ ] **Step 5: Run runtime tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_runtime_loading -v
```

Expected: PASS.

- [ ] **Step 6: Commit Task 4**

```bash
git add branespace/app/services/plugin_runtime/dtos.py branespace/app/services/plugin_runtime/commands.py tests/test_plugin_runtime_loading.py
git commit -m "Register model inference authority descriptors"
```

## Task 5: Enforce Scoped Authority For Declared Model Providers

**Files:**
- Create: `branespace/app/services/model_inference/authority.py`
- Modify: `branespace/app/services/model_inference/commands.py`
- Modify: `tests/test_model_inference_invocation.py`
- Test: `tests/test_model_inference_scoped_authority.py`

- [ ] **Step 1: Write failing scoped invocation tests**

Create `tests/test_model_inference_scoped_authority.py` with three cases:

1. A scoped `cloud_api`/`external_provider` fixture with only the old generic
   high-risk grant is denied before handler execution.
2. The same fixture with a scoped grant for the wrong model id is denied before
   handler execution.
3. The same fixture with a scoped grant for the exact selected provider,
   provider plugin, model id, egress class, and connection type succeeds
   without a separate generic high-risk grant.

Use the existing `tests.test_model_inference_invocation.model_request` helper
and create a fixture provider whose handler writes a call log. The handler must
not perform network I/O.

The success assertion must include:

```python
self.assertEqual(traced.invocation_result.invocation_state, "succeeded")
self.assertEqual(call_log_path.read_text(encoding="utf-8"), "called\n")
```

The denial assertions must include:

```python
self.assertEqual(traced.invocation_result.invocation_state, "admission_denied")
self.assertEqual(traced.invocation_result.invocation_reason, "scoped model authority grant required")
self.assertFalse(call_log_path.exists())
```

- [ ] **Step 2: Run failing scoped invocation tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_model_inference_scoped_authority -v
```

Expected: FAIL because scoped model authority is not enforced.

- [ ] **Step 3: Add model authority admission helper**

Create `branespace/app/services/model_inference/authority.py` with:

```python
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from branespace.app.services.plugin_runtime import ModelInferenceProviderAuthorityDescriptor
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.permissions.scoped_store import read_scoped_permission_grants
from branespace.kernel.domain.model_inference import ModelInferenceRequest
from branespace.kernel.domain.model_inference_authority import (
    ModelInferenceAuthorityScope,
)
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.domain.scoped_permissions import ScopedPermissionGrantStatus

SCOPED_MODEL_AUTHORITY_REQUIRED_REASON = "scoped model authority grant required"
MODEL_AUTHORITY_SCOPE_UNAVAILABLE_REASON = "model authority scope unavailable"
SELECTED_MODEL_ID_REQUIRED_REASON = "selected model id is required"


@dataclass(frozen=True)
class ModelInferenceAuthorityDecision:
    allowed: bool
    reason: str
    scope: ModelInferenceAuthorityScope | None = None


def decide_model_inference_authority(
    *,
    app_home: Path,
    caller_plugin_id: str,
    selected_provider_id: str,
    selected_provider_plugin_id: str,
    selected_risk_class: str,
    request: ModelInferenceRequest,
    authority: ModelInferenceProviderAuthorityDescriptor | None,
) -> ModelInferenceAuthorityDecision:
    if authority is None:
        return ModelInferenceAuthorityDecision(allowed=True, reason="provider has no scoped model authority declaration.")
    model_id = request.payload.get("model", {}).get("requested_model_id")
    if not isinstance(model_id, str) or model_id != model_id.strip() or not model_id:
        return ModelInferenceAuthorityDecision(allowed=False, reason=SELECTED_MODEL_ID_REQUIRED_REASON)
    scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=selected_provider_id,
        provider_plugin_id=selected_provider_plugin_id,
        provider_class=authority.provider_class,
        model_id=model_id,
        data_egress_class=authority.data_egress_class,
        connection_type_id=authority.connection_type_id,
    )
    records = read_scoped_permission_grants(
        database_path(app_home),
        caller_plugin_id=caller_plugin_id,
        capability_name="model.infer",
        authority_scope_schema_id=scope.schema_id,
        authority_scope_digest=scope.digest,
        status=ScopedPermissionGrantStatus.ACTIVE,
    )
    for record in records:
        if record.risk_class is RiskClass(selected_risk_class):
            return ModelInferenceAuthorityDecision(allowed=True, reason="scoped model authority grant matched.", scope=scope)
    return ModelInferenceAuthorityDecision(
        allowed=False,
        reason=SCOPED_MODEL_AUTHORITY_REQUIRED_REASON,
        scope=scope,
    )
```

Import `ModelInferenceProviderAuthorityDescriptor` from
`branespace.app.services.plugin_runtime` through the package export added in
Task 4. Keep denial reasons exactly as shown so tests and traces remain
stable.

- [ ] **Step 4: Add model-specific preparation path**

Modify `branespace/app/services/model_inference/commands.py` so the flow is:

```text
command admission
-> payload JSON freezing
-> ModelInferenceRequest validation
-> generic capability routing and eligibility
-> if selected provider has authority descriptor:
     scoped authority decision
   else:
     existing generic preparation result
-> provider handler invocation
-> ModelInferenceResponse validation
```

Do not require a generic high-risk grant for providers with a matching scoped
authority grant. Preserve existing behavior for providers without a model
authority descriptor so `tests/test_model_inference_invocation.py` remains
valid.

- [ ] **Step 5: Add scoped grant helper to scoped tests**

In `tests/test_model_inference_scoped_authority.py`, grant scoped authority by
opening the database and using:

```python
ScopedPermissionGrantService(
    grants=SQLiteScopedPermissionGrantStore(connection),
    events=SQLiteEventStore(connection),
    transactions=SQLiteUnitOfWork(connection),
).grant(
    caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
    capability_name=MODEL_INFER_CAPABILITY_NAME,
    risk_class=RiskClass.HIGH,
    authority_scope_schema_id=scope.schema_id,
    authority_scope=scope.payload,
    authority_scope_digest=scope.digest,
    actor_id="test-user",
)
```

Do not call `grant_permission(...)` in the success case. That proves the
scoped grant is the permission grant for the declared model provider.

- [ ] **Step 6: Run model inference tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_model_inference_invocation tests.test_model_inference_scoped_authority -v
```

Expected: PASS.

- [ ] **Step 7: Commit Task 5**

```bash
git add branespace/app/services/model_inference/authority.py branespace/app/services/model_inference/commands.py tests/test_model_inference_invocation.py tests/test_model_inference_scoped_authority.py
git commit -m "Enforce scoped model inference authority"
```

## Task 6: Add ADR-079 Architecture Guards

**Files:**
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Write guard tests**

Add tests to `tests/test_architecture.py`:

```python
def test_adr_079_active_provider_descriptor_stays_minimal(self) -> None:
    source = (PACKAGE_ROOT / "kernel" / "services" / "capabilities" / "registry.py").read_text(
        encoding="utf-8"
    )
    tree = ast.parse(source)
    descriptor = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef) and node.name == "ActiveCapabilityProviderDescriptor"
    )
    annotated = tuple(
        statement.target.id
        for statement in descriptor.body
        if isinstance(statement, ast.AnnAssign)
        if isinstance(statement.target, ast.Name)
    )
    self.assertEqual(
        annotated,
        ("provider_id", "provider_plugin_id", "capability_name", "risk_class"),
    )
```

Add a guard that scans `branespace/surfaces/http/routes` and
`branespace/app/server` for route paths containing:

```text
scoped-permission
scoped-permissions
model-authority
model-authorities
```

and fails if any mutating HTTP route is registered.

Add a guard that scans top-level first-party provider plugin directories:

```text
plugins/provider.openai
plugins/provider.anthropic
plugins/provider.gemini
plugins/provider.ollama
```

and fails if any Python source imports prefixes from
`ADR_077_PROVIDER_SDK_FORBIDDEN_PREFIXES`.

- [ ] **Step 2: Run architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture -v
```

Expected: PASS.

- [ ] **Step 3: Commit Task 6**

```bash
git add tests/test_architecture.py
git commit -m "Guard scoped model authority boundary"
```

## Task 7: Focused Verification Sweep

**Files:**
- No source edits unless verification exposes a defect.

- [ ] **Step 1: Run focused ADR-079 tests**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_model_inference_authority \
  tests.test_scoped_permission_grant_service \
  tests.test_scoped_permission_grants_sqlite \
  tests.test_plugin_runtime_loading \
  tests.test_model_inference_invocation \
  tests.test_model_inference_scoped_authority \
  tests.test_architecture \
  -v
```

Expected: PASS.

- [ ] **Step 2: Run adjacent regression tests**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_permission_broker \
  tests.test_permission_grant_service \
  tests.test_permission_grants_sqlite \
  tests.test_permission_grant_queries \
  tests.test_capability_invocation_envelopes \
  tests.test_capability_invocations \
  tests.test_capability_invocation_preflight \
  tests.test_capability_admission_inspection \
  tests.test_runtime_connection_context \
  -v
```

Expected: PASS.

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
.venv/bin/python -m unittest discover -s tests -v
```

Expected: PASS.

- [ ] **Step 5: Check final diff hygiene**

Run:

```bash
git diff --check HEAD~6..HEAD
git status --short --branch
```

Expected:

```text
git diff --check HEAD~6..HEAD
```

prints no output, and status is clean on `main`.

## Self-Review Checklist

- `ActiveCapabilityProviderDescriptor` remains minimal.
- Scoped grants are durable event-first, with projection tables treated as
  derived state.
- Existing unscoped grants still support current non-declared providers.
- A declared model provider with `cloud_api`/`external_provider` requires an
  exact scoped grant.
- A scoped grant for one model id does not authorize another model id.
- The success path proves no separate generic high-risk grant is required.
- No provider SDK dependency or import is added.
- No HTTP route, CLI parser command, Web Shell UI, model catalog, model
  default, streaming, or durable model invocation ledger is added.
