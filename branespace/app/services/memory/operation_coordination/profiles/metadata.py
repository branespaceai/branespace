"""Read-only metadata checks for the exact retained Memory coordination owner."""

from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
from branespace.app.services.memory.operation_coordination.profiles.failures import _unavailable


def _require_host_runtime(mounted_runtime, *, app_home, source_roots):
    loading_result = mounted_runtime.loading_result_for_host(
        app_home=app_home,
        source_roots=source_roots,
    )
    if (
        type(loading_result) is not PluginRuntimeLoadingResult
        or loading_result is not mounted_runtime.loading_result
    ):
        raise _unavailable()


class _ProfileCoordinationMetadata:
    __slots__ = ()

    def _require_remote_channel_origin(self):
        # The origin string never suffices. Only a sealed sequential identity
        # with a remote initiator can label its retained pair as remote work.
        plan, identity = self._metadata_snapshot()
        _, authority, recall, observe = identity._sequential_evidence_structure()
        initiator = authority.payload["initiator"]
        if (
            (plan is not recall and plan is not observe)
            or authority.payload["schema_id"] != "agent.run.remote_channel.authority_scope.v1"
            or initiator["kind"] != "remote_channel"
            or initiator["command_origin"] != "remote.channel"
        ):
            raise _unavailable()

    def _plan_snapshot(self):
        from branespace.app.services.memory.operation_authority.prepared_pair_snapshot import (
            _PreparedMemoryPlanSnapshot,
        )

        plan, identity = self._metadata_snapshot()
        snapshot = identity._snapshot_for_plan(plan)
        if snapshot is not None and (
            type(snapshot) is not _PreparedMemoryPlanSnapshot or snapshot.plan_token is not plan
        ):
            raise _unavailable()
        return snapshot

    def _participant_snapshot(self, participant):
        snapshot = self._plan_snapshot()
        return None if snapshot is None else snapshot._participant(participant)
