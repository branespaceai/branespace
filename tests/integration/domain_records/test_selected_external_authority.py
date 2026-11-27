"""Real CRM external entry and transport against selected Core storage."""

import io
import json
import sys
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.extensions.domain_records import (
    authority,
    authority_ceremony,
    external_authority,
)
from branespace.app.services.extensions.domain_records.tool_service import (
    DomainRecordServiceOutcomeUnknown,
    DomainRecordServiceUnavailable,
    prepare_domain_record_service,
)
from branespace.app.services.extensions.management.settings import (
    PluginSettingsCommandValidationError,
    replace_plugin_settings,
)
from branespace.app.services.governance.connections.lifecycle.commands import (
    create_connection,
    disable_connection,
    set_global_default_connection,
)
from branespace.kernel.domain.domain_records.external_authority import (
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_DIGEST,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUEST_SCHEMA_ID,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_RESPONSE_SCHEMA_ID,
    DomainRecordExternalAuthorityRequest,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    domain_record_declaration_set_digest,
)
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionValidationError
from branespace.kernel.domain.substrate.secrets import SecretValue
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.domain_records import test_selected_authority_switching as local
from tests.integration.domain_records.external_authority_fixtures import _record
from tests.integration.domain_records.test_domain_record_tool_service import _open

PLUGIN = local.PLUGIN
CONNECTION_TYPE = PLUGIN + ".connection.supabase"


class SyntheticVault:
    def __init__(self):
        self.reads = []

    def has_secret(self, reference):
        return str(reference) == "fixture:crm"

    def read_secret(self, reference):
        if not self.has_secret(reference):
            raise ValueError("missing synthetic credential")
        self.reads.append(str(reference))
        return SecretValue("sb_secret_synthetic_test_only")


