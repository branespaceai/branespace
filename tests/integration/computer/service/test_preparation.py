from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.computer_executions.direct import commands
from branespace.app.services.computer_executions.direct.dtos import (
    PrepareSupervisedComputerCommandState,
)
from branespace.app.services.computer_executions.persistence.operations import (
    ComputerExecutionPersistenceOutcomeUnknownError,
    ComputerExecutionPersistenceUnavailableError,
)
from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    MountedComputerResourcesUnavailable,
)
from branespace.kernel.domain.computer.executions.supervised_challenges import (
    ComputerSupervisedChallenge,
)
from branespace.kernel.domain.computer.executions.supervision_plans import (
    ComputerExecutionPrepareResult,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    COMPUTER_EXECUTION_COMMAND_NAME,
    COMPUTER_EXECUTION_PREPARE_RESULT_SCHEMA_ID,
    ComputerExecutionDirectResultState,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    ComputerResourceBindingValidationError,
)
from branespace.kernel.domain.governance.commands import CommandRequest
from branespace.kernel.ports.computer.computer_executions import (
    ComputerChallengePreparationState,
)
from tests.support.computer.service.fixtures import (
    AUTHORITY_SCOPE,
    CHALLENGE_ID,
    HOST_GENERATION_ID,
    PREPARE_EXPIRES_AT,
    PREPARE_ISSUED_AT,
    REQUEST_PATH_MARKER,
    RESOURCE_REFERENCE,
    _fixture,
    _prepare_command,
)
from tests.support.computer.service.harnesses import (
    _Harness,
    _PreparationHarness,
)


