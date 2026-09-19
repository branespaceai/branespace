from __future__ import annotations

import copy
import sqlite3
import tempfile
import unittest
from contextlib import closing, suppress
from pathlib import Path
from typing import Any
from unittest import mock

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from tests.system.memory.acceptance.memory_gate_a_database_proof import (
    invoke_memory_gate_a_provider,
)
from tests.system.memory.acceptance.memory_gate_a_database_validation import (
    MEMORY_GATE_A_DATABASE_UNAVAILABLE_REASON,
    MEMORY_GATE_A_FAULT_AFTER_COMMIT,
    MEMORY_GATE_A_FAULT_BEFORE_COMMIT,
    MEMORY_GATE_A_READ_MODE,
    MEMORY_GATE_A_WRITE_MODE,
    MemoryGateADatabaseUnavailable,
)
from tests.system.memory.acceptance.memory_gate_a_proof import (
    MEMORY_GATE_A_RECEIPT_EVENT_TYPE,
    MemoryGateAProofKnownFailure,
    MemoryGateAProofOutcomeUnknown,
    memory_gate_a_delivery_key,
)
from tests.system.memory.acceptance.memory_gate_a_semantic_host_proof import (
    canonical_memory_gate_a_json_bytes,
    invoke_memory_gate_a_semantic_artifact,
    memory_gate_a_json_digest,
)
from tests.system.memory.acceptance.memory_gate_a_test_environment import (
    _DELIVERY_SQL,
    _INVENTORY_SQL,
    _MemoryGateAEnvironment,
    _projection_request,
    _read_sqlite_scalar,
    _sha256_label,
)
from tests.system.memory.acceptance_fixtures.memory_gate_a_projection_provider_fixture import (
    FIXTURE_GENERATION,
    FIXTURE_STORE_ID,
    MemoryGateAProjectionProviderFixture,
)


