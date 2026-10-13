"""Hosted v5 consent remains semantic; exact Memory preparations remain live."""

from __future__ import annotations

import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolAuthorityConflict,
    FunctionToolAuthorityOutcomeUnknown,
    FunctionToolAuthorityUnavailable,
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.sessions.context.function_tool_context import (
    FunctionToolTurnContextPermissionRequired,
    require_function_tool_context_authority,
)
from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
    FunctionToolRunRolesUnavailable,
    prepare_function_tool_web_roles,
)
from branespace.app.services.agents.tools.authority.execution_facts import (
    admit_function_tool_execution_facts,
    require_function_tool_execution_facts,
)
from branespace.app.services.extensions.management.settings import (
    get_plugin_settings,
    replace_plugin_settings,
)
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunMemoryMode,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import SavedToolBindingSet
from tests.integration.agents.function_tool_preparation.coordinators import (
    test_memory as memory_fixture,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_grant_review_resources as review_fixture,
)
from tests.integration.agents.function_tool_preparation.profiles import test_preparation as profile
from tests.support.memory.providers import plugin as pin_fixture
from tests.support.models import embedding_provider as embedding_fixture
from tests.support.substrate.home import sqlite_storage_provider


def _install_empty_memory(harness):
    """Use the existing real child-provider fixture with an initially empty native scope."""
    configure = memory_fixture._add_memory_model_children
    write_embedding = memory_fixture.dependencies._write_provider_plugin

    def two_embedding_targets(root, **values):
        result = write_embedding(root, **values)
        runtime = root / "model_embedding_provider" / "runtime.py"
        source = runtime.read_text()
        selector = "requested_model_id is None or requested_model_id == MODEL_ID"
        option = '"model_id": MODEL_ID,'
        if source.count(selector) != 1 or source.count(option) != 1:
            raise AssertionError("Synthetic embedding options fixture changed")
        source = source.replace(
            selector,
            "requested_model_id is None or requested_model_id in "
            "(MODEL_ID, 'fixture.embedding.other.v1')",
        ).replace(option, '"model_id": requested_model_id or MODEL_ID,')
        runtime.write_text(source)
        return result

    def empty_resolver(root):
        configure(root)
        directory = root / "memory_plan_provider_1"
        runtime = directory / "runtime.py"
        source = runtime.read_text()
        source = source.replace(
            '        raise RuntimeError("Synthetic active Memory generation missing")',
            '        return dict.fromkeys(("generation_pin", "embedding_provider_id", '
            '"embedding_model_id", "vector_space_schema_id", "vector_space_digest"))',
        )
        source = source.replace(
            '    return {"schema_id": "memory.active_generation_pin.v1", "state": "active",\n'
            "            **_pin(context.provider_database, query.memory_scope_id)}",
            "    pin = _pin(context.provider_database, query.memory_scope_id)\n"
            '    return {"schema_id": "memory.active_generation_pin.v1",\n'
            '            "state": "empty" if pin["generation_pin"] is None else "active", **pin}',
        )
        runtime.write_text(source)
        manifest_path = directory / "plugin.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["settings_schema"]["properties"]["label"] = {"type": "string"}
        manifest_path.write_text(json.dumps(manifest))

    with (
        patch.object(memory_fixture, "_add_memory_model_children", empty_resolver),
        patch.object(memory_fixture, "_seed_memory_generation"),
        patch.object(memory_fixture.dependencies, "_write_provider_plugin", two_embedding_targets),
    ):
        return memory_fixture.install_memory(harness, model_children=True)


