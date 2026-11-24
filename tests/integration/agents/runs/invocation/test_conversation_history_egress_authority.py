from __future__ import annotations

import json
import tempfile
import unittest
import uuid
from collections.abc import Callable
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.core import (
    grant_agent_run_model_authority,
    revoke_agent_run_model_authority,
)
from branespace.app.services.agents.runs.core.commands import (
    _invoke_agent_run_from_local_http_with_id,
)
from branespace.app.services.agents.runs.core.context import (
    AgentRunConversationHistorySource,
    AgentRunConversationHistorySourceMessage,
)
from branespace.app.services.agents.runs.core.model_authority import (
    AgentRunModelAuthorityOutcomeUnknown,
)
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.app.services.governance.capabilities.invocations import (
    queries as invocation_queries,
)
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationSession,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.sessions.conversation_history_authority import (
    CONVERSATION_HISTORY_EGRESS_AUTHORITY_SCOPE_SCHEMA_ID,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_ID,
    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.models.model_inference_contextual import (
    MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from tests.support.plugins.lifecycle import (
    AGENT_PLUGIN_ID,
    AGENT_PROVIDER_ID,
    MODEL_ID,
    MODEL_PLUGIN_ID,
    MODEL_PROVIDER_ID,
    grant_model_authority,
    initialized_home,
    install_enable_activate_plugin,
    write_manifest,
)

HISTORY_PROFILE = AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE
HISTORY_MESSAGE_ID = "history-message-1"


class ConversationHistoryEgressAuthorityIntegrationTests(unittest.TestCase):
    def test_legacy_leaf_only_grant_denies_history_before_model_callback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            call_log = root / "model-calls.log"
            _write_history_fixture_plugins(source_root, call_log=call_log)
            app_home = initialized_home(root)
            _activate_history_fixture(app_home, source_root)

            # This is the pre-ADR-138 exact leaf grant and intentionally does not
            # create the conversation-history authority record.
            grant_model_authority(app_home, source_root)
            runtime = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(source_root,),
            )

            history_source = Mock(wraps=_history_source(app_home))
            result = _invoke_history_run(
                app_home,
                source_root,
                conversation_history_source=history_source,
                runtime=runtime,
            )

            _assert_history_admission_denied(self, result)
            history_source.assert_not_called()
            _assert_model_provider_uncalled(self, app_home, call_log)

    def test_old_completed_only_grant_cannot_disclose_terminal_requests(self):
        from branespace.kernel.domain.agents.sessions import (
            conversation_history_authority as authority,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            sources, call_log = root / "plugins", root / "calls.log"
            _write_history_fixture_plugins(sources, call_log=call_log)
            home = initialized_home(root)
            _activate_history_fixture(home, sources)
            runtime = load_plugin_runtime_providers(home=home, plugin_source_roots=(sources,))
            # Reproduce the exact pre-amendment grant through the normal grant operation.
            with patch.multiple(
                authority,
                CONVERSATION_HISTORY_DISCLOSURE_CLASS="completed_conversation_text_and_selected_artifacts",
                AGENT_SESSION_CONTEXT_SELECTION_SCHEMA_ID="conversation.turn.context_selection.v1",
                CONVERSATION_HISTORY_SELECTION_DIGEST="sha256:" + "1" * 64,
                valid_history_disclosure=lambda *_: True,
            ):
                self.assertTrue(_grant_history_pair(home, runtime).conjunction_active)
            history_source = Mock(wraps=_history_source(home))
            blocked = _invoke_history_run(
                home, sources, runtime=runtime, conversation_history_source=history_source
            )
            _assert_history_admission_denied(self, blocked)
            history_source.assert_not_called()
            _assert_model_provider_uncalled(self, home, call_log)
            self.assertTrue(_grant_history_pair(home, runtime).conjunction_active)
            recovered = _invoke_history_run(
                home, sources, runtime=runtime, conversation_history_source=_history_source(home)
            )
            self.assertEqual(recovered.invocation_state, "succeeded")
            self.assertEqual(call_log.read_text(), "called\n")

    def test_contextual_history_grant_does_not_authorize_model_only_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            sources, call_log = root / "plugins", root / "calls.log"
            _write_history_fixture_plugins(sources, call_log=call_log)
            home = initialized_home(root)
            _activate_history_fixture(home, sources)
            runtime = load_plugin_runtime_providers(home=home, plugin_source_roots=(sources,))
            granted = _grant_history_pair(
                home,
                runtime,
                execution_profile=(
                    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE
                ),
            )
            self.assertTrue(granted.conjunction_active)
            self.assertEqual(
                tuple(item.state for item in granted.required_grants), ("active", "active")
            )

            history_source = Mock(wraps=_history_source(home))
            blocked = _invoke_history_run(
                home, sources, runtime=runtime, conversation_history_source=history_source
            )
            _assert_history_admission_denied(self, blocked)
            history_source.assert_not_called()
            _assert_model_provider_uncalled(self, home, call_log)

            self.assertTrue(_grant_history_pair(home, runtime).conjunction_active)
            recovered = _invoke_history_run(
                home, sources, runtime=runtime, conversation_history_source=_history_source(home)
            )
            self.assertEqual(recovered.invocation_state, "succeeded", recovered)
            self.assertEqual(recovered.model_input_message_ids, (HISTORY_MESSAGE_ID,))
            self.assertEqual(call_log.read_text(), "called\n")

    def test_authority_grant_cleanup_failure_is_unknown_after_canonical_pair_commit(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            sources = root / "plugins"
            _write_history_fixture_plugins(sources, call_log=root / "calls.log")
            home = initialized_home(root)
            _activate_history_fixture(home, sources)
            delegate = select_core_storage(home).conversation_storage()

            class CleanupFailure:
                def runtime_catalog_facts(self, **options):
                    return delegate.runtime_catalog_facts(**options)

                def preparation_reader(self):
                    return delegate.preparation_reader()

                def runtime_session(self, *, readonly=False):
                    return self.session(readonly=readonly)

                @contextmanager
                def session(self, *, readonly=False, wait_for_locks=True):
                    with delegate.session(
                        readonly=readonly, wait_for_locks=wait_for_locks
                    ) as session:
                        yield session
                    if not readonly:
                        raise ConversationStorageError("controlled cleanup failure")

            provider = CleanupFailure()
            runtime = load_plugin_runtime_providers(
                home=home, plugin_source_roots=(sources,), storage_provider=provider
            )
            with self.assertRaises(AgentRunModelAuthorityOutcomeUnknown):
                _grant_history_pair(home, runtime, storage_provider=provider)
            current = load_plugin_runtime_providers(
                home=home, plugin_source_roots=(sources,), storage_provider=delegate
            )
            inspected = _grant_history_pair(home, current, storage_provider=delegate)
            self.assertTrue(inspected.conjunction_active)
            self.assertTrue(inspected.already_granted)

    def test_atomic_leaf_and_history_grant_pair_permits_history_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            call_log = root / "model-calls.log"
            _write_history_fixture_plugins(source_root, call_log=call_log)
            app_home = initialized_home(root)
            _activate_history_fixture(app_home, source_root)
            runtime = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(source_root,),
            )

            granted = _grant_history_pair(app_home, runtime)
            self.assertTrue(granted.conjunction_active)
            self.assertEqual(granted.state, "active")
            self.assertEqual(
                tuple(item.kind for item in granted.required_grants),
                ("leaf_model", "conversation_history"),
            )
            self.assertTrue(all(item.state == "active" for item in granted.required_grants))

            result = _invoke_history_run(
                app_home,
                source_root,
                conversation_history_source=_history_source(app_home),
                runtime=runtime,
            )

            self.assertEqual(result.invocation_state, "succeeded", result)
            self.assertEqual(result.model_input_message_ids, (HISTORY_MESSAGE_ID,))
            self.assertEqual(call_log.read_text(encoding="utf-8"), "called\n")

    def test_history_authority_reader_failure_is_unavailable_before_run(self) -> None:
        from branespace.app.services.agents.runs.core import model_authority

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            sources, call_log = root / "plugins", root / "calls.log"
            _write_history_fixture_plugins(sources, call_log=call_log)
            home = initialized_home(root)
            _activate_history_fixture(home, sources)
            runtime = load_plugin_runtime_providers(home=home, plugin_source_roots=(sources,))
            _grant_history_pair(home, runtime)
            history_source = Mock(wraps=_history_source(home))

            with patch.object(
                model_authority,
                "require_prepared_agent_run_conversation_history_authority",
                side_effect=model_authority.AgentRunModelAuthorityUnavailable("fixture failure"),
            ):
                result = _invoke_history_run(
                    home, sources, runtime=runtime, conversation_history_source=history_source
                )

            self.assertEqual(result.invocation_state, "unavailable", result)
            self.assertEqual(
                result.invocation_reason, model_authority.AUTHORITY_SERVICE_UNAVAILABLE_REASON
            )
            _assert_run_not_started(self, result)
            history_source.assert_not_called()
            _assert_model_provider_uncalled(self, home, call_log)

    def test_history_source_failure_after_admission_is_bound_model_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            sources, call_log = root / "plugins", root / "calls.log"
            _write_history_fixture_plugins(sources, call_log=call_log)
            home = initialized_home(root)
            _activate_history_fixture(home, sources)
            runtime = load_plugin_runtime_providers(home=home, plugin_source_roots=(sources,))
            _grant_history_pair(home, runtime)
            history_source = Mock(side_effect=RuntimeError("fixture source failure"))

            result = _invoke_history_run(
                home, sources, runtime=runtime, conversation_history_source=history_source
            )

            self.assertEqual(result.invocation_state, "failed", result)
            self.assertEqual(result.invocation_reason, "bound_model_unavailable")
            self.assertIsNotNone(result.run_id)
            history_source.assert_called_once()
            _assert_model_provider_uncalled(self, home, call_log)

    def test_revoke_or_scope_drift_after_materialization_denies_before_callback(
        self,
    ) -> None:
        for mutation in ("revoke", "scope_drift"):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as tmpdir:
                root = Path(tmpdir)
                source_root = root / "plugins"
                call_log = root / "model-calls.log"
                _write_history_fixture_plugins(source_root, call_log=call_log)
                app_home = initialized_home(root)
                _activate_history_fixture(app_home, source_root)
                runtime = load_plugin_runtime_providers(
                    home=app_home,
                    plugin_source_roots=(source_root,),
                )
                _grant_history_pair(app_home, runtime)

                if mutation == "revoke":

                    def mutate(
                        current_home: Path = app_home,
                        current_runtime=runtime,
                    ) -> None:
                        revoked = revoke_agent_run_model_authority(
                            storage_provider=current_runtime._publication_metadata.storage_provider,
                            home=current_home,
                            runtime_snapshot=current_runtime,
                            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                            actor_id="local.node.operator",
                            agent_provider_id=AGENT_PROVIDER_ID,
                            expected_agent_provider_plugin_id=AGENT_PLUGIN_ID,
                            model_provider_id=MODEL_PROVIDER_ID,
                            expected_model_provider_plugin_id=MODEL_PLUGIN_ID,
                            model_id=MODEL_ID,
                            execution_profile=HISTORY_PROFILE,
                        )
                        self.assertEqual(revoked.state, "revoked")
                        self.assertEqual(
                            tuple(item.state for item in revoked.required_grants),
                            ("active", "revoked"),
                        )

                else:

                    def mutate(current_home: Path = app_home) -> None:
                        with closing(connect_database(database_path(current_home))) as connection:
                            connection.execute(
                                """
                                UPDATE scoped_permission_grants
                                SET authority_scope_json = json_set(
                                    authority_scope_json,
                                    '$.history_disclosure.class',
                                    'drifted_completed_text'
                                )
                                WHERE authority_scope_schema_id = ?
                                """,
                                (CONVERSATION_HISTORY_EGRESS_AUTHORITY_SCOPE_SCHEMA_ID,),
                            )
                            connection.commit()

                result = _invoke_history_run(
                    app_home,
                    source_root,
                    conversation_history_source=_history_source(
                        app_home,
                        after_materialization=mutate,
                    ),
                    runtime=runtime,
                )

                self.assertEqual(result.invocation_state, "failed", result)
                self.assertEqual(
                    result.invocation_reason,
                    "bound_model_authority_denied"
                    if mutation == "revoke"
                    else "bound_model_unavailable",
                )
                self.assertIsNotNone(result.run_id)
                _assert_model_provider_uncalled(self, app_home, call_log)

    def test_strict_child_fence_denies_revocation_after_outer_check_before_handler(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            source_root = root / "plugins"
            call_log = root / "model-calls.log"
            _write_history_fixture_plugins(source_root, call_log=call_log)
            app_home = initialized_home(root)
            _activate_history_fixture(app_home, source_root)
            runtime = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(source_root,),
            )
            _grant_history_pair(app_home, runtime)
            exact_provider_sink = invocation_queries.invoke_provider_handler
            fence_entered = False

            def revoke_after_outer_check(*args, **kwargs):
                nonlocal fence_entered
                fence_entered = True
                revoke_agent_run_model_authority(
                    storage_provider=runtime._publication_metadata.storage_provider,
                    home=app_home,
                    runtime_snapshot=runtime,
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    actor_id="local.node.operator",
                    agent_provider_id=AGENT_PROVIDER_ID,
                    expected_agent_provider_plugin_id=AGENT_PLUGIN_ID,
                    model_provider_id=MODEL_PROVIDER_ID,
                    expected_model_provider_plugin_id=MODEL_PLUGIN_ID,
                    model_id=MODEL_ID,
                    execution_profile=HISTORY_PROFILE,
                )
                return exact_provider_sink(*args, **kwargs)

            with patch.object(
                invocation_queries,
                "invoke_provider_handler",
                side_effect=revoke_after_outer_check,
            ):
                result = _invoke_history_run(
                    app_home,
                    source_root,
                    conversation_history_source=_history_source(app_home),
                    runtime=runtime,
                )

            self.assertTrue(fence_entered)
            self.assertEqual(result.invocation_state, "failed", result)
            self.assertEqual(result.invocation_reason, "bound_model_authority_denied")
            self.assertIsNotNone(result.run_id)
            self.assertFalse(call_log.exists())
            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection).list_events()
            self.assertEqual(
                sum(event.event_type == MODEL_INVOCATION_STARTED_EVENT_TYPE for event in events),
                1,
            )


def _invoke_history_run(
    app_home: Path,
    source_root: Path,
    *,
    conversation_history_source,
    runtime=None,
):
    if runtime is None:
        runtime = load_plugin_runtime_providers(
            home=app_home,
            plugin_source_roots=(source_root,),
            storage_provider=select_core_storage(app_home).conversation_storage(),
        )
    return _invoke_agent_run_from_local_http_with_id(
        storage_provider=runtime._publication_metadata.storage_provider,
        home=app_home,
        request_payload={
            "schema_version": 1,
            "goal": [{"type": "text", "text": "current goal"}],
            "metadata": {},
        },
        agent_provider_id=AGENT_PROVIDER_ID,
        model_provider_id=MODEL_PROVIDER_ID,
        model_id=MODEL_ID,
        plugin_source_roots=(source_root,),
        agent_run_invocation_id=str(uuid.uuid4()),
        runtime_loading_result=runtime,
        execution_profile=HISTORY_PROFILE,
        conversation_history_source=conversation_history_source,
    )


def _history_source(
    app_home: Path,
    *,
    after_materialization: Callable[[], None] | None = None,
):
    def read(authority_revalidator) -> AgentRunConversationHistorySource:
        with closing(connect_database(database_path(app_home))) as connection:
            session = SQLiteConversationSession(connection)
            with session.transaction() as scope:
                authority_revalidator(session, scope)
                materialized = AgentRunConversationHistorySource(
                    messages=(
                        AgentRunConversationHistorySourceMessage(
                            message_id=HISTORY_MESSAGE_ID,
                            role="user",
                            text_blocks=("prior user turn",),
                        ),
                    ),
                    truncated=False,
                )
        if after_materialization is not None:
            after_materialization()
        return materialized

    return read


def _grant_history_pair(
    app_home: Path, runtime, *, execution_profile: str = HISTORY_PROFILE, storage_provider=None
):
    if storage_provider is None:
        storage_provider = runtime._publication_metadata.storage_provider
    return grant_agent_run_model_authority(
        home=app_home,
        storage_provider=storage_provider,
        runtime_snapshot=runtime,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        actor_id="local.node.operator",
        agent_provider_id=AGENT_PROVIDER_ID,
        expected_agent_provider_plugin_id=AGENT_PLUGIN_ID,
        model_provider_id=MODEL_PROVIDER_ID,
        expected_model_provider_plugin_id=MODEL_PLUGIN_ID,
        model_id=MODEL_ID,
        execution_profile=execution_profile,
    )


def _assert_history_admission_denied(case: unittest.TestCase, result) -> None:
    case.assertEqual(result.invocation_state, "admission_denied", result)
    case.assertEqual(result.invocation_reason, "exact agent run authority is required.")
    _assert_run_not_started(case, result)


def _assert_run_not_started(case: unittest.TestCase, result) -> None:
    case.assertIsNone(result.job_id)
    case.assertIsNone(result.run_id)
    case.assertIsNone(result.move_id)
    case.assertIsNone(result.child_model_invocation_id)


def _assert_model_provider_uncalled(
    case: unittest.TestCase,
    app_home: Path,
    call_log: Path,
) -> None:
    case.assertFalse(call_log.exists())
    with closing(connect_database(database_path(app_home))) as connection:
        events = SQLiteEventStore(connection).list_events()
    case.assertFalse(
        any(event.event_type == MODEL_INVOCATION_STARTED_EVENT_TYPE for event in events)
    )


def _activate_history_fixture(app_home: Path, source_root: Path) -> None:
    for plugin_id in (MODEL_PLUGIN_ID, AGENT_PLUGIN_ID):
        install_enable_activate_plugin(app_home, plugin_id, source_root)


def _write_history_fixture_plugins(source_root: Path, *, call_log: Path) -> None:
    source_root.mkdir(parents=True, exist_ok=True)
    contracts_dir = source_root / "core.models"
    contracts_dir.mkdir()
    (contracts_dir / "plugin.json").write_bytes(
        (Path(__file__).resolve().parents[5] / "plugins/core.models/plugin.json").read_bytes()
    )
    _write_history_model_plugin(source_root, call_log=call_log)
    _write_history_agent_plugin(source_root)


def _write_history_model_plugin(source_root: Path, *, call_log: Path) -> None:
    plugin_dir = source_root / "leaf_model"
    module_name = "history_leaf_model_runtime"
    write_manifest(
        plugin_dir,
        plugin_id=MODEL_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[
            {
                "name": "model.infer",
                "risk_class": "high",
                "contract_references": [
                    {
                        "steward_plugin_id": MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
                        "contract_id": contract_id,
                        "contract_digest": contract_digest,
                    }
                    for contract_id, contract_digest in (
                        (MODEL_INFER_CONTRACT_ID, MODEL_INFER_CONTRACT_DIGEST),
                        (
                            MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
                            MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
                        ),
                    )
                ],
            }
        ],
        requires=[],
    )
    manifest_path = plugin_dir / "plugin.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["runtime_artifacts"] = [f"{module_name}.py"]
    manifest_path.write_text(json.dumps(manifest) + "\n", encoding="utf-8")
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from pathlib import Path",
                "",
                f"CALL_LOG = Path({str(call_log)!r})",
                "",
                "def handle(request, context):",
                "    with CALL_LOG.open('a', encoding='utf-8') as stream:",
                "        effort = getattr(context, 'model_reasoning_effort', None)",
                "        stream.write(('called' if effort is None else 'called ' + effort) + '\\n')",
                "    return {'schema_version': 1, 'output': [",
                "        {'type': 'text', 'text': 'history model output'},",
                "    ]}",
                "",
                "def register(registration):",
                "    registration.provide_capability(",
                f"        provider_id={MODEL_PROVIDER_ID!r},",
                "        capability_name='model.infer',",
                "        risk_class='high',",
                "        handler=handle,",
                "    )",
                "    for contract_id, contract_digest in (",
                f"        ({MODEL_INFER_CONTRACT_ID!r}, {MODEL_INFER_CONTRACT_DIGEST!r}),",
                f"        ({MODEL_INFER_CONTEXTUAL_CONTRACT_ID!r}, {MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST!r}),",
                "    ):",
                "        registration.declare_provider_contract(",
                f"            provider_id={MODEL_PROVIDER_ID!r},",
                f"            steward_plugin_id={MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID!r},",
                "            contract_id=contract_id,",
                "            contract_digest=contract_digest,",
                "        )",
                "    registration.declare_model_inference_authority(",
                f"        provider_id={MODEL_PROVIDER_ID!r},",
                "        provider_class='deterministic_test',",
                "        data_egress_class='none',",
                "        connection_type_id=None,",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )


