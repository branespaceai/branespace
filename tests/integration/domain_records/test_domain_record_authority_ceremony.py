from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.extensions.domain_records.authority import (
    ResolvedDomainRecordAuthority,
)
from branespace.app.services.extensions.domain_records.authority_ceremony import (
    DomainRecordAuthorityCeremony,
    DomainRecordAuthorityCeremonyUnavailable,
)
from branespace.app.services.extensions.management.settings import (
    PluginSettingsSnapshotResult,
    PreparedPluginSettingsReplacement,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.configuration.composition import (
    SQLitePluginConfigurationProvider,
)
from branespace.data_layer.sqlite.extensions.plugin_settings.store import (
    SQLitePluginSettingsStore,
    read_plugin_settings,
)
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
    read_scoped_permission_grants,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.domain_records.external_authority import (
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_SCOPE_SCHEMA_ID,
    DomainRecordExternalAuthorityScope,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityDeclaration,
    DomainRecordAuthorityKind,
    DomainRecordAuthorityModeDeclaration,
)
from branespace.kernel.domain.extensions.plugin_settings import (
    PluginSettingsSchemaArtifact,
    validate_plugin_settings_document,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
    ScopedPermissionGrantStatus,
    ScopedPermissionValidationError,
)
from branespace.kernel.services.extensions.plugin_settings import PluginSettingsService
from branespace.kernel.services.permissions.scoped_grants import (
    ScopedPermissionGrantService,
)
from tests.integration.domain_records.external_authority_fixtures import _declaration
from tests.support.substrate.home import sqlite_storage_provider

_PLUGIN_ID = "example.records"
_VERSION = "1.2.3"
_MANIFEST_DIGEST = "sha256:" + "1" * 64
_SETTINGS_SCHEMA = {
    "type": "object",
    "properties": {
        "storage": {
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": ["local", "remote.a", "remote.b"],
                }
            },
            "required": ["mode"],
            "additionalProperties": False,
        }
    },
    "required": ["storage"],
    "additionalProperties": False,
}


