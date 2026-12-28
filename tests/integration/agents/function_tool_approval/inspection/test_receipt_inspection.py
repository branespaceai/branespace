"""Fresh-process, metadata-only receipts over actual function-tool worker facts."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.agent_worker.session import AgentRunSequentialWorkerUnavailableError
from branespace.app.services.agents.runs.function_tools.inspection.receipts import (
    FunctionToolReceiptsUnavailable,
    read_function_tool_receipts,
)
from branespace.data_layer.sqlite.serialization.json_codec import encode_canonical_json
from branespace.kernel.domain.extensions.runtime import JOB_CREATED_EVENT_TYPE, MoveState, RunState
from tests.integration.agents.function_tool_approval.inspection.test_run_inspection import (
    copied_run_database,
)
from tests.integration.agents.function_tool_approval.worker import test_terminalization as fixture
from tests.support.extensions.mcp_gateway import reply
from tests.support.substrate.home import sqlite_storage_provider


class FunctionToolReceiptInspectionTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.FunctionToolTerminalizationTests()
        self.f.addCleanup = self.addCleanup
        self.f.setUp()

    def read(self, **values):
        h = self.f.f.h
        return read_function_tool_receipts(
            storage_provider=sqlite_storage_provider(h.home), home=h.home, job_id=h.job.id, **values
        )

    def complete(self, provider_result):
        values = self.f.terminal_values()
        result = self.f.terminalizer().terminalize_success(
            **values, provider_result=provider_result
        )
        self.assertEqual(result.state, "succeeded")

    def test_completed_mcp_receipt_is_rebuilt_after_host_custody_is_erased(self):
        provider_result, _, seen = self.f.h.execute()
        self.assertEqual(len(seen), 1)
        self.complete(provider_result)
        h = self.f.f.h
        completed = subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                """
import json, sys
from dataclasses import replace
from pathlib import Path
from tests.support.substrate.home import sqlite_storage_provider
from branespace.app.services.agents.runs.function_tools.inspection.receipts import read_function_tool_receipts
home = Path(sys.argv[1])
page = read_function_tool_receipts(
    storage_provider=sqlite_storage_provider(home), home=home, job_id=sys.argv[2])
print(json.dumps({'known_attempt_count': page.known_attempt_count,
                  'known_unsuccessful_count': page.known_unsuccessful_count,
                  'items': [dict(item) for item in page.items],
                  'next_after_sequence': page.next_after_sequence}))
""",
                str(h.home),
                h.job.id,
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        page = json.loads(completed.stdout)
        self.assertEqual((page["known_attempt_count"], page["known_unsuccessful_count"]), (1, 0))
        self.assertIsNone(page["next_after_sequence"])
        item = page["items"][0]
        self.assertEqual(item["display_name"], h.bindings.bindings[0].payload["public_name"])
        self.assertEqual((item["settlement"], item["effect_certainty"]), ("succeeded", "confirmed"))
        self.assertEqual(item["move_id"], h.store.list_moves_for_run(h.run.id)[1].id)
        self.assertNotIn("private worker result", completed.stdout)
        self.assertNotIn("arguments", item)
        self.assertNotIn("result", item)
        self.assertIsNone(
            read_function_tool_receipts(
                storage_provider=sqlite_storage_provider(h.home), home=h.home, job_id=str(uuid4())
            )
        )
        self.require_corrupt_copies_unavailable()

    def require_corrupt_copies_unavailable(self):
        h = self.f.f.h
        record = next(iter(self.f.f.journal._records.values()))
        # Every adversarial case uses a separate copy of the completed disposable
        # database. The original successful history remains intact.
        for kind in (
            "job_projection",
            "duplicate_root",
            "foreign_root",
            "source_model",
            "foreign_actor",
            "duplicate_settlement",
            "orphan_settlement",
        ):
            with self.subTest(kind=kind), TemporaryDirectory() as directory:
                with copied_run_database(h, directory) as (target, events, query):
                    self.assertEqual(read_function_tool_receipts(**query).known_attempt_count, 1)
                    if kind == "job_projection":
                        changed = dict(h.job.payload) | {
                            "authority_scope_digest": "sha256:" + "f" * 64
                        }
                        target.execute(
                            "UPDATE jobs SET payload_json = ? WHERE id = ?",
                            (encode_canonical_json(changed), h.job.id),
                        )
                    elif kind == "source_model":
                        # Offline corrupted-copy injection; ordinary writes are
                        # rejected by this trigger on the original database.
                        target.execute(
                            "DROP TRIGGER agent_run_sequential_move_prefix_before_state_update"
                        )
                        target.execute(
                            "UPDATE moves SET state = 'failed' WHERE id = ?",
                            (record.reservation.approval.payload["source_model_move_id"],),
                        )
                    elif kind == "foreign_actor":
                        target.execute("DROP TRIGGER events_no_update")
                        target.execute(
                            "UPDATE events SET actor_id = 'synthetic.foreign' WHERE id = ?",
                            (record.settlement_event_id,),
                        )
                    else:
                        event = (
                            next(
                                item
                                for item in events.list_events_by_type(
                                    event_types=(JOB_CREATED_EVENT_TYPE,)
                                )
                                if item.payload["job_id"] == h.job.id
                            )
                            if kind in {"duplicate_root", "foreign_root"}
                            else events.get_event(record.settlement_event_id)
                        )
                        # These disposable copies model corruption already on disk.
                        # Exercise the reader independently of the normal append guard.
                        with patch(
                            "branespace.data_layer.sqlite.substrate.events.store.project_resource_event"
                        ):
                            events.append(
                                event_type=event.event_type,
                                actor_id=event.actor_id,
                                source="synthetic.foreign"
                                if kind == "foreign_root"
                                else event.source,
                                payload=dict(event.payload)
                                | (
                                    {"invocation_id": str(uuid4())}
                                    if kind == "orphan_settlement"
                                    else {}
                                ),
                            )
                with self.assertRaisesRegex(
                    FunctionToolReceiptsUnavailable, "^function_tool_receipts_unavailable$"
                ):
                    read_function_tool_receipts(**query)
        self.assertEqual(self.read().known_attempt_count, 1)

    def test_uncertain_remote_effect_has_no_receipt_or_invented_limitation(self):
        with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
            self.f.h.execute(behavior=lambda body, _: reply(body, {"isError": True, "content": []}))
        values = self.f.terminal_values(clean=False)
        terminal = self.f.terminalizer().terminalize_failure(**values, reason_code="worker_failed")
        self.assertEqual(terminal.state, "outcome_unknown")
        page = self.read()
        self.assertEqual(
            (page.known_attempt_count, page.known_unsuccessful_count, page.items), (0, 0, ())
        )
        self.assertIsNone(page.next_after_sequence)
        h = self.f.f.h
        self.assertIs(h.store.get_run(h.run.id).state, RunState.RUNNING)
        self.assertIs(h.store.list_moves_for_run(h.run.id)[-1].state, MoveState.RUNNING)


class FunctionToolReceiptQueryTests(unittest.TestCase):
    pass
