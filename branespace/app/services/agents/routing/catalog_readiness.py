"""Selected routed Agent readiness, before entering ordinary turn submission."""

import hashlib
import time

from branespace.app.services.governance.connections.catalog.discovery import (
    RemoteCatalogDiscovery,
    RemoteCatalogDiscoveryConflict,
    RemoteCatalogObservationChanged,
)
from branespace.app.services.governance.connections.catalog.saved_observations import (
    selected_binding_observations,
)
from branespace.data_layer.sqlite.governance.connections.remote_catalog import (
    CatalogObservationChanged,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes

_CATALOG_SETTLEMENT_WAIT_NS = 10_000_000_000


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


def _latest(catalog, source, connection, require_current):
    # Another submission can already own this refresh. Observe its settlement;
    # never turn pending custody into permission for a second discovery.
    cutoff = time.monotonic_ns() + _CATALOG_SETTLEMENT_WAIT_NS
    latest = catalog.inspect_latest(source_id=source, connection_id=connection)
    while (
        latest is not None
        and latest.status in ("reserved", "dispatch_started")
        and latest.dispatch_status in ("not_started", "started")
    ):
        require_current()
        remaining = cutoff - time.monotonic_ns()
        if remaining <= 0:
            break
        time.sleep(min(0.25, remaining / 1_000_000_000))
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


def refresh_routed_catalogs(catalog, *, profile, attempt_id, require_current):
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
        require_current()
        groups = {}
        # Prove every saved selection before any discovery, including permanent
        # later catalog mismatches. No fresh observation can replace the Profile.
        for binding in bindings:
            (observation,) = selected_binding_observations(catalog, (binding,))
            value = observation.journal.record.payload
            key = (value["authority_scope"]["remote_source_id"], value["connection_id"])
            groups.setdefault(key, []).append(binding)
        for source, connection in groups:
            _latest(catalog, source, connection, require_current)
        for (source, connection), selected in groups.items():
            require_current()
            _latest(catalog, source, connection, require_current)
            # A completed overlapping refresh may have renewed or changed the
            # evidence. Re-read exact saved lineage after waiting, not before it.
            observed = selected_binding_observations(catalog, tuple(selected))
            if _fresh(observed):
                continue
            review = catalog._authority.inspect_saved(source_id=source, connection_id=connection)
            if review.grant_status != "active" or review.grant_revision is None:
                raise RoutingCatalogPreflightFailed("authorization_required")
            # Recheck complete saved lineage and parent authority immediately
            # before the existing command owns any OAuth/catalog effects.
            selected_binding_observations(catalog, bindings)
            for current_source, current_connection in groups:
                _latest(catalog, current_source, current_connection, require_current)
            require_current()
            if _fresh(selected_binding_observations(catalog, tuple(selected))):
                continue
            key = (
                "routing-catalog-"
                + hashlib.sha256(canonical_json_bytes([attempt_id, source, connection])).hexdigest()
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
            if result.dispatch_status == "unknown" or result.status not in ("observed", "rejected"):
                raise RoutingCatalogPreflightFailed("outcome_unknown")
            require_current()
            selected_binding_observations(catalog, bindings)
            after = selected_binding_observations(catalog, tuple(selected))
            if result.status != "observed" or not _fresh(after):
                raise RoutingCatalogPreflightFailed("unavailable")
        for source, connection in groups:
            _latest(catalog, source, connection, require_current)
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
