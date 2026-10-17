from __future__ import annotations

import unittest

from branespace.kernel.domain.extensions.plugins import (
    PluginLifecycleRecord,
    PluginLifecycleState,
    PluginManifest,
)
from branespace.kernel.services.extensions.plugins.activation_preflight import (
    ACTIVATION_MANIFEST_INVALID,
    ACTIVATION_PRIVATE_STORAGE_UNSUPPORTED,
    MANIFEST_VERSION_MISMATCH,
    REQUIRED_CAPABILITY_UNAVAILABLE,
    SOURCE_MANIFEST_CONFLICT,
    SOURCE_MANIFEST_MISSING,
    ActivationManifestCandidate,
    build_activation_preflight_report,
)
from branespace.kernel.services.extensions.plugins.source_catalog import SourceManifestConflict


class PluginActivationPreflightTests(unittest.TestCase):
    def test_empty_preflight_report_has_no_records(self) -> None:
        report = build_activation_preflight_report(
            lifecycle_records=(),
            activation_candidates=(),
            source_conflicts=(),
        )

        self.assertEqual(report.records, ())
        self.assertEqual(report.eligible_count, 0)
        self.assertEqual(report.blocked_count, 0)
        self.assertEqual(report.skipped_count, 0)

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

    def test_private_sql_declaration_is_unsupported_even_when_file_is_missing(self) -> None:
        report = build_activation_preflight_report(
            lifecycle_records=(lifecycle_record("ai.branespace.migrating", state="enabled"),),
            activation_candidates=(
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.migrating",
                    manifest_path="/fixture/plugins/migrating/plugin.json",
                    manifest=plugin_manifest(
                        "ai.branespace.migrating",
                        migrations=("migrations/001_init.sql",),
                    ),
                    missing_migration_paths=("/fixture/plugins/migrating/migrations/001_init.sql",),
                ),
            ),
            source_conflicts=(),
        )

        self.assertEqual(report.eligible_count, 0)
        self.assertEqual(report.blocked_count, 1)
        record = report.records[0]
        self.assertFalse(record.eligible)
        self.assertEqual(record.manifest_version, "0.1.0")
        blocker = record.blockers[0]
        self.assertEqual(blocker.code, ACTIVATION_PRIVATE_STORAGE_UNSUPPORTED)
        self.assertIn("selected instance storage contracts", blocker.detail)

    def test_private_sql_provider_cannot_satisfy_another_plugins_dependency(self) -> None:
        records = tuple(
            lifecycle_record(f"ai.branespace.{name}", state="enabled")
            for name in ("provider", "consumer")
        )
        manifests = (
            plugin_manifest(
                "ai.branespace.provider", provides=("fixture.search",), migrations=("001.sql",)
            ),
            plugin_manifest("ai.branespace.consumer", requires=("fixture.search",)),
        )
        candidates = tuple(
            ActivationManifestCandidate(
                plugin_id=record.plugin_id,
                manifest_path=record.manifest_path,
                manifest=manifest,
            )
            for record, manifest in zip(records, manifests, strict=True)
        )
        report = build_activation_preflight_report(
            lifecycle_records=records,
            activation_candidates=candidates,
            source_conflicts=(),
        )
        self.assertEqual(report.eligible_count, 0)
        self.assertEqual(report.blocked_count, 2)
        by_id = {record.plugin_id: record for record in report.records}
        self.assertEqual(
            by_id["ai.branespace.provider"].blockers[0].code, ACTIVATION_PRIVATE_STORAGE_UNSUPPORTED
        )
        self.assertEqual(
            by_id["ai.branespace.consumer"].blockers[0].code, REQUIRED_CAPABILITY_UNAVAILABLE
        )

    def test_enabled_plugin_missing_required_capability_is_blocked(self) -> None:
        report = build_activation_preflight_report(
            lifecycle_records=(lifecycle_record("ai.branespace.consumer", state="enabled"),),
            activation_candidates=(
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.consumer",
                    manifest_path="/fixture/plugins/consumer/plugin.json",
                    manifest=plugin_manifest(
                        "ai.branespace.consumer",
                        requires=("llm.chat.generate",),
                    ),
                ),
            ),
            source_conflicts=(),
        )

        self.assertEqual(report.eligible_count, 0)
        self.assertEqual(report.blocked_count, 1)
        record = report.records[0]
        self.assertFalse(record.eligible)
        blocker = record.blockers[0]
        self.assertEqual(blocker.code, REQUIRED_CAPABILITY_UNAVAILABLE)
        self.assertIn("llm.chat.generate", blocker.detail)

    def test_inert_context_steward_does_not_satisfy_context_provider_requirement(
        self,
    ) -> None:
        report = build_activation_preflight_report(
            lifecycle_records=(
                lifecycle_record("ai.branespace.consumer", state="enabled"),
                lifecycle_record("ai.branespace.core.context_assembly", state="enabled"),
            ),
            activation_candidates=(
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.consumer",
                    manifest_path="/fixture/plugins/consumer/plugin.json",
                    manifest=plugin_manifest(
                        "ai.branespace.consumer",
                        requires=("context.composer",),
                    ),
                ),
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.core.context_assembly",
                    manifest_path="/fixture/plugins/context_assembly/plugin.json",
                    manifest=plugin_manifest("ai.branespace.core.context_assembly"),
                ),
            ),
            source_conflicts=(),
        )

        records = {record.plugin_id: record for record in report.records}
        self.assertFalse(records["ai.branespace.consumer"].eligible)
        self.assertEqual(
            records["ai.branespace.consumer"].blockers[0].code,
            REQUIRED_CAPABILITY_UNAVAILABLE,
        )
        self.assertTrue(records["ai.branespace.core.context_assembly"].eligible)

    def test_multiple_valid_providers_satisfy_required_capability_without_routing(self) -> None:
        report = build_activation_preflight_report(
            lifecycle_records=(
                lifecycle_record("ai.branespace.consumer", state="enabled"),
                lifecycle_record("ai.branespace.models.anthropic", state="enabled"),
                lifecycle_record("ai.branespace.models.openai", state="enabled"),
            ),
            activation_candidates=(
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.consumer",
                    manifest_path="/fixture/plugins/consumer/plugin.json",
                    manifest=plugin_manifest(
                        "ai.branespace.consumer",
                        requires=("llm.chat.generate",),
                    ),
                ),
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.models.anthropic",
                    manifest_path="/fixture/plugins/anthropic/plugin.json",
                    manifest=plugin_manifest(
                        "ai.branespace.models.anthropic",
                        provides=("llm.chat.generate",),
                    ),
                ),
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.models.openai",
                    manifest_path="/fixture/plugins/openai/plugin.json",
                    manifest=plugin_manifest(
                        "ai.branespace.models.openai",
                        provides=("llm.chat.generate",),
                    ),
                ),
            ),
            source_conflicts=(),
        )

        self.assertEqual(report.eligible_count, 3)
        self.assertEqual(report.blocked_count, 0)
        self.assertEqual(report.skipped_count, 0)
        self.assertEqual(
            [(record.plugin_id, record.blockers) for record in report.records],
            [
                ("ai.branespace.consumer", ()),
                ("ai.branespace.models.anthropic", ()),
                ("ai.branespace.models.openai", ()),
            ],
        )

    def test_provider_with_missing_migration_does_not_satisfy_downstream_consumer(self) -> None:
        report = build_activation_preflight_report(
            lifecycle_records=(
                lifecycle_record("ai.branespace.consumer", state="enabled"),
                lifecycle_record("ai.branespace.provider", state="enabled"),
            ),
            activation_candidates=(
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.consumer",
                    manifest_path="/fixture/plugins/consumer/plugin.json",
                    manifest=plugin_manifest(
                        "ai.branespace.consumer",
                        requires=("fixture.answer",),
                    ),
                ),
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.provider",
                    manifest_path="/fixture/plugins/provider/plugin.json",
                    manifest=plugin_manifest(
                        "ai.branespace.provider",
                        provides=("fixture.answer",),
                        migrations=("migrations/001_init.sql",),
                    ),
                    missing_migration_paths=("/fixture/plugins/provider/migrations/001_init.sql",),
                ),
            ),
            source_conflicts=(),
        )

        self.assertEqual(report.eligible_count, 0)
        self.assertEqual(report.blocked_count, 2)
        self.assertEqual(
            [(record.plugin_id, record.blockers[0].code) for record in report.records],
            [
                ("ai.branespace.consumer", REQUIRED_CAPABILITY_UNAVAILABLE),
                ("ai.branespace.provider", ACTIVATION_PRIVATE_STORAGE_UNSUPPORTED),
            ],
        )

    def test_self_provided_capability_satisfies_own_requirement(self) -> None:
        report = build_activation_preflight_report(
            lifecycle_records=(lifecycle_record("ai.branespace.self_hosted", state="enabled"),),
            activation_candidates=(
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.self_hosted",
                    manifest_path="/fixture/plugins/self_hosted/plugin.json",
                    manifest=plugin_manifest(
                        "ai.branespace.self_hosted",
                        provides=("fixture.self_hosted",),
                        requires=("fixture.self_hosted",),
                    ),
                ),
            ),
            source_conflicts=(),
        )

        self.assertEqual(report.eligible_count, 1)
        self.assertEqual(report.blocked_count, 0)
        self.assertEqual(report.records[0].blockers, ())

    def test_mutual_capability_cycle_is_contract_satisfiable_for_preflight(self) -> None:
        report = build_activation_preflight_report(
            lifecycle_records=(
                lifecycle_record("ai.branespace.cycle_a", state="enabled"),
                lifecycle_record("ai.branespace.cycle_b", state="enabled"),
            ),
            activation_candidates=(
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.cycle_a",
                    manifest_path="/fixture/plugins/cycle_a/plugin.json",
                    manifest=plugin_manifest(
                        "ai.branespace.cycle_a",
                        provides=("fixture.a",),
                        requires=("fixture.b",),
                    ),
                ),
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.cycle_b",
                    manifest_path="/fixture/plugins/cycle_b/plugin.json",
                    manifest=plugin_manifest(
                        "ai.branespace.cycle_b",
                        provides=("fixture.b",),
                        requires=("fixture.a",),
                    ),
                ),
            ),
            source_conflicts=(),
        )

        self.assertEqual(report.eligible_count, 2)
        self.assertEqual(report.blocked_count, 0)
        self.assertEqual(
            [(record.plugin_id, record.blockers) for record in report.records],
            [("ai.branespace.cycle_a", ()), ("ai.branespace.cycle_b", ())],
        )

    def test_provider_with_missing_requirement_does_not_satisfy_downstream_consumer(
        self,
    ) -> None:
        report = build_activation_preflight_report(
            lifecycle_records=(
                lifecycle_record("ai.branespace.consumer", state="enabled"),
                lifecycle_record("ai.branespace.provider", state="enabled"),
            ),
            activation_candidates=(
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.consumer",
                    manifest_path="/fixture/plugins/consumer/plugin.json",
                    manifest=plugin_manifest(
                        "ai.branespace.consumer",
                        requires=("fixture.answer",),
                    ),
                ),
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.provider",
                    manifest_path="/fixture/plugins/provider/plugin.json",
                    manifest=plugin_manifest(
                        "ai.branespace.provider",
                        provides=("fixture.answer",),
                        requires=("fixture.missing_backend",),
                    ),
                ),
            ),
            source_conflicts=(),
        )

        self.assertEqual(report.eligible_count, 0)
        self.assertEqual(report.blocked_count, 2)
        self.assertEqual(
            [
                (record.plugin_id, record.blockers[0].code, record.blockers[0].detail)
                for record in report.records
            ],
            [
                (
                    "ai.branespace.consumer",
                    REQUIRED_CAPABILITY_UNAVAILABLE,
                    "required capability unavailable for ai.branespace.consumer: fixture.answer.",
                ),
                (
                    "ai.branespace.provider",
                    REQUIRED_CAPABILITY_UNAVAILABLE,
                    (
                        "required capability unavailable for ai.branespace.provider: "
                        "fixture.missing_backend."
                    ),
                ),
            ],
        )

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
        self.assertEqual(
            [record.plugin_id for record in report.records],
            ["ai.branespace.disabled", "ai.branespace.installed"],
        )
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

    def test_enabled_plugin_with_manifest_id_mismatch_is_blocked(self) -> None:
        report = build_activation_preflight_report(
            lifecycle_records=(lifecycle_record("ai.branespace.fixture", state="enabled"),),
            activation_candidates=(
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.fixture",
                    manifest_path="/fixture/plugins/fixture/plugin.json",
                    manifest=plugin_manifest("ai.branespace.other"),
                ),
            ),
            source_conflicts=(),
        )

        self.assertEqual(report.eligible_count, 0)
        self.assertEqual(report.blocked_count, 1)
        record = report.records[0]
        self.assertFalse(record.eligible)
        blocker = record.blockers[0]
        self.assertEqual(blocker.code, ACTIVATION_MANIFEST_INVALID)
        self.assertIn("ai.branespace.fixture", blocker.detail)
        self.assertIn("ai.branespace.other", blocker.detail)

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

    def test_enabled_plugin_with_manifest_path_drift_is_blocked(self) -> None:
        report = build_activation_preflight_report(
            lifecycle_records=(
                lifecycle_record(
                    "ai.branespace.fixture",
                    state="enabled",
                    manifest_path="/fixture/plugins/installed/plugin.json",
                ),
            ),
            activation_candidates=(
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.fixture",
                    manifest_path="/fixture/plugins/moved/plugin.json",
                    manifest=plugin_manifest("ai.branespace.fixture"),
                ),
            ),
            source_conflicts=(),
        )

        self.assertEqual(report.blocked_count, 1)
        record = report.records[0]
        self.assertFalse(record.eligible)
        blocker = record.blockers[0]
        self.assertEqual(blocker.code, "manifest_path_mismatch")
        self.assertIn("/fixture/plugins/installed/plugin.json", blocker.detail)
        self.assertIn("/fixture/plugins/moved/plugin.json", blocker.detail)


