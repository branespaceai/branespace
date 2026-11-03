from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from branespace.app.services.extensions.domain_records.authority import (
    DomainRecordAuthorityConflict,
    DomainRecordAuthorityUnavailable,
    ResolvedDomainRecordAuthority,
    core_local_record_storage,
    require_expected_domain_record_authority,
    resolve_domain_record_authority,
)
from branespace.app.services.extensions.domain_records.catalog import (
    ActivatedDomainRecordType,
    DomainRecordCatalogUnavailable,
    activated_domain_record_type_value,
    list_activated_domain_record_types,
    resolve_activated_domain_record_type,
)
from branespace.app.services.extensions.domain_records.commands import (
    DomainRecordCommandOutcomeUnknown,
    DomainRecordCommandRejected,
    DomainRecordCommandUnavailable,
    create_domain_record,
    replace_domain_record,
    tombstone_domain_record,
)
from branespace.app.services.extensions.domain_records.dtos import (
    DomainRecordDisplayResult,
    DomainRecordMutationResult,
)
from branespace.app.services.extensions.domain_records.external_authority import (
    ExternalDomainRecordInvocationResult,
    ExternalDomainRecordProjection,
    invoke_external_domain_record,
)
from branespace.app.services.extensions.domain_records.queries import (
    DomainRecordQueryRejected,
    DomainRecordQueryUnavailable,
    list_domain_record_types,
    query_domain_records,
    read_domain_record,
)
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.domain_records.external_authority import (
    DomainRecordExternalAuthorityRequest,
    DomainRecordExternalAuthorityResponse,
)
from branespace.kernel.domain.extensions.domain_records import (
    DomainRecordValidationError,
    validate_domain_record_document,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.substrate.secrets import SecretVault
from branespace.surfaces.http.features.extensions.domain_records.contracts import (
    DomainRecordActionInspectionProjection,
    DomainRecordActionInspectionRecordProjection,
    DomainRecordDisplayProjection,
    DomainRecordEndpointConflict,
    DomainRecordEndpointInvalid,
    DomainRecordEndpointNotFound,
    DomainRecordEndpointOutcomeUnknown,
    DomainRecordEndpointUnavailable,
    DomainRecordMutationProjection,
    DomainRecordPageProjection,
    DomainRecordReadProjection,
    DomainRecordTypeCatalogProjection,
)


class AppDomainRecordEndpoint:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[Path],
        mounted_runtime: MountedPluginRuntime | None = None,
        vault: SecretVault | None = None,
        storage_provider=None,
    ) -> None:
        self._app_home = Path(app_home)
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._record_storage = None
        self._storage_provider = storage_provider
        self._closed = False
        self._mounted_runtime = mounted_runtime
        self._vault = vault if vault is not None else default_secret_vault_registry()

    def _storage(self):
        if self._closed:
            raise DomainRecordAuthorityUnavailable("Private record storage is closed.")
        if self._record_storage is None:
            self._record_storage = core_local_record_storage(
                self._app_home,
                provider=self._storage_provider,
                mounted_runtime=self._mounted_runtime,
                source_roots=self._plugin_source_roots,
            )
        return self._record_storage

    def close(self):
        self._closed = True
        if self._record_storage is not None:
            self._record_storage.close()

    def list_record_types(self) -> DomainRecordTypeCatalogProjection:
        try:
            activated = list_domain_record_types(
                storage=self._storage(),
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
            )
        except (
            DomainRecordCatalogUnavailable,
            DomainRecordValidationError,
            DomainRecordAuthorityUnavailable,
        ) as exc:
            raise DomainRecordEndpointUnavailable(str(exc)) from None
        return DomainRecordTypeCatalogProjection(
            record_types=tuple(activated_domain_record_type_value(item) for item in activated)
        )

    def query(
        self,
        *,
        declaring_plugin_id: str,
        record_type_id: str,
        declaration_digest: str,
        limit: int,
        cursor: str | None,
    ) -> DomainRecordPageProjection:
        activated, authority = self._authority_route(
            declaring_plugin_id=declaring_plugin_id,
            record_type_id=record_type_id,
            declaration_digest=declaration_digest,
        )
        if authority.is_external:
            payload: dict[str, Any] = {
                "schema_version": 1,
                "operation": "query",
                "record_type_id": record_type_id,
                "declaration_digest": declaration_digest,
                "limit": limit,
            }
            if cursor is not None:
                payload["cursor"] = cursor
            result = self._external(
                activated=activated,
                authority=authority,
                request=DomainRecordExternalAuthorityRequest.from_payload(payload),
            )
            response = _required_external_response(result, operation="query")
            return DomainRecordPageProjection(
                declaring_plugin_id=declaring_plugin_id,
                record_type_id=record_type_id,
                declaration_digest=declaration_digest,
                corpus_revision=response.payload["corpus_revision"],
                records=tuple(_external_display_projection(item) for item in result.projections),
                next_cursor=response.payload.get("cursor"),
            )
        if not authority.is_core_local:
            raise DomainRecordEndpointUnavailable(
                "The selected domain-record authority is unavailable."
            )
        try:
            result = query_domain_records(
                storage=self._storage(),
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                declaring_plugin_id=declaring_plugin_id,
                record_type_id=record_type_id,
                declaration_digest=declaration_digest,
                limit=limit,
                cursor=cursor,
            )
        except (DomainRecordQueryRejected, DomainRecordValidationError) as exc:
            raise DomainRecordEndpointInvalid(str(exc)) from None
        except (
            DomainRecordCatalogUnavailable,
            DomainRecordQueryUnavailable,
            DomainRecordAuthorityUnavailable,
        ) as exc:
            raise DomainRecordEndpointUnavailable(str(exc)) from None
        return DomainRecordPageProjection(
            declaring_plugin_id=result.declaring_plugin_id,
            record_type_id=result.record_type_id,
            declaration_digest=result.declaration_digest,
            corpus_revision=result.corpus_revision,
            records=tuple(_display_projection(record) for record in result.records),
            next_cursor=result.next_cursor,
        )

    def read(
        self,
        *,
        declaring_plugin_id: str,
        record_type_id: str,
        declaration_digest: str,
        record_id: str,
        expected_authority: Mapping[str, Any] | None = None,
    ) -> DomainRecordReadProjection:
        activated, authority = self._authority_route(
            declaring_plugin_id=declaring_plugin_id,
            record_type_id=record_type_id,
            declaration_digest=declaration_digest,
            expected_authority=expected_authority,
        )
        if authority.is_external:
            result = self._external(
                activated=activated,
                authority=authority,
                expected_authority_scope_digest=(
                    None if expected_authority is None else expected_authority["scope_digest"]
                ),
                request=DomainRecordExternalAuthorityRequest.from_payload(
                    {
                        "schema_version": 1,
                        "operation": "read",
                        "record_type_id": record_type_id,
                        "declaration_digest": declaration_digest,
                        "record_id": record_id,
                    }
                ),
            )
            response = _required_external_response(result, operation="read")
            if not response.payload["found"]:
                raise DomainRecordEndpointNotFound("Domain record was not found.")
            if len(result.projections) != 1:
                raise DomainRecordEndpointUnavailable(
                    "External domain-record response is unavailable."
                )
            record = result.projections[0]
            return DomainRecordReadProjection(
                declaring_plugin_id=declaring_plugin_id,
                record_type_id=record_type_id,
                declaration_digest=declaration_digest,
                corpus_revision=response.payload["corpus_revision"],
                version_brane_id=record.version_brane_id,
                record=_external_display_projection(record),
                document=record.document,
            )
        if not authority.is_core_local:
            raise DomainRecordEndpointUnavailable(
                "The selected domain-record authority is unavailable."
            )
        try:
            result = read_domain_record(
                storage=self._storage(),
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                declaring_plugin_id=declaring_plugin_id,
                record_type_id=record_type_id,
                declaration_digest=declaration_digest,
                record_id=record_id,
                expected_authority=expected_authority,
            )
        except DomainRecordAuthorityConflict as exc:
            raise DomainRecordEndpointConflict(str(exc)) from None
        except DomainRecordValidationError as exc:
            raise DomainRecordEndpointInvalid(str(exc)) from None
        except (
            DomainRecordCatalogUnavailable,
            DomainRecordQueryUnavailable,
            DomainRecordAuthorityUnavailable,
        ) as exc:
            raise DomainRecordEndpointUnavailable(str(exc)) from None
        if result is None:
            raise DomainRecordEndpointNotFound("Domain record was not found.")
        document = None
        if result.document is not None:
            compatible = to_json_compatible(result.document)
            if not isinstance(compatible, dict):
                raise DomainRecordEndpointUnavailable("Domain record document is unavailable.")
            document = compatible
        return DomainRecordReadProjection(
            declaring_plugin_id=result.record.declaring_plugin_id,
            record_type_id=result.record.record_type_id,
            declaration_digest=result.record.declaration_digest,
            corpus_revision=result.corpus_revision,
            version_brane_id=result.version_brane_id,
            record=_display_projection(result.record),
            document=document,
        )

    def create(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        declaring_plugin_id: str,
        record_type_id: str,
        declaration_digest: str,
        action_id: str,
        document: Mapping[str, Any],
    ) -> DomainRecordMutationProjection:
        routed = self._external_command(
            operation="create",
            authority_scope=authority_scope,
            idempotency_key=idempotency_key,
            declaring_plugin_id=declaring_plugin_id,
            record_type_id=record_type_id,
            declaration_digest=declaration_digest,
            action_id=action_id,
            document=document,
        )
        if routed is not None:
            return routed
        return self._command(
            create_domain_record,
            authority_scope=authority_scope,
            idempotency_key=idempotency_key,
            declaring_plugin_id=declaring_plugin_id,
            record_type_id=record_type_id,
            declaration_digest=declaration_digest,
            action_id=action_id,
            document=document,
        )

    def replace(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        declaring_plugin_id: str,
        record_type_id: str,
        declaration_digest: str,
        action_id: str,
        record_id: str,
        expected_revision: int,
        document: Mapping[str, Any],
        expected_authority: Mapping[str, Any] | None = None,
    ) -> DomainRecordMutationProjection:
        routed = self._external_command(
            operation="replace",
            authority_scope=authority_scope,
            idempotency_key=idempotency_key,
            declaring_plugin_id=declaring_plugin_id,
            record_type_id=record_type_id,
            declaration_digest=declaration_digest,
            action_id=action_id,
            record_id=record_id,
            expected_revision=expected_revision,
            document=document,
            expected_authority=expected_authority,
        )
        if routed is not None:
            return routed
        return self._command(
            replace_domain_record,
            authority_scope=authority_scope,
            idempotency_key=idempotency_key,
            declaring_plugin_id=declaring_plugin_id,
            record_type_id=record_type_id,
            declaration_digest=declaration_digest,
            action_id=action_id,
            record_id=record_id,
            expected_revision=expected_revision,
            document=document,
            expected_authority=expected_authority,
        )

    def tombstone(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        declaring_plugin_id: str,
        record_type_id: str,
        declaration_digest: str,
        action_id: str,
        record_id: str,
        expected_revision: int,
    ) -> DomainRecordMutationProjection:
        routed = self._external_command(
            operation="tombstone",
            authority_scope=authority_scope,
            idempotency_key=idempotency_key,
            declaring_plugin_id=declaring_plugin_id,
            record_type_id=record_type_id,
            declaration_digest=declaration_digest,
            action_id=action_id,
            record_id=record_id,
            expected_revision=expected_revision,
        )
        if routed is not None:
            return routed
        return self._command(
            tombstone_domain_record,
            authority_scope=authority_scope,
            idempotency_key=idempotency_key,
            declaring_plugin_id=declaring_plugin_id,
            record_type_id=record_type_id,
            declaration_digest=declaration_digest,
            action_id=action_id,
            record_id=record_id,
            expected_revision=expected_revision,
        )

    def inspect_action(
        self,
        *,
        declaring_plugin_id: str,
        action_id: str,
        request_digest: str,
        authority_scope_digest: str,
    ) -> DomainRecordActionInspectionProjection:
        try:
            request = DomainRecordExternalAuthorityRequest.from_payload(
                {
                    "schema_version": 1,
                    "operation": "inspect_action",
                    "action_id": action_id,
                    "request_digest": request_digest,
                }
            )
        except ValueError as exc:
            raise DomainRecordEndpointInvalid(str(exc)) from None
        activated, authority = self._declaring_plugin_authority_route(
            declaring_plugin_id=declaring_plugin_id,
        )
        if not authority.is_external:
            raise DomainRecordEndpointUnavailable(
                "External domain-record action inspection is unavailable."
            )
        result = self._external(
            activated=activated,
            authority=authority,
            request=request,
            expected_authority_scope_digest=authority_scope_digest,
        )
        if result.authority_scope_digest != authority_scope_digest:
            raise DomainRecordEndpointUnavailable(
                "External domain-record action inspection is unavailable."
            )
        response = _required_external_response(result, operation="inspect_action")
        if len(result.projections) > 1:
            raise DomainRecordEndpointUnavailable(
                "External domain-record inspection is unavailable."
            )
        record = result.projections[0] if result.projections else None
        payload = response.payload
        return DomainRecordActionInspectionProjection(
            declaring_plugin_id=declaring_plugin_id,
            authority_kind="external_provider",
            action_id=action_id,
            request_digest=request_digest,
            authority_scope_digest=result.authority_scope_digest,
            inspection_state=payload["inspection_state"],
            corpus_revision=payload["corpus_revision"],
            original_operation=payload.get("original_operation"),
            record_type_id=payload.get("record_type_id"),
            declaration_digest=payload.get("declaration_digest"),
            result_state=payload.get("result_state"),
            replayed=payload.get("replayed"),
            record=(
                None
                if record is None
                else DomainRecordActionInspectionRecordProjection(
                    record_id=record.record_id,
                    revision=record.revision,
                    lifecycle_state=record.lifecycle_state,
                )
            ),
        )

    def _authority_route(
        self,
        *,
        declaring_plugin_id: str,
        record_type_id: str,
        declaration_digest: str,
        expected_authority: Mapping[str, Any] | None = None,
    ) -> tuple[ActivatedDomainRecordType, ResolvedDomainRecordAuthority]:
        try:
            with self._storage().snapshot() as session:
                activated = resolve_activated_domain_record_type(
                    storage_session=session,
                    app_home=self._app_home,
                    plugin_source_roots=self._plugin_source_roots,
                    declaring_plugin_id=declaring_plugin_id,
                    record_type_id=record_type_id,
                    declaration_digest=declaration_digest,
                )
                authority = resolve_domain_record_authority(
                    storage_session=session,
                    app_home=self._app_home,
                    activated=activated,
                )
                require_expected_domain_record_authority(authority, expected_authority)
        except DomainRecordAuthorityConflict as exc:
            raise DomainRecordEndpointConflict(str(exc)) from None
        except DomainRecordValidationError as exc:
            raise DomainRecordEndpointInvalid(str(exc)) from None
        except (DomainRecordCatalogUnavailable, DomainRecordAuthorityUnavailable) as exc:
            raise DomainRecordEndpointUnavailable(str(exc)) from None
        return activated, authority

    def _declaring_plugin_authority_route(
        self,
        *,
        declaring_plugin_id: str,
    ) -> tuple[ActivatedDomainRecordType, ResolvedDomainRecordAuthority]:
        try:
            with self._storage().snapshot() as session:
                activated_records = tuple(
                    item
                    for item in list_activated_domain_record_types(
                        storage_session=session,
                        app_home=self._app_home,
                        plugin_source_roots=self._plugin_source_roots,
                    )
                    if item.declaring_plugin_id == declaring_plugin_id
                )
                if not activated_records:
                    raise DomainRecordCatalogUnavailable(
                        "The exact activated domain-record plugin is unavailable."
                    )
                activated = activated_records[0]
                authority = resolve_domain_record_authority(
                    storage_session=session,
                    app_home=self._app_home,
                    activated=activated,
                )
        except DomainRecordValidationError as exc:
            raise DomainRecordEndpointInvalid(str(exc)) from None
        except (DomainRecordCatalogUnavailable, DomainRecordAuthorityUnavailable) as exc:
            raise DomainRecordEndpointUnavailable(str(exc)) from None
        return activated, authority

    def _external_command(
        self,
        *,
        operation: str,
        authority_scope: str,
        idempotency_key: str,
        declaring_plugin_id: str,
        record_type_id: str,
        declaration_digest: str,
        action_id: str,
        record_id: str | None = None,
        expected_revision: int | None = None,
        document: Mapping[str, Any] | None = None,
        expected_authority: Mapping[str, Any] | None = None,
    ) -> DomainRecordMutationProjection | None:
        activated, authority = self._authority_route(
            declaring_plugin_id=declaring_plugin_id,
            record_type_id=record_type_id,
            declaration_digest=declaration_digest,
            expected_authority=expected_authority,
        )
        if authority.is_core_local:
            return None
        if not authority.is_external:
            raise DomainRecordEndpointUnavailable(
                "The selected domain-record authority is unavailable."
            )
        if idempotency_key != action_id:
            raise DomainRecordEndpointInvalid(
                "Domain-record action and idempotency identities do not match."
            )
        payload: dict[str, Any] = {
            "schema_version": 1,
            "operation": operation,
            "record_type_id": record_type_id,
            "declaration_digest": declaration_digest,
            "action_id": action_id,
        }
        if record_id is not None:
            payload["record_id"] = record_id
        if expected_revision is not None:
            payload["expected_revision"] = expected_revision
        if document is not None:
            try:
                frozen = validate_domain_record_document(activated.declaration, document)
                payload["document_json"] = canonical_json_bytes(frozen).decode("utf-8")
            except DomainRecordValidationError as exc:
                raise DomainRecordEndpointInvalid(str(exc)) from None
        payload["request_digest"] = _external_request_digest(
            authority_scope=authority_scope,
            payload=payload,
        )
        try:
            request = DomainRecordExternalAuthorityRequest.from_payload(payload)
        except ValueError as exc:
            raise DomainRecordEndpointInvalid(str(exc)) from None
        try:
            result = self._external(
                activated=activated,
                authority=authority,
                request=request,
                expected_authority_scope_digest=(
                    None if expected_authority is None else expected_authority["scope_digest"]
                ),
            )
        except DomainRecordEndpointOutcomeUnknown as exc:
            raise DomainRecordEndpointOutcomeUnknown(
                "External domain-record mutation outcome is unknown.",
                declaring_plugin_id=declaring_plugin_id,
                action_id=action_id,
                request_digest=payload["request_digest"],
                authority_scope_digest=exc.authority_scope_digest,
            ) from None
        response = _required_external_response(result, operation=operation)
        if len(result.projections) > 1:
            raise DomainRecordEndpointUnavailable("External domain-record response is unavailable.")
        record = result.projections[0] if result.projections else None
        return DomainRecordMutationProjection(
            declaring_plugin_id=declaring_plugin_id,
            record_type_id=record_type_id,
            declaration_digest=declaration_digest,
            action_id=action_id,
            result_state=response.payload["result_state"],
            record_id=(record.record_id if record is not None else record_id),
            revision=(record.revision if record is not None else None),
            lifecycle_state=(record.lifecycle_state if record is not None else None),
            corpus_revision=response.payload["corpus_revision"],
            replayed=response.payload["replayed"],
        )

    def _external(
        self,
        *,
        activated: ActivatedDomainRecordType,
        authority: ResolvedDomainRecordAuthority,
        request: DomainRecordExternalAuthorityRequest,
        expected_authority_scope_digest: str | None = None,
    ) -> ExternalDomainRecordInvocationResult:
        if self._mounted_runtime is None or not authority.is_external:
            raise DomainRecordEndpointUnavailable(
                "External domain-record authority is unavailable."
            )
        if expected_authority_scope_digest is None:
            result = invoke_external_domain_record(
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                mounted_runtime=self._mounted_runtime,
                declaring_plugin_id=activated.declaring_plugin_id,
                authority_mode_id=authority.mode.id,
                request=request,
                vault=self._vault,
            )
        else:
            result = invoke_external_domain_record(
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                mounted_runtime=self._mounted_runtime,
                declaring_plugin_id=activated.declaring_plugin_id,
                authority_mode_id=authority.mode.id,
                request=request,
                vault=self._vault,
                expected_authority_scope_digest=expected_authority_scope_digest,
            )
        if result.invocation_state == "authority_conflict":
            raise DomainRecordEndpointConflict(
                "Domain-record authority changed. Reopen the record."
            )
        if result.invocation_state == "request_invalid":
            raise DomainRecordEndpointInvalid(result.invocation_reason)
        if result.invocation_state == "outcome_unknown":
            raise DomainRecordEndpointOutcomeUnknown(
                result.invocation_reason,
                authority_scope_digest=result.authority_scope_digest,
            )
        if result.invocation_state != "succeeded":
            raise DomainRecordEndpointUnavailable(result.invocation_reason)
        return result

    def _command(self, command, **values: Any) -> DomainRecordMutationProjection:
        try:
            result = command(
                storage=self._storage(),
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                **values,
            )
        except DomainRecordAuthorityConflict as exc:
            raise DomainRecordEndpointConflict(str(exc)) from None
        except (DomainRecordCommandRejected, DomainRecordValidationError) as exc:
            raise DomainRecordEndpointInvalid(str(exc)) from None
        except DomainRecordCommandOutcomeUnknown as exc:
            raise DomainRecordEndpointOutcomeUnknown(str(exc)) from None
        except (
            DomainRecordCommandUnavailable,
            DomainRecordCatalogUnavailable,
            DomainRecordAuthorityUnavailable,
        ) as exc:
            raise DomainRecordEndpointUnavailable(str(exc)) from None
        return _mutation_projection(result)


