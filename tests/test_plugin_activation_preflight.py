from __future__ import annotations

import unittest

from branespace.kernel.domain.plugins import (
    PluginLifecycleRecord,
    PluginLifecycleState,
    PluginManifest,
)
from branespace.kernel.services.plugins.activation_preflight import (
    ACTIVATION_MANIFEST_INVALID,
    MANIFEST_VERSION_MISMATCH,
    SOURCE_MANIFEST_CONFLICT,
    SOURCE_MANIFEST_MISSING,
    ActivationManifestCandidate,
    build_activation_preflight_report,
)
from branespace.kernel.services.plugins.source_catalog import SourceManifestConflict


class PluginActivationPreflightTests(unittest.TestCase):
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


def lifecycle_record(
    plugin_id: str,
    *,
    state: str,
    version: str = "0.1.0",
) -> PluginLifecycleRecord:
    return PluginLifecycleRecord(
        plugin_id=plugin_id,
        name=plugin_id,
        version=version,
        state=PluginLifecycleState(state),
        source_root="/fixture/plugins",
        manifest_path=f"/fixture/plugins/{plugin_id.rsplit('.', 1)[-1]}/plugin.json",
        installed_at="2026-06-13T00:00:00.000Z",
        updated_at="2026-06-13T00:00:00.000Z",
    )


def plugin_manifest(plugin_id: str, *, version: str = "0.1.0") -> PluginManifest:
    return PluginManifest.from_mapping(
        {
            "id": plugin_id,
            "name": plugin_id,
            "version": version,
            "type": "feature",
            "entrypoints": {"python": "fixture_runtime:Plugin"},
            "capabilities": {"provides": [], "requires": []},
            "brane_types": [],
            "relation_types": [],
            "event_types": [],
            "projections": [],
            "streams": [],
            "permissions": [],
            "migrations": [],
            "settings_schema": {},
        }
    )


if __name__ == "__main__":
    unittest.main()
