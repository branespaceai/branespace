"""Finite host-bound routing context; implementing this Protocol grants nothing."""

from collections.abc import Mapping
from typing import Any, Protocol

from branespace.plugin_api.contracts.profile.routing_v1 import ProfileRoutingResponse

__all__ = ("ProfileRoutingContextV1", "ProfileRoutingResponse")


class ProfileRoutingContextV1(Protocol):
    """Host-owned, invocation-affine context revoked when its handler returns.

    The host validates current disclosure/model authority and all classifier
    results. It admits at most one attempt and poisons routing after an invalid
    callback, denied authority, provider failure or unknown effect outcome even
    if the plugin catches the error. A valid uncertain decision remains valid.
    There is no generic invoker or ability to execute a selected Profile here.
    """

    @property
    def plugin_settings(self) -> Mapping[str, Any]:
        """Immutable mapping containing exactly the captured ``settings`` snapshot."""
        ...

    @property
    def classifier_available(self) -> bool: ...

    def invoke_bound_classifier(
        self, instructions: str, /, *, layout: tuple[str, str], max_output_tokens: int | None = None
    ) -> ProfileRoutingResponse:
        """Attempt the exact host-bound classifier once; return a validated decision.

        Layout contains the issued history and current-task handles, once each
        in that order. The host preserves protected data and measures the final
        native request. Omit the limit to use the shared model budget policy.
        A custom limit must be a positive non-Boolean integer; it does not
        change the host's result schema, result-byte bound or one-attempt rule.
        """
        ...
