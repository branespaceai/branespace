"""Closed host-owned diagnosis for the final relevance response release fence."""

from __future__ import annotations

from enum import StrEnum
from typing import Protocol

from branespace.kernel.domain.relevance.query_v1 import (
    RelevanceQueryRequest,
    RelevanceQueryResponse,
)

from ..sources.routes import SealedRelevanceRoute


class RelevanceQueryResponseValidation(StrEnum):
    CURRENT = "current"
    LANE_UNAVAILABLE = "lane_unavailable"
    EXECUTION_BINDING_UNAVAILABLE = "execution_binding_unavailable"
    CLAIMS_UNAVAILABLE = "claims_unavailable"
    AUTHORITY_READINESS_UNAVAILABLE = "authority_readiness_unavailable"
    UNAVAILABLE = "unavailable"


class RelevanceQueryResponseRevalidator(Protocol):
    def __call__(
        self,
        request: RelevanceQueryRequest,
        response: RelevanceQueryResponse,
        sealed_route: SealedRelevanceRoute,
    ) -> bool | RelevanceQueryResponseValidation: ...


def _response_validation(
    callback: RelevanceQueryResponseRevalidator,
    request: RelevanceQueryRequest,
    response: RelevanceQueryResponse,
    sealed_route: SealedRelevanceRoute,
) -> RelevanceQueryResponseValidation:
    try:
        result = callback(request, response, sealed_route)
        if type(result) is RelevanceQueryResponseValidation:
            return result
        if result is True:
            return RelevanceQueryResponseValidation.CURRENT
    except BaseException:
        pass
    return RelevanceQueryResponseValidation.UNAVAILABLE
