"""Trusted HTTP projection of the kernel-owned operational envelope."""

from collections.abc import Callable
from datetime import UTC, datetime

from branespace.app.services.agents.tools.native.check_reporting import (
    check_status_context,
    is_cleared_check_warning,
    reconcile_compatibility_check_warnings,
)
from branespace.app.services.operational_failures.memory_revectorization import (
    MEMORY_NATIVE_CHECK_ACTION_ID,
    MEMORY_REVECTORIZATION_OPERATION,
    memory_native_step_action_is_current,
    memory_revectorization_status_context,
    reconcile_existing_memory_revectorization_failures,
)
from branespace.app.services.operational_failures.native_cleanup import (
    ACTIONS as CLEANUP_ACTIONS,
)
from branespace.app.services.operational_failures.native_cleanup import (
    OPERATION as CLEANUP_OPERATION,
)
from branespace.app.services.operational_failures.native_cleanup import (
    native_cleanup_action_is_current,
)
from branespace.app.services.operational_failures.query import reconcile_existing_query_failures
from branespace.app.services.operational_failures.recovery import OperationalRecovery
from branespace.app.services.operational_failures.reporting import (
    acknowledge_coverage,
    coverage_view,
)
from branespace.app.services.operational_failures.storage import (
    operational_storage,
)
from branespace.app.services.operational_failures.uncertainty import (
    reconcile_existing_tool_failures,
)
from branespace.data_layer.sqlite.operational_failures.reporting_health import (
    read_reporting_gap,
)
from branespace.kernel.domain.extensions.plugins import PluginLifecycleState
from branespace.kernel.domain.substrate.operational_failures import (
    OperationalFailureConflict,
    OperationalStatusUnavailable,
)
from branespace.kernel.services.status.reporting import history_digest as reporting_history_digest
from branespace.surfaces.http.features.operational.contracts import (
    OperationalNotFound,
    OperationalRequestConflict,
    OperationalUnavailable,
)

_DETAILS = {
    "authentication_failed": "The provider rejected authentication. Review its connection settings.",
    "access_denied": "The provider denied access to this operation.",
    "request_rejected": "The provider could not accept this request.",
    "resource_unavailable": "The selected resource is unavailable.",
    "rate_or_quota_limited": "The provider reported an account or request limit.",
    "provider_unavailable": "The provider is unavailable for this operation.",
    "timeout": "The provider did not confirm completion within the allowed time.",
    "transport_failed": "Communication with the provider failed.",
    "provider_failed": "The plugin could not complete this operation.",
    "operation_failed": "This operation could not be completed.",
    "response_invalid": "The plugin returned a result that could not be validated.",
    "plugin_unavailable": "This plugin is unavailable. Review its settings.",
    "permission_unavailable": "The required permission could not be verified.",
    "index_cleanup_required": (
        "An unused index still needs cleanup. Saved data and current indexing are unaffected."
    ),
    "index_cleanup_unconfirmed": (
        "Cleanup of an unused index could not be confirmed. Check its outcome before continuing. "
        "A database schema change will not be repeated automatically."
    ),
    "indexing_failed": "Related-item indexing failed. You can continue chatting.",
    "indexing_outcome_unknown": (
        "An indexing request has an unconfirmed outcome. It will not be repeated. "
        "You can continue chatting."
    ),
    "tool_outcome_unknown": (
        "The request may have reached the service. Its outcome is unconfirmed. "
        "It will not be repeated."
    ),
    "recovery_failed": "Recovery did not resolve this problem.",
    "recovery_unavailable": "Recovery is unavailable. Review the affected plugin's settings.",
    "outcome_unconfirmed": "The operation's outcome remains unconfirmed.",
    "memory_index_unconfirmed": (
        "The new index hasn’t been confirmed. Your current index is still in use."
    ),
    "memory_layout_table_unconfirmed": (
        "The new layout table hasn’t been confirmed. Your current index is still in use."
    ),
    "memory_layout_grant_unconfirmed": (
        "Access permissions for the new layout haven’t been confirmed. "
        "Your current index is still in use."
    ),
}
_LABELS = {
    "clean_unused_index": "Remove unused index",
    "check_index_cleanup": "Check index cleanup",
    "retry_indexing": "Retry indexing",
    "rebuild_index": "Discard unfinished index and rebuild…",
    "check_indexing_outcome": "Check indexing outcome",
    "check_request_outcome": "Check request outcome",
    "check_memory_native_step": "Check again",
    "finish_connection_setup": "Finish connection setup",
    "open_settings": "Open settings",
    "disable_plugin": "Disable plugin…",
}


