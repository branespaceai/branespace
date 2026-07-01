# Provider Metadata Facet Source Contract Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the first source-only metadata facet schema declaration boundary, dogfooded by `core.models` for model provider metadata.

**Architecture:** Implement only source manifest schema declarations and source catalog inspection. Keep `ActiveCapabilityProviderDescriptor` unchanged. Do not add runtime facet values, plugin SDK APIs, provider behavior, settings mutation, secrets, migrations, HTTP routes, or Web Shell behavior.

**Tech Stack:** Python `unittest`, existing manifest validation, JSON-like schema validation helpers, source plugin discovery, source catalog-style kernel service, `ruff`, `git diff --check`.

---

## Boundary Summary

ADR-072 is accepted. The implementation must encode only this source-side
slice:

```text
provider identity = small active provider descriptor
metadata shape    = source-declared metadata facet schema
metadata value    = deferred runtime plugin contribution
authority         = unchanged capability registry + permission policy + handlers
```

This plan introduces an optional source manifest field:

```text
metadata_facet_schemas
```

Each item is an inert schema declaration:

```text
name
schema_id
subject_type
schema
```

The first accepted `subject_type` is:

```text
provider
```

This plan does not publish facet values. It only lets source plugins declare
facet schemas and lets source catalog code inspect those declarations.

## Compatibility Choice

`metadata_facet_schemas` must be optional. Existing manifests without the
field remain valid and normalize to an empty tuple. This avoids unnecessary
manifest churn.

Activation digest payloads should include `metadata_facet_schemas` only when
the manifest declares at least one schema. This lets non-empty facet schema
changes affect activation currentness without changing digests for manifests
that do not participate in the new field.

## File Structure

Modify:

- `branespace/kernel/domain/plugins.py`
  - Add optional `metadata_facet_schemas` manifest field.
  - Add `PluginMetadataFacetSchema` value object.
  - Validate item shape, identifiers, provider-only subject type, duplicate
    names, duplicate schema ids, and JSON object schema values.

- `branespace/kernel/services/plugins/activation.py`
  - Include non-empty metadata facet schema declarations in
    `manifest_contract_payload`.

- `tests/test_plugin_manifests.py`
  - Add manifest validation guards for the optional field and invalid values.

- `tests/test_plugin_activation.py`
  - Add a digest guard proving non-empty metadata facet schemas affect the
    manifest contract digest.

Create:

- `branespace/kernel/services/plugins/metadata_facet_schema_catalog.py`
  - Source-only catalog for declared metadata facet schemas.

- `tests/test_plugin_metadata_facet_schema_catalog.py`
  - Unit tests for the new source-only catalog.

Modify:

- `tests/test_plugin_contract_catalog.py`
  - Prove metadata facet schemas do not enter the generic named contract
    catalog.

- `plugins/core.models/plugin.json`
  - Add one source-only model provider metadata facet schema declaration.

- `tests/test_plugin_source_catalog.py`
  - Extend the existing `core.models` source-only guard to verify the facet
    schema declaration and catalog.

- `tests/test_architecture.py`
  - Extend the `core.models` static guard.
  - Add the new catalog module to the guard that prevents source catalog paths
    from populating active providers.

Do not modify:

- `branespace/kernel/services/capabilities/registry.py`;
- `branespace/app/services/plugin_runtime`;
- `branespace/app/server`;
- `branespace/surfaces/http`;
- `shell/web`;
- `pyproject.toml`;
- migrations;
- provider plugins.

---

### Task 1: Manifest Domain Validation

**Files:**

- Modify: `branespace/kernel/domain/plugins.py`
- Modify: `tests/test_plugin_manifests.py`

- [ ] **Step 1: Write failing manifest validation tests**

In `tests/test_plugin_manifests.py`, add this test after
`test_source_manifest_validation_allows_empty_entrypoints`:

```python
    def test_manifest_accepts_metadata_facet_schema_declarations(self) -> None:
        data = valid_manifest_data()
        data["metadata_facet_schemas"] = [valid_metadata_facet_schema()]

        manifest = PluginManifest.from_source_mapping(data)

        self.assertEqual(len(manifest.metadata_facet_schemas), 1)
        schema = manifest.metadata_facet_schemas[0]
        self.assertEqual(schema.name, "model.infer.provider_metadata")
        self.assertEqual(schema.schema_id, "model.infer.provider_metadata.v1")
        self.assertEqual(schema.subject_type, "provider")
        self.assertEqual(
            schema.schema,
            {
                "type": "object",
                "additionalProperties": False,
                "description": "Fixture provider metadata facet schema.",
            },
        )
        with self.assertRaises(TypeError):
            schema.schema["type"] = "array"
```

Add this test after it:

```python
    def test_manifest_allows_missing_metadata_facet_schemas(self) -> None:
        data = valid_manifest_data()

        manifest = PluginManifest.from_source_mapping(data)

        self.assertEqual(manifest.metadata_facet_schemas, ())
```

Add this test after `test_manifest_rejects_duplicate_contract_identifiers`:

```python
    def test_manifest_rejects_invalid_metadata_facet_schemas(self) -> None:
        invalid_values = (
            "model.infer.provider_metadata",
            [{"name": "model.infer.provider_metadata"}],
            [
                {
                    **valid_metadata_facet_schema(),
                    "name": "Model.Infer.ProviderMetadata",
                }
            ],
            [
                {
                    **valid_metadata_facet_schema(),
                    "schema_id": "model.infer.provider_metadata.v1 ",
                }
            ],
            [
                {
                    **valid_metadata_facet_schema(),
                    "subject_type": "brane",
                }
            ],
            [
                {
                    **valid_metadata_facet_schema(),
                    "schema": [],
                }
            ],
            [
                {
                    **valid_metadata_facet_schema(),
                    "extra": "not allowed",
                }
            ],
            [
                valid_metadata_facet_schema(),
                valid_metadata_facet_schema(schema_id="model.infer.provider_metadata.v2"),
            ],
            [
                valid_metadata_facet_schema(),
                valid_metadata_facet_schema(name="model.infer.provider_metadata.alt"),
            ],
        )

        for value in invalid_values:
            data = valid_manifest_data()
            data["metadata_facet_schemas"] = value

            with (
                self.subTest(value=value),
                self.assertRaises(PluginManifestValidationError),
            ):
                PluginManifest.from_source_mapping(data)
```

Add this helper above `valid_manifest_data`:

```python
def valid_metadata_facet_schema(
    *,
    name: str = "model.infer.provider_metadata",
    schema_id: str = "model.infer.provider_metadata.v1",
) -> dict[str, object]:
    return {
        "name": name,
        "schema_id": schema_id,
        "subject_type": "provider",
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "description": "Fixture provider metadata facet schema.",
        },
    }
```

- [ ] **Step 2: Run tests to verify they fail**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_manifests.PluginManifestTests.test_manifest_accepts_metadata_facet_schema_declarations tests.test_plugin_manifests.PluginManifestTests.test_manifest_allows_missing_metadata_facet_schemas tests.test_plugin_manifests.PluginManifestTests.test_manifest_rejects_invalid_metadata_facet_schemas
```

Expected: the new tests fail because `PluginManifest` has no
`metadata_facet_schemas` field and the manifest validator rejects the new
top-level field.

- [ ] **Step 3: Add manifest domain support**

In `branespace/kernel/domain/plugins.py`, replace the current `MANIFEST_FIELDS`
constant with:

```python
REQUIRED_MANIFEST_FIELDS = frozenset(
    {
        "id",
        "name",
        "version",
        "type",
        "entrypoints",
        "capabilities",
        "brane_types",
        "relation_types",
        "event_types",
        "projections",
        "streams",
        "migrations",
        "settings_schema",
    }
)
OPTIONAL_MANIFEST_FIELDS = frozenset({"metadata_facet_schemas"})
MANIFEST_FIELDS = REQUIRED_MANIFEST_FIELDS | OPTIONAL_MANIFEST_FIELDS
```

Add these constants near the capability field constants:

```python
METADATA_FACET_SCHEMA_FIELDS = frozenset(
    {
        "name",
        "schema_id",
        "subject_type",
        "schema",
    }
)
SUPPORTED_METADATA_FACET_SUBJECT_TYPES = frozenset({"provider"})
```

Add this dataclass after `ProvidedCapability`:

```python
@dataclass(frozen=True)
class PluginMetadataFacetSchema:
    name: str
    schema_id: str
    subject_type: str
    schema: Mapping[str, Any]

    @classmethod
    def from_value(cls, value: Any) -> PluginMetadataFacetSchema:
        if not isinstance(value, Mapping):
            raise PluginManifestValidationError(
                "metadata_facet_schemas items must be objects."
            )

        keys = set(value.keys())
        missing_fields = METADATA_FACET_SCHEMA_FIELDS - keys
        if missing_fields:
            raise PluginManifestValidationError(
                "metadata_facet_schemas item is missing fields: "
                f"{format_field_names(missing_fields)}."
            )

        unknown_fields = keys - METADATA_FACET_SCHEMA_FIELDS
        if unknown_fields:
            raise PluginManifestValidationError(
                "metadata_facet_schemas item contains unknown fields: "
                f"{format_field_names(unknown_fields)}."
            )

        return cls(
            name=validate_identifier("metadata_facet_schemas.name", value["name"]),
            schema_id=validate_identifier("metadata_facet_schemas.schema_id", value["schema_id"]),
            subject_type=validate_metadata_facet_subject_type(value["subject_type"]),
            schema=validate_metadata_facet_schema(value["schema"]),
        )
