from __future__ import annotations

import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.extensions.domain_records.authority import (
    ResolvedDomainRecordAuthority,
)
from branespace.app.services.relevance.sources import domain_records
from branespace.app.services.relevance.sources.catalog import (
    RelevanceSourceCatalogUnavailable,
    resolve_current_activated_relevance_source,
)
from branespace.app.services.relevance.sources.domain_records import (
    resolve_domain_record_relevance_route,
)
from branespace.app.services.relevance.sources.routes import (
    RelevanceRouteNoLongerCurrent,
    RelevanceRouteResolutionState,
    RelevanceRouteUnavailable,
    resolve_relevance_route,
    revalidate_relevance_route,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityKind,
    DomainRecordAuthorityModeDeclaration,
)
from branespace.kernel.domain.extensions.relevance_declarations import (
    RelevanceQueryMode,
    RelevanceRouteKind,
)
from tests.unit.app.services.relevance._route_fixtures import (
    SOURCE_MANIFEST_DIGEST,
    SOURCE_RUNTIME_REVISION,
    VECTOR_SPACE_DIGEST,
    mount_for_test,
)
from tests.unit.app.services.relevance._route_fixtures import (
    activated_record as _activated_record,
)
from tests.unit.app.services.relevance._route_fixtures import (
    authority_declaration as _authority,
)
from tests.unit.app.services.relevance._route_fixtures import (
    plugin_local_authority as _plugin_local_authority,
)
from tests.unit.app.services.relevance._route_fixtures import (
    plugin_local_routes as _plugin_local_routes,
)
from tests.unit.app.services.relevance._route_fixtures import (
    route as _route,
)
from tests.unit.app.services.relevance._route_fixtures import (
    runtime_support as _runtime_support,
)
from tests.unit.app.services.relevance._route_fixtures import (
    selected as _selected,
)
from tests.unit.app.services.relevance._route_fixtures import (
    selection as _selection,
)
from tests.unit.app.services.relevance._route_fixtures import (
    source as _source,
)


def _implicit_local_source():
    source = _source(
        authority=None,
        routes=(_route("local", RelevanceRouteKind.HOST_LOCAL_PROJECTION),),
    )
    selected = ResolvedDomainRecordAuthority(
        mode=DomainRecordAuthorityModeDeclaration(
            id="local", kind=DomainRecordAuthorityKind.CORE_LOCAL
        ),
        settings_revision=None,
    )
    return source, selected


def _remote_source(revision: str):
    authority = _authority()
    return _source(authority=authority), _selected(authority, "remote", revision)


def _resolve(source, authority, mounted, provider):
    return resolve_relevance_route(
        source=source,
        selected_authority=authority,
        mounted_runtime=mounted,
        provider_selection=provider,
    )


def _resolve_authority_query(source, selected, mounted):
    return _resolve(
        source, selected, mounted, _selection(query_mode=RelevanceQueryMode.AUTHORITY_QUERY)
    )


