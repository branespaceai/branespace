"""Selected consent commands, actual writer gates and atomic lifecycle consumption."""

import base64
import hashlib
import os
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from psycopg import Error as PostgreSQLError

from branespace.app.services.agents.runs.sequential.preparation.initial import persistence as app
from branespace.app.services.agents.runs.sequential.preparation.session.challenge_initialization import (
    _consume_initial_challenge_in_transaction,
)
from branespace.app.services.agents.runs.sequential.preparation.session.contracts import (
    _delegation_scope_seed_for_consumed_challenge,
)
from branespace.app.services.agents.runs.sequential.preparation.session.lifecycle import (
    _create_zero_move_lifecycle_in_current_transaction,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallenge,
    sequential_run_cli_approval_phrase,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState as State,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    sequential_agent_run_authority_scope,
)
from branespace.kernel.ports.agents.sequential_run_challenges import (
    SequentialRunChallengeCompareAndSetError,
    SequentialRunChallengePersistenceError,
)
from branespace.kernel.ports.agents.sequential_run_challenges import (
    SequentialRunChallengePreparationState as Preparation,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from tests.integration.agents.runs.sequential.admission import test_initial_challenge as fixture
from tests.integration.substrate.persistence import test_conversation_storage as native

CONSUMED_AT = "2026-08-01T12:00:03Z"


class SelectedChallengeContract:
    def initialize_case(self):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        self.provider = replace(self.provider, expected_history=history)
        self.consent = fixture._prepared_fixture(
            Path(self.temp.name) / "consent", resources=self.enterContext(ExitStack())
        )
        self.challenge = self.consent.prepared.challenge
        self.prepare_result = self.consent.prepared.token_custody.prepare_result
        self.app_home = self.consent.app_home

    def prepare(self, challenge=None, *, now=fixture._ISSUED):
        with patch.object(app, "_transaction_utc_timestamp", return_value=now):
            return app.prepare_durable_sequential_run_challenge(
                app_home=self.app_home,
                storage_provider=self.provider,
                challenge=challenge or self.challenge,
                now=fixture._ISSUED,
            )

    def approve(self, *, phrase=None):
        with patch.object(app, "_transaction_utc_timestamp", return_value=fixture._AFTER_APPROVAL):
            return app.apply_cli_sequential_run_challenge_decision_with_receipt(
                app_home=self.app_home,
                storage_provider=self.provider,
                expected=self.challenge,
                prepare_result=self.prepare_result,
                approval_phrase=phrase
                or sequential_run_cli_approval_phrase(self.prepare_result.plan_commitment),
                transitioned_at=fixture._ISSUED,
            )

    def read(self):
        return app.read_durable_sequential_run_challenge(
            app_home=self.app_home,
            storage_provider=replace(
                self.reopen(), expected_history=self.provider.expected_history
            ),
            challenge_id=self.challenge.challenge_id,
        )

    def candidate(self, *, resource=None):
        commitment = hashlib.sha256(os.urandom(32)).hexdigest()
        return SequentialRunSupervisedChallenge(
            {
                **self.challenge.payload,
                "challenge_id": str(uuid4()),
                "invocation_id": str(uuid4()),
                "presenter_nonce": base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("="),
                "plan_commitment": "hmac-sha256:" + commitment,
                "fingerprint": commitment[:16],
                **({} if resource is None else {"physical_resource_lock_id": resource}),
            }
        )

    def consume(self, session, scope, approved):
        initiator = AgentRunInitiator.for_local_operator(command_origin="local.cli")
        binding = self.consent.binding
        seed = _delegation_scope_seed_for_consumed_challenge(
            challenge=approved,
            binding=binding,
            consumed_at=CONSUMED_AT,
            lifetime_seconds=approved.payload["delegation_lifetime_seconds"],
        )
        job, run, delegation = _create_zero_move_lifecycle_in_current_transaction(
            storage=session,
            scope=scope,
            initiator=initiator,
            binding=binding,
            authority_scope=sequential_agent_run_authority_scope(
                initiator=initiator,
                binding=binding,
                plan_commitment=approved.payload["plan_commitment"],
            ),
            seed=seed,
            job_id=str(uuid4()),
            run_id=str(uuid4()),
            delegation_id=str(uuid4()),
        )
        consumed = _consume_initial_challenge_in_transaction(
            scope=scope,
            challenge_store=session.sequential_challenges,
            challenge=approved,
            prepare_result=self.prepare_result,
            delegation=delegation,
            consumed_at=CONSUMED_AT,
            authority=None,
            storage=session,
            connection=None,
            transactions=None,
        )
        return job, run, delegation, consumed

    def test_application_commands_keep_selected_provider_through_readback(self):
        with patch.object(app, "select_core_storage", side_effect=AssertionError("reselection")):
            self.assertEqual(self.prepare().challenge, self.challenge)
            receipt = self.approve()
            self.assertTrue(receipt.applied)
            self.assertIs(receipt.challenge.state, State.APPROVED)
            self.assertEqual(self.read(), receipt.challenge)
        # A different home held the fixture's original prepared row. Selected
        # commands must neither approve it nor use it as their strict readback.
        original = app.read_durable_sequential_run_challenge(
            app_home=self.app_home,
            challenge_id=self.challenge.challenge_id,
        )
        self.assertEqual(original, self.challenge)

    def test_database_clock_requires_exact_writer_scope(self):
        before = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.provider.session() as session:
            with session.transaction() as scope:
                timestamp = session.transaction_utc_timestamp(scope)
                session.require_participants(scope)
            with self.assertRaises(TransactionScopeError):
                session.transaction_utc_timestamp(scope)
        after = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertLessEqual(before, timestamp)
        self.assertLessEqual(timestamp, after)

    def test_wrong_phrase_invalidates_and_allows_a_fresh_ceremony(self):
        self.prepare()
        receipt = self.approve(phrase="not the exact confirmation")
        self.assertIs(receipt.challenge.state, State.INVALIDATED)
        self.assertEqual(self.read(), receipt.challenge)
        next_challenge = self.candidate()
        self.assertIs(self.prepare(next_challenge).state, Preparation.PREPARED)

    def test_competing_application_approval_has_one_winner(self):
        self.prepare()
        with (
            patch.object(app, "_transaction_utc_timestamp", return_value=fixture._AFTER_APPROVAL),
            ThreadPoolExecutor(max_workers=2) as workers,
        ):
            results = tuple(workers.map(lambda _: self.approve(), range(2)))
        self.assertEqual(sorted(item.applied for item in results), [False, True])
        self.assertEqual(results[0].challenge, results[1].challenge)
        self.assertEqual(self.read(), results[0].challenge)

    def test_expiry_uses_clock_after_writer_admission(self):
        self.prepare()
        observed = []

        def expire(session, scope):
            session.require_participants(scope)
            observed.append(True)
            return fixture._EXPIRES

        with patch.object(app, "_transaction_utc_timestamp", side_effect=expire):
            receipt = app.apply_cli_sequential_run_challenge_decision_with_receipt(
                app_home=self.app_home,
                storage_provider=self.provider,
                expected=self.challenge,
                prepare_result=self.prepare_result,
                approval_phrase=sequential_run_cli_approval_phrase(
                    self.prepare_result.plan_commitment
                ),
                transitioned_at=fixture._ISSUED,
            )
        self.assertEqual(observed, [True])
        self.assertFalse(receipt.applied)
        self.assertIs(receipt.challenge.state, State.EXPIRED)
        self.assertEqual(self.read(), receipt.challenge)

    def test_lost_commit_acknowledgement_is_unknown_without_retrying_approval(self):
        self.prepare()
        phase = type(self.provider).phase_session

        @contextmanager
        def lose_commit(provider, **options):
            with phase(provider, **options) as owner:
                transaction = type(owner).admitted_transaction

                @contextmanager
                def unacknowledged(owner, **values):
                    with transaction(owner, **values) as result:
                        yield result
                    raise TransactionCommitOutcomeUnknownError("synthetic commit acknowledgement")

                with patch.object(type(owner), "admitted_transaction", new=unacknowledged):
                    yield owner

        with (
            patch.object(type(self.provider), "phase_session", new=lose_commit),
            self.assertRaises(app.SequentialRunInitialChallengePersistenceOutcomeUnknownError),
        ):
            self.approve()
        self.assertIs(self.read().state, State.APPROVED)
        self.assertFalse(self.approve().applied)

    def test_postcommit_session_cleanup_failure_is_unknown(self):
        self.prepare()
        provider = self.provider

        class FailingCleanup:
            @contextmanager
            def phase_session(inner, **options):
                with provider.phase_session(**options) as owner:
                    yield owner
                raise OSError("synthetic cleanup failure")

        self.provider = FailingCleanup()
        with self.assertRaises(app.SequentialRunInitialChallengePersistenceOutcomeUnknownError):
            self.approve()
        self.provider = provider
        self.assertIs(self.read().state, State.APPROVED)

    def test_approved_challenge_consumes_with_canonical_zero_move_lifecycle(self):
        self.prepare()
        approved = self.approve().challenge
        with self.provider.session() as session, session.transaction() as scope:
            job, run, delegation, consumed = self.consume(session, scope, approved)
        self.assertEqual(self.read(), consumed)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.get_job(job.id), job)
            self.assertEqual(reader.runtime.get_run(run.id), run)
            self.assertEqual(
                reader.sequential_delegations.get(delegation.delegation_id), delegation
            )
            self.assertEqual(reader.runtime.list_moves_for_run(run.id), ())
            events = reader.events.list_events_by_type(
                event_types=(
                    "kernel.job.created",
                    "kernel.job.state_changed",
                    "kernel.run.created",
                    "kernel.run.state_changed",
                )
            )
            self.assertEqual(len(events), 4)

    def test_consumption_cas_loss_rolls_back_all_lifecycle_participants(self):
        self.prepare()
        approved = self.approve().challenge
        with self.provider.session() as session:
            before = session.events.list_events()
            with (
                patch.object(
                    session.sequential_challenges,
                    "compare_and_set",
                    side_effect=SequentialRunChallengeCompareAndSetError,
                ),
                self.assertRaises(SequentialRunChallengeCompareAndSetError),
                session.transaction() as scope,
            ):
                self.consume(session, scope, approved)
            self.assertEqual(session.events.list_events(), before)
            for table in ("jobs", "runs", "agent_run_sequential_delegations"):
                row = session._connection.execute(
                    f"SELECT count(*) AS count FROM {table}"
                ).fetchone()
                self.assertEqual(row["count"], 0)
        self.assertEqual(self.read(), approved)

    def test_unbound_consumption_and_immutable_mutation_are_native_errors(self):
        self.prepare()
        self.approve()
        with self.provider.session() as session:
            for sql in (
                "UPDATE agent_run_sequential_supervised_challenges SET authority_scope='foreign'",
                "UPDATE agent_run_sequential_supervised_challenges SET state='consumed', "
                "state_changed_at='2026-08-01T12:00:03Z', consumed_at='2026-08-01T12:00:03Z', "
                "job_id='00000000-0000-4000-8000-000000000201', run_id='00000000-0000-4000-8000-000000000202', "
                "delegation_id='00000000-0000-4000-8000-000000000203'",
            ):
                with (
                    self.assertRaises((sqlite3.IntegrityError, PostgreSQLError)),
                    session.transaction(),
                ):
                    session._connection.execute(sql)
        self.assertIs(self.read().state, State.APPROVED)

    def insert_direct(self, challenge):
        with self.provider.session() as session, session.transaction():
            self.raw_direct(session._connection, challenge)

    def raw_direct(self, connection, challenge):
        from branespace.data_layer.postgresql.computer.records import _CHALLENGE_COLUMNS

        placeholder = "?" if isinstance(connection, sqlite3.Connection) else "%s"
        connection.execute(
            "INSERT INTO computer_supervised_challenges ("
            + ",".join(_CHALLENGE_COLUMNS)
            + ") VALUES ("
            + ",".join([placeholder] * len(_CHALLENGE_COLUMNS))
            + ")",
            tuple(challenge.to_payload()[key] for key in _CHALLENGE_COLUMNS),
        )

    def direct(self, challenge_id):
        from branespace.data_layer.postgresql.computer.records import (
            PostgreSQLComputerAdmissionReader,
        )
        from branespace.data_layer.sqlite.computer_executions.store import (
            SQLiteComputerExecutionStore,
        )

        with self.provider.session(readonly=True) as session:
            if isinstance(session._connection, sqlite3.Connection):
                return SQLiteComputerExecutionStore(
                    session._connection, transactions=session.transactions
                ).get_challenge(challenge_id)
            return PostgreSQLComputerAdmissionReader(session._connection).get_challenge(
                challenge_id
            )

    def test_preparing_sequential_replaces_direct_prepared_tuple(self):
        direct = fixture._direct_candidate(self.challenge, value=7001, issued_at=fixture._ISSUED)
        self.insert_direct(direct)
        self.assertIs(self.prepare(now=fixture._AFTER_APPROVAL).state, Preparation.PREPARED)
        replaced = self.direct(direct.challenge_id)
        self.assertEqual(replaced.state.value, "invalidated")
        self.assertEqual(replaced.invalidation_code.value, "replaced")

    def active_identity(self):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return session.sequential_challenges.active_identity_for_tuple(
                authority_scope=self.challenge.payload["authority_scope"],
                physical_resource_lock_id=self.challenge.payload["physical_resource_lock_id"],
            )

    def test_shared_identity_reader_follows_direct_then_sequential_replacement(self):
        self.assertIsNone(self.active_identity())
        direct = fixture._direct_candidate(self.challenge, value=7003, issued_at=fixture._ISSUED)
        self.insert_direct(direct)
        self.assertEqual(self.active_identity(), ("direct", direct.challenge_id))
        self.prepare()
        self.assertEqual(self.active_identity(), ("sequential", self.challenge.challenge_id))
        self.approve()
        self.assertEqual(self.active_identity(), ("sequential", self.challenge.challenge_id))

    def test_shared_identity_reader_rejects_ambiguous_cross_profile_tuple(self):
        self.prepare()
        direct = fixture._direct_candidate(self.challenge, value=7004, issued_at=fixture._ISSUED)
        with self.corruption_connection() as connection:
            native = not isinstance(connection, sqlite3.Connection)
            # Both admissions reject this overlap. Restore the exact insert
            # guard after corrupting only this disposable database for readback.
            if native:
                connection.execute(
                    "ALTER TABLE computer_supervised_challenges DISABLE TRIGGER direct_challenge_insert_guard"
                )
            else:
                trigger = connection.execute(
                    "SELECT sql FROM sqlite_schema WHERE type = 'trigger' "
                    "AND name = 'computer_supervised_challenges_cross_profile_insert'"
                ).fetchone()["sql"]
                connection.execute(
                    "DROP TRIGGER computer_supervised_challenges_cross_profile_insert"
                )
            self.raw_direct(connection, direct)
            if native:
                connection.execute(
                    "ALTER TABLE computer_supervised_challenges ENABLE TRIGGER direct_challenge_insert_guard"
                )
            else:
                connection.execute(trigger)
        with self.assertRaises(SequentialRunChallengePersistenceError):
            self.active_identity()

    @contextmanager
    def corruption_connection(self):
        # Corrupt only this disposable fixture through its maintenance credentials;
        # ordinary runtime owners correctly prohibit dropping their own guards.
        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.sqlite.database.manager import connect_existing_database

        if hasattr(self, "path"):
            with closing(connect_existing_database(self.path)) as connection, connection:
                connection.execute("BEGIN IMMEDIATE")
                yield connection
        else:
            with open_connection(self.destination) as connection, connection.transaction():
                yield connection

    def test_preparing_new_challenge_expires_stale_direct_tuple(self):
        direct = fixture._direct_candidate(
            self.challenge, value=7002, issued_at="2026-08-01T11:00:00Z"
        )
        self.insert_direct(direct)
        self.assertIs(self.prepare().state, Preparation.PREPARED)
        self.assertEqual(self.direct(direct.challenge_id).state.value, "expired")

    def test_approved_tuple_refuses_second_preparation(self):
        self.prepare()
        approved = self.approve().challenge
        self.assertIs(
            self.prepare(self.candidate(), now=fixture._AFTER_APPROVAL).state,
            Preparation.APPROVED_EXISTS,
        )
        self.assertEqual(self.read(), approved)

    def test_admitted_empty_inventory_and_existing_approval_are_distinguished(self):
        with (
            self.provider.phase_session(expected_history=self.provider.expected_history) as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            prepared = session.sequential_challenges.prepare(
                scope=scope,
                challenge=self.challenge,
                now=fixture._ISSUED,
            )
        self.assertEqual(prepared.state.value, "prepared")
        self.assertEqual(self.read(), prepared.challenge)
        self.approve()
        with (
            self.provider.phase_session(expected_history=self.provider.expected_history) as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            refused = session.sequential_challenges.prepare(
                scope=scope,
                challenge=self.candidate(),
                now=fixture._AFTER_APPROVAL,
            )
        self.assertEqual(refused.state.value, "approved_exists")
        self.assertIsNone(refused.challenge)

    def test_lost_scope_does_not_mutate_consent(self):
        with self.provider.session() as session:
            with session.transaction() as scope:
                pass
            with self.assertRaises(TransactionScopeError):
                session.sequential_challenges.prepare(
                    scope=scope, challenge=self.challenge, now=fixture._ISSUED
                )
        self.assertIsNone(self.read())

    def test_shared_active_cap_counts_both_profiles_and_rejects_raw_overflow(self):
        with self.provider.session() as session, session.transaction() as scope:
            session.sequential_challenges.prepare(
                scope=scope, challenge=self.challenge, now=fixture._ISSUED
            )
            for index in range(255):
                direct = replace(
                    fixture._direct_candidate(
                        self.challenge, value=8000 + index, issued_at=fixture._ISSUED
                    ),
                    physical_resource_lock_id="sha256:"
                    + hashlib.sha256(str(index).encode()).hexdigest(),
                )
                self.raw_direct(session._connection, direct)
        candidate = self.candidate(resource="sha256:" + "f" * 64)
        self.assertIs(self.prepare(candidate).state, Preparation.ACTIVE_LIMIT_REACHED)
        with (
            self.provider.session() as session,
            self.assertRaises((sqlite3.IntegrityError, PostgreSQLError)),
            session.transaction(),
        ):
            self.raw_direct(
                session._connection,
                replace(
                    direct,
                    challenge_id=str(uuid4()),
                    physical_resource_lock_id="sha256:" + "e" * 64,
                ),
            )
        self.assertEqual(self.read(), self.challenge)

    def test_prepared_replacement_is_atomic_and_retains_prior_disposition(self):
        self.prepare()
        candidate = self.candidate()
        self.assertIs(
            self.prepare(candidate, now=fixture._AFTER_APPROVAL).state, Preparation.PREPARED
        )
        old = self.read()
        self.assertIs(old.state, State.INVALIDATED)
        self.assertEqual(old.payload["invalidation_code"], "replaced")
        with self.reopen().session(readonly=True) as reader:
            self.assertEqual(reader.sequential_challenges.get(candidate.challenge_id), candidate)

    def test_one_use_identity_cannot_be_reused_for_another_challenge(self):
        self.prepare()
        for field in ("invocation_id", "presenter_nonce", "plan_commitment"):
            payload = dict(self.candidate().payload)
            payload[field] = self.challenge.payload[field]
            if field == "plan_commitment":
                payload["fingerprint"] = self.challenge.payload["fingerprint"]
            candidate = SequentialRunSupervisedChallenge(payload)
            with self.assertRaises(app.SequentialRunInitialChallengePersistenceUnavailableError):
                self.prepare(candidate)
        self.assertEqual(self.read(), self.challenge)

    def test_response_construction_family_keeps_exact_typed_display_through_expiry(self):
        from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
            SequentialRunResponseConstructionSupervisedChallenge,
        )
        from tests.integration.agents.runs.response_construction.preparation.test_challenge_store import (
            _EXPIRES,
            _ISSUED,
            _one_stage_display,
            _v2_challenge,
        )

        challenge = _v2_challenge(display=_one_stage_display())
        with self.provider.session() as session, session.transaction() as scope:
            result = session.sequential_challenges.prepare(
                scope=scope, challenge=challenge, now=_ISSUED
            )
        self.assertEqual(result.challenge, challenge)
        with self.reopen().session() as reader:
            readback = reader.sequential_challenges.get(challenge.challenge_id)
            self.assertIs(type(readback), SequentialRunResponseConstructionSupervisedChallenge)
            self.assertEqual(readback, challenge)
            with reader.transaction() as scope:
                expired = reader.sequential_challenges.access(
                    scope=scope, challenge_id=challenge.challenge_id, now=_EXPIRES
                )
            self.assertIs(expired.state, State.EXPIRED)
            self.assertEqual(
                expired.payload["response_construction"], challenge.payload["response_construction"]
            )

    def test_verified_web_decision_requires_exact_packet_and_has_one_cas(self):
        from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
            SequentialRunApprovalDecisionValue,
        )
        from tests.unit.agents.run_contracts.test_sequential_run_verified_web_transition import (
            _web_fixture,
        )

        prepared, challenge = _web_fixture()
        with self.provider.session() as session, session.transaction() as scope:
            session.sequential_challenges.prepare(
                scope=scope, challenge=challenge, now=challenge.payload["issued_at"]
            )
        with patch.object(
            app, "_transaction_utc_timestamp", return_value=challenge.payload["issued_at"]
        ):
            with self.assertRaises(app.SequentialRunInitialChallengePersistenceUnavailableError):
                app.apply_verified_web_sequential_run_challenge_decision_with_receipt(
                    app_home=self.app_home,
                    storage_provider=self.provider,
                    expected=challenge,
                    prepare_result=self.prepare_result,
                    decision=SequentialRunApprovalDecisionValue.APPROVE,
                    transitioned_at=challenge.payload["issued_at"],
                )
            receipt = app.apply_verified_web_sequential_run_challenge_decision_with_receipt(
                app_home=self.app_home,
                storage_provider=self.provider,
                expected=challenge,
                prepare_result=prepared,
                decision=SequentialRunApprovalDecisionValue.APPROVE,
                transitioned_at=challenge.payload["issued_at"],
            )
        self.assertTrue(receipt.applied)
        self.assertIs(receipt.challenge.state, State.APPROVED)

    def test_http_origin_can_retain_its_controlling_tty_presenter(self):
        from tests.unit.agents.run_contracts.test_sequential_run_verified_web_transition import (
            _http_cli_presenter_fixture,
        )

        prepared, challenge = _http_cli_presenter_fixture()
        with self.provider.session() as session, session.transaction() as scope:
            session.sequential_challenges.prepare(
                scope=scope,
                challenge=challenge,
                now=challenge.payload["issued_at"],
            )
        with patch.object(
            app, "_transaction_utc_timestamp", return_value=challenge.payload["issued_at"]
        ):
            receipt = app.apply_cli_sequential_run_challenge_decision_with_receipt(
                app_home=self.app_home,
                storage_provider=self.provider,
                expected=challenge,
                prepare_result=prepared,
                approval_phrase=sequential_run_cli_approval_phrase(prepared.plan_commitment),
                transitioned_at=challenge.payload["issued_at"],
            )
        self.assertTrue(receipt.applied)
        self.assertIs(receipt.challenge.state, State.APPROVED)