class StableMemoryContextConsentTests(unittest.TestCase):
    harness = profile.FunctionToolProfilePreparationTests.harness
    arguments = profile.FunctionToolProfilePreparationTests.arguments
    web_review = profile.FunctionToolProfilePreparationTests.web_review
    replace_profile = profile.FunctionToolProfilePreparationTests.replace_profile
    authorize_command = staticmethod(
        review_fixture.FunctionToolGrantReviewResourceTests.authorize_command
    )
    revoke_command = staticmethod(
        review_fixture.FunctionToolGrantReviewResourceTests.revoke_command
    )

    def setUp(self):
        self.fixture = harness = self.harness()
        self.memory_log = _install_empty_memory(harness)
        self.replace_profile(
            harness,
            memory_mode=SequentialAgentRunMemoryMode.BOUND,
            memory_plugin_id=memory_fixture.memory.PROVIDER_ONE_PLUGIN_ID,
            memory_recall_provider_id=memory_fixture.memory._provider_id(1, "recall"),
            memory_observe_provider_id=memory_fixture.memory._provider_id(1, "observe"),
            memory_scope_id="fixture.memory.scope.v1",
            function_tool_bindings=SavedToolBindingSet(()),
        )
        _, self.reviews, self.selectors, self.request = self.web_review(harness)

    def _inspect(self):
        with patch("socket.getaddrinfo", side_effect=AssertionError("Review performed DNS")):
            return self.reviews.inspect(**self.request)

    def _grant(self, review):
        return self.reviews.authorize_all(**self.authorize_command(self.request, review))

    def _context(self, review):
        result = next(
            item for item in review.inspection.requirements if item.role == "conversation_context"
        )
        self.assertEqual(
            result.grant.authority_scope_schema_id,
            "agent.run.conversation_context_egress_authority_scope.v5",
        )
        return result

    def _assert_no_effects(self):
        self.assertFalse(self.memory_log.exists())
        self.assertFalse((self.fixture.home / "embedding-calls").exists())
        self.assertFalse((self.fixture.home / "retention-calls").exists())
        self.assertEqual(self.fixture.requests(), [])
        self.assertFalse(self.fixture.computer_calls.exists())

    def _require_context(self, roles):
        require_function_tool_context_authority(
            None,
            storage=self.fixture.storage,
            profile=roles.profile,
            binding=roles.binding,
            memory=roles.memory,
        )

    def _assert_fresh_authority(self, *, allowed):
        with prepare_function_tool_web_roles(**self.selectors) as roles:
            roles.require_current()
            if allowed:
                self._require_context(roles)
            else:
                with self.assertRaises(FunctionToolTurnContextPermissionRequired):
                    self._require_context(roles)

    def _materialize_first_generation(self):
        # Prepared pairs retain a native-generation fence. Release that custody
        # before changing the fixture's storage, as a real first Observe must.
        memory_fixture._seed_memory_generation(
            self.fixture,
            self.fixture.mounted.loading_result_for_host(
                app_home=self.fixture.home, source_roots=(self.fixture.root,)
            ),
        )

    def _settings(self, *, label, retention_model=None, embedding_model=None):
        harness = self.fixture
        selected = get_plugin_settings(
            storage_provider=sqlite_storage_provider(harness.home),
            home=harness.home,
            plugin_id=memory_fixture.memory.PROVIDER_ONE_PLUGIN_ID,
        ).snapshot
        settings = {
            "retention_target": {
                "provider_id": memory_fixture.dependencies.MODEL_INFER_PROVIDER_ID,
                "model_id": retention_model or memory_fixture.dependencies.RETENTION_MODEL_ID,
            },
            "embedding_target": {
                "provider_id": memory_fixture.dependencies.MODEL_EMBED_PROVIDER_ID,
                "model_id": embedding_model or memory_fixture.dependencies.MODEL_ID,
            },
            "label": label,
        }
        replace_plugin_settings(
            storage_provider=sqlite_storage_provider(harness.home),
            home=harness.home,
            plugin_source_roots=(harness.root,),
            plugin_id=memory_fixture.memory.PROVIDER_ONE_PLUGIN_ID,
            expected_revision=selected.revision,
            command_origin="local.cli",
            runtime_snapshot=harness.mounted.loading_result_for_host(
                app_home=harness.home, source_roots=(harness.root,)
            ),
            settings=settings,
        )

    def _upgrade_embedding_provider(self, *, semantic_change=False):
        harness = self.fixture
        self.reviews.close()
        asyncio.run(harness.mounted.stop())
        if semantic_change:
            runtime = harness.root / "model_embedding_provider" / "runtime.py"
            source = runtime.read_text()
            previous = f'"dimensions": {embedding_fixture.FIXTURE_DIMENSIONS},'
            self.assertEqual(source.count(previous), 1)
            runtime.write_text(source.replace(previous, '"dimensions": 8,'))
        pin_fixture._replace_embedding_provider_release(
            SimpleNamespace(app_home=harness.home, source_root=harness.root),
            change_included_artifact=False,
        )
        loaded = load_plugin_runtime_providers(
            home=harness.home, plugin_source_roots=(harness.root,)
        )
        mounted = harness.mounted = mount_plugin_runtime(
            home=harness.home, source_roots=(harness.root,), loading_result=loaded
        )
        self.addCleanup(lambda: asyncio.run(mounted.stop()))
        _, self.reviews, self.selectors, self.request = self.web_review(harness)

    def test_compatible_provider_upgrade_reviews_actual_generation_and_requires_new_grants(self):
        self._materialize_first_generation()
        self._grant(self._inspect())
        previous_review = self._inspect()
        previous_context = self._context(previous_review)
        previous_child = next(
            item
            for item in previous_review.inspection.requirements
            if item.role == "memory_embedding"
        )
        with prepare_function_tool_web_roles(**self.selectors) as old:
            previous = old.memory._observe_admitted.plan.participants[
                0
            ].selection.dependency.document_embedding.binding
        self._upgrade_embedding_provider()
        with prepare_function_tool_web_roles(**self.selectors) as fresh:
            fresh.require_current()
            dependency = fresh.memory._observe_admitted.plan.participants[
                0
            ].selection.dependency.document_embedding
            self.assertEqual(dependency.binding.vector_space_digest, previous.vector_space_digest)
            self.assertNotEqual(
                dependency.binding.provider_runtime_artifact_revision,
                previous.provider_runtime_artifact_revision,
            )
            with self.assertRaises(FunctionToolTurnContextPermissionRequired):
                self._require_context(fresh)
        events = self.fixture.events.list_events()
        reviewed = self._inspect()
        current_context = self._context(reviewed)
        self.assertNotEqual(current_context.grant, previous_context.grant)
        self.assertEqual(current_context.grant_status, "missing")
        child = next(
            item for item in reviewed.inspection.requirements if item.role == "memory_embedding"
        )
        self.assertEqual(child.grant.authority_scope_digest, dependency.authority_scope.digest)
        # The exact child scope preserves compatible vector authority. The
        # separate v5 context scope commits current executable provenance.
        self.assertEqual(child.grant, previous_child.grant)
        self.assertEqual(child.grant_status, "active")
        self.assertEqual(self.fixture.events.list_events(), events)
        self._grant(reviewed)
        self.assertEqual(self._context(self._inspect()).grant_status, "active")
        self._assert_fresh_authority(allowed=True)
        self._assert_no_effects()

    def test_incompatible_embedding_upgrade_cannot_review_or_reuse_stored_generation(self):
        self._materialize_first_generation()
        self._grant(self._inspect())
        self._upgrade_embedding_provider(semantic_change=True)
        events = self.fixture.events.list_events()
        with self.assertRaises(FunctionToolAuthorityUnavailable):
            self._inspect()
        with (
            self.assertRaises(FunctionToolRunRolesUnavailable),
            prepare_function_tool_web_roles(**self.selectors),
        ):
            self.fail("Changed vector dimensions admitted a stored generation")
        self.assertEqual(self.fixture.events.list_events(), events)
        self._assert_no_effects()

    def test_empty_review_grant_survives_first_generation_for_fresh_preparation(self):
        before = self.fixture.events.list_events()
        review = self._inspect()
        context = self._context(review)
        self.assertEqual(context.grant_status, "missing")
        self.assertEqual(self.fixture.events.list_events(), before)
        self._assert_no_effects()
        self._grant(review)
        granted = self._context(self._inspect())
        self.assertEqual(granted.grant_status, "active")
        with prepare_function_tool_web_roles(**self.selectors) as old:
            empty_binding = old.binding
            empty_evidence = old.memory.disclosure_evidence()
            empty_facts = admit_function_tool_execution_facts(
                old.binding, memory_evidence=empty_evidence
            )
            self.assertIs(
                require_function_tool_execution_facts(old.binding, empty_facts), empty_facts
            )
            old.require_current()
            self._require_context(old)
        self._materialize_first_generation()
        with self.assertRaises(FunctionToolRunRolesUnavailable):
            old.require_current()
        events = self.fixture.events.list_events()
        active = self._inspect()
        current = self._context(active)
        self.assertEqual(current.grant, granted.grant)
        self.assertEqual(current.grant_revision, granted.grant_revision)
        self.assertEqual(current.grant_status, "active")
        with prepare_function_tool_web_roles(**self.selectors) as fresh:
            fresh.require_current()
            self._require_context(fresh)
            fresh_facts = admit_function_tool_execution_facts(
                fresh.binding, memory_evidence=fresh.memory.disclosure_evidence()
            )
            self.assertIs(
                require_function_tool_execution_facts(fresh.binding, fresh_facts), fresh_facts
            )
            self.assertEqual(fresh_facts.context_scope, empty_facts.context_scope)
            with self.assertRaises(ValueError):
                admit_function_tool_execution_facts(fresh.binding, memory_evidence=empty_evidence)
            for proof in (empty_facts.memory_evidence_bytes, b"{}"):
                with self.subTest(proof=proof == b"{}"), self.assertRaises(ValueError):
                    require_function_tool_execution_facts(
                        fresh.binding, fresh_facts._replace(memory_evidence_bytes=proof)
                    )
            self.assertNotEqual(empty_binding.digest, fresh.binding.digest)
            self.assertNotEqual(
                empty_binding.payload["memory_recall_binding_digest"],
                fresh.binding.payload["memory_recall_binding_digest"],
            )
            self.assertNotEqual(
                empty_binding.payload["memory_observe_binding_digest"],
                fresh.binding.payload["memory_observe_binding_digest"],
            )
        self.assertEqual(self.fixture.events.list_events(), events)
        self._assert_no_effects()

    def test_first_generation_between_review_and_authorization_uses_fresh_exact_preparation(self):
        review = self._inspect()
        reviewed = self._context(review)
        self._materialize_first_generation()
        self._grant(review)
        current = self._context(self._inspect())
        self.assertEqual(current.grant, reviewed.grant)
        self.assertEqual(current.grant_status, "active")
        self._assert_fresh_authority(allowed=True)
        self._assert_no_effects()

    def test_active_generation_and_desired_embedding_mismatch_cannot_misdescribe_a_grant(self):
        self._grant(self._inspect())
        self._materialize_first_generation()
        self._settings(label="desired-B-active-A", embedding_model="fixture.embedding.other.v1")
        events = self.fixture.events.list_events()
        with self.assertRaises(FunctionToolAuthorityUnavailable):
            self._inspect()
        self.assertEqual(self.fixture.events.list_events(), events)
        self._assert_no_effects()

    def test_revision_and_target_change_back_reuse_consent_but_not_old_preparations(self):
        self._grant(self._inspect())
        original = self._context(self._inspect())
        with prepare_function_tool_web_roles(**self.selectors) as old:
            self._settings(label="metadata-only")
            with self.assertRaises(FunctionToolRunRolesUnavailable):
                old.require_current()
            unchanged = self._context(self._inspect())
            self.assertEqual(unchanged.grant, original.grant)
            self.assertEqual(unchanged.grant_status, "active")
            self.assertEqual(unchanged.grant_revision, original.grant_revision)
            self._assert_fresh_authority(allowed=True)
            self._settings(label="target-B", embedding_model="fixture.embedding.other.v1")
            changed = self._context(self._inspect())
            self.assertNotEqual(changed.grant, original.grant)
            self.assertEqual(changed.grant_status, "missing")
            self._assert_fresh_authority(allowed=False)
            self._settings(label="target-A-again")
            returned = self._context(self._inspect())
            self.assertEqual(returned.grant, original.grant)
            self.assertEqual(returned.grant_status, "active")
            self.assertEqual(returned.grant_revision, original.grant_revision)
            self._assert_fresh_authority(allowed=True)
            with self.assertRaises(FunctionToolRunRolesUnavailable):
                old.require_current()
        self._assert_no_effects()

    def test_revoked_consent_stays_revoked_after_target_returns_and_regrant_uses_live_revision(
        self,
    ):
        self._grant(self._inspect())
        old_review = self._inspect()
        original = self._context(old_review)
        self.reviews.revoke(**self.revoke_command(self.request, old_review, original))
        self._settings(label="target-B", retention_model="fixture.retention.other.v1")
        self.assertEqual(self._context(self._inspect()).grant_status, "missing")
        self._settings(label="target-A-again")
        revoked_review = self._inspect()
        revoked = self._context(revoked_review)
        self.assertEqual(revoked.grant, original.grant)
        self.assertEqual(revoked.grant_status, "revoked")
        self.assertGreater(revoked.grant_revision, original.grant_revision)
        self._assert_fresh_authority(allowed=False)
        events = self.fixture.events.list_events()
        with self.assertRaises(FunctionToolAuthorityConflict):
            self._grant(old_review)
        self.assertEqual(self.fixture.events.list_events(), events)
        self._grant(revoked_review)
        regranted = self._context(self._inspect())
        self.assertEqual(regranted.grant_status, "active")
        self.assertGreater(regranted.grant_revision, revoked.grant_revision)
        self._assert_fresh_authority(allowed=True)
        self._assert_no_effects()

    def test_unknown_grant_acknowledgement_reconciles_same_key_without_new_effects(self):
        review = self._inspect()
        command = self.authorize_command(self.request, review)
        completed = FunctionToolProfileAuthority._completed

        def lose_ack(authority, *values):
            result = completed(authority, *values)
            if result:
                raise OSError("Synthetic grant acknowledgement failure")
            return result

        with (
            patch.object(FunctionToolProfileAuthority, "_completed", lose_ack),
            self.assertRaises(FunctionToolAuthorityOutcomeUnknown),
        ):
            self.reviews.authorize_all(**command)
        self.assertEqual(self._context(self._inspect()).grant_status, "active")
        events = self.fixture.events.list_events()
        with patch.object(
            review_fixture.reviews_module,
            "prepare_function_tool_web_roles",
            side_effect=AssertionError("Duplicate prepared semantic operations"),
        ):
            self.assertTrue(self.reviews.authorize_all(**command).duplicate)
        self.assertEqual(self.fixture.events.list_events(), events)
        self._assert_no_effects()