def _binding_unavailable(action, owner, runtime, *, failure=None, memory_native_available=False):
    """Project retained binding metadata only; invocation still rechecks authority."""
    try:
        if action.action_id in CLEANUP_ACTIONS:
            available = native_cleanup_action_is_current(action, storage=owner.relevance_storage())
        elif action.action_id == MEMORY_NATIVE_CHECK_ACTION_ID:
            available = memory_native_available and memory_native_step_action_is_current(
                action, session=owner.session, failure=failure
            )
        elif action.action_id == "check_request_outcome":
            from branespace.app.services.operational_failures.uncertainty import (
                tool_recovery_binding,
            )

            binding = tool_recovery_binding(journal=owner.tools, action=action)
            current = tuple(
                (item.plugin_id, item.manifest_digest, item.runtime_artifact_revision)
                for item in runtime.activated_manifest_digests
                if item.plugin_id == action.plugin_id
            )
            available = current == (binding,)
        elif action.action_id in ("retry_indexing", "check_indexing_outcome", "rebuild_index"):
            record = owner.relevance_storage().projections.get(action.target_id)
            available = record is not None and record.authorization_digest == action.binding_id
            if available:
                payload = record.authorization.payload
                available = any(
                    facet.provider_id == payload["provider_id"]
                    and facet.provider_plugin_id == action.plugin_id
                    and (
                        action.action_id == "rebuild_index"
                        or facet.provider_artifact_digest
                        == payload["provider_runtime_artifact_digest"]
                    )
                    for facet in runtime.relevance_provider_runtime_facets
                )
        else:
            available = False
        if available:
            return None
    except Exception:
        pass
    return "The original recovery binding is unavailable or has changed. Review plugin settings."


def _observation_detail(operation, diagnostic_code, outcome):
    if operation == MEMORY_REVECTORIZATION_OPERATION:
        if diagnostic_code in (
            "memory_index_unconfirmed",
            "memory_layout_table_unconfirmed",
            "memory_layout_grant_unconfirmed",
        ):
            return _DETAILS[diagnostic_code]
        if outcome == "outcome_unknown":
            return (
                "An embedding step ended without a confirmed result, so this rebuild is paused "
                "to avoid repeating model work. Open the affected collection to cancel it and "
                "start a fresh rebuild."
            )
        return (
            "A Memory collection rebuild could not complete. Open the affected collection to "
            "review its status."
        )
    if diagnostic_code == "operation_failed" and outcome == "outcome_unknown":
        if operation == "model.embed":
            return (
                "Core could not confirm whether the model produced an embedding for this request."
            )
        return "Core could not confirm whether the provider completed this request."
    return _DETAILS[diagnostic_code]