class DirectSupervisedComputerExecutionServiceTests(unittest.TestCase):
    def test_command_policy_origins_are_closed_per_operation(self) -> None:
        cases = (
            (commands.COMPUTER_EXECUTION_PREPARE_COMMAND, "local.cli", True),
            (commands.COMPUTER_EXECUTION_PREPARE_COMMAND, "local.http", True),
            (COMPUTER_EXECUTION_COMMAND_NAME, "local.cli", True),
            (COMPUTER_EXECUTION_COMMAND_NAME, "local.http", True),
            (commands.COMPUTER_EXECUTION_APPROVE_COMMAND, "local.cli", True),
            (commands.COMPUTER_EXECUTION_APPROVE_COMMAND, "local.http", False),
            (commands.COMPUTER_EXECUTION_PREPARE_COMMAND, "plugin.runtime", False),
            (COMPUTER_EXECUTION_COMMAND_NAME, "plugin.runtime", False),
            (commands.COMPUTER_EXECUTION_APPROVE_COMMAND, "plugin.runtime", False),
        )
        for command_name, origin, expected in cases:
            with self.subTest(command_name=command_name, origin=origin):
                decision = commands.COMPUTER_EXECUTION_COMMAND_POLICY.decide(
                    CommandRequest(
                        command_name=command_name,
                        origin=origin,
                    )
                )
                self.assertIs(decision.allowed, expected)

    def test_command_policy_denial_precedes_prepare_and_execute_effects(self) -> None:
        class _DeniedPolicy:
            def require_allowed(self, request: object) -> None:
                del request
                raise PermissionError("denied")

        fixture = _fixture(origin="local.http")
        preparation = _PreparationHarness(fixture)
        execution = _Harness(fixture)
        with patch.object(
            commands,
            "COMPUTER_EXECUTION_COMMAND_POLICY",
            _DeniedPolicy(),
        ):
            approval_admitted = commands.admit_local_cli_supervised_computer_execution_approval()
            prepare_result = preparation.prepare()
            execute_result = execution.execute()
        self.assertFalse(approval_admitted)
        self.assertIs(
            prepare_result.state,
            PrepareSupervisedComputerCommandState.COMMAND_DENIED,
        )
        self.assertIs(
            execute_result.state,
            ComputerExecutionDirectResultState.COMMAND_DENIED,
        )
        self.assertEqual(preparation.events, [])
        self.assertEqual(execution.events, [])

    def test_prepare_success_obeys_exact_validation_construction_and_persistence_order(
        self,
    ) -> None:
        fixture = _fixture(origin="local.http")
        harness = _PreparationHarness(fixture)
        result = harness.prepare()
        self.assertIs(result.state, PrepareSupervisedComputerCommandState.PREPARED)
        self.assertIs(type(result.prepare_result), ComputerExecutionPrepareResult)
        prepared = result.prepare_result
        assert isinstance(prepared, ComputerExecutionPrepareResult)
        self.assertEqual(
            harness.events,
            [
                "request.parse",
                "request.parse",
                "query.quarantine_snapshot",
                "catalog.prepare_challenge",
                "resource.snapshot",
                "request.validate_limits",
                "clock.utc",
                "identity.uuid",
                "entropy.token",
                "persistence.prepare",
            ],
        )
        self.assertEqual(
            harness.catalog.challenge_prepare_snapshots,
            [()],
        )
        self.assertEqual(
            harness.catalog.last_challenge_resource_reference,
            RESOURCE_REFERENCE,
        )
        self.assertEqual(harness.clock_calls, 1)
        self.assertEqual(harness.uuid_calls, 1)
        self.assertEqual(harness.entropy_calls, 1)
        self.assertEqual(prepared.schema_id, COMPUTER_EXECUTION_PREPARE_RESULT_SCHEMA_ID)
        self.assertEqual(prepared.plan.challenge_id, CHALLENGE_ID)
        self.assertEqual(prepared.plan.issued_at, PREPARE_ISSUED_AT)
        self.assertEqual(prepared.plan.expires_at, PREPARE_EXPIRES_AT)
        self.assertEqual(prepared.plan.command_origin, "local.http")
        self.assertEqual(prepared.plan.authority_scope, AUTHORITY_SCOPE)
        self.assertEqual(prepared.plan.host_generation_id, HOST_GENERATION_ID)
        self.assertEqual(prepared.plan.binding_digest, fixture.binding.binding_digest)
        self.assertEqual(prepared.plan.policy_digest, fixture.policy.digest)
        self.assertEqual(prepared.plan.limits_digest, fixture.limits.digest)
        self.assertEqual(prepared.plan.request, fixture.request)
        self.assertEqual(
            prepared.challenge_packet.challenge_token.to_transport_value(),
            fixture.token.to_transport_value(),
        )
        assert harness.last_persistence_kwargs is not None
        persisted_challenge = harness.last_persistence_kwargs["challenge"]
        assert isinstance(persisted_challenge, ComputerSupervisedChallenge)
        self.assertEqual(
            prepared.plan_commitment,
            persisted_challenge.plan_commitment,
        )
        self.assertEqual(
            prepared.fingerprint,
            persisted_challenge.fingerprint,
        )
        self.assertEqual(
            harness.last_persistence_kwargs["now"],
            PREPARE_ISSUED_AT,
        )
        self.assertIs(type(persisted_challenge), ComputerSupervisedChallenge)
        durable_rendering = str(persisted_challenge.to_payload())
        self.assertNotIn(REQUEST_PATH_MARKER, durable_rendering)
        self.assertNotIn(fixture.token.to_transport_value(), durable_rendering)
        self.assertNotIn("physical.acquire", harness.events)
        self.assertNotIn("catalog.freeze", harness.events)
        self.assertNotIn("handoff.invoke", harness.events)

    def test_prepare_preflights_one_exact_contract_without_selecting_the_resource(
        self,
    ) -> None:
        for contract_id in (
            COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
        ):
            with self.subTest(contract_id=contract_id):
                fixture = _fixture(
                    origin="local.cli",
                    request_contract_id=contract_id,
                )
                harness = _PreparationHarness(fixture)
                result = harness.prepare(
                    _prepare_command(fixture, origin="local.cli"),
                )
                self.assertIs(
                    result.state,
                    PrepareSupervisedComputerCommandState.PREPARED,
                )
                prepared = result.prepare_result
                assert isinstance(prepared, ComputerExecutionPrepareResult)
                self.assertEqual(prepared.plan.request.contract_id, contract_id)
                self.assertEqual(prepared.plan.command_origin, "local.cli")
        mismatched = _fixture(
            request_contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            binding_contract_id=(COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID),
        )
        mismatch_harness = _PreparationHarness(mismatched)
        result = mismatch_harness.prepare(_prepare_command(mismatched))
        self.assertIs(
            result.state,
            PrepareSupervisedComputerCommandState.COMMAND_DENIED,
        )
        self.assertEqual(
            mismatch_harness.events,
            [
                "request.parse",
                "request.parse",
                "query.quarantine_snapshot",
                "catalog.prepare_challenge",
                "resource.snapshot",
            ],
        )
        self.assertEqual(
            mismatch_harness.catalog.last_challenge_resource_reference,
            RESOURCE_REFERENCE,
        )
        self.assertEqual(mismatch_harness.uuid_calls, 0)
        self.assertEqual(mismatch_harness.entropy_calls, 0)
        self.assertIsNone(mismatch_harness.last_persistence_kwargs)

    def test_prepare_denies_wrong_command_and_invalid_or_over_limit_request_before_ids(
        self,
    ) -> None:
        fixture = _fixture()
        wrong = _PreparationHarness(fixture)
        result = wrong.service().prepare_supervised(object())  # type: ignore[arg-type]
        self.assertIs(
            result.state,
            PrepareSupervisedComputerCommandState.COMMAND_DENIED,
        )
        self.assertEqual(wrong.events, [])
        invalid = _PreparationHarness(fixture)
        invalid_command = _prepare_command(
            fixture,
            request_payload={
                "schema_version": 1,
                "executable": REQUEST_PATH_MARKER,
                "arguments": ["argument-marker"],
                "cwd": "/tmp",
                "unknown": True,
            },
        )
        result = invalid.prepare(invalid_command)
        self.assertIs(
            result.state,
            PrepareSupervisedComputerCommandState.COMMAND_DENIED,
        )
        self.assertEqual(
            invalid.events,
            [
                "request.parse",
                "request.parse",
            ],
        )
        self.assertEqual(invalid.uuid_calls, 0)
        self.assertEqual(invalid.entropy_calls, 0)
        self.assertIsNone(invalid.last_persistence_kwargs)
        over_limit = _PreparationHarness(fixture)
        over_limit.limits_error = ComputerResourceBindingValidationError(
            "request exceeds sealed limits"
        )
        result = over_limit.prepare()
        self.assertIs(
            result.state,
            PrepareSupervisedComputerCommandState.COMMAND_DENIED,
        )
        self.assertEqual(over_limit.events[-1], "request.validate_limits")
        self.assertEqual(over_limit.clock_calls, 0)
        self.assertEqual(over_limit.uuid_calls, 0)
        self.assertEqual(over_limit.entropy_calls, 0)
        self.assertIsNone(over_limit.last_persistence_kwargs)

    def test_prepare_rejects_global_request_bounds_before_runtime_work(self) -> None:
        fixture = _fixture()
        cases = {
            "path_bytes": {
                "schema_version": 1,
                "executable": "/" + ("x" * 4_096),
                "arguments": [],
                "cwd": "/tmp",
            },
            "argument_count": {
                "schema_version": 1,
                "executable": REQUEST_PATH_MARKER,
                "arguments": ["x"] * 129,
                "cwd": "/tmp",
            },
            "argument_bytes": {
                "schema_version": 1,
                "executable": REQUEST_PATH_MARKER,
                "arguments": ["x" * 8_193],
                "cwd": "/tmp",
            },
            "aggregate_argument_bytes": {
                "schema_version": 1,
                "executable": REQUEST_PATH_MARKER,
                "arguments": ["x" * 8_192] * 9,
                "cwd": "/tmp",
            },
        }
        for case_name, request_payload in cases.items():
            with self.subTest(case_name=case_name):
                harness = _PreparationHarness(fixture)
                result = harness.prepare(
                    _prepare_command(
                        fixture,
                        request_payload=request_payload,
                    )
                )

                self.assertIs(
                    result.state,
                    PrepareSupervisedComputerCommandState.COMMAND_DENIED,
                )
                self.assertEqual(
                    harness.events,
                    ["request.parse", "request.parse"],
                )
                self.assertEqual(harness.uuid_calls, 0)
                self.assertEqual(harness.entropy_calls, 0)
                self.assertIsNone(harness.last_persistence_kwargs)

    def test_prepare_preflight_rejects_dual_match_and_maps_internal_failure(
        self,
    ) -> None:
        fixture = _fixture()
        command = _prepare_command(fixture)
        real_parser = commands.parse_computer_execution_prepare_request

        dual_match = _PreparationHarness(fixture)

        def parse_as_posix(value: object, *, contract_id: str) -> object:
            del contract_id
            dual_match.events.append("request.parse")
            return real_parser(
                value,
                contract_id=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
            )

        with (
            dual_match.installed(),
            patch.object(
                commands,
                "parse_computer_execution_prepare_request",
                parse_as_posix,
            ),
        ):
            result = dual_match.service().prepare_supervised(command)

        self.assertIs(
            result.state,
            PrepareSupervisedComputerCommandState.COMMAND_DENIED,
        )
        self.assertEqual(
            dual_match.events,
            ["request.parse", "request.parse"],
        )
        self.assertEqual(dual_match.entropy_calls, 0)
        self.assertIsNone(dual_match.last_persistence_kwargs)

        internal_failure = _PreparationHarness(fixture)

        def fail_parser(value: object, *, contract_id: str) -> object:
            del value, contract_id
            internal_failure.events.append("request.parse")
            raise RuntimeError("prepare parser unavailable")

        with (
            internal_failure.installed(),
            patch.object(
                commands,
                "parse_computer_execution_prepare_request",
                fail_parser,
            ),
        ):
            result = internal_failure.service().prepare_supervised(command)

        self.assertIs(
            result.state,
            PrepareSupervisedComputerCommandState.UNAVAILABLE,
        )
        self.assertEqual(internal_failure.events, ["request.parse"])
        self.assertEqual(internal_failure.entropy_calls, 0)
        self.assertIsNone(internal_failure.last_persistence_kwargs)

    def test_prepare_maps_only_the_closed_persistence_states(self) -> None:
        fixture = _fixture()
        expected_states = {
            ComputerChallengePreparationState.PREPARED: (
                PrepareSupervisedComputerCommandState.PREPARED
            ),
            ComputerChallengePreparationState.RESOURCE_QUARANTINED: (
                PrepareSupervisedComputerCommandState.RESOURCE_QUARANTINED
            ),
            ComputerChallengePreparationState.APPROVED_EXISTS: (
                PrepareSupervisedComputerCommandState.APPROVED_EXISTS
            ),
            ComputerChallengePreparationState.ACTIVE_LIMIT_REACHED: (
                PrepareSupervisedComputerCommandState.ACTIVE_LIMIT_REACHED
            ),
        }
        for persistence_state, expected_state in expected_states.items():
            with self.subTest(persistence_state=persistence_state):
                harness = _PreparationHarness(fixture)
                harness.persistence_state = persistence_state
                result = harness.prepare()

                self.assertIs(result.state, expected_state)
                if expected_state is PrepareSupervisedComputerCommandState.PREPARED:
                    self.assertIs(
                        type(result.prepare_result),
                        ComputerExecutionPrepareResult,
                    )
                else:
                    self.assertIsNone(result.prepare_result)
                self.assertEqual(harness.events.count("persistence.prepare"), 1)

    def test_prepare_discards_transient_result_on_every_persistence_uncertainty(
        self,
    ) -> None:
        fixture = _fixture()
        for persistence_error in (
            ComputerExecutionPersistenceUnavailableError(),
            ComputerExecutionPersistenceOutcomeUnknownError(
                quarantine_hint=None,
            ),
        ):
            with self.subTest(error_type=type(persistence_error).__name__):
                harness = _PreparationHarness(fixture)
                harness.persistence_error = persistence_error

                result = harness.prepare()

                self.assertIs(
                    result.state,
                    PrepareSupervisedComputerCommandState.UNAVAILABLE,
                )
                self.assertIsNone(result.prepare_result)
                self.assertEqual(harness.entropy_calls, 1)
                self.assertEqual(harness.events.count("persistence.prepare"), 1)
                rendered = repr(result)
                self.assertNotIn(
                    fixture.token.to_transport_value(),
                    rendered,
                )
                self.assertNotIn(REQUEST_PATH_MARKER, rendered)

    def test_prepare_rejects_malformed_persistence_capsules_and_propagates_base_exceptions(
        self,
    ) -> None:
        fixture = _fixture()
        malformed = _PreparationHarness(fixture)
        with (
            malformed.installed(),
            patch.object(
                commands,
                "prepare_durable_challenge",
                return_value=SimpleNamespace(
                    state=ComputerChallengePreparationState.PREPARED,
                    receipt=object(),
                ),
            ),
        ):
            result = malformed.service().prepare_supervised(_prepare_command(fixture))
        self.assertIs(result.state, PrepareSupervisedComputerCommandState.UNAVAILABLE)
        self.assertIsNone(result.prepare_result)
        self.assertEqual(malformed.entropy_calls, 1)

        interrupted = _PreparationHarness(fixture)
        interrupted.query_error = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            interrupted.prepare()
        self.assertEqual(
            interrupted.events,
            ["request.parse", "request.parse", "query.quarantine_snapshot"],
        )
        self.assertEqual(interrupted.entropy_calls, 0)

    def test_prepare_runtime_snapshot_and_identity_failures_are_unavailable(
        self,
    ) -> None:
        fixture = _fixture()

        query_failure = _PreparationHarness(fixture)
        query_failure.query_error = RuntimeError("query unavailable")
        result = query_failure.prepare()
        self.assertIs(result.state, PrepareSupervisedComputerCommandState.UNAVAILABLE)
        self.assertEqual(
            query_failure.events,
            ["request.parse", "request.parse", "query.quarantine_snapshot"],
        )

        catalog_failure = _PreparationHarness(fixture)
        durable_quarantine = "sha256:" + ("9" * 64)
        catalog_failure.quarantine_snapshot = (durable_quarantine,)
        catalog_failure.catalog.prepare_error = MountedComputerResourcesUnavailable(
            "runtime unavailable"
        )
        result = catalog_failure.prepare()
        self.assertIs(result.state, PrepareSupervisedComputerCommandState.UNAVAILABLE)
        self.assertEqual(
            catalog_failure.events,
            [
                "request.parse",
                "request.parse",
                "query.quarantine_snapshot",
                "catalog.prepare_challenge",
            ],
        )
        self.assertEqual(
            catalog_failure.catalog.challenge_prepare_snapshots,
            [(durable_quarantine,)],
        )

        snapshot_failure = _PreparationHarness(fixture)
        snapshot_failure.snapshot_error = RuntimeError("snapshot unavailable")
        result = snapshot_failure.prepare()
        self.assertIs(result.state, PrepareSupervisedComputerCommandState.UNAVAILABLE)
        self.assertEqual(snapshot_failure.events[-1], "resource.snapshot")

        mismatched_reference = _PreparationHarness(fixture)
        mismatched_reference.snapshot_resource_reference = "00000000-0000-4000-8000-000000000199"
        result = mismatched_reference.prepare()
        self.assertIs(result.state, PrepareSupervisedComputerCommandState.UNAVAILABLE)
        self.assertEqual(
            mismatched_reference.events,
            [
                "request.parse",
                "request.parse",
                "query.quarantine_snapshot",
                "catalog.prepare_challenge",
                "resource.snapshot",
            ],
        )

    def test_prepare_validates_plan_before_entropy_and_entropy_before_persistence(
        self,
    ) -> None:
        fixture = _fixture()
        invalid_plan = _PreparationHarness(fixture)
        with (
            invalid_plan.installed(),
            patch.object(
                commands,
                "ComputerExecutionPlan",
                side_effect=RuntimeError("plan unavailable"),
            ),
        ):
            result = invalid_plan.service().prepare_supervised(_prepare_command(fixture))
        self.assertIs(result.state, PrepareSupervisedComputerCommandState.UNAVAILABLE)
        self.assertEqual(invalid_plan.entropy_calls, 0)
        self.assertIsNone(invalid_plan.last_persistence_kwargs)

        for entropy_value in (b"short", bytearray(32), "not-bytes"):
            with self.subTest(entropy_type=type(entropy_value).__name__):
                invalid_entropy = _PreparationHarness(fixture)
                invalid_entropy.entropy_value = entropy_value
                result = invalid_entropy.prepare()
                self.assertIs(
                    result.state,
                    PrepareSupervisedComputerCommandState.UNAVAILABLE,
                )
                self.assertEqual(invalid_entropy.entropy_calls, 1)
                self.assertIsNone(invalid_entropy.last_persistence_kwargs)

    def test_prepare_result_factory_enforces_the_exact_domain_result_type(self) -> None:
        with self.assertRaises(RuntimeError):
            commands._prepare_command_result(  # type: ignore[attr-defined]
                state=PrepareSupervisedComputerCommandState.PREPARED,
                prepare_result=object(),
            )


if __name__ == "__main__":
    unittest.main()
