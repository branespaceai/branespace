from pathlib import Path

from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.substrate.statistics.repository import SQLiteNativeStatsRepository
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.services.events.native_stats import InvocationNativeStats


def invocation_native_stats(
    home: Path, request: CapabilityInvocationRequestEnvelope
) -> InvocationNativeStats:
    return InvocationNativeStats(
        SQLiteNativeStatsRepository(database_path(home)),
        invocation_id=request.invocation_id,
        caller_plugin_id=request.caller_plugin_id,
        capability_name=request.capability_name,
        provider_id=request.selected_provider_id,
        provider_plugin_id=request.selected_provider_plugin_id,
    )