class MemoryGateADeliveryReplayTests(unittest.TestCase):
    def test_happy_resume_writes_one_effect_and_second_resume_skips_provider(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            environment.phase_one()

            first = environment.resume()
            second = environment.resume(provider_handler=MemoryGateAProjectionProviderFixture())

            self.assertTrue(first.provider_invoked)
            self.assertEqual(first.receipt.acknowledgement_state, "committed")
            self.assertFalse(second.provider_invoked)
            self.assertEqual(second.receipt, first.receipt)
            self.assertEqual(environment.provider_counts(), (1, 1))
            self.assertEqual(len(environment.receipt_events()), 1)

    def test_provider_commit_then_acknowledgement_loss_replays_exact_key(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            environment.phase_one()

            def lose_acknowledgement(stage: str) -> None:
                if stage == "after_provider_return":
                    raise RuntimeError("lost provider acknowledgement")

            with self.assertRaises(MemoryGateAProofOutcomeUnknown):
                environment.resume(acknowledgement_fault=lose_acknowledgement)
            self.assertEqual(environment.provider_counts(), (1, 1))
            self.assertEqual(environment.receipt_events(), ())

            retried = environment.resume()

            self.assertTrue(retried.provider_invoked)
            self.assertEqual(retried.receipt.acknowledgement_state, "already_committed")
            self.assertEqual(environment.provider_counts(), (1, 1))
            self.assertEqual(len(environment.receipt_events()), 1)

    def test_gate_revocation_after_phase_two_between_provider_calls_and_before_receipt(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            environment.phase_one()

            def revoke_after_phase_two(artifact: Any, request: dict[str, Any]) -> Any:
                result = invoke_memory_gate_a_semantic_artifact(artifact, request)
                if request.get("phase") == "post_commit":
                    environment.gate_flags["suppressed"] = True
                return result

            with (
                mock.patch(
                    "tests.system.memory.acceptance.memory_gate_a_proof.invoke_memory_gate_a_semantic_artifact",
                    side_effect=revoke_after_phase_two,
                ),
                self.assertRaises(MemoryGateAProofKnownFailure),
            ):
                environment.resume()

            self.assertEqual(environment.provider_counts(), (0, 0))
            self.assertEqual(environment.receipt_events(), ())

        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            environment.phase_one()
            modes: list[str] = []

            def revoke_after_readiness(**kwargs: Any) -> Any:
                result = invoke_memory_gate_a_provider(**kwargs)
                modes.append(kwargs["mode"])
                if kwargs["mode"] == MEMORY_GATE_A_READ_MODE:
                    environment.gate_flags["suppressed"] = True
                return result

            with (
                mock.patch(
                    "tests.system.memory.acceptance.memory_gate_a_proof.invoke_memory_gate_a_provider",
                    side_effect=revoke_after_readiness,
                ),
                self.assertRaises(MemoryGateAProofKnownFailure),
            ):
                environment.resume()

            self.assertEqual(modes, [MEMORY_GATE_A_READ_MODE])
            self.assertEqual(environment.provider_counts(), (0, 0))
            self.assertEqual(environment.receipt_events(), ())

        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            environment.phase_one()

            def revoke_before_receipt(stage: str) -> None:
                if stage == "after_provider_return":
                    environment.gate_flags["suppressed"] = True

            with self.assertRaises(MemoryGateAProofKnownFailure):
                environment.resume(acknowledgement_fault=revoke_before_receipt)

            self.assertEqual(environment.provider_counts(), (1, 1))
            self.assertEqual(environment.receipt_events(), ())

    def test_suppression_after_receipt_blocks_qualification_without_replay(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            environment.phase_one()
            environment.resume()
            environment.gate_flags["suppressed"] = True

            with (
                mock.patch(
                    "tests.system.memory.acceptance.memory_gate_a_proof.invoke_memory_gate_a_semantic_artifact",
                    side_effect=AssertionError("Phase 2 ran despite suppression"),
                ),
                self.assertRaises(MemoryGateAProofKnownFailure),
            ):
                environment.resume()

            self.assertEqual(environment.provider_counts(), (1, 1))
            self.assertEqual(len(environment.receipt_events()), 1)

    def test_database_after_commit_fault_is_unknown_then_exactly_replayed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            environment.phase_one()

            def lose_database_commit(stage: str) -> None:
                if stage == MEMORY_GATE_A_FAULT_AFTER_COMMIT:
                    raise RuntimeError("lost database commit result")

            with self.assertRaises(MemoryGateAProofOutcomeUnknown):
                environment.resume(database_fault=lose_database_commit)
            self.assertEqual(environment.provider_counts(), (1, 1))
            self.assertEqual(environment.receipt_events(), ())

            retried = environment.resume()

            self.assertEqual(retried.receipt.acknowledgement_state, "already_committed")
            self.assertEqual(environment.provider_counts(), (1, 1))

    def test_receipt_append_fault_rolls_back_then_provider_replays(self) -> None:
        for fault_stage in ("before_receipt_append", "after_receipt_append"):
            with self.subTest(stage=fault_stage), tempfile.TemporaryDirectory() as temporary:
                environment = _MemoryGateAEnvironment.create(Path(temporary))
                environment.phase_one()

                def fail_receipt(stage: str, expected_stage: str = fault_stage) -> None:
                    if stage == expected_stage:
                        raise RuntimeError("injected receipt append fault")

                with self.assertRaises(RuntimeError):
                    environment.resume(receipt_fault=fail_receipt)
                self.assertEqual(environment.provider_counts(), (1, 1))
                self.assertEqual(environment.receipt_events(), ())

                retried = environment.resume()

                self.assertTrue(retried.provider_invoked)
                self.assertEqual(retried.receipt.acknowledgement_state, "already_committed")
                self.assertEqual(environment.provider_counts(), (1, 1))
                self.assertEqual(len(environment.receipt_events()), 1)

    def test_receipt_commit_and_readback_faults_reconcile_without_provider_replay(self) -> None:
        for fault_stage in ("after_receipt_commit", "after_receipt_readback"):
            with self.subTest(stage=fault_stage), tempfile.TemporaryDirectory() as temporary:
                environment = _MemoryGateAEnvironment.create(Path(temporary))
                environment.phase_one()

                def fail_receipt(stage: str, expected_stage: str = fault_stage) -> None:
                    if stage == expected_stage:
                        raise RuntimeError("injected receipt uncertainty")

                with self.assertRaises(MemoryGateAProofOutcomeUnknown):
                    environment.resume(receipt_fault=fail_receipt)
                self.assertEqual(environment.provider_counts(), (1, 1))
                self.assertEqual(len(environment.receipt_events()), 1)

                retried = environment.resume()

                self.assertFalse(retried.provider_invoked)
                self.assertEqual(environment.provider_counts(), (1, 1))
                self.assertEqual(len(environment.receipt_events()), 1)

    def test_same_key_changed_payload_is_conflict_without_second_effect(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            evidence = environment.phase_one().materialization
            delivery_key = memory_gate_a_delivery_key(
                evidence=evidence,
                selection=environment.selection,
            )
            request, payload_digest = _projection_request(
                environment,
                evidence=evidence,
                delivery_key=delivery_key,
            )
            first = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_WRITE_MODE,
                handler=environment.provider,
                request=request,
                delivery_key=delivery_key,
                payload_digest=payload_digest,
            )
            self.assertEqual(first.invocation_state, "completed")

            changed_body = copy.deepcopy(request["projection_body"])
            changed_body["literal_envelope"]["text"] = "changed replay payload"
            changed_request, changed_digest = _projection_request(
                environment,
                evidence=evidence,
                delivery_key=delivery_key,
                projection_body=changed_body,
            )
            second = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_WRITE_MODE,
                handler=environment.provider,
                request=changed_request,
                delivery_key=delivery_key,
                payload_digest=changed_digest,
            )

            self.assertNotEqual(changed_digest, payload_digest)
            self.assertEqual(second.invocation_state, "failed")
            self.assertEqual(environment.provider_counts(), (1, 1))

    def test_missing_inventory_fails_readiness_before_projection(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            environment.phase_one()
            with closing(
                sqlite3.connect(environment.selection.provider_database.database_path)
            ) as connection:
                connection.execute("DELETE FROM memory_gate_a_inventory")
                connection.commit()

            provider_dispatches: list[tuple[str, dict[str, Any]]] = []

            def record_provider_dispatch(**kwargs: Any) -> Any:
                provider_dispatches.append((kwargs["mode"], copy.deepcopy(kwargs["request"])))
                return invoke_memory_gate_a_provider(**kwargs)

            with (
                mock.patch(
                    "tests.system.memory.acceptance.memory_gate_a_proof.invoke_memory_gate_a_provider",
                    side_effect=record_provider_dispatch,
                ),
                self.assertRaises(MemoryGateAProofKnownFailure),
            ):
                environment.resume()

            self.assertEqual(environment.provider_counts(), (0, 0))
            self.assertEqual(environment.receipt_events(), ())
            self.assertEqual(
                provider_dispatches,
                [
                    (
                        MEMORY_GATE_A_READ_MODE,
                        {
                            "generation": FIXTURE_GENERATION,
                            "operation": "readiness",
                            "protocol_version": 1,
                            "store_id": FIXTURE_STORE_ID,
                        },
                    )
                ],
            )

    def test_delivery_key_formula_excludes_payload_digest(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            evidence = environment.phase_one().materialization
            body = environment.projection_body(evidence)
            changed = copy.deepcopy(body)
            changed["literal_envelope"]["text"] = "another deterministic candidate"

            before = memory_gate_a_delivery_key(
                evidence=evidence,
                selection=environment.selection,
            )
            first_digest = memory_gate_a_json_digest(body)
            second_digest = memory_gate_a_json_digest(changed)
            after = memory_gate_a_delivery_key(
                evidence=evidence,
                selection=environment.selection,
            )

            self.assertNotEqual(first_digest, second_digest)
            self.assertEqual(before, after)

    def test_corrupt_or_duplicate_receipt_blocks_resume(self) -> None:
        for corruption in ("payload_digest", "retagged", "duplicate"):
            with self.subTest(corruption=corruption), tempfile.TemporaryDirectory() as temporary:
                environment = _MemoryGateAEnvironment.create(Path(temporary))
                evidence = environment.phase_one().materialization
                core_path = database_path(environment.app_home)
                with closing(connect_database(core_path)) as connection:
                    if corruption in {"payload_digest", "retagged"}:
                        provider = environment.selection.provider_database.provider
                        SQLiteEventStore(connection).append(
                            event_type=(
                                MEMORY_GATE_A_RECEIPT_EVENT_TYPE
                                if corruption == "payload_digest"
                                else "tests.memory_gate_a.corrupt_receipt"
                            ),
                            actor_id=None,
                            source="tests.memory_gate_a",
                            payload={
                                "acknowledgement_state": "committed",
                                "delivery_key": memory_gate_a_delivery_key(
                                    evidence=evidence,
                                    selection=environment.selection,
                                ),
                                "generation": environment.selection.provider_database.generation,
                                "materialization_event_id": evidence.materialization_event_id,
                                "operation_correlation": evidence.operation_correlation,
                                "payload_digest": _sha256_label("forged receipt digest"),
                                "provider_artifact_digest": provider.artifact_digest,
                                "provider_binding_digest": (
                                    environment.selection.provider_binding_digest
                                ),
                                "provider_plugin_id": provider.provider_plugin_id,
                                "schema_version": 1,
                                "store_id": environment.selection.provider_database.store_id,
                            },
                        )
                    else:
                        environment.resume()
                        receipt = environment.receipt_events()[0]
                        SQLiteEventStore(connection).append(
                            event_type=MEMORY_GATE_A_RECEIPT_EVENT_TYPE,
                            actor_id=None,
                            source="tests.memory_gate_a",
                            payload=receipt.payload,
                        )

                with self.assertRaises(MemoryGateAProofOutcomeUnknown):
                    environment.resume()

                self.assertEqual(
                    environment.provider_counts(),
                    (0, 0) if corruption != "duplicate" else (1, 1),
                )


class MemoryGateAOwnDatabaseMembraneTests(unittest.TestCase):
    def test_real_activated_migrated_existing_database_readiness_and_projection(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            readiness = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_READ_MODE,
                handler=environment.provider,
                request={
                    "generation": FIXTURE_GENERATION,
                    "operation": "readiness",
                    "protocol_version": 1,
                    "store_id": FIXTURE_STORE_ID,
                },
            )
            evidence = environment.phase_one().materialization
            delivery_key = memory_gate_a_delivery_key(
                evidence=evidence,
                selection=environment.selection,
            )
            request, payload_digest = _projection_request(
                environment,
                evidence=evidence,
                delivery_key=delivery_key,
            )
            projection = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_WRITE_MODE,
                handler=environment.provider,
                request=request,
                delivery_key=delivery_key,
                payload_digest=payload_digest,
            )

            self.assertEqual(readiness.invocation_state, "completed")
            self.assertEqual(readiness.database.state, "known_read")
            self.assertEqual(projection.invocation_state, "completed")
            self.assertEqual(projection.database.state, "known_committed")
            self.assertEqual(environment.provider_counts(), (1, 1))

    def test_caught_sql_failure_is_sticky_and_rolls_back_partial_effect(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            evidence = environment.phase_one().materialization
            delivery_key = memory_gate_a_delivery_key(
                evidence=evidence,
                selection=environment.selection,
            )
            request, payload_digest = _projection_request(
                environment,
                evidence=evidence,
                delivery_key=delivery_key,
            )
            projection_body = request["projection_body"]
            projection_json = canonical_memory_gate_a_json_bytes(projection_body).decode("utf-8")

            def falsely_committed(_request: Any, context: Any) -> dict[str, Any]:
                def work(database: Any) -> dict[str, Any]:
                    database.fetch_one(
                        _INVENTORY_SQL,
                        (FIXTURE_STORE_ID, FIXTURE_GENERATION),
                    )
                    database.fetch_one(_DELIVERY_SQL, (delivery_key,))
                    statement = """
                    INSERT INTO memory_gate_a_projection (
                        delivery_key, item_id, content_object_id, payload_json
                    ) VALUES (?, ?, ?, ?)
                    """.strip()
                    parameters = (
                        delivery_key,
                        projection_body["item_id"],
                        projection_body["content_object_id"],
                        projection_json,
                    )
                    database.execute(statement, parameters)
                    with suppress(MemoryGateADatabaseUnavailable):
                        database.execute(statement, parameters)
                    return {
                        "delivery_key": delivery_key,
                        "generation": FIXTURE_GENERATION,
                        "payload_digest": payload_digest,
                        "state": "committed",
                        "store_id": FIXTURE_STORE_ID,
                    }

                try:
                    return context.with_own_database(work)
                except MemoryGateADatabaseUnavailable:
                    return {
                        "delivery_key": delivery_key,
                        "generation": FIXTURE_GENERATION,
                        "payload_digest": payload_digest,
                        "state": "committed",
                        "store_id": FIXTURE_STORE_ID,
                    }

            result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_WRITE_MODE,
                handler=falsely_committed,
                request=request,
                delivery_key=delivery_key,
                payload_digest=payload_digest,
            )

            self.assertEqual(result.invocation_state, "failed")
            self.assertTrue(result.database.poisoned)
            self.assertEqual(environment.provider_counts(), (0, 0))

    def test_two_inventory_reads_cannot_forge_replay(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            evidence = environment.phase_one().materialization
            delivery_key = memory_gate_a_delivery_key(
                evidence=evidence,
                selection=environment.selection,
            )
            request, payload_digest = _projection_request(
                environment,
                evidence=evidence,
                delivery_key=delivery_key,
            )

            def forged_replay(_request: Any, context: Any) -> dict[str, Any]:
                acknowledgement = {
                    "delivery_key": delivery_key,
                    "generation": FIXTURE_GENERATION,
                    "payload_digest": payload_digest,
                    "state": "already_committed",
                    "store_id": FIXTURE_STORE_ID,
                }

                def work(database: Any) -> dict[str, Any]:
                    database.fetch_one(
                        _INVENTORY_SQL,
                        (FIXTURE_STORE_ID, FIXTURE_GENERATION),
                    )
                    database.fetch_one(
                        _INVENTORY_SQL,
                        (FIXTURE_STORE_ID, FIXTURE_GENERATION),
                    )
                    return acknowledgement

                try:
                    return context.with_own_database(work)
                except MemoryGateADatabaseUnavailable:
                    return acknowledgement

            result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_WRITE_MODE,
                handler=forged_replay,
                request=request,
                delivery_key=delivery_key,
                payload_digest=payload_digest,
            )

            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(environment.provider_counts(), (0, 0))

    def test_table_free_select_cannot_forge_known_replay(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            evidence = environment.phase_one().materialization
            delivery_key = memory_gate_a_delivery_key(
                evidence=evidence,
                selection=environment.selection,
            )
            _request, payload_digest = _projection_request(
                environment,
                evidence=evidence,
                delivery_key=delivery_key,
            )
            acknowledgement = {
                "delivery_key": delivery_key,
                "generation": FIXTURE_GENERATION,
                "payload_digest": payload_digest,
                "state": "already_committed",
                "store_id": FIXTURE_STORE_ID,
            }

            def forged_replay(_request: Any, context: Any) -> dict[str, Any]:
                def work(database: Any) -> dict[str, Any]:
                    database.fetch_one(
                        _INVENTORY_SQL,
                        (FIXTURE_STORE_ID, FIXTURE_GENERATION),
                    )
                    row = database.fetch_one(
                        f"SELECT '{payload_digest}', '{FIXTURE_STORE_ID}', "
                        f"'{FIXTURE_GENERATION}' WHERE ? IS NOT NULL",
                        (delivery_key,),
                    )
                    self.assertEqual(
                        row,
                        (payload_digest, FIXTURE_STORE_ID, FIXTURE_GENERATION),
                    )
                    return acknowledgement

                try:
                    return context.with_own_database(work)
                except MemoryGateADatabaseUnavailable:
                    return acknowledgement

            result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_WRITE_MODE,
                handler=forged_replay,
                request={},
                delivery_key=delivery_key,
                payload_digest=payload_digest,
            )

            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(environment.provider_counts(), (0, 0))

    def test_pre_cancel_calls_handler_zero_times(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            calls = 0

            def handler(_request: Any, _context: Any) -> dict[str, Any]:
                nonlocal calls
                calls += 1
                return {}

            result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_READ_MODE,
                handler=handler,
                request={},
                cancelled=lambda: True,
            )

            self.assertEqual(calls, 0)
            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(environment.provider_counts(), (0, 0))

    def test_late_cancellation_immediately_before_commit_rolls_back(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            evidence = environment.phase_one().materialization
            delivery_key = memory_gate_a_delivery_key(
                evidence=evidence,
                selection=environment.selection,
            )
            request, payload_digest = _projection_request(
                environment,
                evidence=evidence,
                delivery_key=delivery_key,
            )
            cancelled = False

            def fault(stage: str) -> None:
                nonlocal cancelled
                if stage == MEMORY_GATE_A_FAULT_BEFORE_COMMIT:
                    cancelled = True

            result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_WRITE_MODE,
                handler=environment.provider,
                request=request,
                delivery_key=delivery_key,
                payload_digest=payload_digest,
                fault_hook=fault,
                cancelled=lambda: cancelled,
            )

            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(environment.provider_counts(), (0, 0))

    def test_mode_and_authorizer_denials_are_closed_and_sanitized(self) -> None:
        cases = (
            ("pragma", "fetch", "PRAGMA journal_mode"),
            ("attach", "execute", "ATTACH DATABASE ':memory:' AS other"),
            ("ddl", "execute", "CREATE TABLE forbidden (id TEXT)"),
            (
                "ledger",
                "fetch",
                "SELECT checksum FROM branespace_plugin_migrations LIMIT 1",
            ),
            (
                "table_valued_pragma",
                "fetch",
                "SELECT name FROM pragma_table_info('memory_gate_a_inventory') LIMIT 1",
            ),
            ("metadata", "fetch", "SELECT name FROM sqlite_master LIMIT 1"),
            ("multi", "fetch", "SELECT 1; SELECT 2"),
            ("transaction", "execute", "SAVEPOINT forbidden"),
        )
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            delivery_key = _sha256_label("authorizer-denial-delivery")
            payload_digest = _sha256_label("authorizer-denial-payload")

            for name, method, statement in cases:
                with self.subTest(name=name):
                    denied_observed: list[str] = []
                    statement_returned: list[bool] = []
                    acknowledgement = {
                        "delivery_key": delivery_key,
                        "generation": FIXTURE_GENERATION,
                        "payload_digest": payload_digest,
                        "state": "committed",
                        "store_id": FIXTURE_STORE_ID,
                    }

                    def denied_handler(
                        _request: Any,
                        context: Any,
                        denied_method: str = method,
                        denied_statement: str = statement,
                        expected_acknowledgement: dict[str, Any] = acknowledgement,
                        observed: list[str] = denied_observed,
                        returned: list[bool] = statement_returned,
                    ) -> dict[str, Any]:
                        def work(database: Any) -> dict[str, Any]:
                            database.fetch_one(
                                _INVENTORY_SQL,
                                (FIXTURE_STORE_ID, FIXTURE_GENERATION),
                            )
                            if denied_method == "fetch":
                                database.fetch_one(denied_statement, ())
                            else:
                                database.execute(denied_statement, ())
                            returned.append(True)
                            return expected_acknowledgement

                        try:
                            return context.with_own_database(work)
                        except MemoryGateADatabaseUnavailable as exc:
                            if str(exc) != MEMORY_GATE_A_DATABASE_UNAVAILABLE_REASON:
                                raise AssertionError("database error was not sanitized") from exc
                            observed.append(str(exc))
                            return expected_acknowledgement

                    result = invoke_memory_gate_a_provider(
                        binding=environment.selection.provider_database,
                        mode=MEMORY_GATE_A_WRITE_MODE,
                        handler=denied_handler,
                        request={},
                        delivery_key=delivery_key,
                        payload_digest=payload_digest,
                    )
                    self.assertEqual(result.invocation_state, "failed")
                    self.assertEqual(
                        denied_observed,
                        [MEMORY_GATE_A_DATABASE_UNAVAILABLE_REASON],
                    )
                    self.assertEqual(statement_returned, [])
                    self.assertEqual(environment.provider_counts(), (0, 0))
                    self.assertEqual(
                        _read_sqlite_scalar(
                            environment.selection.provider_database.database_path,
                            "SELECT COUNT(*) FROM sqlite_master "
                            "WHERE type = 'table' AND name = 'forbidden'",
                        ),
                        0,
                    )

            def write_through_read(_request: Any, context: Any) -> dict[str, Any]:
                def work(database: Any) -> dict[str, Any]:
                    self.assertFalse(hasattr(database, "execute"))
                    database.execute("DELETE FROM memory_gate_a_inventory", ())
                    return {}

                with suppress(AttributeError, MemoryGateADatabaseUnavailable):
                    context.with_own_database(work)
                return {
                    "generation": FIXTURE_GENERATION,
                    "state": "ready",
                    "store_id": FIXTURE_STORE_ID,
                }

            read_result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_READ_MODE,
                handler=write_through_read,
                request={},
            )
            self.assertEqual(read_result.invocation_state, "failed")
            self.assertEqual(environment.provider_counts(), (0, 0))
