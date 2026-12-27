"""Exact relevance routes, requests and provider responses for invocation tests."""

from __future__ import annotations

import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import TestCase

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.extensions.domain_records.authority import (
    ResolvedDomainRecordAuthority,
)
from branespace.app.services.relevance.query.invocations import (
    RelevanceProviderInvocationLane,
    invoke_relevance_query,
)
from branespace.app.services.relevance.runtime.context import (
    RelevanceQueryLocalExecutionBinding,
)
from branespace.app.services.relevance.sources.routes import (
    ActivatedRelevanceSource,
    RelevanceProviderSelection,
    resolve_relevance_route,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityDeclaration,
    DomainRecordAuthorityKind,
    DomainRecordAuthorityModeDeclaration,
)
from branespace.kernel.domain.extensions.relevance_declarations import (
    RelevanceQueryMode,
    RelevanceRouteDeclaration,
    RelevanceRouteKind,
    SemanticFacetDeclaration,
    SemanticMaterialKind,
)
from branespace.kernel.domain.relevance.query_v1 import RelevanceQueryRequest
from branespace.kernel.domain.substrate.connections import (
    ConnectionOrigin,
    connection_binding_digest,
)
from branespace.kernel.services.connections.service import ConnectionLifecycleService
from tests.contract.relevance._query_v1_test_support import (
    _authority_query_request,
    _bind_request_authority,
    _host_local_authority_query_request,
    _host_local_vector_request,
    _plugin_local_request,
    _sha,
)
from tests.support.substrate.home import initialized_home
from tests.unit.app.services.relevance._route_fixtures import (
    mount_for_test,
)
from tests.unit.app.services.relevance._route_fixtures import (
    runtime_support as _runtime_support,
)

_APP_HOME = Path("/tmp/branespace-relevance-invocation-tests")


_NOW_UNIX_MS = 1_788_489_500_000


_PROVIDER_ID = "ai.branespace.crm.simple.relevance"


_SOURCE_PLUGIN_ID = "ai.branespace.crm.simple"


_SOURCE_MANIFEST_DIGEST = _sha("a")


_SOURCE_RUNTIME_REVISION = _sha("8")


_PROVIDER_ARTIFACT_DIGEST = _sha("d")


_VECTOR_SPACE_DIGEST = _sha("4")


def _invoke_ready(
    mounted: object,
    sealed: object,
    request: RelevanceQueryRequest,
    *,
    consume_operation_nonce: object = lambda _nonce: True,
    revalidate_grant: object = lambda *_args: True,
    revalidate_currentness: object = lambda *_args: True,
    revalidate_response: object = lambda *_args: True,
    invocation_lane: RelevanceProviderInvocationLane | None = None,
    vault: object | None = None,
    local_execution_binding: RelevanceQueryLocalExecutionBinding | None = None,
    now_unix_ms: object = lambda: _NOW_UNIX_MS,
):
    return invoke_relevance_query(
        app_home=_APP_HOME,
        plugin_source_roots=(),
        mounted_runtime=mounted,
        sealed_route=sealed,
        request=request,
        consume_operation_nonce=consume_operation_nonce,
        revalidate_grant=revalidate_grant,
        revalidate_currentness=revalidate_currentness,
        revalidate_response=revalidate_response,
        vault=vault,
        local_execution_binding=local_execution_binding,
        invocation_lane=invocation_lane or RelevanceProviderInvocationLane(),
        now_unix_ms=now_unix_ms,
    )


def _request(
    authority_kind: str,
    *,
    deadline_delta_ms: int = 5_000,
    nonce_suffix: int | None = None,
    connection_record=None,
) -> RelevanceQueryRequest:
    if authority_kind == "external":
        payload = _authority_query_request()
    elif authority_kind in {"core", "core_query"}:
        payload = (
            _host_local_authority_query_request()
            if authority_kind == "core_query"
            else _host_local_vector_request()
        )
        payload["route"]["source_runtime"] = {  # type: ignore[index]
            "kind": "artifact",
            "artifact_digest": _SOURCE_RUNTIME_REVISION,
        }
    else:
        payload = _plugin_local_request(route_kind="host_local_projection")
    if authority_kind == "external" and connection_record is not None:
        payload["route"]["connection"]["binding_digest"] = connection_binding_digest(
            connection_record
        )
    payload["deadline_unix_ms"] = _NOW_UNIX_MS + deadline_delta_ms
    if nonce_suffix is not None:
        payload["operation_seal"]["operation_nonce"] = (  # type: ignore[index]
            f"00000000-0000-4000-8000-{nonce_suffix:012x}"
        )
    _bind_request_authority(payload)
    return RelevanceQueryRequest.from_payload(payload)


