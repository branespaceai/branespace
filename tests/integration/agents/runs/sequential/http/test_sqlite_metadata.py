from __future__ import annotations

import hashlib
import tempfile
import unittest
from contextlib import ExitStack, closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SequentialHttpCancellationCommand,
    SequentialHttpCancellationDurablePreflightState,
    SequentialHttpStartCommand,
)
from branespace.app.services.agents.runs.sequential.http.commands.metadata import (
    SequentialHttpDurableMetadataState,
    SequentialHttpMetadataReadPurpose,
)
from branespace.app.services.agents.runs.sequential.http.commands.metadata_classification import (
    _cancellation_lifecycle_state,
    _classified_lifecycle,
)
from branespace.app.services.agents.runs.sequential.preparation.session.fixture_initialization import (
    _initialize_sequential_agent_session_for_test_fixture,
)
from branespace.app.services.agents.runs.sequential.preparation.session.initialization import (
    SequentialRunDelegationScopeSeed,
)
from branespace.data_layer.sqlite.agents.challenges.records import (
    CHALLENGE_COLUMNS_SQL,
    payload_values,
    placeholders,
)
from branespace.data_layer.sqlite.agents.delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpCancelIdempotencyInput,
    SequentialHttpStartIdempotencyInput,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunChallengePacket,
    SequentialRunChallengeToken,
    SequentialRunDisplayedPlan,
    SequentialRunPrepareRequest,
    SequentialRunSupervisedChallenge,
    SequentialRunSupervisedChallengeInvalidationCode,
    SequentialRunSupervisedChallengeState,
    build_sequential_run_prepare_result,
    expire_sequential_run_challenge,
    invalidate_sequential_run_challenge,
    new_prepared_sequential_run_challenge,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
    SequentialRunDelegationState,
    expire_sequential_run_delegation_at_access,
    revoke_sequential_run_delegation,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    sequential_agent_run_authority_scope,
)
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    ComputerResourceDescriptor,
)
from tests.integration.agents.runs.sequential.admission.test_initial_challenge import (
    _prepared_fixture,
)
from tests.support.agents.storage_inspection.commands import (
    SQLiteSequentialHttpDurableMetadataAdapter,
)
from tests.support.computer.resources.descriptors import _declaration, _descriptor

_APPROVED_AT = "2026-08-01T12:00:01Z"
_CONSUMED_AT = "2026-08-01T12:00:02Z"
_DELEGATION_EXPIRES_AT = "2026-08-01T12:10:02Z"
_READ_AT = "2026-08-01T12:00:03Z"
_AFTER_CHALLENGE_EXPIRY = "2026-08-01T12:05:01Z"


