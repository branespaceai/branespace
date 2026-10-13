"""Selected direct-resource journals with protocol-owner-validated records."""

from collections.abc import Callable, Mapping
from typing import Protocol


class ExternalResourceInvocationStore(Protocol):
    def get(self, invocation_id: str) -> object | None: ...

    def get_if_direct(self, invocation_id: str | None) -> object | None: ...

    def prepare_oauth_fences(self, operation_fields: Mapping[str, object]) -> object: ...

    def require_oauth_fence(self, reservation: object) -> None: ...

    def reserve(
        self, *, base: object, reservation: object, require_current: Callable[[], None]
    ) -> object: ...

    def mark_dispatch(
        self,
        *,
        expected: object,
        base: object,
        protected_resource_dispatch: object,
        require_current: Callable[[], None],
    ) -> object: ...

    def settle(
        self,
        *,
        expected: object,
        base: object,
        settlement: object,
        require_evidence: Callable[[], None],
    ) -> object: ...
