"""Selected routed Agent readiness, before entering ordinary turn submission."""

import hashlib
import time
from contextlib import ExitStack

from branespace.app.services.agents.tools.preparation.tools import selected_typed_release_issue
from branespace.app.services.governance.connections.catalog.discovery import (
    RemoteCatalogDiscovery,
    RemoteCatalogDiscoveryBusy,
    RemoteCatalogDiscoveryConflict,
    RemoteCatalogObservationChanged,
)
from branespace.app.services.governance.connections.catalog.saved_observations import (
    _original_source_pipeline,
    preparation_materializers_original,
    selected_binding_observations,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.ports.tools.catalog_operations import CatalogObservationChanged

_SELECTED_OBSERVATIONS = selected_binding_observations


class RoutingCatalogPreflightFailed(RuntimeError):
    """Closed pre-target result; no ordinary target submission has been attempted."""

    def __init__(self, reason):
        if reason not in {
            "outcome_unknown",
            "authorization_required",
            "tools_changed",
            "unavailable",
            "preparation_expired",
            "cancelled",
        }:
            raise ValueError("Invalid routing catalog result.")
        self.reason_code = "routing_catalog_" + reason
        self.state = (
            "outcome_unknown"
            if reason == "outcome_unknown"
            else "cancelled"
            if reason == "cancelled"
            else "failed"
        )
        super().__init__(self.reason_code)


def _fresh(observations):
    return all(
        item.cutoff_ns - time.monotonic_ns() > 60_000_000_000
        and item.expires_at_epoch_ms - time.time_ns() // 1_000_000 > 60_000
        for item in observations
    )


def _poll_interval(deadline_ns, operation_deadline_epoch_ms=None):
    remaining = deadline_ns - time.monotonic_ns()
    if operation_deadline_epoch_ms is not None:
        remaining = min(remaining, operation_deadline_epoch_ms * 1_000_000 - time.time_ns())
    if remaining <= 0:
        raise RoutingCatalogPreflightFailed("outcome_unknown")
    return min(0.25, remaining / 1_000_000_000)


def _wait_for_owner(busy, deadline_ns, require_current):
    # A peer can already be renewing credentials before it reserves the catalog.
    # Observe its exit within this route's original budget, then re-read the journal.
    while True:
        require_current()
        if busy.wait_for_owner(_poll_interval(deadline_ns)):
            return


def _latest(catalog, source, connection, require_current, deadline_ns):
    # Another submission can already own this refresh. Observe its settlement;
    # never turn pending custody into permission for a second discovery.
    latest = catalog.inspect_latest(source_id=source, connection_id=connection)
    while (
        latest is not None
        and latest.status in ("reserved", "dispatch_started")
        and latest.dispatch_status in ("not_started", "started")
    ):
        require_current()
        time.sleep(_poll_interval(deadline_ns, latest.operation_deadline_epoch_ms))
        require_current()
        latest = catalog.inspect_latest(source_id=source, connection_id=connection)
    if (
        latest is None
        or latest.status not in ("observed", "rejected")
        or latest.dispatch_status == "unknown"
    ):
        raise RoutingCatalogPreflightFailed("outcome_unknown")
    if latest.diagnostic_code == "credential_reflection_blocked":
        raise RoutingCatalogPreflightFailed("authorization_required")


def _ready_in_stage(catalog, bindings, read_stage):
    """Read-only readiness and cancellation share the routing owner's stage.

    An unsettled or expired catalog takes the ordinary effect-owning path only
    after this read closes. No earlier readiness or authority answer is kept.
    """
    if (
        read_stage is None
        or not _original_source_pipeline(catalog)
        or not preparation_materializers_original()
    ):
        return False
    with read_stage() as storage:
        observations = selected_binding_observations(catalog, bindings, storage_session=storage)
        if not _fresh(observations):
            return False
        sources = {
            (
                item.journal.record.payload["authority_scope"]["remote_source_id"],
                item.journal.record.payload["connection_id"],
            )
            for item in observations
        }
        selectors = tuple(sorted(sources))
        store = storage.catalog_operations
        acquire = getattr(store, "latest_for_sources", None)
        latest_records = (
            acquire(selectors)
            if callable(acquire)
            else tuple(
                store.latest_for_source(source_id=source, connection_id=connection)
                for source, connection in selectors
            )
        )
        for _, latest in zip(selectors, latest_records, strict=True):
            if latest is None or latest.state not in {"observed", "rejected"}:
                return False
            if latest.terminal_fact.get("diagnostic_code") == "credential_reflection_blocked":
                raise RoutingCatalogPreflightFailed("authorization_required")
    # The stage's native cleanup must finish before readiness escapes. This
    # remains a hint; ordinary target acceptance owns its fresh writer checks.
    return _fresh(observations)


def refresh_routed_catalogs(
    catalog,
    *,
    profile,
    attempt_id,
    deadline_ns,
    require_current,
    read_stage=None,
    _review_provider=None,
):
    """Use existing local commands once per exact target, without renewing a Run.

    The caller checks its original deadline/presenter/cancellation before and
    after preparation. An admitted catalog/OAuth operation keeps its own cutoff
    and settlement custody; these checks do not cancel its network execution.
    """
    bindings = tuple(
        item
        for item in profile.document.function_tool_bindings.bindings
        if item.payload["source_class"] == "remote_mcp"
    )
    try:
        if not bindings:
            require_current()
            return
        if type(catalog) is not RemoteCatalogDiscovery:
            raise RoutingCatalogPreflightFailed("unavailable")
        issue = selected_typed_release_issue(
            profile.document.function_tool_bindings.bindings,
            catalog._mounted.loading_result.activated_manifest_digests,
        )
        if issue:
            raise RoutingCatalogPreflightFailed(issue[0])
        if (
            read_stage is not None
            and _original_source_pipeline(catalog)
            and preparation_materializers_original()
        ):
            return _refresh_in_stages(
                catalog,
                bindings,
                attempt_id,
                deadline_ns,
                require_current,
                read_stage,
                _review_provider,
            )
        if _ready_in_stage(catalog, bindings, read_stage):
            return
        require_current()
        groups = {}
        # Prove every saved selection before any discovery, including permanent
        # later catalog mismatches. Tools from one saved catalog share its read,
        # while selected_binding_observations still validates every definition.
        catalogs = {}
        for binding in bindings:
            value = binding.payload
            key = (value["observed_catalog_revision"], value["remote_client_options_snapshot_id"])
            catalogs.setdefault(key, []).append(binding)
        for selected in catalogs.values():
            (observation,) = selected_binding_observations(catalog, tuple(selected))
            value = observation.journal.record.payload
            key = (value["authority_scope"]["remote_source_id"], value["connection_id"])
            groups.setdefault(key, []).extend(selected)
        for source, connection in groups:
            _latest(catalog, source, connection, require_current, deadline_ns)
        for (source, connection), selected in groups.items():
            while True:
                require_current()
                _latest(catalog, source, connection, require_current, deadline_ns)
                # A completed overlapping refresh may have renewed or changed the
                # evidence. Re-read exact saved lineage after waiting, not before it.
                observed = selected_binding_observations(catalog, tuple(selected))
                if _fresh(observed):
                    break
                review = catalog._authority.inspect_saved(
                    source_id=source, connection_id=connection
                )
                if review.grant_status != "active" or review.grant_revision is None:
                    raise RoutingCatalogPreflightFailed("authorization_required")
                # Recheck complete saved lineage and parent authority immediately
                # before the existing command owns any OAuth/catalog effects.
                selected_binding_observations(catalog, bindings)
                for current_source, current_connection in groups:
                    _latest(
                        catalog, current_source, current_connection, require_current, deadline_ns
                    )
                require_current()
                if _fresh(selected_binding_observations(catalog, tuple(selected))):
                    break
                key = (
                    "routing-catalog-"
                    + hashlib.sha256(
                        canonical_json_bytes([attempt_id, source, connection])
                    ).hexdigest()
                )
                try:
                    result = catalog.discover_command(
                        idempotency_key=key,
                        authority_requirement_id=review.authority_requirement_id,
                        source_id=source,
                        connection_id=connection,
                        expected_selection_revision=review.selection_revision,
                        expected_grant_revision=review.grant_revision,
                        command_origin="local.http",
                    )
                except RemoteCatalogDiscoveryBusy as busy:
                    _wait_for_owner(busy, deadline_ns, require_current)
                    continue
                except RemoteCatalogDiscoveryConflict:
                    # The command owner proves these exact conflicts precede catalog
                    # reservation. This path performs no fresh-review retry.
                    raise RoutingCatalogPreflightFailed("unavailable") from None
                except Exception:
                    # A generic discovery error may follow an OAuth effect or lost
                    # acknowledgement. Never derive certainty from absent Turn state.
                    raise RoutingCatalogPreflightFailed("outcome_unknown") from None
                # Preserve returned uncertainty before any post-refresh read/guard
                # can itself fail, expire, or observe cancellation.
                if result.dispatch_status == "unknown" or result.status not in (
                    "observed",
                    "rejected",
                ):
                    raise RoutingCatalogPreflightFailed("outcome_unknown")
                require_current()
                after = tuple(
                    item
                    for item in selected_binding_observations(catalog, bindings)
                    if (
                        item.journal.record.payload["authority_scope"]["remote_source_id"],
                        item.journal.record.payload["connection_id"],
                    )
                    == (source, connection)
                )
                if result.status != "observed" or not after or not _fresh(after):
                    raise RoutingCatalogPreflightFailed("unavailable")
                break
        for source, connection in groups:
            _latest(catalog, source, connection, require_current, deadline_ns)
        if not _fresh(selected_binding_observations(catalog, bindings)):
            raise RoutingCatalogPreflightFailed("unavailable")
        require_current()
    except RoutingCatalogPreflightFailed:
        raise
    except CatalogObservationChanged, RemoteCatalogObservationChanged:
        raise RoutingCatalogPreflightFailed("tools_changed") from None
    except Exception:
        # Outside the command call, only local metadata preparation was in flight.
        raise RoutingCatalogPreflightFailed("unavailable") from None


def _catalog_inputs(catalog, bindings, storage):
    """Acquire all saved lineage and routing authority in this owned snapshot."""
    observations = selected_binding_observations(catalog, bindings, storage_session=storage)
    grouped = {}
    for observation in observations:
        payload = observation.journal.record.payload
        key = (payload["authority_scope"]["remote_source_id"], payload["connection_id"])
        grouped.setdefault(key, []).append(observation)
    selectors = tuple(grouped)
    store = storage.catalog_operations
    acquire = getattr(store, "latest_for_sources", None)
    values = (
        acquire(selectors)
        if callable(acquire) and len(selectors) > 1
        else tuple(
            store.latest_for_source(source_id=source, connection_id=connection)
            for source, connection in selectors
        )
    )
    latest = dict(zip(selectors, values, strict=True))
    pending = []
    for key, current in latest.items():
        if current is None:
            raise RoutingCatalogPreflightFailed("outcome_unknown")
        result = catalog._inspect_current(current)
        if result.status in ("reserved", "dispatch_started") and result.dispatch_status in (
            "not_started",
            "started",
        ):
            pending.append(key)
        elif result.status not in ("observed", "rejected") or result.dispatch_status == "unknown":
            raise RoutingCatalogPreflightFailed("outcome_unknown")
        elif result.diagnostic_code == "credential_reflection_blocked":
            raise RoutingCatalogPreflightFailed("authorization_required")
    return grouped, pending


def _catalog_stage(catalog, bindings, read_stage, *, review_provider=None, refreshed=()):
    with ExitStack() as reviews:
        with read_stage() as storage:
            grouped, pending = _catalog_inputs(catalog, bindings, storage)
            publish, selected = None, None
            if (
                review_provider is not None
                and not pending
                and selected_binding_observations is _SELECTED_OBSERVATIONS
            ):
                selected = next(
                    (key for key, values in grouped.items() if not _fresh(values)), None
                )
                if selected is not None and selected not in refreshed:
                    publish = reviews.enter_context(
                        catalog._authority._routed_saved_review(storage, review_provider, *selected)
                    )
        # Leave the admitted read before issuing its short-lived selector.
        return grouped, pending, (selected, publish()) if publish is not None else None


def _refresh_in_stages(
    catalog, bindings, attempt_id, deadline_ns, require_current, read_stage, review_provider
):
    """One read per preparation boundary; the existing command owns every effect.

    A wait or a command retires all observations. Neither its success nor an
    earlier grant read can authorize the next command or target submission.
    """
    refreshed = set()
    while True:
        grouped, pending, reviewed = _catalog_stage(
            catalog, bindings, read_stage, review_provider=review_provider, refreshed=refreshed
        )
        if pending:
            for source, connection in pending:
                _latest(catalog, source, connection, require_current, deadline_ns)
            continue
        expired = [key for key, observations in grouped.items() if not _fresh(observations)]
        if not expired:
            return
        source, connection = key = expired[0]
        if key in refreshed:
            raise RoutingCatalogPreflightFailed("unavailable")
        joined = reviewed is not None and reviewed[0] == key
        review = (
            reviewed[1]
            if joined
            else catalog._authority.inspect_saved(source_id=source, connection_id=connection)
        )
        if review.grant_status != "active" or review.grant_revision is None:
            raise RoutingCatalogPreflightFailed("authorization_required")
        if not joined:
            # A separate provider preparation may have changed the selection.
            grouped, pending, _ = _catalog_stage(catalog, bindings, read_stage)
            if pending or _fresh(grouped[key]):
                continue
        command_key = (
            "routing-catalog-"
            + hashlib.sha256(canonical_json_bytes([attempt_id, source, connection])).hexdigest()
        )
        try:
            result = catalog.discover_command(
                idempotency_key=command_key,
                authority_requirement_id=review.authority_requirement_id,
                source_id=source,
                connection_id=connection,
                expected_selection_revision=review.selection_revision,
                expected_grant_revision=review.grant_revision,
                command_origin="local.http",
            )
        except RemoteCatalogDiscoveryBusy as busy:
            _wait_for_owner(busy, deadline_ns, require_current)
            continue
        except RemoteCatalogDiscoveryConflict:
            raise RoutingCatalogPreflightFailed("unavailable") from None
        except Exception:
            raise RoutingCatalogPreflightFailed("outcome_unknown") from None
        if result.dispatch_status == "unknown" or result.status not in ("observed", "rejected"):
            raise RoutingCatalogPreflightFailed("outcome_unknown")
        if result.status != "observed":
            raise RoutingCatalogPreflightFailed("unavailable")
        refreshed.add(key)
