from __future__ import annotations

from collections.abc import Iterable

from branespace.app.services.extensions.runtime import ProviderHandlerReference
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)


def selected_provider_handler(
    provider_handlers: Iterable[ProviderHandlerReference],
    *,
    request_envelope: CapabilityInvocationRequestEnvelope,
) -> ProviderHandlerReference | None:
    """Select the handler matching every provider coordinate in the sealed request."""

    for handler_ref in provider_handlers:
        if (
            handler_ref.provider_id == request_envelope.selected_provider_id
            and handler_ref.provider_plugin_id == request_envelope.selected_provider_plugin_id
            and handler_ref.capability_name == request_envelope.selected_capability_name
        ):
            return handler_ref
    return None
