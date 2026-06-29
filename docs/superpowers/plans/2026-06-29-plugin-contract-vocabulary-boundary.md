# Plugin Contract Vocabulary Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Encode the accepted ADR-064 vocabulary boundary with focused guard tests and no runtime behavior.

**Architecture:** This plan changes tests only. It verifies that generic ad-hoc extension contracts cannot enter the manifest without a separate ADR/schema change, and that settings schemas remain a separate source declaration family rather than generic named contracts. It does not change manifest schema, plugin manifests, runtime loading, activation, HTTP, Web Shell, providers, migrations, settings writes, secrets, chat, agents, memory, or artifacts.

**Tech Stack:** Python `unittest`, existing plugin manifest validation, existing declared plugin contract catalog, `ruff`, `git diff --check`.

---

## Boundary Summary

ADR-064 is accepted. The implementation checkpoint should enforce only two
current boundaries:

1. `extension_contracts` remains an unknown manifest field. A generic ad-hoc
   extension-contract mechanism requires a separate ADR before schema work.
2. `settings_schema` remains a settings schema declaration and is not folded
   into `DeclaredPluginContractCatalog`, which currently lists only brane,
   relation, event, projection, and stream declarations.

Do not add production code. If either guard fails against current production
code, stop and report the drift instead of expanding behavior.

## File Structure

Modify only:

- `tests/test_plugin_manifests.py`
  - Add one explicit manifest validation guard for `extension_contracts`.

- `tests/test_plugin_contract_catalog.py`
  - Add one catalog guard proving non-empty settings schemas are not generic
    named plugin contracts.
  - Extend the local test helper to accept an optional `settings_schema`
    fixture value.

Do not modify:

- `branespace/kernel/domain/plugins.py`;
- `branespace/kernel/services/plugins/contract_catalog.py`;
- `branespace/kernel/services/plugins/settings_schema_catalog.py`;
- `plugins/core.settings/plugin.json`;
- runtime, HTTP, Web Shell, migration, or app composition files.

## Task 1: Guard Future Extension Contracts Behind A Separate ADR

**Files:**

- Modify: `tests/test_plugin_manifests.py`

- [ ] **Step 1: Add the manifest validation guard**

In `tests/test_plugin_manifests.py`, add this test after
`test_manifest_rejects_unknown_top_level_fields`:

```python
    def test_source_manifest_rejects_extension_contracts_until_separately_designed(
        self,
    ) -> None:
        data = valid_manifest_data()
        data["extension_contracts"] = []

        with (
            self.assertRaisesRegex(
                PluginManifestValidationError,
                "plugin manifest contains unknown fields: extension_contracts.",
            ),
        ):
            PluginManifest.from_source_mapping(data)
```

This uses source validation because ADR-064 is about source declarations.

- [ ] **Step 2: Run the new guard test**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_manifests.PluginManifestTests.test_source_manifest_rejects_extension_contracts_until_separately_designed
```

Expected:

```text
OK
```

If the test fails, do not edit production code in this task. Report that the
current manifest schema no longer rejects `extension_contracts`.

- [ ] **Step 3: Commit Task 1**

Run:

```sh
git add tests/test_plugin_manifests.py
git commit -m "Guard extension contract manifest boundary"
```

## Task 2: Guard Settings Schema As A Separate Contract Family

**Files:**

- Modify: `tests/test_plugin_contract_catalog.py`

- [ ] **Step 1: Add the settings schema catalog exclusion guard**

In `tests/test_plugin_contract_catalog.py`, add this test after
`test_catalog_lists_declared_plugin_contracts_without_activation`:

```python
    def test_catalog_keeps_settings_schemas_out_of_named_contracts(self) -> None:
        manifest = plugin_manifest(
            "ai.branespace.fixture.settings",
            settings_schema={
                "type": "object",
                "properties": {
                    "theme": {"type": "string"},
                },
            },
        )

        catalog = DeclaredPluginContractCatalog.from_manifests([manifest])

        self.assertEqual(catalog.declarations(), ())
        for kind in PluginContractKind:
            with self.subTest(kind=kind):
                self.assertEqual(catalog.count_for_kind(kind), 0)
```

- [ ] **Step 2: Extend the local test helper**

In the same file, update the `plugin_manifest` helper signature:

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
) -> PluginManifest:
```

Update the helper body so the manifest uses the supplied schema:

```python
            "settings_schema": settings_schema if settings_schema is not None else {},
```

Do not change the helper's capability fixture or the existing named contract
list behavior.

- [ ] **Step 3: Run the new catalog guard test**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_contract_catalog.DeclaredPluginContractCatalogTests.test_catalog_keeps_settings_schemas_out_of_named_contracts
```

Expected:

```text
OK
```

If the test fails, do not edit production code in this task. Report that the
generic contract catalog now includes settings schemas.

- [ ] **Step 4: Commit Task 2**

Run:

```sh
git add tests/test_plugin_contract_catalog.py
git commit -m "Guard settings schema contract catalog boundary"
```

## Task 3: Focused Verification And Boundary Review

**Files:**

- Verify: `tests/test_plugin_manifests.py`
- Verify: `tests/test_plugin_contract_catalog.py`
- Verify: `tests/test_plugin_settings_schema_catalog.py`
- Verify: `tests/test_architecture.py`

- [ ] **Step 1: Run focused unit tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_plugin_manifests tests.test_plugin_contract_catalog tests.test_plugin_settings_schema_catalog tests.test_architecture
```

Expected: all tests pass.

- [ ] **Step 2: Run focused ruff check**

Run:

```sh
.venv/bin/python -m ruff check tests/test_plugin_manifests.py tests/test_plugin_contract_catalog.py
```

Expected:

```text
All checks passed!
```

- [ ] **Step 3: Run focused ruff format check**

Run:

```sh
.venv/bin/python -m ruff format --check tests/test_plugin_manifests.py tests/test_plugin_contract_catalog.py
```

Expected:

```text
2 files already formatted
```

- [ ] **Step 4: Run whitespace verification**

Run:

```sh
git diff --check
```

Expected: no output and exit code `0`.

- [ ] **Step 5: Review changed files**

Run:

```sh
git diff --stat HEAD~2..HEAD
git diff --name-only HEAD~2..HEAD
```

Expected changed files:

```text
tests/test_plugin_contract_catalog.py
tests/test_plugin_manifests.py
```

Confirm no files under these paths changed:

```text
branespace/
plugins/
shell/
docs/
```

## Task 4: Final State Check

**Files:**

- Review: git history and status only.

- [ ] **Step 1: Confirm clean worktree**

Run:

```sh
git status --short --branch
```

Expected:

```text
## main
```

- [ ] **Step 2: Confirm latest commits**

Run:

```sh
git log --oneline -5
```

Expected latest commits:

```text
Guard settings schema contract catalog boundary
Guard extension contract manifest boundary
Plan plugin contract vocabulary guards
Accept plugin contract vocabulary boundary
```

## Plan Self-Review

- ADR-064 coverage: the plan guards the two immediate vocabulary risks that
  can be encoded without schema changes.
- Scope discipline: the plan changes tests only and forbids production code
  edits if current behavior has drifted.
- Runtime boundary: no runtime, provider, activation, HTTP, Web Shell,
  migration, settings write, secret, chat, agent, memory, artifact, or
  extension-contract behavior is added.
- Current code fit: existing manifest validation and contract catalog behavior
  should already satisfy these guards.
- Next step after execution: if both guards pass, continue with the next
  source-only core plugin contract ADR rather than adding machinery.