```

Add a `metadata_facet_schemas` field to `PluginManifest` after
`settings_schema`:

```python
    metadata_facet_schemas: tuple[PluginMetadataFacetSchema, ...]
```

In `PluginManifest.from_mapping_for_phase`, pass the optional value:

```python
            metadata_facet_schemas=validate_metadata_facet_schemas(
                value.get("metadata_facet_schemas", ()),
            ),
```

Update `validate_manifest_fields` so it uses required fields:

```python
    missing_fields = REQUIRED_MANIFEST_FIELDS - keys
```

Add these validation helpers after `validate_settings_schema`:

```python
def validate_metadata_facet_schemas(value: Any) -> tuple[PluginMetadataFacetSchema, ...]:
    if isinstance(value, str) or not isinstance(value, Sequence):
        raise PluginManifestValidationError("metadata_facet_schemas must be a list.")
    schemas = tuple(PluginMetadataFacetSchema.from_value(item) for item in value)
    duplicate_names = duplicate_values([schema.name for schema in schemas])
    if duplicate_names:
        raise PluginManifestValidationError(
            "metadata_facet_schemas must not contain duplicate names: "
            f"{format_field_names(duplicate_names)}."
        )
    duplicate_schema_ids = duplicate_values([schema.schema_id for schema in schemas])
    if duplicate_schema_ids:
        raise PluginManifestValidationError(
            "metadata_facet_schemas must not contain duplicate schema ids: "
            f"{format_field_names(duplicate_schema_ids)}."
        )
    return schemas


def validate_metadata_facet_subject_type(value: Any) -> str:
    subject_type = validate_identifier("metadata_facet_schemas.subject_type", value)
    if subject_type not in SUPPORTED_METADATA_FACET_SUBJECT_TYPES:
        raise PluginManifestValidationError(
            "metadata_facet_schemas.subject_type is not supported."
        )
    return subject_type


def validate_metadata_facet_schema(value: Any) -> Mapping[str, Any]:
    try:
        validate_json_object(value)
    except JsonValueValidationError as exc:
        raise PluginManifestValidationError(
            "metadata_facet_schemas.schema must be a JSON object."
        ) from exc
    return freeze_json_like(value)
```

- [ ] **Step 4: Run manifest tests to verify green**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_manifests
```

Expected:

```text
OK
```

- [ ] **Step 5: Commit Task 1**

Run:

```sh
git add branespace/kernel/domain/plugins.py tests/test_plugin_manifests.py
git commit -m "Add metadata facet schema manifest validation"
```

### Task 2: Source Catalog For Metadata Facet Schemas

**Files:**

- Create: `branespace/kernel/services/plugins/metadata_facet_schema_catalog.py`
- Create: `tests/test_plugin_metadata_facet_schema_catalog.py`
- Modify: `tests/test_plugin_contract_catalog.py`
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Add failing metadata facet schema catalog tests**

