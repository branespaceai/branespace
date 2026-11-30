from __future__ import annotations

import json
import os
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path

from branespace.app.services.agents.runs.core import grant_agent_run_model_authority
from branespace.app.services.agents.runs.core.commands import (
    _invoke_agent_run_from_local_http_with_id,
)
from branespace.app.services.agents.runs.core.context import (
    AgentRunConversationHistorySource,
    AgentRunConversationHistorySourceMessage,
)
from branespace.app.services.agents.runs.sequential.execution.foreground.artifact_handoff import (
    SequentialGeneratedArtifactHandoff,
)
from branespace.app.services.agents.sessions.runtime.sequential_runtime import (
    ProductionAgentSessionSequentialRunner,
)
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_EXECUTION_PROFILE,
    AgentSessionTurnAttachment,
    AgentSessionTurnRecord,
    AgentSessionTurnSelection,
    AgentSessionTurnState,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_CONTRACT_DIGEST,
    MODEL_INFER_CONTRACT_ID,
    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_inference_contextual import (
    MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
    MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from tests.support.plugins.lifecycle import (
    initialized_home,
)

PROJECT_ROOT = Path(__file__).resolve().parents[5]
CORE_PLUGIN_SOURCE_ROOT = PROJECT_ROOT / "plugins"
EXTERNAL_PLUGIN_SOURCE_ROOT = Path(
    os.environ.get("BRANESPACE_TEST_ENGINE_ROOT", PROJECT_ROOT.parent / "branespace_plugins")
)
EXTERNAL_AGENT_PLUGIN_ID = "ai.branespace.core.agentic_engine"
EXTERNAL_AGENT_PROVIDER_ID = f"{EXTERNAL_AGENT_PLUGIN_ID}.agent_run"
EXTERNAL_SEQUENTIAL_AGENT_PROVIDER_ID = f"{EXTERNAL_AGENT_PROVIDER_ID}.sequential_trusted_host"

MODEL_PLUGIN_ID = "ai.branespace.fixture.external_history_model"
MODEL_PROVIDER_ID = f"{MODEL_PLUGIN_ID}.default"
MODEL_ID = "external-history-model-v1"
MODEL_PROVIDER_CLASS = "cloud_api"
MODEL_DATA_EGRESS_CLASS = "external_provider"

HISTORY_PROFILE = AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE
PRIOR_USER_MESSAGE_ID = "prior-user-message"
PRIOR_ASSISTANT_MESSAGE_ID = "prior-assistant-message"
CURRENT_GOAL_BLOCK = {"type": "text", "text": "Current question with an attachment."}
CURRENT_ATTACHMENT_BLOCK = {
    "type": "artifact",
    "artifact_id": "00000000-0000-4000-8000-000000000001",
    "artifact_version_id": "00000000-0000-4000-8000-000000000002",
    "content_object_id": ("97b0560280ed60a5a1eaa1bc45492543c8a986ad5a25b468c427eb83c3e88191"),
    "display_name": "current.txt",
    "media_type": "text/plain",
    "size_bytes": 7,
    "encoding": "base64",
    "data": "Y3VycmVudA==",
}


class ExternalAgenticEngineConversationHistoryIntegrationTests(unittest.TestCase):
    def test_real_agentic_engine_sends_history_goal_and_attachment_once(self) -> None:
        self.assertTrue(
            (EXTERNAL_PLUGIN_SOURCE_ROOT / "agentic_engine" / "plugin.json").is_file(),
            "the sibling branespace_plugins/agentic_engine checkout is required",
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            fixture_source_root = root / "plugins"
            call_log = root / "model-calls.jsonl"
            _write_capturing_model_provider(fixture_source_root, call_log=call_log)
            app_home = initialized_home(root)

            source_roots = _install_external_engine(app_home, fixture_source_root)
            runtime = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=source_roots,
            )
            granted = grant_agent_run_model_authority(
                storage_provider=runtime._publication_metadata.storage_provider,
                home=app_home,
                runtime_snapshot=runtime,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                actor_id="local.node.operator",
                agent_provider_id=EXTERNAL_AGENT_PROVIDER_ID,
                expected_agent_provider_plugin_id=EXTERNAL_AGENT_PLUGIN_ID,
                model_provider_id=MODEL_PROVIDER_ID,
                expected_model_provider_plugin_id=MODEL_PLUGIN_ID,
                model_id=MODEL_ID,
                execution_profile=HISTORY_PROFILE,
            )
            self.assertTrue(granted.conjunction_active, granted)
            self.assertEqual(granted.provider_class, MODEL_PROVIDER_CLASS)
            self.assertEqual(granted.data_egress_class, MODEL_DATA_EGRESS_CLASS)
            self.assertEqual(
                {(item.kind, item.state) for item in granted.required_grants},
                {
                    ("leaf_model", "active"),
                    ("conversation_history", "active"),
                },
            )

            history_read_count = 0

            def read_history(authority_revalidator) -> AgentRunConversationHistorySource:
                nonlocal history_read_count
                history_read_count += 1
                with (
                    runtime._publication_metadata.storage_provider.session() as session,
                    session.transaction() as scope,
                ):
                    authority_revalidator(session, scope)
                    source = AgentRunConversationHistorySource(
                        messages=(
                            AgentRunConversationHistorySourceMessage(
                                message_id=PRIOR_USER_MESSAGE_ID,
                                role="user",
                                text_blocks=("Previous user question.",),
                            ),
                            AgentRunConversationHistorySourceMessage(
                                message_id=PRIOR_ASSISTANT_MESSAGE_ID,
                                role="assistant",
                                text_blocks=("Previous assistant answer.",),
                            ),
                        ),
                        truncated=False,
                    )
                return source

            result = _invoke_agent_run_from_local_http_with_id(
                storage_provider=runtime._publication_metadata.storage_provider,
                home=app_home,
                request_payload={
                    "schema_version": 1,
                    "goal": [CURRENT_GOAL_BLOCK],
                    "attachments": [CURRENT_ATTACHMENT_BLOCK],
                    "metadata": {},
                },
                agent_provider_id=EXTERNAL_AGENT_PROVIDER_ID,
                model_provider_id=MODEL_PROVIDER_ID,
                model_id=MODEL_ID,
                plugin_source_roots=source_roots,
                agent_run_invocation_id=str(uuid.uuid4()),
                runtime_loading_result=runtime,
                execution_profile=HISTORY_PROFILE,
                conversation_history_source=read_history,
            )

            self.assertEqual(result.invocation_state, "succeeded", result)
            self.assertEqual(
                result.model_input_message_ids,
                (PRIOR_USER_MESSAGE_ID, PRIOR_ASSISTANT_MESSAGE_ID),
            )
            self.assertEqual(history_read_count, 1)

            calls = tuple(
                json.loads(line) for line in call_log.read_text(encoding="utf-8").splitlines()
            )
            self.assertEqual(len(calls), 1)
            required_blocks = (
                {"type": "text", "text": "Previous user question."},
                {"type": "text", "text": "Previous assistant answer."},
                CURRENT_GOAL_BLOCK,
                CURRENT_ATTACHMENT_BLOCK,
            )
            _assert_blocks_appear_once_in_order(
                self,
                input_blocks=calls[0]["input"],
                required_blocks=required_blocks,
            )

            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection).list_events()
            self.assertEqual(
                sum(event.event_type == MODEL_INVOCATION_STARTED_EVENT_TYPE for event in events),
                1,
            )
            self.assertEqual(
                sum(event.event_type == MODEL_INVOCATION_COMPLETED_EVENT_TYPE for event in events),
                1,
            )

    def test_real_agentic_engine_revalidates_both_companion_history_profiles(self) -> None:
        self.assertTrue(
            (EXTERNAL_PLUGIN_SOURCE_ROOT / "agentic_engine" / "plugin.json").is_file(),
            "the sibling branespace_plugins/agentic_engine checkout is required",
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            fixture_source_root = root / "plugins"
            call_log = root / "model-calls.jsonl"
            _write_capturing_model_provider(fixture_source_root, call_log=call_log)
            app_home = initialized_home(root)
            source_roots = _install_external_engine(app_home, fixture_source_root)
            runtime = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=source_roots,
            )
            external_profiles = {
                requirement.execution_profile
                for requirement in runtime.agent_run_model_requirements
                if requirement.provider_id == EXTERNAL_AGENT_PROVIDER_ID
            }
            self.assertTrue(
                {
                    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
                    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
                }.issubset(external_profiles),
            )
            self.assertTrue(
                {
                    AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE,
                    AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_CONTEXTUAL_EXECUTION_PROFILE,
                }.isdisjoint(external_profiles),
            )

            for profile in (
                AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
                AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
            ):
                granted = grant_agent_run_model_authority(
                    storage_provider=runtime._publication_metadata.storage_provider,
                    home=app_home,
                    runtime_snapshot=runtime,
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    actor_id="local.node.operator",
                    agent_provider_id=EXTERNAL_AGENT_PROVIDER_ID,
                    expected_agent_provider_plugin_id=EXTERNAL_AGENT_PLUGIN_ID,
                    model_provider_id=MODEL_PROVIDER_ID,
                    expected_model_provider_plugin_id=MODEL_PLUGIN_ID,
                    model_id=MODEL_ID,
                    execution_profile=profile,
                )
                self.assertTrue(granted.conjunction_active, (profile, granted))

            runner = ProductionAgentSessionSequentialRunner(
                app_home=app_home,
                authority_scope="local.node",
                host_generation_id=str(uuid.uuid4()),
                shell_origin="http://127.0.0.1:5173",
                presenter_registry=object(),  # type: ignore[arg-type]
                runtime_snapshot=runtime,
                computer_resources=object(),  # type: ignore[arg-type]
                challenge_custody=object(),  # type: ignore[arg-type]
                command_coordinator=object(),  # type: ignore[arg-type]
                generated_artifact_handoff=SequentialGeneratedArtifactHandoff(),
            )
            for contextual in (False, True):
                with (
                    self.subTest(contextual=contextual),
                    closing(connect_database(database_path(app_home))) as connection,
                ):
                    connection.execute("BEGIN")
                    try:
                        runner.revalidate_conversation_history_authority(
                            claimed=_queued_sequential_turn(contextual=contextual),
                            grants=SQLiteScopedPermissionGrantStore(connection),
                        )
                        connection.execute("COMMIT")
                    except Exception:
                        connection.execute("ROLLBACK")
                        raise