class SQLiteSelectedChallengeTests(SelectedChallengeContract, unittest.TestCase):
    def test_standalone_approval_retains_owner_through_receipt_and_preserves_it_on_close_failure(
        self,
    ):
        from branespace.app.runtime.storage.selection import select_core_storage
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        selected = select_core_storage(self.app_home)
        closed = []

        def close():
            selected.close()
            closed.append(True)
            raise CoreStorageUnavailable("private native cleanup detail")

        owned = replace(selected, _services=replace(selected._services, close=close))
        read = app.read_durable_sequential_run_challenge

        phase = type(selected.conversation_storage()).phase_session
        phases = []

        def confirm(provider, **arguments):
            self.assertEqual(closed, [])
            self.assertIs(provider, selected.conversation_storage())
            phases.append(provider)
            return phase(provider, **arguments)

        with (
            patch.object(app, "select_core_storage", return_value=owned) as choose,
            patch.object(type(selected.conversation_storage()), "phase_session", new=confirm),
            patch.object(app, "read_durable_sequential_run_challenge", side_effect=AssertionError),
            patch.object(app, "_transaction_utc_timestamp", return_value=fixture._AFTER_APPROVAL),
            self.assertLogs("branespace.app.runtime.storage.selection", level="WARNING") as logs,
        ):
            receipt = app.apply_cli_sequential_run_challenge_decision_with_receipt(
                app_home=self.app_home,
                expected=self.challenge,
                prepare_result=self.prepare_result,
                approval_phrase=sequential_run_cli_approval_phrase(
                    self.prepare_result.plan_commitment
                ),
                transitioned_at=fixture._ISSUED,
            )
        self.assertTrue(receipt.applied)
        self.assertIs(receipt.challenge.state, State.APPROVED)
        choose.assert_called_once_with(self.app_home.resolve())
        self.assertEqual(len(phases), 1)
        self.assertEqual(closed, [True])
        self.assertNotIn("private native", " ".join(logs.output))
        self.assertEqual(
            read(app_home=self.app_home, challenge_id=self.challenge.challenge_id),
            receipt.challenge,
        )

    def setUp(self):
        native.SQLiteConversationStorageTests.setUp(self)
        self.initialize_case()

    reopen = native.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL not supplied",
)
class PostgreSQLSelectedChallengeTests(SelectedChallengeContract, unittest.TestCase):
    def setUp(self):
        native.PostgreSQLConversationStorageTests.setUp(self)
        self.initialize_case()

    reopen = native.PostgreSQLConversationStorageTests.reopen

    def test_implicit_sqlite_currentness_never_runs_on_native_connection(self):
        self.prepare()
        with (
            patch.object(app, "_transaction_utc_timestamp", return_value=fixture._AFTER_APPROVAL),
            self.assertRaises(app.SequentialRunInitialChallengePersistenceUnavailableError),
        ):
            app.apply_implicit_per_operation_sequential_run_challenge_approval_with_receipt(
                app_home=self.app_home,
                storage_provider=self.provider,
                expected=self.challenge,
                prepare_result=self.prepare_result,
                authority_revalidator=lambda _: self.fail(
                    "unported callback reached native database"
                ),
            )
        self.assertEqual(self.read(), self.challenge)

    def test_native_cross_profile_race_at_repeatable_read_cannot_admit_both(self):
        from threading import Barrier

        from branespace.data_layer.common.sequential.challenge_records import (
            CHALLENGE_COLUMNS_SQL,
            payload_values,
        )
        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.sequential.challenges import placeholders

        ready = Barrier(2)
        direct = fixture._direct_candidate(self.challenge, value=9100, issued_at=fixture._ISSUED)

        def insert(index):
            with open_connection(self.destination) as connection:
                connection.execute("BEGIN ISOLATION LEVEL REPEATABLE READ")
                # Establish both pre-insert snapshots before either guard runs.
                connection.execute("SELECT event_head FROM core_write_serialization").fetchone()
                ready.wait(timeout=5)
                try:
                    if index:
                        self.raw_direct(connection, direct)
                    else:
                        connection.execute(
                            "INSERT INTO agent_run_sequential_supervised_challenges ("
                            + CHALLENGE_COLUMNS_SQL
                            + ") VALUES ("
                            + placeholders()
                            + ")",
                            payload_values(self.challenge.payload),
                        )
                    connection.execute("COMMIT")
                    return True
                except PostgreSQLError:
                    connection.execute("ROLLBACK")
                    return False

        with ThreadPoolExecutor(max_workers=2) as workers:
            results = tuple(workers.map(insert, range(2)))
        self.assertEqual(sorted(results), [False, True])
        self.assertEqual(
            sum(item is not None for item in (self.read(), self.direct(direct.challenge_id))), 1
        )