def _response_for(
    request: RelevanceQueryRequest,
    *,
    state: str = "ready",
    coverage: str = "complete",
    freshness: str = "current",
) -> dict[str, object]:
    route = request.payload["route"]
    ranking = route["ranking"]
    corpus_revision = route["corpus_revision"]
    return {
        "schema_id": "relevance.query.response.v1",
        "schema_version": 1,
        "operation_id": request.operation_id,
        "route_digest": route["route_digest"],
        "state": state,
        "coverage": coverage,
        "freshness": freshness,
        "corpus_revision": corpus_revision,
        "indexed_through_revision": corpus_revision,
        "provider_trace": {
            "authority_id": route["authority_id"],
            "provider_id": route["provider_id"],
            "provider_plugin_id": route["provider_plugin_id"],
            "provider_class": route["provider_class"],
            "provider_runtime_artifact_digest": route["provider_runtime_artifact_digest"],
            "contract_id": route["contract_id"],
            "contract_digest": route["contract_digest"],
            "algorithm_id": ranking["algorithm_id"],
            "algorithm_digest": ranking["algorithm_digest"],
            "corpus_id": route["corpus_id"],
            "index_generation": ranking["index_generation"],
            "ranking_space_id": ranking["ranking_space_id"],
            "ranking_space_digest": ranking["ranking_space_digest"],
            "rerank_rule_digest": ranking["rerank_rule_digest"],
        },
        "claims": [],
    }


def _sealed_route(
    test: TestCase,
    *,
    handler: object,
    authority_kind: str,
    readiness_handler: object | None = None,
    readiness_corpus_id: str = "crm.simple.records.v1",
    storage_provider=None,
):
    facet = SemanticFacetDeclaration(
        facet_id="crm.record.semantic_text.v1",
        stable_brane_type="crm.record",
        version_brane_type="crm.record.version",
        has_version_relation_type="crm.record.has_version",
        material_kind=SemanticMaterialKind.TEXT,
        material_selector="/semantic_text",
        representation_recipe_id="crm.record.plain_text.v1",
        presentable_source_relation_type="crm.record.presented_by",
    )
    if authority_kind == "plugin_local":
        authority = DomainRecordAuthorityDeclaration(
            selector_setting="/storage_mode",
            default_mode="plugin_local",
            modes=(
                DomainRecordAuthorityModeDeclaration(
                    id="plugin_local",
                    kind=DomainRecordAuthorityKind.PLUGIN_LOCAL_PROVIDER,
                    provider_id="ai.branespace.crm.simple.records.local",
                ),
            ),
        )
        routes = (
            RelevanceRouteDeclaration(
                authority_mode_id="plugin_local",
                kind=RelevanceRouteKind.HOST_LOCAL_PROJECTION,
            ),
        )
        selected_mode_id = "plugin_local"
        selected_settings_revision = None
        support = _runtime_support(
            provider_id=_PROVIDER_ID,
            authority_kind="plugin_local_provider",
            route_kind=RelevanceRouteKind.HOST_LOCAL_PROJECTION,
            query_mode=RelevanceQueryMode.HOST_VECTOR,
            connection_type_id=None,
            vector_space_digest=_VECTOR_SPACE_DIGEST,
            data_egress_class="local_process",
        )
        selection = RelevanceProviderSelection(
            provider_id=_PROVIDER_ID,
            query_mode=RelevanceQueryMode.HOST_VECTOR,
            destination_id=_PROVIDER_ID,
            data_egress_class="local_process",
            vector_space_digest=_VECTOR_SPACE_DIGEST,
        )
    else:
        authority = DomainRecordAuthorityDeclaration(
            selector_setting="/storage_mode",
            default_mode="core_local",
            modes=(
                DomainRecordAuthorityModeDeclaration(
                    id="core_local",
                    kind=DomainRecordAuthorityKind.CORE_LOCAL,
                ),
                DomainRecordAuthorityModeDeclaration(
                    id="supabase",
                    kind=DomainRecordAuthorityKind.EXTERNAL_PROVIDER,
                    provider_id="ai.branespace.crm.simple.records.external",
                    connection_type_id="example.database",
                ),
            ),
        )
        routes = (
            RelevanceRouteDeclaration(
                authority_mode_id="core_local",
                kind=RelevanceRouteKind.HOST_LOCAL_PROJECTION,
            ),
            RelevanceRouteDeclaration(
                authority_mode_id="supabase",
                kind=RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER,
                provider_id=_PROVIDER_ID,
                connection_type_id="example.database",
                query_mode=RelevanceQueryMode.AUTHORITY_QUERY,
            ),
        )
        external = authority_kind == "external"
        host_query = authority_kind == "core_query"
        selected_mode_id = "supabase" if external else "core_local"
        selected_settings_revision = "settings-revision-7" if external else None
        support = _runtime_support(
            provider_id=_PROVIDER_ID,
            authority_kind="external_provider" if external else "core_local",
            route_kind=(
                RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER
                if external
                else RelevanceRouteKind.HOST_LOCAL_PROJECTION
            ),
            query_mode=(
                RelevanceQueryMode.AUTHORITY_QUERY
                if external or host_query
                else RelevanceQueryMode.HOST_VECTOR
            ),
            connection_type_id="example.database" if external else None,
            vector_space_digest=None if external or host_query else _VECTOR_SPACE_DIGEST,
            data_egress_class="user_owned_remote" if external else "local_process",
        )
        selection = RelevanceProviderSelection(
            provider_id=_PROVIDER_ID,
            query_mode=(
                RelevanceQueryMode.AUTHORITY_QUERY
                if external or host_query
                else RelevanceQueryMode.HOST_VECTOR
            ),
            destination_id=_PROVIDER_ID,
            data_egress_class="user_owned_remote" if external else "local_process",
            vector_space_digest=None if external or host_query else _VECTOR_SPACE_DIGEST,
        )
    source = ActivatedRelevanceSource(
        source_plugin_id=_SOURCE_PLUGIN_ID,
        source_plugin_version="1.2.3",
        source_manifest_digest=_SOURCE_MANIFEST_DIGEST,
        source_runtime_artifact_revision=_SOURCE_RUNTIME_REVISION,
        activation_lifecycle_revision=7,
        semantic_facets=(facet,),
        relevance_routes=routes,
        authority=authority,
    )
    mode = authority.mode(selected_mode_id)
    assert mode is not None
    mounted = mount_for_test(
        test,
        provider_id=_PROVIDER_ID,
        provider_plugin_id=_SOURCE_PLUGIN_ID,
        provider_plugin_version="1.2.3",
        provider_manifest_digest=_SOURCE_MANIFEST_DIGEST,
        provider_runtime_revision=_SOURCE_RUNTIME_REVISION,
        provider_artifact_digest=_PROVIDER_ARTIFACT_DIGEST,
        connection_type_id="example.database",
        supports=(support,),
        handler=handler,
        readiness_handler=readiness_handler,
        readiness_corpus_id=readiness_corpus_id,
        app_home=_APP_HOME,
        storage_provider=storage_provider,
    )
    resolved = resolve_relevance_route(
        source=source,
        selected_authority=ResolvedDomainRecordAuthority(
            mode=mode,
            settings_revision=selected_settings_revision,
        ),
        mounted_runtime=mounted,
        provider_selection=selection,
    )
    assert resolved.sealed_route is not None
    return mounted, resolved.sealed_route


