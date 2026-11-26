"""Initial consent may use only the canonical current turn's submitted goal."""

from __future__ import annotations

import json
import sys
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from branespace.app.runtime.agent_worker import session as worker_session
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
)
from branespace.app.services.agents.conversations.messages.content import MessageContentReader
from branespace.app.services.agents.runs.function_tools.execution.coordinator import (
    execute_function_tool_cli_launch,
)
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agents.runs.function_tools.preparation.authority import (
    capture_function_tool_initial_authority,
)
from branespace.app.services.agents.runs.function_tools.preparation.initial import (
    FunctionToolInitialConsentUnavailable,
    prepare_function_tool_initial_consent,
)
from branespace.app.services.agents.runs.function_tools.preparation.owner import (
    prepare_function_tool_cli_initial_run,
)
from branespace.data_layer.sqlite.agents.delegations.function_tool_turns import (
    SQLiteFunctionToolTurnStore,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.substrate.identity.store import SQLiteLocalIdentityStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from tests.integration.agents.function_tool_preparation.initial_consent import (
    test_initial_authority as fixture,
)
from tests.support.substrate.home import initialized_home, sqlite_storage_provider


class FunctionToolTurnInputTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.FunctionToolInitialAuthorityTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.f.owner.authorize(self.f.owner.grants.inspect())
        self.home = self.f.prepared.profile.home

    @contextmanager
    def damaged_input(self, replacement):
        """Corrupt the actual selected content/reference, then restore this fixture."""
        digest = self.f.turn.submitted_content_object_id
        message = self.f.turn.submitted_message_id
        with closing(connect_existing_database(database_path(self.home))) as connection:
            reference = connection.execute(
                "SELECT schema_id FROM structured_content_references WHERE brane_id=? AND object_id=?",
                (message, digest),
            ).fetchone()
            original = connection.execute(
                "SELECT size_bytes,payload_text FROM structured_content_objects WHERE object_id=?",
                (digest,),
            ).fetchone()
            self.assertIsNotNone(reference)
            self.assertIsNotNone(original)
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM structured_content_references WHERE object_id=?",
                    (digest,),
                ).fetchone()[0],
                1,
            )
            changed = connection.execute(
                "DELETE FROM structured_content_references WHERE brane_id=? AND object_id=?",
                (message, digest),
            )
            self.assertEqual(changed.rowcount, 1)
            if replacement is not None:
                connection.execute(
                    "INSERT INTO structured_content_objects (object_id,size_bytes,payload_text) VALUES (?,?,?)",
                    (digest, len(replacement), replacement.decode("utf-8")),
                )
                connection.execute(
                    "INSERT INTO structured_content_references (brane_id,object_id,schema_id) VALUES (?,?,?)",
                    (message, digest, reference[0]),
                )
            connection.commit()
        try:
            with closing(connect_existing_database(database_path(self.home))) as connection:
                if replacement is None:
                    self.assertIsNone(
                        connection.execute(
                            "SELECT 1 FROM structured_content_references WHERE brane_id=? AND object_id=?",
                            (message, digest),
                        ).fetchone()
                    )
                else:
                    self.assertEqual(
                        connection.execute(
                            "SELECT payload_text FROM structured_content_objects WHERE object_id=?",
                            (digest,),
                        ).fetchone()[0],
                        replacement.decode("utf-8"),
                    )
            yield
        finally:
            with closing(connect_existing_database(database_path(self.home))) as connection:
                if replacement is not None:
                    connection.execute(
                        "DELETE FROM structured_content_references WHERE brane_id=? AND object_id=?",
                        (message, digest),
                    )
                connection.execute(
                    "INSERT INTO structured_content_objects (object_id,size_bytes,payload_text) VALUES (?,?,?)",
                    (digest, *original),
                )
                connection.execute(
                    "INSERT INTO structured_content_references (brane_id,object_id,schema_id) VALUES (?,?,?)",
                    (message, digest, reference[0]),
                )
                connection.commit()

    def test_foreign_goal_cannot_borrow_an_exact_canonical_turn_claim(self):
        before = self.f.owner.harness.events.list_events()
        original = self.f.prepared.prepare_result.plan.payload
        request = json.loads(canonical_json_bytes(original["request"]))
        request["goal"][0]["text"] += "\nThis goal was never submitted."
        prepared = prepare_function_tool_initial_consent(
            profile=self.f.prepared.profile,
            computer=self.f.prepared.computer,
            request=request,
            computer_cwd=original["computer_cwd"],
            computer_predicates=original["computer_predicates"],
        )
        with self.assertRaises(FunctionToolInitialConsentUnavailable):
            capture_function_tool_initial_authority(prepared)
        self.assertEqual(self.f.owner.harness.events.list_events(), before)
        self.assertEqual(self.f.owner.harness.requests(), [])

    def test_missing_or_corrupt_input_cannot_supply_initial_authority(self):
        before = self.f.owner.harness.events.list_events()
        for replacement in (None, b'{"fixture":"corrupt-input"}'):
            with (
                self.subTest(replacement=replacement),
                self.damaged_input(replacement),
                patch.object(
                    MessageContentReader,
                    "get_bounded",
                    autospec=True,
                    side_effect=MessageContentReader.get_bounded,
                ) as read,
            ):
                with self.assertRaises(FunctionToolInitialConsentUnavailable):
                    capture_function_tool_initial_authority(self.f.prepared)
                read.assert_called_once()
                self.assertEqual(self.f.owner.harness.events.list_events(), before)
        self.assertEqual(self.f.owner.harness.requests(), [])

    def test_lost_input_after_capture_invalidates_consumption_without_a_run(self):
        approved = self.f.approve()
        authority = capture_function_tool_initial_authority(self.f.prepared)
        before = self.f.owner.harness.events.list_events()
        with (
            self.damaged_input(None),
            patch.object(
                MessageContentReader,
                "get_bounded",
                autospec=True,
                side_effect=MessageContentReader.get_bounded,
            ) as read,
        ):
            result = self.f.consume(approved, authority)
        read.assert_called_once()
        self.assertEqual(result.state, "invalidated")
        self.assertIsNone(result.custody)
        self.assertIs(
            result.invalidated_challenge.state, SequentialRunSupervisedChallengeState.INVALIDATED
        )
        self.assertEqual(self.f.owner.harness.events.list_events(), before)
        self.assertEqual(self.f.owner.harness.requests(), [])

    def test_lost_input_after_consumption_refuses_disclosure_and_retains_bound_run(self):
        owner = prepare_function_tool_cli_initial_run(self.f.prepared)
        self.addCleanup(owner.close)
        with patch(
            "branespace.app.services.agents.runs.function_tools.preparation.owner.LocalSequentialRunInitialChallengePresenter.present",
            return_value=True,
        ):
            initialized = owner.present_and_consume()
        self.assertEqual(initialized.state.value, "initialized")
        self.addCleanup(initialized.custody.close)
        before = self.f.owner.harness.events.list_events()
        with (
            self.damaged_input(None),
            patch.object(
                MessageContentReader,
                "get_bounded",
                autospec=True,
                side_effect=MessageContentReader.get_bounded,
            ) as read,
            patch.object(
                worker_session, "_send_semantic_start", wraps=worker_session._send_semantic_start
            ) as semantic,
        ):
            result = execute_function_tool_cli_launch(initialized.custody)
        read.assert_called_once()
        semantic.assert_not_called()
        self.assertEqual(result.state, "outcome_unknown")
        self.assertIsNone(result.terminalization)
        inspection = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            job_id=initialized.challenge.payload["job_id"],
        )
        self.assertEqual(inspection["classification"], "running")
        self.assertEqual(inspection["record"]["turn_id"], self.f.turn.turn_id)
        self.assertEqual(inspection["record"]["move_count"], 0)
        self.assertEqual(self.f.owner.harness.events.list_events(), before)
        self.assertEqual(self.f.owner.harness.requests(), [])

    def test_contradictory_content_relation_cannot_supply_initial_authority(self):
        with closing(connect_existing_database(database_path(self.home))) as connection:
            relation = SQLiteRelationStore(connection).list_relations_for_target_by_types(
                target_type="brane",
                target_id=self.f.turn.submitted_message_id,
                relation_types=(CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,),
                limit=2,
            )[0]
            connection.execute("UPDATE relations SET weight = 0.5 WHERE id = ?", (relation.id,))
            connection.commit()
        before = self.f.owner.harness.events.list_events()
        with self.assertRaises(FunctionToolInitialConsentUnavailable):
            capture_function_tool_initial_authority(self.f.prepared)
        self.assertEqual(self.f.owner.harness.events.list_events(), before)
        self.assertEqual(self.f.owner.harness.requests(), [])

    def test_self_restoring_foreign_identity_reader_keeps_ordinary_refusal(self):
        before = self.f.owner.harness.events.list_events()
        entered, completed, composed = [], [], []
        original_read = SQLiteLocalIdentityStore.read
        previous_profile = sys.getprofile()
        with TemporaryDirectory() as root:
            provider = sqlite_storage_provider(initialized_home(Path(root)))
            with provider.session(readonly=True) as foreign, foreign.read_snapshot():
                foreign_reader = foreign.local_identity.read
                expected = foreign_reader()

                def lookup(owner, name):
                    if name == "read":
                        frame = sys._getframe(1)
                        while frame is not None:
                            if frame.f_code.co_name == "_turn_for_consent":
                                SQLiteLocalIdentityStore.__getattribute__ = object.__getattribute__
                                entered.append(owner)
                                return foreign_reader
                            frame = frame.f_back
                    return object.__getattribute__(owner, name)

                def observe(frame, event, result):
                    if (
                        event == "return"
                        and frame.f_code is original_read.__code__
                        and frame.f_locals.get("self") is foreign.local_identity
                    ):
                        completed.append(result)
                    if (
                        event == "call"
                        and frame.f_code.co_filename.endswith("/turns/consent_reads.py")
                        and frame.f_code.co_name == "_acquire"
                    ):
                        composed.append(True)

                with patch.object(SQLiteLocalIdentityStore, "__getattribute__", lookup):
                    try:
                        sys.setprofile(observe)
                        with self.assertRaises(FunctionToolInitialConsentUnavailable):
                            capture_function_tool_initial_authority(self.f.prepared)
                    finally:
                        sys.setprofile(previous_profile)
                self.assertEqual(len(entered), 1)
                self.assertIsNot(entered[0], foreign.local_identity)
                self.assertEqual(completed, [expected])
                self.assertEqual(composed, [])
        self.assertEqual(self.f.owner.harness.events.list_events(), before)
        self.assertEqual(self.f.owner.harness.requests(), [])

    def test_selected_facts_keep_actual_content_before_context(self):
        order = []
        previous = sys.getprofile()

        def observe(frame, event, result):
            if event != "call":
                return
            path, name = frame.f_code.co_filename, frame.f_code.co_name
            if path.endswith("/turns/consent_reads.py") and name == "_acquire":
                order.append("facts")
            if path.endswith("/messages/content.py") and name == "get_bounded":
                order.append("content")
            if (
                path.endswith("/context/function_tool_context.py")
                and name == "require_function_tool_turn_context"
            ):
                order.append("context")

        try:
            sys.setprofile(observe)
            result = capture_function_tool_initial_authority(self.f.prepared)
        finally:
            sys.setprofile(previous)
        self.assertIsNotNone(result)
        self.assertEqual(order, ["facts", "content", "context"])
        self.assertEqual(self.f.owner.harness.requests(), [])

    def test_optional_fact_reader_falls_back_only_before_acquisition(self):
        original = SQLiteFunctionToolTurnStore.by_id.__code__
        previous = sys.getprofile()
        ordinary, composed = [], []

        def observe(frame, event, result):
            if event == "call" and frame.f_code is original:
                ordinary.append(True)
            if (
                event == "call"
                and frame.f_code.co_name == "_acquire"
                and frame.f_code.co_filename.endswith("/turns/consent_reads.py")
            ):
                composed.append(True)

        try:
            sys.setprofile(observe)
            with patch.object(
                SQLiteFunctionToolTurnStore,
                "consent_facts",
                lambda self, turn_id, *, caller_session: NotImplemented,
            ):
                self.assertIsNotNone(capture_function_tool_initial_authority(self.f.prepared))
            self.assertEqual(ordinary, [True])
            self.assertEqual(composed, [])
            ordinary.clear()
            with (
                patch.object(
                    SQLiteFunctionToolTurnStore,
                    "consent_facts",
                    lambda self, turn_id, *, caller_session: object(),
                ),
                self.assertRaises(FunctionToolInitialConsentUnavailable),
            ):
                capture_function_tool_initial_authority(self.f.prepared)
            self.assertEqual(ordinary, [])
            self.assertEqual(composed, [])
        finally:
            sys.setprofile(previous)
        self.assertEqual(self.f.owner.harness.requests(), [])

    def test_foreign_admitted_store_retains_caller_private_guard_and_receiver(self):
        before = self.f.owner.harness.events.list_events()
        with (
            closing(select_core_storage(self.home)) as selected,
            closing(
                RunStorage(
                    selected.conversation_storage(), self.f.prepared.computer._storage_history
                )
            ) as owner,
            owner.read("fixture.foreign_turn_consent") as phase,
        ):
            foreign = phase.session
            store = foreign.function_tool_turns
            self.assertTrue(store._consent_reader[1].eligible(foreign, store))
            self.assertEqual(store.by_id(self.f.turn.turn_id).turn, self.f.turn)
            cls, original_read = type(foreign), type(store).by_id.__code__
            callers, guarded, returned, composed = [], [], [], []

            def private_guard(**values):
                self.assertEqual(values["conversation_id"], self.f.turn.conversation_id)
                self.assertEqual(values["after_sequence"], self.f.turn.accepted_event_sequence - 1)
                self.assertEqual(values["limit"], 1)
                self.assertEqual(values["allowed_profiles"], (self.f.turn.execution_profile,))
                guarded.append(True)
                raise RuntimeError("fixture selected caller private inventory refusal")

            def lookup(caller, name):
                if name == "function_tool_turns" and caller is not foreign:
                    frame = sys._getframe(1)
                    while frame is not None:
                        if frame.f_code.co_name == "_turn_for_consent":
                            cls.__getattribute__ = object.__getattribute__
                            self.assertEqual(caller._expected_history, foreign._expected_history)
                            self.assertIsNot(caller._connection, foreign._connection)
                            callers.append(caller)
                            caller.personal_turns.list_for_conversation = private_guard
                            return store
                        frame = frame.f_back
                return object.__getattribute__(caller, name)

            def observe(frame, event, result):
                if (
                    event == "return"
                    and frame.f_code is original_read
                    and frame.f_locals.get("self") is store
                ):
                    returned.append(result is not None and result.turn == self.f.turn)
                if (
                    event == "call"
                    and frame.f_code.co_name == "_acquire"
                    and frame.f_code.co_filename.endswith("/turns/consent_reads.py")
                ):
                    composed.append(True)

            previous = sys.getprofile()
            try:
                with patch.object(cls, "__getattribute__", lookup):
                    sys.setprofile(observe)
                    with self.assertRaises(FunctionToolInitialConsentUnavailable):
                        capture_function_tool_initial_authority(self.f.prepared)
            finally:
                sys.setprofile(previous)
                for caller in callers:
                    vars(caller.personal_turns).pop("list_for_conversation", None)
            self.assertEqual(len(callers), 1)
            self.assertEqual(returned, [True])
            self.assertEqual(guarded, [True])
            self.assertEqual(composed, [])
        self.assertEqual(self.f.owner.harness.events.list_events(), before)
        self.assertEqual(self.f.owner.harness.requests(), [])