def _assert_blocks_appear_once_in_order(
    case: unittest.TestCase,
    *,
    input_blocks: list[dict[str, object]],
    required_blocks: tuple[dict[str, object], ...],
) -> None:
    positions: list[int] = []
    for required in required_blocks:
        matches = [
            position for position, candidate in enumerate(input_blocks) if candidate == required
        ]
        case.assertEqual(len(matches), 1, (required, matches, input_blocks))
        positions.append(matches[0])
    case.assertEqual(positions, sorted(positions), input_blocks)


def _queued_sequential_turn(*, contextual: bool) -> AgentSessionTurnRecord:
    attachments = (
        (
            AgentSessionTurnAttachment(
                position=1,
                artifact_id="00000000-0000-4000-8000-000000000011",
                artifact_version_id="00000000-0000-4000-8000-000000000012",
                content_object_id="1" * 64,
                display_name="context.txt",
                media_type="text/plain",
                size_bytes=7,
            ),
        )
        if contextual
        else ()
    )
    return AgentSessionTurnRecord(
        turn_id=str(uuid.uuid4()),
        conversation_id=str(uuid.uuid4()),
        submitted_message_id=str(uuid.uuid4()),
        submitted_content_object_id="2" * 64,
        selection=AgentSessionTurnSelection(
            preset_id="preset_11111111111111111111111111111111",
            preset_revision="rev_" + "1" * 32,
            preset_display_name="External Engine sequential test",
            agent_provider_id=EXTERNAL_SEQUENTIAL_AGENT_PROVIDER_ID,
            agent_provider_plugin_id=EXTERNAL_AGENT_PLUGIN_ID,
            model_provider_id=MODEL_PROVIDER_ID,
            model_provider_plugin_id=MODEL_PLUGIN_ID,
            model_id=MODEL_ID,
        ),
        state=AgentSessionTurnState.QUEUED,
        revision=1,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        accepted_event_id=str(uuid.uuid4()),
        accepted_event_sequence=1,
        latest_event_id=str(uuid.uuid4()),
        latest_event_sequence=1,
        reason_code="accepted",
        reason="Core durably accepted the turn for execution.",
        created_at="2026-08-29T08:00:00.000Z",
        updated_at="2026-08-29T08:00:00.000Z",
        attachments=attachments,
        attachment_egress_confirmed=contextual,
        execution_profile=(
            AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_EXECUTION_PROFILE
            if contextual
            else AGENT_SESSION_SEQUENTIAL_EXECUTION_PROFILE
        ),
        conversation_authority_agent_provider_id=EXTERNAL_AGENT_PROVIDER_ID,
        conversation_authority_agent_provider_plugin_id=EXTERNAL_AGENT_PLUGIN_ID,
    )


