from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.governance.scoped_permissions import (
    scoped_authority_scope_digest,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like

from ._provider_authority import validate_provider_model_authority_payload
from .web_search import WEB_SEARCH_AUTHORITY_SCOPE_SCHEMA_ID


class WebSearchAuthorityValidationError(ValueError):
    """Raised when web.search authority scope data is invalid."""


@dataclass(frozen=True, slots=True, repr=False)
class WebSearchAuthorityScope:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_web_search_authority_scope(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> WebSearchAuthorityScope:
        return cls(payload)

    @classmethod
    def from_parts(
        cls,
        *,
        provider_id: str,
        provider_plugin_id: str,
        provider_class: str,
        model_id: str,
        data_egress_class: str,
        connection_type_id: str | None,
    ) -> WebSearchAuthorityScope:
        return cls(
            {
                "schema_version": 1,
                "provider": {
                    "provider_id": provider_id,
                    "provider_plugin_id": provider_plugin_id,
                    "provider_class": provider_class,
                },
                "model": {"model_id": model_id},
                "data_egress": {"class": data_egress_class},
                "connection": {"connection_type_id": connection_type_id},
            }
        )

    @property
    def schema_id(self) -> str:
        return WEB_SEARCH_AUTHORITY_SCOPE_SCHEMA_ID

    @property
    def digest(self) -> str:
        return web_search_authority_scope_digest(self)


def validate_web_search_authority_scope(payload: Any) -> Mapping[str, Any]:
    return freeze_json_like(
        validate_provider_model_authority_payload(
            payload,
            label="web search authority scope",
            error_type=WebSearchAuthorityValidationError,
        )
    )


def web_search_authority_scope_digest(scope: WebSearchAuthorityScope) -> str:
    if type(scope) is not WebSearchAuthorityScope:
        raise WebSearchAuthorityValidationError("scope must be a WebSearchAuthorityScope.")
    return scoped_authority_scope_digest(scope.payload)


__all__ = (
    "WebSearchAuthorityScope",
    "WebSearchAuthorityValidationError",
    "validate_web_search_authority_scope",
    "web_search_authority_scope_digest",
)
