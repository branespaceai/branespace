"""Optional existing relevance permission owners; never query, embed or reindex."""

from contextlib import closing

from branespace.app.services.relevance.sources.catalog import list_activated_relevance_sources
from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.data_layer.sqlite.relevance.projections.store import (
    SQLiteRelevanceHostProjectionCoordinationStore,
)
from branespace.kernel.domain.extensions.relevance_declarations import RelevanceRouteKind

from .contracts import item
from .inventory import expand_dependencies


def inspect_relevance_setup(service, updated, edges, plugins, session_id, turn_id):
    if service.maintenance is None and (service.relevance is None or session_id is None):
        return ()
    sources = list_activated_relevance_sources(
        app_home=service.home, plugin_source_roots=service.roots
    )
    dependencies, retained = {}, set()
    with closing(connect_readonly_database(service.database)) as db:
        store = SQLiteRelevanceHostProjectionCoordinationStore(db)
        for source in sources:
            deps = {source.source_plugin_id}
            record = store.get_latest_for_source(source_plugin_id=source.source_plugin_id)
            if record is not None:
                retained.add(source.source_plugin_id)
                deps.add(record.authorization.payload["provider_plugin_id"])
            dependencies[source.source_plugin_id] = expand_dependencies(deps, edges)
    selected = {
        source.source_plugin_id
        for source in sources
        if any(
            route.kind is RelevanceRouteKind.HOST_LOCAL_PROJECTION
            for route in source.relevance_routes
        )
        and (
            (bool(updated & dependencies[source.source_plugin_id]))
            if updated
            else source.source_plugin_id in retained
        )
    }
    rows = []
    if selected and service.maintenance is not None:
        try:
            inspection = service.maintenance.inspect(source_plugin_ids=frozenset(selected))
            observed = set()
            for route in inspection.routes:
                if route.source_plugin_id not in selected:
                    continue
                source_id = route.source_plugin_id
                observed.add(source_id)
                label = plugins[source_id].name if source_id in plugins else source_id
                state, reason = _state(route.state.value)
                if route.settings_review is not None:
                    review = route.settings_review
                    rows.append(
                        item(
                            "plugin_settings",
                            review.plugin_id,
                            plugins[review.plugin_id].name
                            if review.plugin_id in plugins
                            else review.plugin_id,
                            "settings_review",
                            {review.plugin_id},
                            reason="settings_release_changed",
                            plugin_id=review.plugin_id,
                        )
                    )
                    # Inspect the dependent source after its settings owner is saved.
                    continue
                elif route.embedding_permission is not None:
                    state, reason = "permissions", "permissions_required"
                rows.append(
                    item(
                        "semantic_indexing",
                        source_id,
                        label,
                        state,
                        dependencies[source_id],
                        reason=reason,
                        source_plugin_id=source_id,
                    )
                )
            for source_id in sorted(selected - observed):
                rows.append(
                    item(
                        "semantic_indexing",
                        source_id,
                        plugins[source_id].name if source_id in plugins else source_id,
                        "unavailable",
                        dependencies[source_id],
                        reason="owner_unavailable",
                        source_plugin_id=source_id,
                    )
                )
        except Exception:
            rows.extend(
                item(
                    "semantic_indexing",
                    source_id,
                    plugins[source_id].name if source_id in plugins else source_id,
                    "unavailable",
                    dependencies[source_id],
                    reason="review_required",
                    source_plugin_id=source_id,
                )
                for source_id in sorted(selected)
            )
    if session_id is not None and service.relevance is not None:
        try:
            inspection = service.relevance.inspect_authorization(
                focus_session_id=session_id, focus_turn_id=turn_id, caller_coordinate="local.http"
            )
        except Exception:
            rows.extend(
                item(
                    "conversation_relevance",
                    source_id,
                    plugins[source_id].name if source_id in plugins else source_id,
                    "unavailable",
                    deps,
                    reason="review_required",
                    source_plugin_id=source_id,
                    focus_session_id=session_id,
                    focus_turn_id=turn_id,
                )
                for source_id, deps in dependencies.items()
                if not updated or updated & deps
            )
            return rows
        for route in inspection.routes:
            if route.state.value in {"not_declared", "not_participating"}:
                continue
            deps = dependencies.get(route.source_plugin_id, {route.source_plugin_id})
            if updated and not updated & deps:
                continue
            state, reason = _state(route.state.value)
            rows.append(
                item(
                    "conversation_relevance",
                    route.source_plugin_id,
                    plugins[route.source_plugin_id].name
                    if route.source_plugin_id in plugins
                    else route.source_plugin_id,
                    state,
                    deps,
                    reason=reason,
                    source_plugin_id=route.source_plugin_id,
                    focus_session_id=session_id,
                    focus_turn_id=turn_id,
                )
            )
    return rows


def _state(value):
    if value == "authorized":
        return "ready", None
    if value == "permission_needed":
        return "permissions", "permissions_required"
    return "unavailable", "review_required"