Create `tests/test_plugin_metadata_facet_schema_catalog.py`:

```python
from __future__ import annotations

import unittest

from branespace.kernel.domain.plugins import PluginManifest
from branespace.kernel.services.plugins.metadata_facet_schema_catalog import (
    DeclaredPluginMetadataFacetSchemaCatalog,
)


class DeclaredPluginMetadataFacetSchemaCatalogTests(unittest.TestCase):
    def test_catalog_lists_declared_metadata_facet_schemas_without_activation(self) -> None:
        manifest = plugin_manifest(
            "ai.branespace.fixture.models",
            metadata_facet_schemas=(valid_metadata_facet_schema(),),
        )

        catalog = DeclaredPluginMetadataFacetSchemaCatalog.from_manifests([manifest])

        self.assertEqual(catalog.count(), 1)
        self.assertEqual(
            [
                (
                    schema.plugin_id,
                    schema.name,
                    schema.schema_id,
                    schema.subject_type,
                    schema.schema,
                )
                for schema in catalog.schemas()
            ],
            [
                (
                    "ai.branespace.fixture.models",
                    "model.infer.provider_metadata",
                    "model.infer.provider_metadata.v1",
                    "provider",
                    {
                        "type": "object",
                        "additionalProperties": False,
                    },
                ),
            ],
        )

    def test_catalog_ignores_manifests_without_metadata_facet_schemas(self) -> None:
        manifest = plugin_manifest("ai.branespace.fixture.empty")

        catalog = DeclaredPluginMetadataFacetSchemaCatalog.from_manifests([manifest])

        self.assertEqual(catalog.count(), 0)
        self.assertEqual(catalog.schemas(), ())

    def test_catalog_sorts_schemas_deterministically(self) -> None:
        first = plugin_manifest(
            "ai.branespace.fixture.beta",
            metadata_facet_schemas=(
                valid_metadata_facet_schema(
                    name="fixture.beta.provider_metadata",
                    schema_id="fixture.beta.provider_metadata.v1",
                ),
            ),
        )
        second = plugin_manifest(
            "ai.branespace.fixture.alpha",
            metadata_facet_schemas=(
                valid_metadata_facet_schema(
                    name="fixture.alpha.provider_metadata",
                    schema_id="fixture.alpha.provider_metadata.v1",
                ),
            ),
        )

        catalog = DeclaredPluginMetadataFacetSchemaCatalog.from_manifests([first, second])

        self.assertEqual(
            [
                (schema.subject_type, schema.name, schema.schema_id, schema.plugin_id)
                for schema in catalog.schemas()
            ],
            [
                (
                    "provider",
                    "fixture.alpha.provider_metadata",
                    "fixture.alpha.provider_metadata.v1",
                    "ai.branespace.fixture.alpha",
                ),
                (
                    "provider",
                    "fixture.beta.provider_metadata",
                    "fixture.beta.provider_metadata.v1",
                    "ai.branespace.fixture.beta",
                ),
            ],
        )


def plugin_manifest(
    plugin_id: str,
    *,
    metadata_facet_schemas: tuple[dict[str, object], ...] = (),
) -> PluginManifest:
    return PluginManifest.from_source_mapping(
        {
            "id": plugin_id,
            "name": plugin_id,
            "version": "0.1.0",
            "type": "feature",
            "entrypoints": {},
            "capabilities": {
                "provides": [],
                "requires": [],
            },
            "brane_types": [],
            "relation_types": [],
            "event_types": [],
            "projections": [],
            "streams": [],
            "migrations": [],
            "settings_schema": {},
            "metadata_facet_schemas": list(metadata_facet_schemas),
        }
    )


def valid_metadata_facet_schema(
    *,
    name: str = "model.infer.provider_metadata",
    schema_id: str = "model.infer.provider_metadata.v1",
) -> dict[str, object]:
    return {
        "name": name,
        "schema_id": schema_id,
        "subject_type": "provider",
        "schema": {
            "type": "object",
            "additionalProperties": False,
        },
    }


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Add failing generic contract catalog exclusion guard**

In `tests/test_plugin_contract_catalog.py`, add this test after
`test_catalog_keeps_settings_schemas_out_of_named_contracts`:

```python
    def test_catalog_keeps_metadata_facet_schemas_out_of_named_contracts(self) -> None:
        manifest = plugin_manifest(
            "ai.branespace.fixture.metadata",
            metadata_facet_schemas=(
                {
                    "name": "fixture.provider_metadata",
                    "schema_id": "fixture.provider_metadata.v1",
                    "subject_type": "provider",
                    "schema": {"type": "object"},
                },
            ),
        )

        catalog = DeclaredPluginContractCatalog.from_manifests([manifest])

        self.assertEqual(catalog.declarations(), ())
        for kind in PluginContractKind:
            with self.subTest(kind=kind):
                self.assertEqual(catalog.count_for_kind(kind), 0)
