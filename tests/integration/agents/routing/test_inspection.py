"""Inspector uses exact mounted registration and settings without provider calls."""

from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from branespace.app.services.agents.routing.inspection import (
    RouterBindingUnavailable,
    inspect_router_binding,
)
from branespace.app.services.extensions.management.lifecycle.commands import (
    disable_plugin,
    enable_plugin,
)
from branespace.app.services.extensions.management.settings.commands import replace_plugin_settings

from .runtime_fixture import (
    MODEL_ID,
    MODEL_PROVIDER,
    ROUTER_AVAILABLE,
    ROUTER_PLUGIN,
    RuntimeFixture,
)


@unittest.skipUnless(ROUTER_AVAILABLE, "Set BRANESPACE_PROFILE_ROUTER_SOURCE to the plugin source")
class MountedRoutingInspectionTests(unittest.TestCase):
    def fixture(self, **kwargs):
        fixture = RuntimeFixture(**kwargs)
        self.addCleanup(fixture.close)
        return fixture

    def test_real_mounted_route_and_settings_resolve_without_reload_or_model_call(self):
        fixture = self.fixture()
        with patch(
            "branespace.app.services.agents.routing.inspection.load_plugin_runtime_providers",
            side_effect=AssertionError("mounted inspection must not reload plugins"),
        ):
            binding = fixture.binding()
            binding.require_runtime_current(fixture.home, (fixture.root,))
        self.assertIs(binding.runtime, fixture.runtime)
        self.assertEqual(
            binding.display_name,
            json.loads((fixture.root / "profile.router" / "plugin.json").read_text())["name"],
        )
        self.assertFalse(
            fixture.runtime.active_capabilities.has_plugin("ai.branespace.core.conversations")
        )
        self.assertEqual(binding.classifier.model_id, MODEL_ID)
        self.assertEqual(binding.classifier.provider_id, MODEL_PROVIDER)
        self.assertEqual(binding.settings_revision, fixture.settings.revision)
        self.assertEqual(fixture.model_calls(), [])
        with self.assertRaises(TypeError):
            binding.plugin_settings["settings"]["routing_guidance"] = "mutation"

    def test_optional_classifier_is_explicit_and_performs_no_model_call(self):
        fixture = self.fixture(classifier=False, optional_classifier=True)
        self.assertIsNone(fixture.binding().classifier)
        self.assertEqual(fixture.model_calls(), [])

    def test_router_inspection_uses_one_read_and_joins_the_callers_boundary(self):
        from branespace.data_layer.common.transactions.connections import StorageVisitCounter

        fixture = self.fixture()
        counter = StorageVisitCounter()
        with counter.capture():
            expected = fixture.binding()
        self.assertEqual(counter.snapshot()["visits"], 1)
        with (
            fixture.storage_provider.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
        ):
            joined = StorageVisitCounter()
            with joined.capture():
                binding = inspect_router_binding(
                    fixture.home,
                    fixture.router_provider_id,
                    (fixture.root,),
                    fixture.mounted,
                    storage_provider=fixture.storage_provider,
                    storage_session=session,
                )
            self.assertEqual(joined.snapshot()["visits"], 0)
            self.assertEqual(binding.settings_revision, expected.settings_revision)
            self.assertEqual(
                (
                    binding.classifier.provider_id,
                    binding.classifier.model_id,
                    binding.classifier.authority_scope,
                ),
                (
                    expected.classifier.provider_id,
                    expected.classifier.model_id,
                    expected.classifier.authority_scope,
                ),
            )
        with self.assertRaises(RouterBindingUnavailable):
            inspect_router_binding(
                fixture.home,
                fixture.router_provider_id,
                (fixture.root,),
                fixture.mounted,
                storage_provider=fixture.storage_provider,
                storage_session=session,
            )
        self.assertEqual(fixture.model_calls(), [])

    def test_required_classifier_is_rejected_before_profile_creation_or_model_work(self):
        fixture = self.fixture(save_settings=False)
        with self.assertRaises(RouterBindingUnavailable):
            fixture.binding()
        self.assertEqual(fixture.profiles.choices()[0], ())
        with self.assertRaises(RouterBindingUnavailable):
            fixture.create_profile()
        self.assertEqual(fixture.model_calls(), [])

    def test_router_inspection_joins_a_live_writer_but_rejects_its_closed_scope(self):
        from branespace.data_layer.common.transactions.connections import StorageVisitCounter

        fixture = self.fixture()
        with fixture.storage_provider.session() as session, session.transaction() as scope:
            visits = StorageVisitCounter()
            with visits.capture():
                binding = inspect_router_binding(
                    fixture.home,
                    fixture.router_provider_id,
                    (fixture.root,),
                    fixture.mounted,
                    storage_provider=fixture.storage_provider,
                    storage_session=session,
                    transaction_scope=scope,
                )
                binding.require_current(session, scope=scope)
            self.assertEqual(visits.snapshot()["visits"], 0)
        with self.assertRaises(RouterBindingUnavailable):
            inspect_router_binding(
                fixture.home,
                fixture.router_provider_id,
                (fixture.root,),
                fixture.mounted,
                storage_provider=fixture.storage_provider,
                storage_session=session,
                transaction_scope=scope,
            )
        self.assertEqual(fixture.model_calls(), [])

    def test_plain_inference_leaf_cannot_substitute_for_structured_contract(self):
        fixture = self.fixture(structured=False)
        with self.assertRaises(RouterBindingUnavailable):
            fixture.binding()
        self.assertEqual(fixture.model_calls(), [])

    def test_two_declared_classifier_selectors_are_rejected_even_when_unset(self):
        fixture = self.fixture(classifier=False, second_selector=True, optional_classifier=True)
        with self.assertRaises(RouterBindingUnavailable):
            fixture.binding()
        self.assertEqual(fixture.model_calls(), [])

    def test_disable_enable_changeback_does_not_reanimate_retained_binding(self):
        fixture = self.fixture()
        binding = fixture.binding()
        disable_plugin(home=fixture.home, plugin_id=ROUTER_PLUGIN, command_origin="local.cli")
        enable_plugin(home=fixture.home, plugin_id=ROUTER_PLUGIN, command_origin="local.cli")
        with self.assertRaises(ValueError):
            binding.require_runtime_current(fixture.home, (fixture.root,))
        self.assertEqual(fixture.model_calls(), [])

    def test_settings_revision_change_rejects_existing_profile_before_egress(self):
        fixture = self.fixture()
        fixture.create_profile()
        replace_plugin_settings(
            storage_provider=fixture.storage_provider,
            home=fixture.home,
            plugin_source_roots=(fixture.root,),
            plugin_id=ROUTER_PLUGIN,
            settings={
                "classifier_model": {"provider_id": MODEL_PROVIDER, "model_id": MODEL_ID},
                "routing_guidance": "Changed explicit guidance.",
            },
            expected_revision=fixture.settings.revision,
            command_origin="local.cli",
        )
        result = fixture.invoke()
        self.assertEqual(result.state, "failed", result)
        self.assertEqual(fixture.model_calls(), [])

    def test_foreign_home_and_unknown_provider_fail_closed(self):
        fixture = self.fixture()
        for home, provider in (
            (fixture.home, "ai.example.absent"),
            (fixture.directory / "foreign", "ai.branespace.profile.router.default"),
        ):
            with (
                self.subTest(home=home.name),
                self.assertRaises((RouterBindingUnavailable, ValueError)),
            ):
                inspect_router_binding(
                    home,
                    provider,
                    (fixture.root,),
                    fixture.mounted,
                    storage_provider=fixture.storage_provider,
                )
        self.assertEqual(fixture.model_calls(), [])

    def test_http_review_reports_settings_drift_and_requires_explicit_save_then_review(self):
        from contextlib import closing
        from dataclasses import asdict
        from types import SimpleNamespace
        from uuid import uuid4

        from fastapi import FastAPI
        from starlette.testclient import TestClient

        from branespace.app.server.features.agents.routing_profiles import (
            AppRoutingProfilesEndpoint,
        )
        from branespace.data_layer.sqlite.database.manager import (
            connect_readonly_database,
            database_path,
        )
        from branespace.kernel.domain.governance.http_command_authority import (
            LocalHttpCommandAuthorityDecision,
        )
        from branespace.surfaces.http.application.dependencies import get_http_services
        from branespace.surfaces.http.features.agents.routing_profiles.routes import router

        fixture = self.fixture()
        profile = fixture.create_profile()
        endpoint = AppRoutingProfilesEndpoint(
            home=fixture.home,
            plugin_source_roots=(fixture.root,),
            mounted_runtime=fixture.mounted,
            presenter_registry=SimpleNamespace(resolve_active_successor=lambda **kwargs: object()),
            shell_origin="http://localhost:5173",
            storage_provider=fixture.storage_provider,
        )
        self.addCleanup(endpoint.close)
        services = SimpleNamespace(
            routing_profiles_endpoint=endpoint,
            local_http_command_authority_verifier=SimpleNamespace(
                verify=lambda **kwargs: LocalHttpCommandAuthorityDecision(
                    True, "fixture", f"app_home:{fixture.home}"
                )
            ),
        )
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_http_services] = lambda: services
        headers = {
            "Authorization": "Bearer fixture",
            "Origin": "http://localhost:5173",
            "Branespace-Presenter-Session-Id": str(uuid4()),
        }
        path = "/api/v1/routing-profiles/" + profile.profile_id
        settings = replace_plugin_settings(
            storage_provider=fixture.storage_provider,
            home=fixture.home,
            plugin_source_roots=(fixture.root,),
            plugin_id=ROUTER_PLUGIN,
            settings={
                "classifier_model": {"provider_id": MODEL_PROVIDER, "model_id": MODEL_ID},
                "routing_guidance": "Changed explicit guidance.",
            },
            expected_revision=fixture.settings.revision,
            command_origin="local.cli",
        )

        def event_count():
            with closing(connect_readonly_database(database_path(fixture.home))) as connection:
                return connection.execute("SELECT count(*) FROM events").fetchone()[0]

        with TestClient(app) as client:
            before = event_count()
            for _ in range(2):
                response = client.get(
                    path + "/review",
                    headers=headers,
                    params={"expected_revision": profile.revision},
                )
                self.assertEqual(response.status_code, 409, response.text)
                self.assertEqual(
                    response.json(), {"detail": {"code": "routing_profile_router_changed"}}
                )
                self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertEqual(event_count(), before)
            saved = client.put(
                path,
                headers=headers,
                json=dict(
                    expected_revision=profile.revision,
                    display_name=profile.document.display_name,
                    router_provider_id=profile.document.router_provider_id,
                    candidates=[asdict(candidate) for candidate in profile.document.candidates],
                    fallback_alias=profile.document.fallback_alias,
                    compaction_provider_id=profile.document.compaction_provider_id,
                    compaction_provider_plugin_id=profile.document.compaction_provider_plugin_id,
                    context_strategy=profile.document.context_strategy,
                    idempotency_key="explicit-rebind",
                ),
            )
            self.assertEqual(saved.status_code, 200, saved.text)
            fresh = saved.json()["profile"]
            self.assertEqual(fresh["router_settings_revision"], settings.revision)
            self.assertNotEqual(fresh["revision"], profile.revision)
            stale = client.get(
                path + "/review", headers=headers, params={"expected_revision": profile.revision}
            )
            self.assertEqual(stale.status_code, 409, stale.text)
            self.assertEqual(stale.json(), {"detail": {"code": "routing_profile_revision_changed"}})
            before = event_count()
            reviewed = client.get(
                path + "/review", headers=headers, params={"expected_revision": fresh["revision"]}
            )
            self.assertEqual(reviewed.status_code, 200, reviewed.text)
            self.assertEqual(event_count(), before)
            self.assertEqual(
                {item["role"]: item["grant_status"] for item in reviewed.json()["requirements"]},
                {
                    "routing_disclosure": "missing",
                    "classifier_model": "active",
                    "context_compaction": "missing",
                    "compaction_summary": "active",
                },
            )
            self.assertTrue(
                all(item["state"] == "current" for item in reviewed.json()["destinations"])
            )
        self.assertEqual(fixture.model_calls(), [])
