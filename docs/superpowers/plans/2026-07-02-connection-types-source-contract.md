# Connection Types Source Contract Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement ADR-074 Phase 1 by adding source-only `connection_types` manifest contracts, digest/catalog visibility, first-party source examples, and architecture guards.

**Architecture:** Keep `connection_types` as inert plugin manifest data. The kernel domain validates declaration shape; a dedicated catalog projects declarations; plugin activation digests include the declarations; existing read-only activated contract inspection can include activated connection type declarations without adding routes or mutation. No connection instances, vault writes, secret reads, defaults, lifecycle events, provider SDK calls, or Web Shell behavior are implemented in this plan.

**Tech Stack:** Python 3.14, dataclasses, existing JSON value helpers, unittest, existing FastAPI/Pydantic read projection stack, ruff.

---

## Scope

This plan implements only ADR-074 Phase 1:

```text
source manifest connection_types
manifest validation
connection type digesting
source/activated catalog visibility
first-party source-only examples
architecture guards
```

This plan does not implement:

```text
connection instances
connection lifecycle events
secret lifecycle events
vault backends
SecretVault read/write/delete
CLI connection commands
HTTP mutation
Web Shell onboarding
provider runtime handlers
provider SDK calls
provider/model scoped grants
```

## File Structure

Modify:

- `branespace/kernel/domain/plugins.py`
  Owns manifest field validation and immutable manifest domain objects. Add `PluginConnectionType` and `PluginConnectionSecretRequirement`.

- `branespace/kernel/services/plugins/activation.py`
  Owns manifest contract digesting. Include `connection_types` in the canonical digest payload when non-empty.

- `branespace/app/runtime/plugin_sources.py`
  Discovers activation candidates. Allow source-only activation candidates for manifests whose only reason for empty runtime entrypoints is `connection_types`.

- `branespace/app/services/activated_plugin_contracts/dtos.py`
  Adds transport-neutral DTOs for activated connection type declarations.

- `branespace/app/services/activated_plugin_contracts/queries.py`
  Adds activated connection type catalog projection.

- `branespace/app/server/activated_plugin_contracts.py`
  Maps app-service connection type DTOs to HTTP projection DTOs.

- `branespace/surfaces/http/contracts/activated_plugin_contracts.py`
  Adds framework-neutral projection dataclasses for activated connection types.

- `branespace/surfaces/http/schemas/activated_plugin_contracts.py`
  Adds Pydantic response models for connection type declarations on the existing read-only endpoint.

- `tests/test_architecture.py`
  Adds inertness guards and first-party source-only manifest guards.

Create:

- `branespace/kernel/services/plugins/connection_type_catalog.py`
  Dedicated catalog and per-connection-type digest helper. It must stay source-data-only and must not touch runtime providers, vaults, settings writes, HTTP, SQL, or plugin imports.

- `tests/test_plugin_connection_types_manifest.py`
  Manifest validation tests for `connection_types`.

- `tests/test_plugin_connection_type_catalog.py`
  Catalog and per-connection-type digest tests.

Create source-only plugin manifests:

- `plugins/provider.openai/plugin.json`
- `plugins/provider.anthropic/plugin.json`
- `plugins/provider.gemini/plugin.json`
- `plugins/provider.ollama/plugin.json`
- `plugins/search.brave/plugin.json`
- `plugins/channel.slack/plugin.json`

Update tests:

- `tests/test_plugin_activation.py`
- `tests/test_plugin_contract_catalog.py`
- `tests/test_activated_plugin_contracts.py`
- `tests/test_http_activated_plugin_contracts.py`

---

### Task 1: Add Manifest Domain Validation For `connection_types`

**Files:**
- Modify: `branespace/kernel/domain/plugins.py`
- Create: `tests/test_plugin_connection_types_manifest.py`

- [ ] **Step 1: Write failing manifest validation tests**

Create `tests/test_plugin_connection_types_manifest.py`:

```python
from __future__ import annotations

import unittest

from branespace.kernel.domain.plugins import (
    PluginManifest,
    PluginManifestValidationError,
)


class PluginConnectionTypesManifestTests(unittest.TestCase):
    def test_source_manifest_accepts_closed_connection_type_declaration(self) -> None:
        manifest = PluginManifest.from_source_mapping(
            manifest_data(connection_types=[valid_connection_type()])
        )

        self.assertEqual(len(manifest.connection_types), 1)
        connection_type = manifest.connection_types[0]
        self.assertEqual(
            connection_type.id,
            "ai.branespace.provider.openai.connection.account",
        )
        self.assertEqual(connection_type.display_name, "OpenAI")
        self.assertEqual(connection_type.aliases, ("openai",))
        self.assertEqual(
            connection_type.settings_schema,
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {"organization_id": {"type": "string"}},
                "required": [],
            },
        )
        self.assertEqual(tuple(connection_type.secret_requirements), ("api_key",))
        self.assertEqual(connection_type.secret_requirements["api_key"].kind, "api_key")
        self.assertTrue(connection_type.secret_requirements["api_key"].required)
        self.assertEqual(
            connection_type.secret_requirements["api_key"].display_name,
            "API key",
        )
        self.assertEqual(connection_type.advertised_roles, ("model.infer",))
        self.assertTrue(connection_type.default_recommended)

    def test_manifest_rejects_unknown_connection_type_fields(self) -> None:
        data = valid_connection_type()
        data["runtime_entrypoint"] = "provider.openai:create"

        with self.assertRaisesRegex(
            PluginManifestValidationError,
            "connection_types item contains unknown fields",
        ):
            PluginManifest.from_source_mapping(manifest_data(connection_types=[data]))

    def test_manifest_rejects_connection_settings_schema_that_is_not_closed_object(
        self,
    ) -> None:
        data = valid_connection_type()
        data["settings_schema"] = {"type": "object"}

        with self.assertRaisesRegex(
            PluginManifestValidationError,
            "connection_types.settings_schema must be a closed JSON object schema",
        ):
            PluginManifest.from_source_mapping(manifest_data(connection_types=[data]))

    def test_manifest_rejects_unknown_secret_requirement_fields(self) -> None:
        data = valid_connection_type()
        data["secret_requirements"]["api_key"]["secret_ref"] = "os:openai"

        with self.assertRaisesRegex(
            PluginManifestValidationError,
            "connection_types.secret_requirements item contains unknown fields",
        ):
            PluginManifest.from_source_mapping(manifest_data(connection_types=[data]))

    def test_manifest_rejects_duplicate_connection_type_ids(self) -> None:
        with self.assertRaisesRegex(
            PluginManifestValidationError,
            "connection_types must not contain duplicate ids",
        ):
            PluginManifest.from_source_mapping(
                manifest_data(
                    connection_types=[
                        valid_connection_type(),
                        valid_connection_type(),
                    ]
                )
            )


def manifest_data(
    *,
    connection_types: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    data: dict[str, object] = {
        "id": "ai.branespace.provider.openai",
        "name": "OpenAI Provider",
        "version": "0.1.0",
        "type": "provider",
        "entrypoints": {},
        "capabilities": {"provides": [], "requires": []},
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }
    if connection_types is not None:
        data["connection_types"] = connection_types
    return data


def valid_connection_type() -> dict[str, object]:
    return {
        "id": "ai.branespace.provider.openai.connection.account",
        "display_name": "OpenAI",
        "aliases": ["openai"],
        "settings_schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {"organization_id": {"type": "string"}},
            "required": [],
        },
        "secret_requirements": {
            "api_key": {
                "kind": "api_key",
                "required": True,
                "display_name": "API key",
            }
        },
        "advertised_roles": ["model.infer"],
        "default_recommended": True,
    }


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the focused failing test**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_connection_types_manifest -v
```

