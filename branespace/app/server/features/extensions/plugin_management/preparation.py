"""Admit one Web activation's exact native preparation before its response.

The native host owns process replacement and operator custody. This bridge only
reserves idle intake and stages an inert request; the response finalizer is the
only path that asks the host to begin settled shutdown.
"""

import hashlib
import secrets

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

    def prepare(self, *, home, plugin_source_roots, result, actor_id, monitor_token=None):
        owner = self._owner
        if owner is None:
            raise ServerUpdatePreparationUnavailable()
        token = monitor_token if monitor_token is not None else secrets.token_urlsafe(32)
        intent = capture_record_preparation_intent(
            home=home,
            plugin_source_roots=plugin_source_roots,
            result=result,
            core_generation_id=owner.generation_id,
            monitor_token_digest=hashlib.sha256(token.encode("ascii")).hexdigest(),
            actor_id=actor_id,
            selected_storage=self._selected_storage,
        )
        hold = owner.reserve_current_response(lambda: self._stage(intent))
        if hold is None:
            raise RecordSchemaUnavailable("Active work postpones database preparation.")
        self._hold = hold
        return PluginRecordPreparationProjection(
            request_id=intent.request_id,
            monitor_token=token,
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


class PreparationStatusReader:
    """Expose a retained preparation through its scoped monitor after Core comes back."""

    def __init__(self, home, shell_origin, core_port):
        self._home = home
        self.shell_origin = shell_origin
        self.listener_host = f"127.0.0.1:{core_port}"

    @classmethod
    def for_supervisor(cls, home, origin, core_port, owner):
        return cls(home, origin, core_port) if owner is not None and origin else None

    def status(self, token):
        from branespace.app.services.extensions.management.lifecycle.preparation_claim import (
            read_preparation_status,
        )

        retained = read_preparation_status(self._home, token=token, shell_origin=self.shell_origin)
        if retained is None:
            return None
        return {
            "request_id": retained.intent.request_id,
            "phase": retained.phase,
            "completed": None,
            "total": None,
            "stop_requested": False,
            "attempt_id": None,
            "resume_id": None,
            **(
                {"reason": retained.reason}
                if retained.phase == "failed" and retained.reason
                else {}
            ),
        }

    def claim(self, token):
        from branespace.app.services.extensions.management.lifecycle.preparation_claim import (
            exchange_native_preparation_claim,
        )

        return exchange_native_preparation_claim(
            self._home, shell_origin=self.shell_origin, token=token, settled_only=True
        )
