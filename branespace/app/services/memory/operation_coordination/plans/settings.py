"""Desired embedding settings validated in their caller's coherent current read."""

from contextlib import nullcontext
from pathlib import Path
from threading import get_ident

from branespace.app.services.extensions.management.settings.commands import (
    _settings_schema_activation_resolver,
)
from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    PluginRuntimeLoadingResult,
)
from branespace.app.services.governance.permissions.storage import permission_read_session
from branespace.app.services.memory.operation_contracts.bindings import (
    MemoryDependencyProfile,
    MemoryDocumentEmbeddingDependency,
)
from branespace.kernel.domain.extensions.plugin_settings import (
    PluginSettingsSchemaArtifact,
    PluginSettingsSnapshot,
    PluginSettingsValidationError,
    validate_plugin_settings_document,
)
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_CAPABILITY_NAME
from branespace.kernel.ports.governance.authority_storage import RuntimeAuthorityFacts
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest

from .models import _plan_unavailable


class _MemoryPairSettingsObservation:
    """Settings from this pair's fresh acquisition; no storage or retained allow answer."""

    def __init__(self, *, home, roots, runtime, facts):
        if (
            type(facts) is not RuntimeAuthorityFacts
            or tuple(key for key, _ in facts.settings) != facts.request.settings_plugin_ids
            or runtime._publication_metadata.history != facts.request.history
        ):
            raise _plan_unavailable()
        self.home, self.roots, self.runtime = home, roots, runtime
        self.publication, self._thread = runtime._publication_metadata, get_ident()
        self._settings = dict(facts.settings)

    def settings(self, *, home, roots, runtime, activation, dependency):
        if (
            self._settings is None
            or get_ident() != self._thread
            or (home, roots) != (self.home, self.roots)
            or runtime is not self.runtime
            or runtime._publication_metadata is not self.publication
            or activation not in runtime.activated_manifest_digests
            or activation.plugin_id not in self._settings
            or dependency.desired_embedding_settings_revision is None
        ):
            raise _plan_unavailable()
        _, candidates = self.publication.host_source_inputs()
        matches = tuple(
            candidate.manifest
            for candidate in candidates
            if candidate.plugin_id == activation.plugin_id
            and candidate.manifest is not None
            and manifest_contract_digest(candidate.manifest) == activation.manifest_digest
        )
        if len(matches) != 1 or not matches[0].settings_schema:
            raise _plan_unavailable()
        manifest = matches[0]
        return PluginSettingsSchemaArtifact(
            plugin_id=manifest.id,
            plugin_version=manifest.version,
            manifest_digest=activation.manifest_digest,
            schema=manifest.settings_schema,
        ), self._settings[activation.plugin_id]

    def close(self):
        self._settings = None


def _revalidate_desired_embedding_settings(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    runtime_snapshot: PluginRuntimeLoadingResult,
    owner_activation: ActivatedPluginManifestDigest,
    dependency: MemoryDependencyProfile,
    storage_session=None,
    settings_observation=None,
) -> None:
    revision = dependency.desired_embedding_settings_revision
    document_embedding = dependency.document_embedding
    if type(revision) is not str or type(document_embedding) is not (
        MemoryDocumentEmbeddingDependency
    ):
        raise _plan_unavailable()
    publication = runtime_snapshot._publication_metadata
    if publication is None or publication.storage_provider is None or publication.history is None:
        raise _plan_unavailable()
    if settings_observation is not None:
        from .participant_facts import _MemoryParticipantObservation

        if storage_session is not None or type(settings_observation) not in (
            _MemoryParticipantObservation,
            _MemoryPairSettingsObservation,
        ):
            raise _plan_unavailable()
        artifact, snapshot = settings_observation.settings(
            home=home,
            roots=plugin_source_roots,
            runtime=runtime_snapshot,
            activation=owner_activation,
            dependency=dependency,
        )
    else:
        artifact, snapshot = _read_settings(
            home,
            plugin_source_roots,
            publication,
            owner_activation,
            storage_session,
        )
    _require_settings(artifact, snapshot, owner_activation, revision, document_embedding)


def _read_settings(home, roots, publication, activation, storage_session):
    with (
        permission_read_session(
            home, publication.storage_provider, expected_history=publication.history
        )
        if storage_session is None
        else nullcontext(storage_session)
    ) as session:
        session.require_coherent_read()
        session.require_observed_history(publication.history)
        artifact = session.settings_schema_reader(
            _settings_schema_activation_resolver(
                plugin_source_roots=roots, plugin_id=activation.plugin_id
            )
        )()
        snapshot = session.settings.get(plugin_id=activation.plugin_id)
    return artifact, snapshot


def _require_settings(artifact, snapshot, owner_activation, revision, document_embedding):
    if (
        type(artifact) is not PluginSettingsSchemaArtifact
        or type(snapshot) is not PluginSettingsSnapshot
        or artifact.plugin_id != owner_activation.plugin_id
        or artifact.manifest_digest != owner_activation.manifest_digest
        or snapshot.plugin_id != artifact.plugin_id
        or snapshot.plugin_version != artifact.plugin_version
        or snapshot.manifest_digest != artifact.manifest_digest
        or type(snapshot.revision) is not str
        or snapshot.revision != revision
    ):
        raise _plan_unavailable()
    try:
        document = validate_plugin_settings_document(snapshot.settings, artifact.schema)
    except PluginSettingsValidationError:
        raise _plan_unavailable() from None
    selectors = tuple(
        selector
        for selector in document.model_selectors
        if selector.capability_name == MODEL_EMBED_CAPABILITY_NAME
    )
    binding = document_embedding.binding
    if (
        len(selectors) != 1
        or selectors[0].provider_id != binding.provider_id
        or selectors[0].model_id != binding.model_id
    ):
        raise _plan_unavailable()