def _write_history_agent_plugin(source_root: Path) -> None:
    plugin_dir = source_root / "history_agent"
    module_name = "history_agent_runtime"
    write_manifest(
        plugin_dir,
        plugin_id=AGENT_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[{"name": "agent.run", "risk_class": "high"}],
        requires=["model.infer"],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "def handle(request, context):",
                "    history = context.read_bounded_conversation_history()",
                "    history_blocks = [",
                "        block",
                "        for message in history.messages",
                "        for block in message.content",
                "    ]",
                "    narrowed = {",
                "        'schema_version': 1,",
                "        'input': history_blocks + list(request.payload['goal']),",
                "        'generation': {},",
                "        'metadata': {},",
                "    }",
                "    delegated = context.invoke_bound_model_inference(",
                "        narrowed,",
                "        conversation_history_handles=tuple(",
                "            message.handle for message in history.messages",
                "        ),",
                "    )",
                "    if getattr(delegated, 'invocation_state', None) != 'succeeded':",
                "        raise RuntimeError('bound model unavailable')",
                "    return {",
                "        'schema_version': 1,",
                "        'output': delegated.response_envelope.data['output'],",
                "    }",
                "",
                "def register(registration):",
                "    registration.provide_capability(",
                f"        provider_id={AGENT_PROVIDER_ID!r},",
                "        capability_name='agent.run',",
                "        risk_class='high',",
                "        handler=handle,",
                "    )",
                "    registration.declare_agent_run_model_requirement(",
                f"        provider_id={AGENT_PROVIDER_ID!r},",
                f"        execution_profile={HISTORY_PROFILE!r},",
                "    )",
                "    registration.declare_agent_run_model_requirement(",
                f"        provider_id={AGENT_PROVIDER_ID!r},",
                "        execution_profile="
                f"{AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE!r},",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    unittest.main()
