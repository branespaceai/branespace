"""Initial router defaults through real activation, options, settings and storage."""

import json
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.agents.composition_presets import (
    create_agent_run_composition_preset,
    set_default_agent_run_composition_preset,
)
from branespace.app.services.agents.routing import setup
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.management.settings.commands import replace_plugin_settings
from branespace.app.services.onboarding.runtime_reconciliation import reconcile_ready_profiles
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

from .runtime_fixture import (
    MODEL_ID,
    MODEL_PLUGIN,
    MODEL_PROVIDER,
    ROUTER_AVAILABLE,
    ROUTER_SOURCE,
    RuntimeFixture,
)


@unittest.skipUnless(ROUTER_AVAILABLE, "Set BRANESPACE_PROFILE_ROUTER_SOURCE to the plugin source")
class InitialRouterSetupTests(unittest.TestCase):
    def fixture(self, **kwargs):
        f = RuntimeFixture(**({"save_settings": False, "model_options": True} | kwargs))
        self.addCleanup(f.close)
        return f

    def schema(self):
        return json.loads((ROUTER_SOURCE / "plugin.json").read_text())["settings_schema"]

    def default(self, f, model_id=MODEL_ID, **kwargs):
        preset = create_agent_run_composition_preset(
            home=f.home,
            storage_provider=f.storage_provider,
            command_origin="local.cli",
            display_name="Explicit default",
            agent_provider_id="ai.example.destination.default",
            agent_provider_plugin_id="ai.example.destination",
            model_provider_id=MODEL_PROVIDER,
            model_provider_plugin_id=kwargs.get("plugin_id", MODEL_PLUGIN),
            model_id=model_id,
        ).preset
        set_default_agent_run_composition_preset(
            home=f.home,
            storage_provider=f.storage_provider,
            command_origin="local.cli",
            preset_id=preset.preset_id,
            expected_revision=preset.revision,
        )
        return preset

    def initialize(self, f):
        (result,) = setup.initialize_router_classifiers(
            home=f.home,
            plugin_source_roots=(f.root,),
            mounted_runtime=f.mounted,
            storage_provider=f.storage_provider,
        )
        self.assertEqual(result.plugin_id, f.router_plugin_id)
        self.assertEqual(f.model_calls(), [])
        return result.state

    def snapshot(self, f):
        with f.storage_provider.session(readonly=True) as session, session.read_snapshot():
            return session.settings.get(plugin_id=f.router_plugin_id)

    def events(self, f):
        with f.storage_provider.session(readonly=True) as session, session.read_snapshot():
            return session.events.list_events()

    def test_saved_default_becomes_one_settings_event_and_a_usable_binding(self):
        f = self.fixture()
        self.default(f)
        before = self.events(f)
        self.assertEqual(self.initialize(f), "configured")
        snapshot = self.snapshot(f)
        self.assertEqual(
            snapshot.settings["classifier_model"],
            {
                "provider_id": MODEL_PROVIDER,
                "model_id": MODEL_ID,
            },
        )
        self.assertEqual(
            snapshot.settings["routing_guidance"],
            self.schema()["properties"]["routing_guidance"]["default"],
        )
        self.assertEqual(f.binding().settings_revision, snapshot.revision)
        new_events = self.events(f)[len(before) :]
        self.assertEqual(len(new_events), 1)
        self.assertEqual(new_events[0].event_type, "kernel.plugin_settings.replaced")
        f.create_profile(authorize=False)
        self.assertEqual(self.initialize(f), "preserved")
        self.assertEqual(self.snapshot(f), snapshot)

    def test_startup_finishes_setup_without_standard_agent_reconciliation(self):
        f = self.fixture()
        self.default(f)
        reconcile_ready_profiles(
            home=f.home,
            plugin_source_roots=(f.root,),
            mounted_runtime=f.mounted,
            reconcile_standard=False,
            storage_context=SimpleNamespace(provider=f.storage_provider),
        )
        self.assertEqual(f.binding().classifier.model_id, MODEL_ID)
        self.assertEqual(f.model_calls(), [])

    def test_install_before_onboarding_waits_then_uses_explicit_default(self):
        f = self.fixture()
        self.assertEqual(self.initialize(f), "needs_configuration")
        self.assertIsNone(self.snapshot(f))
        self.default(f)
        self.assertEqual(self.initialize(f), "configured")

    def test_authored_default_wins_without_any_basic_default_or_concrete_plugin_identity(self):
        schema = self.schema()
        schema["properties"]["classifier_model"]["default"] = {
            "provider_id": MODEL_PROVIDER,
            "model_id": "authored-model",
        }
        f = self.fixture(router_schema=schema, router_plugin_id="org.example.independent_router")
        self.assertEqual(self.initialize(f), "configured")
        self.assertEqual(f.binding().classifier.model_id, "authored-model")
        self.default(f)
        self.assertEqual(self.initialize(f), "preserved")
        self.assertEqual(f.binding().classifier.model_id, "authored-model")

    def test_authored_choice_takes_precedence_over_existing_instance_default(self):
        schema = self.schema()
        schema["properties"]["classifier_model"]["default"] = {
            "provider_id": MODEL_PROVIDER,
            "model_id": "authored-model",
        }
        f = self.fixture(router_schema=schema)
        self.default(f)
        self.assertEqual(self.initialize(f), "configured")
        self.assertEqual(f.binding().classifier.model_id, "authored-model")

    def test_partial_authored_selector_is_not_mixed_with_instance_default(self):
        schema = self.schema()
        schema["properties"]["classifier_model"]["properties"]["provider_id"]["default"] = (
            MODEL_PROVIDER
        )
        f = self.fixture(router_schema=schema)
        self.default(f)
        self.assertEqual(self.initialize(f), "needs_configuration")
        self.assertIsNone(self.snapshot(f))

    def test_unavailable_authored_choice_is_not_replaced_with_usable_instance_default(self):
        schema = self.schema()
        schema["properties"]["classifier_model"]["default"] = {
            "provider_id": MODEL_PROVIDER,
            "model_id": "unavailable",
        }
        f = self.fixture(router_schema=schema)
        self.default(f)
        self.assertEqual(self.initialize(f), "needs_configuration")
        self.assertIsNone(self.snapshot(f))

    def test_settings_and_later_default_edits_are_preserved(self):
        f = self.fixture(save_settings=True, router_settings={"routing_guidance": "User guidance"})
        before = self.snapshot(f)
        self.default(f, "different-model")
        self.assertEqual(self.initialize(f), "preserved")
        self.assertEqual(self.snapshot(f), before)

    def test_even_an_intentionally_empty_saved_document_is_preserved(self):
        f = self.fixture(optional_classifier=True)
        replace_plugin_settings(
            home=f.home,
            plugin_source_roots=(f.root,),
            storage_provider=f.storage_provider,
            plugin_id=f.router_plugin_id,
            settings={},
            expected_revision=None,
            command_origin="local.cli",
            runtime_snapshot=f.runtime,
        )
        self.default(f)
        before = self.snapshot(f)
        self.assertEqual(self.initialize(f), "preserved")
        self.assertEqual(self.snapshot(f), before)

    def test_optional_and_ambiguous_classifiers_are_not_initialized(self):
        for kwargs in ({"optional_classifier": True}, {"second_selector": True}):
            with self.subTest(kwargs=kwargs):
                f = self.fixture(**kwargs)
                self.default(f)
                self.assertEqual(self.initialize(f), "not_applicable")
                self.assertIsNone(self.snapshot(f))

    def test_other_required_settings_must_have_valid_authored_defaults(self):
        schema = self.schema()
        schema["properties"]["region"] = {"type": "string", "minLength": 1}
        schema["required"].append("region")
        f = self.fixture(router_schema=schema)
        self.default(f)
        self.assertEqual(self.initialize(f), "needs_configuration")
        self.assertIsNone(self.snapshot(f))

    def test_nested_required_selector_uses_declared_path(self):
        schema = self.schema()
        selector = schema["properties"]["classifier_model"]
        schema = {
            "type": "object",
            "additionalProperties": False,
            "required": ["routing"],
            "properties": {
                "routing": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["model"],
                    "properties": {"model": selector},
                }
            },
        }
        f = self.fixture(router_schema=schema)
        self.default(f)
        self.assertEqual(self.initialize(f), "configured")
        self.assertEqual(self.snapshot(f).settings["routing"]["model"]["model_id"], MODEL_ID)

    def test_missing_options_or_structured_contract_never_calls_a_model(self):
        for kwargs in ({"model_options": False}, {"structured": False}):
            with self.subTest(kwargs=kwargs):
                f = self.fixture(**kwargs)
                self.default(f)
                self.assertEqual(self.initialize(f), "needs_configuration")
                self.assertIsNone(self.snapshot(f))

    def test_default_provider_plugin_identity_must_match_exact_runtime(self):
        f = self.fixture()
        self.default(f, plugin_id="org.example.different_provider")
        self.assertEqual(self.initialize(f), "needs_configuration")
        self.assertIsNone(self.snapshot(f))

    def test_default_change_between_preparation_and_commit_aborts(self):
        f = self.fixture()
        self.default(f)
        prepare = setup.prepare_plugin_settings_replacement

        def change_default(**kwargs):
            prepared = prepare(**kwargs)
            self.default(f, "new-model")
            return prepared

        with patch.object(setup, "prepare_plugin_settings_replacement", side_effect=change_default):
            self.assertEqual(self.initialize(f), "needs_configuration")
        self.assertIsNone(self.snapshot(f))

    def test_concurrent_user_save_wins_initialization_compare_and_swap(self):
        f = self.fixture()
        self.default(f)
        prepare = setup.prepare_plugin_settings_replacement

        def user_save(**kwargs):
            prepared = prepare(**kwargs)
            replace_plugin_settings(
                home=f.home,
                plugin_source_roots=(f.root,),
                storage_provider=f.storage_provider,
                plugin_id=f.router_plugin_id,
                expected_revision=None,
                command_origin="local.cli",
                runtime_snapshot=f.runtime,
                settings={
                    "classifier_model": {"provider_id": MODEL_PROVIDER, "model_id": "user-model"}
                },
            )
            return prepared

        with patch.object(setup, "prepare_plugin_settings_replacement", side_effect=user_save):
            self.assertEqual(self.initialize(f), "preserved")
        self.assertEqual(self.snapshot(f).settings["classifier_model"]["model_id"], "user-model")

    def test_runtime_change_between_preparation_and_commit_aborts(self):
        f = self.fixture()
        self.default(f)
        prepare = setup.prepare_plugin_settings_replacement

        def disable(**kwargs):
            prepared = prepare(**kwargs)
            disable_plugin(
                home=f.home,
                plugin_id=MODEL_PLUGIN,
                command_origin="local.cli",
                storage_provider=f.storage_provider,
            )
            return prepared

        with patch.object(setup, "prepare_plugin_settings_replacement", side_effect=disable):
            self.assertEqual(self.initialize(f), "needs_configuration")
        self.assertIsNone(self.snapshot(f))

    def test_lost_acknowledgement_reads_back_and_never_repeats_the_write(self):
        f = self.fixture()
        self.default(f)
        transaction = setup.runtime_authority_transaction

        @contextmanager
        def lost_ack(**kwargs):
            with transaction(**kwargs) as selected:
                yield selected
            raise TransactionOutcomeUnknownError("Synthetic lost acknowledgement")

        before = len(self.events(f))
        with patch.object(setup, "runtime_authority_transaction", side_effect=lost_ack) as attempts:
            self.assertEqual(self.initialize(f), "preserved")
        self.assertEqual(attempts.call_count, 1)
        self.assertEqual(len(self.events(f)), before + 1)
        self.assertEqual(f.binding().classifier.model_id, MODEL_ID)

    def test_unknown_without_readback_evidence_stays_unknown(self):
        f = self.fixture()
        self.default(f)
        before = self.events(f)
        with (
            patch.object(
                setup,
                "runtime_authority_transaction",
                side_effect=TransactionOutcomeUnknownError("Synthetic uncertain write"),
            ) as attempts,
            self.assertLogs(setup.__name__, level="WARNING"),
        ):
            self.assertEqual(self.initialize(f), "outcome_unknown")
        self.assertEqual(attempts.call_count, 1)
        self.assertEqual(self.events(f), before)
        self.assertIsNone(self.snapshot(f))
