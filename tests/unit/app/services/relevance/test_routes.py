from __future__ import annotations

import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.extensions.domain_records.authority import (
    ResolvedDomainRecordAuthority,
)
from branespace.app.services.relevance.sources.catalog import (
    RelevanceSourceCatalogUnavailable,
    list_activated_relevance_sources,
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
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)
from tests.unit.app.services.relevance._route_fixtures import (
    SOURCE_MANIFEST_DIGEST,
    SOURCE_RUNTIME_REVISION,
    VECTOR_SPACE_DIGEST,
)
from tests.unit.app.services.relevance._route_fixtures import (
    activated_record as _activated_record,
)
from tests.unit.app.services.relevance._route_fixtures import (
    authority_declaration as _authority,
)
from tests.unit.app.services.relevance._route_fixtures import (
    facets as _facets,
)
from tests.unit.app.services.relevance._route_fixtures import (
    mounted_runtime as _mounted_runtime,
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
    routes_for_source as _routes,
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


class RelevanceRouteResolutionTests(unittest.TestCase):
    def test_absent_declarations_are_explicitly_not_declared(self) -> None:
        resolved = resolve_relevance_route(
            source=_source(semantic_facets=(), routes=(), authority=None),
            selected_authority=None,
        )

        self.assertIs(resolved.state, RelevanceRouteResolutionState.NOT_DECLARED)
        self.assertIsNone(resolved.dataset)
        self.assertIsNone(resolved.sealed_route)

    def test_declared_nonparticipating_mode_has_no_operation_route(self) -> None:
        authority = _authority()
        source = _source(
            authority=authority,
            routes=(
                _route("local", RelevanceRouteKind.HOST_LOCAL_PROJECTION),
                _route("remote", RelevanceRouteKind.NOT_PARTICIPATING),
            ),
        )

        resolved = resolve_relevance_route(
            source=source,
            selected_authority=_selected(authority, "remote", "settings-7"),
        )

        self.assertIs(
            resolved.state,
            RelevanceRouteResolutionState.NOT_PARTICIPATING,
        )
        self.assertIsNotNone(resolved.dataset)
        self.assertIsNone(resolved.sealed_route)

    def test_implicit_and_declared_local_authorities_only_select_host_projection(self) -> None:
        cases = (
            (
                _source(
                    authority=None,
                    routes=(_route("local", RelevanceRouteKind.HOST_LOCAL_PROJECTION),),
                ),
                ResolvedDomainRecordAuthority(
                    mode=DomainRecordAuthorityModeDeclaration(
                        id="local",
                        kind=DomainRecordAuthorityKind.CORE_LOCAL,
                    ),
                    settings_revision=None,
                ),
            ),
            (
                _source(authority=_authority()),
                _selected(_authority(), "local", "settings-8"),
            ),
        )

        for source, selected in cases:
            with self.subTest(implicit=source.authority is None):
                mounted = _mounted_runtime(
                    supports=(
                        _runtime_support(
                            authority_kind="core_local",
                            route_kind=RelevanceRouteKind.HOST_LOCAL_PROJECTION,
                            query_mode=RelevanceQueryMode.HOST_VECTOR,
                            vector_space_digest=VECTOR_SPACE_DIGEST,
                        ),
                    ),
                )
                resolved = resolve_relevance_route(
                    source=source,
                    selected_authority=selected,
                    mounted_runtime=mounted,
                    provider_selection=_selection(data_egress_class="local_process"),
                )

                self.assertIs(resolved.state, RelevanceRouteResolutionState.RESOLVED)
                assert resolved.sealed_route is not None
                self.assertIs(
                    resolved.dataset.relevance_route.kind,
                    RelevanceRouteKind.HOST_LOCAL_PROJECTION,
                )
                self.assertEqual(
                    resolved.sealed_route.provider.provider_id,
                    "example.relevance",
                )
                self.assertEqual(
                    resolved.sealed_route.provider.vector_space_digest,
                    VECTOR_SPACE_DIGEST,
                )

    def test_external_authority_selects_its_exact_authority_local_provider(self) -> None:
        authority = _authority()
        mounted = _mounted_runtime()

        resolved = resolve_relevance_route(
            source=_source(authority=authority),
            selected_authority=_selected(authority, "remote", "settings-9"),
            mounted_runtime=mounted,
            provider_selection=_selection(query_mode=RelevanceQueryMode.AUTHORITY_QUERY),
        )

        self.assertIs(resolved.state, RelevanceRouteResolutionState.RESOLVED)
        assert resolved.sealed_route is not None
        self.assertEqual(resolved.sealed_route.provider.provider_id, "example.relevance")
        self.assertEqual(resolved.sealed_route.provider.provider_class, "local_runtime")
        self.assertIs(
            resolved.dataset.relevance_route.kind,
            RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER,
        )
        self.assertIs(
            resolved.dataset.relevance_route.query_mode,
            RelevanceQueryMode.AUTHORITY_QUERY,
        )
        self.assertEqual(
            resolved.dataset.authority_mode.provider_id,
            "example.records.external",
        )

    def test_unavailable_selected_provider_never_falls_back_to_another(self) -> None:
        authority = _authority()
        source = _source(authority=authority)

        with self.assertRaisesRegex(
            RelevanceRouteUnavailable,
            "exact relevance provider runtime route",
        ):
            resolve_relevance_route(
                source=source,
                selected_authority=_selected(authority, "remote", "settings-10"),
                mounted_runtime=_mounted_runtime(provider_id="other.relevance"),
                provider_selection=_selection(query_mode=RelevanceQueryMode.AUTHORITY_QUERY),
            )

        with self.assertRaisesRegex(
            RelevanceRouteUnavailable,
            "exact relevance provider runtime route",
        ):
            resolve_relevance_route(
                source=source,
                selected_authority=_selected(authority, "remote", "settings-10"),
                mounted_runtime=_mounted_runtime(connection_type_id="example.other_database"),
                provider_selection=_selection(query_mode=RelevanceQueryMode.AUTHORITY_QUERY),
            )

    def test_host_local_requires_exact_provider_query_mode_and_vector_space(self) -> None:
        source = _source(
            authority=None,
            routes=(_route("local", RelevanceRouteKind.HOST_LOCAL_PROJECTION),),
        )
        selected = ResolvedDomainRecordAuthority(
            mode=DomainRecordAuthorityModeDeclaration(
                id="local",
                kind=DomainRecordAuthorityKind.CORE_LOCAL,
            ),
            settings_revision=None,
        )
        mounted = _mounted_runtime(
            supports=(
                _runtime_support(
                    authority_kind="core_local",
                    route_kind=RelevanceRouteKind.HOST_LOCAL_PROJECTION,
                    query_mode=RelevanceQueryMode.HOST_VECTOR,
                    vector_space_digest=VECTOR_SPACE_DIGEST,
                ),
            )
        )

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
                resolve_relevance_route(
                    source=source,
                    selected_authority=selected,
                    mounted_runtime=mounted,
                    provider_selection=selection,
                )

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

    def test_plugin_local_authority_can_use_shared_host_local_projection(self) -> None:
        authority = _plugin_local_authority()
        support = _runtime_support(
            authority_kind="plugin_local_provider",
            route_kind=RelevanceRouteKind.HOST_LOCAL_PROJECTION,
            query_mode=RelevanceQueryMode.HOST_VECTOR,
            vector_space_digest=VECTOR_SPACE_DIGEST,
        )
        resolved = resolve_relevance_route(
            source=_source(
                authority=authority,
                routes=(_route("local", RelevanceRouteKind.HOST_LOCAL_PROJECTION),),
            ),
            selected_authority=_selected(authority, "local", None),
            mounted_runtime=_mounted_runtime(
                provider_plugin_id="host.relevance",
                supports=(support,),
            ),
            provider_selection=_selection(data_egress_class="local_process"),
        )

        assert resolved.sealed_route is not None
        self.assertEqual(resolved.sealed_route.provider.provider_plugin_id, "host.relevance")

    def test_runtime_facet_must_remain_in_exact_mount_and_load_result_custody(self) -> None:
        authority = _authority()
        source = _source(authority=authority)
        selected = _selected(authority, "remote", "settings-15")
        selection = _selection(query_mode=RelevanceQueryMode.AUTHORITY_QUERY)
        mounted = _mounted_runtime()
        original = resolve_relevance_route(
            source=source,
            selected_authority=selected,
            mounted_runtime=mounted,
            provider_selection=selection,
        )
        assert original.sealed_route is not None

        replacement = _mounted_runtime().loading_result
        object.__setattr__(mounted, "_loading_result", replacement)
        with self.assertRaises(RelevanceRouteNoLongerCurrent):
            revalidate_relevance_route(
                original.sealed_route,
                source=source,
                selected_authority=selected,
                mounted_runtime=mounted,
            )

        escaped = _mounted_runtime()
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
            resolve_relevance_route(
                source=source,
                selected_authority=selected,
                mounted_runtime=escaped,
                provider_selection=selection,
            )

    def test_ambiguous_exact_runtime_support_fails_closed(self) -> None:
        authority = _authority()
        mounted = _mounted_runtime()
        loading = mounted.loading_result
        facet = loading.relevance_provider_runtime_facets[0]
        object.__setattr__(loading, "relevance_provider_runtime_facets", (facet, facet))

        with self.assertRaisesRegex(
            RelevanceRouteUnavailable,
            "exact relevance provider runtime route",
        ):
            resolve_relevance_route(
                source=_source(authority=authority),
                selected_authority=_selected(authority, "remote", "settings-16"),
                mounted_runtime=mounted,
                provider_selection=_selection(query_mode=RelevanceQueryMode.AUTHORITY_QUERY),
            )

    def test_runtime_facet_artifact_or_support_drift_fences_preseal(self) -> None:
        authority = _authority()
        source = _source(authority=authority)
        selected = _selected(authority, "remote", "settings-17")
        for drift in ("artifact", "provider_identity", "support", "provider_class"):
            with self.subTest(drift=drift):
                mounted = _mounted_runtime()
                resolved = resolve_relevance_route(
                    source=source,
                    selected_authority=selected,
                    mounted_runtime=mounted,
                    provider_selection=_selection(query_mode=RelevanceQueryMode.AUTHORITY_QUERY),
                )
                assert resolved.sealed_route is not None
                facet = mounted.loading_result.relevance_provider_runtime_facets[0]
                if drift == "artifact":
                    object.__setattr__(
                        facet,
                        "_provider_artifact_digest",
                        "sha256:" + "c" * 64,
                    )
                elif drift == "provider_identity":
                    provider = facet.provider
                    object.__setattr__(
                        facet,
                        "_provider",
                        ActiveCapabilityProviderDescriptor(
                            provider_id=provider.provider_id,
                            provider_plugin_id=provider.provider_plugin_id,
                            capability_name=provider.capability_name,
                            risk_class=provider.risk_class,
                        ),
                    )
                elif drift == "support":
                    object.__setattr__(
                        facet,
                        "_route_supports",
                        (
                            _runtime_support(
                                query_mode=RelevanceQueryMode.HOST_VECTOR,
                                vector_space_digest=VECTOR_SPACE_DIGEST,
                            ),
                        ),
                    )
                else:
                    object.__setattr__(
                        facet.route_supports[0],
                        "provider_class",
                        "cloud_api",
                    )
                with self.assertRaises(RelevanceRouteNoLongerCurrent):
                    revalidate_relevance_route(
                        resolved.sealed_route,
                        source=source,
                        selected_authority=selected,
                        mounted_runtime=mounted,
                    )

    def test_provider_class_is_sealed_into_operation_route_and_revalidated(self) -> None:
        authority = _authority()
        source = _source(authority=authority)
        selected = _selected(authority, "remote", "settings-18")
        mounted = _mounted_runtime()
        resolved = resolve_relevance_route(
            source=source,
            selected_authority=selected,
            mounted_runtime=mounted,
            provider_selection=_selection(query_mode=RelevanceQueryMode.AUTHORITY_QUERY),
        )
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
        with self.assertRaises(RelevanceRouteNoLongerCurrent):
            revalidate_relevance_route(
                tampered_route,
                source=source,
                selected_authority=selected,
                mounted_runtime=mounted,
            )

    def test_external_route_requires_a_sealed_settings_revision_before_provider_lookup(
        self,
    ) -> None:
        authority = _authority()

        with self.assertRaisesRegex(
            RelevanceRouteUnavailable,
            "external relevance authority settings",
        ):
            resolve_relevance_route(
                source=_source(authority=authority),
                selected_authority=_selected(authority, "remote", None),
                mounted_runtime=None,
                provider_selection=_selection(query_mode=RelevanceQueryMode.AUTHORITY_QUERY),
            )

    def test_settings_provider_artifact_and_release_drift_fence_sealed_route(self) -> None:
        authority = _authority()
        source = _source(authority=authority)
        selected = _selected(authority, "remote", "settings-11")
        selection = _selection(query_mode=RelevanceQueryMode.AUTHORITY_QUERY)
        mounted = _mounted_runtime()
        original = resolve_relevance_route(
            source=source,
            selected_authority=selected,
            mounted_runtime=mounted,
            provider_selection=selection,
        )
        assert original.dataset is not None
        assert original.sealed_route is not None

        revalidate_relevance_route(
            original.sealed_route,
            source=source,
            selected_authority=selected,
            mounted_runtime=mounted,
        )

        cases = (
            (
                source,
                replace(selected, settings_revision="settings-12"),
                mounted,
            ),
            (
                source,
                selected,
                _mounted_runtime(provider_artifact_digest="sha256:" + "5" * 64),
            ),
            (
                replace(source, source_plugin_version="1.2.4"),
                selected,
                _mounted_runtime(provider_plugin_version="1.2.4"),
            ),
            (
                replace(source, source_manifest_digest="sha256:" + "6" * 64),
                selected,
                _mounted_runtime(provider_manifest_digest="sha256:" + "6" * 64),
            ),
            (
                replace(
                    source,
                    source_runtime_artifact_revision="sha256:" + "a" * 64,
                ),
                selected,
                _mounted_runtime(provider_runtime_revision="sha256:" + "a" * 64),
            ),
            (
                replace(source, source_plugin_version="2.1.0"),
                selected,
                _mounted_runtime(provider_plugin_version="2.1.0"),
            ),
            (
                replace(source, source_manifest_digest="sha256:" + "b" * 64),
                selected,
                _mounted_runtime(provider_manifest_digest="sha256:" + "b" * 64),
            ),
        )
        for current_source, current_selected, current_mounted in cases:
            with self.subTest(
                source_version=current_source.source_plugin_version,
                settings=current_selected.settings_revision,
                provider_version=current_mounted.loading_result.relevance_provider_runtime_facets[
                    0
                ].provider_plugin_version,
                artifact=current_mounted.loading_result.relevance_provider_runtime_facets[
                    0
                ].provider_artifact_digest,
            ):
                current = resolve_relevance_route(
                    source=current_source,
                    selected_authority=current_selected,
                    mounted_runtime=current_mounted,
                    provider_selection=selection,
                )
                assert current.dataset is not None
                assert current.sealed_route is not None
                self.assertEqual(current.dataset.digest, original.dataset.digest)
                self.assertNotEqual(
                    current.sealed_route.operation_route_digest,
                    original.sealed_route.operation_route_digest,
                )
                with self.assertRaises(RelevanceRouteNoLongerCurrent):
                    revalidate_relevance_route(
                        original.sealed_route,
                        source=current_source,
                        selected_authority=current_selected,
                        mounted_runtime=current_mounted,
                    )

        with self.assertRaises(RelevanceRouteNoLongerCurrent):
            revalidate_relevance_route(
                original.sealed_route,
                source=source,
                selected_authority=_selected(authority, "local", "settings-12"),
                mounted_runtime=mounted,
            )

    def test_declaration_coordinate_drift_changes_dataset_and_fences_old_seal(
        self,
    ) -> None:
        authority = _authority()
        source = _source(authority=authority)
        selected = _selected(authority, "remote", "settings-14")
        mounted = _mounted_runtime(
            supports=(
                _runtime_support(
                    authority_kind="external_provider",
                    route_kind=RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER,
                    query_mode=RelevanceQueryMode.AUTHORITY_QUERY,
                ),
                _runtime_support(
                    authority_kind="external_provider",
                    route_kind=RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER,
                    query_mode=RelevanceQueryMode.HOST_VECTOR,
                    vector_space_digest=VECTOR_SPACE_DIGEST,
                ),
            )
        )
        selection = _selection(query_mode=RelevanceQueryMode.AUTHORITY_QUERY)
        original = resolve_relevance_route(
            source=source,
            selected_authority=selected,
            mounted_runtime=mounted,
            provider_selection=selection,
        )
        assert original.dataset is not None
        assert original.sealed_route is not None

        changed_facet = replace(
            source.semantic_facets[0],
            representation_recipe_id="example.record.plain_text.v2",
        )
        changed_authority = _authority(external_record_provider_id="example.records.external_v2")
        cases = (
            (
                replace(source, semantic_facets=(changed_facet,)),
                selected,
                selection,
                "semantic facet",
            ),
            (
                replace(source, authority=changed_authority),
                _selected(changed_authority, "remote", "settings-14"),
                selection,
                "authority mode",
            ),
            (
                replace(
                    source,
                    relevance_routes=_routes(query_mode=RelevanceQueryMode.HOST_VECTOR),
                ),
                selected,
                _selection(),
                "relevance route",
            ),
        )
        for changed_source, changed_selection, changed_provider_selection, label in cases:
            with self.subTest(coordinate=label):
                current = resolve_relevance_route(
                    source=changed_source,
                    selected_authority=changed_selection,
                    mounted_runtime=mounted,
                    provider_selection=changed_provider_selection,
                )
                assert current.dataset is not None
                assert current.sealed_route is not None
                self.assertNotEqual(current.dataset.digest, original.dataset.digest)
                self.assertNotEqual(
                    current.sealed_route.operation_route_digest,
                    original.sealed_route.operation_route_digest,
                )
                with self.assertRaises(RelevanceRouteNoLongerCurrent):
                    revalidate_relevance_route(
                        original.sealed_route,
                        source=changed_source,
                        selected_authority=changed_selection,
                        mounted_runtime=mounted,
                    )

    def test_domain_record_adapter_uses_existing_authority_resolution(self) -> None:
        authority = _authority()
        activated = _activated_record(authority=authority)
        selected = _selected(authority, "remote", "settings-13")
        source = _source(authority=authority)
        mounted = _mounted_runtime()
        selection = _selection(query_mode=RelevanceQueryMode.AUTHORITY_QUERY)
        with (
            patch(
                "branespace.app.services.relevance.sources.domain_records."
                "resolve_activated_domain_record_type",
                return_value=activated,
            ) as resolve_record,
            patch(
                "branespace.app.services.relevance.sources.domain_records."
                "resolve_current_activated_relevance_source",
                return_value=source,
            ) as resolve_source,
            patch(
                "branespace.app.services.relevance.sources.domain_records.resolve_domain_record_authority",
                return_value=selected,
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
            patch(
                "branespace.app.services.relevance.sources.domain_records."
                "resolve_activated_domain_record_type",
                return_value=current,
            ),
            patch(
                "branespace.app.services.relevance.sources.domain_records."
                "resolve_current_activated_relevance_source",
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
            patch(
                "branespace.app.services.relevance.sources.domain_records."
                "resolve_activated_domain_record_type",
                return_value=activated,
            ),
            patch(
                "branespace.app.services.relevance.sources.domain_records."
                "resolve_current_activated_relevance_source",
                return_value=foreign_source,
            ),
            patch(
                "branespace.app.services.relevance.sources.domain_records.resolve_domain_record_authority",
            ) as resolve_authority,
            self.assertRaisesRegex(RelevanceRouteUnavailable, "do not belong"),
        ):
            resolve_domain_record_relevance_route(
                app_home=Path("/fixture/home"),
                storage_session=None,
                plugin_source_roots=(Path("/fixture/plugins"),),
                activated=activated,
            )
        resolve_authority.assert_not_called()

    def test_activated_source_catalog_binds_release_runtime_authority_and_digests(
        self,
    ) -> None:
        authority = _authority()
        plugin = SimpleNamespace(
            plugin_id="example.records",
            version="1.2.3",
            manifest_digest=SOURCE_MANIFEST_DIGEST,
            runtime_artifact_revision=SOURCE_RUNTIME_REVISION,
            manifest=SimpleNamespace(
                semantic_facets=_facets(),
                relevance_routes=_routes(),
                domain_record_authority=authority,
                domain_record_types=(object(),),
            ),
        )
        status = SimpleNamespace(event_sequence=23)
        with (
            patch(
                "branespace.app.services.relevance.sources.catalog.discover_source_plugins",
                return_value=SimpleNamespace(),
            ),
            patch(
                "branespace.app.services.relevance.sources.catalog.discover_activation_manifest_candidates",
                return_value=(),
            ),
            patch(
                "branespace.app.services.relevance.sources.catalog.lifecycle_records_for_home",
                return_value=((), None),
            ),
            patch(
                "branespace.app.services.relevance.sources.catalog.activation_statuses_for_home",
                return_value=({"example.records": status}, None),
            ),
            patch(
                "branespace.app.services.relevance.sources.catalog.currently_activated_plugin_manifests",
                return_value=(plugin,),
            ),
        ):
            sources = list_activated_relevance_sources(
                app_home=Path("/fixture/home"),
                plugin_source_roots=(Path("/fixture/plugins"),),
            )

        self.assertEqual(len(sources), 1)
        source = sources[0]
        self.assertEqual(source.activation_lifecycle_revision, 23)
        self.assertEqual(source.source_manifest_digest, SOURCE_MANIFEST_DIGEST)
        self.assertEqual(source.source_runtime_artifact_revision, SOURCE_RUNTIME_REVISION)
        self.assertEqual(source.authority, authority)
        self.assertRegex(
            source.semantic_facet_set_digest or "",
            r"^sha256:[0-9a-f]{64}$",
        )
        self.assertRegex(
            source.relevance_route_set_digest or "",
            r"^sha256:[0-9a-f]{64}$",
        )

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
