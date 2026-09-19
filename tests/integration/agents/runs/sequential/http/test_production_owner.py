from __future__ import annotations

import copy
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

from branespace.app.services.agents.runs.sequential.execution.foreground.activity import (
    _bind_sequential_agent_activity_sink,
)
from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SequentialHttpChallengeAbandonReason,
    SequentialHttpChallengeOwnershipDisposition,
    SequentialHttpChallengeOwnerUnavailableError,
    SequentialHttpChallengeStartDisposition,
    SequentialHttpChallengeStartError,
    SequentialHttpInitialApprovalCommand,
    SequentialHttpStartCommand,
)
from branespace.app.services.agents.runs.sequential.http.challenge.live_control import (
    SequentialHttpLiveControlPublication,
)
from branespace.app.services.agents.runs.sequential.http.owner import (
    production_owner as owner_module,
)
from branespace.app.services.agents.runs.sequential.http.owner.production_owner import (
    ProductionSequentialHttpChallengeOwner,
    ProductionSequentialHttpChallengeOwnerFactory,
    SequentialHttpConsumedRunIdentity,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.challenge import (
    SequentialRunInitialChallengePreparationState,
    SequentialRunInitialChallengeResult,
    SequentialRunInitialChallengeState,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.currentness import (
    SequentialRunConsumedLiveCustody,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.results import (
    LocalHttpSequentialRunPreparationReason,
    LocalHttpSequentialRunPreparationResult,
    PreparedLocalHttpSequentialRun,
)
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeOperationScopeRegistry,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterProof,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandNamespace,
    AgentRunSequentialCommandResult,
    parse_agent_run_sequential_command_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpStartIdempotencyInput,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SEQUENTIAL_RUN_DISPLAYED_PLAN_SCHEMA_ID,
    SEQUENTIAL_RUN_PREPARE_REQUEST_SCHEMA_ID,
    SequentialRunApprovalDecisionResultState,
    SequentialRunApprovalDecisionValue,
    SequentialRunChallengeToken,
    SequentialRunDisplayedPlan,
    SequentialRunPrepareRequest,
    SequentialRunPrepareResult,
    build_sequential_run_prepare_result,
    consume_sequential_run_challenge,
    decide_sequential_run_challenge_verified_web,
    new_prepared_sequential_run_challenge,
    new_sequential_run_approval_decision_result,
    new_sequential_run_challenge_packet,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    SEQUENTIAL_RUN_COMPUTER_WARNING_ID,
    SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
)
from tests.support.computer.resources.descriptors import _descriptor

_TOKEN = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
_NONCE = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
_DIGEST_1 = "sha256:" + ("1" * 64)
_DIGEST_2 = "sha256:" + ("2" * 64)
_DIGEST_3 = "sha256:" + ("3" * 64)
_DIGEST_4 = "sha256:" + ("4" * 64)
_DIGEST_5 = "sha256:" + ("5" * 64)
_DIGEST_6 = "sha256:" + ("6" * 64)
_APP_HOME = Path("/private/tmp/brane")
_AUTHORITY_SCOPE = "app_home:/private/tmp/brane"
_SHELL_ORIGIN = "http://127.0.0.1:8766"


def _id(ordinal: int) -> str:
    return f"00000000-0000-4000-8000-{ordinal:012d}"


def _agent_request() -> dict[str, object]:
    return {
        "schema_version": 1,
        "goal": [{"type": "text", "text": "vector"}],
    }


def _predicates(*, web: bool) -> list[dict[str, object]]:
    return [
        {
            "schema_id": "computer.execute.predicate.run_delegated.v1",
            "schema_version": 1,
            "predicate_ordinal": 1,
            "approval_requirement": "per_operation" if web else "run_delegated",
            "predicate_kind": "exact_executable",
            "executable": "/bin/printf",
        }
    ]


def _prepare_request(
    *,
    web: bool,
    memory_mode: str = "disabled",
) -> SequentialRunPrepareRequest:
    bound = memory_mode == "bound"
    return SequentialRunPrepareRequest(
        {
            "schema_id": SEQUENTIAL_RUN_PREPARE_REQUEST_SCHEMA_ID,
            "schema_version": 1,
            "agent_provider_id": "agent.example",
            "model_provider_id": "model.example",
            "model_id": "example-model",
            "presenter_session_id": _id(14) if web else None,
            "memory_mode": memory_mode,
            "memory_recall_provider_id": "memory.recall.example" if bound else None,
            "memory_observe_provider_id": "memory.observe.example" if bound else None,
            "memory_scope_id": "memory.scope.example" if bound else None,
            "resource_reference": _id(5),
            "computer_cwd": "/tmp",
            "computer_predicates": _predicates(web=web),
            "computer_allowance": 2,
            "delegation_lifetime_seconds": 600,
            "request": _agent_request(),
        }
    )


def _prepare_result(
    *,
    web: bool = True,
    authority_scope: str = _AUTHORITY_SCOPE,
) -> SequentialRunPrepareResult:
    descriptor = _descriptor()
    request = _prepare_request(web=web)
    packet = new_sequential_run_challenge_packet(
        challenge_id=_id(1),
        safe_computer_resource_descriptor=descriptor,
        prepare_request=request,
        challenge_token=SequentialRunChallengeToken.from_transport_value(_TOKEN),
    )
    presenter_id = (
        SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID
        if web
        else SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID
    )
    approval_method = (
        SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD
        if web
        else SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD
    )
    plan = SequentialRunDisplayedPlan(
        {
            "schema_id": SEQUENTIAL_RUN_DISPLAYED_PLAN_SCHEMA_ID,
            "schema_version": 1,
            "execution_profile": "agent.run.sequential.trusted_host.v1",
            "challenge_id": _id(1),
            "invocation_id": _id(2),
            "host_generation_id": _id(9),
            "command_name": "kernel.agent_runs.invoke",
            "command_origin": "local.http",
            "actor_id": "local.node.operator",
            "authority_scope": authority_scope,
            "presenter_id": presenter_id,
            "approval_method": approval_method,
            "warning_id": SEQUENTIAL_RUN_COMPUTER_WARNING_ID,
            "presenter_nonce": _NONCE,
            "presenter_session_id": _id(14) if web else None,
            "agent_worker_trust_class": "trusted_local_plugin",
            "agent_worker_containment": "none",
            "agent_provider_id": "agent.example",
            "agent_provider_plugin_id": "plugin.agent.example",
            "agent_runtime_artifact_revision": _DIGEST_1,
            "model_provider_id": "model.example",
            "model_provider_plugin_id": "plugin.model.example",
            "model_id": "example-model",
            "model_provider_class": "cloud_api",
            "model_data_egress_class": "external_provider",
            "memory_mode": "disabled",
            "memory_plugin_id": None,
            "memory_recall_provider_id": None,
            "memory_observe_provider_id": None,
            "memory_scope_id": None,
            "resource_reference": descriptor.resource_reference,
            "resource_descriptor_digest": descriptor.descriptor_digest,
            "principal_class": "current_user",
            "computer_cwd": "/tmp",
            "computer_predicates": _predicates(web=web),
            "computer_allowance": 2,
            "delegation_lifetime_seconds": 600,
            "concurrency": 1,
            "agent_binding_digest": _DIGEST_3,
            "computer_binding_digest": _DIGEST_4,
            "policy_digest": _DIGEST_5,
            "limits_digest": _DIGEST_6,
            "computer_output_flow_id": SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
            "issued_at": "2026-08-02T10:00:00Z",
            "challenge_expires_at": "2026-08-02T10:05:00Z",
            "request_schema_id": "agent.run.request.v1",
            "request": _agent_request(),
        }
    )
    return build_sequential_run_prepare_result(packet, plan)


def _prepared_stub(prepare_result: SequentialRunPrepareResult) -> PreparedLocalHttpSequentialRun:
    prepared = object.__new__(PreparedLocalHttpSequentialRun)
    object.__setattr__(
        prepared,
        "_PreparedLocalHttpSequentialRun__owner_thread_id",
        threading.get_ident(),
    )
    object.__setattr__(
        prepared,
        "_PreparedLocalHttpSequentialRun__prepare_result",
        prepare_result,
    )
    return prepared


def _preparation(
    prepare_result: SequentialRunPrepareResult,
) -> LocalHttpSequentialRunPreparationResult:
    return LocalHttpSequentialRunPreparationResult(
        state=SequentialRunInitialChallengePreparationState.PREPARED,
        reason=LocalHttpSequentialRunPreparationReason.PREPARED,
        prepared=_prepared_stub(prepare_result),
    )


def _proof(result: SequentialRunPrepareResult) -> WebShellPresenterProof:
    return WebShellPresenterProof.from_payload(
        {
            "schema_id": "agent.run.web_shell_presenter_proof.v1",
            "schema_version": 1,
            "presenter_session_id": _id(14),
            "target_kind": "run_plan",
            "target_id": result.challenge_packet.challenge_id,
            "decision": "approve",
            "target_commitment": result.plan_commitment,
            "fingerprint": result.fingerprint,
            "actor_id": "local.node.operator",
            "authority_scope": _AUTHORITY_SCOPE,
            "shell_origin": _SHELL_ORIGIN,
            "presenter_nonce": _NONCE,
            "issued_at": "2026-08-02T10:00:02Z",
            "expires_at": "2026-08-02T10:05:00Z",
            "mac": "hmac-sha256:" + ("a" * 64),
        }
    )


def _initial_command(result: SequentialRunPrepareResult) -> SequentialHttpInitialApprovalCommand:
    return SequentialHttpInitialApprovalCommand(
        challenge_packet=result.challenge_packet,
        decision=SequentialRunApprovalDecisionValue.APPROVE,
        presenter_proof=_proof(result),
    )


def _approval_result(
    state: SequentialRunApprovalDecisionResultState,
):
    return new_sequential_run_approval_decision_result(
        challenge_id=_id(1),
        state=state,
    )


def _start_input(result: SequentialRunPrepareResult) -> SequentialHttpStartIdempotencyInput:
    plan = result.plan.payload
    return SequentialHttpStartIdempotencyInput(
        {
            "command_origin": "local.http",
            "authority_scope": plan["authority_scope"],
            "challenge_id": plan["challenge_id"],
            "invocation_id": plan["invocation_id"],
            "execution_profile": plan["execution_profile"],
            "binding_digest": plan["agent_binding_digest"],
            "plan_commitment": result.plan_commitment,
        }
    )


def _consumed_initial_result(
    result: SequentialRunPrepareResult,
) -> SequentialRunInitialChallengeResult:
    prepared = new_prepared_sequential_run_challenge(
        result,
        physical_resource_lock_id=_DIGEST_2,
    )
    approved = decide_sequential_run_challenge_verified_web(
        prepared,
        prepare_result=result,
        decision=SequentialRunApprovalDecisionValue.APPROVE,
        transitioned_at="2026-08-02T10:00:01Z",
    )
    consumed = consume_sequential_run_challenge(
        approved,
        prepare_result=result,
        job_id=_id(20),
        run_id=_id(21),
        delegation_id=_id(22),
        transitioned_at="2026-08-02T10:00:02Z",
    )
    return SequentialRunInitialChallengeResult(
        state=SequentialRunInitialChallengeState.INITIALIZED,
        reason="fixture initialized",
        challenge=consumed,
        live_custody=object.__new__(SequentialRunConsumedLiveCustody),
    )


def _execution_result() -> AgentRunSequentialCommandResult:
    return parse_agent_run_sequential_command_result(
        {
            "schema_id": "agent.run.sequential.command_result.v1",
            "schema_version": 1,
            "state": "failed",
            "lifecycle_present": True,
            "challenge_id": _id(1),
            "invocation_id": _id(2),
            "job_id": _id(20),
            "run_id": _id(21),
            "delegation_id": _id(22),
            "reason_code": "worker_failed",
            "duplicate_state": None,
            "resource_quarantined": False,
            "response": None,
            "observation_lane_state": "disabled",
        },
        command_namespace=AgentRunSequentialCommandNamespace.START,
    )


class _Executor:
    def __init__(self) -> None:
        self.calls: list[tuple[SequentialHttpConsumedRunIdentity, object, object]] = []
        self.activity_sinks: list[object | None] = []
        self.result = _execution_result()
        self.expected_scope = None

    def execute_consumed_run(
        self,
        *,
        identity,
        live_custody,
        live_control,
        activity_sink=None,
    ):
        if self.expected_scope is not None and not self.expected_scope.active:
            raise AssertionError("runtime scope closed before live execution")
        self.calls.append((identity, live_custody, live_control))
        self.activity_sinks.append(activity_sink)
        return self.result


def _mounted_runtime() -> MountedPluginRuntime:
    runtime = object.__new__(MountedPluginRuntime)
    runtime._operation_scope_registry = PluginRuntimeOperationScopeRegistry()
    return runtime


def _presenter_registry() -> InMemoryWebShellPresenterRegistry:
    return InMemoryWebShellPresenterRegistry(
        host_generation_id=_id(9),
        shell_origin=_SHELL_ORIGIN,
        actor_id="local.node.operator",
        authority_scope=_AUTHORITY_SCOPE,
        handoff_code=_TOKEN,
    )


class SequentialHttpProductionOwnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.runtime = _mounted_runtime()
        self.executor = _Executor()
        self.vault = object()
        self.vault_patch = patch.object(
            owner_module,
            "default_secret_vault_registry",
            return_value=self.vault,
        )
        self.vault_patch.start()
        self.addCleanup(self.vault_patch.stop)

    def _factory(
        self,
        *,
        web: bool = True,
        home: Path = _APP_HOME,
        authority_scope: str = _AUTHORITY_SCOPE,
    ) -> ProductionSequentialHttpChallengeOwnerFactory:
        return ProductionSequentialHttpChallengeOwnerFactory(
            home=home,
            plugin_source_roots=(),
            mounted_runtime=self.runtime,
            verified_authority_scope=authority_scope,
            consumed_run_executor=self.executor,
            presenter_registry=_presenter_registry() if web else None,
            shell_origin=_SHELL_ORIGIN if web else None,
        )

    def _prepared_owner(
        self,
        *,
        result: SequentialRunPrepareResult | None = None,
    ) -> tuple[ProductionSequentialHttpChallengeOwner, SequentialRunPrepareResult]:
        exact_result = _prepare_result() if result is None else result
        owner = self._factory().create_owner()
        with patch.object(
            owner_module,
            "prepare_memory_disabled_local_http_sequential_run",
            return_value=_preparation(exact_result),
        ):
            projected = owner.prepare(exact_result.challenge_packet.prepare_request)
        self.assertIs(projected.prepare_result, exact_result)
        return owner, exact_result

    def _close_stub_owner(self, owner: ProductionSequentialHttpChallengeOwner) -> None:
        with patch.object(
            owner_module,
            "abandon_prepared_local_http_sequential_run",
        ):
            owner.close()

    def test_factory_allows_empty_roots_and_creates_distinct_owner_thread_scopes(self) -> None:
        factory = self._factory(web=False)

        def create_and_close() -> tuple[object, int]:
            owner = factory.create_owner()
            scope = owner._runtime_scope
            owner.close()
            return scope, owner._owner_thread_id

        with ThreadPoolExecutor(max_workers=2) as pool:
            observed = tuple(pool.map(lambda _ordinal: create_and_close(), range(2)))
        self.assertIsNot(observed[0][0], observed[1][0])
        self.assertTrue(all(type(thread_id) is int for _scope, thread_id in observed))
        self.assertEqual(
            repr(factory), "<ProductionSequentialHttpChallengeOwnerFactory material=redacted>"
        )

    def test_factory_retains_an_absolute_alias_scope_resolving_to_the_same_home(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            real_root = Path(directory) / "real"
            real_root.mkdir()
            alias_root = Path(directory) / "alias"
            alias_root.symlink_to(real_root, target_is_directory=True)
            home = real_root / ".branespace"
            alias_scope = f"app_home:{alias_root / '.branespace'}"

            factory = ProductionSequentialHttpChallengeOwnerFactory(
                home=home,
                plugin_source_roots=(),
                mounted_runtime=self.runtime,
                verified_authority_scope=alias_scope,
                consumed_run_executor=self.executor,
                presenter_registry=None,
                shell_origin=None,
            )
            self.assertEqual(factory._app_home, home.resolve())
            self.assertEqual(factory._verified_authority_scope, alias_scope)

    def test_factory_rejects_foreign_or_malformed_home_scopes(self) -> None:
        rejected_scopes = (
            "app_home:/private/tmp/foreign",
            "app_home:",
            "app_home:relative",
            "app_home:/private/tmp/brane\x00suffix",
            "other:/private/tmp/brane",
        )
        for scope in rejected_scopes:
            with self.subTest(scope=repr(scope)), self.assertRaises(TypeError):
                ProductionSequentialHttpChallengeOwnerFactory(
                    home=_APP_HOME,
                    plugin_source_roots=(),
                    mounted_runtime=self.runtime,
                    verified_authority_scope=scope,
                    consumed_run_executor=self.executor,
                    presenter_registry=None,
                    shell_origin=None,
                )

    def test_disabled_cli_selected_http_preparation_omits_web_context(self) -> None:
        result = _prepare_result(web=False)
        owner = self._factory().create_owner()
        preparation = _preparation(result)
        with patch.object(
            owner_module,
            "prepare_memory_disabled_local_http_sequential_run",
            return_value=preparation,
        ) as prepare:
            projected = owner.prepare(result.challenge_packet.prepare_request)
        self.assertEqual(projected.state, SequentialRunInitialChallengePreparationState.PREPARED)
        self.assertIs(projected.prepare_result, result)
        self.assertIsNone(prepare.call_args.kwargs["shell_origin"])
        self.assertIsNone(prepare.call_args.kwargs["presenter_registry"])
        self.assertIs(prepare.call_args.kwargs["runtime_scope"], owner._runtime_scope)
        self.assertIs(prepare.call_args.kwargs["vault"], self.vault)
        self._close_stub_owner(owner)

    def test_bound_web_preparation_passes_exact_explicit_selectors_and_context(self) -> None:
        owner = self._factory().create_owner()
        request = _prepare_request(web=True, memory_mode="bound")
        unavailable = LocalHttpSequentialRunPreparationResult(
            state=SequentialRunInitialChallengePreparationState.UNAVAILABLE,
            reason=(
                LocalHttpSequentialRunPreparationReason.MEMORY_ACTIVE_GENERATION_VECTOR_SPACE_MISMATCH
            ),
            prepared=None,
        )
        with patch.object(
            owner_module,
            "prepare_memory_bound_local_http_sequential_run",
            return_value=unavailable,
        ) as prepare:
            projected = owner.prepare(request)
        arguments = prepare.call_args.kwargs
        self.assertEqual(projected.state, SequentialRunInitialChallengePreparationState.UNAVAILABLE)
        self.assertIs(
            projected.reason,
            LocalHttpSequentialRunPreparationReason.MEMORY_ACTIVE_GENERATION_VECTOR_SPACE_MISMATCH,
        )
        self.assertIsNone(projected.prepare_result)
        self.assertEqual(arguments["memory_recall_provider_id"], "memory.recall.example")
        self.assertEqual(arguments["memory_observe_provider_id"], "memory.observe.example")
        self.assertEqual(arguments["memory_scope_id"], "memory.scope.example")
        self.assertIs(arguments["presenter_registry"], owner._presenter_registry)
        self.assertEqual(arguments["shell_origin"], _SHELL_ORIGIN)
        owner.close()

    def test_initial_approval_and_classification_own_only_approved_custody(self) -> None:
        owner, result = self._prepared_owner()
        command = _initial_command(result)
        with (
            patch.object(
                owner_module,
                "apply_verified_web_local_http_sequential_run_decision",
                return_value=_approval_result(
                    SequentialRunApprovalDecisionResultState.ALREADY_DECIDED
                ),
            ),
            patch.object(
                owner_module,
                "classify_local_http_sequential_run_initial_approval",
                return_value=_approval_result(SequentialRunApprovalDecisionResultState.APPROVED),
            ) as classify,
        ):
            replay = owner.decide_initial_approval(command)
        self.assertEqual(
            replay.result.state, SequentialRunApprovalDecisionResultState.ALREADY_DECIDED
        )
        self.assertEqual(
            replay.ownership_disposition,
            SequentialHttpChallengeOwnershipDisposition.RETAIN_PREPARED,
        )
        classify.assert_called_once()

        with patch.object(
            owner_module,
            "classify_local_http_sequential_run_initial_approval",
            return_value=_approval_result(SequentialRunApprovalDecisionResultState.DENIED),
        ):
            terminal = owner.classify_initial_approval()
        self.assertEqual(
            terminal.ownership_disposition,
            SequentialHttpChallengeOwnershipDisposition.ABANDON,
        )
        self._close_stub_owner(owner)

    def test_every_known_nonapproved_initial_decision_abandons_custody(self) -> None:
        for state in (
            SequentialRunApprovalDecisionResultState.DENIED,
            SequentialRunApprovalDecisionResultState.EXPIRED,
            SequentialRunApprovalDecisionResultState.UNAVAILABLE,
            SequentialRunApprovalDecisionResultState.OUTCOME_UNKNOWN,
        ):
            with self.subTest(state=state):
                owner, result = self._prepared_owner()
                with patch.object(
                    owner_module,
                    "apply_verified_web_local_http_sequential_run_decision",
                    return_value=_approval_result(state),
                ):
                    outcome = owner.decide_initial_approval(_initial_command(result))
                self.assertEqual(
                    outcome.ownership_disposition,
                    SequentialHttpChallengeOwnershipDisposition.ABANDON,
                )
                self._close_stub_owner(owner)

    def test_start_preflight_returns_only_exact_correlated_input(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / "uživatel-žluťoučký" / ".branespace"
            authority_scope = f"app_home:{home}"
            result = _prepare_result(web=False, authority_scope=authority_scope)
            owner = self._factory(
                web=False,
                home=home,
                authority_scope=authority_scope,
            ).create_owner()
            with patch.object(
                owner_module,
                "prepare_memory_disabled_local_http_sequential_run",
                return_value=_preparation(result),
            ):
                owner.prepare(result.challenge_packet.prepare_request)
            expected = _start_input(result)
            command = SequentialHttpStartCommand(result.challenge_packet)
            with patch.object(
                owner_module,
                "preflight_local_http_sequential_run_start",
                return_value=expected,
            ) as preflight:
                observed = owner.preflight_start(
                    command,
                    verified_authority_scope=authority_scope,
                )
            self.assertEqual(observed, expected)
            preflight.assert_called_once()
            self._close_stub_owner(owner)

    def test_start_consumes_before_exact_identity_and_opaque_custody_handoff(self) -> None:
        owner, result = self._prepared_owner()
        initialized = _consumed_initial_result(result)
        publication = object.__new__(SequentialHttpLiveControlPublication)
        activity_sink = _bind_sequential_agent_activity_sink(lambda _kind, _payload: None)
        self.executor.expected_scope = owner._runtime_scope
        with patch.object(
            owner_module,
            "consume_approved_local_http_sequential_run",
            return_value=initialized,
        ) as consume:
            observed = owner.start(
                SequentialHttpStartCommand(result.challenge_packet),
                live_control=publication,
                activity_sink=activity_sink,
            )
        self.assertEqual(observed, self.executor.result)
        consume.assert_called_once()
        self.assertEqual(len(self.executor.calls), 1)
        identity, custody, supplied_publication = self.executor.calls[0]
        self.assertEqual(
            identity,
            SequentialHttpConsumedRunIdentity(
                challenge_id=_id(1),
                invocation_id=_id(2),
                job_id=_id(20),
                run_id=_id(21),
                delegation_id=_id(22),
                memory_mode="disabled",
            ),
        )
        self.assertIs(custody, initialized.live_custody)
        self.assertIs(supplied_publication, publication)
        self.assertEqual(self.executor.activity_sinks, [activity_sink])
        self.assertTrue(owner._runtime_scope.active)
        owner.close()
        self.assertFalse(owner._runtime_scope.active)

    def test_noninitialized_consume_never_reaches_executor_and_requires_classification(
        self,
    ) -> None:
        owner, result = self._prepared_owner()
        expired = SequentialRunInitialChallengeResult(
            state=SequentialRunInitialChallengeState.EXPIRED,
            reason="expired",
            challenge=None,
            live_custody=None,
        )
        with (
            patch.object(
                owner_module,
                "consume_approved_local_http_sequential_run",
                return_value=expired,
            ),
            self.assertRaises(SequentialHttpChallengeStartError) as raised,
        ):
            owner.start(
                SequentialHttpStartCommand(result.challenge_packet),
                live_control=object.__new__(SequentialHttpLiveControlPublication),
            )
        self.assertEqual(
            raised.exception.disposition,
            SequentialHttpChallengeStartDisposition.CLASSIFY_DURABLE_STATE,
        )
        self.assertEqual(self.executor.calls, [])
        owner.close()

    def test_executor_cannot_substitute_consumed_lifecycle_identity(self) -> None:
        owner, result = self._prepared_owner()
        initialized = _consumed_initial_result(result)
        payload = _execution_result().to_payload()
        payload["run_id"] = _id(99)
        self.executor.result = parse_agent_run_sequential_command_result(
            payload,
            command_namespace=AgentRunSequentialCommandNamespace.START,
        )
        with (
            patch.object(
                owner_module,
                "consume_approved_local_http_sequential_run",
                return_value=initialized,
            ),
            self.assertRaises(SequentialHttpChallengeStartError) as raised,
        ):
            owner.start(
                SequentialHttpStartCommand(result.challenge_packet),
                live_control=object.__new__(SequentialHttpLiveControlPublication),
            )
        self.assertEqual(
            raised.exception.disposition,
            SequentialHttpChallengeStartDisposition.OUTCOME_UNKNOWN,
        )
        owner.close()

    def test_abandon_retries_prepared_revocation_after_scope_is_already_closed(self) -> None:
        owner, _result = self._prepared_owner()
        revoke = Mock(side_effect=[RuntimeError("first"), None])
        with patch.object(
            owner_module,
            "abandon_prepared_local_http_sequential_run",
            revoke,
        ):
            with self.assertRaises(SequentialHttpChallengeOwnerUnavailableError):
                owner.abandon(SequentialHttpChallengeAbandonReason.HOST_SHUTDOWN)
            self.assertFalse(owner._runtime_scope.active)
            owner.abandon(SequentialHttpChallengeAbandonReason.HOST_SHUTDOWN)
            owner.close()
        self.assertEqual(revoke.call_count, 2)

    def test_owner_is_thread_affine_noncopyable_and_redacted(self) -> None:
        owner = self._factory(web=False).create_owner()
        failures: list[BaseException] = []

        def foreign_call() -> None:
            try:
                owner.classify_initial_approval()
            except BaseException as exc:
                failures.append(exc)

        thread = threading.Thread(target=foreign_call)
        thread.start()
        thread.join()
        self.assertEqual(len(failures), 1)
        self.assertIsInstance(failures[0], SequentialHttpChallengeOwnerUnavailableError)
        self.assertEqual(repr(owner), "<ProductionSequentialHttpChallengeOwner material=redacted>")
        with self.assertRaises(TypeError):
            copy.copy(owner)
        owner.close()


if __name__ == "__main__":
    unittest.main()