class SequentialHttpSQLiteMetadataTests(unittest.TestCase):
    def test_start_preflight_authenticates_prepared_approved_and_consumed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as resources:
            fixture = _prepared_fixture(Path(temporary), resources=resources)
            prepared, packet = _http_prepared_challenge(fixture)
            prepared_adapter = SQLiteSequentialHttpDurableMetadataAdapter(app_home=fixture.app_home)

            prepared_input = prepared_adapter.preflight_start(
                SequentialHttpStartCommand(challenge_packet=packet),
                verified_authority_scope=prepared.payload["authority_scope"],
                idempotency_key="prepared-start-key",
            )
            approved = _replace_challenge_state(
                fixture.app_home,
                prepared,
                state=SequentialRunSupervisedChallengeState.APPROVED,
            )
            approved_input = prepared_adapter.preflight_start(
                SequentialHttpStartCommand(challenge_packet=packet),
                verified_authority_scope=approved.payload["authority_scope"],
                idempotency_key="approved-start-key",
            )

            arranged = _http_running_lifecycle(Path(temporary) / "consumed", resources=resources)
            consumed_input = SQLiteSequentialHttpDurableMetadataAdapter(
                app_home=arranged.app_home
            ).preflight_start(
                arranged.start_command,
                verified_authority_scope=arranged.authority_scope,
                idempotency_key="consumed-start-key",
            )

            self.assertEqual(prepared_input, _start_input(prepared))
            self.assertEqual(approved_input, _start_input(approved))
            self.assertEqual(consumed_input, _start_input(arranged.challenge))

    def test_start_preflight_authenticates_expired_and_invalidated_challenges(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as resources:
            expired_fixture = _prepared_fixture(Path(temporary) / "expired", resources=resources)
            expired_prepared, expired_packet = _http_prepared_challenge(expired_fixture)
            expired = expire_sequential_run_challenge(
                expired_prepared,
                transitioned_at=_AFTER_CHALLENGE_EXPIRY,
            )
            _persist_replacement_challenge(
                expired_fixture.app_home,
                expired_prepared,
                expired,
            )
            invalidated_fixture = _prepared_fixture(
                Path(temporary) / "invalidated", resources=resources
            )
            invalidated_prepared, invalidated_packet = _http_prepared_challenge(invalidated_fixture)
            invalidated = invalidate_sequential_run_challenge(
                invalidated_prepared,
                invalidation_code=(
                    SequentialRunSupervisedChallengeInvalidationCode.GENERATION_CHANGED
                ),
                transitioned_at=_READ_AT,
            )
            _persist_replacement_challenge(
                invalidated_fixture.app_home,
                invalidated_prepared,
                invalidated,
            )

            expired_input = SQLiteSequentialHttpDurableMetadataAdapter(
                app_home=expired_fixture.app_home
            ).preflight_start(
                SequentialHttpStartCommand(challenge_packet=expired_packet),
                verified_authority_scope=expired.payload["authority_scope"],
                idempotency_key="expired-start-key",
            )
            invalidated_input = SQLiteSequentialHttpDurableMetadataAdapter(
                app_home=invalidated_fixture.app_home
            ).preflight_start(
                SequentialHttpStartCommand(challenge_packet=invalidated_packet),
                verified_authority_scope=invalidated.payload["authority_scope"],
                idempotency_key="invalidated-start-key",
            )

            self.assertEqual(expired_input, _start_input(expired))
            self.assertEqual(invalidated_input, _start_input(invalidated))

    def test_start_preflight_rejects_idempotency_token_namespace_before_database(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as resources:
            fixture = _prepared_fixture(Path(temporary), resources=resources)
            challenge, packet = _http_prepared_challenge(fixture)
            command = SequentialHttpStartCommand(challenge_packet=packet)
            adapter = SQLiteSequentialHttpDurableMetadataAdapter(app_home=fixture.app_home)
            token = packet.challenge_token.to_transport_value()

            with patch(
                "branespace.data_layer.sqlite.agents.delegations.http_metadata."
                "SQLiteSequentialHttpMetadataReader.read_challenge"
            ) as read_challenge:
                with self.assertRaises(ValueError):
                    adapter.preflight_start(
                        command,
                        verified_authority_scope=challenge.payload["authority_scope"],
                        idempotency_key=token,
                    )
                with self.assertRaises(ValueError):
                    adapter.preflight_start(
                        command,
                        verified_authority_scope=challenge.payload["authority_scope"],
                        idempotency_key="AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
                    )

            read_challenge.assert_not_called()

    def test_start_preflight_rejects_substituted_token_request_and_descriptor(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as resources:
            fixture = _prepared_fixture(Path(temporary), resources=resources)
            challenge, packet = _http_prepared_challenge(fixture)
            adapter = SQLiteSequentialHttpDurableMetadataAdapter(app_home=fixture.app_home)
            authority_scope = challenge.payload["authority_scope"]
            substituted_token = _packet_with(
                packet,
                challenge_token=SequentialRunChallengeToken.from_transport_value(
                    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
                ),
            )
            request_payload = dict(packet.prepare_request.payload)
            request_payload["request"] = {
                "schema_version": 1,
                "goal": [{"type": "text", "text": "SUBSTITUTED_REQUEST"}],
            }
            substituted_request = _packet_with(
                packet,
                prepare_request=SequentialRunPrepareRequest(request_payload),
            )
            substituted_descriptor = _packet_with(
                packet,
                safe_computer_resource_descriptor=_descriptor(
                    declaration=_declaration(display_label="Substituted computer"),
                    resource_reference=packet.safe_computer_resource_descriptor.resource_reference,
                ),
            )

            for index, substituted in enumerate(
                (substituted_token, substituted_request, substituted_descriptor),
                start=1,
            ):
                with self.subTest(index=index), self.assertRaises(ValueError):
                    adapter.preflight_start(
                        SequentialHttpStartCommand(challenge_packet=substituted),
                        verified_authority_scope=authority_scope,
                        idempotency_key=f"substitution-key-{index}",
                    )

    def test_start_preflight_wrong_identity_or_authority_fails_without_writes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as resources:
            fixture = _prepared_fixture(Path(temporary), resources=resources)
            challenge, packet = _http_prepared_challenge(fixture)
            adapter = SQLiteSequentialHttpDurableMetadataAdapter(app_home=fixture.app_home)
            wrong_identity = _packet_with(
                packet,
                challenge_id="00000000-0000-4000-8000-000000000999",
            )
            before = _sha256(database_path(fixture.app_home))

            with self.assertRaises(RuntimeError):
                adapter.preflight_start(
                    SequentialHttpStartCommand(challenge_packet=wrong_identity),
                    verified_authority_scope=challenge.payload["authority_scope"],
                    idempotency_key="wrong-identity-key",
                )
            with self.assertRaises(ValueError):
                adapter.preflight_start(
                    SequentialHttpStartCommand(challenge_packet=packet),
                    verified_authority_scope="app_home:/foreign",
                    idempotency_key="wrong-authority-key",
                )

            self.assertEqual(before, _sha256(database_path(fixture.app_home)))

    def test_start_preflight_rejects_a_non_http_durable_origin(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as resources:
            fixture = _prepared_fixture(Path(temporary), resources=resources)
            challenge = fixture.prepared.challenge
            packet = fixture.prepared.token_custody.prepare_result.challenge_packet
            adapter = SQLiteSequentialHttpDurableMetadataAdapter(app_home=fixture.app_home)

            with self.assertRaises(ValueError):
                adapter.preflight_start(
                    SequentialHttpStartCommand(challenge_packet=packet),
                    verified_authority_scope=challenge.payload["authority_scope"],
                    idempotency_key="cross-origin-start-key",
                )

    def test_start_preflight_uses_one_challenge_only_readonly_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as resources:
            fixture = _prepared_fixture(Path(temporary), resources=resources)
            challenge, packet = _http_prepared_challenge(fixture)
            statements: list[str] = []

            def traced_connection(path: Path):
                connection = connect_readonly_database(path)
                connection.set_trace_callback(statements.append)
                return connection

            adapter = SQLiteSequentialHttpDurableMetadataAdapter(app_home=fixture.app_home)
            before = _sha256(database_path(fixture.app_home))
            with patch(
                "branespace.data_layer.sqlite.agents.delegations.http_metadata."
                "connect_readonly_database",
                side_effect=traced_connection,
            ):
                result = adapter.preflight_start(
                    SequentialHttpStartCommand(challenge_packet=packet),
                    verified_authority_scope=challenge.payload["authority_scope"],
                    idempotency_key="snapshot-start-key",
                )
            after = _sha256(database_path(fixture.app_home))

            normalized = tuple(" ".join(statement.upper().split()) for statement in statements)
            self.assertEqual(normalized.count("BEGIN"), 1)
            self.assertEqual(normalized.count("ROLLBACK"), 1)
            self.assertFalse(
                any(
                    f" FROM {table.upper()}" in statement
                    for statement in normalized
                    for table in ("jobs", "runs", "agent_run_sequential_delegations", "moves")
                )
            )
            self.assertFalse(
                any(
                    statement.startswith(("INSERT ", "UPDATE ", "DELETE ", "REPLACE "))
                    for statement in normalized
                )
            )
            self.assertEqual(result, _start_input(challenge))
            self.assertEqual(before, after)

    def test_pre_lifecycle_start_is_proven_or_expired_without_writes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as resources:
            fixture = _prepared_fixture(Path(temporary), resources=resources)
            challenge, _packet = _http_prepared_challenge(fixture)
            value = _start_input(challenge)
            before = _sha256(database_path(fixture.app_home))

            current = SQLiteSequentialHttpDurableMetadataAdapter(
                app_home=fixture.app_home,
                timestamp_now=lambda: _READ_AT,
            ).classify_start(
                value=value,
                purpose=SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION,
            )
            expired = SQLiteSequentialHttpDurableMetadataAdapter(
                app_home=fixture.app_home,
                timestamp_now=lambda: _AFTER_CHALLENGE_EXPIRY,
            ).classify_start(
                value=value,
                purpose=SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION,
            )

            self.assertIs(current.state, SequentialHttpDurableMetadataState.PROVEN_NO_LIFECYCLE)
            self.assertIs(expired.state, SequentialHttpDurableMetadataState.CHALLENGE_EXPIRED)
            self.assertFalse(current.lifecycle_present)
            self.assertEqual(current.challenge_id, challenge.challenge_id)
            self.assertEqual(current.invocation_id, challenge.payload["invocation_id"])
            self.assertEqual(before, _sha256(database_path(fixture.app_home)))

    def test_fresh_metadata_never_promotes_durable_running_rows_to_live_custody(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as resources:
            arranged = _http_running_lifecycle(Path(temporary), resources=resources)
            adapter = SQLiteSequentialHttpDurableMetadataAdapter(
                app_home=arranged.app_home,
                timestamp_now=lambda: _READ_AT,
            )
            start = adapter.classify_start(
                value=_start_input(arranged.challenge),
                purpose=SequentialHttpMetadataReadPurpose.DUPLICATE_IN_PROGRESS,
            )
            cancellation_value = _cancel_input(arranged, expected_revision=1)
            cancellation = adapter.classify_cancellation(
                value=cancellation_value,
                purpose=SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION,
            )
            preflight = adapter.preflight_cancellation(
                SequentialHttpCancellationCommand(
                    job_id=arranged.job_id,
                    run_id=arranged.run_id,
                    expected_delegation_revision=1,
                ),
                verified_authority_scope=arranged.authority_scope,
            )

            for evidence in (start, cancellation):
                self.assertIs(evidence.state, SequentialHttpDurableMetadataState.OUTCOME_UNKNOWN)
                self.assertTrue(evidence.lifecycle_present)
                self.assertEqual(evidence.invocation_id, arranged.invocation_id)
                self.assertEqual(evidence.job_id, arranged.job_id)
                self.assertEqual(evidence.run_id, arranged.run_id)
                self.assertEqual(evidence.delegation_id, arranged.delegation_id)
                self.assertEqual(evidence.observation_lane_state.value, "disabled")
                self.assertFalse(evidence.resource_quarantined)
            self.assertEqual(start.challenge_id, arranged.challenge.challenge_id)
            self.assertIsNone(cancellation.challenge_id)
            self.assertIs(
                preflight.state,
                SequentialHttpCancellationDurablePreflightState.LIVE_OWNER,
            )
            self.assertEqual(preflight.idempotency_input, cancellation_value)

    def test_cancellation_classifies_revision_conflict_and_revoked_progress_exactly(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as resources:
            active = _http_running_lifecycle(Path(temporary) / "active", resources=resources)
            expired = _http_running_lifecycle(Path(temporary) / "expired", resources=resources)
            revoked = _http_running_lifecycle(Path(temporary) / "revoked", resources=resources)
            _expire_delegation(expired)
            _revoke_delegation(revoked)

            for state_name, arranged in (
                ("active", active),
                ("expired", expired),
            ):
                with self.subTest(state=state_name):
                    evidence = SQLiteSequentialHttpDurableMetadataAdapter(
                        app_home=arranged.app_home
                    ).classify_cancellation(
                        value=_cancel_input(arranged, expected_revision=999),
                        purpose=SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION,
                    )
                    self.assertIs(
                        evidence.state,
                        SequentialHttpDurableMetadataState.REVISION_CONFLICT,
                    )
                    self.assertTrue(evidence.lifecycle_present)
                    self.assertEqual(evidence.delegation_id, arranged.delegation_id)

            revoked_evidence = SQLiteSequentialHttpDurableMetadataAdapter(
                app_home=revoked.app_home
            ).classify_cancellation(
                value=_cancel_input(revoked, expected_revision=1),
                purpose=SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION,
            )
            self.assertIs(
                revoked_evidence.state,
                SequentialHttpDurableMetadataState.CANCELLATION_IN_PROGRESS,
            )
            self.assertTrue(revoked_evidence.lifecycle_present)
            self.assertEqual(revoked_evidence.delegation_id, revoked.delegation_id)

    def test_exhausted_running_revision_conflict_rule_is_explicit(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as resources:
            arranged = _http_running_lifecycle(Path(temporary), resources=resources)
            adapter = SQLiteSequentialHttpDurableMetadataAdapter(app_home=arranged.app_home)
            rows = adapter._reader.read_cancellation(
                job_id=arranged.job_id,
                move_chunk_validator=None,
            )
            if rows is None:
                raise AssertionError("fixture lifecycle is missing.")
            classified = _classified_lifecycle(rows)
            if classified is None:
                raise AssertionError("fixture lifecycle is not classifiable.")
            allowance = rows.delegation.scope.allowance_total
            exhausted = replace(
                rows.delegation,
                state=SequentialRunDelegationState.EXHAUSTED,
                revision=1 + (2 * allowance),
                allowance_reserved=allowance,
                next_allowance_ordinal=allowance + 1,
                state_changed_at=_READ_AT,
            )

            state = _cancellation_lifecycle_state(
                classified,
                rows=replace(rows, delegation=exhausted),
                value=_cancel_input(arranged, expected_revision=999),
            )

            self.assertIs(state, SequentialHttpDurableMetadataState.REVISION_CONFLICT)

    def test_revision_and_authority_correlation_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as resources:
            arranged = _http_running_lifecycle(Path(temporary), resources=resources)
            adapter = SQLiteSequentialHttpDurableMetadataAdapter(app_home=arranged.app_home)
            stale = adapter.classify_cancellation(
                value=_cancel_input(arranged, expected_revision=2),
                purpose=SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION,
            )
            stale_preflight = adapter.preflight_cancellation(
                SequentialHttpCancellationCommand(
                    job_id=arranged.job_id,
                    run_id=arranged.run_id,
                    expected_delegation_revision=2,
                ),
                verified_authority_scope=arranged.authority_scope,
            )
            wrong_run = adapter.classify_cancellation(
                value=SequentialHttpCancelIdempotencyInput(
                    {
                        **_cancel_input(arranged, expected_revision=1).to_payload(),
                        "run_id": "00000000-0000-4000-8000-000000000999",
                    }
                ),
                purpose=SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION,
            )
            wrong_authority = adapter.preflight_cancellation(
                SequentialHttpCancellationCommand(
                    job_id=arranged.job_id,
                    run_id=arranged.run_id,
                    expected_delegation_revision=1,
                ),
                verified_authority_scope="app_home:/foreign",
            )
            wrong_binding_payload = _start_input(arranged.challenge).to_payload()
            wrong_binding_payload["binding_digest"] = "sha256:" + ("f" * 64)
            wrong_binding = adapter.classify_start(
                value=SequentialHttpStartIdempotencyInput(wrong_binding_payload),
                purpose=SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION,
            )

            self.assertIs(stale.state, SequentialHttpDurableMetadataState.REVISION_CONFLICT)
            self.assertTrue(stale.lifecycle_present)
            self.assertIs(
                stale_preflight.state,
                SequentialHttpCancellationDurablePreflightState.LIVE_OWNER,
            )
            self.assertEqual(
                stale_preflight.idempotency_input.expected_delegation_revision,
                2,
            )
            self.assertIs(wrong_run.state, SequentialHttpDurableMetadataState.READ_UNAVAILABLE)
            self.assertFalse(wrong_run.lifecycle_present)
            self.assertIs(
                wrong_authority.state,
                SequentialHttpCancellationDurablePreflightState.UNAVAILABLE,
            )
            self.assertIs(wrong_binding.state, SequentialHttpDurableMetadataState.READ_UNAVAILABLE)
            self.assertFalse(wrong_binding.lifecycle_present)

    def test_each_public_call_uses_one_read_only_begin_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as resources:
            arranged = _http_running_lifecycle(Path(temporary), resources=resources)
            statements: list[str] = []

            def traced_connection(path: Path):
                connection = connect_readonly_database(path)
                connection.set_trace_callback(statements.append)
                return connection

            adapter = SQLiteSequentialHttpDurableMetadataAdapter(app_home=arranged.app_home)
            before = _sha256(database_path(arranged.app_home))
            with patch(
                "branespace.data_layer.sqlite.agents.delegations.http_metadata."
                "connect_readonly_database",
                side_effect=traced_connection,
            ):
                adapter.classify_start(
                    value=_start_input(arranged.challenge),
                    purpose=SequentialHttpMetadataReadPurpose.FRESH_CLASSIFICATION,
                )
            after = _sha256(database_path(arranged.app_home))

            normalized = tuple(statement.strip().upper() for statement in statements)
            self.assertEqual(normalized.count("BEGIN"), 1)
            self.assertEqual(normalized.count("ROLLBACK"), 1)
            self.assertFalse(
                any(
                    statement.startswith(("INSERT ", "UPDATE ", "DELETE ", "REPLACE "))
                    for statement in normalized
                )
            )
            self.assertEqual(before, after)
            self.assertFalse(
                any(
                    hasattr(adapter, name)
                    for name in ("launch_worker", "invoke_provider", "observe_memory")
                )
            )


class _RunningLifecycle:
    def __init__(
        self,
        *,
        app_home: Path,
        challenge: SequentialRunSupervisedChallenge,
        start_command: SequentialHttpStartCommand,
        authority_scope: str,
        invocation_id: str,
        job_id: str,
        run_id: str,
        delegation_id: str,
    ) -> None:
        self.app_home = app_home
        self.challenge = challenge
        self.start_command = start_command
        self.authority_scope = authority_scope
        self.invocation_id = invocation_id
        self.job_id = job_id
        self.run_id = run_id
        self.delegation_id = delegation_id


def _http_running_lifecycle(root: Path, *, resources: ExitStack) -> _RunningLifecycle:
    fixture = _prepared_fixture(root, resources=resources)
    prepared, packet = _http_prepared_challenge(fixture)
    binding = fixture.binding
    challenge_payload = prepared.payload
    authority_scope = challenge_payload["authority_scope"]
    initiator = AgentRunInitiator.for_local_operator(command_origin="local.http")
    with select_core_storage(fixture.app_home) as selected:
        initialized = _initialize_sequential_agent_session_for_test_fixture(
            app_home=fixture.app_home,
            storage_provider=selected.conversation_storage(),
            initiator=initiator,
            binding=binding,
            authority_scope=sequential_agent_run_authority_scope(
                initiator=initiator,
                binding=binding,
                plan_commitment=challenge_payload["plan_commitment"],
            ),
            delegation_scope_seed=SequentialRunDelegationScopeSeed(
                challenge_id=prepared.challenge_id,
                invocation_id=challenge_payload["invocation_id"],
                command_origin="local.http",
                authority_scope=authority_scope,
                agent_binding_digest=binding.digest,
                computer_binding_digest=binding.computer_binding_digest,
                physical_resource_lock_id=challenge_payload["physical_resource_lock_id"],
                principal_digest=binding.computer_binding["principal_digest"],
                policy_digest=challenge_payload["policy_digest"],
                limits_digest=challenge_payload["limits_digest"],
                predicate_count=challenge_payload["predicate_count"],
                plan_commitment=challenge_payload["plan_commitment"],
                allowance_total=challenge_payload["computer_allowance"],
                issued_at=challenge_payload["issued_at"],
                approved_at=_APPROVED_AT,
                consumed_at=_CONSUMED_AT,
                expires_at=_DELEGATION_EXPIRES_AT,
            ),
            computer_policy=fixture.policy,
            computer_limits=fixture.limits,
        )
        if initialized.custody is None:
            raise AssertionError("HTTP lifecycle fixture did not initialize.")
        claim = initialized.custody.claim_for_worker_launch()
        challenge = _replace_challenge_state(
            fixture.app_home,
            prepared,
            state=SequentialRunSupervisedChallengeState.CONSUMED,
            job_id=claim.job.id,
            run_id=claim.run.id,
            delegation_id=claim.delegation.delegation_id,
        )
        return _RunningLifecycle(
            app_home=fixture.app_home,
            challenge=challenge,
            start_command=SequentialHttpStartCommand(challenge_packet=packet),
            authority_scope=authority_scope,
            invocation_id=challenge_payload["invocation_id"],
            job_id=claim.job.id,
            run_id=claim.run.id,
            delegation_id=claim.delegation.delegation_id,
        )


def _expire_delegation(arranged: _RunningLifecycle) -> None:
    with closing(connect_existing_database(database_path(arranged.app_home))) as connection:
        transactions = SQLiteUnitOfWork(connection)
        store = SQLiteSequentialRunDelegationStore(connection, transactions=transactions)
        current = _required_delegation(store, arranged.delegation_id)
        expired = expire_sequential_run_delegation_at_access(
            current,
            expected_revision=current.revision,
            observed_at=_DELEGATION_EXPIRES_AT,
        )
        _persist_delegation_replacement(
            store,
            transactions,
            current=current,
            replacement=expired,
        )


def _revoke_delegation(arranged: _RunningLifecycle) -> None:
    with closing(connect_existing_database(database_path(arranged.app_home))) as connection:
        transactions = SQLiteUnitOfWork(connection)
        store = SQLiteSequentialRunDelegationStore(connection, transactions=transactions)
        current = _required_delegation(store, arranged.delegation_id)
        revoked = revoke_sequential_run_delegation(current, transitioned_at=_READ_AT)
        _persist_delegation_replacement(
            store,
            transactions,
            current=current,
            replacement=revoked,
        )


def _required_delegation(
    store: SQLiteSequentialRunDelegationStore,
    delegation_id: str,
) -> SequentialRunDelegation:
    delegation = store.get(delegation_id)
    if delegation is None:
        raise AssertionError("fixture delegation is missing.")
    return delegation


def _persist_delegation_replacement(
    store: SQLiteSequentialRunDelegationStore,
    transactions: SQLiteUnitOfWork,
    *,
    current: SequentialRunDelegation,
    replacement: SequentialRunDelegation,
) -> SequentialRunDelegation:
    with transactions.transaction() as scope:
        return store.compare_and_set(
            scope=scope,
            expected_revision=current.revision,
            expected_state=current.state,
            replacement=replacement,
        )


def _http_prepared_challenge(fixture: object):
    original = fixture.prepared
    prepare_result = original.token_custody.prepare_result
    plan_payload = dict(prepare_result.plan.payload)
    plan_payload["command_origin"] = "local.http"
    prepare_result = build_sequential_run_prepare_result(
        prepare_result.challenge_packet,
        SequentialRunDisplayedPlan(plan_payload),
    )
    challenge = new_prepared_sequential_run_challenge(
        prepare_result,
        physical_resource_lock_id=original.challenge.payload["physical_resource_lock_id"],
    )
    _persist_replacement_challenge(fixture.app_home, original.challenge, challenge)
    return challenge, prepare_result.challenge_packet


def _replace_challenge_state(
    app_home: Path,
    challenge: SequentialRunSupervisedChallenge,
    *,
    state: SequentialRunSupervisedChallengeState = SequentialRunSupervisedChallengeState.PREPARED,
    job_id: str | None = None,
    run_id: str | None = None,
    delegation_id: str | None = None,
) -> SequentialRunSupervisedChallenge:
    payload = dict(challenge.payload)
    approved = state in {
        SequentialRunSupervisedChallengeState.APPROVED,
        SequentialRunSupervisedChallengeState.CONSUMED,
    }
    payload.update(
        {
            "state": state.value,
            "state_changed_at": (
                _CONSUMED_AT
                if state is SequentialRunSupervisedChallengeState.CONSUMED
                else _APPROVED_AT
                if state is SequentialRunSupervisedChallengeState.APPROVED
                else payload["issued_at"]
            ),
            "approved_at": _APPROVED_AT if approved else None,
            "consumed_at": _CONSUMED_AT
            if state is SequentialRunSupervisedChallengeState.CONSUMED
            else None,
            "job_id": job_id,
            "run_id": run_id,
            "delegation_id": delegation_id,
            "invalidation_code": None,
        }
    )
    replacement = SequentialRunSupervisedChallenge(payload)
    _persist_replacement_challenge(app_home, challenge, replacement)
    return replacement


def _persist_replacement_challenge(
    app_home: Path,
    challenge: SequentialRunSupervisedChallenge,
    replacement: SequentialRunSupervisedChallenge,
) -> None:
    with closing(connect_existing_database(database_path(app_home))) as connection:
        connection.execute(
            "DELETE FROM agent_run_sequential_supervised_challenges WHERE challenge_id = ?",
            (challenge.challenge_id,),
        )
        connection.execute(
            f"""
            INSERT INTO agent_run_sequential_supervised_challenges (
                {CHALLENGE_COLUMNS_SQL}
            ) VALUES ({placeholders()})
            """,
            payload_values(replacement.payload),
        )
        connection.commit()


def _packet_with(
    packet: SequentialRunChallengePacket,
    *,
    challenge_id: str | None = None,
    challenge_token: SequentialRunChallengeToken | None = None,
    safe_computer_resource_descriptor: ComputerResourceDescriptor | None = None,
    prepare_request: SequentialRunPrepareRequest | None = None,
) -> SequentialRunChallengePacket:
    return SequentialRunChallengePacket(
        challenge_id=packet.challenge_id if challenge_id is None else challenge_id,
        challenge_token=(packet.challenge_token if challenge_token is None else challenge_token),
        safe_computer_resource_descriptor=(
            packet.safe_computer_resource_descriptor
            if safe_computer_resource_descriptor is None
            else safe_computer_resource_descriptor
        ),
        prepare_request=(packet.prepare_request if prepare_request is None else prepare_request),
    )


def _start_input(
    challenge: SequentialRunSupervisedChallenge,
) -> SequentialHttpStartIdempotencyInput:
    payload = challenge.payload
    return SequentialHttpStartIdempotencyInput(
        {
            "command_origin": "local.http",
            "authority_scope": payload["authority_scope"],
            "challenge_id": challenge.challenge_id,
            "invocation_id": payload["invocation_id"],
            "execution_profile": payload["execution_profile"],
            "binding_digest": payload["agent_binding_digest"],
            "plan_commitment": payload["plan_commitment"],
        }
    )


def _cancel_input(
    arranged: _RunningLifecycle,
    *,
    expected_revision: int,
) -> SequentialHttpCancelIdempotencyInput:
    return SequentialHttpCancelIdempotencyInput(
        {
            "command_origin": "local.http",
            "authority_scope": arranged.authority_scope,
            "job_id": arranged.job_id,
            "run_id": arranged.run_id,
            "delegation_id": arranged.delegation_id,
            "expected_delegation_revision": expected_revision,
        }
    )


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


if __name__ == "__main__":
    unittest.main()