Expected: FAIL because `PluginManifest` has no `connection_types` attribute and `connection_types` is an unknown manifest field.

- [ ] **Step 3: Add the domain objects and validators**

In `branespace/kernel/domain/plugins.py`, add `connection_types` as an optional manifest field and add these domain values near `PluginMetadataFacetSchema`:

```python
OPTIONAL_MANIFEST_FIELDS = frozenset({"metadata_facet_schemas", "connection_types"})
CONNECTION_TYPE_FIELDS = frozenset(
    {
        "id",
        "display_name",
        "aliases",
        "settings_schema",
        "secret_requirements",
        "advertised_roles",
        "default_recommended",
    }
)
CONNECTION_SECRET_REQUIREMENT_FIELDS = frozenset(
    {"kind", "required", "display_name"}
)
```

```python
@dataclass(frozen=True)
class PluginConnectionSecretRequirement:
    kind: str
    required: bool
    display_name: str

    @classmethod
    def from_value(cls, value: Any) -> PluginConnectionSecretRequirement:
        if not isinstance(value, Mapping):
            raise PluginManifestValidationError(
                "connection_types.secret_requirements items must be objects."
            )

        keys = set(value.keys())
        missing_fields = CONNECTION_SECRET_REQUIREMENT_FIELDS - keys
        if missing_fields:
            raise PluginManifestValidationError(
                "connection_types.secret_requirements item is missing fields: "
                f"{format_field_names(missing_fields)}."
            )
        unknown_fields = keys - CONNECTION_SECRET_REQUIREMENT_FIELDS
        if unknown_fields:
            raise PluginManifestValidationError(
                "connection_types.secret_requirements item contains unknown fields: "
                f"{format_field_names(unknown_fields)}."
            )

        required = value["required"]
        if not isinstance(required, bool):
            raise PluginManifestValidationError(
                "connection_types.secret_requirements.required must be a boolean."
            )

        return cls(
            kind=validate_identifier(
                "connection_types.secret_requirements.kind",
                value["kind"],
            ),
            required=required,
            display_name=validate_non_empty_string(
                "connection_types.secret_requirements.display_name",
                value["display_name"],
            ),
        )
```

```python
@dataclass(frozen=True)
class PluginConnectionType:
    id: str
    display_name: str
    aliases: tuple[str, ...]
    settings_schema: Mapping[str, Any]
    secret_requirements: Mapping[str, PluginConnectionSecretRequirement]
    advertised_roles: tuple[str, ...]
    default_recommended: bool

    @classmethod
    def from_value(cls, value: Any) -> PluginConnectionType:
        if not isinstance(value, Mapping):
            raise PluginManifestValidationError("connection_types items must be objects.")

        keys = set(value.keys())
        missing_fields = CONNECTION_TYPE_FIELDS - keys
        if missing_fields:
            raise PluginManifestValidationError(
                "connection_types item is missing fields: "
                f"{format_field_names(missing_fields)}."
            )
        unknown_fields = keys - CONNECTION_TYPE_FIELDS
        if unknown_fields:
            raise PluginManifestValidationError(
                "connection_types item contains unknown fields: "
                f"{format_field_names(unknown_fields)}."
            )

        default_recommended = value["default_recommended"]
        if not isinstance(default_recommended, bool):
            raise PluginManifestValidationError(
                "connection_types.default_recommended must be a boolean."
            )

        return cls(
            id=validate_identifier("connection_types.id", value["id"]),
            display_name=validate_non_empty_string(
                "connection_types.display_name",
                value["display_name"],
            ),
            aliases=validate_identifier_sequence(
                "connection_types.aliases",
                value["aliases"],
            ),
            settings_schema=validate_connection_settings_schema(value["settings_schema"]),
            secret_requirements=validate_connection_secret_requirements(
                value["secret_requirements"]
            ),
            advertised_roles=validate_identifier_sequence(
                "connection_types.advertised_roles",
                value["advertised_roles"],
            ),
            default_recommended=default_recommended,
        )
```

Add the field to `PluginManifest`:

```python
connection_types: tuple[PluginConnectionType, ...]
```

Set it in `from_mapping_for_phase`:

```python
connection_types=validate_connection_types(value.get("connection_types", ())),
```

Add validators below `validate_metadata_facet_schema`:

```python
def validate_connection_types(value: Any) -> tuple[PluginConnectionType, ...]:
    if isinstance(value, str) or not isinstance(value, Sequence):
        raise PluginManifestValidationError("connection_types must be a list.")

    connection_types = tuple(PluginConnectionType.from_value(item) for item in value)
    duplicate_ids = duplicate_values([connection_type.id for connection_type in connection_types])
    if duplicate_ids:
        raise PluginManifestValidationError(
            "connection_types must not contain duplicate ids: "
            f"{format_field_names(duplicate_ids)}."
        )
    return connection_types


def validate_connection_settings_schema(value: Any) -> Mapping[str, Any]:
    try:
        validate_json_object(value)
    except JsonValueValidationError as exc:
        raise PluginManifestValidationError(
            "connection_types.settings_schema must be a JSON object."
        ) from exc
    if value.get("type") != "object" or value.get("additionalProperties") is not False:
        raise PluginManifestValidationError(
            "connection_types.settings_schema must be a closed JSON object schema."
        )
    return freeze_json_like(value)


def validate_connection_secret_requirements(
    value: Any,
) -> Mapping[str, PluginConnectionSecretRequirement]:
    if not isinstance(value, Mapping):
        raise PluginManifestValidationError(
            "connection_types.secret_requirements must be an object."
        )

    requirements: dict[str, PluginConnectionSecretRequirement] = {}
    for key, requirement in value.items():
        requirement_name = validate_identifier(
            "connection_types.secret_requirements key",
            key,
        )
        requirements[requirement_name] = PluginConnectionSecretRequirement.from_value(
            requirement
        )
    return MappingProxyType(requirements)
```

