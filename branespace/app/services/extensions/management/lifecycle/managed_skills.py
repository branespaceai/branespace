"""Recognize the managed, instruction-only part of the ordinary lifecycle."""

from pathlib import Path

from branespace.kernel.domain.extensions._plugin_manifest_shape import is_skill_only_manifest
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
)
from branespace.kernel.domain.extensions.preparation_changes import (
    MANAGED_SKILL_ID,
    SKILL_LIFECYCLE_EVENTS,
)
from branespace.kernel.services.extensions.plugins.activation import (
    manifest_contract_digest,
    manifest_contract_payload,
)


def managed_skill_manifest(manifest):
    return (
        MANAGED_SKILL_ID.fullmatch(manifest.id) is not None
        and manifest.type == "skill"
        and not manifest.entrypoints
        and is_skill_only_manifest(manifest_contract_payload(manifest))
    )


def managed_skill_source(home, discovery, plugin_id):
    if not plugin_id.startswith("local.skills.") or discovery.errors or discovery.conflicts:
        return None
    source = next((item for item in discovery.records if item.manifest.id == plugin_id), None)
    if (
        source is not None
        and Path(source.source_root) == home / "plugins"
        and Path(source.manifest_path) == home / "plugins" / plugin_id / "plugin.json"
        and managed_skill_manifest(source.manifest)
    ):
        return source
    return None


def matches_reviewed_release(current, manifest, path):
    prior = current.lifecycle
    event = current.activation_event
    return (
        prior.plugin_id == manifest.id
        and Path(prior.manifest_path) == path
        and Path(prior.source_root) == path.parent.parent
        and (prior.name, prior.version) == (manifest.name, manifest.version)
        and (
            event is None
            or event.payload["version"] != prior.version
            or event.payload["manifest_digest"] == manifest_contract_digest(manifest)
        )
    )


class ManagedSkillEvents:
    """Bind the writer's verified source to its own lifecycle events, never to a cursor."""

    def __init__(self, session, home, discovery, plugin_id):
        self.session = session
        self.source = managed_skill_source(home, discovery, plugin_id)
        self.digest = None

    def verify(self, *, required, previous=None):
        """Called inside the same serialized writer as the transition."""
        self.digest = self._verified_digest(previous)
        if required and self.digest is None:
            raise ValueError("The managed skill changed; reload it before saving.")

    def _verified_digest(self, previous):
        if self.source is None:
            return None
        manifest = self.source.manifest
        facts = self.session.lifecycle.current_activation_facts(plugin_ids=(manifest.id,))
        if facts:
            (current,) = facts
            reviewed = previous if previous is not None else manifest
            if not managed_skill_manifest(reviewed) or not matches_reviewed_release(
                current, reviewed, Path(self.source.manifest_path)
            ):
                return None
        return manifest_contract_digest(manifest)

    def append(self, *, event_type, actor_id, source, payload):
        if (
            self.digest is not None
            and source == PLUGIN_EVENT_SOURCE
            and event_type in SKILL_LIFECYCLE_EVENTS
            and payload["plugin_id"] == self.source.manifest.id
            and (
                event_type != PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE
                or payload["manifest_digest"] == self.digest
            )
        ):
            payload = {**payload, "managed_skill_manifest_digest": self.digest}
        return self.session.events.append(
            event_type=event_type, actor_id=actor_id, source=source, payload=payload
        )