class DomainRecordAuthorityAtomicCeremonyTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary_directory = tempfile.TemporaryDirectory()
        self.home = ensure_home(Path(self._temporary_directory.name) / ".branespace")
        initialize_selected_core(self.home)
        self.artifact = PluginSettingsSchemaArtifact(
            plugin_id=_PLUGIN_ID,
            plugin_version=_VERSION,
            manifest_digest=_MANIFEST_DIGEST,
            schema=_SETTINGS_SCHEMA,
        )

    def tearDown(self) -> None:
        self._temporary_directory.cleanup()

    def test_external_switch_rolls_back_selector_when_grant_fails(self) -> None:
        initial = self._seed_settings("local")
        prepared = self._prepared(initial, "remote.a")
        ceremony = self._ceremony()

        with (
            patch.object(
                ScopedPermissionGrantService,
                "grant_in_current_transaction",
                side_effect=ScopedPermissionValidationError("injected grant failure"),
            ),
            self.assertRaisesRegex(
                DomainRecordAuthorityCeremonyUnavailable,
                "could not be committed",
            ),
        ):
            ceremony._commit_external_selection(
                plugin_id=_PLUGIN_ID,
                mode_id="remote.a",
                snapshot=initial,
                prepared=prepared,
            )

        persisted = read_plugin_settings(database_path(self.home), plugin_id=_PLUGIN_ID)
        self.assertIsNotNone(persisted)
        self.assertEqual(persisted.revision, initial.revision)
        self.assertEqual(persisted.settings, {"storage": {"mode": "local"}})
        self.assertEqual(self._authority_grants(), ())

    def test_same_mode_reauthorization_is_idempotent(self) -> None:
        current = self._seed_settings("remote.a")
        scope = _scope(mode_id="remote.a", settings_revision=current.revision)
        self._grant(scope)
        ceremony = self._ceremony()

        ceremony._commit_external_selection(
            plugin_id=_PLUGIN_ID,
            mode_id="remote.a",
            snapshot=current,
            prepared=None,
        )
        ceremony._commit_external_selection(
            plugin_id=_PLUGIN_ID,
            mode_id="remote.a",
            snapshot=current,
            prepared=None,
        )

        active = tuple(
            grant
            for grant in self._authority_grants()
            if grant.status is ScopedPermissionGrantStatus.ACTIVE
        )
        self.assertEqual(tuple(grant.authority_scope_digest for grant in active), (scope.digest,))
        with closing(connect_existing_database(database_path(self.home))) as connection:
            grant_events = tuple(
                event
                for event in SQLiteEventStore(connection).list_events()
                if event.event_type == SCOPED_PERMISSION_GRANTED_EVENT_TYPE
            )
        self.assertEqual(len(grant_events), 1)

    def test_external_to_external_replaces_grant_and_revokes_old_atomically(self) -> None:
        current = self._seed_settings("remote.a")
        old_scope = _scope(mode_id="remote.a", settings_revision=current.revision)
        self._grant(old_scope)
        prepared = self._prepared(current, "remote.b")
        ceremony = self._ceremony()

        ceremony._commit_external_selection(
            plugin_id=_PLUGIN_ID,
            mode_id="remote.b",
            snapshot=current,
            prepared=prepared,
        )

        persisted = read_plugin_settings(database_path(self.home), plugin_id=_PLUGIN_ID)
        self.assertIsNotNone(persisted)
        self.assertEqual(persisted.settings, {"storage": {"mode": "remote.b"}})
        new_scope = _scope(mode_id="remote.b", settings_revision=persisted.revision)
        grants = {grant.authority_scope_digest: grant for grant in self._authority_grants()}
        self.assertIs(grants[old_scope.digest].status, ScopedPermissionGrantStatus.REVOKED)
        self.assertIs(grants[new_scope.digest].status, ScopedPermissionGrantStatus.ACTIVE)

    def test_revoke_fault_rolls_back_new_selector_grant_and_old_revocation(self) -> None:
        current = self._seed_settings("remote.a")
        old_scope = _scope(mode_id="remote.a", settings_revision=current.revision)
        self._grant(old_scope)
        prepared = self._prepared(current, "remote.b")
        ceremony = self._ceremony()

        with (
            patch.object(
                ScopedPermissionGrantService,
                "revoke_in_current_transaction",
                side_effect=ScopedPermissionValidationError("injected revoke failure"),
            ),
            self.assertRaises(DomainRecordAuthorityCeremonyUnavailable),
        ):
            ceremony._commit_external_selection(
                plugin_id=_PLUGIN_ID,
                mode_id="remote.b",
                snapshot=current,
                prepared=prepared,
            )

        persisted = read_plugin_settings(database_path(self.home), plugin_id=_PLUGIN_ID)
        self.assertIsNotNone(persisted)
        self.assertEqual(persisted.revision, current.revision)
        grants = self._authority_grants()
        self.assertEqual(len(grants), 1)
        self.assertEqual(grants[0].authority_scope_digest, old_scope.digest)
        self.assertIs(grants[0].status, ScopedPermissionGrantStatus.ACTIVE)

    def test_local_switch_revokes_all_without_invoking_remote_route(self) -> None:
        current = self._seed_settings("remote.a")
        old_scope = _scope(mode_id="remote.a", settings_revision=current.revision)
        self._grant(old_scope)
        prepared = self._prepared(current, "local")
        route_inspector = MagicMock()
        ceremony = self._ceremony(route_inspector=route_inspector)

        ceremony._commit_local_selection(
            plugin_id=_PLUGIN_ID,
            snapshot=current,
            prepared=prepared,
        )

        persisted = read_plugin_settings(database_path(self.home), plugin_id=_PLUGIN_ID)
        self.assertIsNotNone(persisted)
        self.assertEqual(persisted.settings, {"storage": {"mode": "local"}})
        self.assertTrue(
            all(
                grant.status is ScopedPermissionGrantStatus.REVOKED
                for grant in self._authority_grants()
            )
        )
        route_inspector.assert_not_called()

    def test_clean_install_can_select_external_when_selector_only_settings_are_valid(
        self,
    ) -> None:
        ceremony = self._ceremony()
        anchor = _authority_anchor()
        prepared = MagicMock(spec=PreparedPluginSettingsReplacement)
        final = MagicMock()
        ready = SimpleNamespace(ready=True, blocker_codes=(), scope=None)

        with (
            patch.object(ceremony, "_require_records", return_value=(anchor,)),
            patch.object(ceremony, "_settings", return_value=None),
            patch.object(ceremony, "_inspect_route", return_value=ready),
            patch(
                "branespace.app.services.extensions.domain_records.authority_ceremony."
                "resolve_domain_record_authority",
                return_value=SimpleNamespace(mode=anchor.authority.modes[0]),
            ),
            patch(
                "branespace.app.services.extensions.domain_records.authority_ceremony."
                "resolve_activated_plugin_settings_schema",
                return_value=_settings_artifact(_selector_only_settings_schema()),
            ),
            patch(
                "branespace.app.services.extensions.domain_records.authority_ceremony."
                "prepare_plugin_settings_replacement",
                return_value=prepared,
            ) as prepare,
            patch.object(ceremony, "_commit_external_selection") as commit,
            patch.object(ceremony, "inspect", return_value=final),
        ):
            result = ceremony.select_external(
                plugin_id=_PLUGIN_ID,
                expected_settings_revision=None,
                mode_id="remote",
                authorize_exact_scope=True,
            )

        self.assertIs(result, final)
        self.assertEqual(prepare.call_args.kwargs["settings"], {"storage_mode": "remote"})
        self.assertIsNone(prepare.call_args.kwargs["expected_revision"])
        self.assertIsNotNone(
            prepare.call_args.kwargs["domain_record_authority_transition_admission"]
        )
        commit.assert_called_once_with(
            plugin_id=_PLUGIN_ID,
            mode_id="remote",
            snapshot=None,
            prepared=prepared,
        )

    def test_clean_install_inspection_only_blocks_settings_when_selector_is_insufficient(
        self,
    ) -> None:
        ceremony = self._ceremony()
        anchor = _authority_anchor()
        ready = SimpleNamespace(ready=True, blocker_codes=(), scope=None)

        for schema, expected_ready in (
            (_selector_only_settings_schema(), True),
            (_settings_schema_requiring_workspace(), False),
        ):
            with (
                self.subTest(expected_ready=expected_ready),
                patch.object(ceremony, "_settings", return_value=None),
                patch.object(ceremony, "_inspect_route", return_value=ready),
                patch(
                    "branespace.app.services.extensions.domain_records.authority_ceremony."
                    "resolve_domain_record_authority",
                    return_value=ResolvedDomainRecordAuthority(
                        mode=anchor.authority.modes[0],
                        settings_revision=None,
                    ),
                ),
                patch(
                    "branespace.app.services.extensions.domain_records.authority_ceremony."
                    "resolve_activated_plugin_settings_schema",
                    return_value=_settings_artifact(schema),
                ),
                ceremony._inspection_snapshot() as session,
            ):
                inspected = ceremony._inspect_records((anchor,), storage_session=session)

            external = next(mode for mode in inspected.modes if mode.mode_id == "remote")
            self.assertEqual(external.ready, expected_ready)
            self.assertEqual(
                "settings_required" in external.blocker_codes,
                not expected_ready,
            )

    def test_route_blockers_are_projected_as_domain_neutral_user_actions(self) -> None:
        ceremony = self._ceremony()
        anchor = _authority_anchor()
        settings = SimpleNamespace(revision="settings-revision-1")
        blocked = SimpleNamespace(
            ready=False,
            blocker_codes=("connection", "required_secret"),
            scope=None,
        )

        with (
            patch.object(ceremony, "_settings", return_value=settings),
            patch.object(ceremony, "_inspect_route", return_value=blocked),
            patch(
                "branespace.app.services.extensions.domain_records.authority_ceremony."
                "resolve_domain_record_authority",
                return_value=ResolvedDomainRecordAuthority(
                    mode=anchor.authority.modes[0],
                    settings_revision=settings.revision,
                ),
            ),
            ceremony._inspection_snapshot() as session,
        ):
            inspected = ceremony._inspect_records((anchor,), storage_session=session)

        external = next(mode for mode in inspected.modes if mode.mode_id == "remote")
        self.assertEqual(
            external.blocker_codes,
            ("connection_unavailable", "credential_required"),
        )

    def test_plugin_local_mode_is_not_ready_and_does_not_inspect_external_route(self) -> None:
        route_inspector = MagicMock()
        ceremony = self._ceremony(route_inspector=route_inspector)
        anchor = _plugin_local_authority_anchor()

        with (
            patch.object(ceremony, "_settings", return_value=None),
            patch(
                "branespace.app.services.extensions.domain_records.authority_ceremony."
                "resolve_domain_record_authority",
                return_value=ResolvedDomainRecordAuthority(
                    mode=anchor.authority.modes[0],
                    settings_revision=None,
                ),
            ),
            ceremony._inspection_snapshot() as session,
        ):
            inspected = ceremony._inspect_records((anchor,), storage_session=session)

        self.assertEqual(inspected.selected_mode_id, "plugin.local")
        self.assertEqual(len(inspected.modes), 1)
        self.assertEqual(inspected.modes[0].kind, "plugin_local_provider")
        self.assertTrue(inspected.modes[0].selected)
        self.assertFalse(inspected.modes[0].ready)
        self.assertEqual(inspected.modes[0].blocker_codes, ("runtime_unavailable",))
        route_inspector.assert_not_called()

    def test_plugin_local_selection_fails_before_commit_or_external_route_inspection(self) -> None:
        route_inspector = MagicMock()
        ceremony = self._ceremony(route_inspector=route_inspector)
        anchor = _plugin_local_authority_anchor()

        with (
            patch.object(ceremony, "_require_records", return_value=(anchor,)),
            patch.object(ceremony, "_settings", return_value=None),
            patch(
                "branespace.app.services.extensions.domain_records.authority_ceremony."
                "resolve_domain_record_authority",
                return_value=SimpleNamespace(mode=anchor.authority.modes[0]),
            ),
            patch.object(ceremony, "_commit_local_selection") as commit,
            self.assertRaisesRegex(
                DomainRecordAuthorityCeremonyUnavailable,
                "selected local domain-record authority is unavailable",
            ),
        ):
            ceremony.select_local(
                plugin_id=_PLUGIN_ID,
                expected_settings_revision=None,
            )

        commit.assert_not_called()
        route_inspector.assert_not_called()

    def _ceremony(self, *, route_inspector=None) -> DomainRecordAuthorityCeremony:
        if route_inspector is None:
            route_inspector = _RouteInspector()
        return DomainRecordAuthorityCeremony(
            storage_provider=sqlite_storage_provider(self.home),
            app_home=self.home,
            plugin_source_roots=(Path("/unused/plugin/source"),),
            mounted_runtime=SimpleNamespace(),
            vault=SimpleNamespace(),
            route_inspector=route_inspector,
        )

    def _seed_settings(self, mode_id: str) -> PluginSettingsSnapshotResult:
        document = validate_plugin_settings_document(
            {"storage": {"mode": mode_id}},
            self.artifact.schema,
        )
        with closing(connect_existing_database(database_path(self.home))) as connection:
            snapshot = PluginSettingsService(
                settings=SQLitePluginSettingsStore(connection),
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            ).replace(
                schema_artifact=self.artifact,
                document=document,
                expected_revision=None,
                actor_id=None,
                current_schema_artifact=lambda: self.artifact,
            )
        return PluginSettingsSnapshotResult(
            plugin_id=snapshot.plugin_id,
            plugin_version=snapshot.plugin_version,
            manifest_digest=snapshot.manifest_digest,
            revision=snapshot.revision,
            settings=snapshot.settings,
            created_at=snapshot.created_at,
            updated_at=snapshot.updated_at,
        )

    def _prepared(
        self,
        current: PluginSettingsSnapshotResult,
        mode_id: str,
    ) -> PreparedPluginSettingsReplacement:
        return PreparedPluginSettingsReplacement(
            app_home=self.home,
            storage_provider=SQLitePluginConfigurationProvider(database_path(self.home)),
            plugin_source_roots=(Path("/unused/plugin/source"),),
            plugin_id=_PLUGIN_ID,
            expected_revision=current.revision,
            schema_artifact=self.artifact,
            document=validate_plugin_settings_document(
                {"storage": {"mode": mode_id}},
                self.artifact.schema,
            ),
            schema_current_resolver=lambda **_kwargs: self.artifact,
        )

    def _grant(self, scope: DomainRecordExternalAuthorityScope) -> None:
        with closing(connect_existing_database(database_path(self.home))) as connection:
            ScopedPermissionGrantService(
                grants=SQLiteScopedPermissionGrantStore(connection),
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            ).grant(
                caller_plugin_id=_PLUGIN_ID,
                capability_name=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
                risk_class=DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS,
                authority_scope_schema_id=scope.schema_id,
                authority_scope=scope.payload,
                authority_scope_digest=scope.digest,
                actor_id=None,
            )

    def _authority_grants(self):
        return read_scoped_permission_grants(
            database_path(self.home),
            caller_plugin_id=_PLUGIN_ID,
            capability_name=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
            risk_class=DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS,
            authority_scope_schema_id=DOMAIN_RECORD_EXTERNAL_AUTHORITY_SCOPE_SCHEMA_ID,
        )


