"""Combined consent reaches the same saved routing readiness used by a new view."""

import asyncio
import json
import unittest
from dataclasses import asdict, replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.routing_profiles.reviews import (
    routing_profile_availability,
    routing_profile_readiness,
)
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolAuthorityToolsChanged,
)
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.kernel.domain.agents.presets.routing_presets import RoutingProfileCandidate
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
)
from branespace.kernel.domain.model_context.authority import ContextCompactionAuthorityScope
from branespace.kernel.domain.models.model_inference_authority import ModelInferenceAuthorityScope
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from branespace.surfaces.http.features.agents.sequential_presets.function_tool_schemas import (
    FunctionToolPresetCreateRequest,
)
from tests.integration.agents.function_tools.profiles.test_http_presets import OPTIONS, PATH
from tests.integration.agents.function_tools.profiles.test_saved_presets import LATER, ORIGIN
from tests.integration.extensions.settings import test_http_update_setup_permissions as permissions
from tests.support.plugins.lifecycle import install_enable_activate_plugin


class UpdateSetupRoutingRenewalTests(unittest.TestCase):
    def setUp(self):
        self.web = permissions.HttpUpdateSetupPermissionTests()
        self.addCleanup(self.web.doCleanups)
        self.web.setUp()
        self.web.headers["Accept"] = "application/json; profile=routing-updates"
        self.leaf = self.web.runtime.preset
        self.owner = self.web.endpoint._permissions.profiles.routers
        self.profiles = self.owner._profiles
        self.binding = SimpleNamespace(
            runtime=self.web.runtime.mounted.loading_result,
            classifier=None,
            provider_id="fixture.router",
            plugin_id="fixture.router.plugin",
            manifest_digest="sha256:" + "1" * 64,
            runtime_artifact_revision="revision1",
            settings_revision=None,
            require_current=lambda *_, **__: None,
            require_session_current=lambda *_: None,
            require_runtime_current=lambda *_, **__: None,
        )
        self.enterContext(
            patch(
                "branespace.app.services.agents.routing_profiles.service.inspect_router_binding",
                return_value=self.binding,
            )
        )
        self.candidate = RoutingProfileCandidate(
            "profile_1",
            SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
            self.leaf.preset_id,
            self.leaf.revision,
            "Use for tools and local files",
        )
        self.router, _ = self.profiles.mutate(
            operation="create",
            command_origin="local.http",
            idempotency_key="create-router",
            display_name="my router",
            router_provider_id=self.binding.provider_id,
            candidates=(self.candidate,),
            fallback_alias=self.candidate.alias,
        )
        self.key = f"routing_profile:{self.router.profile_id}"

    def renew_leaf(self, leaf, **changes):
        # A new model observation changes the saved binding revision while preserving
        # the selected model, tool operations and their access.
        bindings = SavedToolBindingSet(
            tuple(
                SavedToolBinding(dict(row.payload, tool_options_snapshot_id=str(uuid4())))
                for row in leaf.document.function_tool_bindings.bindings
            )
        )
        return self.web.runtime.preset_service.replace(
            preset_id=leaf.preset_id,
            expected_revision=leaf.revision,
            document=replace(leaf.document, function_tool_bindings=bindings, **changes),
            timestamp=LATER,
            **ORIGIN,
        ).record

    def row(self, review):
        return next(entry for entry in review["entries"] if entry["owner_key"] == self.key)

    def receipts(self, previous, saved):
        return [
            dict(
                profile_id=saved.preset_id,
                previous_revision=previous.revision,
                revision=saved.revision,
            )
        ]

    def assert_available(self, destination):
        current = self.profiles.get(self.router.profile_id)
        self.assertNotEqual(current.revision, self.router.revision)
        self.assertEqual(
            current.document,
            replace(
                self.router.document,
                candidates=(replace(self.candidate, preset_revision=destination.revision),),
                router_runtime_artifact_revision=self.binding.runtime_artifact_revision,
            ),
        )
        self.assertEqual(routing_profile_availability(self.profiles, current), "available")
        self.assertEqual(self.row(self.web.review())["state"], "ready")
        self.web.assert_no_effects()

    def test_already_stale_router_saved_and_authorized_in_one_click(self):
        saved = self.renew_leaf(self.leaf)
        self.assertEqual(
            routing_profile_availability(self.profiles, self.router), "configuration_changed"
        )
        before = self.web.digest()
        with patch.dict(self.web.headers, {"Accept": "application/json"}):
            legacy = self.web.review()
        self.assertEqual(self.row(legacy)["state"], "needs_attention")
        self.assertNotIn("routing_destinations", self.row(legacy))
        review = self.web.review()
        row = self.row(review)
        self.assertEqual(self.web.digest(), before)
        self.assertEqual(
            (row["state"], row["reason_code"]), ("eligible", "routing_profile_renewal")
        )
        details = [
            note for requirement in row["requirements"] for note in requirement["disclosures"]
        ]
        self.assertTrue(
            any(
                saved.document.display_name in note
                and saved.document.model_id in note
                and "(fallback)" in note
                for note in details
            )
        )
        response = self.web.authorize(review, self.key)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            {
                event.payload["authority_scope_digest"]
                for event in self.web.runtime.events.list_events()
                if event.event_type == permissions.SCOPED_PERMISSION_GRANTED_EVENT_TYPE
                and event.payload["capability_name"] == "profile.route"
            },
            {
                r["authority_scope_digest"]
                for r in row["requirements"]
                if r["capability_name"] == "profile.route"
            },
        )
        self.assert_available(saved)
        self.assertEqual(self.web.authorize(review, self.key).status_code, 409)

    def test_updated_tool_plugin_marks_its_exact_destination_before_submission(self):
        self.assertEqual(self.web.authorize(self.web.review(), self.key).status_code, 200)
        runtime = self.binding.runtime
        saved = self.leaf.document.function_tool_bindings.bindings[0].payload
        releases = tuple(
            replace(release, runtime_artifact_revision="sha256:" + "e" * 64)
            if release.plugin_id == saved["provider_plugin_id"]
            else release
            for release in runtime.activated_manifest_digests
        )
        self.binding.runtime = replace(runtime, activated_manifest_digests=releases)
        state, (affected,) = routing_profile_readiness(self.profiles, self.router)
        self.assertEqual(state, "destination_tools_changed")
        self.assertEqual(affected.display_name, self.leaf.document.display_name)
        self.assertEqual(affected.repair_plugin_id, saved["provider_plugin_id"])
        surface = {
            name: self.web.request[name]
            for name in ("authority_scope", "shell_origin", "presenter_session_id")
        }
        review = self.owner.inspect(
            profile_id=self.router.profile_id, expected_revision=self.router.revision, **surface
        )
        (destination,) = review.destinations
        self.assertEqual(destination.reason, "routing_destination_tools_changed")
        self.assertEqual(destination.resolved.record, self.leaf)
        self.assertEqual(
            self.row(self.web.review())["reason_code"], "routing_destination_tools_changed"
        )
        self.binding.runtime = runtime
        self.assertEqual(routing_profile_availability(self.profiles, self.router), "available")

    def upgrade_selected_plugin(self, *, remove_projection):
        web, harness = self.web, self.web.runtime
        (binding,) = self.leaf.document.function_tool_bindings.bindings
        plugin_id = binding.payload["provider_plugin_id"]
        web.context["updated_plugin_ids"] = [plugin_id]
        for key in (web.owner(), self.key):
            response = web.authorize(web.review(), key)
            self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(all(row["state"] == "ready" for row in web.review()["entries"]))
        asyncio.run(harness.mounted.stop())
        disable_plugin(home=harness.home, plugin_id=plugin_id, command_origin="local.http")
        source = harness.root / plugin_id
        manifest = source / "plugin.json"
        old = json.loads(manifest.read_text())
        self.assertEqual(old["version"], "0.1.0")
        manifest.write_text(json.dumps(old | {"version": "0.1.1"}))
        if remove_projection:
            module = source / "runtime.py"
            lines = module.read_text().splitlines(keepends=True)
            declaration = f"'projection_id': '{binding.payload['projection_id']}'"
            (removed,) = [
                line
                for line in lines
                if "declare_agent_tool_projection" in line and declaration in line
            ]
            module.write_text("".join(line for line in lines if line != removed))
        install_enable_activate_plugin(
            harness.home, plugin_id, harness.root, require_activated=True
        )
        harness.mounted = mount_plugin_runtime(
            home=harness.home,
            source_roots=(harness.root,),
            loading_result=load_plugin_runtime_providers(
                home=harness.home, plugin_source_roots=(harness.root,)
            ),
        )
        web.open_shell()
        web.context["updated_plugin_ids"] = [plugin_id]
        web.headers["Accept"] = "application/json; profile=routing-updates"
        self.profiles = web.endpoint._permissions.profiles.routers._profiles
        self.binding.runtime = harness.mounted.loading_result

    def check_mounted_upgrade(self, *, remove_projection):
        web = self.web
        self.upgrade_selected_plugin(remove_projection=remove_projection)
        web.headers["Prefer"] = "include-setup-readiness"
        review = web.review()
        self.assertFalse(review["setup_complete"])
        self.assertEqual(self.row(review)["reason_code"], "routing_destination_tools_changed")
        (agent,) = [row for row in review["entries"] if row["owner_key"] == web.owner()]
        self.assertEqual(agent["reason_code"], "profile_binding_changed")
        self.assertEqual(
            routing_profile_availability(self.profiles, self.router), "destination_tools_changed"
        )

        def read(path, **params):
            response = web.client.get(path, params=params, headers=web.headers)
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()

        path = f"{PATH}/{self.leaf.preset_id}"
        saved = read(path)
        (original,) = saved["function_tool_bindings"]
        selected_model = {
            key: saved[key] for key in ("execution_profile", "model_provider_id", "model_id")
        }
        params = dict(
            **selected_model, preset_id=saved["preset_id"], preset_revision=saved["revision"]
        )
        preview = read(OPTIONS, purpose="preview", **params)
        page = read(OPTIONS, purpose="selection", **params)
        options = [
            row for row in page["options"] if row["selection_key"] == original["selection_key"]
        ]
        self.assertEqual(
            [row["review_digest"] for row in page["options"]],
            [row["review_digest"] for row in preview["options"]],
        )
        # A similar tool published by the same plugin is never a replacement for a missing one.
        self.assertGreater(len(page["options"]), len(options))
        if remove_projection:
            self.assertEqual(options, [])
        else:
            (current,) = options
            self.assertNotEqual(current["tool_scope_digest"], original["tool_scope_digest"])
        composition = read(
            "/api/v1/agent-run-sequential-function-tool-composition-options",
            execution_profile=saved["execution_profile"],
        )
        (computer,) = [
            row
            for row in composition["computer_options"]
            if row["computer_selection_id"] == saved["computer_selection_id"]
        ]
        command = {
            key: value
            for key, value in saved.items()
            if key in FunctionToolPresetCreateRequest.model_fields
        }
        command.update(
            expected_revision=saved["revision"],
            computer_resource_reference=computer["resource_reference"],
            tool_options_snapshot_id=page["tool_options_snapshot_id"],
            tool_binding_ids=[row["binding_id"] for row in options],
        )
        if remove_projection:
            # The Shell keeps this navigation hint before a confirmed removal, including after reload.
            web.context["affected_profile_ids"] = [saved["preset_id"]]
        response = web.client.put(path, json=command, headers=web.headers)
        self.assertEqual(response.status_code, 200, response.text)
        updated = response.json()["preset"]
        self.assertNotEqual(updated["revision"], saved["revision"])
        self.assertEqual(
            [row["selection_key"] for row in updated["function_tool_bindings"]],
            [row["selection_key"] for row in options],
        )
        self.assertTrue(all(updated[key] == saved[key] for key in command if key in saved))
        # Renewing the router first severs its last old-plugin dependency too.
        for key in (self.key, web.owner()):
            current = web.review()
            (entry,) = [item for item in current["entries"] if item["owner_key"] == key]
            self.assertEqual(entry["state"], "eligible")
            response = web.authorize(current, key)
            self.assertEqual(response.status_code, 200, response.text)
        final = web.review()
        self.assertTrue(final["setup_complete"])
        self.assertEqual(
            {row["owner_key"]: row["state"] for row in final["entries"]},
            {self.key: "ready", web.owner(): "ready"},
        )
        with self.profiles.read() as session:
            destination = session.agent_profile_presets.get(self.leaf.preset_id)
        self.assertEqual(destination.revision, updated["revision"])
        self.assert_available(destination)

    def test_mounted_plugin_upgrade_recovers_the_same_agent_and_router_through_http(self):
        self.check_mounted_upgrade(remove_projection=False)

    def test_mounted_plugin_removing_a_tool_can_be_reviewed_and_recovered_through_http(self):
        self.check_mounted_upgrade(remove_projection=True)

    def test_current_router_can_follow_a_confirmed_save_in_same_review(self):
        first = self.web.review()
        self.assertEqual(self.web.authorize(first, self.key).status_code, 200)
        with patch.object(
            self.web.grants,
            "inspect_status",
            side_effect=FunctionToolAuthorityToolsChanged("changed"),
        ):
            review = self.web.review()
        row = self.row(review)
        self.assertEqual(row["state"], "ready")
        self.assertEqual(
            row["routing_destinations"],
            [
                dict(
                    family=self.candidate.family,
                    profile_id=self.leaf.preset_id,
                    profile_revision=self.leaf.revision,
                )
            ],
        )
        saved = self.renew_leaf(self.leaf)
        response = self.web.authorize(
            review, self.key, renewed_destinations=self.receipts(self.leaf, saved)
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assert_available(saved)

    def test_prior_and_same_review_revisions_can_be_renewed_together(self):
        intermediate = self.renew_leaf(self.leaf)
        with patch.object(
            self.web.grants,
            "inspect_status",
            side_effect=FunctionToolAuthorityToolsChanged("changed"),
        ):
            review = self.web.review()
        self.assertEqual(self.row(review)["reason_code"], "routing_profile_renewal")
        saved = self.renew_leaf(intermediate)
        response = self.web.authorize(
            review, self.key, renewed_destinations=self.receipts(intermediate, saved)
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assert_available(saved)

    def test_two_selected_routers_consume_the_same_confirmed_destination_save(self):
        other, _ = self.profiles.mutate(
            operation="create",
            command_origin="local.http",
            idempotency_key="create-other-router",
            display_name="Research router",
            router_provider_id=self.binding.provider_id,
            candidates=(self.candidate,),
            fallback_alias=None,
        )
        with patch.object(
            self.web.grants,
            "inspect_status",
            side_effect=FunctionToolAuthorityToolsChanged("changed"),
        ):
            review = self.web.review()
        saved = self.renew_leaf(self.leaf)
        for record in (self.router, other):
            response = self.web.authorize(
                review,
                f"routing_profile:{record.profile_id}",
                renewed_destinations=self.receipts(self.leaf, saved),
            )
            self.assertEqual(response.status_code, 200, response.text)
            current = self.profiles.get(record.profile_id)
            self.assertEqual(
                current.document.candidates,
                (replace(self.candidate, preset_revision=saved.revision),),
            )
            self.assertEqual(current.document.fallback_alias, record.document.fallback_alias)
            self.assertEqual(routing_profile_availability(self.profiles, current), "available")
        self.web.assert_no_effects()

    def test_changed_model_unreviewed_or_unconfirmed_version_cannot_be_substituted(self):
        with patch.object(
            self.web.grants,
            "inspect_status",
            side_effect=FunctionToolAuthorityToolsChanged("changed"),
        ):
            review = self.web.review()
        saved = self.renew_leaf(self.leaf, model_id="different-model")
        before = self.web.digest()
        self.assertEqual(
            self.web.authorize(
                review, self.key, renewed_destinations=self.receipts(self.leaf, saved)
            ).status_code,
            409,
        )
        self.assertEqual(self.web.digest(), before)
        # A second, otherwise valid edit after a fresh review is also outside that review.
        review = self.web.review()
        self.renew_leaf(saved)
        before = self.web.digest()
        self.assertEqual(self.web.authorize(review, self.key).status_code, 409)
        self.assertEqual(self.web.digest(), before)
        self.assertEqual(self.profiles.get(self.router.profile_id), self.router)

    def test_provider_update_and_lost_presenter_roll_back_router_and_grants_together(self):
        self.binding.runtime_artifact_revision = "revision2"
        review = self.web.review()
        self.assertEqual(self.row(review)["reason_code"], "routing_profile_renewal")
        before = self.web.digest()
        # The writer rechecks the presenter after both the save and grant.
        guard = self.web.endpoint._permissions.require_surface
        checks = []

        def require_surface(**values):
            if values.get("_storage_session") is not None:
                checks.append(True)
                if len(checks) == 2:
                    raise permissions.UpdateSetupUnavailable
            return guard(**values)

        with patch.object(
            self.web.endpoint._permissions, "require_surface", side_effect=require_surface
        ):
            response = self.web.authorize(review, self.key)
        self.assertNotEqual(response.status_code, 200)
        self.assertEqual(len(checks), 2)
        self.assertEqual(self.web.digest(), before)
        fresh = self.web.review()
        self.assertEqual(self.web.authorize(fresh, self.key).status_code, 200)
        self.assert_available(self.leaf)

    def test_missing_destination_stays_in_individual_setup(self):
        self.web.runtime.preset_service.delete(
            preset_id=self.leaf.preset_id,
            expected_revision=self.leaf.revision,
            timestamp=LATER,
            **ORIGIN,
        )
        before = self.web.digest()
        review = self.web.review()
        self.assertEqual(self.row(review)["state"], "needs_attention")
        self.assertEqual(self.web.authorize(review, self.key).status_code, 409)
        self.assertEqual(self.web.digest(), before)

    def test_revoking_old_routing_access_stops_a_same_batch_replacement(self):
        self.assertEqual(self.web.authorize(self.web.review(), self.key).status_code, 200)
        with patch.object(
            self.web.grants,
            "inspect_status",
            side_effect=FunctionToolAuthorityToolsChanged("changed"),
        ):
            review = self.web.review()
        surface = {
            name: self.web.request[name]
            for name in ("authority_scope", "shell_origin", "presenter_session_id")
        }
        prior = self.owner.inspect(
            profile_id=self.router.profile_id, expected_revision=self.router.revision, **surface
        )
        grant = next(
            request.grant for role, request, _, _ in prior.requests if role == "routing_disclosure"
        )
        saved = self.renew_leaf(self.leaf)
        with self.web.storage.session() as session:
            ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            ).revoke(**asdict(grant), actor_id="fixture")
        before = self.web.digest()
        response = self.web.authorize(
            review, self.key, renewed_destinations=self.receipts(self.leaf, saved)
        )
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.web.digest(), before)
        self.assertEqual(self.profiles.get(self.router.profile_id), self.router)

    def test_classifier_and_both_context_permissions_follow_only_the_reviewed_versions(self):
        scope = ModelInferenceAuthorityScope.from_parts(
            provider_id="fixture.model",
            provider_plugin_id="fixture.model.plugin",
            provider_class="deterministic_test",
            model_id="synthetic",
            data_egress_class="local_process",
            connection_type_id=None,
        )
        self.binding.classifier = SimpleNamespace(
            provider_id="fixture.model",
            model_id="synthetic",
            provider_plugin_id="fixture.model.plugin",
            authority_scope=scope,
        )

        def selection(*, record, **_):
            doc = record.document
            authority = ContextCompactionAuthorityScope(
                record.preset_id,
                record.revision,
                doc.compaction_provider_id,
                doc.compaction_provider_plugin_id,
                "release",
                scope.schema_id,
                scope.digest,
                strategy=getattr(doc, "context_strategy", "compact"),
            )
            return SimpleNamespace(
                authority=authority, summary_authority=scope, configuration_revision="policy"
            )

        self.enterContext(
            patch(
                "branespace.app.services.models.context.provider.read_compaction_selection",
                selection,
            )
        )
        compaction = dict(
            compaction_provider_id="fixture.compact",
            compaction_provider_plugin_id="fixture.compact.plugin",
        )
        self.leaf = self.renew_leaf(self.leaf, **compaction)
        self.candidate = replace(self.candidate, preset_revision=self.leaf.revision)
        self.router, _ = self.profiles.mutate(
            operation="replace",
            profile_id=self.router.profile_id,
            expected_revision=self.router.revision,
            command_origin="local.http",
            idempotency_key="add-context",
            display_name="my router",
            router_provider_id=self.binding.provider_id,
            candidates=(self.candidate,),
            fallback_alias=self.candidate.alias,
            context_strategy="recent",
            **compaction,
        )
        with patch.object(
            self.web.grants,
            "inspect_status",
            side_effect=FunctionToolAuthorityToolsChanged("changed"),
        ):
            review = self.web.review()
        initial = self.row(review)["requirements"]
        saved = self.renew_leaf(self.leaf)
        response = self.web.authorize(
            review, self.key, renewed_destinations=self.receipts(self.leaf, saved)
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assert_available(saved)
        current = self.row(self.web.review())["requirements"]

        def scopes(rows, capability):
            return {
                row["authority_scope_digest"]
                for row in rows
                if row["capability_name"] == capability
            }

        self.assertEqual(len(scopes(current, "context.compact")), 2)
        self.assertTrue(
            scopes(current, "context.compact").isdisjoint(scopes(initial, "context.compact"))
        )
        self.assertEqual(scopes(initial, "model.infer"), scopes(current, "model.infer"))
        self.assertTrue(all(row["grant_status"] == "active" for row in current))
