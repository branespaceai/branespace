"""Trusted HTTP projection of the kernel-owned operational envelope."""

from collections.abc import Callable
from datetime import UTC, datetime

from branespace.app.services.operational_failures.commands import operational_connection
from branespace.app.services.operational_failures.query import reconcile_existing_query_failures
from branespace.app.services.operational_failures.recovery import OperationalRecovery
from branespace.app.services.operational_failures.uncertainty import (
    reconcile_existing_tool_failures,
)
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.operational_failures.reporting_health import (
    require_reporting_complete,
)
from branespace.data_layer.sqlite.operational_failures.store import SQLiteOperationalFailureStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.substrate.operational_failures import (
    OperationalFailureConflict,
    OperationalStatusUnavailable,
)
from branespace.surfaces.http.features.operational.contracts import (
    OperationalNotFound,
    OperationalRequestConflict,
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
}
_LABELS = {
    "retry_indexing": "Retry indexing",
    "rebuild_index": "Discard unfinished index and rebuild…",
    "check_indexing_outcome": "Check indexing outcome",
    "check_request_outcome": "Check request outcome",
    "finish_connection_setup": "Finish connection setup",
    "open_settings": "Open settings",
    "disable_plugin": "Disable plugin…",
}


def _binding_unavailable(action, connection, runtime):
    """Project retained binding metadata only; invocation still rechecks authority."""
    try:
        if action.action_id == "check_request_outcome":
            from branespace.app.services.operational_failures.uncertainty import (
                tool_recovery_binding,
            )

            binding = tool_recovery_binding(connection=connection, action=action)
            current = tuple(
                (item.plugin_id, item.manifest_digest, item.runtime_artifact_revision)
                for item in runtime.activated_manifest_digests
                if item.plugin_id == action.plugin_id
            )
            available = current == (binding,)
        elif action.action_id in ("retry_indexing", "check_indexing_outcome", "rebuild_index"):
            from branespace.data_layer.sqlite.relevance.projections.store import (
                SQLiteRelevanceHostProjectionCoordinationStore,
            )

            record = SQLiteRelevanceHostProjectionCoordinationStore(connection).get(
                action.target_id
            )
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


def _failure_view(failure, *, connection, mounted_runtime):
    lifecycle = SQLitePluginLifecycleStore(connection).get(failure.plugin_id)
    runtime = None if mounted_runtime is None else mounted_runtime.loading_result
    mounted = runtime is not None and runtime.active_capabilities.has_plugin(failure.plugin_id)
    unavailable = None
    if lifecycle is None:
        unavailable = "This plugin is no longer installed. Its history remains available."
    elif lifecycle.state.value != "enabled":
        unavailable = "This plugin is disabled. Review its settings before recovery."
    elif not mounted:
        unavailable = "This plugin is not available in the current runtime."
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
        else _DETAILS[failure.diagnostic_code]
    )
    if request is not None and request.status == "failed":
        detail += " The latest recovery attempt failed; the problem remains active."
    elif request is not None and request.status == "inconclusive":
        detail += " The latest check found no confirmed resolution."
    if unavailable:
        detail += " " + unavailable
    actions = []
    for action in failure.actions:
        action_unavailable = unavailable or _binding_unavailable(action, connection, runtime)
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
    if lifecycle is not None:
        actions.extend(
            (
                {
                    "id": "settings",
                    "label": "Open settings",
                    "kind": "settings",
                    "available": True,
                    "unavailable_reason": None,
                },
                {
                    "id": "plugin",
                    "label": "Disable plugin…",
                    "kind": "plugin",
                    "available": lifecycle.state.value == "enabled",
                    "unavailable_reason": None,
                },
            )
        )
    indexing = failure.operation == "relevance.projection.host_local.v1"
    return {
        "id": failure.failure_id,
        "revision": failure.revision,
        "status": "resolved"
        if not failure.active
        else ("recovering" if pending else "outcome_unknown" if unknown else "unresolved"),
        "plugin_id": failure.plugin_id,
        "operation": failure.operation,
        "scope_label": "Related items" if indexing or query else "Affected operation",
        "title": "Related-item query outcome unconfirmed"
        if query and unknown
        else "Related-item query unavailable"
        if query
        else "Related items unavailable"
        if indexing
        else ("Request outcome unconfirmed" if unknown else "Operation unavailable"),
        "detail": detail,
        "first_observed_at": failure.first_observed_at,
        "last_observed_at": failure.last_observed_at,
        "actions": actions if failure.active else [],
        "pending_recovery": pending_recovery,
    }


