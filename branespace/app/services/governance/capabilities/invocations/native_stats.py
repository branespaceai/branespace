from pathlib import Path

from branespace.app.runtime.storage.selection import capture_native_statistics_repository
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.ports.substrate.native_stats import NativeStatsRepository
from branespace.kernel.services.substrate.events.native_stats import InvocationNativeStats


def invocation_native_stats(
    home: Path,
    request: CapabilityInvocationRequestEnvelope,
    *,
    repository: NativeStatsRepository | None = None,
) -> InvocationNativeStats | None:
    # Capture the admitted destination before execution. A later finish must
    # never select a replacement home, and optional reporting cannot stop an
    # otherwise admitted provider invocation when storage is unavailable.
    try:
        selected = capture_native_statistics_repository(home) if repository is None else repository
    except Exception:
        return None
    return InvocationNativeStats(
        selected,
        invocation_id=request.invocation_id,
        caller_plugin_id=request.caller_plugin_id,
        capability_name=request.capability_name,
        provider_id=request.selected_provider_id,
        provider_plugin_id=request.selected_provider_plugin_id,
    )
