"""Generic host-owned application boundary for plugin-authored domain records."""

from branespace.app.services.extensions.domain_records.catalog import (
    ActivatedDomainRecordType,
    DomainRecordCatalogUnavailable,
    list_activated_domain_record_types,
    resolve_activated_domain_record_type,
)

__all__ = [
    "ActivatedDomainRecordType",
    "DomainRecordCatalogUnavailable",
    "list_activated_domain_record_types",
    "resolve_activated_domain_record_type",
]