- [ ] **Step 4: Run the focused tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_connection_types_manifest -v
```

Expected: PASS.

- [ ] **Step 5: Commit**

Run:

```bash
git add branespace/kernel/domain/plugins.py tests/test_plugin_connection_types_manifest.py
git commit -m "Add connection type manifest validation"
```

---

### Task 2: Add Source Catalog And Per-Connection-Type Digest

**Files:**
- Create: `branespace/kernel/services/plugins/connection_type_catalog.py`
- Create: `tests/test_plugin_connection_type_catalog.py`

- [ ] **Step 1: Write failing catalog tests**

Create `tests/test_plugin_connection_type_catalog.py`:

```python
from __future__ import annotations

import unittest

from branespace.kernel.domain.plugins import PluginManifest
from branespace.kernel.services.plugins.connection_type_catalog import (
    DeclaredPluginConnectionTypeCatalog,
    connection_type_digest,
)


class DeclaredPluginConnectionTypeCatalogTests(unittest.TestCase):
    def test_catalog_lists_declared_connection_types_without_activation(self) -> None:
        manifest = plugin_manifest(
            "ai.branespace.provider.openai",
            connection_types=(valid_connection_type(),),
        )

        catalog = DeclaredPluginConnectionTypeCatalog.from_manifests([manifest])

        self.assertEqual(catalog.count(), 1)
        connection_type = catalog.connection_types()[0]
        self.assertEqual(connection_type.plugin_id, "ai.branespace.provider.openai")
        self.assertEqual(
            connection_type.connection_type_id,
            "ai.branespace.provider.openai.connection.account",
        )
        self.assertEqual(connection_type.display_name, "OpenAI")
        self.assertEqual(connection_type.aliases, ("openai",))
        self.assertEqual(connection_type.secret_requirements["api_key"]["kind"], "api_key")
        self.assertEqual(connection_type.advertised_roles, ("model.infer",))
        self.assertTrue(connection_type.default_recommended)
        self.assertTrue(connection_type.digest.startswith("sha256:"))

    def test_catalog_ignores_manifests_without_connection_types(self) -> None:
        catalog = DeclaredPluginConnectionTypeCatalog.from_manifests(
            [plugin_manifest("ai.branespace.fixture.empty")]
        )

        self.assertEqual(catalog.count(), 0)
        self.assertEqual(catalog.connection_types(), ())

    def test_catalog_sorts_connection_types_deterministically(self) -> None:
        first = plugin_manifest(
            "ai.branespace.provider.openai",
            connection_types=(valid_connection_type(),),
        )
        second = plugin_manifest(
            "ai.branespace.provider.anthropic",
            connection_types=(
                {
                    **valid_connection_type(),
                    "id": "ai.branespace.provider.anthropic.connection.account",
                    "display_name": "Anthropic",
                    "aliases": ["anthropic"],
                },
            ),
        )

        catalog = DeclaredPluginConnectionTypeCatalog.from_manifests([first, second])

        self.assertEqual(
            [
                (item.connection_type_id, item.plugin_id)
                for item in catalog.connection_types()
            ],
            [
                (
                    "ai.branespace.provider.anthropic.connection.account",
                    "ai.branespace.provider.anthropic",
                ),
                (
                    "ai.branespace.provider.openai.connection.account",
                    "ai.branespace.provider.openai",
                ),
            ],
        )

    def test_connection_type_digest_changes_when_declaration_changes(self) -> None:
        original = PluginManifest.from_source_mapping(
            manifest_data(
                "ai.branespace.provider.openai",
                connection_types=[valid_connection_type()],
            )
        ).connection_types[0]
        changed = PluginManifest.from_source_mapping(
            manifest_data(
                "ai.branespace.provider.openai",
                connection_types=[
                    {
                        **valid_connection_type(),
                        "display_name": "OpenAI Account",
                    }
                ],
            )
        ).connection_types[0]

        self.assertEqual(connection_type_digest(original), connection_type_digest(original))
        self.assertNotEqual(connection_type_digest(original), connection_type_digest(changed))


def plugin_manifest(
    plugin_id: str,
    *,
    connection_types: tuple[dict[str, object], ...] = (),
) -> PluginManifest:
    return PluginManifest.from_source_mapping(
        manifest_data(plugin_id, connection_types=list(connection_types))
    )


def manifest_data(
    plugin_id: str,
    *,
    connection_types: list[dict[str, object]],
) -> dict[str, object]:
    return {
        "id": plugin_id,
        "name": plugin_id,
        "version": "0.1.0",
        "type": "provider",
        "entrypoints": {},
        "capabilities": {"provides": [], "requires": []},
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
        "connection_types": connection_types,
    }


def valid_connection_type() -> dict[str, object]:
    return {
        "id": "ai.branespace.provider.openai.connection.account",
        "display_name": "OpenAI",
        "aliases": ["openai"],
        "settings_schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {"organization_id": {"type": "string"}},
            "required": [],
        },
        "secret_requirements": {
            "api_key": {
                "kind": "api_key",
                "required": True,
                "display_name": "API key",
            }
        },
        "advertised_roles": ["model.infer"],
        "default_recommended": True,
    }


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the focused failing test**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_connection_type_catalog -v
```

Expected: FAIL because `branespace.kernel.services.plugins.connection_type_catalog` does not exist.

- [ ] **Step 3: Add the catalog module**

Create `branespace/kernel/services/plugins/connection_type_catalog.py`:

```python
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.json_values import freeze_json_like, to_json_compatible
from branespace.kernel.domain.plugins import PluginConnectionType, PluginManifest


@dataclass(frozen=True)
class DeclaredPluginConnectionType:
    plugin_id: str
    connection_type_id: str
    display_name: str
    aliases: tuple[str, ...]
    settings_schema: Mapping[str, Any]
    secret_requirements: Mapping[str, Mapping[str, Any]]
    advertised_roles: tuple[str, ...]
    default_recommended: bool
    digest: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "plugin_id", require_non_empty("plugin_id", self.plugin_id))
        object.__setattr__(
            self,
            "connection_type_id",
            require_non_empty("connection_type_id", self.connection_type_id),
        )
        object.__setattr__(
            self,
            "display_name",
            require_non_empty("display_name", self.display_name),
        )
        object.__setattr__(self, "aliases", tuple(self.aliases))
        object.__setattr__(self, "advertised_roles", tuple(self.advertised_roles))
        object.__setattr__(self, "settings_schema", freeze_json_object(self.settings_schema))
        object.__setattr__(
            self,
            "secret_requirements",
            freeze_json_object(self.secret_requirements),
        )
        object.__setattr__(self, "digest", require_non_empty("digest", self.digest))


class DeclaredPluginConnectionTypeCatalogError(ValueError):
    """Raised when declared connection type catalog data is invalid."""


class DeclaredPluginConnectionTypeCatalog:
    def __init__(
        self,
        connection_types: Iterable[DeclaredPluginConnectionType] = (),
    ) -> None:
        self._connection_types = tuple(
            sorted(
                connection_types,
                key=lambda item: (item.connection_type_id, item.plugin_id),
            )
        )

    @classmethod
    def from_manifests(
        cls,
        manifests: Iterable[PluginManifest],
    ) -> DeclaredPluginConnectionTypeCatalog:
        return cls(
            declared_connection_type_from_manifest(manifest, connection_type)
            for manifest in manifests
            for connection_type in manifest.connection_types
        )

    def connection_types(self) -> tuple[DeclaredPluginConnectionType, ...]:
        return self._connection_types

    def count(self) -> int:
        return len(self._connection_types)


