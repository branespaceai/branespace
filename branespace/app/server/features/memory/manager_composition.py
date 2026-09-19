from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.memory.management import (
    MemoryManagerOutcomeUnknown,
    MemoryManagerService,
    MemoryManagerUnavailable,
)
from branespace.kernel.domain.memory.memory_management import (
    MEMORY_MANAGEMENT_SCHEMA_VERSION,
    MemoryItemForgetRequest,
    MemoryItemsQueryRequest,
    MemoryManagementContractValidationError,
)
from branespace.surfaces.http.features.memory.manager_contracts import (
    MemoryManagerEndpointInvalid,
    MemoryManagerEndpointOutcomeUnknown,
    MemoryManagerEndpointUnavailable,
    MemoryManagerForgetProjection,
    MemoryManagerItemProjection,
    MemoryManagerQueryProjection,
)


class AppMemoryManagerEndpoint:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path],
        mounted_runtime: MountedPluginRuntime,
    ) -> None:
        self._service = MemoryManagerService(
            app_home=app_home,
            plugin_source_roots=tuple(Path(root) for root in plugin_source_roots),
            mounted_runtime=mounted_runtime,
        )

    def query(
        self,
        *,
        limit: int,
        search: str | None,
        cursor: str | None,
    ) -> MemoryManagerQueryProjection:
        payload: dict[str, object] = {
            "schema_version": MEMORY_MANAGEMENT_SCHEMA_VERSION,
            "limit": limit,
        }
        if search is not None:
            payload["search"] = search
        if cursor is not None:
            payload["cursor"] = cursor
        try:
            response = self._service.query(MemoryItemsQueryRequest.from_payload(payload))
        except MemoryManagementContractValidationError:
            raise MemoryManagerEndpointInvalid from None
        except MemoryManagerUnavailable:
            raise MemoryManagerEndpointUnavailable from None
        return MemoryManagerQueryProjection(
            schema_version=response.payload["schema_version"],
            items=tuple(
                MemoryManagerItemProjection(
                    memory_id=item["memory_id"],
                    memory_scope_id=item["memory_scope_id"],
                    revision=item["revision"],
                    retained_sequence=item["retained_sequence"],
                    text=item["text"],
                )
                for item in response.items
            ),
            next_cursor=response.next_cursor,
        )

    def forget(
        self,
        *,
        action_id: str,
        memory_id: str,
        memory_scope_id: str,
        expected_revision: int,
    ) -> MemoryManagerForgetProjection:
        try:
            response = self._service.forget(
                MemoryItemForgetRequest.from_payload(
                    {
                        "schema_version": MEMORY_MANAGEMENT_SCHEMA_VERSION,
                        "action_id": action_id,
                        "memory_id": memory_id,
                        "memory_scope_id": memory_scope_id,
                        "expected_revision": expected_revision,
                    }
                )
            )
        except MemoryManagementContractValidationError:
            raise MemoryManagerEndpointInvalid from None
        except MemoryManagerOutcomeUnknown:
            raise MemoryManagerEndpointOutcomeUnknown from None
        except MemoryManagerUnavailable:
            raise MemoryManagerEndpointUnavailable from None
        return MemoryManagerForgetProjection(
            schema_version=response.payload["schema_version"],
            memory_id=memory_id,
            memory_scope_id=memory_scope_id,
            expected_revision=expected_revision,
            outcome=response.outcome,
        )


__all__ = ("AppMemoryManagerEndpoint",)
