from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.services.extensions.management.lifecycle.queries import (
    configuration_facts_for_home,
    configuration_facts_for_session,
)
from branespace.kernel.domain.domain_records.references import reference_identity
from branespace.kernel.domain.domain_records.storage import RecordSchemaRequest
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityDeclaration,
    domain_record_authority_declaration_digest,
)
from branespace.kernel.domain.extensions.domain_records import (
    MAX_ACTIVATED_DOMAIN_RECORD_TYPES,
    MAX_DOMAIN_RECORD_TYPE_CATALOG_BYTES,
    DomainRecordPresentationDeclaration,
    DomainRecordTypeDeclaration,
    domain_record_declaration_digest,
    domain_record_declaration_manifest_value,
    domain_record_presentation_manifest_value,
)
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    currently_activated_plugin_manifests,
)


class DomainRecordCatalogUnavailable(RuntimeError):
    """Raised when the exact activated declaration set cannot be proven."""


@dataclass(frozen=True, slots=True)
class ActivatedDomainRecordType:
    declaring_plugin_id: str
    declaration_digest: str
    declaration: DomainRecordTypeDeclaration
    presentations: tuple[DomainRecordPresentationDeclaration, ...]
    plugin_version: str | None = None
    manifest_digest: str | None = None
    runtime_artifact_revision: str | None = None
    authority: DomainRecordAuthorityDeclaration | None = None
    authority_digest: str | None = None
    schema_request: RecordSchemaRequest | None = None


def list_activated_domain_record_types(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    storage_session=None,
    publication=None,
) -> tuple[ActivatedDomainRecordType, ...]:
    source_roots = tuple(Path(root) for root in plugin_source_roots)
    if publication is None:
        discovery = discover_source_plugins(source_roots)
        candidates = discover_activation_manifest_candidates(discovery)
    else:
        if (
            publication.home != app_home
            or storage_session is None
            or publication.history != storage_session.admitted_history
        ):
            raise DomainRecordCatalogUnavailable("Domain-record publication owner changed.")
        candidates = publication.materialize_activation_candidates()
    return _list_activated_domain_record_types_from_sources(
        app_home=app_home,
        activation_candidates=candidates,
        storage_session=storage_session,
    )


def _list_activated_domain_record_types_from_sources(
    *, app_home: Path, activation_candidates, storage_session=None
) -> tuple[ActivatedDomainRecordType, ...]:
    """Join checked host-owned inert inputs to fresh lifecycle observations."""
    if storage_session is None:
        (lifecycle_records, lifecycle_error), (activation_statuses, activation_error) = (
            configuration_facts_for_home(app_home)
        )
    else:
        try:
            lifecycle_records, activation_statuses = configuration_facts_for_session(
                storage_session
            )
            lifecycle_error = activation_error = None
        except Exception:
            raise DomainRecordCatalogUnavailable(
                "Activated domain-record declarations are temporarily unavailable."
            ) from None
    if lifecycle_error is not None or activation_error is not None:
        raise DomainRecordCatalogUnavailable(
            "Activated domain-record declarations are temporarily unavailable."
        )
    activated = currently_activated_plugin_manifests(
        lifecycle_records=lifecycle_records,
        activation_candidates=activation_candidates,
        activation_statuses=activation_statuses,
    )
    return domain_record_types_from_activated(activated)


