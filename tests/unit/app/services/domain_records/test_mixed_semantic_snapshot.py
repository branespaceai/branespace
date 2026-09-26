from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from branespace.app.services.extensions.domain_records.authority import (
    ResolvedDomainRecordAuthority,
    local_domain_record_authority_coordinate_digest,
)
from branespace.app.services.extensions.domain_records.catalog import ActivatedDomainRecordType
from branespace.app.services.extensions.domain_records.dtos import DomainRecordSemanticRow
from branespace.app.services.extensions.domain_records.external_authority import (
    ExternalDomainRecordInvocationResult,
    ExternalDomainRecordProjection,
)
from branespace.app.services.extensions.domain_records.queries import DomainRecordQueryUnavailable
from branespace.app.services.extensions.domain_records.semantic_authorities import (
    DomainRecordSemanticAuthorityPartition,
    compose_domain_record_semantic_authorities,
)
from branespace.app.services.extensions.domain_records.semantic_snapshots import (
    read_domain_record_semantic_authority_snapshot,
)
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    mount_plugin_runtime,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.domain_records.store import (
    DomainRecordCurrentRow,
    DomainRecordLifecycleState,
    SQLiteDomainRecordProjectionStore,
)
from branespace.kernel.domain.domain_records.external_authority import (
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUEST_SCHEMA_ID,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_RESPONSE_SCHEMA_ID,
    DomainRecordExternalAuthorityResponse,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityDeclaration,
    DomainRecordAuthorityKind,
    DomainRecordAuthorityModeDeclaration,
)
from branespace.kernel.domain.extensions.domain_records import (
    DomainRecordDisplayDeclaration,
    DomainRecordTypeDeclaration,
    domain_record_declaration_digest,
)
from tests.support.plugins.lifecycle import initialized_home

_LOCAL_PLUGIN = "example.local_records"
_REMOTE_PLUGIN = "example.remote_records"
_LOCAL_COORDINATE = "sha256:" + "1" * 64
_REMOTE_COORDINATE = "sha256:" + "2" * 64
_OTHER_COORDINATE = "sha256:" + "3" * 64


