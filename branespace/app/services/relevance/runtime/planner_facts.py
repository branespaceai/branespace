"""Coherent selected Core facts for pure relevance and embedding planning."""

from contextlib import contextmanager

from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.services.extensions.management.lifecycle.queries import (
    configuration_facts_for_session,
)
from branespace.app.services.extensions.management.settings.commands import (
    _settings_schema_activation_resolver,
)
from branespace.app.services.extensions.management.settings.queries import (
    plugin_settings_snapshot_result,
)
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    currently_activated_plugin_manifests,
)


@contextmanager
def planner_configuration(resolver):
    with resolver._storage.open(readonly=True) as storage, storage.snapshot():
        yield storage.source.session


def read_planner_configuration(resolver, sealed_route, runtime_snapshot):
    discovery = discover_source_plugins(resolver._plugin_source_roots)
    candidates = discover_activation_manifest_candidates(discovery)
    with planner_configuration(resolver) as session:
        records, statuses = configuration_facts_for_session(session)
        provider = sealed_route.provider
        matches = tuple(
            activated
            for activated in currently_activated_plugin_manifests(
                lifecycle_records=records,
                activation_candidates=candidates,
                activation_statuses=statuses,
            )
            if activated.plugin_id == provider.provider_plugin_id
            and activated.version == provider.provider_plugin_version
            and activated.manifest_digest == provider.provider_manifest_digest
            and activated.runtime_artifact_revision == provider.provider_runtime_artifact_revision
        )
        if len(matches) != 1:
            raise ValueError("relevance planner activation unavailable")
        activated = matches[0]
        identities = tuple(
            identity
            for identity in runtime_snapshot.activated_manifest_digests
            if identity.plugin_id == activated.plugin_id
            and identity.manifest_digest == activated.manifest_digest
            and identity.runtime_artifact_revision == activated.runtime_artifact_revision
        )
        if len(identities) != 1:
            raise ValueError("relevance planner runtime unavailable")
        artifact = session.settings_schema_reader(
            _settings_schema_activation_resolver(
                plugin_source_roots=resolver._plugin_source_roots,
                plugin_id=activated.plugin_id,
            )
        )()
        snapshot = session.settings.get(plugin_id=activated.plugin_id)
        return (
            activated,
            artifact,
            None if snapshot is None else plugin_settings_snapshot_result(snapshot),
        )
