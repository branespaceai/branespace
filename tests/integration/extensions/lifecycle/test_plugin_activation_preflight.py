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
    SOURCE_MANIFEST_CONFLICT,
    SOURCE_MANIFEST_MISSING,
    ActivationManifestCandidate,
    PluginActivationPreflightRecord,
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

    def test_satisfiable_capability_graphs_are_eligible_without_routing(self) -> None:
        fixture = "ai.branespace.fixture"
        consumer = "ai.branespace.consumer"
        anthropic, openai = "ai.branespace.models.anthropic", "ai.branespace.models.openai"
        host = "ai.branespace.self_hosted"
        a, b = "ai.branespace.cycle_a", "ai.branespace.cycle_b"
        for ids, manifests in (
            ((fixture,), (candidate(fixture),)),
            (
                (consumer, anthropic, openai),
                (
                    candidate(consumer, requires=("llm.chat.generate",)),
                    candidate(anthropic, provides=("llm.chat.generate",)),
                    candidate(openai, provides=("llm.chat.generate",)),
                ),
            ),
            (
                (host,),
                (
                    candidate(
                        host, provides=("fixture.self_hosted",), requires=("fixture.self_hosted",)
                    ),
                ),
            ),
            (
                (a, b),
                (
                    candidate(a, provides=("fixture.a",), requires=("fixture.b",)),
                    candidate(b, provides=("fixture.b",), requires=("fixture.a",)),
                ),
            ),
        ):
            with self.subTest(plugins=ids):
                report = preflight(enabled_records(*ids), *manifests)
                self.assertEqual(report.eligible_count, len(ids))
                self.assertEqual(report.blocked_count, 0)
                self.assertEqual(report.skipped_count, 0)
                self.assertEqual(tuple(r.plugin_id for r in report.records), ids)
                for record in report.records:
                    self.assertTrue(record.eligible)
                    self.assertEqual(record.blockers, ())
                    self.assertEqual(record.lifecycle_version, "0.1.0")
                    self.assertEqual(record.manifest_version, "0.1.0")
                    if record.plugin_id == fixture:
                        self.assertEqual(
                            record.manifest_path, "/fixture/plugins/fixture/plugin.json"
                        )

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

    def test_private_sql_declaration_is_unsupported_even_when_file_is_missing(self) -> None:
        plugin = "ai.branespace.migrating"
        record = self.assert_blocked(
            preflight(enabled_records(plugin), missing_migration(plugin)),
            ACTIVATION_PRIVATE_STORAGE_UNSUPPORTED,
            "selected instance storage contracts",
        )
        self.assertEqual(record.manifest_version, "0.1.0")

    def test_enabled_plugin_missing_required_capability_is_blocked(self) -> None:
        plugin = "ai.branespace.consumer"
        self.assert_blocked(
            preflight(enabled_records(plugin), candidate(plugin, requires=("llm.chat.generate",))),
            REQUIRED_CAPABILITY_UNAVAILABLE,
            "llm.chat.generate",
        )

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

    def test_private_sql_provider_cannot_satisfy_another_plugins_dependency(self) -> None:
        provider, consumer = "ai.branespace.provider", "ai.branespace.consumer"
        report = preflight(
            enabled_records(provider, consumer),
            candidate(provider, provides=("fixture.search",), migrations=("001.sql",)),
            candidate(consumer, requires=("fixture.search",)),
        )
        self.assert_downstream_blocked(report, ACTIVATION_PRIVATE_STORAGE_UNSUPPORTED)

    def test_provider_with_missing_migration_does_not_satisfy_downstream_consumer(self) -> None:
        consumer, provider = "ai.branespace.consumer", "ai.branespace.provider"
        report = preflight(
            enabled_records(consumer, provider),
            candidate(consumer, requires=("fixture.answer",)),
            missing_migration(provider, provides=("fixture.answer",)),
        )
        self.assert_downstream_blocked(report, ACTIVATION_PRIVATE_STORAGE_UNSUPPORTED)

    def test_provider_with_missing_requirement_does_not_satisfy_downstream_consumer(self) -> None:
        consumer, provider = "ai.branespace.consumer", "ai.branespace.provider"
        report = preflight(
            enabled_records(consumer, provider),
            candidate(consumer, requires=("fixture.answer",)),
            candidate(
                provider, provides=("fixture.answer",), requires=("fixture.missing_backend",)
            ),
        )
        self.assert_downstream_blocked(report, REQUIRED_CAPABILITY_UNAVAILABLE)
        self.assertEqual(
            [record.blockers[0].detail for record in report.records],
            [
                "required capability unavailable for ai.branespace.consumer: fixture.answer.",
                "required capability unavailable for ai.branespace.provider: fixture.missing_backend.",
            ],
        )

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
        plugin = "ai.branespace.missing"
        self.assert_blocked(preflight(enabled_records(plugin)), SOURCE_MANIFEST_MISSING, plugin)

    def test_enabled_plugin_with_source_conflict_is_blocked(self) -> None:
        plugin = "ai.branespace.duplicate"
        paths = ("/fixture/plugins/a/plugin.json", "/fixture/plugins/b/plugin.json")
        conflict = SourceManifestConflict(canonical_id=plugin, manifest_paths=paths)
        self.assert_blocked(
            preflight(enabled_records(plugin), source_conflicts=(conflict,)),
            SOURCE_MANIFEST_CONFLICT,
            *paths,
        )

    def test_enabled_plugin_with_activation_validation_error_is_blocked(self) -> None:
        plugin = "ai.branespace.invalid"
        invalid = ActivationManifestCandidate(
            plugin_id=plugin,
            manifest_path=fixture_manifest_path(plugin),
            validation_error="entrypoints must not be empty.",
        )
        record = self.assert_blocked(
            preflight(enabled_records(plugin), invalid),
            ACTIVATION_MANIFEST_INVALID,
            "entrypoints must not be empty",
        )
        self.assertIsNone(record.manifest_version)
        self.assertEqual(record.manifest_path, "/fixture/plugins/invalid/plugin.json")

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
