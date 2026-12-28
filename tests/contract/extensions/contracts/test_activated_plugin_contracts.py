from __future__ import annotations

import unittest

from branespace.kernel.domain.extensions.plugins import (
    PluginLifecycleRecord,
    PluginLifecycleState,
    PluginManifest,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    currently_activated_plugin_manifests,
)
from branespace.kernel.services.extensions.plugins.activation import (
    PluginActivationStatus,
    manifest_contract_digest,
)
from branespace.kernel.services.extensions.plugins.activation_preflight import (
    ActivationManifestCandidate,
)


class ActivatedPluginContractsTests(unittest.TestCase):
    def test_ignores_disabled_stale_failed_and_invalid_candidates(self) -> None:
        current = plugin_manifest("ai.branespace.fixture.current")
        changed = plugin_manifest(
            "ai.branespace.fixture.changed",
            brane_types=("fixture.changed",),
        )
        stale = plugin_manifest("ai.branespace.fixture.stale")
        failed = plugin_manifest("ai.branespace.fixture.failed")
        missing = plugin_manifest("ai.branespace.fixture.missing")
        invalid_path = "/fixture/plugins/invalid/plugin.json"

        records = currently_activated_plugin_manifests(
            lifecycle_records=(
                lifecycle_record(
                    "ai.branespace.fixture.current",
                    state=PluginLifecycleState.ENABLED,
                    manifest_path="/fixture/plugins/current/plugin.json",
                ),
                lifecycle_record(
                    "ai.branespace.fixture.disabled",
                    state=PluginLifecycleState.DISABLED,
                    manifest_path="/fixture/plugins/disabled/plugin.json",
                ),
                lifecycle_record(
                    "ai.branespace.fixture.changed",
                    state=PluginLifecycleState.ENABLED,
                    manifest_path="/fixture/plugins/changed/plugin.json",
                ),
                lifecycle_record(
                    "ai.branespace.fixture.failed",
                    state=PluginLifecycleState.ENABLED,
                    manifest_path="/fixture/plugins/failed/plugin.json",
                ),
                lifecycle_record(
                    "ai.branespace.fixture.invalid",
                    state=PluginLifecycleState.ENABLED,
                    manifest_path=invalid_path,
                ),
                lifecycle_record(
                    "ai.branespace.fixture.missing",
                    state=PluginLifecycleState.ENABLED,
                    manifest_path="/fixture/plugins/missing/plugin.json",
                ),
            ),
            activation_candidates=(
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.fixture.current",
                    manifest_path="/fixture/plugins/current/plugin.json",
                    manifest=current,
                ),
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.fixture.disabled",
                    manifest_path="/fixture/plugins/disabled/plugin.json",
                    manifest=plugin_manifest("ai.branespace.fixture.disabled"),
                ),
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.fixture.changed",
                    manifest_path="/fixture/plugins/changed/plugin.json",
                    manifest=changed,
                ),
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.fixture.failed",
                    manifest_path="/fixture/plugins/failed/plugin.json",
                    manifest=failed,
                ),
                ActivationManifestCandidate(
                    plugin_id="ai.branespace.fixture.invalid",
                    manifest_path=invalid_path,
                    validation_error="entrypoints must not be empty.",
                ),
            ),
            activation_statuses={
                "ai.branespace.fixture.current": activation_status(
                    "ai.branespace.fixture.current",
                    manifest=current,
                    manifest_path="/fixture/plugins/current/plugin.json",
                    activated=True,
                ),
                "ai.branespace.fixture.disabled": activation_status(
                    "ai.branespace.fixture.disabled",
                    manifest=plugin_manifest("ai.branespace.fixture.disabled"),
                    manifest_path="/fixture/plugins/disabled/plugin.json",
                    activated=True,
                ),
                "ai.branespace.fixture.changed": activation_status(
                    "ai.branespace.fixture.changed",
                    manifest=stale,
                    manifest_path="/fixture/plugins/changed/plugin.json",
                    activated=True,
                ),
                "ai.branespace.fixture.failed": activation_status(
                    "ai.branespace.fixture.failed",
                    manifest=failed,
                    manifest_path="/fixture/plugins/failed/plugin.json",
                    activated=False,
                    failure_code="activation_manifest_invalid",
                ),
                "ai.branespace.fixture.missing": activation_status(
                    "ai.branespace.fixture.missing",
                    manifest=missing,
                    manifest_path="/fixture/plugins/missing/plugin.json",
                    activated=True,
                ),
            },
        )

        self.assertEqual(
            [record.plugin_id for record in records],
            ["ai.branespace.fixture.current"],
        )


def lifecycle_record(
    plugin_id: str,
    *,
    state: PluginLifecycleState,
    manifest_path: str,
    version: str = "0.1.0",
) -> PluginLifecycleRecord:
    return PluginLifecycleRecord(
        plugin_id=plugin_id,
        name=plugin_id,
        version=version,
        state=state,
        source_root="/fixture/plugins",
        manifest_path=manifest_path,
        installed_at="2026-01-01T00:00:00Z",
        updated_at="2026-01-01T00:00:00Z",
    )


def activation_status(
    plugin_id: str,
    *,
    manifest: PluginManifest,
    manifest_path: str,
    activated: bool,
    failure_code: str | None = None,
) -> PluginActivationStatus:
    return PluginActivationStatus(
        plugin_id=plugin_id,
        activated=activated,
        version="0.1.0",
        manifest_path=manifest_path,
        manifest_digest=manifest_contract_digest(manifest),
        event_id=f"event-{plugin_id}",
        event_sequence=1,
        failure_code=failure_code,
    )


def plugin_manifest(
    plugin_id: str,
    *,
    provides: tuple[str, ...] = (),
    requires: tuple[str, ...] = (),
    brane_types: tuple[str, ...] = (),
    connection_types: tuple[dict[str, object], ...] = (),
) -> PluginManifest:
    return PluginManifest.from_mapping(
        {
            "id": plugin_id,
            "name": plugin_id,
            "version": "0.1.0",
            "type": "feature",
            "entrypoints": {"python": "fixture.module:Plugin"},
            "capabilities": {
                "provides": [
                    {"name": name, "risk_class": RiskClass.LOW.value} for name in provides
                ],
                "requires": list(requires),
            },
            "brane_types": list(brane_types),
            "relation_types": [],
            "event_types": [],
            "projections": [],
            "streams": [],
            "migrations": [],
            "settings_schema": {},
            "connection_types": list(connection_types),
        }
    )


if __name__ == "__main__":
    unittest.main()