def _display_projection(result: DomainRecordDisplayResult) -> DomainRecordDisplayProjection:
    return DomainRecordDisplayProjection(
        record_id=result.record_id,
        revision=result.revision,
        lifecycle_state=result.lifecycle_state,
        label=result.label,
        summary=result.summary,
        created_event_sequence=result.created_event_sequence,
        created_at=result.created_at,
        changed_event_sequence=result.changed_event_sequence,
        changed_at=result.changed_at,
    )


def _mutation_projection(result: DomainRecordMutationResult) -> DomainRecordMutationProjection:
    return DomainRecordMutationProjection(
        declaring_plugin_id=result.declaring_plugin_id,
        record_type_id=result.record_type_id,
        declaration_digest=result.declaration_digest,
        action_id=result.action_id,
        result_state=result.result_state,
        record_id=result.record_id,
        revision=result.revision,
        lifecycle_state=result.lifecycle_state,
        corpus_revision=result.corpus_revision,
        replayed=result.replayed,
    )


def _external_display_projection(
    result: ExternalDomainRecordProjection,
) -> DomainRecordDisplayProjection:
    return DomainRecordDisplayProjection(
        record_id=result.record_id,
        revision=result.revision,
        lifecycle_state=result.lifecycle_state,
        label=result.label or "",
        summary=result.summary or "",
        created_event_sequence=result.created_sequence,
        created_at=result.created_at,
        changed_event_sequence=result.changed_sequence,
        changed_at=result.changed_at,
    )


def _required_external_response(
    result: ExternalDomainRecordInvocationResult,
    *,
    operation: str,
) -> DomainRecordExternalAuthorityResponse:
    response = result.response
    if response is None or response.operation != operation:
        raise DomainRecordEndpointUnavailable("External domain-record response is unavailable.")
    return response


def _external_request_digest(
    *,
    authority_scope: str,
    payload: Mapping[str, Any],
) -> str:
    canonical = canonical_json_bytes(
        {
            "protocol": "domain.records.external_authority.request_digest.v1",
            "authority_scope": authority_scope,
            "request": payload,
        }
    )
    return f"sha256:{hashlib.sha256(canonical).hexdigest()}"