class SelectedExternalAuthorityContract:
    arrange = local.SelectedAuthoritySwitchingContract.arrange
    prepare = local.SelectedAuthoritySwitchingContract.prepare
    prepare_record_schema = local.SelectedAuthoritySwitchingContract.prepare_record_schema
    create_account = local.SelectedAuthoritySwitchingContract.create_account
    select_local = local.SelectedAuthoritySwitchingContract.select_local
    active_grants = local.SelectedAuthoritySwitchingContract.active_grants
    state = local.SelectedAuthoritySwitchingContract.state

    def prepared_tool_service(self):
        return prepare_domain_record_service(
            home=self.home,
            plugin_source_roots=(self.catalog,),
            mounted_runtime=self.mounted,
            provider_plugin_id=PLUGIN,
            scope={
                "record_access": [
                    {
                        "record_type_id": self.account.declaration.record_type_id,
                        "operations": ["query", "create"],
                    }
                ]
            },
            storage_provider=self.storage,
            vault=self.vault,
        )

    def test_tool_host_service_keeps_selected_external_scope_and_revocation(self):
        self.authorize()
        prepared = self.prepared_tool_service()
        self.assertEqual(prepared.data_egress_class, "user_owned_remote")
        self.assertEqual(
            (prepared.effect_floor, prepared.risk_floor), ("non_idempotent_write", "high")
        )
        self.assertEqual(self.requests, [])
        self.assertEqual(self.vault.reads, [])
        adapter, sdk, effects, _ = _open(prepared)
        self.addCleanup(adapter.close)
        page = sdk.query(record_type_id=self.account.declaration.record_type_id)
        self.assertEqual(len(page["records"]), 1)
        self.assertIn("Synthetic remote account", str(page))
        self.assertNotIn(self.local_record, str(page))
        self.assertEqual(effects, [])
        self.revoke()
        requests, reads = tuple(self.requests), tuple(self.vault.reads)
        with self.assertRaises(DomainRecordServiceUnavailable):
            sdk.query(record_type_id=self.account.declaration.record_type_id)
        self.assertEqual(tuple(self.requests), requests)
        self.assertEqual(tuple(self.vault.reads), reads)

    def test_tool_host_service_retains_remote_mutation_uncertainty(self):
        self.authorize()
        prepared = self.prepared_tool_service()
        adapter, sdk, effects, _ = _open(prepared)
        self.addCleanup(adapter.close)
        with self.assertRaises(DomainRecordServiceOutcomeUnknown):
            sdk.create(
                record_type_id=self.account.declaration.record_type_id,
                document={"name": "Remote pending account", "lifecycle_stage": "prospect"},
            )
        self.assertEqual(effects, ["unknown"])
        self.assertEqual(
            [name for name, _ in self.requests], ["authority_status", "apply_record_command"]
        )
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(len(session.domain_records.list_semantic_snapshot(limit=10)), 1)

    def prepare_external(self):
        self.prepare()
        self.vault = SyntheticVault()
        self.authority._ceremony._vault = self.vault
        self.records._vault = self.vault
        created = create_connection(
            home=self.home,
            plugin_source_roots=(self.catalog,),
            connection_type_id=CONNECTION_TYPE,
            display_name="Synthetic private CRM",
            settings={"project_url": "https://synthetic.invalid"},
            secret_refs={"secret_key": "fixture:crm"},
            command_origin="local.cli",
            storage_provider=self.storage,
        )
        self.connection_id = created.connection_id
        set_global_default_connection(
            home=self.home,
            connection_type_id=CONNECTION_TYPE,
            connection_id=created.connection_id,
            command_origin="local.cli",
            storage_provider=self.storage,
        )
        self.requests = []
        self.rpc_hook = None
        self.enterContext(patch("urllib.request.build_opener", return_value=self))

    def open(self, request, *, timeout):
        """Only the network boundary is synthetic; CRM parses actual RPC JSON."""
        operation = request.full_url.rsplit("/", 1)[-1]
        payload = json.loads(request.data)
        self.requests.append((operation, payload))
        if operation == "authority_status":
            result = {
                "schema_version": 1,
                "ready": True,
                "contract_id": "domain.records.external_authority.v1",
                "contract_digest": DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_DIGEST,
                "plugin_id": PLUGIN,
                "authority_declaration_digest": self.account.authority_digest,
                "record_declaration_set_digest": domain_record_declaration_set_digest(
                    PLUGIN, tuple(x.declaration for x in self.types)
                ),
                "record_declarations": [
                    {
                        "record_type_id": x.declaration.record_type_id,
                        "declaration_digest": x.declaration_digest,
                    }
                    for x in self.types
                ],
                "corpus_revision": 7,
            }
        elif operation == "query_records":
            result = {
                "schema_version": 1,
                "operation": "query",
                "corpus_revision": 7,
                "provider_trace": {
                    "provider_id": PLUGIN + ".supabase",
                    "provider_plugin_id": PLUGIN,
                    "request_schema": DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUEST_SCHEMA_ID,
                    "response_schema": DOMAIN_RECORD_EXTERNAL_AUTHORITY_RESPONSE_SCHEMA_ID,
                },
                "record_type_id": payload["p_request"]["record_type_id"],
                "declaration_digest": payload["p_request"]["declaration_digest"],
                "records": [
                    _record(
                        self.account,
                        document={
                            "name": "Synthetic remote account",
                            "lifecycle_stage": "prospect",
                        },
                    )
                ],
                "truncated": False,
            }
        elif operation == "apply_record_command":
            raise TimeoutError("synthetic unavailable mutation reply")
        else:
            raise AssertionError("unexpected synthetic RPC")
        if self.rpc_hook is not None:
            self.rpc_hook(operation, payload)
        response = io.BytesIO(json.dumps(result).encode())
        response.status = 200
        return response

    def select_external(self):
        current = self.state()[0]
        return self.client.post(
            local.API + "/select-external",
            headers=local.AUTHORIZATION,
            json={
                "expected_settings_revision": None if current is None else current.revision,
                "mode_id": "supabase",
                "authorize_exact_scope": True,
            },
        )

    def query(self):
        return self.client.post(
            "/api/v1/domain-records/query",
            headers=local.AUTHORIZATION,
            json=self.reference | {"limit": 10},
        )

    def authorize(self):
        self.prepare_external()
        self.local_record = self.create_account()
        selected = self.select_external()
        self.assertEqual(selected.status_code, 200, selected.text)
        self.revision = selected.json()["settings_revision"]
        return selected.json()

    def revoke(self, *, regrant=False):
        grant = self.active_grants()[0]
        with self.storage.session() as session, session.transaction() as scope:
            service = ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            )
            key = dict(
                caller_plugin_id=grant.caller_plugin_id,
                capability_name=grant.capability_name,
                risk_class=grant.risk_class,
                authority_scope_schema_id=grant.authority_scope_schema_id,
                authority_scope_digest=grant.authority_scope_digest,
            )
            service.revoke_in_current_transaction(scope=scope, **key, actor_id=None)
            if regrant:
                service.grant_in_current_transaction(
                    scope=scope, **key, authority_scope=grant.authority_scope, actor_id=None
                )

    def test_real_crm_external_query_uses_selected_connection_and_grant(self):
        self.prepare_external()
        self.create_account()
        response = self.select_external()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["selected_mode_id"], "supabase")
        self.assertEqual(self.requests, [])
        query = self.client.post(
            "/api/v1/domain-records/query",
            headers=local.AUTHORIZATION,
            json=self.reference | {"limit": 10},
        )
        self.assertEqual(query.status_code, 200, query.text)
        self.assertIn("Synthetic remote account", query.text)
        self.assertNotIn("Synthetic private account", query.text)
        self.assertEqual(self.vault.reads, ["fixture:crm"])
        self.assertEqual([name for name, _ in self.requests], ["authority_status", "query_records"])
        self.assertEqual(len(self.active_grants()), 1)

    def test_return_to_local_preserves_private_dataset_and_stops_remote_dispatch(self):
        self.authorize()
        self.assertEqual(self.query().status_code, 200)
        remote_requests = tuple(self.requests)
        response = self.select_local()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.active_grants(), ())
        local_query = self.query()
        self.assertEqual(local_query.status_code, 200, local_query.text)
        self.assertIn(self.local_record, local_query.text)
        self.assertEqual(tuple(self.requests), remote_requests)

    def test_same_external_selection_is_idempotent(self):
        self.authorize()
        before, grants = self.state(), self.active_grants()
        response = self.select_external()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.active_grants(), grants)
        self.assertEqual(self.vault.reads, [])
        self.assertEqual(self.requests, [])

    def test_late_grant_failure_rolls_back_selector_and_canonical_events(self):
        self.prepare_external()
        before = self.state()
        grant = ScopedPermissionGrantService.grant_in_current_transaction

        def fail(service, **values):
            grant(service, **values)
            raise ScopedPermissionValidationError("synthetic-sensitive-grant-fault")

        with patch.object(ScopedPermissionGrantService, "grant_in_current_transaction", fail):
            response = self.select_external()
        self.assertEqual(response.status_code, 503, response.text)
        self.assertNotIn("synthetic-sensitive-grant-fault", response.text)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.active_grants(), ())

    def test_connection_disabled_after_preparation_prevents_selection(self):
        self.prepare_external()
        prepare = authority_ceremony.prepare_plugin_settings_replacement
        after_disable = []

        def disable(**values):
            result = prepare(**values)
            disable_connection(
                home=self.home,
                connection_id=self.connection_id,
                command_origin="local.cli",
                storage_provider=self.storage,
            )
            after_disable.append(self.state())
            return result

        with patch.object(authority_ceremony, "prepare_plugin_settings_replacement", disable):
            response = self.select_external()
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(self.state(), after_disable[0])
        self.assertEqual(self.active_grants(), ())
        self.assertEqual(self.requests, [])

    def test_ordinary_settings_cannot_enter_external_mode(self):
        self.prepare_external()
        before = self.state()
        with self.assertRaises(PluginSettingsCommandValidationError):
            replace_plugin_settings(
                home=self.home,
                plugin_source_roots=(self.catalog,),
                plugin_id=PLUGIN,
                settings={"storage_mode": "supabase"},
                expected_revision=None,
                command_origin="local.http",
                storage_provider=self.storage,
            )
        self.assertEqual(self.state(), before)
        self.assertEqual(self.active_grants(), ())

    def test_revoked_grant_prevents_secret_read_and_dispatch(self):
        self.authorize()
        self.revoke()
        response = self.query()
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(self.vault.reads, [])
        self.assertEqual(self.requests, [])

    def test_connection_change_during_secret_read_prevents_network_dispatch(self):
        self.authorize()
        read = self.vault.read_secret

        def disable(reference):
            value = read(reference)
            disable_connection(
                home=self.home,
                connection_id=self.connection_id,
                command_origin="local.cli",
                storage_provider=self.storage,
            )
            return value

        with patch.object(self.vault, "read_secret", disable):
            response = self.query()
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(self.requests, [])

    def test_revocation_after_remote_read_withholds_response(self):
        self.authorize()
        self.rpc_hook = lambda operation, _: self.revoke() if operation == "query_records" else None
        response = self.query()
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(len(self.requests), 2)

    def test_regrant_does_not_resurrect_an_inflight_read(self):
        self.authorize()
        self.rpc_hook = lambda operation, _: (
            self.revoke(regrant=True) if operation == "query_records" else None
        )
        response = self.query()
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(len(self.active_grants()), 1)
        self.rpc_hook = None
        self.assertEqual(self.query().status_code, 200)

    def test_revocation_during_secret_presence_check_is_visible_before_dispatch(self):
        self.authorize()
        has = self.vault.has_secret
        once = []

        def revoke(reference):
            if not once:
                once.append(True)
                self.revoke()
            return has(reference)

        with patch.object(self.vault, "has_secret", revoke):
            response = self.query()
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(once, [True])
        self.assertEqual(self.requests, [])
        self.assertEqual(self.vault.reads, [])

    def test_unknown_remote_mutation_is_not_replayed_or_written_to_local_records(self):
        self.authorize()
        before = self.state()
        action = str(uuid4())
        response = self.client.post(
            "/api/v1/domain-records/create",
            headers=local.AUTHORIZATION | {"Idempotency-Key": action},
            json=self.reference
            | {
                "action_id": action,
                "document": {"name": "Synthetic remote account", "lifecycle_stage": "prospect"},
            },
        )
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(response.json()["result_state"], "outcome_unknown")
        self.assertEqual(
            [name for name, _ in self.requests], ["authority_status", "apply_record_command"]
        )
        self.assertEqual(self.state(), before)
        self.assertNotIn("sb_secret", response.text)

    def test_query_retains_runtime_storage_without_home_reselection(self):
        self.authorize()
        with patch.object(
            authority, "select_core_storage", side_effect=AssertionError("reselection")
        ):
            response = self.query()
        self.assertEqual(response.status_code, 200, response.text)

    def test_authority_inventory_borrows_one_read_and_mounted_declarations(self):
        from branespace.app.services.extensions.domain_records import catalog

        self.prepare_external()
        ceremony = self.authority._ceremony
        ceremony._storage()
        phase = type(self.storage).phase_session
        phases = []

        def acquire(owner, *args, **kwargs):
            phases.append(owner)
            return phase(owner, *args, **kwargs)

        with (
            patch.object(type(self.storage), "phase_session", acquire),
            patch.object(
                catalog, "discover_source_plugins", side_effect=AssertionError("rediscovery")
            ),
            patch.object(
                authority, "select_core_storage", side_effect=AssertionError("reselection")
            ),
        ):
            result = ceremony.list()
        self.assertEqual(len(result), 1)
        self.assertTrue(result[0].modes[0].ready)
        self.assertEqual(phases, [self.storage])
        self.assertEqual(self.requests, [])
        self.assertEqual(self.vault.reads, [])

    def test_public_inspection_and_provider_dispatch_release_selected_native_leases(self):
        from branespace.data_layer.common.transactions.connections import ConnectionOwner

        self.authorize()
        runtime = self.mounted.loading_result_for_host(
            app_home=self.home, source_roots=(self.catalog,)
        )
        handler = next(
            item.handler
            for item in runtime.provider_handlers
            if item.provider_id == PLUGIN + ".supabase"
        )
        while hasattr(handler, "__wrapped__"):
            handler = handler.__wrapped__
        owners, readings, observer_errors = set(), [], []
        lease = ConnectionOwner.lease

        @contextmanager
        def borrow(owner, *args, **kwargs):
            owners.add(owner)
            with lease(owner, *args, **kwargs) as active:
                yield active

        def observe(label):
            try:
                readings.append((label, sum(owner.state().active for owner in owners)))
            except Exception as error:
                observer_errors.append(type(error).__name__)

        def profile(frame, event, _argument):
            if event == "call" and frame.f_code is handler.__code__:
                observe("provider")

        present, read = self.vault.has_secret, self.vault.read_secret

        def has_secret(reference):
            observe("vault_presence")
            return present(reference)

        def read_secret(reference):
            observe("vault_read")
            return read(reference)

        request = DomainRecordExternalAuthorityRequest.from_payload(
            {
                "schema_version": 1,
                "operation": "query",
                "limit": 10,
                "record_type_id": self.account.declaration.record_type_id,
                "declaration_digest": self.account.declaration_digest,
            }
        )
        before = self.state()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            local_records = tuple(session.domain_records.list_semantic_snapshot(limit=10))
        self.assertEqual(len(local_records), 1)
        self.assertIsNone(sys.getprofile())
        arguments = dict(
            app_home=self.home,
            plugin_source_roots=(self.catalog,),
            mounted_runtime=self.mounted,
            declaring_plugin_id=PLUGIN,
            authority_mode_id="supabase",
            vault=self.vault,
        )
        with (
            patch.object(ConnectionOwner, "lease", borrow),
            patch.object(self.vault, "has_secret", has_secret),
            patch.object(self.vault, "read_secret", read_secret),
            patch.object(
                authority, "select_core_storage", side_effect=AssertionError("reselection")
            ),
        ):
            try:
                sys.setprofile(profile)
                inspected = external_authority.inspect_external_domain_record_route(
                    **arguments, settings_revision=self.revision
                )
                self.assertTrue(inspected.ready)
                invoked = external_authority.invoke_external_domain_record(
                    **arguments,
                    request=request,
                    expected_authority_scope_digest=inspected.scope.digest,
                )
            finally:
                sys.setprofile(None)
        self.assertEqual(invoked.invocation_state, "succeeded")
        self.assertTrue(owners)
        self.assertEqual(observer_errors, [])
        self.assertEqual(
            {label for label, _ in readings}, {"vault_presence", "vault_read", "provider"}
        )
        self.assertTrue(all(active == 0 for _, active in readings), readings)
        self.assertEqual(self.state(), before, "External query created a local mirror")
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                tuple(session.domain_records.list_semantic_snapshot(limit=10)), local_records
            )

    def test_unavailable_remote_authority_never_falls_back_to_the_local_dataset(self):
        self.authorize()
        before = self.state()
        with patch(
            "urllib.request.build_opener", side_effect=TimeoutError("synthetic unavailable")
        ):
            response = self.query()
        self.assertEqual(response.status_code, 503, response.text)
        self.assertNotIn(self.local_record, response.text)
        self.assertNotIn("Synthetic private account", response.text)
        self.assertEqual(self.requests, [])
        self.assertEqual(self.state(), before)
        # The independent local dataset is still present; it becomes visible
        # only through an explicit authority switch, not remote failure.
        selected = self.select_local()
        self.assertEqual(selected.status_code, 200, selected.text)
        local_query = self.query()
        self.assertEqual(local_query.status_code, 200, local_query.text)
        self.assertIn(self.local_record, local_query.text)

    def test_unwitnessed_connection_projection_prevents_credential_read(self):
        self.authorize()
        with self.storage.session() as session, session.transaction():
            record = session.connections.get(self.connection_id)
            session.connections.update(
                connection_id=record.connection_id,
                display_name=record.display_name,
                connection_type_id=record.connection_type_id,
                declaring_plugin_id=record.declaring_plugin_id,
                connection_type_digest=record.connection_type_digest,
                settings={"project_url": "https://unattested.invalid"},
                secret_refs=record.secret_refs,
            )
        response = self.query()
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(self.vault.reads, [])
        self.assertEqual(self.requests, [])

    def test_changed_captured_history_after_rpc_withholds_remote_document(self):
        self.authorize()
        preseal = external_authority._preseal_external_domain_record_route
        captured = []

        def retain(**values):
            result = preseal(**values)
            captured.append(result)
            return result

        def change_history(operation, _):
            if operation != "query_records":
                return
            storage = captured[0].record_storage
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

        self.rpc_hook = change_history
        with patch.object(external_authority, "_preseal_external_domain_record_route", retain):
            response = self.query()
        self.assertEqual(response.status_code, 503, response.text)
        self.assertNotIn("Synthetic remote account", response.text)
        self.assertEqual(len(self.requests), 2)


class SQLiteSelectedExternalAuthorityTests(SelectedExternalAuthorityContract, unittest.TestCase):
    setUp = local.SQLiteSelectedAuthoritySwitchingTests.setUp


class PostgreSQLSelectedExternalAuthorityTests(
    SelectedExternalAuthorityContract, local.PostgreSQLRestoreFixture
):
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = self.provider(self.history)
        self.addCleanup(lambda: self.assertFalse(local.database_path(self.home).exists()))
