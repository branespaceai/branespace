from __future__ import annotations

import tempfile
import unittest
import uuid
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.server.features.extensions.domain_records.composition import (
    AppDomainRecordEndpoint,
)
from branespace.app.services.extensions.domain_records import authority
from branespace.app.services.extensions.domain_records import (
    external_authority_admission as admission,
)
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
from tests.integration.domain_records.external_authority_fixtures import (
    SETTINGS_REVISION,
    _ExternalAuthorityInvocationFixture,
    _request,
)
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
        return (
            home,
            roots,
            AppDomainRecordEndpoint(
                app_home=home,
                plugin_source_roots=roots,
            ),
            reference | {"record_id": created.record_id},
            expected,
        )


class ExternalDomainRecordAuthorityFenceTests(_ExternalAuthorityInvocationFixture):
    def test_read_and_replace_bind_existing_scope_without_changing_provider_payload(self) -> None:
        for operation in ("read", "replace"):
            with self.subTest(operation=operation):
                request = _request(operation)
                result = self._invoke(request, expected_authority_scope_digest=self.scope.digest)
                self.assertEqual(result.invocation_state, "succeeded")
                self.assertEqual(self.handler_calls[-1].payload, request.payload)

    def test_connection_replacement_with_same_mode_revision_and_record_ids_cannot_retarget(
        self,
    ) -> None:
        original_scope = self.scope.digest
        replacement_connection = replace(
            self.connection,
            connection_id="conn_" + "9" * 32,
            settings={"endpoint": "https://another-dataset.invalid"},
        )
        replacement_default = replace(
            self.default_connection,
            default_connection_id=replacement_connection.connection_id,
            connection=replacement_connection,
        )
        with patch.object(
            admission,
            "resolve_global_default_connection_in_session",
            return_value=replacement_default,
        ):
            self.scope = self._inspect(settings_revision=SETTINGS_REVISION).scope
            self.assertNotEqual(original_scope, self.scope.digest)
            for operation in ("read", "replace"):
                with self.subTest(operation=operation):
                    result = self._invoke(
                        _request(operation),
                        expected_authority_scope_digest=original_scope,
                    )
                    self.assertEqual(result.invocation_state, "authority_conflict")
                    self.assertEqual(self.handler_calls, [])
                    self.assertEqual(self.vault.read_calls, [])
            current = self._invoke(
                _request("read"), expected_authority_scope_digest=self.scope.digest
            )
            self.assertEqual(current.invocation_state, "succeeded")
            self.assertEqual(len(self.handler_calls), 1)
