"""Composite readiness parity through each admitted native storage provider."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from branespace.app.server.features.extensions.plugin_management.composition import (
    AppPluginListReader,
)
from branespace.app.services.agents.composition_presets import (
    create_agent_run_composition_preset,
    set_default_agent_run_composition_preset,
)
from branespace.app.services.agents.sessions.projections.corpus_revision import (
    AgentSessionCorpusRevisionWait,
    read_agent_session_corpus_revision_details,
)
from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.app.services.models.embedding_presets import (
    create_model_embedding_target_preset,
    set_default_model_embedding_target_preset,
)
from branespace.app.services.onboarding.queries import (
    inspect_onboarding,
)
from branespace.kernel.domain.extensions.plugins import PLUGIN_ENABLED_EVENT_TYPE
from branespace.kernel.domain.substrate.feedback import FEEDBACK_SET_EVENT_TYPE
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


class OnboardingObservationContract:
    def test_plugin_list_candidate_matches_one_configuration_observation(self):
        with TemporaryDirectory() as directory:
            runtime = SimpleNamespace(
                loading_result=SimpleNamespace(
                    plugin_results=(),
                    activated_manifest_digests=(),
                    _publication_metadata=None,
                )
            )
            reader = AppPluginListReader(
                app_home=Path(directory) / "home",
                plugin_source_roots=(Path("plugins"),),
                storage_provider=self.provider(),
                mounted_runtime=runtime,
            )
            observed = reader.list_plugins()
            self.assertIsNone(observed.lifecycle_error)
            self.assertIsNone(observed.activation_error)
            self.assertEqual(observed.lifecycle_record_count, 0)
            self.assertGreater(observed.source_discovered_count, 0)

    def test_corpus_wait_observes_commits_and_preserves_watermark_partition(self):
        provider = self.provider()
        with provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        wait = AgentSessionCorpusRevisionWait(provider)
        self.addCleanup(wait.close)
        with TemporaryDirectory() as directory:

            def read():
                return read_agent_session_corpus_revision_details(
                    app_home=Path(directory) / "home",
                    storage_provider=provider,
                )

            def append(kind):
                with self.provider().session() as session, session.transaction():
                    return session.events.append(
                        event_type=kind,
                        actor_id=None,
                        source="test.corpus_revision",
                        payload={"plugin_id": "test.plugin"},
                    ).sequence

            self.assertEqual(read(), (0, 0))
            self.assertFalse(wait.changed())
            append("kernel.test.unrelated")
            self.assertTrue(wait.changed())
            self.assertFalse(wait.changed())
            self.assertEqual(read(), (0, 0))
            revision = append(PLUGIN_ENABLED_EVENT_TYPE)
            self.assertTrue(wait.changed())
            self.assertEqual(read(), (revision, revision))
            feedback = append(FEEDBACK_SET_EVENT_TYPE)
            self.assertTrue(wait.changed())
            self.assertEqual(read(), (feedback, revision))

    def test_complete_observation_matches_existing_empty_and_configured_readiness(self):
        with TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            provider = self.provider()
            arguments = dict(
                home=home, storage_provider=provider, plugin_source_roots=(Path("plugins"),)
            )

            def observe(*, inference, embedding):
                observed = inspect_onboarding(**arguments)
                self.assertEqual(
                    observed.state, "configured" if inference and embedding else "needs_setup"
                )
                self.assertEqual(
                    observed.readiness_state,
                    "repair_required" if inference and embedding else "indeterminate",
                )
                self.assertEqual(observed.has_default_preset, inference)
                self.assertEqual(observed.has_default_embedding_preset, embedding)

            observe(inference=False, embedding=False)
            inference = create_agent_run_composition_preset(
                home=home,
                storage_provider=provider,
                display_name="Synthetic inference",
                agent_provider_id="ai.branespace.core.agentic_engine.agent_run",
                agent_provider_plugin_id="ai.branespace.core.agentic_engine",
                model_provider_id="ai.branespace.provider.openai.default",
                model_provider_plugin_id="ai.branespace.provider.openai",
                model_id="gpt-5.5",
                command_origin="local.cli",
            ).preset
            set_default_agent_run_composition_preset(
                home=home,
                storage_provider=provider,
                preset_id=inference.preset_id,
                expected_revision=inference.revision,
                command_origin="local.cli",
            )
            observe(inference=True, embedding=False)
            embedding = create_model_embedding_target_preset(
                home=home,
                storage_provider=provider,
                display_name="Synthetic embedding",
                embedding_provider_id="ai.branespace.provider.ollama.embedding",
                embedding_provider_plugin_id="ai.branespace.provider.ollama",
                embedding_model_id="pplx-embed-context-v1-4B",
                command_origin="local.cli",
            ).preset
            set_default_model_embedding_target_preset(
                home=home,
                storage_provider=provider,
                preset_id=embedding.preset_id,
                expected_revision=embedding.revision,
                command_origin="local.cli",
            )
            observe(inference=True, embedding=True)


class PostgreSQLOnboardingObservationTests(OnboardingObservationContract, PostgreSQLRestoreFixture):
    pass


class MySQLOnboardingObservationTests(OnboardingObservationContract, MySQLRestoreFixture):
    pass


class OracleOnboardingObservationTests(OnboardingObservationContract, OracleRestoreFixture):
    pass


class SQLServerOnboardingObservationTests(OnboardingObservationContract, SQLServerRestoreFixture):
    pass