class SelectedInvocationFixture(TestCase):
    """Invocation, connection custody and local projections share one disposable store."""

    def setUp(self):
        self.home = initialized_home(self.enterContext(tempfile.TemporaryDirectory()))
        self.provider = self.enterContext(select_core_storage(self.home)).conversation_storage()
        with self.provider.session() as session, session.transaction():
            connections = ConnectionLifecycleService(
                connections=session.connections,
                events=session.events,
                transactions=session.transactions,
            )
            origin = ConnectionOrigin("cli", "trusted_local_command")
            self.connection = connections.create_in_current_transaction(
                connection_id="conn_" + "1" * 32,
                display_name="Synthetic invocation connection",
                connection_type_id="example.database",
                declaring_plugin_id=_SOURCE_PLUGIN_ID,
                connection_type_digest="sha256:" + "a" * 64,
                settings={},
                secret_refs={"api_key": "test:key"},
                origin=origin,
                actor_id=None,
            )
            connections.set_global_default_in_current_transaction(
                connection_type_id=self.connection.connection_type_id,
                connection_id=self.connection.connection_id,
                origin=origin,
                actor_id=None,
            )

    def sealed_route(self, **kwargs):
        return _sealed_route(self, storage_provider=self.provider, **kwargs)

    def make_request(self, authority_kind, **kwargs):
        return _request(authority_kind, connection_record=self.connection, **kwargs)


def settle_timed_out_invocation_lane(
    test_case: TestCase,
    *,
    lane: RelevanceProviderInvocationLane,
    started: threading.Event,
    release: threading.Event,
    settled: threading.Event,
    timeout_seconds: float = 5.0,
) -> None:
    """Release a blocked deadline handler and wait for active lane work to close."""
    primary_exc = sys.exc_info()[0]
    release.set()
    if not lane.has_active_work() and not started.is_set():
        return
    deadline = time.monotonic() + timeout_seconds
    while lane.has_active_work() and time.monotonic() < deadline:
        time.sleep(0.005)
    lane_settled = not lane.has_active_work()
    callback_settled = settled.is_set() if started.is_set() else True
    if primary_exc is None:
        test_case.assertTrue(lane_settled, "timed-out invocation lane did not finish cleanup")
        test_case.assertTrue(callback_settled, "timed-out provider callback did not return")
