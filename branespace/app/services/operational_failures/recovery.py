"""Explicit recovery admission; operation owners retain every effect fence."""

from branespace.app.services.governance.permissions.decision_queries import (
    decide_registered_permission,
)
from branespace.bootstrap.home.paths import resolve_home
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

from .dtos import RecoveryOutcome
from .memory_revectorization import (
    MEMORY_NATIVE_CHECK_ACTION_ID,
    execute_memory_native_step_check,
    inspect_memory_native_step_recovery,
    is_memory_native_check_inflight,
    memory_native_step_resolution_is_current,
    preflight_memory_native_step_check,
    resolve_memory_revectorization_failure_if_terminal,
    track_inflight_memory_native_check,
)
from .native_cleanup import ACTIONS as CLEANUP_ACTIONS
from .native_cleanup import CAPABILITY as CLEANUP_CAPABILITY
from .storage import operational_storage

_CALLER = "kernel.operational.operator"
_OWNER = "kernel.operational.recovery"
_INSPECT = "operational.recovery.inspect.v1"
_INDEX = "operational.recovery.indexing.v1"
_ACTIONS = {
    "clean_unused_index": (CLEANUP_CAPABILITY, "abandon"),
    "check_index_cleanup": (_INSPECT, "reconcile"),
    "retry_indexing": (_INDEX, "retry"),
    "rebuild_index": (_INDEX, "abandon"),
    "check_indexing_outcome": (_INSPECT, "reconcile"),
    "check_request_outcome": (_INSPECT, "reconcile"),
    MEMORY_NATIVE_CHECK_ACTION_ID: (_INSPECT, "reconcile"),
}


