from __future__ import annotations

import unittest
from types import MappingProxyType, SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.services.extensions.domain_records.authority import (
    DomainRecordAuthorityUnavailable,
    resolve_domain_record_authority,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityDeclaration,
    DomainRecordAuthorityKind,
    DomainRecordAuthorityModeDeclaration,
)


class DomainRecordAuthoritySelectionTests(unittest.TestCase):
    def setUp(self):
        self.settings = Mock()
        self.session = SimpleNamespace(settings=self.settings)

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
            patch.object(self.settings, "get", return_value=inspected.snapshot),
            self.assertRaisesRegex(
                DomainRecordAuthorityUnavailable,
                "do not match",
            ),
        ):
            resolve_domain_record_authority(
                app_home=SimpleNamespace(),
                storage_session=self.session,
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
