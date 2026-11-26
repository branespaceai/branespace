"""Profile reads belong to the mounted generation's captured Core provider.

The preparation index separately checks all configuration changes around
compilation. These snapshots also reject a changed runtime/history before
reading a Profile, settings or connection dependencies from that provider.
"""

from contextlib import contextmanager, nullcontext

from branespace.app.runtime.storage.selection import admitted_publication_read
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetStatus,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunCompositionPresetRecord,
    SequentialAgentRunFunctionToolPresetDocument,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_worker_contracts import (
    AgentRunSequentialWorkerSettings,
)


def runtime_storage_provider(home, generation):
    publication = generation._publication_metadata
    if publication is None or publication.home != resolve_home(home):
        raise ValueError("profile_runtime_publication_unavailable")
    return publication.storage_provider


@contextmanager
def profile_read_session(home, generation, *, read_cancellation=None):
    """One read owned by the mounted publication's exact storage/history pins."""
    provider = runtime_storage_provider(home, generation)
    publication = generation._publication_metadata
    from .observations import select_pending_input

    with provider.phase_session(readonly=True, expected_history=publication.history) as owner:
        select_pending_input(owner, read_cancellation)
        with admitted_publication_read(provider, owner, publication) as (session, history):
            if history != publication.history:
                raise ValueError("profile_runtime_history_changed")
            changes = session.preparation_changes.read(cursor=publication.cursor, runtime_only=True)
            if changes.invalidate_all or changes.changed_keys:
                raise ValueError("profile_runtime_publication_changed")
            yield session
    cleanup = getattr(session, "_fact_cleanup_receipt", None)
    if cleanup is not None and cleanup.confirmed is not True:
        raise ValueError("profile_runtime_read_cleanup_unconfirmed")
    if generation._publication_metadata is not publication:
        raise ValueError("profile_runtime_publication_changed")


def require_profile_readiness_after_read(profile, observations):
    """No new reads: preserve each fresh deadline through the owner's cleanup."""
    from branespace.app.services.governance.connections.catalog.saved_observations import (
        require_saved_readiness,
    )

    for observation in observations:
        require_saved_readiness(observation)
    for tool in profile.remote_tools:
        tool._require_lifetime_current()
        tool._require_route_current()


def read_active_profile(home, generation, preset_id, revision, *, storage_session=None):
    with (
        profile_read_session(home, generation)
        if storage_session is None
        else nullcontext(storage_session)
    ) as session:
        session.require_coherent_read()
        record = session.agent_profile_presets.get(preset_id)
    if (
        type(record) is not SequentialAgentRunCompositionPresetRecord
        or record.revision != revision
        or record.status is not AgentRunCompositionPresetStatus.ACTIVE
        or type(record.document) is not SequentialAgentRunFunctionToolPresetDocument
    ):
        raise ValueError("profile_revision_unavailable")
    return record


def read_worker_settings(home, generation, agent, *, storage_session=None):
    activation = agent.caller_activation
    with (
        profile_read_session(home, generation)
        if storage_session is None
        else nullcontext(storage_session)
    ) as session:
        session.require_coherent_read()
        snapshot = session.settings.get(plugin_id=activation.plugin_id)
    if snapshot is not None and (
        snapshot.plugin_version != activation.version
        or snapshot.manifest_digest != activation.manifest_digest
    ):
        raise ValueError("profile_settings_activation_changed")
    return AgentRunSequentialWorkerSettings(
        {
            "schema_id": "agent.run.sequential.worker_settings.v1",
            "schema_version": 1,
            "plugin_id": activation.plugin_id,
            "plugin_version": activation.version,
            "manifest_digest": activation.manifest_digest,
            "revision": None if snapshot is None else snapshot.revision,
            "settings": {} if snapshot is None else snapshot.settings,
        }
    )
