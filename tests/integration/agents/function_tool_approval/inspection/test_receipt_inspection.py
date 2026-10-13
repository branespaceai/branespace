"""Fresh-process, metadata-only receipts over actual function-tool worker facts."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.runtime.agent_worker.session import AgentRunSequentialWorkerUnavailableError
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.function_tools.inspection.receipts import (
    FunctionToolReceiptsUnavailable,
    read_function_tool_receipts,
)
from branespace.app.services.governance.connections.network.policy import (
    RemoteNetworkPolicyUnavailable,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.serialization.json_codec import encode_canonical_json
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.extensions.runtime import JOB_CREATED_EVENT_TYPE, MoveState, RunState
from tests.integration.agents.function_tool_approval.worker import test_terminalization as fixture
from tests.integration.agents.function_tool_approval.worker.test_remote_worker import FINAL
from tests.support.extensions.mcp_gateway import reply
from tests.support.substrate.home import sqlite_storage_provider


class FunctionToolReceiptInspectionTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.FunctionToolTerminalizationTests()
        self.addCleanup(self.f.doCleanups)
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
                home = Path(directory)
                path = database_path(home)
                path.parent.mkdir(parents=True, exist_ok=True)
                target = sqlite3.connect(path)
                target.row_factory = sqlite3.Row
                try:
                    h.connection.backup(target)
                    events = SQLiteEventStore(target)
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
                        events.append(
                            event_type=event.event_type,
                            actor_id=event.actor_id,
                            source="synthetic.foreign" if kind == "foreign_root" else event.source,
                            payload=dict(event.payload)
                            | (
                                {"invocation_id": str(uuid4())}
                                if kind == "orphan_settlement"
                                else {}
                            ),
                        )
                    target.commit()
                finally:
                    target.close()
                with self.assertRaisesRegex(
                    FunctionToolReceiptsUnavailable, "^function_tool_receipts_unavailable$"
                ):
                    read_function_tool_receipts(
                        home=home,
                        job_id=h.job.id,
                        storage_provider=replace(
                            select_core_storage(h.home).conversation_storage(), path=path
                        ),
                    )
        self.assertEqual(self.read().known_attempt_count, 1)

    def test_known_no_effect_failure_is_a_durable_unsuccessful_receipt(self):
        with patch.object(
            self.f.f.executor._network,
            "require_current",
            side_effect=RemoteNetworkPolicyUnavailable,
        ):
            result, _, seen = self.f.h.execute()
        self.assertEqual(seen, [])
        self.complete(result)
        page = self.read()
        self.assertEqual((page.known_attempt_count, page.known_unsuccessful_count), (1, 1))
        (item,) = page.items
        self.assertEqual((item["settlement"], item["effect_certainty"]), ("failed", "no_effect"))
        self.assertEqual(item["next_action"], "review_tool_settings")
        self.assertIsNotNone(item["settled_at"])
        self.assertIsNone(item["rejected_at"])

    def test_call_and_budget_rejection_have_stable_metadata_only_pagination(self):
        f = self.f.f
        f.responses = [f.proposal(), f.proposal(), FINAL]
        result, _, seen = self.f.h.execute()
        self.assertEqual(len(seen), 1)
        self.complete(result)
        first = self.read(page_limit=1)
        self.assertEqual((first.known_attempt_count, first.known_unsuccessful_count), (2, 1))
        self.assertEqual(first.next_after_sequence, first.items[0]["sequence"])
        second = self.read(after_sequence=first.next_after_sequence, page_limit=1)
        self.assertIsNone(second.next_after_sequence)
        self.assertEqual((second.known_attempt_count, second.known_unsuccessful_count), (2, 1))
        (rejected,) = second.items
        self.assertIsNone(rejected["move_id"])
        self.assertEqual((rejected["settlement"], rejected["stage"]), ("failed", "proposal"))
        self.assertIsNone(rejected["settled_at"])
        self.assertIsNotNone(rejected["rejected_at"])
        self.assertGreater(rejected["sequence"], first.items[0]["sequence"])
        self.assertEqual(self.read(after_sequence=rejected["sequence"]).items, ())

    def test_denied_and_disabled_proposals_remain_readable_when_live_packages_change(self):
        f = self.f.f
        f.responses = [f.proposal(), f.proposal(), FINAL]
        result, receipt, seen = self.f.h.execute(decision="deny")
        self.assertEqual((receipt.state, seen), ("denied", []))
        self.complete(result)
        with patch(
            "branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata."
            "agent_run_sequential_contract_digest",
            return_value="sha256:" + "f" * 64,
        ):
            page = self.read()
        self.assertEqual((page.known_attempt_count, page.known_unsuccessful_count), (2, 2))
        self.assertTrue(all(item["move_id"] is None for item in page.items))
        self.assertTrue(all(item["settled_at"] is None for item in page.items))
        self.assertEqual(len({item["attempt_id"] for item in page.items}), 2)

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
    def test_invalid_identity_and_bounds_fail_before_database_access(self):
        provider = Mock()
        with patch.object(provider, "session", side_effect=AssertionError("must not open store")):
            for invalid in ("", "not-a-uuid", 1, None):
                with self.subTest(job_id=invalid), self.assertRaises(ValueError):
                    read_function_tool_receipts(
                        storage_provider=provider, home=Path("/unused"), job_id=invalid
                    )
            for values in (
                {"after_sequence": True},
                {"after_sequence": -1},
                {"after_sequence": 2**63},
                {"page_limit": False},
                {"page_limit": 0},
                {"page_limit": 257},
            ):
                with self.subTest(values=values), self.assertRaises(ValueError):
                    read_function_tool_receipts(
                        storage_provider=provider,
                        home=Path("/unused"),
                        job_id=str(uuid4()),
                        **values,
                    )
