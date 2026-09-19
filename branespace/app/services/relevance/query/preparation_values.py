"""Relevance preparation outcomes and canonical value encoding."""

from __future__ import annotations

import hashlib
import time
import uuid
from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes

from ..runtime.authority_local_readiness import (
    RelevanceAuthorityLocalReadinessResponse,
)
from ..sources.catalog import (
    RelevancePreparationUnavailable,
)
from .coordinator import (
    RelevanceLanePreparationState,
)


class RelevanceIndexingPending(RelevancePreparationUnavailable):
    """A current source projection has an active maintenance job."""


class RelevanceIndexingNeedsAttention(RelevancePreparationUnavailable):
    """An unconfirmed indexing operation fences the current source projection."""


class _LaneUnavailable(RuntimeError):
    def __init__(self, state: RelevanceLanePreparationState) -> None:
        self.state = state
        super().__init__(state.value)


def _canonical_digest(payload: Mapping[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(canonical_json_bytes(payload)).hexdigest()


def _authority_local_readiness_snapshot(
    response: RelevanceAuthorityLocalReadinessResponse,
) -> Mapping[str, Any]:
    return {
        field_name: value
        for field_name, value in response.payload.items()
        if field_name != "operation_id"
    }


def _uuid(field_name: str, value: object) -> str:
    try:
        parsed = uuid.UUID(value) if type(value) is str else None
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} is invalid") from exc
    if parsed is None or parsed.version != 4 or str(parsed) != value:
        raise ValueError(f"{field_name} is invalid")
    return value


def _wall_clock_unix_ms() -> int:
    return time.time_ns() // 1_000_000


def _timestamp(unix_ms: int) -> str:
    seconds, millis = divmod(unix_ms, 1000)
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(seconds)) + f".{millis:03d}Z"
