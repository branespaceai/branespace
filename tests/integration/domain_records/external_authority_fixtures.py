"""Exact external-authority bindings, provider callbacks and recording vault fixture."""

from __future__ import annotations

import hashlib
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from typing import Any
from unittest.mock import patch

import branespace.app.services.extensions.domain_records.external_authority as external
import branespace.app.services.governance.connections.lifecycle.contract_resolution as resolution
import branespace.app.services.governance.connections.lifecycle.queries as connection_queries
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.extensions.domain_records import (
    external_authority_admission as admission,
)
from branespace.app.services.extensions.domain_records.authority import (
    CoreLocalRecordStorage,
    ResolvedDomainRecordAuthority,
)
from branespace.app.services.extensions.domain_records.catalog import ActivatedDomainRecordType
from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    PluginRuntimeLoadingResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
    mount_plugin_runtime,
)
from branespace.app.services.extensions.runtime.facets.domain_record_facets import (
    DomainRecordExternalAuthorityDescriptor,
)
from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.domain_records.external_authority import (
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_DIGEST,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_ID,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUEST_SCHEMA_ID,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_RESPONSE_SCHEMA_ID,
    DomainRecordExternalAuthorityRequest,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_DATA_EGRESS_CLASS,
    DomainRecordAuthorityDeclaration,
    DomainRecordAuthorityKind,
    DomainRecordAuthorityModeDeclaration,
    domain_record_authority_declaration_digest,
)
from branespace.kernel.domain.extensions.domain_records import (
    DomainRecordDisplayDeclaration,
    DomainRecordTypeDeclaration,
    domain_record_declaration_digest,
)
from branespace.kernel.domain.substrate.connections import ConnectionOrigin
from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)
from branespace.kernel.services.connections.service import ConnectionLifecycleService
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.support.substrate.home import initialized_home

PLUGIN_ID = "fixture.external_records"
PROVIDER_ID = "fixture.external_records.provider"
CONNECTION_TYPE_ID = "fixture.external_records.database"
MODE_ID = "remote"
PLUGIN_VERSION = "1.0.0"
MANIFEST_DIGEST = "sha256:" + "1" * 64
RUNTIME_REVISION = "sha256:" + "2" * 64
CONNECTION_TYPE_DIGEST = "sha256:" + "3" * 64
SETTINGS_REVISION = "settings-revision-7"
REQUEST_DIGEST = "sha256:" + "4" * 64
CONTENT_DIGEST = (
    "sha256:"
    + hashlib.sha256(
        canonical_json_bytes(
            {
                "record_schema_id": "fixture.alpha.schema.v1",
                "value": {"title": "Alpha title"},
            }
        )
    ).hexdigest()
)
ACTION_ID = "00000000-0000-4000-8000-000000000001"
RECORD_ID = "00000000-0000-4000-8000-000000000002"
VERSION_ID = "00000000-0000-4000-8000-000000000003"
SECOND_RECORD_ID = "00000000-0000-4000-8000-000000000004"
SECOND_VERSION_ID = "00000000-0000-4000-8000-000000000005"
SECRET_REF = "fixture:remote_api_key"
SECRET_VALUE = "fixture-remote-secret-value"


class _RecordingVault:
    def __init__(self) -> None:
        self.has_calls: list[SecretRef] = []
        self.read_calls: list[SecretRef] = []

    def has_secret(self, secret_ref: SecretRef) -> bool:
        self.has_calls.append(secret_ref)
        return str(secret_ref) == SECRET_REF

    def read_secret(self, secret_ref: SecretRef) -> SecretValue:
        self.read_calls.append(secret_ref)
        if str(secret_ref) != SECRET_REF:
            raise RuntimeError("missing")
        return SecretValue(SECRET_VALUE)

    def store_secret(self, *_args: object) -> None:
        raise AssertionError("provider context cannot write secrets")

    def update_secret(self, *_args: object) -> None:
        raise AssertionError("provider context cannot write secrets")

    def delete_secret(self, *_args: object) -> None:
        raise AssertionError("provider context cannot write secrets")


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
                id=MODE_ID,
                kind=DomainRecordAuthorityKind.EXTERNAL_PROVIDER,
                provider_id=PROVIDER_ID,
                connection_type_id=CONNECTION_TYPE_ID,
            ),
        ),
    )


