"""Explicit recovery admission; operation owners retain every effect fence."""

from branespace.app.services.governance.permissions.decision_queries import (
    decide_registered_permission,
)
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.kernel.domain.governance.permissions import (
    PermissionGrant,
    PermissionRequest,
    RiskClass,
)
from branespace.kernel.domain.substrate.operational_failures import (
    OperationalFailureConflict,
    OperationalStatusUnavailable,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)

from .commands import operational_connection, service_for_connection
from .dtos import RecoveryOutcome

_CALLER = "kernel.operational.operator"
_OWNER = "kernel.operational.recovery"
_INSPECT = "operational.recovery.inspect.v1"
_INDEX = "operational.recovery.indexing.v1"
_ACTIONS = {
    "retry_indexing": (_INDEX, "retry"),
    "rebuild_index": (_INDEX, "abandon"),
    "check_indexing_outcome": (_INSPECT, "reconcile"),
    "check_request_outcome": (_INSPECT, "reconcile"),
}


class OperationalRecovery:
    def __init__(self, *, home, mounted_runtime, plugin_source_roots=(), maintenance_service=None):
        self.home = home
        self.mounted = mounted_runtime
        self.roots = tuple(plugin_source_roots)
        self.maintenance = maintenance_service
        self.registry = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=(
                ActivePluginDescriptor(_CALLER, (_INSPECT, _INDEX)),
                ActivePluginDescriptor(_OWNER),
            ),
            providers=(
                ActiveCapabilityProviderDescriptor(
                    _OWNER + ".inspect", _OWNER, _INSPECT, RiskClass.LOW
                ),
                ActiveCapabilityProviderDescriptor(
                    _OWNER + ".indexing", _OWNER, _INDEX, RiskClass.HIGH
                ),
            ),
        )
        self.registry.seal()

    def require_current_plugin(self, connection, plugin_id):
        from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
            _require_mounted_runtime_current,
        )

        lifecycle = SQLitePluginLifecycleStore(connection).get(plugin_id)
        if lifecycle is None or lifecycle.state.value != "enabled" or self.mounted is None:
            raise OperationalStatusUnavailable("recovery plugin is unavailable")
        return _require_mounted_runtime_current(
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.mounted,
            selected_plugin_ids=(plugin_id,),
        )

    def _admit(self, connection, action):
        self._require_registered_action(action)
        runtime = self.require_current_plugin(connection, action.plugin_id)
        descriptor = self.registry.descriptor_for(action.capability_id)
        grants = ()
        if action.action_id in ("retry_indexing", "check_indexing_outcome", "rebuild_index"):
            from .relevance import preflight_indexing_action

            if self.maintenance is None:
                raise OperationalStatusUnavailable("indexing recovery is unavailable")
            # The owner proves exact target custody. Rebuild authority permits only
            # retiring the unfinished index; successor work needs normal grants.
            # The owner rechecks currentness before every effect.
            preflight_indexing_action(self.maintenance, action)
            if action.capability_id == _INDEX:
                grants = (PermissionGrant(_CALLER, _INDEX, descriptor.risk_class),)
        elif action.action_id == "check_request_outcome" and action.capability_id == _INSPECT:
            from .uncertainty import tool_recovery_binding

            binding = tool_recovery_binding(connection=connection, action=action)
            identities = tuple(
                (item.plugin_id, item.manifest_digest, item.runtime_artifact_revision)
                for item in runtime.activated_manifest_digests
                if item.plugin_id == action.plugin_id
            )
            if identities != (binding,):
                raise OperationalStatusUnavailable("recovery plugin release changed")
        else:
            raise OperationalStatusUnavailable("recovery action is not registered")
        decision = decide_registered_permission(
            active_capabilities=self.registry,
            grants=grants,
            request=PermissionRequest(_CALLER, action.capability_id),
        )
        if not decision.allowed:
            raise OperationalStatusUnavailable("recovery permission is unavailable")

    def _require_registered_action(self, action):
        if _ACTIONS.get(action.action_id) != (action.capability_id, action.mode):
            raise OperationalStatusUnavailable("recovery action is not registered")

    def _inspect(self, connection, failure, action):
        self._require_registered_action(action)
        self.require_current_plugin(connection, action.plugin_id)
        decision = decide_registered_permission(
            active_capabilities=self.registry, request=PermissionRequest(_CALLER, _INSPECT)
        )
        if not decision.allowed:
            raise OperationalStatusUnavailable("recovery inspection is unavailable")
        if action.action_id in ("retry_indexing", "check_indexing_outcome", "rebuild_index"):
            from .relevance import inspect_indexing_recovery

            if self.maintenance is None:
                raise OperationalStatusUnavailable("indexing recovery is unavailable")
            return inspect_indexing_recovery(self.maintenance, failure, action)
        self._admit(connection, action)
        from .uncertainty import inspect_tool_outcome

        return inspect_tool_outcome(connection=connection, failure=failure, action=action)

    def _execute(self, connection, failure, action):
        if action.action_id in ("retry_indexing", "check_indexing_outcome", "rebuild_index"):
            from .relevance import execute_indexing_action

            return execute_indexing_action(self.maintenance, failure, action)
        from .uncertainty import inspect_tool_outcome

        resolved, evidence = inspect_tool_outcome(
            connection=connection, failure=failure, action=action
        )
        return ("succeeded" if resolved else "inconclusive", resolved, evidence)

    def recover(self, *, failure_id, action_id, expected_revision, request_id):
        with operational_connection(self.home) as connection:
            service, transactions, store = service_for_connection(connection)
            with transactions.transaction() as scope:
                failure = service.get_failure(failure_id)
                if failure is None:
                    raise KeyError(failure_id)
                previous = store.request(request_id)
                action = (
                    previous.action
                    if previous is not None
                    else next((a for a in failure.actions if a.action_id == action_id), None)
                )
                if action is None:
                    raise OperationalFailureConflict("recovery action is no longer available")
                claim = service.request_recovery(
                    failure_id=failure_id,
                    expected_revision=expected_revision,
                    action_id=action_id,
                    request_id=request_id,
                    operation_id=action.target_id,
                    scope=scope,
                )
            if not claim.claimed:
                if claim.request.status not in ("pending", "outcome_unknown"):
                    return _outcome(store.get(failure_id))
                try:
                    resolves, evidence = self._inspect(connection, failure, claim.request.action)
                except Exception:
                    resolves = False
                if not resolves:
                    return _outcome(store.get(failure_id))
                # A repeated command only reads the original owner's proof. It
                # never repeats a dispatch, even after a crash or lost response.
                return self._record_result(
                    connection,
                    service,
                    transactions,
                    store,
                    claim.request,
                    status="succeeded",
                    resolves=True,
                    evidence=evidence,
                    reconciles=True,
                )
            dispatched = False
            try:
                self._admit(connection, action)
                dispatched = True
                status, resolves, evidence = self._execute(connection, failure, action)
            except Exception:
                # Never invent no-effect after entering an owner. A failed
                # admission, however, performed no recovery dispatch.
                status = "outcome_unknown" if dispatched else "failed"
                resolves, evidence = False, failure.evidence
            return self._record_result(
                connection,
                service,
                transactions,
                store,
                claim.request,
                status=status,
                resolves=resolves,
                evidence=evidence,
            )

    def _record_result(
        self,
        connection,
        service,
        transactions,
        store,
        request,
        *,
        status,
        resolves,
        evidence,
        reconciles=False,
    ):
        with transactions.transaction() as scope:
            latest = store.request(request.request_id)
            failure = store.get(request.failure_id)
            if latest != request or failure.last_request.request_id != request.request_id:
                # Another inspection or the original dispatch already recorded
                # its result. Return the same receipt for surface event-id deduplication.
                return _outcome(failure)
            if resolves and request.action.action_id in (
                "retry_indexing",
                "check_indexing_outcome",
                "rebuild_index",
            ):
                from .relevance import indexing_resolution_is_current

                resolves = indexing_resolution_is_current(connection, request.action, evidence)
            current = service.record_recovery_result(
                request_id=request.request_id,
                status=status,
                evidence=evidence,
                resolves=resolves,
                reconciles=reconciles,
                scope=scope,
            )
        return _outcome(current)


def _outcome(failure):
    resolved = not failure.active
    return RecoveryOutcome(failure, resolved, failure.event_id if resolved else None)
