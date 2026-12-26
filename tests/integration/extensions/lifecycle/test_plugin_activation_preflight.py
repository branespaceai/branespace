from __future__ import annotations

import unittest
from typing import Any

from branespace.kernel.domain.extensions.plugins import (
    PluginLifecycleRecord,
    PluginLifecycleState,
)
from branespace.kernel.services.extensions.plugins.activation_preflight import (
    ACTIVATION_MANIFEST_INVALID,
    ACTIVATION_PRIVATE_STORAGE_UNSUPPORTED,
    MANIFEST_VERSION_MISMATCH,
    REQUIRED_CAPABILITY_UNAVAILABLE,
    SOURCE_MANIFEST_CONFLICT,
    SOURCE_MANIFEST_MISSING,
    ActivationManifestCandidate,
    PluginActivationPreflightReport,
    build_activation_preflight_report,
)
from branespace.kernel.services.extensions.plugins.source_catalog import SourceManifestConflict
from tests.support.extensions.plugin_activation import plugin_manifest


class PluginActivationPreflightTests(unittest.TestCase):
    def test_empty_preflight_report_has_no_records(self) -> None:
        report = preflight(())

        self.assertEqual(report.records, ())
        self.assertEqual(report.eligible_count, 0)
        self.assertEqual(report.blocked_count, 0)
        self.assertEqual(report.skipped_count, 0)

    def test_enabled_plugin_with_valid_activation_manifest_is_eligible(self) -> None:
        report = preflight(
            enabled_records("ai.branespace.fixture"),
            candidate("ai.branespace.fixture"),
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
        report = preflight(
            enabled_records("ai.branespace.migrating"),
            ActivationManifestCandidate(
                plugin_id="ai.branespace.migrating",
                manifest_path="/fixture/plugins/migrating/plugin.json",
                manifest=plugin_manifest(
                    "ai.branespace.migrating",
                    migrations=("migrations/001_init.sql",),
                ),
                missing_migration_paths=("/fixture/plugins/migrating/migrations/001_init.sql",),
            ),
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
        records = enabled_records("ai.branespace.provider", "ai.branespace.consumer")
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
        report = preflight(records, *candidates)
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
        report = preflight(
            enabled_records("ai.branespace.consumer"),
            candidate("ai.branespace.consumer", requires=("llm.chat.generate",)),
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
        report = preflight(
            enabled_records("ai.branespace.consumer", "ai.branespace.core.context_assembly"),
            candidate("ai.branespace.consumer", requires=("context.composer",)),
            candidate("ai.branespace.core.context_assembly"),
        )

        records = {record.plugin_id: record for record in report.records}
        self.assertFalse(records["ai.branespace.consumer"].eligible)
        self.assertEqual(
            records["ai.branespace.consumer"].blockers[0].code,
            REQUIRED_CAPABILITY_UNAVAILABLE,
        )
        self.assertTrue(records["ai.branespace.core.context_assembly"].eligible)

    def test_multiple_valid_providers_satisfy_required_capability_without_routing(self) -> None:
        report = preflight(
            enabled_records(
                "ai.branespace.consumer",
                "ai.branespace.models.anthropic",
                "ai.branespace.models.openai",
            ),
            candidate("ai.branespace.consumer", requires=("llm.chat.generate",)),
            candidate("ai.branespace.models.anthropic", provides=("llm.chat.generate",)),
            candidate("ai.branespace.models.openai", provides=("llm.chat.generate",)),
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
        report = preflight(
            enabled_records("ai.branespace.consumer", "ai.branespace.provider"),
            candidate("ai.branespace.consumer", requires=("fixture.answer",)),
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
        report = preflight(
            enabled_records("ai.branespace.self_hosted"),
            candidate(
                "ai.branespace.self_hosted",
                provides=("fixture.self_hosted",),
                requires=("fixture.self_hosted",),
            ),
        )

        self.assertEqual(report.eligible_count, 1)
        self.assertEqual(report.blocked_count, 0)
        self.assertEqual(report.records[0].blockers, ())

    def test_mutual_capability_cycle_is_contract_satisfiable_for_preflight(self) -> None:
        report = preflight(
            enabled_records("ai.branespace.cycle_a", "ai.branespace.cycle_b"),
            candidate("ai.branespace.cycle_a", provides=("fixture.a",), requires=("fixture.b",)),
            candidate("ai.branespace.cycle_b", provides=("fixture.b",), requires=("fixture.a",)),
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
        report = preflight(
            enabled_records("ai.branespace.consumer", "ai.branespace.provider"),
            candidate("ai.branespace.consumer", requires=("fixture.answer",)),
            candidate(
                "ai.branespace.provider",
                provides=("fixture.answer",),
                requires=("fixture.missing_backend",),
            ),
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
        report = preflight(
            (
                lifecycle_record("ai.branespace.installed", state="installed"),
                lifecycle_record("ai.branespace.disabled", state="disabled"),
            )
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
        report = preflight(enabled_records("ai.branespace.missing"))

        self.assertEqual(report.eligible_count, 0)
        self.assertEqual(report.blocked_count, 1)
        blocker = report.records[0].blockers[0]
        self.assertEqual(blocker.code, SOURCE_MANIFEST_MISSING)
        self.assertIn("ai.branespace.missing", blocker.detail)

    def test_enabled_plugin_with_source_conflict_is_blocked(self) -> None:
        report = preflight(
            enabled_records("ai.branespace.duplicate"),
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
        report = preflight(
            enabled_records("ai.branespace.invalid"),
            ActivationManifestCandidate(
                plugin_id="ai.branespace.invalid",
                manifest_path="/fixture/plugins/invalid/plugin.json",
                validation_error="entrypoints must not be empty.",
            ),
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
        report = preflight(
            enabled_records("ai.branespace.fixture"),
            ActivationManifestCandidate(
                plugin_id="ai.branespace.fixture",
                manifest_path="/fixture/plugins/fixture/plugin.json",
                manifest=plugin_manifest("ai.branespace.other"),
            ),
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
        report = preflight(
            (lifecycle_record("ai.branespace.fixture", state="enabled", version="0.1.0"),),
            candidate("ai.branespace.fixture", version="0.2.0"),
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
        report = preflight(
            (
                lifecycle_record(
                    "ai.branespace.fixture",
                    state="enabled",
                    manifest_path="/fixture/plugins/installed/plugin.json",
                ),
            ),
            ActivationManifestCandidate(
                plugin_id="ai.branespace.fixture",
                manifest_path="/fixture/plugins/moved/plugin.json",
                manifest=plugin_manifest("ai.branespace.fixture"),
            ),
        )

        self.assertEqual(report.blocked_count, 1)
        record = report.records[0]
        self.assertFalse(record.eligible)
        blocker = record.blockers[0]
        self.assertEqual(blocker.code, "manifest_path_mismatch")
        self.assertIn("/fixture/plugins/installed/plugin.json", blocker.detail)
        self.assertIn("/fixture/plugins/moved/plugin.json", blocker.detail)


def preflight(
    records: tuple[PluginLifecycleRecord, ...],
    *candidates: ActivationManifestCandidate,
    source_conflicts: tuple[SourceManifestConflict, ...] = (),
) -> PluginActivationPreflightReport:
    return build_activation_preflight_report(
        lifecycle_records=records,
        activation_candidates=candidates,
        source_conflicts=source_conflicts,
    )


def enabled_records(*plugin_ids: str) -> tuple[PluginLifecycleRecord, ...]:
    return tuple(lifecycle_record(plugin_id, state="enabled") for plugin_id in plugin_ids)


def fixture_manifest_path(plugin_id: str) -> str:
    return f"/fixture/plugins/{plugin_id.rsplit('.', 1)[-1]}/plugin.json"


def candidate(plugin_id: str, **manifest_fields: Any) -> ActivationManifestCandidate:
    return ActivationManifestCandidate(
        plugin_id=plugin_id,
        manifest_path=fixture_manifest_path(plugin_id),
        manifest=plugin_manifest(plugin_id, **manifest_fields),
    )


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
            manifest_path if manifest_path is not None else fixture_manifest_path(plugin_id)
        ),
        installed_at="2026-06-13T00:00:00.000Z",
        updated_at="2026-06-13T00:00:00.000Z",
    )


if __name__ == "__main__":
    unittest.main()