def _failure_view(
    failure,
    *,
    owner,
    mounted_runtime,
    lifecycle,
    memory_native_available=False,
):
    runtime = None if mounted_runtime is None else mounted_runtime.loading_result
    mounted = runtime is not None and runtime.active_capabilities.has_plugin(failure.plugin_id)
    if mounted:
        try:
            owner.require_runtime_history(mounted_runtime)
        except OperationalStatusUnavailable:
            mounted = False
    unavailable = None
    if lifecycle is None:
        unavailable = "This plugin is no longer installed. Its history remains available."
    elif lifecycle.state == PluginLifecycleState.DISABLED:
        unavailable = "This plugin is currently disabled."
    elif lifecycle.state != PluginLifecycleState.ENABLED:
        unavailable = "This plugin is installed and has not been enabled."
    elif not mounted:
        unavailable = "This plugin is not available in the current runtime."
    if failure.operation == CLEANUP_OPERATION:
        # This registered infrastructure contract has no feature-plugin lifecycle.
        # Availability is projected from its exact canonical target below.
        unavailable = None
    request = failure.last_request
    pending = request is not None and request.status == "pending"
    unknown = failure.outcome == "outcome_unknown"
    pending_recovery = (
        {
            "request_id": request.request_id,
            "action_id": request.action.action_id,
            "expected_revision": request.expected_revision,
        }
        if failure.active
        and request is not None
        and request.status in ("pending", "outcome_unknown")
        else None
    )
    query = failure.operation == "relevance.query"
    detail = (
        "A related-item query ended without a confirmed outcome. It has not been repeated. You can continue chatting."
        if query and unknown
        else "A related-item query could not complete. You can continue chatting."
        if query
        else _observation_detail(failure.operation, failure.diagnostic_code, failure.outcome)
    )
    check = check_status_context(owner.session, failure)
    memory_rebuild = memory_revectorization_status_context(owner.session, failure)
    is_memory_rebuild = failure.operation == MEMORY_REVECTORIZATION_OPERATION
    choose_model = (
        check is not None and failure.diagnostic_code == "resource_unavailable" and not unknown
    )
    if choose_model:
        detail = (
            "The provider reported that the requested resource was unavailable during this check. "
            "You can choose another model in Tools & connections."
        )
    if request is not None and request.status == "failed":
        detail += " The latest recovery attempt failed; the problem remains active."
    elif request is not None and request.status == "inconclusive":
        detail += " The latest check found no confirmed resolution."
    if unavailable:
        detail += " " + unavailable
    actions = []
    for action in failure.actions:
        action_unavailable = unavailable or _binding_unavailable(
            action,
            owner,
            runtime,
            failure=failure,
            memory_native_available=memory_native_available,
        )
        actions.append(
            {
                "id": action.action_id,
                "label": _LABELS[action.label_key],
                "kind": "command",
                "available": action_unavailable is None
                and not pending
                and (not unknown or action.mode in {"reconcile", "abandon"}),
                "unavailable_reason": action_unavailable
                or (
                    "Recovery is already in progress."
                    if pending
                    else (
                        "Check the unconfirmed outcome before retrying."
                        if unknown and action.mode not in {"reconcile", "abandon"}
                        else None
                    )
                ),
            }
        )
    navigation = ()
    if lifecycle is not None:
        if lifecycle.state == PluginLifecycleState.ENABLED and mounted:
            navigation = (
                ("settings", "Open settings", "settings"),
                ("plugin", "Disable plugin…", "plugin"),
            )
        else:
            navigation = (("view_plugin", "View plugin", "plugin"),)
    if choose_model:
        navigation = (("open_profiles", "Open profiles", "settings"), *navigation[:1])
    elif memory_rebuild is not None and unavailable is None:
        navigation = (
            ("open_memory_collection", "Open Memory collection", "settings"),
            *navigation,
        )
    actions.extend(
        {
            "id": action_id,
            "label": label,
            "kind": kind,
            "available": True,
            "unavailable_reason": None,
        }
        for action_id, label, kind in navigation
    )
    cleanup = failure.operation == CLEANUP_OPERATION
    indexing = failure.operation == "relevance.projection.host_local.v1"
    view = {
        "id": failure.failure_id,
        "revision": failure.revision,
        "status": "resolved"
        if not failure.active
        else ("recovering" if pending else "outcome_unknown" if unknown else "unresolved"),
        "plugin_id": failure.plugin_id,
        "operation": failure.operation,
        "scope_label": check[1]
        if check
        else f"Memory collection · {memory_rebuild.scope_id}"
        if memory_rebuild
        else "Memory collection"
        if is_memory_rebuild
        else "Index storage"
        if cleanup
        else "Related items"
        if indexing or query
        else "Affected operation",
        "title": f"{check[0]} compatibility check"
        if check
        else "Memory collection index unconfirmed"
        if is_memory_rebuild and failure.diagnostic_code == "memory_index_unconfirmed"
        else "Memory collection layout unconfirmed"
        if is_memory_rebuild and failure.diagnostic_code == "memory_layout_table_unconfirmed"
        else "Memory collection permissions unconfirmed"
        if is_memory_rebuild and failure.diagnostic_code == "memory_layout_grant_unconfirmed"
        else "Memory collection rebuild paused"
        if is_memory_rebuild and unknown
        else "Memory collection rebuild unavailable"
        if is_memory_rebuild
        else "Unused index cleanup needs attention"
        if cleanup
        else "Related-item query outcome unconfirmed"
        if query and unknown
        else "Related-item query unavailable"
        if query
        else "Related items unavailable"
        if indexing
        else "Embedding request unconfirmed"
        if failure.operation == "model.embed" and unknown
        else ("Request outcome unconfirmed" if unknown else "Operation unavailable"),
        "detail": detail,
        "first_observed_at": failure.first_observed_at,
        "last_observed_at": failure.last_observed_at,
        "actions": actions if failure.active else [],
        "pending_recovery": pending_recovery,
    }
    if memory_rebuild is not None:
        view["navigation_target"] = {
            "kind": "memory_collection",
            "provider_id": memory_rebuild.provider_id,
            "scope_id": memory_rebuild.scope_id,
            "job_id": memory_rebuild.job_id,
        }
    return view