class OperationalRecovery:
    def __init__(
        self,
        *,
        home,
        mounted_runtime,
        plugin_source_roots=(),
        maintenance_service=None,
        memory_native_vector_layouts=None,
        memory_wake_worker=None,
        storage_provider,
        expected_history=None,
    ):
        self.home = resolve_home(home)
        self.mounted = mounted_runtime
        self.roots = tuple(plugin_source_roots)
        self.maintenance = maintenance_service
        self.memory_native_vector_layouts = memory_native_vector_layouts
        self.memory_wake_worker = memory_wake_worker
        self.provider = storage_provider
        self.history = expected_history
        self.registry = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=(
                ActivePluginDescriptor(_CALLER, (_INSPECT, _INDEX, CLEANUP_CAPABILITY)),
                ActivePluginDescriptor(_OWNER),
            ),
            providers=(
                ActiveCapabilityProviderDescriptor(
                    _OWNER + ".index_cleanup", _OWNER, CLEANUP_CAPABILITY, RiskClass.HIGH
                ),
                ActiveCapabilityProviderDescriptor(
                    _OWNER + ".inspect", _OWNER, _INSPECT, RiskClass.LOW
                ),
                ActiveCapabilityProviderDescriptor(
                    _OWNER + ".indexing", _OWNER, _INDEX, RiskClass.HIGH
                ),
            ),
        )
        self.registry.seal()

    def require_current_plugin(self, owner, plugin_id):
        from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
            _require_mounted_runtime_current,
        )

        lifecycle = owner.lifecycle.get(plugin_id)
        if lifecycle is None or lifecycle.state.value != "enabled" or self.mounted is None:
            raise OperationalStatusUnavailable("recovery plugin is unavailable")
        owner.require_runtime_history(self.mounted)
        return _require_mounted_runtime_current(
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.mounted,
            selected_plugin_ids=(plugin_id,),
        )

    def _require_maintenance_owner(self, owner):
        maintenance = self.maintenance
        if (
            maintenance is None
            or resolve_home(maintenance.app_home) != self.home
            or maintenance._storage.history != owner.history
            or (maintenance._storage.provider is None) != (owner.session is None)
        ):
            raise OperationalStatusUnavailable("indexing recovery owner changed")

    def _admit(self, owner, action):
        self._require_registered_action(action)
        runtime = (
            None
            if action.action_id in CLEANUP_ACTIONS
            else self.require_current_plugin(owner, action.plugin_id)
        )
        descriptor = self.registry.descriptor_for(action.capability_id)
        grants = ()
        if action.action_id in CLEANUP_ACTIONS:
            from .native_cleanup import preflight_native_cleanup

            self._require_maintenance_owner(owner)
            preflight_native_cleanup(self.maintenance, action)
            if action.capability_id == CLEANUP_CAPABILITY:
                grants = (PermissionGrant(_CALLER, CLEANUP_CAPABILITY, descriptor.risk_class),)
        elif action.action_id in ("retry_indexing", "check_indexing_outcome", "rebuild_index"):
            from .relevance import preflight_indexing_action

            self._require_maintenance_owner(owner)
            # The owner proves exact target custody. Rebuild authority permits only
            # retiring the unfinished index; successor work needs normal grants.
            # The owner rechecks currentness before every effect.
            preflight_indexing_action(self.maintenance, action)
            if action.capability_id == _INDEX:
                grants = (PermissionGrant(_CALLER, _INDEX, descriptor.risk_class),)
        elif action.action_id == MEMORY_NATIVE_CHECK_ACTION_ID and action.capability_id == _INSPECT:
            preflight_memory_native_step_check(
                owner,
                action,
                native_vector_layouts=self.memory_native_vector_layouts,
            )
        elif action.action_id == "check_request_outcome" and action.capability_id == _INSPECT:
            from .uncertainty import tool_recovery_binding

            binding = tool_recovery_binding(journal=owner.tools, action=action)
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

    def _inspect(self, history, failure, action, *, owner=None, scope=None):
        cleanup = action.action_id in CLEANUP_ACTIONS
        indexing = action.action_id in ("retry_indexing", "check_indexing_outcome", "rebuild_index")
        if scope is not None:
            # Only local tool-ledger inspection may borrow the result writer.
            if indexing or cleanup or owner is None or owner.history != history:
                raise OperationalStatusUnavailable("indexing inspection requires detached custody")
            owner.transactions.require_active(scope)
            self._admit(owner, action)
            from .uncertainty import inspect_tool_outcome

            return inspect_tool_outcome(journal=owner.tools, failure=failure, action=action)
        with (
            operational_storage(
                provider=self.provider,
                readonly=True,
                expected_history=history,
            ) as selected,
            selected.snapshot(),
        ):
            self._require_registered_action(action)
            if not cleanup:
                self.require_current_plugin(selected, action.plugin_id)
            decision = decide_registered_permission(
                active_capabilities=self.registry, request=PermissionRequest(_CALLER, _INSPECT)
            )
            if not decision.allowed:
                raise OperationalStatusUnavailable("recovery inspection is unavailable")
            if indexing or cleanup:
                self._require_maintenance_owner(selected)
            else:
                self._admit(selected, action)
                from .uncertainty import inspect_tool_outcome

                return inspect_tool_outcome(journal=selected.tools, failure=failure, action=action)
        # Receipt recovery can write through its selected owner. The admission
        # reader is closed before entering that owner; no DB lease crosses it.
        if cleanup:
            from .native_cleanup import inspect_native_cleanup

            return inspect_native_cleanup(self.maintenance, failure, action)
        from .relevance import inspect_indexing_recovery

        return inspect_indexing_recovery(self.maintenance, failure, action)

    def _execute(self, history, failure, action):
        # Admission verified the maintenance owner against this exact history.
        # Its own effect boundaries independently recheck target and authority.
        if action.action_id in CLEANUP_ACTIONS:
            from .native_cleanup import execute_native_cleanup

            return execute_native_cleanup(self.maintenance, failure, action)
        if action.action_id in ("retry_indexing", "check_indexing_outcome", "rebuild_index"):
            from .relevance import execute_indexing_action

            return execute_indexing_action(self.maintenance, failure, action)
        if action.action_id == MEMORY_NATIVE_CHECK_ACTION_ID:
            return execute_memory_native_step_check(
                app_home=self.home,
                storage_provider=self.provider,
                expected_history=history,
                native_vector_layouts=self.memory_native_vector_layouts,
                failure=failure,
                action=action,
            )
        resolved, evidence = self._inspect(history, failure, action)
        return ("succeeded" if resolved else "inconclusive", resolved, evidence)

    def _wake_memory_revectorization(self, job_id):
        worker = self.memory_wake_worker
        if worker is None:
            return
        submit = getattr(worker, "submit_wake_threadsafe", None) or getattr(
            worker, "submit_wake", None
        )
        if callable(submit):
            try:
                submit(job_id=job_id)
            except Exception:
                return

    def recover(self, *, failure_id, action_id, expected_revision, request_id):
        with operational_storage(provider=self.provider, expected_history=self.history) as owner:
            history, service, transactions, store = (
                owner.history,
                owner.service,
                owner.transactions,
                owner.store,
            )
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
                if action.action_id in CLEANUP_ACTIONS or action.action_id in (
                    "retry_indexing",
                    "check_indexing_outcome",
                    "rebuild_index",
                ):
                    self._require_maintenance_owner(owner)
                    owner.relevance_storage(scope=scope)
                claim = service.request_recovery(
                    failure_id=failure_id,
                    expected_revision=expected_revision,
                    action_id=action_id,
                    request_id=request_id,
                    operation_id=action.target_id,
                    scope=scope,
                )
        # Confirmed claim cleanup precedes admission or owner entry. Retained
        # values are immutable operation identity and facts, never a DB owner.
        if not claim.claimed:
            if claim.request.status not in ("pending", "outcome_unknown"):
                return self._current_outcome(history, failure_id)
            if claim.request.action.action_id == MEMORY_NATIVE_CHECK_ACTION_ID:
                if is_memory_native_check_inflight(claim.request.request_id):
                    return self._current_outcome(history, failure_id)
                try:
                    with (
                        operational_storage(
                            provider=self.provider,
                            readonly=True,
                            expected_history=history,
                        ) as selected,
                        selected.snapshot(),
                    ):
                        self._require_registered_action(claim.request.action)
                        self.require_current_plugin(selected, claim.request.action.plugin_id)
                        decision = decide_registered_permission(
                            active_capabilities=self.registry,
                            request=PermissionRequest(_CALLER, _INSPECT),
                        )
                        if not decision.allowed:
                            raise OperationalStatusUnavailable("recovery inspection is unavailable")
                    status, resolves, evidence = inspect_memory_native_step_recovery(
                        app_home=self.home,
                        storage_provider=self.provider,
                        expected_history=history,
                        native_vector_layouts=self.memory_native_vector_layouts,
                        failure=failure,
                        action=claim.request.action,
                        request_status=claim.request.status,
                    )
                except Exception:
                    return self._current_outcome(history, failure_id)
                if resolves:
                    outcome = self._save_result(
                        history,
                        claim.request,
                        status="succeeded",
                        resolves=True,
                        evidence=evidence,
                        reconciles=True,
                    )
                    if outcome.resolved:
                        self._wake_memory_revectorization(claim.request.action.target_id)
                    return outcome
                if status == "terminal" and claim.request.status in (
                    "pending",
                    "outcome_unknown",
                ):
                    resolve_memory_revectorization_failure_if_terminal(
                        app_home=self.home,
                        storage_provider=self.provider,
                        job_id=claim.request.action.target_id,
                        expected_history=history,
                    )
                    return self._current_outcome(history, failure_id)
                if claim.request.status == "pending" and status in ("inconclusive", "failed"):
                    return self._save_result(
                        history,
                        claim.request,
                        status=status,
                        resolves=False,
                        evidence=failure.evidence,
                    )
                return self._current_outcome(history, failure_id)
            try:
                resolves, evidence = self._inspect(history, failure, claim.request.action)
            except Exception:
                resolves = False
            if not resolves:
                return self._current_outcome(history, failure_id)
            # A repeated command only reads the original owner's proof. It
            # never repeats a dispatch, even after a crash or lost response.
            return self._save_result(
                history,
                claim.request,
                status="succeeded",
                resolves=True,
                evidence=evidence,
                reconciles=True,
            )
        if action.action_id == MEMORY_NATIVE_CHECK_ACTION_ID:
            with track_inflight_memory_native_check(claim.request.request_id):
                dispatched = False
                try:
                    with (
                        operational_storage(
                            provider=self.provider,
                            readonly=True,
                            expected_history=history,
                        ) as selected,
                        selected.snapshot(),
                    ):
                        self._admit(selected, action)
                    dispatched = True
                    status, resolves, evidence = self._execute(history, failure, action)
                except Exception:
                    status = "outcome_unknown" if dispatched else "failed"
                    resolves, evidence = False, failure.evidence
                outcome = self._save_result(
                    history, claim.request, status=status, resolves=resolves, evidence=evidence
                )
            if outcome.resolved:
                self._wake_memory_revectorization(action.target_id)
                return outcome
            resolved_terminal = resolve_memory_revectorization_failure_if_terminal(
                app_home=self.home,
                storage_provider=self.provider,
                job_id=action.target_id,
                expected_history=history,
            )
            if resolved_terminal is not None:
                return self._current_outcome(history, failure_id)
            return outcome
        dispatched = False
        try:
            with (
                operational_storage(
                    provider=self.provider,
                    readonly=True,
                    expected_history=history,
                ) as selected,
                selected.snapshot(),
            ):
                self._admit(selected, action)
            dispatched = True
            status, resolves, evidence = self._execute(history, failure, action)
        except Exception:
            # Never invent no-effect after entering an owner. A failed
            # admission, however, performed no recovery dispatch.
            status = "outcome_unknown" if dispatched else "failed"
            resolves, evidence = False, failure.evidence
        return self._save_result(
            history, claim.request, status=status, resolves=resolves, evidence=evidence
        )

    def _current_outcome(self, history, failure_id):
        with (
            operational_storage(
                provider=self.provider,
                readonly=True,
                expected_history=history,
            ) as owner,
            owner.snapshot(),
        ):
            return _outcome(owner.store.get(failure_id))

    def _save_result(self, history, request, **values):
        with operational_storage(provider=self.provider, expected_history=history) as owner:
            return self._record_result(
                owner, owner.service, owner.transactions, owner.store, request, **values
            )

    def _record_result(
        self,
        owner,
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

                resolves = indexing_resolution_is_current(
                    request.action, evidence, storage=owner.relevance_storage(scope=scope)
                )
            elif resolves and request.action.action_id in CLEANUP_ACTIONS:
                from .native_cleanup import native_cleanup_resolution_is_current

                resolves = native_cleanup_resolution_is_current(
                    request.action, evidence, storage=owner.relevance_storage(scope=scope)
                )
            elif resolves and request.action.action_id == MEMORY_NATIVE_CHECK_ACTION_ID:
                resolves = memory_native_step_resolution_is_current(
                    request.action,
                    evidence,
                    failure=failure,
                    session=owner.session,
                    expected_history_payload=owner.history.to_payload(),
                )
            elif resolves and request.action.action_id == "check_request_outcome":
                try:
                    current_proof, current_evidence = self._inspect(
                        owner.history, failure, request.action, owner=owner, scope=scope
                    )
                    resolves = current_proof and current_evidence == evidence
                except Exception:
                    # Settlement is retained, but disabled/replaced authority
                    # cannot clear the incident using an earlier inspection.
                    resolves = False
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
