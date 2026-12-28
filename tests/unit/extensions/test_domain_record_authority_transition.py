from __future__ import annotations

import unittest
from collections.abc import Mapping
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

from branespace.app.services.extensions.management.settings import (
    PluginSettingsCommandValidationError,
    replace_plugin_settings,
)
from branespace.app.services.extensions.management.settings.domain_record_authority_transition import (
    DomainRecordAuthoritySettingsTransitionAdmission,
    require_domain_record_authority_settings_transition_admitted,
    seal_domain_record_authority_settings_transition_admission,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityDeclaration,
    DomainRecordAuthorityKind,
    DomainRecordAuthorityModeDeclaration,
    domain_record_authority_declaration_digest,
)
from branespace.kernel.domain.extensions.domain_records import (
    DomainRecordDisplayDeclaration,
    DomainRecordTypeDeclaration,
)
from branespace.kernel.domain.extensions.plugin_settings import (
    PluginSettingsSchemaArtifact,
    PluginSettingsSnapshot,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN

PLUGIN_ID = "example.records"
PLUGIN_VERSION = "1.2.3"
MANIFEST_DIGEST = "sha256:" + "1" * 64
AUTHORITY_DECLARATION_DIGEST = "sha256:" + "2" * 64
EXPECTED_REVISION = "settings-revision-7"
CURRENT_SETTINGS: Mapping[str, object] | None = None
PROPOSED_SETTINGS: Mapping[str, object] = {
    "storage_mode": "remote",
    "region": "east",
}


class DomainRecordAuthoritySettingsTransitionTests(unittest.TestCase):
    def test_exact_host_sealed_admission_allows_the_transition(self) -> None:
        _require_transition(admission=_seal_admission())

    def test_admission_is_opaque_and_cannot_be_directly_constructed(self) -> None:
        with self.assertRaisesRegex(TypeError, "host-sealed"):
            DomainRecordAuthoritySettingsTransitionAdmission()


class GenericPluginSettingsAuthorityFenceTests(unittest.TestCase):
    def test_selector_change_generic_replacement_requires_exact_admission(self) -> None:
        settings = {"storage_mode": "remote", "label": "updated"}
        with self.assertRaisesRegex(
            PluginSettingsCommandValidationError,
            "dataset-switch ceremony",
        ):
            self._replace(settings=settings, admission=None)

        result = self._replace(
            settings=settings,
            admission=_generic_admission(settings=settings),
        )
        self.assertEqual(dict(result.settings), settings)

    def _replace(
        self,
        *,
        settings: Mapping[str, Any],
        admission: DomainRecordAuthoritySettingsTransitionAdmission | None,
        revision_error: Exception | None = None,
    ):
        schema_artifact = PluginSettingsSchemaArtifact(
            plugin_id=PLUGIN_ID,
            plugin_version=PLUGIN_VERSION,
            manifest_digest=MANIFEST_DIGEST,
            schema=_settings_schema(),
        )
        current_snapshot = _settings_snapshot(
            settings={"storage_mode": "local", "label": "current"}
        )
        replacement_snapshot = _settings_snapshot(settings=settings, revision="revision-8")
        manifest = SimpleNamespace(
            id=PLUGIN_ID,
            version=PLUGIN_VERSION,
            domain_record_authority=_authority_declaration(),
            domain_record_types=(_record_declaration("record_a"),),
        )
        with TemporaryDirectory() as directory:
            storage_provider = MagicMock()
            service = MagicMock()
            service.replace.return_value = replacement_snapshot
            current = (
                patch(
                    "branespace.app.services.extensions.management.settings.commands."
                    "_require_expected_revision_current",
                    side_effect=revision_error,
                )
                if revision_error is not None
                else patch(
                    "branespace.app.services.extensions.management.settings.commands."
                    "_require_expected_revision_current",
                    return_value=current_snapshot,
                )
            )
            with (
                patch(
                    "branespace.app.services.extensions.management.settings.commands.resolve_home",
                    return_value=Path(directory),
                ),
                current,
                patch(
                    "branespace.app.services.extensions.management.settings.commands."
                    "resolve_activated_plugin_settings_schema",
                    return_value=schema_artifact,
                ),
                patch(
                    "branespace.app.services.extensions.management.settings.commands."
                    "_exact_source_manifest_for_settings_artifact",
                    return_value=manifest,
                ),
                patch(
                    "branespace.app.services.extensions.management.settings.commands."
                    "PluginSettingsService",
                    return_value=service,
                ),
            ):
                return replace_plugin_settings(
                    storage_provider=storage_provider,
                    home=Path(directory),
                    plugin_source_roots=(Path(directory),),
                    plugin_id=PLUGIN_ID,
                    settings=settings,
                    expected_revision=EXPECTED_REVISION,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    domain_record_authority_transition_admission=admission,
                )


def _authority_declaration() -> DomainRecordAuthorityDeclaration:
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
                provider_id="example.records.external",
                connection_type_id="example.database",
            ),
        ),
    )