```

Update the local `plugin_manifest` helper signature:

```python
    metadata_facet_schemas: tuple[dict[str, object], ...] = (),
```

and include this manifest field:

```python
            "metadata_facet_schemas": list(metadata_facet_schemas),
```

- [ ] **Step 3: Add the new catalog path to architecture guard**

In `tests/test_architecture.py`, add this path to
`test_source_catalog_paths_do_not_populate_active_capability_registry`:

```python
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "metadata_facet_schema_catalog.py",
```

- [ ] **Step 4: Run tests to verify they fail before the catalog exists**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_metadata_facet_schema_catalog tests.test_plugin_contract_catalog.DeclaredPluginContractCatalogTests.test_catalog_keeps_metadata_facet_schemas_out_of_named_contracts tests.test_architecture.ArchitectureBoundaryTests.test_source_catalog_paths_do_not_populate_active_capability_registry
```

Expected: command exits non-zero because
`branespace.kernel.services.plugins.metadata_facet_schema_catalog` does not
exist.

- [ ] **Step 5: Implement the source-only metadata facet schema catalog**

Create `branespace/kernel/services/plugins/metadata_facet_schema_catalog.py`:

```python
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.json_values import freeze_json_like, to_json_compatible
from branespace.kernel.domain.plugins import PluginManifest


@dataclass(frozen=True)
class DeclaredPluginMetadataFacetSchema:
    plugin_id: str
    name: str
    schema_id: str
    subject_type: str
    schema: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "plugin_id", require_non_empty("plugin_id", self.plugin_id))
        object.__setattr__(self, "name", require_non_empty("name", self.name))
        object.__setattr__(self, "schema_id", require_non_empty("schema_id", self.schema_id))
        object.__setattr__(
            self,
            "subject_type",
            require_non_empty("subject_type", self.subject_type),
        )
        compatible_schema = to_json_compatible(self.schema)
        if not isinstance(compatible_schema, Mapping):
            raise DeclaredPluginMetadataFacetSchemaCatalogError(
                "metadata facet schema must be a JSON object."
            )
        object.__setattr__(self, "schema", freeze_json_like(compatible_schema))


class DeclaredPluginMetadataFacetSchemaCatalogError(ValueError):
    """Raised when declared metadata facet schema catalog data is invalid."""


class DeclaredPluginMetadataFacetSchemaCatalog:
    def __init__(
        self,
        schemas: Iterable[DeclaredPluginMetadataFacetSchema] = (),
    ) -> None:
        self._schemas = tuple(
            sorted(
                schemas,
                key=lambda schema: (
                    schema.subject_type,
                    schema.name,
                    schema.schema_id,
                    schema.plugin_id,
                ),
            )
        )

    @classmethod
    def from_manifests(
        cls,
        manifests: Iterable[PluginManifest],
    ) -> DeclaredPluginMetadataFacetSchemaCatalog:
        return cls(
            DeclaredPluginMetadataFacetSchema(
                plugin_id=manifest.id,
                name=schema.name,
                schema_id=schema.schema_id,
                subject_type=schema.subject_type,
                schema=schema.schema,
            )
            for manifest in manifests
            for schema in manifest.metadata_facet_schemas
        )

    def schemas(self) -> tuple[DeclaredPluginMetadataFacetSchema, ...]:
        return self._schemas

    def count(self) -> int:
        return len(self._schemas)


def require_non_empty(field_name: str, value: str) -> str:
    if not isinstance(value, str):
        raise DeclaredPluginMetadataFacetSchemaCatalogError(
            f"{field_name} must be a string."
        )
    if value != value.strip() or not value:
        raise DeclaredPluginMetadataFacetSchemaCatalogError(
            f"{field_name} must not be empty or padded."
        )
    return value
```

