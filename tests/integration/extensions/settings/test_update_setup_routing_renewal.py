"""Combined consent reaches the same saved routing readiness used by a new view."""

import unittest
from dataclasses import asdict, replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.routing_profiles.reviews import routing_profile_availability
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolAuthorityToolsChanged,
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
from tests.integration.agents.function_tools.profiles.test_saved_presets import LATER, ORIGIN
from tests.integration.extensions.settings import test_http_update_setup_permissions as permissions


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
            runtime=self.web.runtime.mounted,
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
