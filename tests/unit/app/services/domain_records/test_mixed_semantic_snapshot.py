from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from branespace.app.services.extensions.domain_records.authority import (
    ResolvedDomainRecordAuthority,
)
from branespace.app.services.extensions.domain_records.catalog import ActivatedDomainRecordType
from branespace.app.services.extensions.domain_records.external_authority import (
    ExternalDomainRecordInvocationResult,
    ExternalDomainRecordProjection,
)
from branespace.app.services.extensions.domain_records.semantic_snapshots import (
    read_domain_record_semantic_authority_snapshot,
)
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    mount_plugin_runtime,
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

_REMOTE_PLUGIN = "example.remote_records"
_REMOTE_COORDINATE = "sha256:" + "2" * 64


class MixedDomainRecordSemanticSnapshotTests(unittest.TestCase):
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


def _uuid(number: int) -> str:
    return f"00000000-0000-4000-8000-{number:012d}"


if __name__ == "__main__":
    unittest.main()
