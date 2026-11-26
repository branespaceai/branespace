"""Canonical turn/Run uncertainty joins with real worker and MCP histories."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import unittest
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.conversations.messages.message_graph import (
    prepare_text_blocks_content,
    record_message_graph_in_current_transaction,
)
from branespace.app.services.agents.conversations.messages.storage import registry_for
from branespace.app.services.agents.runs.function_tools.inspection.receipts import (
    FunctionToolReceiptsUnavailable,
)
from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agents.runs.function_tools.inspection.turn_facts import (
    require_function_tool_turn,
)
from branespace.app.services.agents.runs.function_tools.inspection.turn_receipts import (
    read_function_tool_turn_receipts,
)
from branespace.app.services.agents.sessions.lifecycle.session_mutations import create_session
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.app.services.governance.connections.execution.tools import (
    RemoteFunctionToolExecutor,
)
from branespace.app.services.governance.connections.network.policy import (
    RemoteNetworkPolicyUnavailable,
)
from branespace.data_layer.sqlite.agents.conversation_turns.store import SQLiteAgentSessionTurnStore
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
    AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    CORE_CONVERSATION_HAS_TURN_RELATION_TYPE,
    CORE_CONVERSATION_TURN_BRANE_TYPE,
    CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE,
    AgentSessionTurnRecord,
    AgentSessionTurnSelection,
    AgentSessionTurnState,
    turn_event_payload,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from tests.integration.agents.function_tool_approval.inspection.test_inspection_surfaces import (
    inspection_client,
    run_cli,
)
from tests.integration.agents.function_tool_approval.worker.test_remote_worker import FINAL
from tests.integration.agents.function_tools.remote_storage import test_launch as remote_launch
from tests.support.extensions.mcp_gateway import reply, tool
from tests.support.substrate.home import sqlite_session, sqlite_storage_provider

ACTOR = "local.node.operator"


class FunctionToolTurnInspectionTests(unittest.TestCase):
    def setUp(self):
        self.f = remote_launch.SQLiteRemoteLaunchTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def launch_turn(self, **options):
        # The public conversation owner publishes the worker's actual outcome.
        # Do not synthesize a terminal turn around an unrelated fixture Run.
        with patch.object(
            remote_launch, "execute_function_tool_cli_launch", execute_function_tool_cli_turn
        ):
            self.turn, seen = self.f.launch_remote(**options)
        return seen

    def test_terminal_uncertain_turn_classifies_only_its_unclosed_dispatch(self):
        seen = self.launch_turn(
            response=lambda body, _: reply(body, {"isError": True, "content": []})
        )
        self.assertEqual(len(seen), 1)
        self.assertEqual(len(self.f.source.requests()), 1)
        self.assertIs(self.turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        (binding,) = self.f.profile.record.document.function_tool_bindings.bindings
        self.assertEqual(
            self.turn.reason,
            f"“{binding.payload['public_name']}” returned an error. Branespace stopped because "
            "the service may have completed part of the request. Review tool activity before trying again.",
        )
        with self.f.reopen().session(readonly=True) as reader, reader.read_snapshot():
            require_function_tool_turn(reader.function_tool_turns.by_id(self.turn.turn_id))
            (attempt,) = reader.tool_invocations.list_for_run(self.turn.run_id)
            self.assertIsNotNone(attempt.dispatch)
            self.assertIsNone(attempt.settlement)
        result = inspect_function_tool_run(
            storage_provider=self.f.reopen(), home=self.f.home, job_id=self.turn.job_id
        )
        self.assertEqual(result["classification"], "outcome_unknown")
        value = result["record"]
        self.assertEqual(value["turn_id"], self.turn.turn_id)
        self.assertEqual(value["turn_state"], "outcome_unknown")
        self.assertEqual((value["job_state"], value["run_state"]), ("running", "running"))
        self.assertEqual(value["quarantined_resource"]["scope"], "run")
        self.assertEqual(value["quarantined_resource"]["run_id"], self.turn.run_id)
        self.assertIsNone(value["terminal_closure_event_id"])
        self.assertEqual((value["known_attempt_count"], value["known_unsuccessful_count"]), (0, 0))
        self.assertFalse(value["completed_with_tool_limitations"])
        self.assertEqual(list(value["receipts"]["items"]), [])
        page = self.read_receipts()
        self.assertEqual(
            (page["state"], page["run_classification"]), ("outcome_unknown", "outcome_unknown")
        )
        self.assertEqual((page["known_attempt_count"], page["known_unsuccessful_count"]), (0, 0))
        self.assertEqual(list(page["items"]), [])
        self.assertFalse(page["completed_with_tool_limitations"])
        self.require_restart_projection(result, page)
        self.require_corrupt_turn_copies_rejected()

    def test_prior_success_is_preserved_when_another_tool_loses_its_response(self):
        catalog = [
            tool("docs_lookup") | {"title": "Docs Lookup"},
            tool("spec_lookup") | {"title": "Spec Lookup"},
        ]
        calls = []

        def respond(body, _headers):
            calls.append(body["params"]["name"])
            if len(calls) == 2:
                return None, None, None, []
            _, second = self.f.profile.record.document.function_tool_bindings.bindings
            self.f.source.set_response(
                {
                    "schema_version": 1,
                    "response_kind": "tool_proposal",
                    "proposal": {
                        "tool_alias": second.definition.payload["tool_alias"],
                        "arguments_json": '{"message":"second lookup"}',
                    },
                }
            )
            return reply(body, {"content": [{"type": "text", "text": "fixture lookup result"}]})

        self.launch_turn(response=respond, catalog_tools=catalog, expected_reviews=2)
        first, second = self.f.profile.record.document.function_tool_bindings.bindings
        self.assertEqual(calls, [item.payload["remote_tool_id"] for item in (first, second)])
        self.assertIs(self.turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertIn(second.payload["public_name"], self.turn.reason)
        self.assertNotIn(first.payload["public_name"], self.turn.reason)
        self.assertIn("couldn’t confirm the result", self.turn.reason)
        page = self.read_receipts()
        (receipt,) = page["items"]
        self.assertEqual(
            (receipt["display_name"], receipt["settlement"]),
            (first.payload["public_name"], "succeeded"),
        )
        self.assertEqual((page["known_attempt_count"], page["known_unsuccessful_count"]), (1, 0))
        self.assertEqual(len(self.f.source.requests()), 2)
        self.assertIsNone(self.turn.output_message_id)

    def test_completed_turn_keeps_known_tool_limitations_and_bounded_receipt_cursor(self):
        invoke = RemoteFunctionToolExecutor.invoke
        denied = []

        def deny_network(executor, **options):
            with patch.object(
                executor._network, "require_current", side_effect=RemoteNetworkPolicyUnavailable
            ) as check:
                result = invoke(executor, **options)
            check.assert_called()
            denied.append(True)
            self.f.source.set_response(FINAL)
            return result

        with patch.object(RemoteFunctionToolExecutor, "invoke", deny_network):
            seen = self.launch_turn()
        self.assertEqual(denied, [True])
        self.assertEqual(seen, [])
        self.assertEqual(len(self.f.source.requests()), 2)
        self.assertIs(self.turn.state, AgentSessionTurnState.COMPLETED)
        result = inspect_function_tool_run(
            storage_provider=self.f.reopen(),
            home=self.f.home,
            job_id=self.turn.job_id,
        )
        self.assertEqual(result["classification"], "completed")
        page = self.read_receipts(page_limit=1)
        self.assertEqual(page["schema_id"], "conversation.turn.tool_receipt_page.v1")
        self.assertEqual(page["state"], "completed")
        self.assertEqual((page["known_attempt_count"], page["known_unsuccessful_count"]), (1, 1))
        self.assertTrue(page["completed_with_tool_limitations"])
        (receipt,) = page["items"]
        self.assertEqual(
            (receipt["settlement"], receipt["effect_certainty"]), ("failed", "no_effect")
        )
        empty = self.read_receipts(after_sequence=receipt["sequence"], page_limit=1)
        self.assertEqual(list(empty["items"]), [])
        self.assertEqual(empty["known_unsuccessful_count"], 1)
        self.assertTrue(empty["completed_with_tool_limitations"])
        self.assertIsNone(empty["next_after_sequence"])
        self.require_restart_projection(result, page)

    def test_empty_turn_and_mismatch_are_distinct_from_invalid_queries(self):
        self.f.arrange_profile()
        self.f.prepare_owner()
        self.turn = self.f.turn
        self.assertIsNone(self.turn.run_id)
        page = self.read_receipts()
        self.assertEqual((page["state"], page["known_attempt_count"]), ("running", 0))
        self.assertIsNone(page["run_classification"])
        self.assertEqual(list(page["items"]), [])
        for fields in ({"session_id": str(uuid4())}, {"turn_id": str(uuid4())}):
            self.assertIsNone(self.read_receipts(**fields))
        for fields in (
            {"page_limit": True},
            {"page_limit": 257},
            {"after_sequence": -1},
            {"after_sequence": 2**63},
            {"turn_id": "private invalid id"},
        ):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.read_receipts(**fields)

    def read_receipts(self, **values):
        return read_function_tool_turn_receipts(
            **{
                "home": self.f.home,
                "storage_provider": sqlite_storage_provider(self.f.home),
                "session_id": self.turn.conversation_id,
                "turn_id": self.turn.turn_id,
                **values,
            }
        )

    def require_restart_projection(self, run, page):
        completed = subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                """
