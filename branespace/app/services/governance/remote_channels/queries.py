"""Read the exact mounted channel contract and current capability policy."""

from contextlib import contextmanager, nullcontext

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
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageProvider,
    ConversationStorageSession,
)


def _channel_provider(runtime, plugin_id, capability_name, *, runtime_revision=None):
    candidates = tuple(
        item
        for item in runtime.provider_contract_sidecars
        if item.provider_plugin_id == plugin_id
        and item.capability_name == capability_name
        and item.steward_plugin_id == CHANNEL_CONTRACT_STEWARD
        and item.contract_id == capability_name + ".v1"
        and item.contract_digest
        == (
            CHANNEL_CONTRACT_DIGESTS.get(capability_name)
            or CHANNEL_SETUP_CONTRACT_DIGESTS.get(capability_name)
        )
        and (runtime_revision is None or item.runtime_artifact_revision == runtime_revision)
    )
    if len(candidates) != 1:
        raise RemoteChannelUnavailable("channel_contract_unavailable")
    return candidates[0]


def _require_channel_grant(*, home, roots, runtime, provider, storage_provider):
    admission = inspect_capability_admission(
        home=home,
        caller_plugin_id=provider.provider_plugin_id,
        capability_name=provider.capability_name,
        provider_id=provider.provider_id,
        plugin_source_roots=roots,
        runtime_loading_result=runtime,
        storage_provider=storage_provider,
    )
    if (
        admission.admission_state != "admitted"
        or admission.permission_allowed is not True
        or admission.selected_provider_id != provider.provider_id
        or admission.selected_provider_plugin_id != provider.provider_plugin_id
        or admission.selected_capability_name != provider.capability_name
        or admission.selected_risk_class
        != CHANNEL_SETUP_RISKS.get(provider.capability_name, "high")
        or admission.selected_provider_handler_accepts_context is not True
    ):
        raise RemoteChannelUnavailable("channel_permission_unavailable")


__all__: tuple[str, ...] = ()


def _authority_from_session(session: ConversationStorageSession):
    from branespace.kernel.services.permissions.remote_channels import RemoteChannelAuthority

    return RemoteChannelAuthority(
        session.channel_records, session.events, session.branes, session.relations, session
    )


@contextmanager
def _channel_records(storage_provider: ConversationStorageProvider, *, readonly=True):
    """Compose one supplied session; application calls never select a database here."""
    with (
        storage_provider.session(readonly=readonly) as session,
        session.read_snapshot() if readonly else nullcontext(),
    ):
        if readonly:
            session.require_coherent_read()
        yield _authority_from_session(session), session
