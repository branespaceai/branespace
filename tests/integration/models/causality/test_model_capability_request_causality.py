from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path

from branespace.app.services.agents.conversations import (
    ConversationCommandError,
    record_model_capability_request_causality,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.substrate.relations.store import read_relations_for_target
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.conversations import selected as native_fixture
from tests.support.conversations.events import (
    append_capability_trace_event,
    append_model_invocation_event,
)
from tests.support.conversations.fixtures import (
    CONVERSATION_PLUGIN_SOURCE_ROOT,
    write_stale_core_conversations_manifest,
)
from tests.support.conversations.relations import record_causality
from tests.support.substrate.home import initialized_home


def _event_relations(home: Path, event_id: str):
    return read_relations_for_target(
        database_path(home), target_type="event", target_id=event_id, limit=10
    )


class ModelCapabilityRequestCausalityTests(unittest.TestCase):
    def test_concurrent_record_model_capability_request_is_idempotent_for_same_event_pair(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            model_event = append_model_invocation_event(app_home, terminal_state="completed")
            trace_event = append_capability_trace_event(app_home)
            barrier = threading.Barrier(2)
            results = []
            errors = []

            def record() -> None:
                try:
                    barrier.wait(timeout=10)
                    results.append(record_causality(app_home, model_event.id, trace_event.id))
                except Exception as exc:  # pragma: no cover - surfaced below
                    errors.append(exc)

            threads = tuple(threading.Thread(target=record) for _ in range(2))
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=10)

            relations = _event_relations(app_home, model_event.id)

        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)
        self.assertEqual(sorted(result.state for result in results), ["created", "found"])
        self.assertEqual({result.relation_id for result in results}, {relations[0].id})
        self.assertEqual(len(relations), 1)

    def test_stale_source_contract_creates_no_relation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            model_event = append_model_invocation_event(app_home, terminal_state="completed")
            trace_event = append_capability_trace_event(app_home)
            stale_source_root = write_stale_core_conversations_manifest(root)

            with self.assertRaisesRegex(
                ConversationCommandError,
                "core conversations source contract is unavailable",
            ):
                record_causality(
                    app_home, model_event.id, trace_event.id, source_root=stale_source_root
                )
            relations = _event_relations(app_home, model_event.id)

        self.assertEqual(relations, ())


class SelectedCausalityContract:
    def test_cli_records_exact_pair_and_inspects_both_directions_without_repeating(self):
        self.seed()
        first = self.command(*self.record_arguments())
        head = self.event_head()
        again = self.command(*self.record_arguments())
        self.assertEqual(first["state"], "created")
        self.assertEqual(again["state"], "found")
        self.assertEqual(first["relation_id"], again["relation_id"])
        for direction, anchor in (
            ("model-request", self.model.id),
            ("capability-request", self.trace.id),
        ):
            inspected = self.command("causality", direction, anchor)
            self.assertIsNone(inspected["database_error"])
            self.assertEqual(inspected["relation_count"], 1)
            self.assertEqual(inspected["relations"][0]["relation_id"], first["relation_id"])
        self.assertEqual(self.event_head(), head)

    def test_concurrent_native_recording_commits_one_exact_pair(self):
        self.seed()
        barrier = threading.Barrier(2)
        results, failures = [], []
        head = self.event_head()

        def record():
            try:
                barrier.wait(timeout=5)
                results.append(
                    record_model_capability_request_causality(
                        home=self.home,
                        storage_provider=self.provider,
                        plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
                        model_invocation_event_id=self.model.id,
                        capability_invocation_trace_event_id=self.trace.id,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    )
                )
            except Exception as error:
                failures.append(type(error).__name__)

        threads = [threading.Thread(target=record, daemon=True) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(8)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(failures, [])
        self.assertEqual(sorted(result.state for result in results), ["created", "found"])
        self.assertEqual(len({result.relation_id for result in results}), 1)
        self.assertEqual(self.event_head(), head + 1)

    def assert_native_write_failure(self, failure):
        from contextlib import contextmanager

        from branespace.kernel.domain.substrate.branes import BraneValidationError
        from branespace.kernel.ports.substrate.relations import RelationReadError
        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
            TransactionRollbackOutcomeUnknownError,
        )

        self.seed()
        head = self.event_head()

        def configure(session, index, readonly):
            if readonly:
                if failure == "readback":

                    def unavailable(relation_id):
                        raise RelationReadError("private failure diagnostic")

                    session.relations.get_relation = unavailable
                return
            original = session.transaction

            @contextmanager
            def transaction():
                try:
                    with original() as scope:
                        yield scope
                        if failure in {"rollback", "unknown_rollback"}:
                            raise BraneValidationError("private failure diagnostic")
                except BraneValidationError:
                    if failure == "unknown_rollback":
                        raise TransactionRollbackOutcomeUnknownError(
                            "private failure diagnostic"
                        ) from None
                    raise
                if failure == "lost_ack":
                    raise TransactionCommitOutcomeUnknownError("private failure diagnostic")

            session.transaction = transaction

        intercepted = native_fixture.SessionIntercept(self.provider, configure)
        code, output, error = self.with_provider(intercepted, *self.record_arguments())
        self.assertEqual(code, 1, output + error)
        self.assertEqual(output, "")
        self.assertNotIn("private failure diagnostic", error)
        if failure != "rollback":
            self.assertIn("unconfirmed", error)
        self.assertEqual(intercepted.sessions.count(False), 1)
        committed = failure in {"lost_ack", "readback"}
        self.assertEqual(self.event_head(), head + int(committed))
        inspected = self.command("causality", "capability-request", self.trace.id)
        self.assertEqual(inspected["relation_count"], int(committed))

    def test_confirmed_rollback_leaves_no_relation_or_event(self):
        self.assert_native_write_failure("rollback")

    def test_lost_commit_acknowledgement_keeps_one_relation_without_retry(self):
        self.assert_native_write_failure("lost_ack")

    def test_failed_readback_withholds_success_without_repeating_mutation(self):
        self.assert_native_write_failure("readback")


class SQLiteSelectedCausalityTests(
    SelectedCausalityContract, native_fixture.SQLiteProvenanceFixture
):
    pass


class PostgreSQLSelectedCausalityTests(
    SelectedCausalityContract, native_fixture.PostgreSQLProvenanceFixture
):
    pass


if __name__ == "__main__":
    unittest.main()