import sys
from pathlib import Path
from tests.support.substrate.home import sqlite_storage_provider
from branespace.app.services.agents.runs.function_tools.inspection.runs import inspect_function_tool_run
from branespace.app.services.agents.runs.function_tools.inspection.turn_receipts import read_function_tool_turn_receipts
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
home = Path(sys.argv[1])
run = inspect_function_tool_run(storage_provider=sqlite_storage_provider(home), home=home, job_id=sys.argv[2])
page = read_function_tool_turn_receipts(
    storage_provider=sqlite_storage_provider(home), home=home,
    session_id=sys.argv[3], turn_id=sys.argv[4])
print(canonical_json_bytes({'run': run, 'page': page}).decode())
""",
                str(self.f.home),
                self.turn.job_id,
                self.turn.conversation_id,
                self.turn.turn_id,
            ],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        rebuilt = json.loads(completed.stdout)
        self.assertEqual(rebuilt, {"run": run, "page": page})
        self.assertNotIn("private worker result", completed.stdout)
        with inspection_client(self.f.home) as client:
            for path, expected in (
                (f"/api/v1/agent-runs/{self.turn.job_id}/function-tool-inspection", run),
                (
                    f"/api/v1/agent-sessions/{self.turn.conversation_id}/turns/{self.turn.turn_id}/tool-receipts",
                    page,
                ),
            ):
                response = client.get(path)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json(), expected)
                self.assertEqual(response.headers["cache-control"], "no-store")
        for command, expected in (
            (["agent-runs", "function-tool-inspect", self.turn.job_id], run),
            (
                ["agent-sessions", "tool-receipts", self.turn.conversation_id, self.turn.turn_id],
                page,
            ),
        ):
            code, stdout, stderr = run_cli([*command, "--home", str(self.f.home)])
            self.assertEqual(
                (code, stderr),
                (1 if self.turn.state is AgentSessionTurnState.OUTCOME_UNKNOWN else 0, ""),
            )
            self.assertEqual(json.loads(stdout), expected)

    def require_corrupt_turn_copies_rejected(self):
        with self.f.reopen().session(readonly=True) as reader, reader.read_snapshot():
            source = reader.function_tool_turns.by_id(self.turn.turn_id)
        for kind in (
            "duplicate_terminal",
            "duplicate_relation_event",
            "foreign_actor",
            "run_mismatch",
        ):
            with self.subTest(kind=kind), TemporaryDirectory() as directory:
                home = Path(directory)
                path = database_path(home)
                path.parent.mkdir(parents=True, exist_ok=True)
                with (
                    closing(connect_existing_database(database_path(self.f.home))) as original,
                    closing(sqlite3.connect(path)) as target,
                ):
                    target.row_factory = sqlite3.Row
                    original.backup(target)
                    if kind == "run_mismatch":
                        target.execute(
                            "UPDATE conversation_agent_turns SET run_id = ? WHERE turn_id = ?",
                            (str(uuid4()), self.turn.turn_id),
                        )
                    elif kind == "foreign_actor":
                        target.execute("DROP TRIGGER events_no_update")
                        target.execute(
                            "UPDATE events SET actor_id = 'synthetic.foreign' WHERE id = ?",
                            (self.turn.latest_event_id,),
                        )
                    else:
                        event = (
                            source.lifecycle[-1]
                            if kind == "duplicate_terminal"
                            else source.relation_events[-1]
                        )
                        SQLiteEventStore(target).append(
                            event_type=event.event_type,
                            actor_id=event.actor_id,
                            source=event.source,
                            payload=event.payload,
                        )
                    target.commit()
                provider = sqlite_storage_provider(home)
                result = inspect_function_tool_run(
                    home=home, job_id=self.turn.job_id, storage_provider=provider
                )
                self.assertEqual(result["classification"], "structural_invalid")
                self.assertIsNone(result["record"])
                with self.assertRaisesRegex(
                    FunctionToolReceiptsUnavailable, "^function_tool_turn_receipts_unavailable$"
                ):
                    self.read_receipts(home=home, storage_provider=provider)


def queued_and_running_turn(
    home, binding, *, selection=None, text_blocks=None, conversation_id=None
):
    # This uses the existing canonical turn event, brane, relation and projection
    # writers before the fixture's outer Run admission. It is not public Profile
    # submission or a production conversation coordinator.
    if conversation_id is None:
        conversation_id = create_session(
            app_home=home,
            storage_provider=select_core_storage(home).conversation_storage(),
            clock=lambda: datetime.now(UTC),
            origin="local.cli",
            actor_id=ACTOR,
            authority_scope=f"app_home:{home}",
            idempotency_key=str(uuid4()),
        ).session.session_id
    content = None if text_blocks is None else prepare_text_blocks_content(text_blocks)
    content_id = "0" * 64 if content is None else content.object_id.value
    with closing(connect_existing_database(database_path(home))) as connection:
        transactions, events = SQLiteUnitOfWork(connection), SQLiteEventStore(connection)
        fixture_session = sqlite_session(connection, transactions)
        registry = registry_for(fixture_session)
        store = SQLiteAgentSessionTurnStore(connection)
        with transactions.transaction() as scope:

            def brane(kind):
                return registry.create_brane_in_current_transaction(
                    scope=scope, brane_type=kind, actor_id=ACTOR
                )

            conversation = (
                brane("core.conversation")
                if conversation_id is None
                else registry.get_brane(conversation_id)
            )
            if conversation is None or conversation.brane_type != "core.conversation":
                raise ValueError("fixture_conversation_unavailable")
            submitted_id = (
                brane("core.message").id
                if content is None
                else record_message_graph_in_current_transaction(
                    registry=registry,
                    scope=scope,
                    conversation_id=conversation.id,
                    content=content,
                    content_store=fixture_session.structured_content,
                    actor_id=ACTOR,
                ).message_id
            )
            turn_brane = brane(CORE_CONVERSATION_TURN_BRANE_TYPE)
            for kind, participants in (
                (
                    CORE_CONVERSATION_HAS_TURN_RELATION_TYPE,
                    (("conversation", conversation.id), ("turn", turn_brane.id)),
                ),
                (
                    CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE,
                    (("turn", turn_brane.id), ("message", submitted_id)),
                ),
            ):
                registry.create_relation_in_current_transaction(
                    scope=scope,
                    relation_type=kind,
                    actor_id=ACTOR,
                    participants=tuple(
                        RelationParticipant(
                            role=role,
                            target_type=RelationTargetType.BRANE,
                            target_id=identity,
                            position=i,
                        )
                        for i, (role, identity) in enumerate(participants, 1)
                    ),
                )
            selection = selection or AgentSessionTurnSelection(
                preset_id="preset_" + "1" * 32,
                preset_revision="rev_" + "2" * 32,
                preset_display_name="Disposable tool profile",
                **{
                    key: binding[key]
                    for key in (
                        "agent_provider_id",
                        "agent_provider_plugin_id",
                        "model_provider_id",
                        "model_provider_plugin_id",
                        "model_id",
                    )
                },
            )
            accepted = events.append(
                event_type=AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
                source=AGENT_SESSION_TURN_EVENT_SOURCE,
                actor_id=ACTOR,
                payload=turn_event_payload(
                    {
                        "turn_id": turn_brane.id,
                        "conversation_id": conversation.id,
                        "submitted_message_id": submitted_id,
                        "submitted_content_object_id": content_id,
                        "execution_profile": binding["execution_profile"],
                        "preset_id": selection.preset_id,
                        "preset_revision": selection.preset_revision,
                        **{
                            key: binding[key]
                            for key in (
                                "agent_provider_id",
                                "agent_provider_plugin_id",
                                "model_provider_id",
                                "model_provider_plugin_id",
                                "model_id",
                            )
                        },
                        "conversation_authority_agent_provider_id": selection.agent_provider_id,
                        "conversation_authority_agent_provider_plugin_id": selection.agent_provider_plugin_id,
                        "web_presenter_session_id": None,
                        "attachments": [],
                        "attachment_egress_confirmed": False,
                        "command_origin": "local.cli",
                    }
                ),
            )
            queued = store.insert_queued(
                AgentSessionTurnRecord(
                    turn_id=turn_brane.id,
                    conversation_id=conversation.id,
                    submitted_message_id=submitted_id,
                    submitted_content_object_id=content_id,
                    selection=selection,
                    state=AgentSessionTurnState.QUEUED,
                    revision=1,
                    command_origin="local.cli",
                    accepted_event_id=accepted.id,
                    accepted_event_sequence=accepted.sequence,
                    latest_event_id=accepted.id,
                    latest_event_sequence=accepted.sequence,
                    reason_code="accepted",
                    reason="Accepted.",
                    created_at=stamp(),
                    updated_at=stamp(),
                    execution_profile=binding["execution_profile"],
                )
            )
            generation = str(uuid4())
            started = events.append(
                event_type=AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,
                source=AGENT_SESSION_TURN_EVENT_SOURCE,
                actor_id=ACTOR,
                payload=turn_event_payload(
                    {
                        "turn_id": queued.turn_id,
                        "conversation_id": queued.conversation_id,
                        "generation_id": generation,
                        "previous_revision": 1,
                    }
                ),
            )
            return store.mark_running(
                turn_id=queued.turn_id,
                expected_revision=1,
                generation_id=generation,
                event_id=started.id,
                event_sequence=started.sequence,
                timestamp=stamp(),
            )


def stamp():
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
