"""Provider-owned account discovery, separate from compatibility and authority."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _require_mounted_runtime_current,
)
from branespace.app.services.models.provider_account_catalog.queries import (
    _select_catalog_provider,
    list_model_provider_account_catalog_from_mounted_runtime,
)
from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest

from .check_scope import (
    native_tool_check_route,
    native_tool_check_scope,
    require_captured_connection,
)
from .provider_options import (
    read_agent_tool_candidates,
    select_agent_tool_provider_route,
)


@dataclass(frozen=True, slots=True)
class NativeToolCandidate:
    capability_name: str
    provider_id: str
    provider_plugin_id: str
    model_id: str
    compatibility: str
    check_scope_digest: str | None
    evidence: str = "declared"
    catalog_provider_id: str | None = None


@dataclass(frozen=True, slots=True)
class NativeToolCandidatePage:
    options: tuple[NativeToolCandidate, ...]
    catalog_digest: str
    next_cursor: str | None


_PAGE_SIZE = 256
_EVIDENCE_ORDER = {"checked": 0, "declared": 1, "suggested": 2, "account": 3}
_MAX_PAGE_OFFSET = 2_147_483_392
_CURSOR_PATTERN = re.compile(r"(sha256:[0-9a-f]{64}):([1-9][0-9]{0,9})")


def _page_cursor(value):
    if value is None:
        return None, 0
    match = _CURSOR_PATTERN.fullmatch(value) if type(value) is str else None
    if match is None:
        raise ValueError("native tool cursor invalid")
    offset = int(match[2])
    if offset % _PAGE_SIZE or offset > _MAX_PAGE_OFFSET:
        raise ValueError("native tool cursor invalid")
    return match[1], offset


def catalog_provider_for_route(runtime, route):
    """The link is declared by the plugin, with an exact same-connection join."""
    catalog_id = route.resolver.catalog_provider_id
    if catalog_id is None:
        raise ValueError("native tool catalog unavailable")
    selected = _select_catalog_provider(runtime, provider_id=catalog_id)
    if (
        selected.provider.provider_plugin_id != route.provider.provider_plugin_id
        or selected.authority.connection_type_id != route.authority.connection_type_id
        or selected.activation != route.activation
    ):
        raise ValueError("native tool catalog unavailable")
    return catalog_id


def account_models(
    *, app_home, source_roots, mounted_runtime, runtime, route, vault=None, expected_route=None
):
    if (
        _require_mounted_runtime_current(
            home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            selected_plugin_ids=(route.provider.provider_plugin_id,),
        )
        is not runtime
    ):
        raise ValueError("native tool catalog runtime changed")
    catalog_id = catalog_provider_for_route(runtime, route)
    fingerprint = native_tool_check_route(
        storage_provider=runtime_storage_provider(app_home, runtime),
        app_home=app_home,
        plugin_source_roots=source_roots,
        resolved=route,
    )
    if expected_route is not None and fingerprint != expected_route:
        raise ValueError("native tool catalog connection changed")
    result = list_model_provider_account_catalog_from_mounted_runtime(
        home=app_home,
        plugin_source_roots=source_roots,
        mounted_runtime=mounted_runtime,
        provider_id=catalog_id,
        vault=vault,
        _connection_record_validator=require_captured_connection(fingerprint),
    )
    if result.state != "ready":
        raise ValueError("native tool catalog unavailable")
    if (
        _require_mounted_runtime_current(
            home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            selected_plugin_ids=(route.provider.provider_plugin_id,),
        )
        is not runtime
    ):
        raise ValueError("native tool catalog runtime changed")
    if (
        native_tool_check_route(
            storage_provider=runtime_storage_provider(app_home, runtime),
            app_home=app_home,
            plugin_source_roots=source_roots,
            resolved=route,
        )
        != fingerprint
    ):
        raise ValueError("native tool catalog connection changed")
    return tuple(item.model_id for item in result.models)


def discover_native_tool_options(
    *,
    storage_provider,
    app_home,
    source_roots,
    mounted_runtime,
    vault=None,
    cursor=None,
    include_evidence=False,
    selections=(),
):
    # The profile editor can read provider-declared metadata and local receipts for
    # its exact saved pairs without enumerating an authenticated account catalog.
    saved = {
        (item["capability_name"], item["provider_plugin_id"], item["provider_id"]): item["model_id"]
        for item in selections
    }
    expected_digest, offset = _page_cursor(cursor)
    runtime = mounted_runtime.loading_result_for_host(app_home=app_home, source_roots=source_roots)
    if runtime is None or runtime._publication_metadata is None:
        raise ValueError("native tool options unavailable")
    history = runtime._publication_metadata.history
    with storage_provider.session(readonly=True) as session, session.read_snapshot():
        session.history.require_current(history)
    catalogs = {}
    captured_routes = []
    saved_routes = []
    result = []
    for capability in ("image.generate", "web.search"):
        capability_options = []
        for provider in runtime.active_capabilities.descriptors_for(capability):
            saved_model = saved.get((capability, provider.provider_plugin_id, provider.provider_id))
            if saved and saved_model is None:
                continue
            try:
                route = select_agent_tool_provider_route(
                    app_home=app_home,
                    source_roots=source_roots,
                    runtime=runtime,
                    capability_name=capability,
                    provider_id=provider.provider_id,
                    provider_plugin_id=provider.provider_plugin_id,
                    vault=vault,
                )
            except ValueError:
                # An unconfigured optional provider contributes no usable targets.
                continue
            before = native_tool_check_route(
                storage_provider=storage_provider,
                app_home=app_home,
                plugin_source_roots=source_roots,
                resolved=route,
            )
            captured_routes.append(before)
            if saved_model is not None:
                saved_routes.append((route, before))
            if route.resolver.catalog_provider_id is None:
                options = read_agent_tool_candidates(
                    storage_provider=storage_provider,
                    app_home=app_home,
                    source_roots=source_roots,
                    route=route,
                    model_ids=(saved_model,),
                )
                capability_options.extend(
                    NativeToolCandidate(
                        capability,
                        provider.provider_id,
                        provider.provider_plugin_id,
                        item.model_id,
                        "supported",
                        scoped_authority_scope_digest(
                            native_tool_check_scope(before, item.model_id)
                        )
                        if saved_model is not None
                        else None,
                    )
                    for item in options
                    if item.availability == "available"
                )
                continue
            if (
                _require_mounted_runtime_current(
                    home=app_home,
                    plugin_source_roots=source_roots,
                    mounted_runtime=mounted_runtime,
                    selected_plugin_ids=(provider.provider_plugin_id,),
                )
                is not runtime
            ):
                raise ValueError("native tool runtime changed")
            catalog_id = catalog_provider_for_route(runtime, route)
            # Image and search normally share a catalog. Never fetch it twice.
            catalog_key = (
                catalog_id,
                before["connection_binding_digest"],
                before["connection_revision"],
            )
            if saved_model is not None:
                model_ids = (saved_model,)
            else:
                if catalog_key not in catalogs:
                    catalogs[catalog_key] = account_models(
                        app_home=app_home,
                        source_roots=source_roots,
                        mounted_runtime=mounted_runtime,
                        runtime=runtime,
                        route=route,
                        vault=vault,
                        expected_route=before,
                    )
                model_ids = catalogs[catalog_key]
            if not model_ids:
                continue
            options = read_agent_tool_candidates(
                storage_provider=storage_provider,
                app_home=app_home,
                source_roots=source_roots,
                route=route,
                model_ids=model_ids,
            )
            suggestions = set()
            if include_evidence and saved_model is None:
                # A provider's default options are hints. Only exact account-visible choices
                # below can appear, and their individual availability still governs checks.
                suggestions = {
                    option.model_id
                    for option in read_agent_tool_candidates(
                        storage_provider=storage_provider,
                        app_home=app_home,
                        source_roots=source_roots,
                        route=route,
                        model_ids=(None,),
                    )
                    if option.availability != "unavailable"
                }
            if (
                native_tool_check_route(
                    storage_provider=storage_provider,
                    app_home=app_home,
                    plugin_source_roots=source_roots,
                    resolved=route,
                )
                != before
            ):
                raise ValueError("native tool connection changed")
            with storage_provider.session(readonly=True) as session, session.read_snapshot():
                session.history.require_current(history)
                supported = session.native_tool_checks.supported_models(
                    scoped_authority_scope_digest(before)
                )
            for item in options:
                if item.availability == "unavailable":
                    continue
                scope = native_tool_check_scope(before, item.model_id)
                if item.model_id in supported:
                    evidence = "checked"
                elif item.availability == "available":
                    evidence = "declared"
                elif item.model_id in suggestions:
                    evidence = "suggested"
                else:
                    evidence = "account"
                capability_options.append(
                    NativeToolCandidate(
                        capability,
                        provider.provider_id,
                        provider.provider_plugin_id,
                        item.model_id,
                        "supported" if evidence in {"checked", "declared"} else "unverified",
                        scoped_authority_scope_digest(scope),
                        evidence,
                        catalog_id,
                    )
                )
        result.extend(
            sorted(
                capability_options,
                key=lambda item: (
                    _EVIDENCE_ORDER[item.evidence] if include_evidence else 0,
                    item.provider_plugin_id,
                    item.provider_id,
                    item.model_id,
                ),
            )
        )
    if (
        mounted_runtime.loading_result_for_host(app_home=app_home, source_roots=source_roots)
        is not runtime
    ):
        raise ValueError("native tool runtime changed")
    with storage_provider.session(readonly=True) as session, session.read_snapshot():
        session.history.require_current(history)
    for route, before in saved_routes:
        current = native_tool_check_route(
            storage_provider=storage_provider,
            app_home=app_home,
            plugin_source_roots=source_roots,
            resolved=route,
        )
        if (
            current != before
            or _require_mounted_runtime_current(
                home=app_home,
                plugin_source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                selected_plugin_ids=(route.provider.provider_plugin_id,),
            )
            is not runtime
        ):
            raise ValueError("saved native tool route changed")
    # This is only a transient presentation cursor. It grants no discovery,
    # compatibility or invocation authority and retains no provider response.
    # Re-reading the complete metadata snapshot prevents offsets over changed
    # catalogues from silently skipping models or combining different scopes.
    digest = scoped_authority_scope_digest(
        {
            "history": asdict(history),
            "publication": asdict(runtime._publication_metadata.cursor),
            "routes": sorted(
                captured_routes,
                key=lambda item: (
                    item["capability_name"],
                    item["provider_plugin_id"],
                    item["provider_id"],
                ),
            ),
            "options": [asdict(item) for item in result],
        }
    )
    if expected_digest is not None and expected_digest != digest:
        raise ValueError("native tool catalog changed; fetch again")
    page = []
    has_more = False
    for capability in ("image.generate", "web.search"):
        candidates = [item for item in result if item.capability_name == capability]
        page.extend(candidates[offset : offset + _PAGE_SIZE])
        has_more |= len(candidates) > offset + _PAGE_SIZE
    if offset and not page:
        raise ValueError("native tool cursor unavailable")
    return NativeToolCandidatePage(
        tuple(page), digest, f"{digest}:{offset + _PAGE_SIZE}" if has_more else None
    )