- [ ] **Step 6: Run catalog tests to verify green**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_metadata_facet_schema_catalog tests.test_plugin_contract_catalog.DeclaredPluginContractCatalogTests.test_catalog_keeps_metadata_facet_schemas_out_of_named_contracts tests.test_architecture.ArchitectureBoundaryTests.test_source_catalog_paths_do_not_populate_active_capability_registry
```

Expected:

```text
OK
```

- [ ] **Step 7: Commit Task 2**

Run:

```sh
git add branespace/kernel/services/plugins/metadata_facet_schema_catalog.py tests/test_plugin_metadata_facet_schema_catalog.py tests/test_plugin_contract_catalog.py tests/test_architecture.py
git commit -m "Add metadata facet schema source catalog"
```

### Task 3: Dogfood The Source Contract In `core.models`

**Files:**

- Modify: `plugins/core.models/plugin.json`
- Modify: `tests/test_plugin_source_catalog.py`
- Modify: `tests/test_architecture.py`
- Modify: `branespace/kernel/services/plugins/activation.py`
- Modify: `tests/test_plugin_activation.py`

- [ ] **Step 1: Add failing `core.models` source-catalog assertions**

In `tests/test_plugin_source_catalog.py`, add this import:

```python
from branespace.kernel.services.plugins.metadata_facet_schema_catalog import (
    DeclaredPluginMetadataFacetSchemaCatalog,
)
```

Add this constant near the existing `CORE_MODELS_PLUGIN_ID` constants:

```python
CORE_MODEL_PROVIDER_METADATA_FACET_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "description": (
        "Source-only model inference provider metadata facet boundary. "
        "It declares no accepted facet value fields yet."
    ),
}
```

Inside `test_repository_core_models_declares_source_only_model_inference_contract`,
after `capability_catalog`, add:

```python
        metadata_facet_catalog = DeclaredPluginMetadataFacetSchemaCatalog.from_manifests(
            [manifest]
        )
```

Before the active registry assertion, add:

```python
        self.assertEqual(len(manifest.metadata_facet_schemas), 1)
        metadata_facet_schema = manifest.metadata_facet_schemas[0]
        self.assertEqual(metadata_facet_schema.name, "model.infer.provider_metadata")
        self.assertEqual(metadata_facet_schema.schema_id, "model.infer.provider_metadata.v1")
        self.assertEqual(metadata_facet_schema.subject_type, "provider")
        self.assertEqual(metadata_facet_schema.schema, CORE_MODEL_PROVIDER_METADATA_FACET_SCHEMA)
        self.assertEqual(metadata_facet_catalog.count(), 1)
        self.assertEqual(
            [
                (
                    schema.plugin_id,
                    schema.name,
                    schema.schema_id,
                    schema.subject_type,
                    schema.schema,
                )
                for schema in metadata_facet_catalog.schemas()
            ],
            [
                (
                    CORE_MODELS_PLUGIN_ID,
                    "model.infer.provider_metadata",
                    "model.infer.provider_metadata.v1",
                    "provider",
                    CORE_MODEL_PROVIDER_METADATA_FACET_SCHEMA,
                ),
            ],
        )
```

- [ ] **Step 2: Add failing architecture assertion for `core.models`**

In `tests/test_architecture.py`, inside
`test_core_models_manifest_remains_source_only_model_contract_data`, after the
`settings_schema` assertion, add:

```python
        self.assertEqual(
            manifest["metadata_facet_schemas"],
            [
                {
                    "name": "model.infer.provider_metadata",
                    "schema_id": "model.infer.provider_metadata.v1",
                    "subject_type": "provider",
                    "schema": {
                        "type": "object",
                        "additionalProperties": False,
                        "description": (
                            "Source-only model inference provider metadata facet boundary. "
                            "It declares no accepted facet value fields yet."
                        ),
                    },
                },
            ],
        )
