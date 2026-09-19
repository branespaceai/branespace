from __future__ import annotations

import unittest
from types import MappingProxyType, SimpleNamespace
from unittest.mock import patch

from branespace.app.services.extensions.domain_records.authority import (
    DomainRecordAuthorityUnavailable,
    resolve_domain_record_authority,
)
from branespace.app.services.extensions.management.settings import PluginSettingsNotFoundError
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityDeclaration,
    DomainRecordAuthorityKind,
    DomainRecordAuthorityModeDeclaration,
)


class DomainRecordAuthoritySelectionTests(unittest.TestCase):
    def test_manifest_without_authority_preserves_local_default(self) -> None:
        resolved = resolve_domain_record_authority(
            app_home=SimpleNamespace(),
            activated=_activated(authority=None),
        )

        self.assertTrue(resolved.is_local)
        self.assertEqual(resolved.mode.id, "local")
        self.assertIsNone(resolved.settings_revision)

    def test_missing_settings_uses_required_local_default(self) -> None:
        with patch(
            "branespace.app.services.extensions.domain_records.authority.get_plugin_settings",
            side_effect=PluginSettingsNotFoundError("missing"),
        ):
            resolved = resolve_domain_record_authority(
                app_home=SimpleNamespace(),
                activated=_activated(),
            )

        self.assertTrue(resolved.is_local)
        self.assertEqual(resolved.mode.id, "local")

    def test_exact_settings_select_external_mode_and_revision(self) -> None:
        inspected = SimpleNamespace(
            snapshot=SimpleNamespace(
                plugin_version="1.2.3",
                manifest_digest="sha256:" + "1" * 64,
                revision="settings-revision-7",
                settings=MappingProxyType({"storage_mode": "remote"}),
            )
        )
        with patch(
            "branespace.app.services.extensions.domain_records.authority.get_plugin_settings",
            return_value=inspected,
        ):
            resolved = resolve_domain_record_authority(
                app_home=SimpleNamespace(),
                activated=_activated(),
            )

        self.assertFalse(resolved.is_local)
        self.assertEqual(resolved.mode.id, "remote")
        self.assertEqual(resolved.mode.provider_id, "example.provider")
        self.assertEqual(resolved.settings_revision, "settings-revision-7")

    def test_plugin_local_default_is_local_but_not_core_local_or_external(self) -> None:
        authority = DomainRecordAuthorityDeclaration(
            selector_setting="/storage_mode",
            default_mode="plugin.local",
            modes=(
                DomainRecordAuthorityModeDeclaration(
                    id="plugin.local",
                    kind=DomainRecordAuthorityKind.PLUGIN_LOCAL_PROVIDER,
                    provider_id="example.plugin_local_provider",
                ),
            ),
        )
        with patch(
            "branespace.app.services.extensions.domain_records.authority.get_plugin_settings",
            side_effect=PluginSettingsNotFoundError("missing"),
        ):
            resolved = resolve_domain_record_authority(
                app_home=SimpleNamespace(),
                activated=_activated(authority=authority),
            )

        self.assertTrue(resolved.is_local)
        self.assertTrue(resolved.is_plugin_local)
        self.assertFalse(resolved.is_core_local)
        self.assertFalse(resolved.is_external)

    def test_stale_settings_release_fails_closed(self) -> None:
        inspected = SimpleNamespace(
            snapshot=SimpleNamespace(
                plugin_version="1.2.2",
                manifest_digest="sha256:" + "1" * 64,
                revision="settings-revision-6",
                settings=MappingProxyType({"storage_mode": "remote"}),
            )
        )
        with (
            patch(
                "branespace.app.services.extensions.domain_records.authority.get_plugin_settings",
                return_value=inspected,
            ),
            self.assertRaisesRegex(
                DomainRecordAuthorityUnavailable,
                "do not match",
            ),
        ):
            resolve_domain_record_authority(
                app_home=SimpleNamespace(),
                activated=_activated(),
            )


def _activated(*, authority: DomainRecordAuthorityDeclaration | None = ...) -> SimpleNamespace:
    selected = _authority() if authority is ... else authority
    return SimpleNamespace(
        declaring_plugin_id="example.records",
        plugin_version="1.2.3",
        manifest_digest="sha256:" + "1" * 64,
        authority=selected,
    )


def _authority() -> DomainRecordAuthorityDeclaration:
    return DomainRecordAuthorityDeclaration(
        selector_setting="/storage_mode",
        default_mode="local",
        modes=(
            DomainRecordAuthorityModeDeclaration(
                id="local",
                kind=DomainRecordAuthorityKind.CORE_LOCAL,
            ),
            DomainRecordAuthorityModeDeclaration(
                id="remote",
                kind=DomainRecordAuthorityKind.EXTERNAL_PROVIDER,
                provider_id="example.provider",
                connection_type_id="example.database",
            ),
        ),
    )


if __name__ == "__main__":
    unittest.main()
