from __future__ import annotations

import json
import os
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.plugins.manifest_io import (
    MAX_PLUGIN_MANIFEST_BYTES,
    MAX_PLUGIN_MANIFEST_NUMERIC_TOKEN_BYTES,
    load_plugin_manifest,
)
from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
    PluginLifecycleRecord,
    PluginLifecycleState,
    PluginManifest,
    PluginManifestValidationError,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.services.extensions.plugins.activation import (
    activation_statuses_from_events,
    manifest_contract_digest,
    manifest_contract_payload,
    plugin_is_currently_activated,
)
from branespace.kernel.services.extensions.plugins.source_catalog import (
    is_source_only_contract_manifest,
)
from tests.support.capabilities.capability_contract_fixture import (
    valid_manifest_data,
    valid_package_value,
    valid_reference,
)

FIXTURE_DIGEST = "sha256:3a2919fbaaccb4b049ae48c41e154d3262cc134e8af19878519ecc95941212bb"


class CapabilityContractManifestTests(unittest.TestCase):
    def test_old_manifest_shape_preserves_payload_and_digest(self) -> None:
        manifest = PluginManifest.from_source_mapping(valid_manifest_data())

        self.assertEqual(manifest.capabilities.contracts, ())
        self.assertEqual(manifest.capabilities.provides[0].contract_references, ())
        self.assertEqual(manifest.capabilities.contract_requirements, ())
        self.assertNotIn("contracts", manifest_contract_payload(manifest)["capabilities"])
        self.assertNotIn(
            "contract_references",
            manifest_contract_payload(manifest)["capabilities"]["provides"][0],
        )
        self.assertNotIn(
            "contract_requirements", manifest_contract_payload(manifest)["capabilities"]
        )
        self.assertEqual(manifest_contract_digest(manifest), FIXTURE_DIGEST)

    def test_manifest_accepts_packages_provider_references_and_requirements(self) -> None:
        data = valid_manifest_data()
        reference = valid_reference()
        data["capabilities"] = {
            "contracts": [valid_package_value()],
            "provides": [
                {
                    "name": "fixture.run",
                    "risk_class": "high",
                    "contract_references": [reference],
                }
            ],
            "requires": ["fixture.run"],
            "contract_requirements": [{"name": "fixture.run", "accepts": [reference]}],
        }

        manifest = PluginManifest.from_source_mapping(data)
        payload = manifest_contract_payload(manifest)

        self.assertEqual(manifest.capabilities.contracts[0].contract_id, "fixture.run.v1")
        self.assertEqual(
            manifest.capabilities.provides[0].contract_references[0].contract_digest,
            reference["contract_digest"],
        )
        self.assertEqual(
            manifest.capabilities.contract_requirements[0].accepts[0].contract_id,
            "fixture.run.v1",
        )
        self.assertEqual(payload["capabilities"]["contracts"], [valid_package_value()])
        self.assertEqual(
            payload["capabilities"]["provides"][0]["contract_references"],
            [reference],
        )
        self.assertEqual(
            payload["capabilities"]["contract_requirements"],
            [{"name": "fixture.run", "accepts": [reference]}],
        )

    def test_requirement_must_name_a_required_capability(self) -> None:
        data = valid_manifest_data()
        data["capabilities"]["contract_requirements"] = [
            {"name": "fixture.other", "accepts": [valid_reference()]}
        ]

        with self.assertRaisesRegex(
            PluginManifestValidationError,
            "must also appear in capabilities.requires",
        ):
            PluginManifest.from_source_mapping(data)

    def test_duplicate_reference_identity_is_rejected_even_with_changed_digest(self) -> None:
        data = valid_manifest_data()
        second = valid_reference()
        second["contract_digest"] = "sha256:" + "b" * 64
        data["capabilities"]["provides"][0]["contract_references"] = [
            valid_reference(),
            second,
        ]

        with self.assertRaisesRegex(PluginManifestValidationError, "must not contain duplicates"):
            PluginManifest.from_source_mapping(data)

    def test_contract_only_empty_entrypoint_remains_source_only(self) -> None:
        data = valid_manifest_data()
        data["entrypoints"] = {}
        data["capabilities"] = {
            "contracts": [valid_package_value()],
            "provides": [],
            "requires": [],
            "contract_requirements": [],
        }

        source_manifest = PluginManifest.from_source_mapping(data)

        self.assertEqual(source_manifest.entrypoints, {})
        self.assertTrue(is_source_only_contract_manifest(source_manifest))
        with self.assertRaisesRegex(PluginManifestValidationError, "entrypoints must not be empty"):
            PluginManifest.from_mapping(data)

    def test_source_only_presentation_never_hides_executable_or_effect_declarations(self) -> None:
        data = valid_manifest_data()
        data["entrypoints"] = {}
        data["capabilities"] = {"contracts": [valid_package_value()]}
        for field, value in (
            ("entrypoints", {"python": "fixture_run:register"}),
            ("runtime_artifacts", ["fixture_run.py"]),
            ("streams", ["fixture.events"]),
            ("migrations", ["migrations/001.sql"]),
        ):
            with self.subTest(field=field):
                changed = deepcopy(data)
                changed[field] = value
                self.assertFalse(
                    is_source_only_contract_manifest(PluginManifest.from_source_mapping(changed))
                )
        for field, value in (
            ("contracts", []),
            ("provides", [{"name": "fixture.run", "risk_class": "high"}]),
            ("requires", ["fixture.run"]),
        ):
            with self.subTest(capability_field=field):
                changed = deepcopy(data)
                changed["capabilities"][field] = value
                self.assertFalse(
                    is_source_only_contract_manifest(PluginManifest.from_source_mapping(changed))
                )

    def test_contract_declaration_changes_activation_digest(self) -> None:
        before = PluginManifest.from_source_mapping(valid_manifest_data())
        changed_data = valid_manifest_data()
        changed_data["capabilities"]["contracts"] = [valid_package_value()]
        after = PluginManifest.from_source_mapping(changed_data)

        self.assertNotEqual(manifest_contract_digest(before), manifest_contract_digest(after))

    def test_every_new_contract_surface_is_activation_digest_visible(self) -> None:
        base_data = valid_manifest_data()
        base_data["capabilities"] = {
            "contracts": [valid_package_value()],
            "provides": [
                {
                    "name": "fixture.run",
                    "risk_class": "high",
                    "contract_references": [valid_reference()],
                }
            ],
            "requires": ["fixture.run"],
            "contract_requirements": [{"name": "fixture.run", "accepts": [valid_reference()]}],
        }
        base = PluginManifest.from_source_mapping(base_data)
        base_digest = manifest_contract_digest(base)
        payload = manifest_contract_payload(base)["capabilities"]

        self.assertEqual(
            set(payload),
            {"contracts", "provides", "requires", "contract_requirements"},
        )
        self.assertEqual(
            set(payload["contracts"][0]),
            {
                "contract_id",
                "capability_name",
                "semantic_profile",
                "request_schema",
                "response_schema",
            },
        )
        self.assertEqual(
            set(payload["contracts"][0]["semantic_profile"]),
            {"profile_id", "media_type", "document"},
        )
        self.assertEqual(
            set(payload["contracts"][0]["request_schema"]),
            {"schema_id", "schema_language", "schema"},
        )

        mutations = (
            lambda data: data["capabilities"]["contracts"][0]["semantic_profile"].__setitem__(
                "document", "Changed semantics."
            ),
            lambda data: data["capabilities"]["contracts"][0]["response_schema"][
                "schema"
            ].__setitem__("properties", {"optional": {"type": "string"}}),
            lambda data: data["capabilities"]["provides"][0]["contract_references"][0].__setitem__(
                "contract_digest", "sha256:" + "b" * 64
            ),
            lambda data: data["capabilities"]["contract_requirements"][0]["accepts"][0].__setitem__(
                "contract_digest", "sha256:" + "c" * 64
            ),
        )

        for index, mutate in enumerate(mutations):
            changed_data = deepcopy(base_data)
            mutate(changed_data)
            changed = PluginManifest.from_source_mapping(changed_data)
            with self.subTest(mutation=index):
                self.assertNotEqual(manifest_contract_digest(changed), base_digest)

    def test_unresolved_reference_does_not_block_activation_manifest_validation(self) -> None:
        data = valid_manifest_data()
        data["capabilities"]["provides"][0]["contract_references"] = [valid_reference()]
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "plugins"
            path = root / "fixture.run" / "plugin.json"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(data), encoding="utf-8")

            discovery = discover_source_plugins([root])
            candidates = discover_activation_manifest_candidates(discovery)

        self.assertEqual(discovery.errors, ())
        self.assertEqual(discovery.conflicts, ())
        self.assertEqual(len(candidates), 1)
        self.assertIsNotNone(candidates[0].manifest)
        self.assertIsNone(candidates[0].validation_error)

    def test_changed_reference_stales_activation_and_new_success_restores_it(self) -> None:
        before = PluginManifest.from_mapping(valid_manifest_data())
        changed_data = valid_manifest_data()
        changed_data["capabilities"]["provides"][0]["contract_references"] = [valid_reference()]
        after = PluginManifest.from_mapping(changed_data)
        lifecycle = PluginLifecycleRecord(
            plugin_id="fixture.run",
            name="Fixture Run",
            version="0.1.0",
            state=PluginLifecycleState.ENABLED,
            source_root="/plugins",
            manifest_path="/plugins/fixture.run/plugin.json",
            installed_at="2026-07-11T00:00:00.000Z",
            updated_at="2026-07-11T00:00:00.000Z",
        )
        old_success = activation_success_event(sequence=1, manifest=before)
        old_statuses = activation_statuses_from_events([old_success])

        self.assertTrue(
            plugin_is_currently_activated(
                lifecycle_record=lifecycle,
                manifest_path="/plugins/fixture.run/plugin.json",
                manifest=before,
                statuses=old_statuses,
            )
        )
        self.assertFalse(
            plugin_is_currently_activated(
                lifecycle_record=lifecycle,
                manifest_path="/plugins/fixture.run/plugin.json",
                manifest=after,
                statuses=old_statuses,
            )
        )

        new_statuses = activation_statuses_from_events(
            [old_success, activation_success_event(sequence=2, manifest=after)]
        )

        self.assertTrue(
            plugin_is_currently_activated(
                lifecycle_record=lifecycle,
                manifest_path="/plugins/fixture.run/plugin.json",
                manifest=after,
                statuses=new_statuses,
            )
        )