def _declaration(name: str) -> DomainRecordTypeDeclaration:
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
            "properties": {"title": {"type": "string", "minLength": 1, "maxLength": 100}},
            "required": ["title"],
            "additionalProperties": False,
        },
        display=DomainRecordDisplayDeclaration(
            label_field="/title",
            summary_fields=(),
        ),
        semantic_fields=("/title",),
    )


def _request(
    operation: str,
    *,
    cursor: str | None = None,
    document: dict[str, Any] | None = None,
    record_type_id: str | None = None,
    declaration_digest: str | None = None,
) -> DomainRecordExternalAuthorityRequest:
    declaration = _declaration("alpha")
    record_type_id = record_type_id or declaration.record_type_id
    declaration_digest = declaration_digest or domain_record_declaration_digest(
        PLUGIN_ID,
        declaration,
    )
    payload: dict[str, Any] = {"schema_version": 1, "operation": operation}
    if operation in {"query", "read", "create", "replace", "tombstone"}:
        payload.update(
            record_type_id=record_type_id,
            declaration_digest=declaration_digest,
        )
    if operation == "query":
        payload["limit"] = 10
        if cursor is not None:
            payload["cursor"] = cursor
    elif operation == "read":
        payload["record_id"] = RECORD_ID
    elif operation == "semantic_snapshot":
        payload["limit"] = 10
    elif operation == "create":
        payload.update(
            action_id=ACTION_ID,
            request_digest=REQUEST_DIGEST,
            document_json=_canonical(document or {"title": "Alpha title"}),
        )
    elif operation == "replace":
        payload.update(
            action_id=ACTION_ID,
            request_digest=REQUEST_DIGEST,
            record_id=RECORD_ID,
            expected_revision=1,
            document_json=_canonical(document or {"title": "Alpha title"}),
        )
    elif operation == "tombstone":
        payload.update(
            action_id=ACTION_ID,
            request_digest=REQUEST_DIGEST,
            record_id=RECORD_ID,
            expected_revision=1,
        )
    else:
        payload.update(action_id=ACTION_ID, request_digest=REQUEST_DIGEST)
    return DomainRecordExternalAuthorityRequest.from_payload(payload)


def _response_common(operation: str) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "operation": operation,
        "corpus_revision": 7,
        "provider_trace": {
            "provider_id": PROVIDER_ID,
            "provider_plugin_id": PLUGIN_ID,
            "request_schema": DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUEST_SCHEMA_ID,
            "response_schema": DOMAIN_RECORD_EXTERNAL_AUTHORITY_RESPONSE_SCHEMA_ID,
        },
    }


def _record(
    activated: ActivatedDomainRecordType,
    *,
    tombstoned: bool = False,
    record_id: str = RECORD_ID,
    revision: int = 1,
    version_brane_id: str = VERSION_ID,
    changed_sequence: int = 1,
    document: dict[str, Any] | None = None,
) -> dict[str, Any]:
    document = document or {"title": "Alpha title"}
    result: dict[str, Any] = {
        "record_type_id": activated.declaration.record_type_id,
        "declaration_digest": activated.declaration_digest,
        "record_id": record_id,
        "revision": revision,
        "version_brane_id": version_brane_id,
        "content_digest": _content_digest(activated.declaration, document),
        "lifecycle_state": "tombstoned" if tombstoned else "active",
        "created_sequence": 1,
        "created_at": "2026-08-31T00:00:00Z",
        "changed_sequence": changed_sequence,
        "changed_at": ("2026-08-31T00:00:00Z" if changed_sequence == 1 else "2026-08-31T00:00:01Z"),
    }
    if not tombstoned:
        result["document_json"] = _canonical(document)
    return result