class MixedDomainRecordSemanticSnapshotTests(unittest.TestCase):
    def test_empty_local_release_coordinate_changes_the_composite_watermark(self) -> None:
        activated = _activated(_LOCAL_PLUGIN)
        selected = _resolve(activated=activated)
        changed = replace(
            activated,
            manifest_digest="sha256:" + "8" * 64,
        )
        first_coordinate = local_domain_record_authority_coordinate_digest(
            (activated,),
            selected=selected,
        )
        second_coordinate = local_domain_record_authority_coordinate_digest(
            (changed,),
            selected=selected,
        )
        first = compose_domain_record_semantic_authorities(
            (
                DomainRecordSemanticAuthorityPartition(
                    authority_id=f"{_LOCAL_PLUGIN}/local",
                    authority_coordinate_digest=first_coordinate,
                    corpus_revision=1,
                    latest_local_event_sequence=0,
                    rows=(),
                ),
            ),
            limit=257,
        )
        second = compose_domain_record_semantic_authorities(
            (
                DomainRecordSemanticAuthorityPartition(
                    authority_id=f"{_LOCAL_PLUGIN}/local",
                    authority_coordinate_digest=second_coordinate,
                    corpus_revision=1,
                    latest_local_event_sequence=0,
                    rows=(),
                ),
            ),
            limit=257,
        )

        self.assertNotEqual(first.corpus_watermark, second.corpus_watermark)

    def test_local_lane_query_excludes_another_plugins_persisted_rows(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            app_home = initialized_home(Path(temporary))
            connection = connect_existing_database(database_path(app_home))
            try:
                connection.execute("PRAGMA foreign_keys = OFF")
                store = SQLiteDomainRecordProjectionStore(connection)
                store.create(_stored_row(_LOCAL_PLUGIN, number=1, changed=4))
                store.create(_stored_row(_REMOTE_PLUGIN, number=2, changed=9))
                connection.commit()

                rows = store.list_semantic_snapshot_for_plugin(
                    declaring_plugin_id=_LOCAL_PLUGIN,
                    declaration_identities=((f"{_LOCAL_PLUGIN}.item.v1", "sha256:" + "1" * 64),),
                    limit=257,
                )
            finally:
                connection.close()

        self.assertEqual(tuple(row.declaring_plugin_id for row in rows), (_LOCAL_PLUGIN,))

    def test_newer_stale_declaration_cannot_consume_the_local_lane_bound(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            app_home = initialized_home(Path(temporary))
            connection = connect_existing_database(database_path(app_home))
            try:
                connection.execute("PRAGMA foreign_keys = OFF")
                store = SQLiteDomainRecordProjectionStore(connection)
                eligible = _stored_row(_LOCAL_PLUGIN, number=1, changed=4)
                store.create(eligible)
                store.create(_stored_row(_LOCAL_PLUGIN, number=2, changed=9))
                connection.commit()

                rows = store.list_semantic_snapshot_for_plugin(
                    declaring_plugin_id=_LOCAL_PLUGIN,
                    declaration_identities=(
                        (eligible.record_type_id, eligible.declaration_digest),
                    ),
                    limit=1,
                )
            finally:
                connection.close()

        self.assertEqual(tuple(row.record_id for row in rows), (eligible.record_id,))

    def test_reads_each_selected_authority_once_and_never_uses_remote_local_rows(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            runtime = _runtime(home)
            catalog = (_activated(_LOCAL_PLUGIN), _activated(_REMOTE_PLUGIN, remote=True))
            local_calls: list[tuple[str, ...]] = []
            external_calls: list[str] = []

            def read_local(**kwargs):
                plugin_ids = tuple(item.declaring_plugin_id for item in kwargs["records"])
                local_calls.append(plugin_ids)
                return DomainRecordSemanticAuthorityPartition(
                    authority_id=f"{_LOCAL_PLUGIN}/local",
                    authority_coordinate_digest=_LOCAL_COORDINATE,
                    corpus_revision=4,
                    latest_local_event_sequence=41,
                    rows=(_row(catalog[0], record_id=_uuid(1), changed=41),),
                )

            def invoke(**kwargs):
                external_calls.append(kwargs["declaring_plugin_id"])
                self.assertEqual(kwargs["request"].operation, "semantic_snapshot")
                return _external_result(catalog[1])

            snapshot = read_domain_record_semantic_authority_snapshot(
                app_home=home,
                plugin_source_roots=(home,),
                mounted_runtime=runtime,
                vault=SimpleNamespace(),
                catalog_reader=lambda **_: catalog,
                authority_resolver=_resolve,
                local_partition_reader=read_local,
                external_route_inspector=_route,
                external_invoker=invoke,
            )

        self.assertEqual(local_calls, [(_LOCAL_PLUGIN,)])
        self.assertEqual(external_calls, [_REMOTE_PLUGIN])
        self.assertEqual(
            tuple(row.declaring_plugin_id for row in snapshot.rows),
            (_LOCAL_PLUGIN, _REMOTE_PLUGIN),
        )
        self.assertEqual(snapshot.latest_event_sequence, 41)
        self.assertRegex(snapshot.corpus_watermark or "", r"^sha256:[0-9a-f]{64}$")

    def test_one_unavailable_external_authority_rejects_the_combined_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            runtime = _runtime(home)
            catalog = (_activated(_REMOTE_PLUGIN, remote=True),)

            with self.assertRaises(DomainRecordQueryUnavailable):
                read_domain_record_semantic_authority_snapshot(
                    app_home=home,
                    plugin_source_roots=(home,),
                    mounted_runtime=runtime,
                    vault=SimpleNamespace(),
                    catalog_reader=lambda **_: catalog,
                    authority_resolver=_resolve,
                    external_route_inspector=_route,
                    external_invoker=lambda **_: ExternalDomainRecordInvocationResult(
                        invocation_state="unavailable",
                        invocation_reason="unavailable",
                    ),
                )

    def test_plugin_local_authority_rejects_without_reading_core_or_external_data(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            activated = replace(
                _activated(_LOCAL_PLUGIN),
                authority=_plugin_local_authority(),
                authority_digest="sha256:" + "9" * 64,
            )
            local_reader = MagicMock()
            route_inspector = MagicMock()
            external_invoker = MagicMock()

            with self.assertRaisesRegex(
                DomainRecordQueryUnavailable,
                "semantic snapshot is unavailable",
            ):
                read_domain_record_semantic_authority_snapshot(
                    app_home=home,
                    plugin_source_roots=(home,),
                    mounted_runtime=None,
                    vault=None,
                    catalog_reader=lambda **_: (activated,),
                    authority_resolver=lambda **_: ResolvedDomainRecordAuthority(
                        mode=activated.authority.modes[0],
                        settings_revision=None,
                    ),
                    local_partition_reader=local_reader,
                    external_route_inspector=route_inspector,
                    external_invoker=external_invoker,
                )

        local_reader.assert_not_called()
        route_inspector.assert_not_called()
        external_invoker.assert_not_called()

    def test_dispatch_scope_drift_rejects_external_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            runtime = _runtime(home)
            activated = _activated(_REMOTE_PLUGIN, remote=True)
            result = _external_result(activated)
            result = ExternalDomainRecordInvocationResult(
                invocation_state=result.invocation_state,
                invocation_reason=result.invocation_reason,
                response=result.response,
                authority_scope_digest=_OTHER_COORDINATE,
                projections=result.projections,
            )

            with self.assertRaises(DomainRecordQueryUnavailable):
                read_domain_record_semantic_authority_snapshot(
                    app_home=home,
                    plugin_source_roots=(home,),
                    mounted_runtime=runtime,
                    vault=SimpleNamespace(),
                    catalog_reader=lambda **_: (activated,),
                    authority_resolver=_resolve,
                    external_route_inspector=_route,
                    external_invoker=lambda **_: result,
                )

    def test_external_truncation_is_preserved_after_composition(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            runtime = _runtime(home)
            activated = _activated(_REMOTE_PLUGIN, remote=True)

            snapshot = read_domain_record_semantic_authority_snapshot(
                app_home=home,
                plugin_source_roots=(home,),
                mounted_runtime=runtime,
                vault=SimpleNamespace(),
                catalog_reader=lambda **_: (activated,),
                authority_resolver=_resolve,
                external_route_inspector=_route,
                external_invoker=lambda **_: _external_result(
                    activated,
                    truncated=True,
                ),
            )

        self.assertTrue(snapshot.truncated)


def _runtime(home: Path):
    return mount_plugin_runtime(
        home=home,
        loading_result=PluginRuntimeLoadingResult.empty(),
        source_roots=(home,),
    )


def _resolve(*, activated: ActivatedDomainRecordType, **_):
    if activated.declaring_plugin_id == _REMOTE_PLUGIN:
        return ResolvedDomainRecordAuthority(
            mode=activated.authority.mode("remote"),
            settings_revision="settings-revision-1",
        )
    return ResolvedDomainRecordAuthority(
        mode=DomainRecordAuthorityModeDeclaration(
            id="local",
            kind=DomainRecordAuthorityKind.CORE_LOCAL,
        ),
        settings_revision=None,
    )


def _route(**_):
    return SimpleNamespace(
        ready=True,
        scope=SimpleNamespace(digest=_REMOTE_COORDINATE),
    )


def _external_result(
    activated: ActivatedDomainRecordType,
    *,
    truncated: bool = False,
) -> ExternalDomainRecordInvocationResult:
    document_json = '{"label":"Remote record","summary":"Remote summary"}'
    raw = {
        "record_type_id": activated.declaration.record_type_id,
        "declaration_digest": activated.declaration_digest,
        "record_id": _uuid(2),
        "revision": 3,
        "version_brane_id": _uuid(3),
        "content_digest": "sha256:" + "4" * 64,
        "lifecycle_state": "active",
        "created_sequence": 7,
        "created_at": "2026-08-31T10:00:00Z",
        "changed_sequence": 900,
        "changed_at": "2026-08-31T11:00:00Z",
        "document_json": document_json,
    }
    response = DomainRecordExternalAuthorityResponse.from_payload(
        {
            "schema_version": 1,
            "operation": "semantic_snapshot",
            "corpus_revision": 6,
            "provider_trace": {
                "provider_id": "example.remote_provider",
                "provider_plugin_id": _REMOTE_PLUGIN,
                "request_schema": DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUEST_SCHEMA_ID,
                "response_schema": DOMAIN_RECORD_EXTERNAL_AUTHORITY_RESPONSE_SCHEMA_ID,
            },
            "records": [raw],
            "truncated": truncated,
        }
    )
    projection = ExternalDomainRecordProjection(
        record_type_id=raw["record_type_id"],
        declaration_digest=raw["declaration_digest"],
        record_id=raw["record_id"],
        lifecycle_state="active",
        revision=3,
        version_brane_id=raw["version_brane_id"],
        content_digest=raw["content_digest"],
        created_sequence=7,
        created_at=raw["created_at"],
        changed_sequence=900,
        changed_at=raw["changed_at"],
        document={"label": "Remote record", "summary": "Remote summary"},
        label="Remote record",
        summary="Remote summary",
        semantic_text="Remote record Remote summary",
    )
    return ExternalDomainRecordInvocationResult(
        invocation_state="succeeded",
        invocation_reason="succeeded",
        response=response,
        authority_scope_digest=_REMOTE_COORDINATE,
        projections=(projection,),
    )


def _activated(plugin_id: str, *, remote: bool = False) -> ActivatedDomainRecordType:
    declaration = DomainRecordTypeDeclaration(
        record_type_id=f"{plugin_id}.item.v1",
        stable_brane_type=f"{plugin_id}.item",
        version_brane_type=f"{plugin_id}.item_version",
        has_version_relation_type=f"{plugin_id}.item_has_version",
        version_content_relation_type=f"{plugin_id}.item_has_content",
        created_event_type=f"{plugin_id}.item_created",
        replaced_event_type=f"{plugin_id}.item_replaced",
        tombstoned_event_type=f"{plugin_id}.item_tombstoned",
        record_schema_id=f"{plugin_id}.item.schema.v1",
        record_schema={
            "type": "object",
            "properties": {
                "label": {"type": "string", "minLength": 1, "maxLength": 160},
                "summary": {"type": "string", "maxLength": 512},
            },
            "required": ["label", "summary"],
            "additionalProperties": False,
        },
        display=DomainRecordDisplayDeclaration(
            label_field="/label",
            summary_fields=("/summary",),
        ),
        semantic_fields=("/label", "/summary"),
    )
    authority = _authority() if remote else None
    return ActivatedDomainRecordType(
        declaring_plugin_id=plugin_id,
        declaration_digest=domain_record_declaration_digest(plugin_id, declaration),
        declaration=declaration,
        presentations=(),
        plugin_version="1.0.0",
        manifest_digest="sha256:" + "5" * 64,
        runtime_artifact_revision="sha256:" + "6" * 64,
        authority=authority,
        authority_digest=("sha256:" + "7" * 64) if remote else None,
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
                provider_id="example.remote_provider",
                connection_type_id="example.remote_database",
            ),
        ),
    )


def _plugin_local_authority() -> DomainRecordAuthorityDeclaration:
    return DomainRecordAuthorityDeclaration(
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


def _row(
    activated: ActivatedDomainRecordType,
    *,
    record_id: str,
    changed: int,
) -> DomainRecordSemanticRow:
    return DomainRecordSemanticRow(
        declaring_plugin_id=activated.declaring_plugin_id,
        record_type_id=activated.declaration.record_type_id,
        declaration_digest=activated.declaration_digest,
        record_id=record_id,
        revision=1,
        current_version_brane_id=_uuid(10),
        content_object_id="a" * 64,
        label="Local record",
        summary="Local summary",
        semantic_text="Local record Local summary",
        created_event_sequence=changed,
        changed_event_sequence=changed,
        changed_at="2026-08-31T09:00:00Z",
    )


def _uuid(number: int) -> str:
    return f"00000000-0000-4000-8000-{number:012d}"


def _stored_row(
    plugin_id: str,
    *,
    number: int,
    changed: int,
) -> DomainRecordCurrentRow:
    return DomainRecordCurrentRow(
        declaring_plugin_id=plugin_id,
        record_type_id=f"{plugin_id}.item.v1",
        record_id=_uuid(number),
        declaration_digest="sha256:" + str(number) * 64,
        stable_brane_type=f"{plugin_id}.item",
        version_brane_type=f"{plugin_id}.item_version",
        revision=1,
        current_version_brane_id=_uuid(number + 10),
        content_object_id=str(number) * 64,
        lifecycle_state=DomainRecordLifecycleState.ACTIVE,
        label=plugin_id,
        summary="summary",
        semantic_text=f"{plugin_id} summary",
        created_event_id=_uuid(number + 20),
        created_event_sequence=changed,
        created_event_at="2026-08-31T09:00:00Z",
        changed_event_id=_uuid(number + 20),
        changed_event_sequence=changed,
        changed_event_at="2026-08-31T09:00:00Z",
    )


if __name__ == "__main__":
    unittest.main()
