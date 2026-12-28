from __future__ import annotations

import unittest
from dataclasses import replace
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
    ActivationManifestCandidate,
    PluginActivationPreflightRecord,
    PluginActivationPreflightReport,
    build_activation_preflight_report,
)
from branespace.kernel.services.extensions.plugins.source_catalog import SourceManifestConflict
from tests.support.extensions.plugin_activation import plugin_manifest


class PluginActivationPreflightTests(unittest.TestCase):
    def assert_blocked(
        self, report: PluginActivationPreflightReport, code: str, *details: str
    ) -> PluginActivationPreflightRecord:
        self.assertEqual(report.eligible_count, 0)
        self.assertEqual(report.blocked_count, 1)
        (record,) = report.records
        self.assertFalse(record.eligible)
        self.assertEqual(record.lifecycle_version, "0.1.0")
        (blocker,) = record.blockers
        self.assertEqual(blocker.code, code)
        for fragment in details:
            self.assertIn(fragment, blocker.detail)
        return record

    def assert_downstream_blocked(
        self, report: PluginActivationPreflightReport, provider_code: str
    ) -> None:
        self.assertEqual(report.eligible_count, 0)
        self.assertEqual(report.blocked_count, 2)
        self.assertEqual(
            [(r.plugin_id, r.blockers[0].code) for r in report.records],
            [
                ("ai.branespace.consumer", REQUIRED_CAPABILITY_UNAVAILABLE),
                ("ai.branespace.provider", provider_code),
            ],
        )

    def test_provider_with_missing_migration_does_not_satisfy_downstream_consumer(self) -> None:
        consumer, provider = "ai.branespace.consumer", "ai.branespace.provider"
        report = preflight(
            enabled_records(consumer, provider),
            candidate(consumer, requires=("fixture.answer",)),
            missing_migration(provider, provides=("fixture.answer",)),
        )
        self.assert_downstream_blocked(report, ACTIVATION_PRIVATE_STORAGE_UNSUPPORTED)

    def test_enabled_plugin_rejects_manifest_identity_drift(self) -> None:
        plugin = "ai.branespace.fixture"
        other = "ai.branespace.other"
        installed = "/fixture/plugins/installed/plugin.json"
        moved = "/fixture/plugins/moved/plugin.json"
        (record,) = enabled_records(plugin)
        for lifecycle, manifest, code, details in (
            (
                record,
                replace(candidate(plugin), manifest=plugin_manifest(other)),
                ACTIVATION_MANIFEST_INVALID,
                (plugin, other),
            ),
            (
                record,
                candidate(plugin, version="0.2.0"),
                MANIFEST_VERSION_MISMATCH,
                ("0.1.0", "0.2.0"),
            ),
            (
                replace(record, manifest_path=installed),
                replace(candidate(plugin), manifest_path=moved),
                "manifest_path_mismatch",
                (installed, moved),
            ),
        ):
            with self.subTest(code=code):
                result = self.assert_blocked(preflight((lifecycle,), manifest), code, *details)
                if code == MANIFEST_VERSION_MISMATCH:
                    self.assertEqual(result.manifest_version, "0.2.0")


def missing_migration(
    plugin_id: str, *, provides: tuple[str, ...] = ()
) -> ActivationManifestCandidate:
    path = "migrations/001_init.sql"
    return replace(
        candidate(plugin_id, migrations=(path,), provides=provides),
        missing_migration_paths=(f"/fixture/plugins/{plugin_id.rsplit('.', 1)[-1]}/{path}",),
    )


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
) -> PluginLifecycleRecord:
    return PluginLifecycleRecord(
        plugin_id=plugin_id,
        name=plugin_id,
        version="0.1.0",
        state=PluginLifecycleState(state),
        source_root="/fixture/plugins",
        manifest_path=fixture_manifest_path(plugin_id),
        installed_at="2026-06-13T00:00:00.000Z",
        updated_at="2026-06-13T00:00:00.000Z",
    )


if __name__ == "__main__":
    unittest.main()
