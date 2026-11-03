"""Admit one Web activation's exact native preparation before its response.

The native host owns process replacement and operator custody. This bridge only
reserves idle intake and stages an inert request; the response finalizer is the
only path that asks the host to begin settled shutdown.
"""

from branespace.app.server.application.update_preparation import (
    ServerUpdatePreparationUnavailable,
)
from branespace.app.services.extensions.management.lifecycle.record_handoff import (
    capture_record_preparation_intent,
)
from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable
from branespace.surfaces.http.features.extensions.plugin_management.contracts import (
    PluginRecordPreparationProjection,
)


class WebRecordPreparation:
    def __init__(self, *, stage, request):
        self._stage, self._request = stage, request
        self._owner = None
        self._selected_storage = None
        self._hold = None

    def bind(self, owner, selected_storage=None):
        if self._owner is not None:
            raise ServerUpdatePreparationUnavailable()
        self._owner = owner
        self._selected_storage = selected_storage

    def prepare(self, *, home, plugin_source_roots, result, actor_id):
        owner = self._owner
        if owner is None:
            raise ServerUpdatePreparationUnavailable()
        intent = capture_record_preparation_intent(
            home=home,
            plugin_source_roots=plugin_source_roots,
            result=result,
            core_generation_id=owner.generation_id,
            actor_id=actor_id,
            selected_storage=self._selected_storage,
        )
        hold = owner.reserve_current_response(lambda: self._stage(intent))
        if hold is None:
            raise RecordSchemaUnavailable("Active work postpones database preparation.")
        self._hold = hold
        return PluginRecordPreparationProjection(
            plugin_id=result.plugin_id,
            name=result.name,
            version=result.version,
            manifest_digest=intent.manifest_digest,
            runtime_artifact_revision=intent.runtime_artifact_revision,
        )

    def request_after_response(self):
        if self._hold is None or not self._owner.update_pause_settled(self._hold):
            return False
        return self._request()