def domain_record_types_from_activated(activated) -> tuple[ActivatedDomainRecordType, ...]:
    """Project the host's already-checked activation facts; perform no storage reads."""
    records: list[ActivatedDomainRecordType] = []
    for plugin in activated:
        authority_digest = (
            None
            if plugin.manifest.domain_record_authority is None
            else domain_record_authority_declaration_digest(
                plugin.plugin_id,
                plugin.manifest.domain_record_authority,
                plugin.manifest.domain_record_types,
            )
        )
        for declaration in plugin.manifest.domain_record_types:
            records.append(
                ActivatedDomainRecordType(
                    declaring_plugin_id=plugin.plugin_id,
                    declaration_digest=domain_record_declaration_digest(
                        plugin.plugin_id,
                        declaration,
                    ),
                    declaration=declaration,
                    presentations=tuple(
                        presentation
                        for presentation in plugin.manifest.domain_record_presentations
                        if presentation.domain_record_type_id == declaration.record_type_id
                    ),
                    plugin_version=plugin.version,
                    manifest_digest=plugin.manifest_digest,
                    runtime_artifact_revision=plugin.runtime_artifact_revision,
                    authority=plugin.manifest.domain_record_authority,
                    authority_digest=authority_digest,
                    schema_request=RecordSchemaRequest(
                        plugin.plugin_id,
                        plugin.version,
                        plugin.manifest_digest,
                        plugin.runtime_artifact_revision,
                        plugin.manifest.domain_record_types,
                    ),
                )
            )
            if len(records) > MAX_ACTIVATED_DOMAIN_RECORD_TYPES:
                raise DomainRecordCatalogUnavailable(
                    "Activated domain-record catalog exceeds its type bound."
                )
    _validate_active_identity_roles(records)
    ordered = tuple(
        sorted(
            records,
            key=lambda item: (
                item.declaration.record_type_id,
                item.declaring_plugin_id,
            ),
        )
    )
    encoded_catalog = json.dumps(
        {
            "schema_version": 1,
            "record_types": [activated_domain_record_type_value(item) for item in ordered],
        },
        allow_nan=False,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    if len(encoded_catalog) > MAX_DOMAIN_RECORD_TYPE_CATALOG_BYTES:
        raise DomainRecordCatalogUnavailable(
            "Activated domain-record catalog exceeds its byte bound."
        )
    return ordered


def activated_domain_record_type_value(
    item: ActivatedDomainRecordType,
) -> dict[str, object]:
    return {
        "declaring_plugin_id": item.declaring_plugin_id,
        "declaration_digest": item.declaration_digest,
        **domain_record_declaration_manifest_value(item.declaration),
        "presentations": [
            domain_record_presentation_manifest_value(presentation)
            for presentation in item.presentations
        ],
    }


def resolve_activated_domain_record_type(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    declaring_plugin_id: str,
    record_type_id: str,
    declaration_digest: str,
    storage_session=None,
) -> ActivatedDomainRecordType:
    matches = tuple(
        item
        for item in list_activated_domain_record_types(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            storage_session=storage_session,
        )
        if item.declaring_plugin_id == declaring_plugin_id
        and item.declaration.record_type_id == record_type_id
        and item.declaration_digest == declaration_digest
    )
    if len(matches) != 1:
        raise DomainRecordCatalogUnavailable(
            "The exact activated domain-record declaration is unavailable."
        )
    return matches[0]


def _validate_active_identity_roles(
    records: list[ActivatedDomainRecordType],
) -> None:
    record_type_owners: dict[str, str] = {}
    role_owners: dict[str, tuple[str, str]] = {}
    for record in records:
        declaration = record.declaration
        existing_plugin = record_type_owners.setdefault(
            declaration.record_type_id,
            record.declaring_plugin_id,
        )
        if existing_plugin != record.declaring_plugin_id:
            raise DomainRecordCatalogUnavailable(
                "Activated domain-record identity ownership is ambiguous."
            )
        for role_name in (
            "stable_brane_type",
            "version_brane_type",
            "has_version_relation_type",
            "version_content_relation_type",
            "created_event_type",
            "replaced_event_type",
            "tombstoned_event_type",
        ):
            identity = getattr(declaration, role_name)
            owner = (declaration.record_type_id, role_name)
            existing = role_owners.setdefault(identity, owner)
            if existing != owner:
                raise DomainRecordCatalogUnavailable(
                    "Activated domain-record identity roles are ambiguous."
                )
        for reference in declaration.record_references:
            owner = (
                declaration.record_type_id,
                f"record_reference:{reference_identity(reference)}",
            )
            existing = role_owners.setdefault(reference.relation_type, owner)
            if existing != owner:
                raise DomainRecordCatalogUnavailable(
                    "Activated domain-record reference relation roles are ambiguous."
                )