class BoundedPluginManifestLoaderTests(unittest.TestCase):
    def test_loader_accepts_exact_byte_limit_and_rejects_limit_plus_one(self) -> None:
        exact = manifest_json_with_exact_size(MAX_PLUGIN_MANIFEST_BYTES)
        oversized = exact + b" "
        with tempfile.TemporaryDirectory() as tmpdir:
            exact_path = Path(tmpdir) / "exact.json"
            oversized_path = Path(tmpdir) / "oversized.json"
            exact_path.write_bytes(exact)
            oversized_path.write_bytes(oversized)

            manifest = load_plugin_manifest(exact_path)
            with self.assertRaisesRegex(
                PluginManifestValidationError,
                f"must not exceed {MAX_PLUGIN_MANIFEST_BYTES} bytes",
            ):
                load_plugin_manifest(oversized_path)

        self.assertEqual(manifest.id, "fixture.run")

    def test_loader_rejects_invalid_utf8_before_manifest_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "plugin.json"
            path.write_bytes(b'{"id":"fixture.run"}\xff')

            with self.assertRaisesRegex(
                PluginManifestValidationError,
                "plugin manifest must be valid JSON",
            ):
                load_plugin_manifest(path)

    def test_loader_has_exact_numeric_token_limit(self) -> None:
        accepted = valid_manifest_data()
        accepted["settings_schema"] = {"value": int("9" * MAX_PLUGIN_MANIFEST_NUMERIC_TOKEN_BYTES)}
        accepted_json = json.dumps(accepted, separators=(",", ":"))
        rejected_json = accepted_json.replace(
            "9" * MAX_PLUGIN_MANIFEST_NUMERIC_TOKEN_BYTES,
            "9" * (MAX_PLUGIN_MANIFEST_NUMERIC_TOKEN_BYTES + 1),
            1,
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            accepted_path = Path(tmpdir) / "accepted.json"
            rejected_path = Path(tmpdir) / "rejected.json"
            accepted_path.write_text(accepted_json, encoding="utf-8")
            rejected_path.write_text(rejected_json, encoding="utf-8")

            manifest = load_plugin_manifest(accepted_path)
            with self.assertRaisesRegex(
                PluginManifestValidationError,
                "plugin manifest must be valid JSON",
            ):
                load_plugin_manifest(rejected_path)

        self.assertEqual(
            manifest.settings_schema["value"],
            int("9" * MAX_PLUGIN_MANIFEST_NUMERIC_TOKEN_BYTES),
        )

    def test_loader_has_exact_floating_numeric_token_limit(self) -> None:
        accepted_token = "0." + "1" * (MAX_PLUGIN_MANIFEST_NUMERIC_TOKEN_BYTES - 2)
        rejected_token = accepted_token + "1"
        accepted_json = json.dumps(valid_manifest_data(), separators=(",", ":")).replace(
            '"settings_schema":{"type":"object"}',
            f'"settings_schema":{{"value":{accepted_token}}}',
        )
        rejected_json = accepted_json.replace(accepted_token, rejected_token, 1)
        with tempfile.TemporaryDirectory() as tmpdir:
            accepted_path = Path(tmpdir) / "accepted.json"
            rejected_path = Path(tmpdir) / "rejected.json"
            accepted_path.write_text(accepted_json, encoding="utf-8")
            rejected_path.write_text(rejected_json, encoding="utf-8")

            manifest = load_plugin_manifest(accepted_path)
            with self.assertRaisesRegex(
                PluginManifestValidationError,
                "plugin manifest must be valid JSON",
            ):
                load_plugin_manifest(rejected_path)

        self.assertIsInstance(manifest.settings_schema["value"], float)

    def test_loader_rejects_symlinks_and_non_regular_files_before_reading(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            regular = root / "regular.json"
            regular.write_text(json.dumps(valid_manifest_data()), encoding="utf-8")
            symlink = root / "symlink.json"
            symlink.symlink_to(regular)

            with self.assertRaisesRegex(
                PluginManifestValidationError,
                "plugin manifest must be a regular file",
            ):
                load_plugin_manifest(symlink)

            if hasattr(os, "mkfifo"):
                fifo = root / "manifest.fifo"
                os.mkfifo(fifo)
                with self.assertRaisesRegex(
                    PluginManifestValidationError,
                    "plugin manifest must be a regular file",
                ):
                    load_plugin_manifest(fifo)

    def test_loader_rejects_same_inode_mutation_after_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "plugin.json"
            path.write_text(json.dumps(valid_manifest_data()), encoding="utf-8")
            real_fstat = os.fstat
            fstat_calls = 0

            def mutate_before_post_read_fstat(descriptor: int) -> os.stat_result:
                nonlocal fstat_calls
                fstat_calls += 1
                if fstat_calls == 2:
                    with path.open("ab") as manifest_file:
                        manifest_file.write(b" ")
                return real_fstat(descriptor)

            with (
                patch(
                    "branespace.app.runtime.plugins.manifest_io.os.fstat",
                    side_effect=mutate_before_post_read_fstat,
                ),
                self.assertRaisesRegex(
                    PluginManifestValidationError,
                    "plugin manifest must be a stable regular file",
                ),
            ):
                load_plugin_manifest(path)

        self.assertEqual(fstat_calls, 2)

    def test_loader_rejects_non_json_numeric_constants(self) -> None:
        data = valid_manifest_data()
        manifest_json = json.dumps(data).replace(
            '"settings_schema": {"type": "object"}',
            '"settings_schema": {"value": NaN}',
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "plugin.json"
            path.write_text(manifest_json, encoding="utf-8")

            with self.assertRaisesRegex(
                PluginManifestValidationError,
                "plugin manifest must be valid JSON",
            ):
                load_plugin_manifest(path)


def manifest_json_with_exact_size(size: int) -> bytes:
    data = valid_manifest_data()
    data["settings_schema"] = {"padding": ""}
    base = json.dumps(data, separators=(",", ":")).encode()
    padding_size = size - len(base)
    if padding_size < 0:
        raise AssertionError("fixture base exceeds requested size")
    data["settings_schema"] = {"padding": "x" * padding_size}
    encoded = json.dumps(data, separators=(",", ":")).encode()
    if len(encoded) != size:
        raise AssertionError("fixture did not reach exact size")
    return encoded


def activation_success_event(*, sequence: int, manifest: PluginManifest) -> Event:
    return Event(
        sequence=sequence,
        id=f"event-{sequence}",
        event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
        actor_id="user",
        source=PLUGIN_EVENT_SOURCE,
        payload={
            "plugin_id": manifest.id,
            "version": manifest.version,
            "manifest_path": "/plugins/fixture.run/plugin.json",
            "manifest_digest": manifest_contract_digest(manifest),
        },
        created_at="2026-07-11T00:00:00.000Z",
    )


if __name__ == "__main__":
    unittest.main()