def _history_item(event, session):
    payload = event.payload
    kind = event.event_type.rsplit(".", 1)[-1]
    request = payload.get("request")
    if kind == "observed":
        observation = payload["observation"]
        detail = _observation_detail(
            observation["operation"],
            observation["diagnostic_code"],
            observation.get("outcome", "failed"),
        )
    elif kind == "resolved" and is_cleared_check_warning(session, event):
        detail = "The editor check finished with a rejection. Its warning was cleared using the saved result."
    elif kind == "resolved" or (request is not None and request["resolution_applied"]):
        detail = "The issue was resolved with recovery evidence. Original operation outcomes remain in history."
    elif kind == "recovery_requested":
        detail = _LABELS[request["action"]["label_key"]] + " requested."
    elif kind == "recovery_options_updated":
        detail = "Available recovery actions were updated. The original outcome is unchanged."
    else:
        detail = {
            "failed": "Recovery failed. The original problem remains active.",
            "outcome_unknown": "Recovery outcome is unconfirmed. It will not be repeated.",
            "inconclusive": "No confirmed resolution is available.",
            "succeeded": "Recovery completed; this issue still needs attention.",
        }[request["status"]]
    return {"id": event.id, "timestamp": event.created_at, "kind": kind, "detail": detail}


def _reconcile_existing_failures(provider, history, *, app_home=None):
    for reconcile in (
        reconcile_existing_tool_failures,
        reconcile_existing_query_failures,
        reconcile_compatibility_check_warnings,
    ):
        reconcile(storage_provider=provider, expected_history=history)
    reconcile_existing_memory_revectorization_failures(
        storage_provider=provider,
        expected_history=history,
        app_home=app_home,
    )


