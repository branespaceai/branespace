"""Initial finite read consent through actual staged policies, worker and durable ledger."""

import json
import os
import unittest
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution import coordinator
from branespace.app.services.agents.runs.function_tools.execution.host_session import (
    FunctionToolWorkerHostSession,
)
from branespace.app.services.agents.runs.function_tools.preparation.delegation import (
    materialize_function_tool_read_requests,
)
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.kernel.domain.tools.agent.authority.approvals import (
    TOOL_DELEGATED_OPERATION_APPROVAL_SCHEMA_ID,
    ToolOperationApproval,
)
from branespace.kernel.domain.tools.agent.authority.delegation_records import (
    TOOL_DELEGATION_PUBLISHED_EVENT,
    ToolDelegationPublication,
)
from branespace.kernel.domain.tools.agent.execution.operations import ToolInvocationReservation
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.ports.tools.approvals import ToolDelegationPersistenceError
from branespace.surfaces.http.features.agents.sequential_presets.function_tool_grant_schemas import (
    FunctionToolGrantRequirementResponse,
)
from tests.integration.agents.function_tool_approval.worker.test_remote_worker import FINAL
from tests.integration.agents.function_tool_preparation.coordinators import (
    test_typed_coordinator as typed,
)
from tests.integration.agents.function_tool_preparation.initial_consent import (
    test_initial_authority as initial,
)
from tests.integration.agents.function_tool_preparation.storage import test_context, test_profile
from tests.integration.agents.function_tools.profiles import test_tool_options as options
from tests.integration.agents.function_tools.storage.test_currentness import SelectedWorkerFixture
from tests.integration.agents.function_tools.storage.test_currentness_facts import (
    _NativeFactsFixture,
)
from tests.integration.agents.function_tools.storage.test_launch import SelectedLaunchContract
from tests.integration.extensions.runtime_agents import (
    test_function_tool_contributions as declarations,
)
from tests.integration.models.context.agent_fixture import setup_context_worker
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


class ReadRequestInputShapeTests(unittest.TestCase):
    def test_internal_empty_default_and_json_array_are_distinct_from_non_array_input(self):
        for entries in ((), []):
            self.assertEqual(materialize_function_tool_read_requests(None, entries), ())
        for entries in ({}, False, "", 0, None):
            with self.subTest(input_type=type(entries).__name__), self.assertRaises(ValueError):
                materialize_function_tool_read_requests(None, entries)


class DelegatedTypedToolCoordinatorTests(unittest.TestCase):
    def setUp(self):
        original_declaration = declarations.declaration
        prepare = initial.prepare_function_tool_cli_turn

        def delegated_declaration():
            value = deepcopy(original_declaration())
            value["policy"]["operation_approval_class"] = "run_delegated"
            return value

        def prepare_requests(**values):
            binding = values["profile"].record.document.function_tool_bindings.bindings[0]
            return prepare(
                **values,
                read_requests=[
                    {
                        "binding_id": binding.payload["binding_id"],
                        "maximum_call_count": 1,
                        "arguments": [{"document_id": "approved-document"}],
                    }
                ],
            )

        with (
            patch.object(declarations, "declaration", delegated_declaration),
            patch.object(options, "declaration", delegated_declaration),
            patch.object(initial, "prepare_function_tool_cli_turn", prepare_requests),
        ):
            typed.TypedFunctionToolCoordinatorTests.setUp(self, public_submission=True)

    execute = typed.TypedFunctionToolCoordinatorTests.execute

    def test_matching_read_uses_initial_consent_and_second_call_exhausts_exact_allowance(self):
        for item in self.f.owner.grants.inspect().requirements:
            FunctionToolGrantRequirementResponse.model_validate(asdict(item)).model_dump_json()
        self.responses.insert(1, deepcopy(self.responses[0]))
        result = self.execute()
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(result.response["move_count"], 4)
        self.assertEqual(self.displays, [])
        self.assertEqual(len(self.f.owner.harness.requests()), 3)
        events = self.f.owner.harness.events.list_events()
        publications = [
            event for event in events if event.event_type == TOOL_DELEGATION_PUBLISHED_EVENT
        ]
        self.assertEqual(len(publications), 1)
        approvals = [
            event.payload["record"]
            for event in events
            if event.event_type == "kernel.agent_tool.operation_approval.transitioned"
        ]
        self.assertEqual([record["state"] for record in approvals], ["approved", "consumed"])
        self.assertTrue(
            all(
                record["schema_id"] == TOOL_DELEGATED_OPERATION_APPROVAL_SCHEMA_ID
                for record in approvals
            )
        )
        reservations = [
            event.payload
            for event in events
            if event.event_type == "kernel.agent_tool.invocation.reserved"
        ]
        self.assertEqual(len(reservations), 1)
        self.assertEqual(
            reservations[0]["allowance_digest"], publications[0].payload["allowance_digest"]
        )

    def test_unlisted_request_has_no_tool_move_or_operation_prompt(self):
        self.responses[0]["proposal"]["arguments_json"] = (
            '{"document_id":"outside-the-approved-set"}'
        )
        result = self.execute()
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(result.response["move_count"], 2)
        self.assertEqual(self.displays, [])
        events = self.f.owner.harness.events.list_events()
        self.assertFalse(
            any(event.event_type == "kernel.agent_tool.invocation.reserved" for event in events)
        )


