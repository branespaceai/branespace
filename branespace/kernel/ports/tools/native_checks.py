"""One-use native-tool dispatch reservation and immutable compatibility evidence."""

from collections.abc import Mapping
from typing import Any, Protocol

from branespace.kernel.ports.substrate.transactions import TransactionScope


class NativeToolCheckStore(Protocol):
    def reserve(
        self,
        operation_id: str,
        scope: Mapping[str, Any],
        *,
        transaction_scope: TransactionScope,
    ) -> tuple[bool, Mapping[str, Any]]: ...

    def get(self, operation_id: str) -> Mapping[str, Any] | None: ...

    def settle(
        self,
        operation_id: str,
        scope_digest: str,
        state: str,
        *,
        transaction_scope: TransactionScope,
    ) -> Mapping[str, Any]: ...

    def supported_models(
        self, route_digest: str, *, model_id: str | None = None, first_page: bool = False
    ) -> frozenset[str]: ...