```

- [ ] **Step 3: Add failing activation digest guard**

In `tests/test_plugin_activation.py`, add this test after
`test_manifest_contract_digest_is_stable_for_equivalent_manifest_data`:

```python
    def test_manifest_contract_digest_includes_non_empty_metadata_facet_schemas(
        self,
    ) -> None:
        without_schema = plugin_manifest("ai.branespace.fixture")
        with_schema = plugin_manifest(
            "ai.branespace.fixture",
            metadata_facet_schemas=(valid_metadata_facet_schema(),),
        )
        equivalent_with_schema = plugin_manifest(
            "ai.branespace.fixture",
            metadata_facet_schemas=(valid_metadata_facet_schema(),),
        )

        self.assertNotEqual(
            manifest_contract_digest(without_schema),
            manifest_contract_digest(with_schema),
        )
        self.assertEqual(
            manifest_contract_digest(with_schema),
            manifest_contract_digest(equivalent_with_schema),
        )
```

Update the local `plugin_manifest` helper signature:

```python
    metadata_facet_schemas: tuple[dict[str, object], ...] = (),
```

and include the optional field only when non-empty:

```python
    data: dict[str, object] = {
        ...
        "settings_schema": {},
    }
    if metadata_facet_schemas:
        data["metadata_facet_schemas"] = list(metadata_facet_schemas)
    return PluginManifest.from_mapping(data)
```

Add this helper above `event`:

```python
def valid_metadata_facet_schema() -> dict[str, object]:
    return {
        "name": "model.infer.provider_metadata",
        "schema_id": "model.infer.provider_metadata.v1",
        "subject_type": "provider",
        "schema": {
            "type": "object",
            "additionalProperties": False,
        },
    }
```

- [ ] **Step 4: Run tests to verify they fail before manifest/payload changes**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_source_catalog.PluginSourceCatalogTests.test_repository_core_models_declares_source_only_model_inference_contract tests.test_architecture.ArchitectureBoundaryTests.test_core_models_manifest_remains_source_only_model_contract_data tests.test_plugin_activation.PluginActivationTests.test_manifest_contract_digest_includes_non_empty_metadata_facet_schemas
```

Expected: command exits non-zero because `core.models` does not yet declare
the metadata facet schema and `manifest_contract_payload` does not yet include
non-empty metadata facet schemas.

- [ ] **Step 5: Update `core.models` source manifest**

In `plugins/core.models/plugin.json`, add this field after `settings_schema`:

```json
  "metadata_facet_schemas": [
    {
      "name": "model.infer.provider_metadata",
      "schema_id": "model.infer.provider_metadata.v1",
      "subject_type": "provider",
      "schema": {
        "type": "object",
        "additionalProperties": false,
        "description": "Source-only model inference provider metadata facet boundary. It declares no accepted facet value fields yet."
      }
    }
  ]
```

Remember to add a comma after the preceding `"settings_schema": {}` field.

- [ ] **Step 6: Include non-empty metadata facet schemas in activation digest payload**

In `branespace/kernel/services/plugins/activation.py`, update
`manifest_contract_payload` to build a mutable payload and add the optional
field only when non-empty:

```python
def manifest_contract_payload(manifest: PluginManifest) -> Mapping[str, Any]:
    payload: dict[str, Any] = {
        "id": manifest.id,
        "name": manifest.name,
        "version": manifest.version,
        "type": manifest.type,
        "entrypoints": dict(manifest.entrypoints),
        "capabilities": {
            "provides": [
                {"name": capability.name, "risk_class": capability.risk_class.value}
                for capability in manifest.capabilities.provides
            ],
            "requires": list(manifest.capabilities.requires),
        },
        "brane_types": list(manifest.brane_types),
        "relation_types": list(manifest.relation_types),
        "event_types": list(manifest.event_types),
        "projections": list(manifest.projections),
        "streams": list(manifest.streams),
        "migrations": list(manifest.migrations),
        "settings_schema": to_json_compatible(manifest.settings_schema),
    }
    if manifest.metadata_facet_schemas:
        payload["metadata_facet_schemas"] = [
            {
                "name": schema.name,
                "schema_id": schema.schema_id,
                "subject_type": schema.subject_type,
                "schema": to_json_compatible(schema.schema),
            }
            for schema in manifest.metadata_facet_schemas
        ]
    return payload
```

