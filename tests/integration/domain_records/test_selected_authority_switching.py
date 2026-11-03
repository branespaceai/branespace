"""Return an installed CRM to its Core-local dataset without invoking its remote provider."""

import asyncio
import hashlib
import json
import os
import shutil
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.extensions.domain_record_authorities.composition import (
    AppDomainRecordAuthorityEndpoint,
)
from branespace.app.server.features.extensions.domain_records.composition import (
    AppDomainRecordEndpoint,
)
from branespace.app.services.extensions.domain_records import authority_ceremony, external_authority
from branespace.app.services.extensions.domain_records.catalog import (
    list_activated_domain_record_types,
)
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.management.settings import (
    PluginSettingsCommandValidationError,
    PluginSettingsUnavailableError,
    replace_plugin_settings,
)
from branespace.app.services.extensions.management.settings.commands import (
    _settings_schema_activation_resolver,
)
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.domain_records.external_authority import (
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_SCOPE_SCHEMA_ID,
    DomainRecordExternalAuthorityScope,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    domain_record_declaration_set_digest,
)
from branespace.kernel.domain.extensions.plugin_settings import validate_plugin_settings_document
from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
    ScopedPermissionGrantStatus,
    ScopedPermissionValidationError,
    scoped_authority_scope_digest,
)
from branespace.kernel.ports.governance.permissions import ScopedPermissionGrantReadError
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.kernel.services.extensions.plugin_settings import PluginSettingsService
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.domain_records.test_http_domain_records import AUTHORIZATION, _route_app
from tests.integration.relevance.custody import test_selected_sources as sources
from tests.integration.relevance.runtime import test_selected_retrieval as retrieval
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture

PLUGIN = "ai.branespace.crm.simple"
API = "/api/v1/domain-record-authorities/" + PLUGIN


