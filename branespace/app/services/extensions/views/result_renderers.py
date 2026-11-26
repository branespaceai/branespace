"""Resolve captured v4 results to a verified renderer in one storage snapshot."""

from collections.abc import Mapping, Sequence
from functools import cache, partial

from branespace.app.services.extensions.registry_acquisition.sources import (
    same_plugin_release_source,
)
from branespace.app.services.extensions.views.catalog import activated_plugin_view_type_value
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
    PLUGIN_INSTALLED_EVENT_TYPE,
    PLUGIN_RELEASE_REPLACED_EVENT_TYPE,
    PLUGIN_UNINSTALLED_EVENT_TYPE,
    validate_lifecycle_version,
)
from branespace.kernel.ports.substrate.events import EventReadWindow
from branespace.kernel.services.extensions.plugins.declaration_identity_history import (
    VIEW_TYPE_DECLARATION_DIGESTS_FIELD,
)

# Everything else, including any future access fields, must match exactly.
_RELEASE_FIELDS = frozenset(
    (
        "plugin_version",
        "plugin_name",
        "manifest_digest",
        "activation_lifecycle_revision",
        "runtime_artifact_revision",
        "assets",
    )
)


class ResultRenderers:
    def __init__(self, home, session, views):
        self._current = {
            (view.declaring_plugin_id, view.view_type_id): activated_plugin_view_type_value(view)
            for view in views
        }
        # Several results from one conversation commonly share a single activation.
        self._update = cache(partial(_installation_update, home, session))

    def resolve(self, captured, capture_sequence):
        if isinstance(captured, Mapping):
            key = (captured.get("declaring_plugin_id"), captured.get("view_type_id"))
            active = self._current.get(key) if all(type(item) is str for item in key) else None
            if active is not None and (
                active == captured or self._updated_renderer(captured, active, capture_sequence)
            ):
                return active
        raise ValueError("presentation_result_renderer_changed")

    def _updated_renderer(self, captured, active, capture_sequence):
        if captured.keys() != active.keys() or any(
            captured[key] != active[key] for key in active.keys() - _RELEASE_FIELDS
        ):
            return False
        prior_revision = captured["activation_lifecycle_revision"]
        active_revision = active["activation_lifecycle_revision"]
        if type(prior_revision) is not int or not (
            0 < prior_revision < capture_sequence < active_revision
        ):
            return False
        old_version = validate_lifecycle_version(captured["plugin_version"])
        old_parts = tuple(map(int, old_version.split(".")))
        if old_parts >= tuple(map(int, active["plugin_version"].split("."))):
            return False
        proof = self._update(active["declaring_plugin_id"], prior_revision, active_revision)
        if proof is None:
            return False
        original, replaced_at = proof
        declarations = original.get(VIEW_TYPE_DECLARATION_DIGESTS_FIELD)
        declaration = {key: active[key] for key in ("view_type_id", "declaration_digest")}
        return (
            capture_sequence < replaced_at < active_revision
            and original.get("version") == old_version
            and original.get("manifest_digest") == captured["manifest_digest"]
            and original.get("runtime_artifact_revision") == captured["runtime_artifact_revision"]
            and isinstance(declarations, Sequence)
            and not isinstance(declarations, (str, bytes))
            and declaration in declarations
        )


def _installation_update(home, session, plugin_id, activation_revision, active_revision):
    events = session.events
    original = events.get_event_at_sequence(activation_revision)
    if (
        original is None
        or original.event_type != PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE
        or original.source != PLUGIN_EVENT_SOURCE
        or original.payload.get("plugin_id") != plugin_id
    ):
        return None
    active = events.get_event_at_sequence(active_revision)
    if (
        active is None
        or active.event_type != PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE
        or active.source != PLUGIN_EVENT_SOURCE
        or active.payload.get("plugin_id") != plugin_id
        or not same_plugin_release_source(home, session, original.payload, active.payload)
    ):
        return None
    selector = dict(plugin_id=plugin_id, after_sequence=activation_revision, limit=1)
    resets, replacements = events.read_event_windows(
        (
            EventReadWindow(
                (PLUGIN_UNINSTALLED_EVENT_TYPE, PLUGIN_INSTALLED_EVENT_TYPE), **selector
            ),
            EventReadWindow((PLUGIN_RELEASE_REPLACED_EVENT_TYPE,), **selector),
        )
    )
    if resets or not replacements:
        return None
    replacement = replacements[0]
    before = replacement.payload.get("before")
    if (
        replacement.source != PLUGIN_EVENT_SOURCE
        or not isinstance(before, Mapping)
        or any(
            before.get(k) != original.payload.get(k)
            for k in ("plugin_id", "version", "manifest_path")
        )
    ):
        return None
    return original.payload, replacement.sequence
