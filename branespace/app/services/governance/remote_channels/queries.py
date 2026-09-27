"""Read the exact mounted channel contract and current capability policy."""

from contextlib import closing, contextmanager

from branespace.app.services.governance.capabilities.admissions import (
    inspect_capability_admission,
)
from branespace.kernel.domain.governance.channel_contracts import CHANNEL_CONTRACT_DIGESTS
from branespace.kernel.domain.governance.channel_setup_contracts import (
    CHANNEL_SETUP_CONTRACT_DIGESTS,
    CHANNEL_SETUP_RISKS,
)
from branespace.kernel.domain.governance.channel_transport import CHANNEL_CONTRACT_STEWARD
from branespace.kernel.domain.governance.remote_channels import RemoteChannelUnavailable


def _channel_provider(runtime, plugin_id, capability_name, *, runtime_revision=None):
    candidates = tuple(
        item
        for item in runtime.provider_contract_sidecars
        if item.provider_plugin_id == plugin_id
        and item.capability_name == capability_name
        and item.steward_plugin_id == CHANNEL_CONTRACT_STEWARD
        and item.contract_id == capability_name + ".v1"
        and item.contract_digest == (
            CHANNEL_CONTRACT_DIGESTS.get(capability_name)
            or CHANNEL_SETUP_CONTRACT_DIGESTS.get(capability_name)
        )
        and (runtime_revision is None or item.runtime_artifact_revision == runtime_revision)
    )
    if len(candidates) != 1:
        raise RemoteChannelUnavailable("channel_contract_unavailable")
    return candidates[0]


def _require_channel_grant(*, home, roots, runtime, provider):
    admission = inspect_capability_admission(
        home=home,
        caller_plugin_id=provider.provider_plugin_id,
        capability_name=provider.capability_name,
        provider_id=provider.provider_id,
        plugin_source_roots=roots,
        runtime_loading_result=runtime,
    )
    if (
        admission.admission_state != "admitted"
        or admission.permission_allowed is not True
        or admission.selected_provider_id != provider.provider_id
        or admission.selected_provider_plugin_id != provider.provider_plugin_id
        or admission.selected_capability_name != provider.capability_name
        or admission.selected_risk_class != CHANNEL_SETUP_RISKS.get(provider.capability_name, "high")
        or admission.selected_provider_handler_accepts_context is not True
    ):
        raise RemoteChannelUnavailable("channel_permission_unavailable")


__all__: tuple[str, ...] = ()


@contextmanager
def _channel_records(home):
    from branespace.data_layer.sqlite.database.manager import (
        connect_existing_database,
        database_path,
    )

    with closing(connect_existing_database(database_path(home))) as connection:
        from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork

        transactions = SQLiteUnitOfWork(connection)
        yield _channel_authority(connection, transactions), transactions


def _channel_authority(connection, transactions):
    from branespace.data_layer.sqlite.governance.remote_channels.records import (
        SQLiteRemoteChannelRecords,
    )
    from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
    from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
    from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
    from branespace.kernel.services.permissions.remote_channels import RemoteChannelAuthority

    return RemoteChannelAuthority(
        SQLiteRemoteChannelRecords(connection),
        SQLiteEventStore(connection),
        SQLiteBraneStore(connection),
        SQLiteRelationStore(connection),
        transactions,
    )