class SelectedDelegationContract(SelectedWorkerFixture):
    consume = SelectedLaunchContract.consume

    def setup_delegation(self, setup):
        original = declarations.declaration

        def delegated():
            value = deepcopy(original())
            value["policy"]["operation_approval_class"] = "run_delegated"
            return value

        with (
            patch.object(declarations, "declaration", delegated),
            patch.object(options, "declaration", delegated),
        ):
            setup_context_worker(self, setup, expand_tool_result=False)
        (self.binding,) = self.preset.document.function_tool_bindings.bindings

    def prepare_context(self):
        prepare = test_context.context.prepare_function_tool_cli_turn

        def requests(**values):
            return prepare(
                **values,
                read_requests=[
                    {
                        "binding_id": self.binding.payload["binding_id"],
                        "maximum_call_count": 1,
                        "arguments": [{"document_id": "approved-document"}],
                    }
                ],
            )

        with patch.object(test_context.context, "prepare_function_tool_cli_turn", requests):
            return super().prepare_context()

    def run_requests(self, documents):
        custody = self.consume()
        original = FunctionToolWorkerHostSession.invoke_bound_tool_model_inference
        self.model_responses = []

        def model(host, **values):
            index = len(self.model_responses)
            response = (
                {
                    "schema_version": 1,
                    "response_kind": "tool_proposal",
                    "proposal": {
                        "tool_alias": self.binding.definition.payload["tool_alias"],
                        "arguments_json": json.dumps({"document_id": documents[index]}),
                    },
                }
                if index < len(documents)
                else FINAL
            )
            self.model_responses.append(response)
            self.source.control.write_text(json.dumps(response))
            return original(host, **values)

        @contextmanager
        def unexpected_prompt():
            self.fail("An initially delegated request opened a new operation prompt")
            yield

        with (
            patch.object(FunctionToolWorkerHostSession, "invoke_bound_tool_model_inference", model),
            patch(
                "branespace.app.services.agents.runs.function_tools.execution.cli_presenter."
                "open_local_computer_execution_controlling_terminal",
                side_effect=unexpected_prompt,
            ),
        ):
            return execute_function_tool_cli_turn(custody)

    def native_events(self, kind):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return session.events.list_events_by_type(event_types=(kind,))

    def test_actual_worker_consumes_one_exact_allowance_and_rejects_the_next_call(self):
        turn = self.run_requests(["approved-document", "approved-document"])
        self.assertEqual(turn.state.value, "completed", turn.reason_code)
        self.assertEqual(len(self.model_responses), 3)
        (publication,) = self.native_events(TOOL_DELEGATION_PUBLISHED_EVENT)
        (reservation,) = self.native_events("kernel.agent_tool.invocation.reserved")
        self.assertEqual(
            reservation.payload["allowance_digest"], publication.payload["allowance_digest"]
        )
        self.assertEqual(publication.payload["run_id"], turn.run_id)
        self.assertEqual(len(self.native_events("kernel.agent_tool.invocation.settled")), 1)
        approvals = self.native_events("kernel.agent_tool.operation_approval.transitioned")
        self.assertEqual(
            [event.payload["to_state"] for event in approvals], ["approved", "consumed"]
        )

    def test_unlisted_request_does_not_reserve_a_tool_operation(self):
        turn = self.run_requests(["outside-the-approved-set"])
        self.assertEqual(turn.state.value, "completed", turn.reason_code)
        self.assertEqual(len(self.native_events(TOOL_DELEGATION_PUBLISHED_EVENT)), 1)
        self.assertEqual(self.native_events("kernel.agent_tool.invocation.reserved"), ())

    def test_fresh_native_history_rejects_other_run_deadline_and_changed_parent(self):
        turn = self.run_requests(["outside-the-approved-set"])
        self.assertEqual(turn.state.value, "completed", turn.reason_code)
        (event,) = self.native_events(TOOL_DELEGATION_PUBLISHED_EVENT)
        publication = ToolDelegationPublication(event.payload)
        with self.reopen().session() as session:
            store = session.tool_approvals.delegations
            self.assertEqual(store.get(publication.payload["allowance_id"]), publication)
            commitment = publication.allowance.payload["request_commitments"][0]
            with self.assertRaises(ValueError):
                store.request_ordinal(
                    publication, commitment, now=publication.allowance.payload["deadline"]
                )
            changed = ToolDelegationPublication(publication.payload | {"run_id": str(uuid4())})
            with self.assertRaises(ToolDelegationPersistenceError):
                store.request_ordinal(
                    changed, commitment, now=publication.allowance.payload["issued_at"]
                )
            with session.transaction() as scope:
                self.assertEqual(store.publish(scope=scope, publication=publication), publication)
                with self.assertRaisesRegex(
                    ToolDelegationPersistenceError, "tool_allowance_identity_reused"
                ):
                    store.publish(scope=scope, publication=changed)
        self.assertEqual(self.native_events(TOOL_DELEGATION_PUBLISHED_EVENT), (event,))

    def test_historical_read_reconstructs_full_allowance_usage(self):
        self.run_requests(["approved-document"])
        (fact,) = self.native_events("kernel.agent_tool.invocation.reserved")
        reservation = ToolInvocationReservation.from_reserved_fact(fact.payload)
        approval = ToolOperationApproval(
            reservation.approval.payload
            | {"approval_id": str(uuid4()), "proposal_id": str(uuid4()), "call_ordinal": 2}
        )
        extra = ToolInvocationReservation(
            reservation.payload
            | {name: str(uuid4()) for name in ("invocation_id", "move_id", "nonce")}
            | {"approved_record": approval.payload}
        )
        with self.reopen().session() as session:
            with session.read_snapshot():
                session.tool_approvals.delegations.require_operation(reservation.approval)
                foreign = ToolOperationApproval(
                    reservation.approval.payload | {"run_id": str(uuid4())}
                )
                with self.assertRaises(ValueError):
                    session.tool_approvals.delegations.require_operation(foreign)
            with session.transaction():
                session.events.append(
                    event_type="kernel.agent_tool.invocation.reserved",
                    source="kernel.agent_tools",
                    actor_id=extra.approval.actor_id,
                    payload=extra.reserved_fact(),
                )
        with (
            self.reopen().session(readonly=True) as session,
            session.read_snapshot(),
            self.assertRaisesRegex(ToolDelegationPersistenceError, "tool_allowance_count_exceeded"),
        ):
            session.tool_approvals.delegations.require_operation(reservation.approval)

    def test_publication_failure_rolls_back_before_any_model_or_tool_effect(self):
        with self.reopen().session() as session:
            store_type = type(session.tool_approvals.delegations)
        publish = store_type.publish
        attempts = []

        def fail(store, **values):
            result = publish(store, **values)
            attempts.append(result.payload["allowance_id"])
            raise RuntimeError("Synthetic failure after allowance publication")

        with patch.object(store_type, "publish", fail):
            turn = self.run_requests(["approved-document"])
        self.assertEqual(turn.state.value, "outcome_unknown")
        self.assertEqual(len(attempts), 1)
        self.assertEqual(self.native_events(TOOL_DELEGATION_PUBLISHED_EVENT), ())
        self.assertEqual(self.native_events("kernel.agent_tool.invocation.reserved"), ())
        self.assertEqual(self.source.requests(), [])

    def test_lost_publication_acknowledgement_never_starts_the_worker(self):
        publish = coordinator.publish_function_tool_delegations
        committed = []

        def lose(custody, **values):
            storage = values["storage"]
            write = type(storage).write

            @contextmanager
            def lost_write(actual, role):
                with write(actual, role) as phase:
                    yield phase
                if actual is storage and role == "run.delegations.publish":
                    committed.append("allowance committed")
                    raise TransactionCommitOutcomeUnknownError("Synthetic acknowledgement loss")

            with patch.object(type(storage), "write", lost_write):
                return publish(custody, **values)

        with patch.object(coordinator, "publish_function_tool_delegations", lose):
            turn = self.run_requests(["approved-document"])
        self.assertEqual(turn.state.value, "outcome_unknown")
        self.assertEqual(committed, ["allowance committed"])
        self.assertEqual(len(self.native_events(TOOL_DELEGATION_PUBLISHED_EVENT)), 1)
        self.assertEqual(self.native_events("kernel.agent_tool.invocation.reserved"), ())
        self.assertEqual(self.source.requests(), [])

    def test_publication_rejects_foreign_history_and_session_participants(self):
        publish = coordinator.publish_function_tool_delegations
        attempted = []

        def changed(custody, **values):
            claim = values["claim"]
            wrong = replace(
                claim._history, identity=replace(claim._history.identity, store_id=str(uuid4()))
            )
            values["claim"] = SimpleNamespace(
                binding=claim.binding, job=claim.job, run=claim.run, _history=wrong
            )
            attempted.append("foreign history")
            return publish(custody, **values)

        with patch.object(coordinator, "publish_function_tool_delegations", changed):
            turn = self.run_requests(["approved-document"])
        self.assertEqual(turn.state.value, "outcome_unknown")
        self.assertEqual(attempted, ["foreign history"])
        self.assertEqual(self.native_events(TOOL_DELEGATION_PUBLISHED_EVENT), ())
        self.assertEqual(self.source.requests(), [])
        with self.reopen().session() as first, self.reopen().session(readonly=True) as second:
            with first.transaction() as scope, self.assertRaises(TransactionScopeError):
                second.tool_approvals.delegations.publish(scope=scope, publication=None)
            with patch.object(
                first.tool_approvals, "_delegations", second.tool_approvals.delegations
            ):
                with self.assertRaises(TransactionScopeError), first.transaction():
                    self.fail("A foreign allowance store entered the transaction")
                with self.assertRaises(TransactionScopeError), first.read_snapshot():
                    self.fail("A foreign allowance store entered the read snapshot")


class SQLiteSelectedDelegationTests(SelectedDelegationContract, unittest.TestCase):
    reopen = test_profile.SQLiteProfileTests.reopen

    def setUp(self):
        self.setup_delegation(test_profile.SQLiteProfileTests.setUp)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSelectedDelegationTests(SelectedDelegationContract, unittest.TestCase):
    reopen = test_profile.PostgreSQLProfileTests.reopen

    def setUp(self):
        self.setup_delegation(test_profile.PostgreSQLProfileTests.setUp)


class _NativeDelegationFixture(SelectedDelegationContract, _NativeFactsFixture):
    def setUp(self):
        self.setup_delegation(_NativeFactsFixture.setup_selected_fixture)


class MySQLSelectedDelegationTests(_NativeDelegationFixture, MySQLRestoreFixture):
    fixture_type = MySQLRestoreFixture


class OracleSelectedDelegationTests(_NativeDelegationFixture, OracleRestoreFixture):
    fixture_type = OracleRestoreFixture


class SQLServerSelectedDelegationTests(_NativeDelegationFixture, SQLServerRestoreFixture):
    fixture_type = SQLServerRestoreFixture
