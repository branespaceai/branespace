"""Runtime authority records and cursor validation shared by selected databases."""

from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_DISABLED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.governance.permissions import ScopedPermissionGrantReadError


class RuntimeAuthorityFactsContract:
    def test_runtime_authority_facts_preserve_exact_raw_records_and_regrant(self):
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.data_layer.common.transactions.fact_readers import (
            FactComponents,
            acquire_runtime_authority,
        )
        from branespace.kernel.domain.governance.permissions import PermissionRequest
        from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
        from branespace.kernel.ports.governance.authority_storage import RuntimeAuthorityRequest
        from branespace.kernel.services.permissions.grants import PermissionGrantService
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        self.prepare()
        self.change_grant()
        with self.storage.session() as writer:
            with writer.transaction() as scope:
                initialize_local_identity_in_session(writer, scope=scope)
                writer.settings.upsert(
                    plugin_id="test.settings",
                    plugin_version="1.0.0",
                    manifest_digest="sha256:" + "b" * 64,
                    revision=str(uuid4()),
                    settings={"value": 1},
                )
            PermissionGrantService(
                grants=writer.permissions, events=writer.events, transactions=writer.transactions
            ).grant(
                caller_plugin_id="test.caller",
                capability_name="fixture.ordinary",
                risk_class="high",
                actor_id="test-user",
            )
        request = RuntimeAuthorityRequest(
            self.publication.history,
            (self.publication.cursor,),
            ("test.settings", "test.absent"),
            (ScopedPermissionGrant(**self.selectors),),
            PermissionRequest("test.caller", "fixture.ordinary"),
            True,
        )
        previous = None
        for status in ("active", "revoked", "active"):
            with (
                self.storage.phase_session(readonly=True) as owner,
                owner.admitted_read() as (session, _),
            ):
                meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
                with meter.enabled(), meter.measure("authority"):
                    result = acquire_runtime_authority(session, request, dialect=self.dialect)
                self.assertEqual(result.identity, session.local_identity.read())
                self.assertEqual(
                    result.settings,
                    tuple(
                        (key, session.settings.get(plugin_id=key))
                        for key in request.settings_plugin_ids
                    ),
                )
                self.assertEqual(result.scoped_grants[0].record.status.value, status)
                self.assertEqual(
                    (result.scoped_grants[0].record, result.scoped_grants[0].event_revision),
                    session.scoped_permissions.get_current_with_event_revision(**self.selectors),
                )
                self.assertEqual(
                    result.permissions,
                    session.permissions.list_filtered_grants(
                        caller_plugin_id="test.caller",
                        capability_name="fixture.ordinary",
                        status="active",
                    ),
                )
                self.assertFalse(result.runtime_changes[0].invalidate_all)
                self.assertFalse(result.runtime_changes[0].changed_keys)
                self.assertEqual(result.cursor, session.preparation_changes.read().cursor)
                self.assertTrue(meter.report()["valid"])
                if self.dialect in ("sqlite", "postgresql"):
                    self.assertEqual(
                        meter.report()["windows"]["authority"]["product"]["execute"], 1
                    )
                self.assertIsNot(result.request, request)
                if previous is None:
                    original_read = FactComponents.read

                    def missing_head(components, *args, original_read=original_read, **kwargs):
                        rows = original_read(components, *args, **kwargs)
                        return tuple(
                            dict(row, authority_settings_0_fact_revision=None)
                            if row["record_role"] == "authority_settings_0_row"
                            else row
                            for row in rows
                        )

                    with (
                        patch.object(FactComponents, "read", missing_head),
                        self.assertRaisesRegex(ValueError, "protected revision head"),
                    ):
                        acquire_runtime_authority(session, request, dialect=self.dialect)
                if previous is not None:
                    self.assertGreater(result.scoped_grants[0].event_revision, previous)
                previous = result.scoped_grants[0].event_revision
            if status == "active" and result.scoped_grants[0].record.revoked_at is None:
                self.change_grant(revoke=True)
            else:
                self.change_grant()
        missing = tuple(
            replace(request.scoped_grants[0], capability_name=f"fixture.absent.{i}")
            for i in range(17)
        )
        with (
            self.storage.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
        ):
            chunked = acquire_runtime_authority(
                session,
                replace(request, scoped_grants=missing, include_identity=False),
                dialect=self.dialect,
            )
        self.assertEqual(tuple(item.selector for item in chunked.scoped_grants), missing)
        self.assertTrue(
            all(
                item.record is None and item.event_revision is None
                for item in chunked.scoped_grants
            )
        )
        self.assertIsNone(chunked.identity)

    def test_runtime_authority_facts_check_every_original_cursor_and_missing_projection(self):
        from branespace.data_layer.common.transactions.fact_readers import acquire_runtime_authority
        from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
        from branespace.kernel.ports.governance.authority_storage import RuntimeAuthorityRequest

        self.prepare()
        self.change_grant()
        request = RuntimeAuthorityRequest(
            self.publication.history,
            (self.publication.cursor,),
            ("test.absent",),
            (ScopedPermissionGrant(**self.selectors),),
        )
        with self.storage.session() as writer, writer.transaction():
            if self.dialect in ("sqlite", "postgresql"):
                writer._connection.execute("DELETE FROM scoped_permission_grants").close()
            else:
                from importlib import import_module

                import_module(f"branespace.data_layer.{self.dialect}.database.statements").execute(
                    writer._connection, "DELETE FROM scoped_permission_grants"
                )
        with (
            self.storage.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
            self.assertRaises((ValueError, ScopedPermissionGrantReadError)),
        ):
            acquire_runtime_authority(session, request, dialect=self.dialect)
        with self.storage.session() as writer, writer.transaction():
            writer.events.append(
                event_type=PLUGIN_DISABLED_EVENT_TYPE,
                source=PLUGIN_EVENT_SOURCE,
                actor_id="test-user",
                payload={"plugin_id": "test.unrelated"},
            )
        with (
            self.storage.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
        ):
            cursor = session.preparation_changes.read().cursor
            current = replace(request, runtime_cursors=(cursor,), scoped_grants=())
            self.assertEqual(
                acquire_runtime_authority(session, current, dialect=self.dialect).settings,
                (("test.absent", None),),
            )
            for cursors in (
                (cursor, self.publication.cursor),
                (cursor, replace(cursor, event_id=str(uuid4()))),
            ):
                with self.assertRaises(CoreStorageUnavailable):
                    acquire_runtime_authority(
                        session, replace(current, runtime_cursors=cursors), dialect=self.dialect
                    )