class _RouteInspector:
    def __call__(self, **kwargs):
        revision = kwargs["settings_revision"]
        if not isinstance(revision, str):
            raise AssertionError("atomic route inspection requires the new exact revision")
        scope = _scope(
            mode_id=kwargs["authority_mode_id"],
            settings_revision=revision,
        )
        return SimpleNamespace(ready=True, blocker_codes=(), scope=scope)


def _scope(*, mode_id: str, settings_revision: str) -> DomainRecordExternalAuthorityScope:
    digit = "a" if mode_id == "remote.a" else "b"
    return DomainRecordExternalAuthorityScope.from_parts(
        declaring_plugin_id=_PLUGIN_ID,
        plugin_version=_VERSION,
        manifest_digest=_MANIFEST_DIGEST,
        runtime_artifact_revision="sha256:" + "2" * 64,
        settings_revision=settings_revision,
        mode_id=mode_id,
        provider_id=f"example.provider.{digit}",
        provider_plugin_id=_PLUGIN_ID,
        connection_type_id=f"example.database.{digit}",
        connection_type_digest="sha256:" + "3" * 64,
        connection_binding_digest="sha256:" + digit * 64,
        authority_declaration_digest="sha256:" + "4" * 64,
        record_declaration_set_digest="sha256:" + "5" * 64,
    )


