"""Read-only surface seams for additive tool inspection and receipt pages."""

from collections.abc import Mapping
from typing import Any, Protocol


class FunctionToolInspectionEndpoint(Protocol):
    def inspect_run(
        self,
        *,
        job_id: str,
        after_sequence: int,
        page_limit: int,
    ) -> Mapping[str, Any] | None: ...

    def turn_receipts(
        self,
        *,
        session_id: str,
        turn_id: str,
        after_sequence: int,
        page_limit: int,
    ) -> Mapping[str, Any] | None: ...
