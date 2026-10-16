"""Canonical turn/Run uncertainty joins with real worker and MCP histories."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.agent_worker.session import AgentRunSequentialWorkerUnavailableError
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
from branespace.app.services.agents.sessions.lifecycle.completion_graph import (
    _record_turn_execution_relation,
)
from branespace.app.services.agents.sessions.lifecycle.session_mutations import create_session
from branespace.app.services.governance.connections.network.policy import (
    RemoteNetworkPolicyUnavailable,
)
from branespace.data_layer.sqlite.agents.conversation_turns.store import SQLiteAgentSessionTurnStore
from branespace.data_layer.sqlite.agents.delegations.function_tool_turns import (
    function_tool_turn_by_id,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
    AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
    AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AGENT_SESSION_TURN_OUTCOME_UNKNOWN_EVENT_TYPE,
    CORE_CONVERSATION_HAS_TURN_RELATION_TYPE,
    CORE_CONVERSATION_TURN_BRANE_TYPE,
    CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE,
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
from tests.integration.agents.function_tool_approval.worker import (
    test_live_currentness as live_fixture,
)
from tests.integration.agents.function_tool_approval.worker import test_terminalization as fixture
from tests.support.extensions.mcp_gateway import reply
from tests.support.substrate.home import sqlite_session, sqlite_storage_provider

ACTOR = "local.node.operator"


class FunctionToolTurnInspectionTests(unittest.TestCase):
    def setUp(self):
        original = live_fixture.initialize_session

        def initialize(**values):
            self.turn = queued_and_running_turn(values["home"], values["binding"].payload)
            return original(**values)

        self.f = fixture.FunctionToolTerminalizationTests()
        self.addCleanup(self.f.doCleanups)
        with patch.object(live_fixture, "initialize_session", side_effect=initialize):
            self.f.setUp()

    def test_terminal_uncertain_turn_classifies_only_its_unclosed_dispatch(self):
        with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
            self.f.h.execute(behavior=lambda body, _: reply(body, {"isError": True, "content": []}))
        terminal = self.f.terminalizer().terminalize_failure(
            **self.f.terminal_values(clean=False), reason_code="worker_failed"
        )
        self.assertEqual(terminal.state, "outcome_unknown")
        self.record_unknown_turn()
        h = self.f.f.h
        require_function_tool_turn(
            function_tool_turn_by_id(h.connection, turn_id=self.turn.turn_id)
        )
        result = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(h.home), home=h.home, job_id=h.job.id
        )
        self.assertEqual(result["classification"], "outcome_unknown")
        value = result["record"]
        self.assertEqual(value["turn_id"], self.turn.turn_id)
        self.assertEqual(value["turn_state"], "outcome_unknown")
        self.assertEqual((value["job_state"], value["run_state"]), ("running", "running"))
        self.assertEqual(value["quarantined_resource"]["scope"], "run")
        self.assertEqual(value["quarantined_resource"]["run_id"], h.run.id)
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

    def test_completed_turn_keeps_known_tool_limitations_and_bounded_receipt_cursor(self):
        with patch.object(
            self.f.f.executor._network,
            "require_current",
            side_effect=RemoteNetworkPolicyUnavailable,
        ):
            provider_result, _, seen = self.f.h.execute()
        self.assertEqual(seen, [])
        terminal = self.f.terminalizer().terminalize_success(
            **self.f.terminal_values(), provider_result=provider_result
        )
        self.assertEqual(terminal.state, "succeeded")
        self.record_unknown_turn(state=AgentSessionTurnState.COMPLETED)
        result = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(self.f.f.h.home),
            home=self.f.f.h.home,
            job_id=self.f.f.h.job.id,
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
                "home": self.f.f.h.home,
                "storage_provider": sqlite_storage_provider(self.f.f.h.home),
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
                str(self.f.f.h.home),
                self.f.f.h.job.id,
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
        with inspection_client(self.f.f.h.home) as client:
            for path, expected in (
                (f"/api/v1/agent-runs/{self.f.f.h.job.id}/function-tool-inspection", run),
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
            (["agent-runs", "function-tool-inspect", self.f.f.h.job.id], run),
            (
                ["agent-sessions", "tool-receipts", self.turn.conversation_id, self.turn.turn_id],
                page,
            ),
        ):
            code, stdout, stderr = run_cli([*command, "--home", str(self.f.f.h.home)])
            self.assertEqual(
                (code, stderr),
                (1 if self.turn.state is AgentSessionTurnState.OUTCOME_UNKNOWN else 0, ""),
            )
            self.assertEqual(json.loads(stdout), expected)

    def require_corrupt_turn_copies_rejected(self):
        h = self.f.f.h
        source = function_tool_turn_by_id(h.connection, turn_id=self.turn.turn_id)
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
                with closing(sqlite3.connect(path)) as target:
                    target.row_factory = sqlite3.Row
                    h.connection.backup(target)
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
                provider = replace(select_core_storage(h.home).conversation_storage(), path=path)
                result = inspect_function_tool_run(
                    home=home, job_id=h.job.id, storage_provider=provider
                )
                self.assertEqual(result["classification"], "structural_invalid")
                self.assertIsNone(result["record"])
                with self.assertRaisesRegex(
                    FunctionToolReceiptsUnavailable, "^function_tool_turn_receipts_unavailable$"
                ):
                    self.read_receipts(home=home, storage_provider=provider)

    def record_unknown_turn(self, *, state=AgentSessionTurnState.OUTCOME_UNKNOWN):
        h = self.f.f.h
        registry = registry_for(h.storage)
        store = SQLiteAgentSessionTurnStore(h.connection)
        move = h.store.list_moves_for_run(h.run.id)[-1]
        output = None
        reason_code = "execution_outcome_unknown"
        with h.transactions.transaction() as scope:
            _record_turn_execution_relation(
                registry=registry,
                scope=scope,
                turn_id=self.turn.turn_id,
                job_id=h.job.id,
                run_id=h.run.id,
                move_id=move.id,
                actor_id=ACTOR,
            )
            if state is AgentSessionTurnState.COMPLETED:
                reason_code = "completed"
                output = registry.create_brane_in_current_transaction(
                    scope=scope, brane_type="core.message", actor_id=ACTOR
                )
                registry.create_relation_in_current_transaction(
                    scope=scope,
                    relation_type=CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE,
                    actor_id=ACTOR,
                    participants=(
                        RelationParticipant(
                            role="turn",
                            target_type=RelationTargetType.BRANE,
                            target_id=self.turn.turn_id,
                            position=1,
                        ),
                        RelationParticipant(
                            role="message",
                            target_type=RelationTargetType.BRANE,
                            target_id=output.id,
                            position=2,
                        ),
                    ),
                )
            event = h.events.append(
                event_type=AGENT_SESSION_TURN_OUTCOME_UNKNOWN_EVENT_TYPE
                if output is None
                else AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
                actor_id=ACTOR,
                source=AGENT_SESSION_TURN_EVENT_SOURCE,
                payload=turn_event_payload(
                    {
                        "turn_id": self.turn.turn_id,
                        "conversation_id": self.turn.conversation_id,
                        "reason_code": reason_code,
                        "previous_revision": self.turn.revision,
                        "agent_run_invocation_id": h.job.payload["invocation_id"],
                        "job_id": h.job.id,
                        "run_id": h.run.id,
                        "move_id": move.id,
                        "model_invocation_terminal_event_id": None,
                        "model_input_message_ids": [],
                        **(
                            {}
                            if output is None
                            else {
                                "output_message_id": output.id,
                                "output_content_object_id": "3" * 64,
                            }
                        ),
                    }
                ),
            )
            self.turn = store.mark_terminal(
                turn_id=self.turn.turn_id,
                expected_revision=self.turn.revision,
                expected_state=self.turn.state,
                state=state,
                event_id=event.id,
                event_sequence=event.sequence,
                reason_code=reason_code,
                reason="Execution outcome is unknown." if output is None else "Completed.",
                timestamp=stamp(),
                agent_run_invocation_id=h.job.payload["invocation_id"],
                job_id=h.job.id,
                run_id=h.run.id,
                move_id=move.id,
                output_message_id=None if output is None else output.id,
                output_content_object_id=None if output is None else "3" * 64,
            )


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