def declared_connection_type_from_manifest(
    manifest: PluginManifest,
    connection_type: PluginConnectionType,
) -> DeclaredPluginConnectionType:
    return DeclaredPluginConnectionType(
        plugin_id=manifest.id,
        connection_type_id=connection_type.id,
        display_name=connection_type.display_name,
        aliases=connection_type.aliases,
        settings_schema=connection_type.settings_schema,
        secret_requirements={
            name: {
                "kind": requirement.kind,
                "required": requirement.required,
                "display_name": requirement.display_name,
            }
            for name, requirement in connection_type.secret_requirements.items()
        },
        advertised_roles=connection_type.advertised_roles,
        default_recommended=connection_type.default_recommended,
        digest=connection_type_digest(connection_type),
    )


def connection_type_digest(connection_type: PluginConnectionType) -> str:
    payload_json = json.dumps(
        connection_type_contract_payload(connection_type),
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return "sha256:" + hashlib.sha256(payload_json.encode("utf-8")).hexdigest()


def connection_type_contract_payload(
    connection_type: PluginConnectionType,
) -> Mapping[str, Any]:
    return {
        "id": connection_type.id,
        "display_name": connection_type.display_name,
        "aliases": list(connection_type.aliases),
        "settings_schema": to_json_compatible(connection_type.settings_schema),
        "secret_requirements": {
            name: {
                "kind": requirement.kind,
                "required": requirement.required,
                "display_name": requirement.display_name,
            }
            for name, requirement in connection_type.secret_requirements.items()
        },
        "advertised_roles": list(connection_type.advertised_roles),
        "default_recommended": connection_type.default_recommended,
    }


def freeze_json_object(value: Mapping[str, Any]) -> Mapping[str, Any]:
    compatible = to_json_compatible(value)
    if not isinstance(compatible, Mapping):
        raise DeclaredPluginConnectionTypeCatalogError("value must be a JSON object.")
    return freeze_json_like(compatible)


def require_non_empty(field_name: str, value: str) -> str:
    if not isinstance(value, str):
        raise DeclaredPluginConnectionTypeCatalogError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise DeclaredPluginConnectionTypeCatalogError(
            f"{field_name} must not be empty or padded."
        )
    return value
```

- [ ] **Step 4: Run focused catalog tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_connection_type_catalog -v
```

Expected: PASS.

- [ ] **Step 5: Commit**

Run:

```bash
git add branespace/kernel/services/plugins/connection_type_catalog.py tests/test_plugin_connection_type_catalog.py
git commit -m "Add connection type source catalog"
```

---

### Task 3: Include `connection_types` In Activation Contract Digests

**Files:**
- Modify: `branespace/kernel/services/plugins/activation.py`
- Modify: `tests/test_plugin_activation.py`

- [ ] **Step 1: Write the failing digest test**

In `tests/test_plugin_activation.py`, add a test after `test_manifest_contract_digest_includes_non_empty_metadata_facet_schemas`:

```python
    def test_manifest_contract_digest_includes_non_empty_connection_types(self) -> None:
        without_connection_type = plugin_manifest("ai.branespace.fixture")
        with_connection_type = plugin_manifest(
            "ai.branespace.fixture",
            connection_types=(valid_connection_type(),),
        )
        equivalent_with_connection_type = plugin_manifest(
            "ai.branespace.fixture",
            connection_types=(valid_connection_type(),),
        )
        changed_with_connection_type = plugin_manifest(
            "ai.branespace.fixture",
            connection_types=(
                {
                    **valid_connection_type(),
                    "display_name": "OpenAI Account",
                },
            ),
        )

        self.assertNotIn("connection_types", manifest_contract_payload(without_connection_type))
        self.assertEqual(
            manifest_contract_payload(with_connection_type)["connection_types"],
            [
                {
                    "id": "ai.branespace.provider.openai.connection.account",
                    "display_name": "OpenAI",
                    "aliases": ["openai"],
                    "settings_schema": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {"organization_id": {"type": "string"}},
                        "required": [],
                    },
                    "secret_requirements": {
                        "api_key": {
                            "kind": "api_key",
                            "required": True,
                            "display_name": "API key",
                        }
                    },
                    "advertised_roles": ["model.infer"],
                    "default_recommended": True,
                },
            ],
        )
        self.assertNotEqual(
            manifest_contract_digest(without_connection_type),
            manifest_contract_digest(with_connection_type),
        )
        self.assertEqual(
            manifest_contract_digest(with_connection_type),
            manifest_contract_digest(equivalent_with_connection_type),
        )
        self.assertNotEqual(
            manifest_contract_digest(with_connection_type),
            manifest_contract_digest(changed_with_connection_type),
        )
```

Update the helper signature in the same file:

```python
def plugin_manifest(
    plugin_id: str,
    *,
    provides: tuple[str, ...] = (),
    requires: tuple[str, ...] = (),
    brane_types: tuple[str, ...] = (),
    relation_types: tuple[str, ...] = (),
    event_types: tuple[str, ...] = (),
    projections: tuple[str, ...] = (),
    streams: tuple[str, ...] = (),
    migrations: tuple[str, ...] = (),
    metadata_facet_schemas: tuple[dict[str, object], ...] = (),
    connection_types: tuple[dict[str, object], ...] = (),
) -> PluginManifest:
```

Inside the helper, add:

```python
    if connection_types:
        data["connection_types"] = list(connection_types)
```

Add this helper near `valid_metadata_facet_schema`:

```python
def valid_connection_type() -> dict[str, object]:
    return {
        "id": "ai.branespace.provider.openai.connection.account",
        "display_name": "OpenAI",
        "aliases": ["openai"],
        "settings_schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {"organization_id": {"type": "string"}},
            "required": [],
        },
        "secret_requirements": {
            "api_key": {
                "kind": "api_key",
                "required": True,
                "display_name": "API key",
            }
        },
        "advertised_roles": ["model.infer"],
        "default_recommended": True,
    }
```

- [ ] **Step 2: Run the focused failing test**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_activation.PluginActivationTests.test_manifest_contract_digest_includes_non_empty_connection_types -v
```

Expected: FAIL because `manifest_contract_payload` does not include `connection_types`.

- [ ] **Step 3: Add connection types to the manifest contract payload**

In `branespace/kernel/services/plugins/activation.py`, import the helper:

```python
from branespace.kernel.services.plugins.connection_type_catalog import (
    connection_type_contract_payload,
)
```

Add this block to `manifest_contract_payload` after `metadata_facet_schemas` handling:

```python
    if manifest.connection_types:
        payload["connection_types"] = [
            connection_type_contract_payload(connection_type)
            for connection_type in manifest.connection_types
        ]
```

- [ ] **Step 4: Run activation tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_activation -v
```

Expected: PASS.

- [ ] **Step 5: Commit**

Run:

```bash
git add branespace/kernel/services/plugins/activation.py tests/test_plugin_activation.py
git commit -m "Include connection types in activation digest"
```

---

### Task 4: Allow Activation Candidates For Connection-Type-Only Source Plugins

**Files:**
- Modify: `branespace/kernel/domain/plugins.py`
- Modify: `tests/test_plugin_connection_types_manifest.py`

- [ ] **Step 1: Write failing activation-phase validation test**

Add this test to `tests/test_plugin_connection_types_manifest.py`:

```python
    def test_activation_manifest_allows_empty_entrypoints_for_connection_type_contract(
        self,
    ) -> None:
        manifest = PluginManifest.from_mapping(
            manifest_data(connection_types=[valid_connection_type()])
        )

        self.assertEqual(manifest.entrypoints, {})
        self.assertEqual(len(manifest.connection_types), 1)

    def test_activation_manifest_still_rejects_empty_entrypoints_without_connection_types(
        self,
    ) -> None:
        with self.assertRaisesRegex(
            PluginManifestValidationError,
            "entrypoints must not be empty",
        ):
            PluginManifest.from_mapping(manifest_data())
```

- [ ] **Step 2: Run the focused failing tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_connection_types_manifest -v
```

Expected: FAIL because activation-phase manifest validation still rejects empty entrypoints for connection-type-only plugins.

- [ ] **Step 3: Permit empty activation entrypoints only for connection type declarations**

In `branespace/kernel/domain/plugins.py`, add this helper near `validate_manifest_fields`:

```python
def allow_empty_entrypoints_for_phase(
    value: Mapping[str, Any],
    *,
    phase: ManifestValidationPhase,
) -> bool:
    return phase is ManifestValidationPhase.SOURCE or bool(value.get("connection_types"))
```

Change the `validate_entrypoints` call in `PluginManifest.from_mapping_for_phase` to:

```python
entrypoints=validate_entrypoints(
    value["entrypoints"],
    allow_empty=allow_empty_entrypoints_for_phase(value, phase=phase),
),
```

- [ ] **Step 4: Run manifest validation tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_connection_types_manifest -v
```

Expected: PASS.

- [ ] **Step 5: Commit**

Run:

```bash
git add branespace/kernel/domain/plugins.py tests/test_plugin_connection_types_manifest.py
git commit -m "Allow connection type contract activation"
```

---

### Task 5: Keep Connection Types Out Of Generic Named Contract Catalog

**Files:**
- Modify: `tests/test_plugin_contract_catalog.py`

- [ ] **Step 1: Add the guard test**

Add this test to `DeclaredPluginContractCatalogTests`:

```python
    def test_catalog_keeps_connection_types_out_of_named_contracts(self) -> None:
        manifest = plugin_manifest(
            "ai.branespace.provider.openai",
            connection_types=(valid_connection_type(),),
        )

        catalog = DeclaredPluginContractCatalog.from_manifests([manifest])

        self.assertEqual(catalog.declarations(), ())
        for kind in PluginContractKind:
            with self.subTest(kind=kind):
                self.assertEqual(catalog.count_for_kind(kind), 0)
```

Update the helper signature:

```python
def plugin_manifest(
    plugin_id: str,
    *,
    brane_types: tuple[str, ...] = (),
    relation_types: tuple[str, ...] = (),
    event_types: tuple[str, ...] = (),
    projections: tuple[str, ...] = (),
    streams: tuple[str, ...] = (),
    settings_schema: dict[str, object] | None = None,
    metadata_facet_schemas: tuple[dict[str, object], ...] = (),
    connection_types: tuple[dict[str, object], ...] = (),
) -> PluginManifest:
```

Add this to the helper manifest data:

```python
            "connection_types": list(connection_types),
```

Add this helper below `plugin_manifest`:

```python
def valid_connection_type() -> dict[str, object]:
    return {
        "id": "ai.branespace.provider.openai.connection.account",
        "display_name": "OpenAI",
        "aliases": ["openai"],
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
        "advertised_roles": ["model.infer"],
        "default_recommended": True,
    }
```

- [ ] **Step 2: Run the focused test**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_contract_catalog -v
```

Expected: PASS. The catalog implementation should already ignore connection types because it only reads named contract fields.

- [ ] **Step 3: Commit**

Run:

```bash
git add tests/test_plugin_contract_catalog.py
git commit -m "Guard connection types outside named contracts"
```

---

### Task 6: Expose Activated Connection Types Through Existing Read-Only Activated Contracts Projection

**Files:**
- Modify: `branespace/app/services/activated_plugin_contracts/dtos.py`
- Modify: `branespace/app/services/activated_plugin_contracts/queries.py`
- Modify: `branespace/app/server/activated_plugin_contracts.py`
- Modify: `branespace/surfaces/http/contracts/activated_plugin_contracts.py`
- Modify: `branespace/surfaces/http/schemas/activated_plugin_contracts.py`
- Modify: `tests/test_activated_plugin_contracts.py`
- Modify: `tests/test_http_activated_plugin_contracts.py`

- [ ] **Step 1: Add activated manifest selection test coverage**

In `tests/test_activated_plugin_contracts.py`, update the helper to accept connection types:

```python
def plugin_manifest(
    plugin_id: str,
    *,
    provides: tuple[str, ...] = (),
    requires: tuple[str, ...] = (),
    brane_types: tuple[str, ...] = (),
    connection_types: tuple[dict[str, object], ...] = (),
) -> PluginManifest:
```

Add `"connection_types": list(connection_types),` to the helper manifest data.

Add this helper:

```python
def valid_connection_type() -> dict[str, object]:
    return {
        "id": "ai.branespace.provider.openai.connection.account",
        "display_name": "OpenAI",
        "aliases": ["openai"],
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
        "advertised_roles": ["model.infer"],
        "default_recommended": True,
    }
```

Add a unit test that keeps activated manifest selection aware of source-only connection type data:

```python
    def test_selects_enabled_plugin_with_connection_type_contracts(self) -> None:
        manifest = plugin_manifest(
            "ai.branespace.provider.openai",
            connection_types=(valid_connection_type(),),
        )
        manifest_path = "/fixture/plugins/provider.openai/plugin.json"

        records = currently_activated_plugin_manifests(
            lifecycle_records=(
                lifecycle_record(
                    "ai.branespace.provider.openai",
                    state=PluginLifecycleState.ENABLED,
                    manifest_path=manifest_path,
                ),
            ),
            activation_candidates=(
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.provider.openai",
                    manifest_path=manifest_path,
                    manifest=manifest,
                ),
            ),
            activation_statuses={
                "ai.branespace.provider.openai": activation_status(
                    "ai.branespace.provider.openai",
                    manifest=manifest,
                    manifest_path=manifest_path,
                    activated=True,
                )
            },
        )

        self.assertEqual(len(records), 1)
        self.assertEqual(
            records[0].manifest.connection_types[0].id,
            "ai.branespace.provider.openai.connection.account",
        )
