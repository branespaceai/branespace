"""Bounded acquisition fact reads and inspection admission before semantic validation."""

from __future__ import annotations

import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from branespace.app.services.agents.runs.sequential.inspection.inspection import (
    SequentialInspectionStructuralInvalid,
)
from branespace.app.services.agents.runs.sequential.inspection.sqlite import (
    SEQUENTIAL_SQLITE_INSPECTION_VOCABULARY,
    _move_evidence,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.agents.delegations.function_tool_inspection import (
    FunctionToolRunStructureError,
    _require_acquisition_fact_inventory,
)
from branespace.data_layer.sqlite.agents.delegations.inspection import (
    SQLiteSequentialInspectionReader,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.tools.agent.authority.scopes import (
    FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.tools.agent.execution.artifact_acquisition_facts import (
    ACQUISITION_INTENT_EVENT_TYPE,
    ACQUISITION_RELATION_TYPE,
    ACQUISITION_TERMINAL_EVENT_TYPE,
    COMPUTER_ARTIFACT_ACQUISITION_MOVE_TYPE,
    acquisition_relation_participants,
)
from branespace.kernel.services.branes.service import BraneRegistryService


class ComputerArtifactAcquisitionRowsTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        home = ensure_home(Path(temporary.name) / ".branespace")
        initialize_database(home)
        self.connection = connect_database(database_path(home))
        self.addCleanup(self.connection.close)
        self.events = SQLiteEventStore(self.connection)
        self.invocation_id = str(uuid4())
        self.runtime = SQLiteRuntimeStore(self.connection)
        self.reader = SQLiteSequentialInspectionReader(
            database_path(home), vocabulary=SEQUENTIAL_SQLITE_INSPECTION_VOCABULARY
        )
        self.relations = BraneRegistryService(
            branes=SQLiteBraneStore(self.connection),
            relations=SQLiteRelationStore(self.connection),
            events=self.events,
            transactions=SQLiteUnitOfWork(self.connection),
        )

    def acquisition(self):
        job = self.runtime.create_job(job_type="fixture.acquisition", payload={})
        run = self.runtime.create_run(job_id=job.id)
        move = self.runtime.create_move(
            run_id=run.id,
            move_type=COMPUTER_ARTIFACT_ACQUISITION_MOVE_TYPE,
            payload={"execution_profile": OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE},
        )
        move = self.runtime.update_move_state(move_id=move.id, state=MoveState.COMPLETED)
        intent, terminal = (
            self.events.append(
                event_type=kind,
                actor_id="fixture.agent",
                source="kernel.agent.runtime",
                payload={"move_id": move.id, "invocation_id": self.invocation_id},
            )
            for kind in (ACQUISITION_INTENT_EVENT_TYPE, ACQUISITION_TERMINAL_EVENT_TYPE)
        )
        self.connection.commit()
        relation = self.relations.create_relation(
            relation_type=ACQUISITION_RELATION_TYPE,
            participants=acquisition_relation_participants(
                move_id=move.id, intent_event_id=intent.id, terminal_event_id=terminal.id
            ),
            actor_id="fixture.agent",
        )
        return move, intent, terminal, relation

    def rows(self, move):
        return self.reader._fact_rows(
            self.connection, move=move, invocation_id=str(uuid4()), cache={}
        )

    def test_reads_only_exact_move_acquisition_facts_and_relation(self):
        move, intent, terminal, relation = self.acquisition()
        self.acquisition()
        rows = self.rows(move)
        self.assertEqual(rows.events, (intent, terminal))
        self.assertEqual(rows.relations, (relation,))
        self.assertIsNone(rows.prior_recall_move)
        self.assertEqual(rows.prior_computer_move_count, 0)
        self.assertIsNone(rows.computer_operation)
        self.assertIsNone(rows.computer_reservation_identity)

    def test_wrong_profile_is_rejected_before_shared_fact_validation(self):
        move, *_ = self.acquisition()
        with self.assertRaises(SequentialInspectionStructuralInvalid):
            _move_evidence(
                self.rows(move),
                metadata={"execution_profile": FUNCTION_TOOLS_PROFILE},
                delegation=None,
            )

    def test_duplicate_intent_is_not_silently_truncated_by_fact_reader(self):
        move, intent, *_ = self.acquisition()
        duplicate = self.events.append(
            event_type=intent.event_type,
            actor_id=intent.actor_id,
            source=intent.source,
            payload=intent.payload,
        )
        rows = self.rows(move)
        self.assertIn(duplicate, rows.events)
        with self.assertRaises(SequentialInspectionStructuralInvalid):
            _move_evidence(
                rows,
                metadata={"execution_profile": OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE},
                delegation=None,
            )
        with self.assertRaises(SequentialInspectionStructuralInvalid):
            _move_evidence(
                replace(rows, events=()),
                metadata={"execution_profile": OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE},
                delegation=None,
            )

    def test_invocation_inventory_rejects_orphan_and_duplicate_facts(self):
        for kind in ("orphan", "duplicate"):
            with self.subTest(kind=kind):
                self.invocation_id = str(uuid4())
                move, intent, *_ = self.acquisition()
                _require_acquisition_fact_inventory(
                    self.connection, invocation_id=self.invocation_id, expected_event_count=2
                )
                self.events.append(
                    event_type=intent.event_type,
                    actor_id=intent.actor_id,
                    source=intent.source,
                    payload=dict(intent.payload)
                    | {"move_id": str(uuid4()) if kind == "orphan" else move.id},
                )
                with self.assertRaises(FunctionToolRunStructureError):
                    _require_acquisition_fact_inventory(
                        self.connection, invocation_id=self.invocation_id, expected_event_count=2
                    )