class RelevanceRouteResolutionTests(unittest.TestCase):
    def _host_vector_runtime(self):
        return mount_for_test(
            self,
            supports=(
                _runtime_support(
                    authority_kind="core_local",
                    route_kind=RelevanceRouteKind.HOST_LOCAL_PROJECTION,
                    query_mode=RelevanceQueryMode.HOST_VECTOR,
                    vector_space_digest=VECTOR_SPACE_DIGEST,
                ),
            ),
        )

    def test_host_local_requires_exact_provider_query_mode_and_vector_space(self) -> None:
        source, selected = _implicit_local_source()
        mounted = self._host_vector_runtime()

        for selection in (
            None,
            _selection(provider_id="other.relevance", data_egress_class="local_process"),
            _selection(
                vector_space_digest="sha256:" + "b" * 64,
                data_egress_class="local_process",
            ),
            _selection(
                query_mode=RelevanceQueryMode.AUTHORITY_QUERY,
                data_egress_class="local_process",
            ),
            _selection(
                destination_id="other.relevance",
                data_egress_class="local_process",
            ),
            _selection(data_egress_class="external_provider"),
        ):
            with self.subTest(selection=selection), self.assertRaises(RelevanceRouteUnavailable):
                _resolve(source, selected, mounted, selection)

    def test_plugin_local_authority_local_is_unavailable_without_db_context(self) -> None:
        authority = _plugin_local_authority()
        source = _source(authority=authority, routes=_plugin_local_routes())
        selected = _selected(authority, "local", None)

        with self.assertRaisesRegex(
            RelevanceRouteUnavailable,
            "dedicated database transaction context",
        ):
            resolve_relevance_route(
                source=source,
                selected_authority=selected,
            )

    def _assert_stale(self, route, source, authority, mounted) -> None:
        with self.assertRaises(RelevanceRouteNoLongerCurrent):
            revalidate_relevance_route(
                route, source=source, selected_authority=authority, mounted_runtime=mounted
            )

    def test_runtime_facet_must_remain_in_exact_mount_and_load_result_custody(self) -> None:
        source, selected = _remote_source("settings-15")
        selection = _selection(query_mode=RelevanceQueryMode.AUTHORITY_QUERY)
        mounted = mount_for_test(self)
        original = _resolve(source, selected, mounted, selection)
        assert original.sealed_route is not None

        replacement = mount_for_test(self).loading_result
        object.__setattr__(mounted, "_loading_result", replacement)
        self._assert_stale(original.sealed_route, source, selected, mounted)

        escaped = mount_for_test(self)
        escaped_loading = escaped.loading_result
        foreign_facet = replacement.relevance_provider_runtime_facets[0]
        object.__setattr__(
            escaped_loading,
            "relevance_provider_runtime_facets",
            (foreign_facet,),
        )
        with self.assertRaisesRegex(
            RelevanceRouteUnavailable,
            "exact relevance provider runtime route",
        ):
            _resolve(source, selected, escaped, selection)

    def test_provider_class_is_sealed_into_operation_route_and_revalidated(self) -> None:
        source, selected = _remote_source("settings-18")
        mounted = mount_for_test(self)
        resolved = _resolve_authority_query(source, selected, mounted)
        assert resolved.sealed_route is not None

        tampered_provider = replace(
            resolved.sealed_route.provider,
            provider_class="cloud_api",
        )
        tampered_route = replace(
            resolved.sealed_route,
            provider=tampered_provider,
        )
        self.assertNotEqual(
            tampered_route.operation_route_digest,
            resolved.sealed_route.operation_route_digest,
        )
        self._assert_stale(tampered_route, source, selected, mounted)

    def test_domain_record_adapter_uses_existing_authority_resolution(self) -> None:
        authority = _authority()
        activated = _activated_record(authority=authority)
        selected = _selected(authority, "remote", "settings-13")
        source = _source(authority=authority)
        mounted = mount_for_test(self)
        selection = _selection(query_mode=RelevanceQueryMode.AUTHORITY_QUERY)
        with (
            patch.object(
                domain_records, "resolve_activated_domain_record_type", return_value=activated
            ) as resolve_record,
            patch.object(
                domain_records, "resolve_current_activated_relevance_source", return_value=source
            ) as resolve_source,
            patch.object(
                domain_records, "resolve_domain_record_authority", return_value=selected
            ) as resolve_authority,
        ):
            resolved = resolve_domain_record_relevance_route(
                app_home=Path("/fixture/home"),
                storage_session=None,
                plugin_source_roots=(Path("/fixture/plugins"),),
                activated=activated,
                mounted_runtime=mounted,
                provider_selection=selection,
            )

        self.assertIs(resolved.state, RelevanceRouteResolutionState.RESOLVED)
        resolve_record.assert_called_once_with(
            app_home=Path("/fixture/home"),
            storage_session=None,
            plugin_source_roots=(Path("/fixture/plugins"),),
            declaring_plugin_id="example.records",
            record_type_id="example.record",
            declaration_digest="sha256:" + "9" * 64,
        )
        resolve_source.assert_called_once_with(
            app_home=Path("/fixture/home"),
            storage_session=None,
            plugin_source_roots=(Path("/fixture/plugins"),),
            source_plugin_id="example.records",
            source_plugin_version="1.2.3",
            source_manifest_digest=SOURCE_MANIFEST_DIGEST,
            source_runtime_artifact_revision=SOURCE_RUNTIME_REVISION,
        )
        resolve_authority.assert_called_once_with(
            app_home=Path("/fixture/home"),
            storage_session=None,
            activated=activated,
        )

    def test_domain_record_adapter_rejects_stale_and_foreign_catalog_bindings(self) -> None:
        authority = _authority()
        activated = _activated_record(authority=authority)
        current = replace(
            activated,
            manifest_digest="sha256:" + "c" * 64,
        )
        with (
            patch.object(
                domain_records, "resolve_activated_domain_record_type", return_value=current
            ),
            patch.object(
                domain_records, "resolve_current_activated_relevance_source"
            ) as resolve_source,
            self.assertRaisesRegex(RelevanceRouteUnavailable, "no longer current"),
        ):
            resolve_domain_record_relevance_route(
                app_home=Path("/fixture/home"),
                storage_session=None,
                plugin_source_roots=(Path("/fixture/plugins"),),
                activated=activated,
            )
        resolve_source.assert_not_called()

        foreign_source = replace(
            _source(authority=authority),
            source_plugin_id="foreign.records",
        )
        with (
            patch.object(
                domain_records, "resolve_activated_domain_record_type", return_value=activated
            ),
            patch.object(
                domain_records,
                "resolve_current_activated_relevance_source",
                return_value=foreign_source,
            ),
            patch.object(domain_records, "resolve_domain_record_authority") as resolve_authority,
            self.assertRaisesRegex(RelevanceRouteUnavailable, "do not belong"),
        ):
            resolve_domain_record_relevance_route(
                app_home=Path("/fixture/home"),
                storage_session=None,
                plugin_source_roots=(Path("/fixture/plugins"),),
                activated=activated,
            )
        resolve_authority.assert_not_called()

    def test_current_source_resolution_rejects_stale_release_coordinate(self) -> None:
        source = _source(authority=_authority())
        with (
            patch(
                "branespace.app.services.relevance.sources.catalog.list_activated_relevance_sources",
                return_value=(source,),
            ),
            self.assertRaises(RelevanceSourceCatalogUnavailable),
        ):
            resolve_current_activated_relevance_source(
                app_home=Path("/fixture/home"),
                plugin_source_roots=(Path("/fixture/plugins"),),
                source_plugin_id=source.source_plugin_id,
                source_plugin_version="1.2.2",
                source_manifest_digest=source.source_manifest_digest,
                source_runtime_artifact_revision=source.source_runtime_artifact_revision,
            )


if __name__ == "__main__":
    unittest.main()
