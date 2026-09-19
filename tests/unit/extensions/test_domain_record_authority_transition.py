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
    PluginSettingsRevisionConflictError,
    replace_plugin_settings,
)
from branespace.app.services.extensions.management.settings.domain_record_authority_transition import (
    DomainRecordAuthoritySettingsTransitionAdmission,
    DomainRecordAuthoritySettingsTransitionValidationError,
    require_domain_record_authority_settings_transition_admitted,
    seal_domain_record_authority_settings_transition_admission,
)
from branespace.kernel.domain.domain_records.external_authority import (
    DomainRecordExternalAuthorityContractValidationError,
    DomainRecordExternalAuthorityScope,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityDeclaration,
    DomainRecordAuthorityKind,
    DomainRecordAuthorityModeDeclaration,
    domain_record_authority_declaration_digest,
    domain_record_declaration_set_digest,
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
    def test_same_mode_replacement_needs_no_admission(self) -> None:
        require_domain_record_authority_settings_transition_admitted(
            plugin_id=PLUGIN_ID,
            plugin_version=PLUGIN_VERSION,
            manifest_digest=MANIFEST_DIGEST,
            authority_declaration_digest=AUTHORITY_DECLARATION_DIGEST,
            declaration=_authority_declaration(),
            current_settings=CURRENT_SETTINGS,
            proposed_settings={"storage_mode": "local"},
            expected_revision=EXPECTED_REVISION,
            admission=None,
        )

    def test_authority_change_without_admission_is_rejected(self) -> None:
        with self.assertRaisesRegex(
            DomainRecordAuthoritySettingsTransitionValidationError,
            "dataset-switch ceremony",
        ):
            _require_transition(admission=None)

    def test_exact_host_sealed_admission_allows_the_transition(self) -> None:
        _require_transition(admission=_seal_admission())

    def test_every_sealed_transition_coordinate_must_match_exactly(self) -> None:
        mismatched_admissions = (
            ("plugin", _seal_admission(plugin_id="example.other_records")),
            ("release", _seal_admission(plugin_version="1.2.4")),
            ("manifest", _seal_admission(manifest_digest="sha256:" + "3" * 64)),
            (
                "authority",
                _seal_admission(authority_declaration_digest="sha256:" + "4" * 64),
            ),
            ("revision", _seal_admission(expected_revision="01/opaque")),
            ("from mode", _seal_admission(from_mode_id="previous")),
            ("to mode", _seal_admission(to_mode_id="other")),
            (
                "proposed settings",
                _seal_admission(proposed_settings={"storage_mode": "remote", "region": "west"}),
            ),
        )

        for coordinate, admission in mismatched_admissions:
            with (
                self.subTest(coordinate=coordinate),
                self.assertRaisesRegex(
                    DomainRecordAuthoritySettingsTransitionValidationError,
                    "does not match",
                ),
            ):
                _require_transition(admission=admission)

    def test_admission_is_opaque_and_cannot_be_directly_constructed(self) -> None:
        with self.assertRaisesRegex(TypeError, "host-sealed"):
            DomainRecordAuthoritySettingsTransitionAdmission()


class GenericPluginSettingsAuthorityFenceTests(unittest.TestCase):
    def test_same_mode_generic_replacement_succeeds_without_admission(self) -> None:
        result = self._replace(
            settings={"storage_mode": "local", "label": "updated"},
            admission=None,
        )

        self.assertEqual(dict(result.settings), {"storage_mode": "local", "label": "updated"})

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

    def test_generic_replacement_preserves_storage_cas_conflict(self) -> None:
        with self.assertRaises(PluginSettingsRevisionConflictError):
            self._replace(
                settings={"storage_mode": "remote", "label": "updated"},
                admission=_generic_admission(
                    settings={"storage_mode": "remote", "label": "updated"}
                ),
                revision_error=PluginSettingsRevisionConflictError(
                    "plugin settings revision conflict."
                ),
            )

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
            database = Path(directory) / "branespace.sqlite3"
            database.touch()
            connection = MagicMock()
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
                patch(
                    "branespace.app.services.extensions.management.settings.commands.database_path",
                    return_value=database,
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
                    "connect_existing_database",
                    return_value=connection,
                ),
                patch(
                    "branespace.app.services.extensions.management.settings.commands."
                    "PluginSettingsService",
                    return_value=service,
                ),
            ):
                return replace_plugin_settings(
                    home=Path(directory),
                    plugin_source_roots=(Path(directory),),
                    plugin_id=PLUGIN_ID,
                    settings=settings,
                    expected_revision=EXPECTED_REVISION,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    domain_record_authority_transition_admission=admission,
                )


class DomainRecordExternalAuthorityScopeTests(unittest.TestCase):
    def test_settings_revision_is_bounded_opaque_text(self) -> None:
        for revision in ("settings-revision-7", "01/opaque"):
            with self.subTest(revision=revision):
                scope = DomainRecordExternalAuthorityScope.from_parts(
                    **_scope_parts(settings_revision=revision)
                )

                self.assertEqual(scope.payload["settings_revision"], revision)
                self.assertRegex(scope.digest, r"^sha256:[0-9a-f]{64}$")

    def test_scope_sha_coordinates_require_canonical_sha256_digests(self) -> None:
        sha_fields = (
            "manifest_digest",
            "runtime_artifact_revision",
            "connection_type_digest",
            "connection_binding_digest",
            "authority_declaration_digest",
            "record_declaration_set_digest",
        )

        for field_name in sha_fields:
            with (
                self.subTest(field_name=field_name),
                self.assertRaises(DomainRecordExternalAuthorityContractValidationError),
            ):
                DomainRecordExternalAuthorityScope.from_parts(
                    **_scope_parts(**{field_name: "sha256:" + "A" * 64})
                )


class DomainRecordDeclarationSetDigestTests(unittest.TestCase):
    def test_digest_has_canonical_order_and_binds_plugin_and_declaration_identity(self) -> None:
        record_a = _record_declaration("record_a")
        record_b = _record_declaration("record_b")

        digest = domain_record_declaration_set_digest(PLUGIN_ID, (record_a, record_b))

        self.assertEqual(
            digest,
            domain_record_declaration_set_digest(PLUGIN_ID, (record_b, record_a)),
        )
        self.assertNotEqual(
            digest,
            domain_record_declaration_set_digest("example.other_records", (record_a, record_b)),
        )
        self.assertNotEqual(
            digest,
            domain_record_declaration_set_digest(
                PLUGIN_ID,
                (record_a, _record_declaration("record_b", maximum_label_length=101)),
            ),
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


def _scope_parts(**overrides: str) -> dict[str, str]:
    values = {
        "declaring_plugin_id": PLUGIN_ID,
        "plugin_version": PLUGIN_VERSION,
        "manifest_digest": MANIFEST_DIGEST,
        "runtime_artifact_revision": "sha256:" + "3" * 64,
        "settings_revision": EXPECTED_REVISION,
        "mode_id": "remote",
        "provider_id": "example.records.external",
        "provider_plugin_id": PLUGIN_ID,
        "connection_type_id": "example.database",
        "connection_type_digest": "sha256:" + "4" * 64,
        "connection_binding_digest": "sha256:" + "5" * 64,
        "authority_declaration_digest": AUTHORITY_DECLARATION_DIGEST,
        "record_declaration_set_digest": "sha256:" + "6" * 64,
    }
    values.update(overrides)
    return values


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