def _history_item(event):
    payload = event.payload
    kind = event.event_type.rsplit(".", 1)[-1]
    request = payload.get("request")
    if kind == "observed":
        detail = _DETAILS[payload["observation"]["diagnostic_code"]]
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
            "succeeded": "Recovery completed, but newer failure evidence still requires attention.",
        }[request["status"]]
    return {"id": event.id, "timestamp": event.created_at, "kind": kind, "detail": detail}


class AppOperationalEndpoint:
    def __init__(
        self,
        *,
        app_home,
        mounted_runtime=None,
        plugin_source_roots=(),
        maintenance_service=None,
        reporting_complete: Callable[[], object] | None = None,
    ):
        self.home = app_home
        self.mounted = mounted_runtime
        self._reporting_complete = reporting_complete
        # Reconcile retained tool/query facts and audit once before this host starts
        # work, outside status reads. Failure must not block unrelated Core work.
        self._projection_audit_failed = False
        try:
            reconcile_existing_tool_failures(self.home)
            reconcile_existing_query_failures(self.home)
            with (
                operational_connection(self.home, readonly=True) as connection,
                sqlite_read_snapshot(connection),
            ):
                SQLiteOperationalFailureStore(connection).audit()
        except Exception:
            self._projection_audit_failed = True
        self.recovery = OperationalRecovery(
            home=app_home,
            mounted_runtime=mounted_runtime,
            plugin_source_roots=plugin_source_roots,
            maintenance_service=maintenance_service,
        )

    def status(self, *, after="", limit=50):
        if self._projection_audit_failed:
            raise OperationalStatusUnavailable("operational status projection is incomplete")
        require_reporting_complete(self.home)
        revision = None if self._reporting_complete is None else self._reporting_complete()
        with (
            operational_connection(self.home, readonly=True) as connection,
            sqlite_read_snapshot(connection),
        ):
            store = SQLiteOperationalFailureStore(connection)
            store.require_ready()
            total = store.active_count()
            failures = store.list_active(limit=limit, after=after)
            more = bool(failures) and bool(
                store.list_active(limit=1, after=failures[-1].failure_id)
            )
            result = {
                "mode": "alternate" if total else "normal",
                "unresolved_count": total,
                "observed_at": datetime.now(UTC).isoformat(),
                "failures": [
                    _failure_view(f, connection=connection, mounted_runtime=self.mounted)
                    for f in failures
                ],
                "next_cursor": failures[-1].failure_id if more else None,
            }
            require_reporting_complete(self.home)
            if self._reporting_complete is not None and self._reporting_complete() != revision:
                raise OperationalStatusUnavailable(
                    "operational reporting changed during inspection"
                )
            return result

    def history(self, *, failure_id, after="", limit=50):
        with (
            operational_connection(self.home, readonly=True) as connection,
            sqlite_read_snapshot(connection),
        ):
            store = SQLiteOperationalFailureStore(connection)
            store.require_ready()
            if store.get(failure_id) is None:
                raise OperationalNotFound
            events = store.history(failure_id, limit=limit, after=int(after or "0"))
            more = bool(events) and bool(
                store.history(failure_id, limit=1, after=events[-1].sequence)
            )
            return {
                "items": [_history_item(event) for event in events],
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
        with operational_connection(self.home, readonly=True) as connection:
            view = _failure_view(
                outcome.failure, connection=connection, mounted_runtime=self.mounted
            )
        return {
            "failure": view,
            "resolved": outcome.resolved,
            "resolution_event_id": outcome.resolution_event_id,
            "detail": "Recovery completed." if outcome.resolved else view["detail"],
        }