def lifecycle_record(
    plugin_id: str,
    *,
    state: str,
    version: str = "0.1.0",
    manifest_path: str | None = None,
) -> PluginLifecycleRecord:
    return PluginLifecycleRecord(
        plugin_id=plugin_id,
        name=plugin_id,
        version=version,
        state=PluginLifecycleState(state),
        source_root="/fixture/plugins",
        manifest_path=(
            manifest_path
            if manifest_path is not None
            else f"/fixture/plugins/{plugin_id.rsplit('.', 1)[-1]}/plugin.json"
        ),
        installed_at="2026-06-13T00:00:00.000Z",
        updated_at="2026-06-13T00:00:00.000Z",
    )


def plugin_manifest(
    plugin_id: str,
    *,
    version: str = "0.1.0",
    provides: tuple[str, ...] = (),
    requires: tuple[str, ...] = (),
    migrations: tuple[str, ...] = (),
) -> PluginManifest:
    return PluginManifest.from_mapping(
        {
            "id": plugin_id,
            "name": plugin_id,
            "version": version,
            "type": "feature",
            "entrypoints": {"python": "fixture_runtime:Plugin"},
            "capabilities": {
                "provides": [
                    {"name": capability_name, "risk_class": "low"} for capability_name in provides
                ],
                "requires": list(requires),
            },
            "brane_types": [],
            "relation_types": [],
            "event_types": [],
            "projections": [],
            "streams": [],
            "migrations": list(migrations),
            "settings_schema": {},
        }
    )


if __name__ == "__main__":
    unittest.main()