class AppOperationalEndpoint:
    def __init__(
        self,
        *,
        app_home,
        mounted_runtime=None,
        plugin_source_roots=(),
        maintenance_service=None,
        memory_native_vector_layouts=None,
        memory_wake_worker=None,
        reporting_complete: Callable[[], object] | None = None,
        storage_provider,
        expected_history=None,
    ):
        self.home = app_home
        self.mounted = mounted_runtime
        self._reporting_complete = reporting_complete
        self._provider = storage_provider
        self._history = expected_history
        self._memory_native_available = memory_native_vector_layouts is not None
        # Reconcile retained tool/query facts and audit once before this host starts
        # work, outside status reads. Failure must not block unrelated Core work.
        self._projection_audit_failed = False
        try:
            with self._storage(readonly=True) as owner:
                self._history = owner.history
            _reconcile_existing_failures(self._provider, self._history, app_home=self.home)
            with self._storage(readonly=True) as owner, owner.snapshot():
                owner.store.audit()
        except Exception:
            self._projection_audit_failed = True
        self.recovery = OperationalRecovery(
            home=app_home,
            mounted_runtime=mounted_runtime,
            plugin_source_roots=plugin_source_roots,
            maintenance_service=maintenance_service,
            memory_native_vector_layouts=memory_native_vector_layouts,
            memory_wake_worker=memory_wake_worker,
            storage_provider=self._provider,
            expected_history=self._history,
        )

    def _storage(self, *, readonly=False):
        return operational_storage(
            provider=self._provider, readonly=readonly, expected_history=self._history
        )

    def status(self, *, after="", limit=50):
        if self._projection_audit_failed:
            raise OperationalUnavailable(reason="operational_startup_check_failed")
        revision = self._reporting_revision()
        gap = read_reporting_gap(self.home)
        with self._storage(readonly=True) as owner, owner.snapshot():
            store = owner.store
            store.require_ready()
            total = store.active_count()
            failures = store.list_active(limit=limit, after=after)
            more = bool(failures) and bool(
                store.list_active(limit=1, after=failures[-1].failure_id)
            )
            lifecycles = {}
            for failure in failures:
                if failure.plugin_id not in lifecycles:
                    lifecycles[failure.plugin_id] = owner.lifecycle.get(failure.plugin_id)
            result = {
                "mode": "alternate" if total else "normal",
                "unresolved_count": total,
                "projection": {
                    "history_id": reporting_history_digest(owner.history),
                    "revision": store.projection_revision(),
                },
                "observed_at": datetime.now(UTC).isoformat(),
                "failures": [
                    _failure_view(
                        f,
                        owner=owner,
                        mounted_runtime=self.mounted,
                        lifecycle=lifecycles[f.plugin_id],
                        memory_native_available=self._memory_native_available,
                    )
                    for f in failures
                ],
                "next_cursor": failures[-1].failure_id if more else None,
            }
            coverage = coverage_view(owner, gap)
            if coverage is not None:
                result["reporting_coverage"] = coverage
                if not coverage["acknowledged"]:
                    result["mode"] = "incomplete"
            if self._reporting_revision() != revision or read_reporting_gap(self.home) != gap:
                raise OperationalStatusUnavailable(
                    "operational reporting changed during inspection"
                )
            return result

    def _reporting_revision(self):
        try:
            return None if self._reporting_complete is None else self._reporting_complete()
        except OperationalStatusUnavailable:
            raise OperationalUnavailable(reason="operational_reporting_pending") from None

    def acknowledge_reporting_gap(self, *, gap_id, history_digest):
        gap = read_reporting_gap(self.home)
        if (
            gap is None
            or gap.identity != gap_id
            or reporting_history_digest(self._history) != history_digest
        ):
            raise OperationalRequestConflict
        try:
            # These existing owners inspect retained facts, never dispatch work.
            _reconcile_existing_failures(self._provider, self._history, app_home=self.home)
            with self._storage() as owner:
                acknowledge_coverage(
                    owner,
                    home=self.home,
                    gap_id=gap_id,
                    expected_history_digest=history_digest,
                    check_current=self._reporting_revision,
                )
            self._projection_audit_failed = False
        except OperationalFailureConflict:
            raise OperationalRequestConflict from None
        return self.status()

    def history(self, *, failure_id, after="", limit=50):
        with self._storage(readonly=True) as owner, owner.snapshot():
            store = owner.store
            store.require_ready()
            if store.get(failure_id) is None:
                raise OperationalNotFound
            events = store.history(failure_id, limit=limit, after=int(after or "0"))
            more = bool(events) and bool(
                store.history(failure_id, limit=1, after=events[-1].sequence)
            )
            return {
                "items": [_history_item(event, owner.session) for event in events],
                "next_cursor": str(events[-1].sequence) if more else None,
            }

    def recover(self, *, failure_id, action_id, expected_revision, request_id):
        try:
            outcome = self.recovery.recover(
                failure_id=failure_id,
                action_id=action_id,
                expected_revision=expected_revision,
                request_id=request_id,
            )
        except OperationalFailureConflict:
            raise OperationalRequestConflict from None
        except KeyError:
            raise OperationalNotFound from None
        with self._storage(readonly=True) as owner, owner.snapshot():
            view = _failure_view(
                outcome.failure,
                owner=owner,
                mounted_runtime=self.mounted,
                lifecycle=owner.lifecycle.get(outcome.failure.plugin_id),
                memory_native_available=self._memory_native_available,
            )
        return {
            "failure": view,
            "resolved": outcome.resolved,
            "resolution_event_id": outcome.resolution_event_id,
            "detail": "Recovery completed." if outcome.resolved else view["detail"],
        }