```

- [ ] **Step 2: Add HTTP response test coverage**

In `tests/test_http_activated_plugin_contracts.py`, update `write_manifest` to accept:

```python
connection_types: tuple[dict[str, object], ...] = (),
```

and write `"connection_types": list(connection_types),` into the manifest JSON.

In `test_activated_plugin_contracts_endpoint_projects_only_activated_contracts`, pass `connection_types=(valid_connection_type(),)` to the activated manifest and assert:

```python
        self.assertEqual(body["connection_type_count"], 1)
        self.assertEqual(
            body["connection_types"],
            [
                {
                    "plugin_id": "ai.branespace.fixture.activated",
                    "connection_type_id": "ai.branespace.provider.openai.connection.account",
                    "display_name": "OpenAI",
                    "aliases": ["openai"],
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
                    "advertised_roles": ["model.infer"],
                    "default_recommended": True,
                    "digest": body["connection_types"][0]["digest"],
                }
            ],
        )
        self.assertTrue(body["connection_types"][0]["digest"].startswith("sha256:"))
```

Add this helper:

```python
def valid_connection_type() -> dict[str, object]:
    return {
        "id": "ai.branespace.provider.openai.connection.account",
        "display_name": "OpenAI",
        "aliases": ["openai"],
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
        "advertised_roles": ["model.infer"],
        "default_recommended": True,
    }
