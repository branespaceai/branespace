"""Optional same-plugin record service; constructing this wrapper grants nothing."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

DOMAIN_RECORD_SERVICE_ID = "domain.records.service.v1"


class _ServiceContext(Protocol):
    def invoke(self, service_id: str, payload: Mapping[str, Any], /) -> Mapping[str, Any]: ...


class DomainRecordServiceV1:
    """A closed convenience wrapper over one host-admitted optional service.

    The host determines the plugin, source, available types and operations,
    action identities and lifetime. Query returns a bounded display page;
    applications interpret their own schemas and use exact reads for values.
    """

    def __init__(self, context: _ServiceContext) -> None:
        self._context = context

    def describe(self) -> Mapping[str, Any]:
        return self._context.invoke(DOMAIN_RECORD_SERVICE_ID, {"operation": "describe"})

    def query(
        self,
        *,
        record_type_id: str,
        limit: int = 50,
        cursor: str | None = None,
    ) -> Mapping[str, Any]:
        payload = {"operation": "query", "record_type_id": record_type_id, "limit": limit}
        if cursor is not None:
            payload["cursor"] = cursor
        return self._context.invoke(DOMAIN_RECORD_SERVICE_ID, payload)

    def read(self, *, record_type_id: str, record_id: str) -> Mapping[str, Any] | None:
        result = self._context.invoke(
            DOMAIN_RECORD_SERVICE_ID,
            {
                "operation": "read",
                "record_type_id": record_type_id,
                "record_id": record_id,
            },
        )
        return result["record"]

    def create(self, *, record_type_id: str, document: Mapping[str, Any]) -> Mapping[str, Any]:
        return self._context.invoke(
            DOMAIN_RECORD_SERVICE_ID,
            {
                "operation": "create",
                "record_type_id": record_type_id,
                "document": document,
            },
        )

    def replace(
        self,
        *,
        record_type_id: str,
        record_id: str,
        expected_revision: int,
        document: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        return self._context.invoke(
            DOMAIN_RECORD_SERVICE_ID,
            {
                "operation": "replace",
                "record_type_id": record_type_id,
                "record_id": record_id,
                "expected_revision": expected_revision,
                "document": document,
            },
        )

    def tombstone(
        self,
        *,
        record_type_id: str,
        record_id: str,
        expected_revision: int,
    ) -> Mapping[str, Any]:
        return self._context.invoke(
            DOMAIN_RECORD_SERVICE_ID,
            {
                "operation": "tombstone",
                "record_type_id": record_type_id,
                "record_id": record_id,
                "expected_revision": expected_revision,
            },
        )


__all__ = ("DOMAIN_RECORD_SERVICE_ID", "DomainRecordServiceV1")
