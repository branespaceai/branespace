from __future__ import annotations

import io
import json
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from branespace.app.server.features.extensions.domain_records.composition import (
    AppDomainRecordEndpoint,
)
from branespace.app.services.extensions.domain_records import authority
from branespace.app.services.extensions.domain_records.authority_ceremony import (
    DomainRecordAuthorityCeremony,
    DomainRecordAuthorityCeremonyNotFound,
)
from branespace.app.services.extensions.domain_records.catalog import (
    list_activated_domain_record_types,
)
from branespace.app.services.extensions.domain_records.commands import create_domain_record
from branespace.surfaces.http.features.extensions.domain_records.contracts import (
    DomainRecordEndpointConflict,
)
from tests.integration.domain_records import external_authority_fixtures as remote
from tests.integration.domain_records import test_selected_external_authority as selected
from tests.integration.domain_records.test_domain_record_commands import (
    PLUGIN_ID,
    RECORD_TYPE_ID,
    _write_plugin,
)
from tests.support.plugins.lifecycle import initialized_home, install_enable_activate_plugin
from tests.support.substrate.home import sqlite_storage_provider


class LocalDomainRecordAuthorityFenceTests(unittest.TestCase):
    def test_implicit_local_inspection_proves_scope_without_adding_selection_ceremony(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home, roots, _, _, expected = self._fixture(Path(temporary))
            ceremony = DomainRecordAuthorityCeremony(
                storage_provider=sqlite_storage_provider(home),
                app_home=home,
                plugin_source_roots=roots,
                mounted_runtime=None,
                vault=None,
                route_inspector=None,
            )
            inspected = ceremony.inspect(plugin_id=PLUGIN_ID)
            self.assertEqual(inspected.authority_scope_digest, expected["scope_digest"])
            self.assertEqual(inspected.selected_mode_id, "local")
            self.assertIsNone(inspected.settings_revision)
            self.assertTrue(inspected.modes[0].ready)
            self.assertEqual(ceremony.list(), ())
            with self.assertRaises(DomainRecordAuthorityCeremonyNotFound):
                ceremony.select_local(plugin_id=PLUGIN_ID, expected_settings_revision=None)

    def test_current_read_replace_and_stale_scope_leave_canonical_record_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home, roots, endpoint, reference, expected = self._fixture(Path(temporary))
            read = endpoint.read(**reference, expected_authority=expected)
            self.assertEqual(read.record.revision, 1)
            action = str(uuid.uuid4())
            saved = endpoint.replace(
                **reference,
                expected_authority=expected,
                authority_scope="local-test",
                idempotency_key=action,
                action_id=action,
                expected_revision=1,
                document={"title": "Changed", "note": "Reviewed"},
            )
            self.assertEqual(saved.result_state, "updated")
            for stale in (
                expected | {"mode_id": "remote"},
                expected | {"scope_digest": "sha256:" + "f" * 64},
            ):
                with self.subTest(stale=stale), self.assertRaises(DomainRecordEndpointConflict):
                    endpoint.read(**reference, expected_authority=stale)
                action = str(uuid.uuid4())
                with self.subTest(stale=stale), self.assertRaises(DomainRecordEndpointConflict):
                    endpoint.replace(
                        **reference,
                        expected_authority=stale,
                        authority_scope="local-test",
                        idempotency_key=action,
                        action_id=action,
                        expected_revision=2,
                        document={"title": "Must not write", "note": "Other dataset"},
                    )
            current = endpoint.read(
                **reference, expected_authority=expected | {"settings_revision": "another-revision"}
            )
            self.assertEqual(current.record.revision, 2)
            self.assertEqual(current.document["title"], "Changed")

    def test_authority_is_rechecked_inside_write_transaction_before_reserving_action(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            _, _, endpoint, reference, expected = self._fixture(Path(temporary))
            action = str(uuid.uuid4())
            with (
                patch(
                    "branespace.app.services.extensions.domain_records.commands."
                    "require_expected_local_domain_record_authority",
                    side_effect=authority.DomainRecordAuthorityConflict("Changed during review"),
                ) as fence,
                patch(
                    "branespace.app.services.extensions.domain_records.commands._reserve"
                ) as reserve,
                self.assertRaises(DomainRecordEndpointConflict),
            ):
                endpoint.replace(
                    **reference,
                    expected_authority=expected,
                    authority_scope="local-test",
                    idempotency_key=action,
                    action_id=action,
                    expected_revision=1,
                    document={"title": "Must not write", "note": "Drift"},
                )
            fence.assert_called_once()
            reserve.assert_not_called()
            self.assertEqual(endpoint.read(**reference).record.revision, 1)

    def _fixture(self, root: Path):
        home = initialized_home(root)
        source_root = root / "sources"
        _write_plugin(source_root)
        install_enable_activate_plugin(home, PLUGIN_ID, source_root)
        roots = (source_root,)
        records = list_activated_domain_record_types(app_home=home, plugin_source_roots=roots)
        with (
            sqlite_storage_provider(home).session(readonly=True) as session,
            session.read_snapshot(),
        ):
            selected = authority.resolve_domain_record_authority(
                app_home=home, activated=records[0], storage_session=session
            )
        expected = {
            "mode_id": selected.mode.id,
            "settings_revision": selected.settings_revision,
            "scope_digest": authority.local_domain_record_authority_coordinate_digest(
                records,
                selected=selected,
            ),
        }
        action = str(uuid.uuid4())
        reference = {
            "declaring_plugin_id": PLUGIN_ID,
            "record_type_id": RECORD_TYPE_ID,
            "declaration_digest": records[0].declaration_digest,
        }
        created = create_domain_record(
            app_home=home,
            plugin_source_roots=roots,
            **reference,
            authority_scope="local-test",
            idempotency_key=action,
            action_id=action,
            document={"title": "Original", "note": "Original"},
        )
        endpoint = AppDomainRecordEndpoint(app_home=home, plugin_source_roots=roots)
        self.addCleanup(endpoint.close)
        return (
            home,
            roots,
            endpoint,
            reference | {"record_id": created.record_id},
            expected,
        )


class ExternalDomainRecordAuthorityFenceTests(unittest.TestCase):
    """Real selected storage and CRM runtime; only remote RPC replies are synthetic."""

    setUp = selected.SQLiteSelectedExternalAuthorityTests.setUp
    arrange = selected.SelectedExternalAuthorityContract.arrange
    prepare = selected.SelectedExternalAuthorityContract.prepare
    prepare_record_schema = selected.SelectedExternalAuthorityContract.prepare_record_schema
    create_account = selected.SelectedExternalAuthorityContract.create_account
    prepare_external = selected.SelectedExternalAuthorityContract.prepare_external
    select_external = selected.SelectedExternalAuthorityContract.select_external
    authorize = selected.SelectedExternalAuthorityContract.authorize
    state = selected.SelectedExternalAuthorityContract.state

    def inspect(self):
        return selected.external_authority.inspect_external_domain_record_route(
            app_home=self.home,
            plugin_source_roots=(self.catalog,),
            mounted_runtime=self.mounted,
            declaring_plugin_id=selected.PLUGIN,
            authority_mode_id="supabase",
            settings_revision=self.revision,
            vault=self.vault,
        )

    def invoke(self, request, scope):
        return selected.external_authority.invoke_external_domain_record(
            app_home=self.home,
            plugin_source_roots=(self.catalog,),
            mounted_runtime=self.mounted,
            declaring_plugin_id=selected.PLUGIN,
            authority_mode_id="supabase",
            request=request,
            vault=self.vault,
            expected_authority_scope_digest=scope,
        )

    def request(self, operation):
        from branespace.kernel.domain.domain_records.external_authority import (
            DomainRecordExternalAuthorityRequest,
        )

        value = dict(
            schema_version=1,
            operation=operation,
            record_type_id=self.account.declaration.record_type_id,
            declaration_digest=self.account.declaration_digest,
            record_id=remote.RECORD_ID,
        )
        if operation == "replace":
            value.update(
                expected_revision=1,
                action_id=str(uuid.uuid4()),
                request_digest="sha256:" + "4" * 64,
                document_json=remote._canonical(
                    {"name": "Remote account", "lifecycle_stage": "prospect"}
                ),
            )
        return DomainRecordExternalAuthorityRequest.from_payload(value)

    def open(self, request, *, timeout):
        operation = request.full_url.rsplit("/", 1)[-1]
        if operation == "authority_status":
            return selected.SelectedExternalAuthorityContract.open(self, request, timeout=timeout)
        payload = json.loads(request.data)
        self.requests.append((operation, payload))
        command = payload["p_request"]
        document = {"name": "Remote account", "lifecycle_stage": "prospect"}
        result = dict(
            schema_version=1,
            operation=command["operation"],
            corpus_revision=7,
            provider_trace={
                "provider_id": selected.PLUGIN + ".supabase",
                "provider_plugin_id": selected.PLUGIN,
                "request_schema": selected.DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUEST_SCHEMA_ID,
                "response_schema": selected.DOMAIN_RECORD_EXTERNAL_AUTHORITY_RESPONSE_SCHEMA_ID,
            },
            record_type_id=command["record_type_id"],
            declaration_digest=command["declaration_digest"],
        )
        if operation == "read_record":
            result.update(found=True, record=remote._record(self.account, document=document))
        elif operation == "apply_record_command":
            self.assertEqual(command["operation"], "replace")
            result.update(
                action_id=command["action_id"],
                request_digest=command["request_digest"],
                result_state="updated",
                replayed=False,
                record=remote._record(
                    self.account, revision=2, changed_sequence=2, document=document
                ),
            )
        else:
            raise AssertionError("Unexpected synthetic remote operation")
        response = io.BytesIO(json.dumps(result).encode())
        response.status = 200
        return response

    def test_read_and_replace_bind_existing_scope_without_changing_provider_payload(self):
        self.authorize()
        inspection = self.inspect()
        self.assertTrue(inspection.ready)
        before = self.state()
        for operation in ("read", "replace"):
            with self.subTest(operation=operation):
                request = self.request(operation)
                result = self.invoke(request, inspection.scope.digest)
                self.assertEqual(result.invocation_state, "succeeded")
                self.assertEqual(self.requests[-1][1]["p_request"], request.payload)
        self.assertEqual(self.state(), before, "External results were mirrored into Core")

    def test_connection_replacement_with_same_mode_revision_and_record_ids_cannot_retarget(self):
        self.authorize()
        original_scope = self.inspect().scope.digest
        revision = self.revision
        replacement = selected.create_connection(
            home=self.home,
            plugin_source_roots=(self.catalog,),
            connection_type_id=selected.CONNECTION_TYPE,
            display_name="Another synthetic dataset",
            settings={"project_url": "https://another-synthetic.invalid"},
            secret_refs={"secret_key": "fixture:crm"},
            command_origin="local.cli",
            storage_provider=self.storage,
        )
        selected.set_global_default_connection(
            home=self.home,
            connection_type_id=selected.CONNECTION_TYPE,
            connection_id=replacement.connection_id,
            command_origin="local.cli",
            storage_provider=self.storage,
        )
        current_scope = self.inspect().scope.digest
        self.assertNotEqual(original_scope, current_scope)
        self.assertEqual(self.state()[0].revision, revision)
        for operation in ("read", "replace"):
            with self.subTest(operation=operation):
                result = self.invoke(self.request(operation), original_scope)
                self.assertEqual(result.invocation_state, "authority_conflict")
                self.assertEqual(self.requests, [])
                self.assertEqual(self.vault.reads, [])
        # The changed dataset requires its own exact canonical grant, even though
        # the settings revision and request record identifiers are unchanged.
        self.assertEqual(
            self.invoke(self.request("read"), current_scope).invocation_state, "authority_denied"
        )
        approved = self.select_external()
        self.assertEqual(approved.status_code, 200, approved.text)
        self.assertEqual(
            self.invoke(self.request("read"), current_scope).invocation_state, "succeeded"
        )