```

- [ ] **Step 3: Run the failing tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_activated_plugin_contracts tests.test_http_activated_plugin_contracts -v
```

Expected: FAIL because DTOs and projections do not expose connection types.

- [ ] **Step 4: Add app-service DTOs and query mapping**

In `branespace/app/services/activated_plugin_contracts/dtos.py`, add:

```python
@dataclass(frozen=True)
class ActivatedPluginConnectionTypeResult:
    plugin_id: str
    connection_type_id: str
    display_name: str
    aliases: tuple[str, ...]
    settings_schema: dict[str, Any]
    secret_requirements: dict[str, dict[str, Any]]
    advertised_roles: tuple[str, ...]
    default_recommended: bool
    digest: str
```

Add fields to `ActivatedPluginContractCatalogResult`:

```python
    connection_type_count: int
    connection_types: tuple[ActivatedPluginConnectionTypeResult, ...]
```

In `branespace/app/services/activated_plugin_contracts/queries.py`, import:

```python
from branespace.kernel.services.plugins.connection_type_catalog import (
    DeclaredPluginConnectionType,
    DeclaredPluginConnectionTypeCatalog,
)
```

Build a catalog after `settings_catalog`:

```python
    connection_type_catalog = DeclaredPluginConnectionTypeCatalog.from_manifests(
        activated_manifests
    )
```

Return:

```python
        connection_type_count=connection_type_catalog.count(),
        connection_types=tuple(
            plugin_connection_type_result(connection_type)
            for connection_type in connection_type_catalog.connection_types()
        ),
```

Add:

```python
def plugin_connection_type_result(
    connection_type: DeclaredPluginConnectionType,
) -> ActivatedPluginConnectionTypeResult:
    return ActivatedPluginConnectionTypeResult(
        plugin_id=connection_type.plugin_id,
        connection_type_id=connection_type.connection_type_id,
        display_name=connection_type.display_name,
        aliases=connection_type.aliases,
        settings_schema=to_settings_schema_dict(connection_type.settings_schema),
        secret_requirements={
            name: dict(requirement)
            for name, requirement in connection_type.secret_requirements.items()
        },
        advertised_roles=connection_type.advertised_roles,
        default_recommended=connection_type.default_recommended,
        digest=connection_type.digest,
    )
```

- [ ] **Step 5: Add HTTP contract/projection/schema mapping**

In `branespace/surfaces/http/contracts/activated_plugin_contracts.py`, add:

```python
@dataclass(frozen=True)
class ActivatedPluginConnectionTypeProjection:
    plugin_id: str
    connection_type_id: str
    display_name: str
    aliases: tuple[str, ...]
    settings_schema: dict[str, Any]
    secret_requirements: dict[str, dict[str, Any]]
    advertised_roles: tuple[str, ...]
    default_recommended: bool
    digest: str
```

Add fields to `ActivatedPluginContractCatalogProjection`:

```python
    connection_type_count: int
    connection_types: tuple[ActivatedPluginConnectionTypeProjection, ...]
```

In `branespace/app/server/activated_plugin_contracts.py`, import the projection and map result items:

```python
from branespace.surfaces.http.contracts.activated_plugin_contracts import (
    ActivatedPluginConnectionTypeProjection,
)
```

Add to `ActivatedPluginContractCatalogProjection(...)`:

```python
        connection_type_count=result.connection_type_count,
        connection_types=tuple(
            ActivatedPluginConnectionTypeProjection(
                plugin_id=connection_type.plugin_id,
                connection_type_id=connection_type.connection_type_id,
                display_name=connection_type.display_name,
                aliases=connection_type.aliases,
                settings_schema=connection_type.settings_schema,
                secret_requirements=connection_type.secret_requirements,
                advertised_roles=connection_type.advertised_roles,
                default_recommended=connection_type.default_recommended,
                digest=connection_type.digest,
            )
            for connection_type in result.connection_types
        ),
```

In `branespace/surfaces/http/schemas/activated_plugin_contracts.py`, add:

```python
class ActivatedPluginConnectionTypeResponse(BaseModel):
    plugin_id: str
    connection_type_id: str
    display_name: str
    aliases: tuple[str, ...]
    settings_schema: dict[str, Any]
    secret_requirements: dict[str, dict[str, Any]]
    advertised_roles: tuple[str, ...]
    default_recommended: bool
    digest: str

    @classmethod
    def from_projection(
        cls,
        connection_type: ActivatedPluginConnectionTypeProjection,
    ) -> ActivatedPluginConnectionTypeResponse:
        return cls(
            plugin_id=connection_type.plugin_id,
            connection_type_id=connection_type.connection_type_id,
            display_name=connection_type.display_name,
            aliases=connection_type.aliases,
            settings_schema=connection_type.settings_schema,
            secret_requirements=connection_type.secret_requirements,
            advertised_roles=connection_type.advertised_roles,
            default_recommended=connection_type.default_recommended,
            digest=connection_type.digest,
        )
```

Add fields to `ActivatedPluginContractCatalogResponse`:

```python
    connection_type_count: int
    connection_types: tuple[ActivatedPluginConnectionTypeResponse, ...]
```

Add to `from_projection`:

```python
            connection_type_count=projection.connection_type_count,
            connection_types=tuple(
                ActivatedPluginConnectionTypeResponse.from_projection(connection_type)
                for connection_type in projection.connection_types
            ),
```