def _seal_admission(
    *,
    plugin_id: str = PLUGIN_ID,
    plugin_version: str = PLUGIN_VERSION,
    manifest_digest: str = MANIFEST_DIGEST,
    authority_declaration_digest: str = AUTHORITY_DECLARATION_DIGEST,
    expected_revision: str | None = EXPECTED_REVISION,
    from_mode_id: str = "local",
    to_mode_id: str = "remote",
    proposed_settings: Mapping[str, Any] = PROPOSED_SETTINGS,
) -> DomainRecordAuthoritySettingsTransitionAdmission:
    return seal_domain_record_authority_settings_transition_admission(
        plugin_id=plugin_id,
        plugin_version=plugin_version,
        manifest_digest=manifest_digest,
        authority_declaration_digest=authority_declaration_digest,
        expected_revision=expected_revision,
        from_mode_id=from_mode_id,
        to_mode_id=to_mode_id,
        proposed_settings=proposed_settings,
    )


def _generic_admission(
    *, settings: Mapping[str, Any]
) -> DomainRecordAuthoritySettingsTransitionAdmission:
    declaration = _authority_declaration()
    domain_record_types = (_record_declaration("record_a"),)
    return seal_domain_record_authority_settings_transition_admission(
        plugin_id=PLUGIN_ID,
        plugin_version=PLUGIN_VERSION,
        manifest_digest=MANIFEST_DIGEST,
        authority_declaration_digest=domain_record_authority_declaration_digest(
            PLUGIN_ID,
            declaration,
            domain_record_types,
        ),
        expected_revision=EXPECTED_REVISION,
        from_mode_id="local",
        to_mode_id="remote",
        proposed_settings=settings,
    )


def _settings_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "storage_mode": {"type": "string", "enum": ["local", "remote"]},
            "label": {"type": "string"},
        },
        "required": ["storage_mode"],
    }


def _settings_snapshot(
    *,
    settings: Mapping[str, Any],
    revision: str = EXPECTED_REVISION,
) -> PluginSettingsSnapshot:
    return PluginSettingsSnapshot(
        plugin_id=PLUGIN_ID,
        plugin_version=PLUGIN_VERSION,
        manifest_digest=MANIFEST_DIGEST,
        revision=revision,
        settings=settings,
        created_at="2026-08-31T10:00:00Z",
        updated_at="2026-08-31T10:00:00Z",
    )


def _require_transition(
    *,
    admission: DomainRecordAuthoritySettingsTransitionAdmission | None,
) -> None:
    require_domain_record_authority_settings_transition_admitted(
        plugin_id=PLUGIN_ID,
        plugin_version=PLUGIN_VERSION,
        manifest_digest=MANIFEST_DIGEST,
        authority_declaration_digest=AUTHORITY_DECLARATION_DIGEST,
        declaration=_authority_declaration(),
        current_settings=CURRENT_SETTINGS,
        proposed_settings=PROPOSED_SETTINGS,
        expected_revision=EXPECTED_REVISION,
        admission=admission,
    )


def _record_declaration(
    name: str,
    *,
    maximum_label_length: int = 100,
) -> DomainRecordTypeDeclaration:
    prefix = f"fixture.{name}"
    return DomainRecordTypeDeclaration(
        record_type_id=f"{prefix}.v1",
        stable_brane_type=prefix,
        version_brane_type=f"{prefix}_version",
        has_version_relation_type=f"{prefix}.has_version",
        version_content_relation_type=f"{prefix}.has_content",
        created_event_type=f"{prefix}.created",
        replaced_event_type=f"{prefix}.replaced",
        tombstoned_event_type=f"{prefix}.tombstoned",
        record_schema_id=f"{prefix}.schema.v1",
        record_schema={
            "type": "object",
            "properties": {
                "label": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": maximum_label_length,
                }
            },
            "required": ["label"],
            "additionalProperties": False,
        },
        display=DomainRecordDisplayDeclaration(label_field="/label", summary_fields=()),
        semantic_fields=("/label",),
    )


if __name__ == "__main__":
    unittest.main()