def _install_external_engine(home: Path, fixture_source_root: Path) -> tuple[Path, ...]:
    from branespace.app.services.extensions.management.lifecycle.commands import (
        activate_plugin,
        enable_plugin,
        install_plugin,
    )

    roots = (CORE_PLUGIN_SOURCE_ROOT, fixture_source_root, EXTERNAL_PLUGIN_SOURCE_ROOT)
    for plugin_id in (
        MODEL_PLUGIN_ID,
        "ai.branespace.context.compaction",
        EXTERNAL_AGENT_PLUGIN_ID,
    ):
        command = dict(home=home, plugin_id=plugin_id, command_origin=LOCAL_CLI_COMMAND_ORIGIN)
        install_plugin(**command, plugin_source_roots=roots)
        enable_plugin(**command)
        activated = activate_plugin(**command, plugin_source_roots=roots)
        if not activated.activated:
            raise AssertionError(f"{plugin_id}: {activated.failure_detail}")
    return roots


def _write_capturing_model_provider(source_root: Path, *, call_log: Path) -> None:
    plugin_dir = source_root / "external_history_model"
    module_name = "external_history_model_runtime"
    contract_references = [
        {
            "steward_plugin_id": MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
            "contract_id": MODEL_INFER_CONTRACT_ID,
            "contract_digest": MODEL_INFER_CONTRACT_DIGEST,
        },
        {
            "steward_plugin_id": MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
            "contract_id": MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
            "contract_digest": MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
        },
    ]
    manifest = {
        "id": MODEL_PLUGIN_ID,
        "name": "External History Model Fixture",
        "version": "0.1.0",
        "type": "feature",
        "entrypoints": {"python": f"{module_name}:register"},
        "runtime_artifacts": [f"{module_name}.py"],
        "capabilities": {
            "provides": [
                {
                    "name": MODEL_INFER_CAPABILITY_NAME,
                    "risk_class": "high",
                    "contract_references": contract_references,
                }
            ],
            "requires": [],
        },
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }
    plugin_dir.mkdir(parents=True, exist_ok=True)
    (plugin_dir / "plugin.json").write_text(
        json.dumps(manifest, indent=2) + "\n",
        encoding="utf-8",
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "import json",
                "",
                f"CALL_LOG = {str(call_log)!r}",
                "",
                "",
                "def handle(request):",
                "    record = {'input': [dict(block) for block in request.payload['input']]}",
                "    with open(CALL_LOG, 'a', encoding='utf-8') as stream:",
                "        stream.write(json.dumps(record, sort_keys=True) + '\\n')",
                "    return {",
                "        'schema_version': 1,",
                "        'output': [{'type': 'text', 'text': 'captured history'}],",
                "        'stop_reason': 'complete',",
                "        'provider_trace': {",
                "            'provider_id': request.selected_provider_id,",
                "            'provider_plugin_id': request.selected_provider_plugin_id,",
                f"            'request_schema': {MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID!r},",
                f"            'response_schema': {MODEL_INFER_RESPONSE_SCHEMA_ID!r},",
                "        },",
                "    }",
                "",
                "",
                "def register(registration):",
                "    registration.provide_capability(",
                f"        provider_id={MODEL_PROVIDER_ID!r},",
                f"        capability_name={MODEL_INFER_CAPABILITY_NAME!r},",
                "        risk_class='high',",
                "        handler=handle,",
                "    )",
                "    registration.declare_provider_contract(",
                f"        provider_id={MODEL_PROVIDER_ID!r},",
                f"        steward_plugin_id={MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID!r},",
                f"        contract_id={MODEL_INFER_CONTRACT_ID!r},",
                f"        contract_digest={MODEL_INFER_CONTRACT_DIGEST!r},",
                "    )",
                "    registration.declare_provider_contract(",
                f"        provider_id={MODEL_PROVIDER_ID!r},",
                f"        steward_plugin_id={MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID!r},",
                f"        contract_id={MODEL_INFER_CONTEXTUAL_CONTRACT_ID!r},",
                f"        contract_digest={MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST!r},",
                "    )",
                "    registration.declare_model_inference_authority(",
                f"        provider_id={MODEL_PROVIDER_ID!r},",
                f"        provider_class={MODEL_PROVIDER_CLASS!r},",
                f"        data_egress_class={MODEL_DATA_EGRESS_CLASS!r},",
                "        connection_type_id=None,",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    unittest.main()