- [ ] **Step 7: Run focused dogfood tests to verify green**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_source_catalog.PluginSourceCatalogTests.test_repository_core_models_declares_source_only_model_inference_contract tests.test_architecture.ArchitectureBoundaryTests.test_core_models_manifest_remains_source_only_model_contract_data tests.test_plugin_activation.PluginActivationTests.test_manifest_contract_digest_includes_non_empty_metadata_facet_schemas
```

Expected:

```text
OK
```

- [ ] **Step 8: Run neighboring source-only and activation tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_source_catalog tests.test_plugin_manifests tests.test_plugin_metadata_facet_schema_catalog tests.test_plugin_contract_catalog tests.test_plugin_activation
```

Expected:

```text
OK
```

- [ ] **Step 9: Commit Task 3**

Run:

```sh
git add plugins/core.models/plugin.json tests/test_plugin_source_catalog.py tests/test_architecture.py branespace/kernel/services/plugins/activation.py tests/test_plugin_activation.py
git commit -m "Declare core models metadata facet schema"
```

### Task 4: Focused Verification

**Files:**

- Verify: `branespace/kernel/domain/plugins.py`
- Verify: `branespace/kernel/services/plugins/metadata_facet_schema_catalog.py`
- Verify: `branespace/kernel/services/plugins/activation.py`
- Verify: `plugins/core.models/plugin.json`
- Verify: touched tests

- [ ] **Step 1: Verify no runtime provider behavior was added**

Run:

```sh
git diff HEAD~3..HEAD -- branespace/kernel/services/capabilities/registry.py branespace/app/services/plugin_runtime branespace/surfaces/http shell/web pyproject.toml
```

Expected: no output.

- [ ] **Step 2: Verify the source-only model plugin remains inert**

Run:

```sh
find plugins/core.models -maxdepth 2 -type f -print
```

Expected:

```text
plugins/core.models/plugin.json
```

- [ ] **Step 3: Run focused unit tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_manifests tests.test_plugin_metadata_facet_schema_catalog tests.test_plugin_contract_catalog tests.test_plugin_source_catalog tests.test_architecture tests.test_plugin_activation
```

Expected:

```text
OK
```

- [ ] **Step 4: Run ruff on touched Python files**

Run:

```sh
.venv/bin/python -m ruff format --check branespace/kernel/domain/plugins.py branespace/kernel/services/plugins/metadata_facet_schema_catalog.py branespace/kernel/services/plugins/activation.py tests/test_plugin_manifests.py tests/test_plugin_metadata_facet_schema_catalog.py tests/test_plugin_contract_catalog.py tests/test_plugin_source_catalog.py tests/test_architecture.py tests/test_plugin_activation.py
.venv/bin/python -m ruff check branespace/kernel/domain/plugins.py branespace/kernel/services/plugins/metadata_facet_schema_catalog.py branespace/kernel/services/plugins/activation.py tests/test_plugin_manifests.py tests/test_plugin_metadata_facet_schema_catalog.py tests/test_plugin_contract_catalog.py tests/test_plugin_source_catalog.py tests/test_architecture.py tests/test_plugin_activation.py
```

Expected: both commands exit 0.

- [ ] **Step 5: Run whitespace and final git checks**

Run:

```sh
git diff --check HEAD~3..HEAD
git status --short --branch
git log --oneline -8
```

Expected: whitespace check is clean; branch is `main`; worktree is clean; the
latest three commits are the Task 1, Task 2, and Task 3 implementation commits.

## Execution Handoff

Use Subagent-Driven execution for this plan. Tasks are sequential:

1. manifest validation;
2. source catalog;
3. `core.models` dogfood and digest;
4. verification.

Do not dispatch Tasks 1-3 in parallel because each task depends on the
previous source shape.