def _canonical(value: dict[str, Any]) -> str:
    return canonical_json_bytes(value).decode("utf-8")


def _content_digest(
    declaration: DomainRecordTypeDeclaration,
    document: dict[str, Any],
) -> str:
    return (
        "sha256:"
        + hashlib.sha256(
            canonical_json_bytes(
                {
                    "record_schema_id": declaration.record_schema_id,
                    "value": document,
                }
            )
        ).hexdigest()
    )


class _ExternalAuthorityInvocationFixture(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        root = Path(self._temporary.name)
        self.app_home = initialized_home(root)
        self.source_root = root / "plugins"
        self.source_root.mkdir()
        self.selected_storage = self.enterContext(select_core_storage(self.app_home))
        self.storage_provider = self.selected_storage.conversation_storage()
        with self.storage_provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        self.record_storage = self.enterContext(
            CoreLocalRecordStorage(self.app_home, provider=self.storage_provider)
        )
        self.declarations = (_declaration("alpha"), _declaration("beta"))
        self.authority = _authority()
        authority_digest = domain_record_authority_declaration_digest(
            PLUGIN_ID,
            self.authority,
            self.declarations,
        )
        self.activated = tuple(
            ActivatedDomainRecordType(
                declaring_plugin_id=PLUGIN_ID,
                declaration_digest=domain_record_declaration_digest(PLUGIN_ID, declaration),
                declaration=declaration,
                presentations=(),
                plugin_version=PLUGIN_VERSION,
                manifest_digest=MANIFEST_DIGEST,
                runtime_artifact_revision=RUNTIME_REVISION,
                authority=self.authority,
                authority_digest=authority_digest,
            )
            for declaration in self.declarations
        )
        self.connection_type = resolution.ResolvedConnectionType(
            plugin_id=PLUGIN_ID,
            connection_type_id=CONNECTION_TYPE_ID,
            digest=CONNECTION_TYPE_DIGEST,
            settings_schema={
                "type": "object",
                "properties": {"endpoint": {"type": "string"}},
                "required": ["endpoint"],
                "additionalProperties": False,
            },
            required_secret_names=frozenset({"api_key"}),
            allowed_secret_names=frozenset({"api_key"}),
        )
        self.connection = self._create_default_connection("conn_" + "1" * 32)
        self.vault = _RecordingVault()
        self.handler_calls: list[DomainRecordExternalAuthorityRequest] = []
        self.retained_context: Any | None = None
        self.behavior = self._valid_response
        self.runtime = self._mounted_runtime()

        self._patches = ExitStack()
        self.addCleanup(self._patches.close)
        # This protocol fixture supplies a synthetic provider catalog, but its
        # captured storage and all connection/grant authority are real. Published
        # runtime composition is exercised by test_selected_external_authority.
        self._patches.enter_context(
            patch.object(external, "_external_record_storage", return_value=self.record_storage)
        )
        self._patches.enter_context(
            patch.object(
                admission,
                "list_activated_domain_record_types",
                return_value=self.activated,
            )
        )
        self._patches.enter_context(
            patch.object(
                admission,
                "resolve_activated_connection_type_in_session",
                return_value=self.connection_type,
            )
        )
        self._patches.enter_context(
            patch.object(
                connection_queries,
                "resolve_activated_connection_type_in_session",
                return_value=self.connection_type,
            )
        )
        self._patches.enter_context(
            patch.object(
                admission,
                "resolve_domain_record_authority",
                return_value=ResolvedDomainRecordAuthority(
                    mode=self.authority.mode(MODE_ID),  # type: ignore[arg-type]
                    settings_revision=SETTINGS_REVISION,
                ),
            )
        )
        inspection = self._inspect(settings_revision=SETTINGS_REVISION)
        self.assertTrue(inspection.ready)
        self.assertIsNotNone(inspection.scope)
        self.scope = inspection.scope
        self._set_grant(active=True)

    def _create_default_connection(self, connection_id):
        with self.record_storage.open() as session, self.record_storage.transaction(session):
            service = ConnectionLifecycleService(
                connections=session.connections,
                events=session.events,
                transactions=session.transactions,
            )
            origin = ConnectionOrigin("cli", "trusted_local_command")
            record = service.create_in_current_transaction(
                connection_id=connection_id,
                display_name="Fixture remote records",
                connection_type_id=CONNECTION_TYPE_ID,
                declaring_plugin_id=PLUGIN_ID,
                connection_type_digest=CONNECTION_TYPE_DIGEST,
                settings={"endpoint": "https://records.invalid"},
                secret_refs={"api_key": SECRET_REF},
                origin=origin,
                actor_id=None,
            )
            service.set_global_default_in_current_transaction(
                connection_type_id=CONNECTION_TYPE_ID,
                connection_id=connection_id,
                origin=origin,
                actor_id=None,
            )
        return connection_queries.connection_record_result(record)

    def _set_grant(self, *, active):
        with self.record_storage.open() as session, self.record_storage.transaction(session) as tx:
            service = ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            )
            arguments = dict(
                scope=tx,
                caller_plugin_id=PLUGIN_ID,
                capability_name=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
                risk_class=DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS,
                authority_scope_schema_id=self.scope.schema_id,
                authority_scope_digest=self.scope.digest,
                actor_id=None,
            )
            if active:
                return service.grant_in_current_transaction(
                    **arguments, authority_scope=self.scope.payload
                )
            return service.revoke_in_current_transaction(**arguments)

    def _mounted_runtime(self):
        provider = ActiveCapabilityProviderDescriptor(
            provider_id=PROVIDER_ID,
            provider_plugin_id=PLUGIN_ID,
            capability_name=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
            risk_class=DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS,
        )
        registry = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=(ActivePluginDescriptor(plugin_id=PLUGIN_ID),),
            providers=(provider,),
        )
        registry.seal()
        sidecar = ProviderContractSidecarResult(
            provider_id=PROVIDER_ID,
            provider_plugin_id=PLUGIN_ID,
            capability_name=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
            activated_manifest_digest=MANIFEST_DIGEST,
            runtime_artifact_revision=RUNTIME_REVISION,
            steward_plugin_id=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID,
            contract_id=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_ID,
            contract_digest=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_DIGEST,
        )
        descriptor = DomainRecordExternalAuthorityDescriptor(
            mode_id=MODE_ID,
            provider_id=PROVIDER_ID,
            provider_plugin_id=PLUGIN_ID,
            data_egress_class=DOMAIN_RECORD_EXTERNAL_AUTHORITY_DATA_EGRESS_CLASS,
            connection_type_id=CONNECTION_TYPE_ID,
        )

        def handler(request: DomainRecordExternalAuthorityRequest, context: Any) -> Any:
            self.handler_calls.append(request)
            return self.behavior(request, context)

        load = PluginRuntimeLoadResult(
            plugin_id=PLUGIN_ID,
            state=PluginRuntimeLoadState.LOADED,
            detail="runtime loaded",
            provider_ids=(PROVIDER_ID,),
            provider_handler_ids=(PROVIDER_ID,),
            provider_contract_sidecars=(sidecar,),
            _domain_record_external_authorities=(descriptor,),
        )
        loading = PluginRuntimeLoadingResult(
            plugin_results=(load,),
            active_capabilities=registry,
            activated_manifest_digests=(
                ActivatedPluginManifestDigest(
                    plugin_id=PLUGIN_ID,
                    manifest_digest=MANIFEST_DIGEST,
                    runtime_artifact_revision=RUNTIME_REVISION,
                ),
            ),
            provider_handlers=(
                ProviderHandlerReference(
                    provider_id=PROVIDER_ID,
                    provider_plugin_id=PLUGIN_ID,
                    capability_name=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
                    handler=handler,
                ),
            ),
            provider_contract_sidecars=(sidecar,),
            domain_record_external_authorities=(descriptor,),
        )
        return mount_plugin_runtime(
            home=self.app_home,
            loading_result=loading,
            source_roots=(self.source_root,),
        )

    def _inspect(
        self,
        *,
        settings_revision: str | None = None,
        mounted_runtime: Any | None = None,
    ):
        return external.inspect_external_domain_record_route(
            app_home=self.app_home,
            plugin_source_roots=(self.source_root,),
            mounted_runtime=mounted_runtime or self.runtime,
            declaring_plugin_id=PLUGIN_ID,
            authority_mode_id=MODE_ID,
            settings_revision=settings_revision,
            vault=self.vault,
        )

    def _invoke(
        self,
        request: DomainRecordExternalAuthorityRequest,
        *,
        expected_authority_scope_digest: Any = None,
    ):
        return external.invoke_external_domain_record(
            app_home=self.app_home,
            plugin_source_roots=(self.source_root,),
            mounted_runtime=self.runtime,
            declaring_plugin_id=PLUGIN_ID,
            authority_mode_id=MODE_ID,
            request=request,
            vault=self.vault,
            expected_authority_scope_digest=expected_authority_scope_digest,
        )

    def _valid_response(
        self,
        request: DomainRecordExternalAuthorityRequest,
        _context: Any,
    ) -> dict[str, Any]:
        payload = _response_common(request.operation)
        declaration = self.activated[0]
        record = _record(declaration)
        if request.operation == "query":
            payload.update(
                record_type_id=request.payload["record_type_id"],
                declaration_digest=request.payload["declaration_digest"],
                records=[record],
                truncated=getattr(self, "query_truncated", False),
            )
            payload["corpus_revision"] = getattr(self, "query_corpus_revision", 7)
            if payload["truncated"]:
                payload["cursor"] = getattr(
                    self,
                    "query_provider_cursor",
                    "provider-cursor",
                )
        elif request.operation == "read":
            payload.update(
                record_type_id=request.payload["record_type_id"],
                declaration_digest=request.payload["declaration_digest"],
                found=True,
                record=record,
            )
        elif request.operation == "semantic_snapshot":
            payload.update(records=[record], truncated=False)
        elif request.operation in {"create", "replace", "tombstone"}:
            state = {
                "create": "created",
                "replace": "updated",
                "tombstone": "tombstoned",
            }[request.operation]
            if request.operation == "replace":
                record = _record(
                    declaration,
                    revision=request.payload["expected_revision"] + 1,
                    changed_sequence=2,
                )
            elif request.operation == "tombstone":
                record = _record(
                    declaration,
                    tombstoned=True,
                    revision=request.payload["expected_revision"],
                    changed_sequence=2,
                )
            payload.update(
                record_type_id=request.payload["record_type_id"],
                declaration_digest=request.payload["declaration_digest"],
                action_id=request.payload["action_id"],
                request_digest=request.payload["request_digest"],
                result_state=state,
                replayed=False,
                record=record,
            )
        else:
            payload.update(
                action_id=request.payload["action_id"],
                request_digest=request.payload["request_digest"],
                inspection_state="completed",
                original_operation="create",
                record_type_id=declaration.declaration.record_type_id,
                declaration_digest=declaration.declaration_digest,
                result_state="created",
                replayed=False,
                record=record,
            )
        return payload

    def _schema_invalid_response(
        self,
        request: DomainRecordExternalAuthorityRequest,
        context: Any,
    ) -> dict[str, Any]:
        payload = self._valid_response(request, context)
        payload["record"]["document_json"] = _canonical({"title": "Alpha title", "extra": True})
        return payload
