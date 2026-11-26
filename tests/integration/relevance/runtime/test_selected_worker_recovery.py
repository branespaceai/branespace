"""Explicit HTTP recovery of actual indexing work on the selected store."""

import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.server.features.operational_status.composition import AppOperationalEndpoint
from branespace.app.services.operational_failures import commands
from branespace.app.services.relevance.sources.storage import RelevanceSourceStorage
from branespace.kernel.domain.extensions.runtime import (
    JOB_CREATED_EVENT_TYPE,
    JOB_STATE_CHANGED_EVENT_TYPE,
    JobState,
    MoveState,
    RunState,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.ports.relevance.projection_generations import ProjectionRetirementRecord
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.integration.relevance.runtime import test_selected_worker as worker
from tests.integration.relevance.runtime import test_selected_worker_reporting as reporting
from tests.integration.substrate.operational import test_http_operational as http
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture


class SelectedWorkerRecoveryContract:
    arrange = worker.SelectedWorkerContract.arrange
    message = worker.SelectedWorkerContract.message
    prepare = worker.SelectedWorkerContract.prepare
    route = worker.SelectedWorkerContract.route
    authorize = worker.SelectedWorkerContract.authorize
    start = worker.SelectedWorkerContract.start
    finish = worker.SelectedWorkerContract.finish
    failure = reporting.SelectedWorkerReportingContract.failure
    restart = reporting.SelectedWorkerReportingContract.restart

    def test_run_move_graph_and_content_share_one_canonical_writer(self):
        content = b'{ "schema_version": 1, "text": "preserve exact bytes" }'
        payload = {"inputs": ["synthetic"]}
        with (
            self.storage.phase_session(expected_history=self.history) as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            runtime, graph = session.runtime_commands, session.brane_commands
            job = runtime.create_job_in_current_transaction(
                scope=scope,
                job_type="synthetic.workflow",
                payload={},
                actor_id=None,
            )
            run = runtime.create_run_in_current_transaction(
                scope=scope,
                job_id=job.id,
                actor_id=None,
            )
            runtime.transition_run_in_current_transaction(
                scope=scope,
                run_id=run.id,
                state=RunState.RUNNING,
                actor_id=None,
            )
            move = runtime.create_move_in_current_transaction(
                scope=scope,
                run_id=run.id,
                move_type="synthetic.effect",
                payload=payload,
                actor_id=None,
            )
            payload["inputs"].append("later")
            for state in (MoveState.RUNNING, MoveState.COMPLETED):
                runtime.transition_move_in_current_transaction(
                    scope=scope,
                    move_id=move.id,
                    state=state,
                    actor_id=None,
                )
            brane = graph.create_brane_in_current_transaction(
                scope=scope,
                brane_type="synthetic.result",
                actor_id=None,
            )
            relation = graph.create_relation_in_current_transaction(
                scope=scope,
                relation_type="synthetic.result_of",
                actor_id=None,
                participants=(
                    RelationParticipant("result", RelationTargetType.BRANE, brane.id, 1),
                    RelationParticipant("move", RelationTargetType.MOVE, move.id, 2),
                ),
            )
            stored = session.structured_content.publish(
                scope=scope,
                brane_id=brane.id,
                schema_id="synthetic.result.v1",
                content=content,
            )
            runtime.transition_run_in_current_transaction(
                scope=scope,
                run_id=run.id,
                state=RunState.COMPLETED,
                actor_id=None,
            )
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.runtime.get_run(run.id).state, RunState.COMPLETED)
            current = session.runtime.get_move(move.id)
            self.assertEqual(current.state, MoveState.COMPLETED)
            self.assertEqual(list(current.payload["inputs"]), ["synthetic"])
            self.assertEqual(session.branes.get_brane(brane.id), brane)
            self.assertEqual(session.relations.get_relation(relation.id), relation)
            self.assertIsNotNone(session.events.get_event(relation.source_event_id))
            self.assertEqual(
                session.structured_content.read(
                    brane_id=brane.id,
                    schema_id="synthetic.result.v1",
                    object_id=stored.object_id,
                    max_bytes=len(content),
                ),
                content,
            )

    def test_caught_runtime_or_graph_failure_cannot_be_accepted_by_the_next_command(self):
        with (
            self.storage.phase_session(expected_history=self.history) as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            job = session.runtime_commands.create_job_in_current_transaction(
                scope=scope,
                job_type="synthetic.workflow",
                payload={},
                actor_id=None,
            )
            run = session.runtime_commands.create_run_in_current_transaction(
                scope=scope,
                job_id=job.id,
                actor_id=None,
            )
            move = session.runtime_commands.create_move_in_current_transaction(
                scope=scope,
                run_id=run.id,
                move_type="synthetic.effect",
                payload={},
                actor_id=None,
            )
        for operation, values in (
            ("create_run", dict(job_id=job.id)),
            ("transition_run", dict(run_id=run.id, state=RunState.RUNNING)),
            ("create_move", dict(run_id=run.id, move_type="synthetic.effect", payload={})),
            ("transition_move", dict(move_id=move.id, state=MoveState.RUNNING)),
            ("create_brane", dict(brane_type="synthetic.result")),
            (
                "create_relation",
                dict(
                    relation_type="synthetic.result_of",
                    participants=(
                        RelationParticipant("run", RelationTargetType.RUN, run.id, 1),
                        RelationParticipant("move", RelationTargetType.MOVE, move.id, 2),
                    ),
                ),
            ),
        ):
            with self.subTest(operation=operation):
                recorded = []
                with (
                    self.assertRaises(TransactionScopeError),
                    self.storage.phase_session(expected_history=self.history) as owner,
                    owner.admitted_transaction() as (session, scope, _),
                ):
                    append = session.events.append

                    def fail_after_event(*, recorded=recorded, append=append, **fields):
                        recorded.append(append(**fields))
                        raise RuntimeError("synthetic partial canonical command")

                    commands = (
                        session.brane_commands
                        if operation in ("create_brane", "create_relation")
                        else session.runtime_commands
                    )
                    with (
                        patch.object(session.events, "append", fail_after_event),
                        self.assertRaisesRegex(RuntimeError, "synthetic partial canonical"),
                    ):
                        getattr(commands, operation + "_in_current_transaction")(
                            scope=scope,
                            actor_id=None,
                            **values,
                        )
                    session.runtime_commands.transition_job_in_current_transaction(
                        scope=scope,
                        job_id=job.id,
                        state=JobState.RUNNING,
                        actor_id=None,
                    )
                self.assertEqual(len(recorded), 1)
                with self.storage.session(readonly=True) as session, session.read_snapshot():
                    self.assertIsNone(session.events.get_event(recorded[0].id))
                    self.assertEqual(session.runtime.get_job(job.id).state, JobState.QUEUED)
                    self.assertEqual(session.runtime.get_run(run.id).state, RunState.QUEUED)
                    self.assertEqual(session.runtime.get_move(move.id).state, MoveState.PENDING)
                    for entity in ("run", "move", "brane", "relation"):
                        if operation == "create_" + entity:
                            store = (
                                session.runtime
                                if entity in ("run", "move")
                                else session.branes
                                if entity == "brane"
                                else session.relations
                            )
                            self.assertIsNone(
                                getattr(store, "get_" + entity)(
                                    recorded[0].payload[entity + "_id"],
                                )
                            )

    def test_relation_input_callback_cannot_hide_its_own_write(self):
        recorded = []
        with (
            self.assertRaises(TransactionScopeError),
            self.storage.phase_session(expected_history=self.history) as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):

            def participants():
                recorded.append(
                    session.events.append(
                        event_type="synthetic.unowned",
                        source="synthetic.test",
                        actor_id=None,
                        payload={},
                    )
                )
                yield RelationParticipant("first", RelationTargetType.EVENT, recorded[0].id, 1)
                yield RelationParticipant("second", RelationTargetType.PLUGIN, "synthetic", 2)

            session.brane_commands.create_relation_in_current_transaction(
                scope=scope,
                relation_type="synthetic.result_of",
                participants=participants(),
                actor_id=None,
            )
        self.assertEqual(len(recorded), 1)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.events.get_event(recorded[0].id))

    def test_job_commands_commit_projection_and_events_in_one_owned_writer(self):
        payload = {"schema_version": 1, "source": ["synthetic"]}
        with (
            self.storage.phase_session(expected_history=self.history) as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            job = session.runtime_commands.create_job_in_current_transaction(
                scope=scope, job_type="synthetic.indexing", payload=payload, actor_id=None
            )
            payload["source"].append("later")
            for state in (JobState.RUNNING, JobState.COMPLETED):
                current = session.runtime_commands.transition_job_in_current_transaction(
                    scope=scope, job_id=job.id, state=state, actor_id=None
                )
                self.assertEqual(current.state, state)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            current = session.runtime.get_job(job.id)
            self.assertEqual(current.state, JobState.COMPLETED)
            self.assertEqual(list(current.payload["source"]), ["synthetic"])
            events = session.events.list_events_by_type(
                event_types=(JOB_CREATED_EVENT_TYPE, JOB_STATE_CHANGED_EVENT_TYPE)
            )
            events = [event for event in events if event.payload["job_id"] == job.id]
            self.assertEqual(len(events), 3)
            self.assertEqual(events[0].payload["state"], "queued")
            self.assertEqual(
                [(event.payload["from_state"], event.payload["to_state"]) for event in events[1:]],
                [("queued", "running"), ("running", "completed")],
            )

    def test_job_command_cannot_accept_prior_or_caught_partial_writes(self):
        for failure in ("prior", "create", "transition"):
            with self.subTest(failure=failure):
                recorded = []
                with (
                    self.storage.phase_session(expected_history=self.history) as owner,
                    owner.admitted_transaction() as (session, scope, _),
                ):
                    initial = session.runtime_commands.create_job_in_current_transaction(
                        scope=scope, job_type="synthetic.indexing", payload={}, actor_id=None
                    )
                with (
                    self.assertRaises(TransactionScopeError),
                    self.storage.phase_session(expected_history=self.history) as owner,
                    owner.admitted_transaction() as (session, scope, _),
                ):
                    append = session.events.append

                    def fail_after_event(*, append=append, recorded=recorded, **values):
                        event = append(**values)
                        recorded.append(event)
                        raise RuntimeError("synthetic partial Job command")

                    if failure == "prior":
                        recorded.append(
                            append(
                                event_type="synthetic.unowned",
                                source="synthetic.test",
                                actor_id=None,
                                payload={},
                            )
                        )
                    else:
                        with (
                            patch.object(session.events, "append", fail_after_event),
                            self.assertRaisesRegex(RuntimeError, "synthetic partial"),
                        ):
                            if failure == "create":
                                session.runtime_commands.create_job_in_current_transaction(
                                    scope=scope,
                                    job_type="synthetic.indexing",
                                    payload={},
                                    actor_id=None,
                                )
                            else:
                                session.runtime_commands.transition_job_in_current_transaction(
                                    scope=scope,
                                    job_id=initial.id,
                                    state=JobState.RUNNING,
                                    actor_id=None,
                                )
                    session.runtime_commands.transition_job_in_current_transaction(
                        scope=scope, job_id=initial.id, state=JobState.RUNNING, actor_id=None
                    )
                self.assertEqual(len(recorded), 1)
                with self.storage.session(readonly=True) as session, session.read_snapshot():
                    self.assertIsNone(session.events.get_event(recorded[0].id))
                    self.assertEqual(session.runtime.get_job(initial.id).state, JobState.QUEUED)
                    if failure == "create":
                        self.assertIsNone(session.runtime.get_job(recorded[0].payload["job_id"]))

    def test_job_command_rejects_retired_scope_and_mapping_side_effects(self):
        with (
            self.storage.phase_session(expected_history=self.history) as owner,
            owner.admitted_transaction() as (_, retired, _),
        ):
            pass
        recorded = []
        with (
            self.assertRaises(TransactionScopeError),
            self.storage.phase_session(expected_history=self.history) as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            with self.assertRaises(TransactionScopeError):
                session.runtime_commands.create_job_in_current_transaction(
                    scope=retired, job_type="synthetic.indexing", payload={}, actor_id=None
                )

            class CallerPayload(dict):
                def items(self):
                    recorded.append(
                        session.events.append(
                            event_type="synthetic.unowned",
                            source="synthetic.test",
                            actor_id=None,
                            payload={},
                        )
                    )
                    return super().items()

            session.runtime_commands.create_job_in_current_transaction(
                scope=scope,
                job_type="synthetic.indexing",
                payload=CallerPayload(schema_version=1),
                actor_id=None,
            )
        self.assertEqual(len(recorded), 1)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.events.get_event(recorded[0].id))

    def frozen(self):
        service, authorization = self.start()
        invoke = worker.worker_protocol._invoke_presealed_model_embedding

        def lose_response(**values):
            invoke(**values)
            raise RuntimeError("Synthetic lost model response")

        with patch.object(
            worker.worker_protocol, "_invoke_presealed_model_embedding", lose_response
        ):
            attempt = service.run_once()
        self.assertEqual(str(attempt.state), "retry")
        self.assertEqual(str(service.run_once().state), "outcome_unknown")
        record = service.read_recovery_record(attempt.job_id)
        failure = self.failure(record)
        self.assertEqual(failure.outcome, "outcome_unknown")
        return service, authorization, record, failure

    def recovery_client(self, service):
        endpoint = AppOperationalEndpoint(
            app_home=self.home,
            mounted_runtime=self.mounted,
            plugin_source_roots=(self.catalog,),
            maintenance_service=service,
            storage_provider=self.storage,
            expected_history=self.history,
        )
        return self.enterContext(http._client(endpoint))

    def command(self, failure, *, action_id="rebuild_index"):
        return dict(
            action_id=action_id, expected_revision=failure.revision, request_id=str(uuid4())
        )

    def post(self, client, failure, command):
        return client.post(
            f"/api/v1/operational-failures/{failure.failure_id}/actions",
            headers=http.AUTHORIZATION,
            json=command,
        )

    def assert_retired(self, service, record, failure):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.relevance_projections.get(record.job_id), record)
            event = session.relevance_projections.read_abandonment(record)
            self.assertIsNotNone(event)
            self.assertEqual(event.payload["previous_effect_outcome"], "outcome_unknown")
            self.assertEqual(session.runtime.get_job(record.job_id).state, JobState.FAILED)
            current = session.operational_failures.get(failure.failure_id)
            self.assertFalse(current.active)
            self.assertEqual(current.outcome, "outcome_unknown")
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_http_retry_of_known_failure_finishes_only_the_existing_job(self):
        service, _authorization = self.start()
        with patch.object(
            service, "_drive_acquired", side_effect=RuntimeError("Synthetic no effect")
        ):
            attempt = service.run_once()
        self.assertEqual(str(attempt.state), "retry")
        self.assertFalse(self.call_log.exists())
        record = service.read_recovery_record(attempt.job_id)
        self.assertIsNone(record.inflight_operation)
        failure = self.failure(record)
        client = self.recovery_client(service)
        command = self.command(failure, action_id="retry_indexing")
        result = self.post(client, failure, command)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertTrue(result.json()["resolved"], result.text)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            current = session.relevance_projections.get(record.job_id)
            self.assertEqual(str(current.lifecycle_state), "promoted")
            self.assertEqual(session.runtime.get_job(record.job_id).state, JobState.COMPLETED)
        with patch.object(service, "run_exact", side_effect=AssertionError("terminal Job replay")):
            repeated = self.post(client, failure, command)
        self.assertEqual(repeated.status_code, 200, repeated.text)
        self.assertEqual(
            repeated.json()["resolution_event_id"], result.json()["resolution_event_id"]
        )
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_http_outcome_check_imports_exact_receipt_without_repeating_model_call(self):
        service, authorization = self.start()
        record = reporting.SelectedWorkerReportingContract.lose_response(self, service)
        failure = self.failure(record)
        client = self.recovery_client(service)
        command = self.command(failure, action_id="check_indexing_outcome")
        with patch.object(
            worker.worker_protocol,
            "_invoke_presealed_model_embedding",
            side_effect=AssertionError("receipt inspection cannot invoke a model"),
        ):
            result = self.post(client, failure, command)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertFalse(result.json()["resolved"], result.text)
        self.assertIsNone(service.read_recovery_record(record.job_id).inflight_operation)
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])
        self.finish(service, authorization)
        result = self.post(client, failure, command)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertTrue(result.json()["resolved"], result.text)
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_http_retirement_preserves_uncertainty_and_admits_a_fresh_generation(self):
        service, authorization, record, failure = self.frozen()
        client = self.recovery_client(service)
        status = client.get(http.STATUS, headers=http.AUTHORIZATION)
        self.assertEqual(status.status_code, 200, status.text)
        view = next(item for item in status.json()["failures"] if item["id"] == failure.failure_id)
        action = next(item for item in view["actions"] if item["id"] == "rebuild_index")
        self.assertTrue(action["available"], action)
        command = self.command(failure)
        invoke = service._worker_invoker.invoke
        independent = []

        def independent_writer(**values):
            with self.storage.session() as session, session.transaction():
                event = session.events.append(
                    event_type="synthetic.retirement.independent_writer",
                    actor_id="synthetic.operator",
                    source="synthetic.test",
                    payload={"schema_version": 1},
                )
            independent.append(event.id)
            return invoke(**values)

        with patch.object(service._worker_invoker, "invoke", independent_writer):
            result = self.post(client, failure, command)
        self.assertEqual(len(independent), 1)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertTrue(result.json()["resolved"], result.text)
        self.assert_retired(service, record, failure)
        repeated = self.post(client, failure, command)
        self.assertEqual(repeated.status_code, 200, repeated.text)
        self.assertEqual(
            repeated.json()["resolution_event_id"], result.json()["resolution_event_id"]
        )
        reconciled = service.reconcile()
        self.assertEqual((reconciled.created, reconciled.unavailable), (1, 0), reconciled)
        self.finish(service, authorization, calls=2)

    def test_lost_retirement_response_is_reconciled_by_read_only_receipt_lookup(self):
        service, _authorization, record, failure = self.frozen()
        client = self.recovery_client(service)
        command = self.command(failure)
        invoke = service._worker_invoker.invoke
        binding = worker.worker_protocol.SelectedProjectionStateController
        modes = []

        def lose_response(**values):
            invoke(**values)
            raise ConnectionError("Synthetic lost retirement response")

        def observe_mode(**values):
            modes.append(values["retirement_lookup"])
            self.assertEqual(values["phase"], "abandon_generation")
            self.assertIsNone(values["vector_space"])
            self.assertEqual((values["allowed_vectors"], values["allowed_records"]), ((), ()))
            return binding(**values)

        with patch.object(
            worker.worker_protocol, "SelectedProjectionStateController", observe_mode
        ):
            with patch.object(service._worker_invoker, "invoke", lose_response):
                result = self.post(client, failure, command)
            self.assertEqual(result.status_code, 200, result.text)
            self.assertFalse(result.json()["resolved"])
            self.assertEqual(self.failure(record).last_request.status, "outcome_unknown")
            with self.storage.session(readonly=True) as session, session.read_snapshot():
                self.assertIsNone(session.relevance_projections.read_abandonment(record))
            restarted = self.restart(service)
            result = self.post(self.recovery_client(restarted), failure, command)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertTrue(result.json()["resolved"], result.text)
        self.assertEqual(modes, [False, True])
        self.assert_retired(restarted, record, failure)

    def test_pending_request_without_dispatch_can_only_inspect(self):
        service, _authorization, record, failure = self.frozen()
        command = self.command(failure)
        with self.storage.session() as storage:
            operational, transactions, _ = commands.service_for_session(
                storage, expected_history=self.history
            )
            with transactions.transaction() as scope:
                operational.request_recovery(
                    failure_id=failure.failure_id,
                    **command,
                    operation_id=record.job_id,
                    scope=scope,
                )
        binding = worker.worker_protocol.SelectedProjectionStateController
        modes = []

        def inspect_only(**values):
            modes.append(values["retirement_lookup"])
            return binding(**values)

        with patch.object(
            worker.worker_protocol, "SelectedProjectionStateController", inspect_only
        ):
            result = self.post(self.recovery_client(self.restart(service)), failure, command)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertFalse(result.json()["resolved"], result.text)
        self.assertEqual(modes, [True])
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.relevance_generations.get_retirement(job_id=record.job_id))
            self.assertIsNone(session.relevance_projections.read_abandonment(record))
            self.assertEqual(session.relevance_projections.get(record.job_id), record)
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_lost_request_lookup_cannot_retire_without_existing_receipt(self):
        service, _authorization, record, failure = self.frozen()
        client = self.recovery_client(service)
        command = self.command(failure)
        with patch.object(
            service._worker_invoker, "invoke", side_effect=ConnectionError("Synthetic lost request")
        ):
            result = self.post(client, failure, command)
        self.assertFalse(result.json()["resolved"], result.text)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            original = session.relevance_generations.get(job_id=record.job_id)
            journal = session.relevance_journal.get(
                job_id=record.job_id, operation_id=record.inflight_operation.operation_id
            )
        result = self.post(self.recovery_client(self.restart(service)), failure, command)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertFalse(result.json()["resolved"], result.text)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.relevance_generations.get_retirement(job_id=record.job_id))
            self.assertIsNone(session.relevance_projections.read_abandonment(record))
            self.assertEqual(session.relevance_generations.get(job_id=record.job_id), original)
            self.assertEqual(
                session.relevance_journal.get(
                    job_id=record.job_id, operation_id=record.inflight_operation.operation_id
                ),
                journal,
            )
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_retirement_receipt_requires_committed_selected_store_record(self):
        service, _authorization, record, failure = self.frozen()
        controller = worker.worker_protocol.SelectedProjectionStateController
        transact = controller.with_transaction

        def omit_commit(storage, work):
            if storage.binding.phase == "abandon_generation":
                return ProjectionRetirementRecord(record.job_id, storage.binding.request_digest)
            return transact(storage, work)

        with patch.object(controller, "with_transaction", omit_commit):
            result = self.post(self.recovery_client(service), failure, self.command(failure))
        self.assertEqual(result.status_code, 200, result.text)
        self.assertFalse(result.json()["resolved"], result.text)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.relevance_generations.get_retirement(job_id=record.job_id))
            self.assertIsNone(session.relevance_projections.read_abandonment(record))
            self.assertEqual(session.relevance_projections.get(record.job_id), record)
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_unknown_retirement_commit_recovers_receipt_without_second_write(self):
        service, _authorization, record, failure = self.frozen()
        client = self.recovery_client(service)
        command = self.command(failure)
        controller = worker.worker_protocol.SelectedProjectionStateController
        transact = controller.with_transaction
        writes = []

        def lose_acknowledgement(storage, work):
            result = transact(storage, work)
            if storage.binding.phase == "abandon_generation":
                writes.append(True)
                raise TransactionOutcomeUnknownError("Synthetic lost selected retirement commit")
            return result

        with patch.object(controller, "with_transaction", lose_acknowledgement):
            result = self.post(client, failure, command)
            self.assertFalse(result.json()["resolved"], result.text)
            with self.storage.session(readonly=True) as session, session.read_snapshot():
                self.assertIsNotNone(
                    session.relevance_generations.get_retirement(job_id=record.job_id)
                )
                self.assertIsNone(session.relevance_projections.read_abandonment(record))
            result = self.post(self.recovery_client(self.restart(service)), failure, command)
        self.assertEqual(writes, [True])
        self.assertTrue(result.json()["resolved"], result.text)
        self.assert_retired(service, record, failure)

    def test_lost_core_commit_acknowledgement_reuses_canonical_retirement_proof(self):
        service, _authorization, record, failure = self.frozen()
        client = self.recovery_client(service)
        command = self.command(failure)
        with service._storage.open() as storage:
            store_type = type(storage.projections)
        append = store_type.append_abandonment
        transaction = RelevanceSourceStorage.transaction
        pending = []

        def append_retirement(store, **values):
            result = append(store, **values)
            pending.append(True)
            return result

        @contextmanager
        def lose_commit_acknowledgement(source):
            with transaction(source) as scope:
                yield scope
            if pending:
                pending.pop()
                raise TransactionOutcomeUnknownError(
                    "Synthetic lost retirement commit acknowledgement"
                )

        with (
            patch.object(store_type, "append_abandonment", append_retirement),
            patch.object(RelevanceSourceStorage, "transaction", lose_commit_acknowledgement),
        ):
            result = self.post(client, failure, command)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertFalse(result.json()["resolved"])
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNotNone(session.relevance_projections.read_abandonment(record))
            self.assertEqual(session.runtime.get_job(record.job_id).state, JobState.FAILED)
        with patch.object(
            service._worker_invoker, "invoke", side_effect=AssertionError("canonical proof only")
        ):
            result = self.post(client, failure, command)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertTrue(result.json()["resolved"], result.text)
        self.assert_retired(service, record, failure)

    def test_foreign_maintenance_home_or_history_cannot_claim_recovery(self):
        service, _authorization, record, failure = self.frozen()
        client = self.recovery_client(service)
        foreign = replace(
            self.history, identity=replace(self.history.identity, store_id=str(uuid4()))
        )
        for owner, field, value in (
            (service._storage, "_history", foreign),
            (service, "_app_home", self.home / "another-home"),
        ):
            with (
                self.subTest(field=field),
                patch.object(owner, field, value),
                patch.object(
                    service._worker_invoker, "invoke", side_effect=AssertionError("foreign owner")
                ),
            ):
                result = self.post(client, failure, self.command(failure))
            self.assertEqual(result.status_code, 503, result.text)
            self.assertEqual(self.failure(record), failure)
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_failed_job_terminalization_rolls_back_retirement_proof_together(self):
        service, _authorization, record, failure = self.frozen()
        client = self.recovery_client(service)
        command = self.command(failure)
        transition = RuntimeService.transition_job_in_current_transaction
        failed = []

        def lose_terminalization(runtime, **values):
            result = transition(runtime, **values)
            if values["job_id"] == record.job_id and values["state"] is JobState.FAILED:
                failed.append(True)
                raise RuntimeError("Synthetic failure after terminal projection")
            return result

        with patch.object(
            RuntimeService, "transition_job_in_current_transaction", lose_terminalization
        ):
            result = self.post(client, failure, command)
        self.assertEqual(failed, [True])
        self.assertEqual(result.status_code, 200, result.text)
        self.assertFalse(result.json()["resolved"])
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.relevance_projections.read_abandonment(record))
            self.assertEqual(session.runtime.get_job(record.job_id).state, JobState.RUNNING)
        result = self.post(client, failure, command)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertTrue(result.json()["resolved"], result.text)
        self.assert_retired(service, record, failure)

    def test_stale_incident_revision_cannot_dispatch_retirement(self):
        service, _authorization, record, failure = self.frozen()
        client = self.recovery_client(service)
        newer = commands.record_observation(
            self.home,
            replace(
                failure.observation, evidence=(replace(failure.evidence[0], revision="newer"),)
            ),
            storage_provider=self.storage,
            expected_history=self.history,
        )
        self.assertIsNotNone(newer)
        with patch.object(
            service._worker_invoker, "invoke", side_effect=AssertionError("stale revision")
        ):
            result = self.post(client, failure, self.command(failure))
        self.assertEqual(result.status_code, 409, result.text)
        self.assertEqual(self.failure(record), newer)
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])


class SQLiteSelectedWorkerRecoveryTests(SelectedWorkerRecoveryContract, unittest.TestCase):
    setUp = reporting.SQLiteSelectedWorkerReportingTests.setUp


class PostgreSQLSelectedWorkerRecoveryTests(
    SelectedWorkerRecoveryContract, PostgreSQLRestoreFixture
):
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = self.provider(self.history)
