"""Populated sequential metadata survives actual native same-deployment restore."""

import tempfile
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.preparation.initial import (
    persistence as consent_app,
)
from branespace.data_layer.postgresql.database.native_tools import prepare_replacement
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    sequential_run_cli_approval_phrase,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegationTerminalReason,
    close_sequential_run_delegation,
)
from branespace.kernel.domain.extensions.runtime import JobState, MoveState, RunState
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.integration.agents.runs.sequential.admission import (
    test_initial_challenge as consent_fixture,
)
from tests.integration.agents.runs.sequential.storage.test_challenges import (
    SelectedChallengeContract,
)
from tests.integration.substrate.restore.native import fixture, test_native_tools


class PostgreSQLSequentialRestoreTests(fixture.PostgreSQLRestoreFixture):
    prepare = test_native_tools.PostgreSQLNativeToolsTests.prepare
    export = test_native_tools.PostgreSQLNativeToolsTests.export

    def test_completed_lifecycle_prefix_and_delegation_roundtrip_without_new_work(self):
        history, namespace, departed, path, tools = self.prepare()
        directory = self.enterContext(tempfile.TemporaryDirectory())
        consent = consent_fixture._prepared_fixture(
            Path(directory), resources=self.enterContext(ExitStack())
        )
        challenge = consent.prepared.challenge
        prepared = consent.prepared.token_custody.prepare_result
        provider = self.provider(history, operator=True)
        with patch.object(
            consent_app, "_transaction_utc_timestamp", return_value=consent_fixture._ISSUED
        ):
            consent_app.prepare_durable_sequential_run_challenge(
                app_home=consent.app_home,
                storage_provider=provider,
                challenge=challenge,
                now=consent_fixture._ISSUED,
            )
        with patch.object(
            consent_app, "_transaction_utc_timestamp", return_value=consent_fixture._AFTER_APPROVAL
        ):
            approved = consent_app.apply_cli_sequential_run_challenge_decision(
                app_home=consent.app_home,
                storage_provider=provider,
                expected=challenge,
                prepare_result=prepared,
                approval_phrase=sequential_run_cli_approval_phrase(prepared.plan_commitment),
                transitioned_at=consent_fixture._AFTER_APPROVAL,
            )
        with provider.session() as session:
            with session.transaction() as scope:
                job, run, initial, consumed = SelectedChallengeContract.consume(
                    SimpleNamespace(consent=consent, prepare_result=prepared),
                    session,
                    scope,
                    approved,
                )
            runtime = RuntimeService(
                runtime=session.runtime, events=session.events, transactions=session.transactions
            )
            move = runtime.create_move(
                run_id=run.id, move_type="model", payload={}, actor_id="fixture"
            )
            runtime.transition_move(move_id=move.id, state=MoveState.RUNNING, actor_id="fixture")
            completed = runtime.transition_move(
                move_id=move.id, state=MoveState.COMPLETED, actor_id="fixture"
            )
            closed = close_sequential_run_delegation(
                initial,
                terminal_reason=SequentialRunDelegationTerminalReason.RUN_COMPLETED,
                transitioned_at="2026-08-01T12:00:03Z",
            )
            with session.transaction() as scope:
                session.sequential_delegations.compare_and_set(
                    scope=scope,
                    expected_revision=1,
                    expected_state=initial.state,
                    replacement=closed,
                )
                terminal_run = runtime.transition_run_in_current_transaction(
                    scope=scope, run_id=run.id, state=RunState.COMPLETED, actor_id="fixture"
                )
                terminal_job = runtime.transition_job_in_current_transaction(
                    scope=scope, job_id=job.id, state=JobState.COMPLETED, actor_id="fixture"
                )
            prefix = session.sequential_delegations.get_move_prefix(run.id)
        artifact = self.export(history, namespace, departed, path, tools)
        transition = replace(
            self.transition(history, departed),
            backup_digest=artifact.archive_digest,
            fingerprint_digest=artifact.fingerprint.digest,
        )
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            with prepare_replacement(
                lease, tools, self.operator, path, artifact.archive_digest, artifact.fingerprint
            ) as prepared:
                self.assertEqual(prepared.replace(), artifact.fingerprint)
            with lease.transaction() as (_, scope):
                current = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, current)
        with self.provider(current).session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.sequential_challenges.get(challenge.challenge_id), consumed)
            self.assertEqual(reader.runtime.get_job(job.id), terminal_job)
            self.assertEqual(reader.runtime.get_run(run.id), terminal_run)
            self.assertEqual(reader.runtime.list_moves_for_run(run.id), (completed,))
            self.assertEqual(reader.sequential_delegations.get(initial.delegation_id), closed)
            self.assertEqual(reader.sequential_delegations.get_move_prefix(run.id), prefix)