class SelectedAuthoritySwitchingContract:
    arrange = sources.SelectedSourcesContract.arrange

    def prepare_record_schema(self):
        from branespace.app.runtime.plugins.sources import (
            discover_activation_manifest_candidates,
            discover_source_plugins,
        )
        from branespace.app.services.extensions.management.lifecycle.commands import (
            activation_runtime_artifact_phase_result,
        )
        from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest
        from branespace.kernel.services.extensions.plugins.activation import (
            activation_candidate_for,
            manifest_contract_digest,
        )

        if not hasattr(self, "namespace"):
            from branespace.app.services.extensions.management.lifecycle.record_preparation import (
                prepare_record_schema_under_maintenance,
            )
            from branespace.bootstrap.storage.runtime import personal_storage_maintenance

            with personal_storage_maintenance(self.home.resolve()) as custody:
                prepare_record_schema_under_maintenance(
                    home=self.home,
                    plugin_id=PLUGIN,
                    plugin_source_roots=(self.catalog,),
                    custody=custody,
                )
            return
        candidates = discover_activation_manifest_candidates(
            discover_source_plugins((self.catalog,))
        )
        manifest = activation_candidate_for(PLUGIN, candidates).manifest
        phase = activation_runtime_artifact_phase_result(
            app_home=self.home, plugin_id=PLUGIN, activation_candidates=candidates
        )
        request = RecordSchemaRequest(
            PLUGIN,
            manifest.version,
            manifest_contract_digest(manifest),
            phase.runtime_artifact_revision,
            manifest.domain_record_types,
        )
        self.namespace.drain()
        with self.namespace.maintenance() as custody:
            custody.prepare_record_schema(request)

    def prepare(self):
        root = os.environ.get("BRANESPACE_RELEVANCE_PLUGIN_ROOT")
        if not root:
            self.skipTest("requires the real standalone CRM plugin source")
        self.arrange()
        self.catalog = self.home / "catalog"
        core = Path(__file__).resolve().parents[3] / "plugins"
        for name in ("core.domain_records", "core.relevance"):
            shutil.copytree(core / name, self.catalog / name)
        shutil.copytree(
            Path(root) / "crm.simple",
            self.catalog / "crm.simple",
            ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__", "node_modules"),
        )
        values = dict(
            home=self.home,
            plugin_id=PLUGIN,
            command_origin="local.cli",
            storage_provider=self.storage,
        )
        install_plugin(plugin_source_roots=(self.catalog,), **values)
        enable_plugin(**values)
        self.prepare_record_schema()
        activated = activate_plugin(plugin_source_roots=(self.catalog,), **values)
        self.assertTrue(activated.activated, activated.failure_code)
        loaded = load_plugin_runtime_providers(
            home=self.home, plugin_source_roots=(self.catalog,), storage_provider=self.storage
        )
        self.mounted = mount_plugin_runtime(
            home=self.home, source_roots=(self.catalog,), loading_result=loaded
        )
        self.addCleanup(lambda: asyncio.run(self.mounted.stop()))
        self.records = AppDomainRecordEndpoint(
            app_home=self.home, plugin_source_roots=(self.catalog,), mounted_runtime=self.mounted
        )
        self.authority = AppDomainRecordAuthorityEndpoint(
            storage_provider=self.storage,
            app_home=self.home,
            plugin_source_roots=(self.catalog,),
            mounted_runtime=self.mounted,
        )
        services = replace(
            _route_app(self.records).state.services, domain_record_authority_endpoint=self.authority
        )
        self.client = self.enterContext(TestClient(create_asgi_app(services=services)))
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.types = list_activated_domain_record_types(
                app_home=self.home, plugin_source_roots=(self.catalog,), storage_session=session
            )
        self.account = next(
            x for x in self.types if x.declaration.record_type_id == "crm.account.v1"
        )

    def create_account(self):
        action = str(uuid4())
        self.reference = {
            "declaring_plugin_id": PLUGIN,
            "record_type_id": self.account.declaration.record_type_id,
            "declaration_digest": self.account.declaration_digest,
        }
        result = self.client.post(
            "/api/v1/domain-records/create",
            headers=AUTHORIZATION | {"Idempotency-Key": action},
            json=self.reference
            | {
                "action_id": action,
                "document": {"name": "Synthetic private account", "lifecycle_stage": "prospect"},
            },
        )
        self.assertEqual(result.status_code, 201, result.text)
        return result.json()["record_id"]

    def seed_selected_remote(self, *, grants=2):
        # Existing remote selection is synthetic canonical setup. The remote
        # service is intentionally absent; returning local must need no network.
        with self.storage.session() as session, session.transaction() as scope:
            schema = session.settings_schema_reader(
                _settings_schema_activation_resolver(
                    plugin_source_roots=(self.catalog,), plugin_id=PLUGIN
                )
            )
            artifact = schema()
            saved = PluginSettingsService(
                settings=session.settings, events=session.events, transactions=session.transactions
            ).replace_in_current_transaction(
                scope=scope,
                schema_artifact=artifact,
                document=validate_plugin_settings_document(
                    {"storage_mode": "supabase"}, artifact.schema
                ),
                expected_revision=None,
                actor_id=None,
                current_schema_artifact=schema,
            )
            self.revision = saved.revision
            grant_service = ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            )
            for index in range(grants):
                coordinate = DomainRecordExternalAuthorityScope.from_parts(
                    declaring_plugin_id=PLUGIN,
                    plugin_version=self.account.plugin_version,
                    manifest_digest=self.account.manifest_digest,
                    runtime_artifact_revision=self.account.runtime_artifact_revision,
                    settings_revision=saved.revision,
                    mode_id="supabase",
                    provider_id=PLUGIN + ".supabase",
                    provider_plugin_id=PLUGIN,
                    connection_type_id=PLUGIN + ".connection.supabase",
                    connection_type_digest="sha256:" + "b" * 64,
                    connection_binding_digest="sha256:"
                    + hashlib.sha256(str(index).encode()).hexdigest(),
                    authority_declaration_digest=self.account.authority_digest,
                    record_declaration_set_digest=domain_record_declaration_set_digest(
                        PLUGIN, tuple(x.declaration for x in self.types)
                    ),
                )
                grant_service.grant_in_current_transaction(
                    scope=scope,
                    caller_plugin_id=PLUGIN,
                    capability_name=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
                    risk_class=DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS,
                    authority_scope_schema_id=coordinate.schema_id,
                    authority_scope=coordinate.payload,
                    authority_scope_digest=coordinate.digest,
                    actor_id=None,
                )

    def select_local(self, revision=None):
        return self.client.post(
            API + "/select-local",
            headers=AUTHORIZATION,
            json={"expected_settings_revision": self.revision if revision is None else revision},
        )

    def active_grants(self, *, schema_id=None, caller=PLUGIN, limit=1024):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            return session.scoped_permissions.list_current_grants(
                caller_plugin_id=caller,
                capability_name=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
                risk_class=DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS,
                status=ScopedPermissionGrantStatus.ACTIVE,
                limit=limit,
                authority_scope_schema_id=schema_id,
            )

    def state(self):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            return session.settings.get(plugin_id=PLUGIN), tuple(session.events.list_events())

    def save_settings(self, mode, *, storage_provider=None):
        return replace_plugin_settings(
            home=self.home,
            plugin_source_roots=(self.catalog,),
            plugin_id=PLUGIN,
            settings={"storage_mode": mode},
            expected_revision=self.revision,
            command_origin="local.http",
            storage_provider=self.storage if storage_provider is None else storage_provider,
        )

    def seed_unrelated_grants(self):
        with self.storage.session() as session, session.transaction() as scope:
            service = ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            )
            for caller, schema in (
                (PLUGIN, "a.unrelated.scope.v1"),
                ("example.other", DOMAIN_RECORD_EXTERNAL_AUTHORITY_SCOPE_SCHEMA_ID),
            ):
                payload = {"synthetic": "unrelated"}
                service.grant_in_current_transaction(
                    scope=scope,
                    caller_plugin_id=caller,
                    capability_name=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
                    risk_class=DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS,
                    authority_scope_schema_id=schema,
                    authority_scope=payload,
                    authority_scope_digest=scoped_authority_scope_digest(payload),
                    actor_id=None,
                )

    def test_return_to_local_revokes_external_grants_and_restores_private_records(self):
        self.prepare()
        record_id = self.create_account()
        self.seed_selected_remote()
        self.assertEqual(len(self.active_grants()), 2)
        with patch.object(external_authority, "_invoke_external_domain_record") as dispatch:
            selected = self.select_local()
        dispatch.assert_not_called()
        self.assertEqual(selected.status_code, 200, selected.text)
        self.assertEqual(selected.json()["selected_mode_id"], "local")
        self.assertEqual(self.active_grants(), ())
        read = self.client.post(
            "/api/v1/domain-records/read",
            headers=AUTHORIZATION,
            json=self.reference | {"record_id": record_id},
        )
        self.assertEqual(read.status_code, 200, read.text)
        self.assertEqual(read.json()["document"]["name"], "Synthetic private account")

    def test_local_reselection_is_idempotent(self):
        self.prepare()
        self.seed_selected_remote()
        selected = self.select_local()
        self.assertEqual(selected.status_code, 200, selected.text)
        self.revision = selected.json()["settings_revision"]
        before = self.state()
        again = self.select_local()
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(self.state(), before)

    def test_default_local_selection_needs_no_prior_settings_document(self):
        self.prepare()
        self.revision = None
        before = self.state()
        response = self.select_local()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["selected_mode_id"], "local")
        self.assertEqual(self.state(), before)

    def test_late_revoke_failure_rolls_back_settings_events_and_prior_revokes(self):
        self.prepare()
        self.seed_selected_remote()
        before, grants = self.state(), self.active_grants()
        revoke = ScopedPermissionGrantService.revoke_in_current_transaction
        completed = []

        def fault(service, **values):
            result = revoke(service, **values)
            completed.append(result)
            if len(completed) == 2:
                raise ScopedPermissionValidationError("synthetic-sensitive-fault")
            return result

        with patch.object(ScopedPermissionGrantService, "revoke_in_current_transaction", fault):
            response = self.select_local()
        self.assertEqual(len(completed), 2)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertNotIn("synthetic-sensitive-fault", response.text)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.active_grants(), grants)

    def test_competing_settings_save_rejects_stale_selection_without_revocation(self):
        self.prepare()
        self.seed_selected_remote()
        grants = self.active_grants()
        prepare = authority_ceremony.prepare_plugin_settings_replacement
        committed = []

        def race(**values):
            prepared = prepare(**values)
            self.save_settings("supabase")
            committed.append(self.state())
            return prepared

        with patch.object(authority_ceremony, "prepare_plugin_settings_replacement", race):
            response = self.select_local()
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(len(committed), 1)
        self.assertEqual(self.state(), committed[0])
        self.assertEqual(self.active_grants(), grants)

    def test_captured_history_change_after_preparation_rejects_writer(self):
        self.prepare()
        self.seed_selected_remote()
        before, grants = self.state(), self.active_grants()
        prepare = authority_ceremony.prepare_plugin_settings_replacement

        def change_history(**values):
            prepared = prepare(**values)
            storage = self.authority._ceremony._record_storage
            history_id = str(uuid4())
            self.enterContext(
                patch.object(
                    storage,
                    "history",
                    replace(
                        storage.history,
                        history_id=history_id,
                        identity=replace(storage.history.identity, history_id=history_id),
                    ),
                )
            )
            return prepared

        with patch.object(
            authority_ceremony, "prepare_plugin_settings_replacement", change_history
        ):
            response = self.select_local()
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.active_grants(), grants)

    def test_principal_change_after_preparation_rejects_writer(self):
        self.prepare()
        self.seed_selected_remote()
        before, grants = self.state(), self.active_grants()
        prepare = authority_ceremony.prepare_plugin_settings_replacement

        def change_principal(**values):
            prepared = prepare(**values)
            storage = self.authority._ceremony._record_storage
            self.enterContext(
                patch.object(
                    storage, "principal", replace(storage.principal, principal_id=str(uuid4()))
                )
            )
            return prepared

        with patch.object(
            authority_ceremony, "prepare_plugin_settings_replacement", change_principal
        ):
            response = self.select_local()
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.active_grants(), grants)

    def test_source_release_change_after_preparation_rejects_writer(self):
        self.prepare()
        self.seed_selected_remote()
        before, grants = self.state(), self.active_grants()
        prepare = authority_ceremony.prepare_plugin_settings_replacement

        def change_source(**values):
            prepared = prepare(**values)
            path = self.catalog / "crm.simple" / "plugin.json"
            manifest = json.loads(path.read_text())
            manifest["version"] = "999.0.0"
            path.write_text(json.dumps(manifest))
            return prepared

        with patch.object(authority_ceremony, "prepare_plugin_settings_replacement", change_source):
            response = self.select_local()
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.active_grants(), grants)

    def test_all_pages_are_revoked_with_exact_schema_and_caller_filters(self):
        self.prepare()
        self.seed_selected_remote(grants=129)
        self.seed_unrelated_grants()
        self.assertEqual(len(self.active_grants()), 130)
        matching = self.active_grants(
            schema_id=DOMAIN_RECORD_EXTERNAL_AUTHORITY_SCOPE_SCHEMA_ID, limit=1
        )
        self.assertEqual(len(matching), 1)
        self.assertEqual(
            matching[0].authority_scope_schema_id, DOMAIN_RECORD_EXTERNAL_AUTHORITY_SCOPE_SCHEMA_ID
        )
        before_other = self.active_grants(caller="example.other")
        before_schema = self.active_grants(schema_id="a.unrelated.scope.v1")
        response = self.select_local()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.active_grants(), before_schema)
        self.assertEqual(self.active_grants(caller="example.other"), before_other)

    def test_unwitnessed_grant_projection_aborts_selection(self):
        self.prepare()
        self.seed_selected_remote()
        payload = {"synthetic": "projection-without-canonical-fact"}
        with self.storage.session() as session, session.transaction():
            session.scoped_permissions.grant(
                caller_plugin_id=PLUGIN,
                capability_name=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
                risk_class=DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS,
                authority_scope_schema_id=DOMAIN_RECORD_EXTERNAL_AUTHORITY_SCOPE_SCHEMA_ID,
                authority_scope=payload,
                authority_scope_digest=scoped_authority_scope_digest(payload),
                granted_by=None,
            )
        before = self.state()
        response = self.select_local()
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(self.state(), before)
        with self.assertRaises(ScopedPermissionGrantReadError):
            self.active_grants(schema_id=DOMAIN_RECORD_EXTERNAL_AUTHORITY_SCOPE_SCHEMA_ID)

    def test_ordinary_settings_save_cannot_bypass_authority_ceremony(self):
        self.prepare()
        self.seed_selected_remote()
        before, grants = self.state(), self.active_grants()
        with self.assertRaises(PluginSettingsCommandValidationError):
            self.save_settings("local")
        self.assertEqual(self.state(), before)
        self.assertEqual(self.active_grants(), grants)

    def test_configuration_only_provider_remains_closed(self):
        self.prepare()
        self.seed_selected_remote()
        before, grants = self.state(), self.active_grants()

        class ConfigurationOnly:
            session = self.storage.session

        with self.assertRaises(PluginSettingsUnavailableError):
            self.save_settings("supabase", storage_provider=ConfigurationOnly())
        self.assertEqual(self.state(), before)
        self.assertEqual(self.active_grants(), grants)

    def test_lost_commit_acknowledgement_is_not_retried_or_reported_as_success(self):
        self.prepare()
        self.seed_selected_remote()
        storage = self.authority._ceremony._storage()
        transaction = storage.transaction
        commits = []

        @contextmanager
        def lost_reply(session):
            with transaction(session) as scope:
                yield scope
            commits.append(True)
            raise TransactionCommitOutcomeUnknownError("synthetic-sensitive-commit-fault")

        with patch.object(storage, "transaction", lost_reply):
            response = self.select_local()
        # The existing Shell treats selection 5xx as outcome_unknown and locks
        # further selection until an explicit refresh. No server retry occurs.
        self.assertEqual(response.status_code, 503, response.text)
        self.assertIn("unconfirmed", response.text)
        self.assertNotIn("synthetic-sensitive-commit-fault", response.text)
        self.assertEqual(commits, [True])
        settings, _ = self.state()
        self.assertEqual(settings.settings["storage_mode"], "local")
        self.assertEqual(self.active_grants(), ())
        observed = self.client.get(API, headers=AUTHORIZATION)
        self.assertEqual(observed.status_code, 200, observed.text)
        self.assertEqual(observed.json()["selected_mode_id"], "local")
        self.assertEqual(self.select_local().status_code, 409)

    def test_latest_non_owner_grant_fact_aborts_selection(self):
        self.prepare()
        self.seed_selected_remote()
        grant = self.active_grants()[0]
        with self.storage.session() as session, session.transaction():
            session.events.append(
                event_type=SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
                source="example.foreign",
                actor_id=None,
                payload={
                    "caller_plugin_id": grant.caller_plugin_id,
                    "capability_name": grant.capability_name,
                    "risk_class": grant.risk_class.value,
                    "authority_scope_schema_id": grant.authority_scope_schema_id,
                    "authority_scope_digest": grant.authority_scope_digest,
                    "authority_scope": grant.authority_scope,
                },
            )
        before = self.state()
        response = self.select_local()
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(self.state(), before)

    def test_exact_schema_filter_rejects_invalid_input(self):
        self.arrange()
        for schema in ("", " ", 12, False):
            with self.subTest(schema=schema), self.assertRaises(ScopedPermissionGrantReadError):
                self.active_grants(schema_id=schema)


class SQLiteSelectedAuthoritySwitchingTests(SelectedAuthoritySwitchingContract, unittest.TestCase):
    setUp = retrieval.SQLiteSelectedRetrievalTests.setUp


class PostgreSQLSelectedAuthoritySwitchingTests(
    SelectedAuthoritySwitchingContract, PostgreSQLRestoreFixture
):
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = self.provider(self.history)
        self.addCleanup(lambda: self.assertFalse(database_path(self.home).exists()))
