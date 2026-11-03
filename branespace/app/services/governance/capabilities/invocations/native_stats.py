import logging
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path

from branespace.app.runtime.storage.selection import capture_native_statistics_repository
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.ports.substrate.native_stats import NativeStatsRepository
from branespace.kernel.services.substrate.events.native_stats import InvocationNativeStats

_LOGGER = logging.getLogger(__name__)


@contextmanager
def invocation_native_stats(
    home: Path,
    request: CapabilityInvocationRequestEnvelope,
    *,
    repository: NativeStatsRepository | None = None,
    capture_default: bool = True,
):
    # Capture the admitted destination before execution. A later finish must
    # never select a replacement home, and optional reporting cannot stop an
    # otherwise admitted provider invocation when storage is unavailable.
    owned = ExitStack()
    statistics = None
    try:
        try:
            selected = repository
            if selected is None and capture_default:
                selected = owned.enter_context(capture_native_statistics_repository(home))
            if selected is not None:
                statistics = InvocationNativeStats(
                    selected,
                    invocation_id=request.invocation_id,
                    caller_plugin_id=request.caller_plugin_id,
                    capability_name=request.capability_name,
                    provider_id=request.selected_provider_id,
                    provider_plugin_id=request.selected_provider_plugin_id,
                )
        except Exception:
            pass
        yield statistics
    finally:
        try:
            if statistics is not None:
                statistics.finish()
        finally:
            try:
                owned.close()
            except Exception:
                # Optional reporting cannot rewrite an acknowledged provider result.
                # Record only the failed closure fact; never exception/native details.
                with suppress(Exception):
                    _LOGGER.warning("Optional statistics storage cleanup could not be confirmed.")
