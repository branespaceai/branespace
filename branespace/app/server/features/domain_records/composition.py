from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from branespace.app.services.domain_records.catalog import (
    DomainRecordCatalogUnavailable,
    activated_domain_record_type_value,
)
from branespace.app.services.domain_records.commands import (
    DomainRecordCommandOutcomeUnknown,
    DomainRecordCommandRejected,
    DomainRecordCommandUnavailable,
    create_domain_record,
    replace_domain_record,
    tombstone_domain_record,
)
from branespace.app.services.domain_records.dtos import (
    DomainRecordDisplayResult,
    DomainRecordMutationResult,
)
from branespace.app.services.domain_records.queries import (
    DomainRecordQueryRejected,
    DomainRecordQueryUnavailable,
    list_domain_record_types,
    query_domain_records,
    read_domain_record,
)
from branespace.kernel.domain.extensions.domain_records import DomainRecordValidationError
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.surfaces.http.features.domain_records.contracts import (
    DomainRecordDisplayProjection,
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
    ) -> None:
        self._app_home = Path(app_home)
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)

    def list_record_types(self) -> DomainRecordTypeCatalogProjection:
        try:
            activated = list_domain_record_types(
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
            )
        except (DomainRecordCatalogUnavailable, DomainRecordValidationError) as exc:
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
        try:
            result = query_domain_records(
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
        except (DomainRecordCatalogUnavailable, DomainRecordQueryUnavailable) as exc:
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
    ) -> DomainRecordReadProjection:
        try:
            result = read_domain_record(
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                declaring_plugin_id=declaring_plugin_id,
                record_type_id=record_type_id,
                declaration_digest=declaration_digest,
                record_id=record_id,
            )
        except DomainRecordValidationError as exc:
            raise DomainRecordEndpointInvalid(str(exc)) from None
        except (DomainRecordCatalogUnavailable, DomainRecordQueryUnavailable) as exc:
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
    ) -> DomainRecordMutationProjection:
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

    def _command(self, command, **values: Any) -> DomainRecordMutationProjection:
        try:
            result = command(
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                **values,
            )
        except (DomainRecordCommandRejected, DomainRecordValidationError) as exc:
            raise DomainRecordEndpointInvalid(str(exc)) from None
        except DomainRecordCommandOutcomeUnknown as exc:
            raise DomainRecordEndpointOutcomeUnknown(str(exc)) from None
        except DomainRecordCommandUnavailable as exc:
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