- [ ] **Step 6: Run activated contract tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_activated_plugin_contracts tests.test_http_activated_plugin_contracts -v
```

Expected: PASS.

- [ ] **Step 7: Commit**

Run:

```bash
git add branespace/app/services/activated_plugin_contracts branespace/app/server/activated_plugin_contracts.py branespace/surfaces/http/contracts/activated_plugin_contracts.py branespace/surfaces/http/schemas/activated_plugin_contracts.py tests/test_activated_plugin_contracts.py tests/test_http_activated_plugin_contracts.py
git commit -m "Expose activated connection type contracts"
```

---

### Task 7: Add First-Party Source-Only Connection Type Manifests

**Files:**
- Create: `plugins/provider.openai/plugin.json`
- Create: `plugins/provider.anthropic/plugin.json`
- Create: `plugins/provider.gemini/plugin.json`
- Create: `plugins/provider.ollama/plugin.json`
- Create: `plugins/search.brave/plugin.json`
- Create: `plugins/channel.slack/plugin.json`
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Add failing architecture guard**

Add this test near the existing core manifest source-only tests in `tests/test_architecture.py`:

```python
    def test_first_party_connection_type_manifests_remain_source_only(self) -> None:
        expected = {
            "provider.openai": {
                "id": "ai.branespace.provider.openai",
                "connection_type_id": "ai.branespace.provider.openai.connection.account",
            },
            "provider.anthropic": {
                "id": "ai.branespace.provider.anthropic",
                "connection_type_id": "ai.branespace.provider.anthropic.connection.account",
            },
            "provider.gemini": {
                "id": "ai.branespace.provider.gemini",
                "connection_type_id": "ai.branespace.provider.gemini.connection.account",
            },
            "provider.ollama": {
                "id": "ai.branespace.provider.ollama",
                "connection_type_id": "ai.branespace.provider.ollama.connection.runtime",
            },
            "search.brave": {
                "id": "ai.branespace.search.brave",
                "connection_type_id": "ai.branespace.search.brave.connection.account",
            },
            "channel.slack": {
                "id": "ai.branespace.channel.slack",
                "connection_type_id": "ai.branespace.channel.slack.connection.workspace",
            },
        }

        for plugin_dir, expectation in expected.items():
            with self.subTest(plugin_dir=plugin_dir):
                manifest_path = PROJECT_ROOT / "plugins" / plugin_dir / "plugin.json"
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                plugin_files = sorted(
                    str(path.relative_to(manifest_path.parent))
                    for path in manifest_path.parent.rglob("*")
                    if path.is_file()
                )

                self.assertEqual(plugin_files, ["plugin.json"])
                self.assertEqual(manifest["id"], expectation["id"])
                self.assertEqual(manifest["entrypoints"], {})
                self.assertEqual(manifest["capabilities"], {"provides": [], "requires": []})
                self.assertEqual(manifest["brane_types"], [])
                self.assertEqual(manifest["relation_types"], [])
                self.assertEqual(manifest["event_types"], [])
                self.assertEqual(manifest["projections"], [])
                self.assertEqual(manifest["streams"], [])
                self.assertEqual(manifest["migrations"], [])
                self.assertEqual(manifest["settings_schema"], {})
                self.assertEqual(len(manifest["connection_types"]), 1)
                self.assertEqual(
                    manifest["connection_types"][0]["id"],
                    expectation["connection_type_id"],
                )
```

- [ ] **Step 2: Run the failing architecture test**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture.ArchitectureTests.test_first_party_connection_type_manifests_remain_source_only -v
```

Expected: FAIL because the manifest files do not exist.

- [ ] **Step 3: Add the first-party source-only manifests**

Create `plugins/provider.openai/plugin.json`:

```json
{
  "id": "ai.branespace.provider.openai",
  "name": "OpenAI Provider",
  "version": "0.1.0",
  "type": "provider",
  "entrypoints": {},
  "capabilities": {
    "provides": [],
    "requires": []
  },
  "brane_types": [],
  "relation_types": [],
  "event_types": [],
  "projections": [],
  "streams": [],
  "migrations": [],
  "settings_schema": {},
  "connection_types": [
    {
      "id": "ai.branespace.provider.openai.connection.account",
      "display_name": "OpenAI",
      "aliases": ["openai"],
      "settings_schema": {
        "type": "object",
        "additionalProperties": false,
        "properties": {
          "organization_id": {"type": "string"},
          "base_url": {"type": "string"}
        },
        "required": []
      },
      "secret_requirements": {
        "api_key": {
          "kind": "api_key",
          "required": true,
          "display_name": "API key"
        }
      },
      "advertised_roles": ["model.infer"],
      "default_recommended": true
    }
  ]
}
```

Create `plugins/provider.anthropic/plugin.json`:

```json
{
  "id": "ai.branespace.provider.anthropic",
  "name": "Anthropic Provider",
  "version": "0.1.0",
  "type": "provider",
  "entrypoints": {},
  "capabilities": {
    "provides": [],
    "requires": []
  },
  "brane_types": [],
  "relation_types": [],
  "event_types": [],
  "projections": [],
  "streams": [],
  "migrations": [],
  "settings_schema": {},
  "connection_types": [
    {
      "id": "ai.branespace.provider.anthropic.connection.account",
      "display_name": "Anthropic",
      "aliases": ["anthropic"],
      "settings_schema": {
        "type": "object",
        "additionalProperties": false,
        "properties": {
          "base_url": {"type": "string"}
        },
        "required": []
      },
      "secret_requirements": {
        "api_key": {
          "kind": "api_key",
          "required": true,
          "display_name": "API key"
        }
      },
      "advertised_roles": ["model.infer"],
      "default_recommended": true
    }
  ]
}
```

Create `plugins/provider.gemini/plugin.json`:

```json
{
  "id": "ai.branespace.provider.gemini",
  "name": "Gemini Provider",
  "version": "0.1.0",
  "type": "provider",
  "entrypoints": {},
  "capabilities": {
    "provides": [],
    "requires": []
  },
  "brane_types": [],
  "relation_types": [],
  "event_types": [],
  "projections": [],
  "streams": [],
  "migrations": [],
  "settings_schema": {},
  "connection_types": [
    {
      "id": "ai.branespace.provider.gemini.connection.account",
      "display_name": "Gemini",
      "aliases": ["gemini"],
      "settings_schema": {
        "type": "object",
        "additionalProperties": false,
        "properties": {
          "base_url": {"type": "string"}
        },
        "required": []
      },
      "secret_requirements": {
        "api_key": {
          "kind": "api_key",
          "required": true,
          "display_name": "API key"
        }
      },
      "advertised_roles": ["model.infer"],
      "default_recommended": true
    }
  ]
}
```

Create `plugins/provider.ollama/plugin.json`:

```json
{
  "id": "ai.branespace.provider.ollama",
  "name": "Ollama Provider",
  "version": "0.1.0",
  "type": "provider",
  "entrypoints": {},
  "capabilities": {
    "provides": [],
    "requires": []
  },
  "brane_types": [],
  "relation_types": [],
  "event_types": [],
  "projections": [],
  "streams": [],
  "migrations": [],
  "settings_schema": {},
  "connection_types": [
    {
      "id": "ai.branespace.provider.ollama.connection.runtime",
      "display_name": "Ollama",
      "aliases": ["ollama"],
      "settings_schema": {
        "type": "object",
        "additionalProperties": false,
        "properties": {
          "base_url": {"type": "string"}
        },
        "required": []
      },
      "secret_requirements": {},
      "advertised_roles": ["model.infer"],
      "default_recommended": true
    }
  ]
}
```

Create `plugins/search.brave/plugin.json`:

```json
{
  "id": "ai.branespace.search.brave",
  "name": "Brave Search",
  "version": "0.1.0",
  "type": "provider",
  "entrypoints": {},
  "capabilities": {
    "provides": [],
    "requires": []
  },
  "brane_types": [],
  "relation_types": [],
  "event_types": [],
  "projections": [],
  "streams": [],
  "migrations": [],
  "settings_schema": {},
  "connection_types": [
    {
      "id": "ai.branespace.search.brave.connection.account",
      "display_name": "Brave Search",
      "aliases": ["brave"],
      "settings_schema": {
        "type": "object",
        "additionalProperties": false,
        "properties": {},
        "required": []
      },
      "secret_requirements": {
        "api_key": {
          "kind": "api_key",
          "required": true,
          "display_name": "API key"
        }
      },
      "advertised_roles": ["web.search"],
      "default_recommended": true
    }
  ]
}
```

Create `plugins/channel.slack/plugin.json`:

```json
{
  "id": "ai.branespace.channel.slack",
  "name": "Slack Channel",
  "version": "0.1.0",
  "type": "channel",
  "entrypoints": {},
  "capabilities": {
    "provides": [],
    "requires": []
  },
  "brane_types": [],
  "relation_types": [],
  "event_types": [],
  "projections": [],
  "streams": [],
  "migrations": [],
  "settings_schema": {},
  "connection_types": [
    {
      "id": "ai.branespace.channel.slack.connection.workspace",
      "display_name": "Slack Workspace",
      "aliases": ["slack"],
      "settings_schema": {
        "type": "object",
        "additionalProperties": false,
        "properties": {
          "workspace_id": {"type": "string"}
        },
        "required": []
      },
      "secret_requirements": {
        "bot_token": {
          "kind": "bearer_token",
          "required": true,
          "display_name": "Bot token"
        }
      },
      "advertised_roles": ["channel.send_message"],
      "default_recommended": false
    }
  ]
}
```

- [ ] **Step 4: Run architecture test**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture.ArchitectureTests.test_first_party_connection_type_manifests_remain_source_only -v
```

Expected: PASS.

- [ ] **Step 5: Commit**

Run:

```bash
git add plugins/provider.openai/plugin.json plugins/provider.anthropic/plugin.json plugins/provider.gemini/plugin.json plugins/provider.ollama/plugin.json plugins/search.brave/plugin.json plugins/channel.slack/plugin.json tests/test_architecture.py
git commit -m "Declare source-only connection type examples"
```

---

### Task 8: Add Architecture Guards For Connection Type Inertness

**Files:**
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Add catalog inertness guard**

Add this test near `test_plugin_settings_schema_catalog_remains_runtime_and_settings_write_inert`:

```python
    def test_connection_type_catalog_remains_runtime_settings_and_vault_inert(
        self,
    ) -> None:
        catalog_paths = (
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "connection_type_catalog.py",
            PACKAGE_ROOT / "app" / "services" / "activated_plugin_contracts" / "queries.py",
        )
        forbidden_imports = (
            "branespace.data_layer",
            "branespace.kernel.services.settings",
            "branespace.kernel.services.secrets",
            "branespace.kernel.services.capabilities.registry",
            "branespace.app.runtime.plugin_loader",
            "importlib",
            "runpy",
            "sqlite3",
            "subprocess",
        )
        forbidden_symbols = (
            "SecretVault",
            "SecretService",
            "SettingService",
            "SQLiteSettingStore",
            "ActiveCapabilityRegistry",
            "register_provider",
            "__import__",
            "compile",
            "eval",
            "exec",
        )

        offenders = []
        for path in catalog_paths:
            for imported_name in imported_module_names(path):
                if imports_forbidden_prefix(imported_name, forbidden_imports):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")
            text = path.read_text(encoding="utf-8")
            for forbidden_symbol in forbidden_symbols:
                if forbidden_symbol in text:
                    offenders.append(
                        f"{path.relative_to(PACKAGE_ROOT)} references {forbidden_symbol}"
                    )

        self.assertEqual(offenders, [])
```

- [ ] **Step 2: Add source catalog active registry guard path**

In `test_source_catalog_paths_do_not_populate_active_capability_registry`, add:

```python
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "connection_type_catalog.py",
```

to `source_catalog_paths`.

- [ ] **Step 3: Run architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture -v
```

Expected: PASS.

- [ ] **Step 4: Commit**

Run:

```bash
git add tests/test_architecture.py
git commit -m "Guard connection type source contract inertness"
```

---

### Task 9: Run Final Verification

**Files:**
- Verify all files changed by Tasks 1-8.

- [ ] **Step 1: Run focused contract tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_connection_types_manifest tests.test_plugin_connection_type_catalog tests.test_plugin_activation tests.test_plugin_contract_catalog tests.test_activated_plugin_contracts tests.test_http_activated_plugin_contracts -v
```

Expected: all tests pass.

- [ ] **Step 2: Run architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture -v
```

Expected: all tests pass.

- [ ] **Step 3: Run formatting and lint checks**

Run:

```bash
.venv/bin/python -m ruff format --check branespace tests
.venv/bin/python -m ruff check branespace tests
```

Expected:

```text
357 files already formatted
All checks passed!
```

The formatted file count may increase because this plan adds files. The important expectation is that `ruff format --check` exits successfully and `ruff check` reports no violations.

- [ ] **Step 4: Run full test suite if focused checks pass**

Run:

```bash
.venv/bin/python -m unittest discover -s tests -v
```

Expected: all tests pass.

- [ ] **Step 5: Check whitespace and repo state**

Run:

```bash
git diff --check
git status --short --branch
```

Expected:

```text
git diff --check
```

prints nothing, and status shows the active branch plus any intentional committed state. If all task commits were made, status should be clean on `main`.

---

## Execution Notes

- Keep every provider/integration manifest source-only: only `plugin.json` in each directory, empty `entrypoints`, empty capability lists, no runtime files.
- Do not add `plugins/__init__.py`.
- Do not import top-level `plugins` from branespace source.
- Do not add connection instances, connection events, vault writes, vault reads, CLI commands, HTTP mutation, or Web Shell UI in this plan.
- Do not add provider SDK dependencies.
- If activation tests reveal broader source-only plugin implications, keep the accepted slice minimal: empty activation entrypoints are allowed for manifests with `connection_types`; broader source-only activation policy can be decided by a separate ADR or plan.