def _authority_anchor():
    authority = DomainRecordAuthorityDeclaration(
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
                provider_id="example.records.remote",
                connection_type_id="example.postgres.connection",
            ),
        ),
    )
    return SimpleNamespace(
        declaring_plugin_id=_PLUGIN_ID,
        plugin_version=_VERSION,
        manifest_digest=_MANIFEST_DIGEST,
        authority_digest="sha256:" + "6" * 64,
        authority=authority,
        runtime_artifact_revision="sha256:" + "8" * 64,
        declaration=_declaration("record"),
    )


def _plugin_local_authority_anchor():
    authority = DomainRecordAuthorityDeclaration(
        selector_setting="/storage_mode",
        default_mode="plugin.local",
        modes=(
            DomainRecordAuthorityModeDeclaration(
                id="plugin.local",
                kind=DomainRecordAuthorityKind.PLUGIN_LOCAL_PROVIDER,
                provider_id="example.records.plugin_local",
            ),
        ),
    )
    return SimpleNamespace(
        declaring_plugin_id=_PLUGIN_ID,
        plugin_version=_VERSION,
        manifest_digest=_MANIFEST_DIGEST,
        authority_digest="sha256:" + "7" * 64,
        authority=authority,
        runtime_artifact_revision="sha256:" + "8" * 64,
        declaration=_declaration("record"),
    )


def _settings_artifact(schema) -> PluginSettingsSchemaArtifact:
    return PluginSettingsSchemaArtifact(
        plugin_id=_PLUGIN_ID,
        plugin_version=_VERSION,
        manifest_digest=_MANIFEST_DIGEST,
        schema=schema,
    )


def _selector_only_settings_schema():
    return {
        "type": "object",
        "properties": {
            "storage_mode": {
                "type": "string",
                "enum": ["local", "remote"],
            },
            "workspace_label": {"type": "string", "minLength": 1},
        },
        "required": ["storage_mode"],
        "additionalProperties": False,
    }


def _settings_schema_requiring_workspace():
    schema = dict(_selector_only_settings_schema())
    schema["required"] = ["storage_mode", "workspace_label"]
    return schema


if __name__ == "__main__":
    unittest.main()
