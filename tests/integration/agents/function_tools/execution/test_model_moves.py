"""Actual mounted model and Agent registration, scoped grants, and SQLite model Moves.

The outer session is an explicit fixture: production retained-role/egress
composition is not claimed by these tests. No paid model or secret is used.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SequentialAgentModelCallbackIdentity,
    SequentialAgentModelCallbackUnavailable,
    SequentialAgentModelLayoutReference,
    SequentialAgentResolvedModelLayout,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveOutcomeUnknown,
)
from branespace.app.services.agents.tools.authority.admission import (
    FunctionToolAdmissionError,
    FunctionToolLeafScope,
    FunctionToolRunAdmission,
    FunctionToolRuntimeEvidence,
)
from branespace.app.services.agents.tools.execution.custody import (
    RunToolCustody,
    ToolCustodyError,
)
from branespace.app.services.agents.tools.execution.local import (
    LocalFunctionToolExecutor,
    LocalToolSettlement,
)
from branespace.app.services.agents.tools.execution.model import (
    _BoundFunctionToolModel,
)
from branespace.app.services.agents.tools.execution.model_moves import FunctionToolModelMoves
from branespace.app.services.agents.tools.execution.operations import (
    FunctionToolInvocationJournal,
)
from branespace.app.services.agents.tools.preparation.model import (
    prepare_function_tool_model,
)
from branespace.app.services.agents.tools.preparation.tools import (
    resolve_typed_tool_projection,
)
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.governance.connection_context import ProviderInvocationContext
from branespace.data_layer.sqlite.agents.delegations.tool_operation_approvals import (
    SQLiteToolOperationApprovalStore,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AgentRunSequentialRuntimeRequirementDescriptor,
    agent_run_sequential_contract_digest,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.governance.agent_run_policy import AgentRunPolicySnapshot
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from branespace.kernel.domain.tools.agent.authority.scopes import (
    FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.tools.agent.execution.operations import RunToolLimits
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.contract.tools.agent.test_run_approvals import DIGEST, approval_payload
from tests.contract.tools.agent.test_worker_session_v2 import function_session_binding
from tests.integration.agents.function_tools.profiles import test_tool_options as fixture
from tests.integration.agents.function_tools.profiles.test_saved_presets import document
from tests.support.extensions.contract_sidecars import base_manifest_data
from tests.support.substrate.home import sqlite_session
from tools.repository.repository_paths import REPOSITORY_ROOT

AGENT_PLUGIN = "ai.branespace.fixture.function_agent"
AGENT_PROVIDER = AGENT_PLUGIN + ".default"
PRIVATE_INPUT = "model input must never be durable"
PRIVATE_OUTPUT = "private model response"
PRIVATE_TOOL_RESULT = "private collection result"
WORKER_SOURCE = (
    'def handle(request, context):\n    raise AssertionError("Fixture worker is not launched.")\n'
)


class _OuterSession:
    """Fixture-only retained-role and egress boundary; never a production session."""

    def __init__(self):
        self.current = True
        self.delivery = True

    def require_callback_delegation_revision(self, **values):
        if not self.current:
            raise ValueError("private stale session")
        return 1

    def require_model_start_lifetime(self, identity):
        if not self.current:
            raise ValueError("private stale session")

    def model_effect_currentness(self, **values):
        return None if self.current else "authority_denied"

    def accept_callback_settlement(self, **values):
        return self.delivery and self.current

    def require_frame_delivery_currentness(self, moves):
        if not moves or not self.delivery or not self.current:
            raise ValueError("fixture destination disclosure denied")


class FunctionToolModelMoveTests(unittest.TestCase):
    def setUp(
        self,
        *,
        profile=FUNCTION_TOOLS_PROFILE,
        artifacts=(),
        session_initializer=None,
        model_policy: AgentRunPolicySnapshot | None = None,
    ):
        # Staged code reads only a disposable fixture control file. Changing a
        # response does not mutate registered source/artifact identity.
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.control = Path(temporary.name).resolve() / "model.json"
        self.tool_handler_source = f"""
def handle(request):
    return {{"schema_version": 1, "text": {PRIVATE_TOOL_RESULT!r}, "private_trace": "discarded private tool trace"}}
"""
        self.model_handler_source = f"""
import json
def handle(request, context):
    destination = Path({str(self.control)!r})
    value = json.loads(destination.read_text())
    with destination.with_suffix(".calls").open("a") as out:
        value_json = json.dumps(dict(request.payload),
            default=lambda item: dict(item) if hasattr(item, "items") else list(item))
        out.write(value_json + "\\n")
    if value == "raise":
        raise RuntimeError("private provider error")
    return value
"""
        fixture.FunctionToolOptionsTests.setUp(self)
        self.set_response(
            {
                "schema_version": 1,
                "response_kind": "assistant",
                "assistant_text": PRIVATE_OUTPUT,
                "stop_reason": "complete",
            }
        )
        self.profile, self.artifacts = profile, artifacts
        requirement = AgentRunSequentialRuntimeRequirementDescriptor(
            provider_id=AGENT_PROVIDER, provider_plugin_id=AGENT_PLUGIN, execution_profile=profile
        )
        agent_ref = {
            "steward_plugin_id": "ai.branespace.core.agent_runtime",
            "contract_id": self.profile,
            "contract_digest": agent_run_sequential_contract_digest(self.profile),
        }
        model_ref = {
            "steward_plugin_id": "ai.branespace.core.models",
            "contract_id": requirement.payload["model_contract_id"],
            "contract_digest": requirement.payload["model_contract_digest"],
        }
        shutil.copytree(
            REPOSITORY_ROOT / "plugins" / "core.agent_runtime", self.root / "core.agent_runtime"
        )
        manifest = base_manifest_data(
            plugin_id=AGENT_PLUGIN,
            plugin_type="provider",
            entrypoints={"python": "runtime:register"},
            capabilities={
                "provides": [
                    {"name": "agent.run", "risk_class": "high", "contract_references": [agent_ref]}
                ],
                "requires": ["model.infer"],
                "contract_requirements": [{"name": "model.infer", "accepts": [model_ref]}],
            },
        )
        manifest["runtime_artifacts"] = ["runtime.py", "worker.py"]
        fixture._install(
            self.root,
            self.home,
            AGENT_PLUGIN,
            manifest,
            f"""
def register(context):
    context.provide_capability(provider_id={AGENT_PROVIDER!r}, capability_name="agent.run", risk_class="high")
    context.declare_provider_contract(provider_id={AGENT_PROVIDER!r}, **{agent_ref!r})
    context.declare_agent_run_worker_handler(provider_id={AGENT_PROVIDER!r},
        execution_profile={self.profile!r}, staged_module_name="worker",
        handler_name="handle", host_derived_tool_leaf_requirements=True)
""",
            extra_files={"worker.py": WORKER_SOURCE},
        )
        asyncio.run(self.mounted.stop())
        runtime = load_plugin_runtime_providers(home=self.home, plugin_source_roots=(self.root,))
        self.mounted = mount_plugin_runtime(
            home=self.home, source_roots=(self.root,), loading_result=runtime
        )
        self.evidence = FunctionToolRuntimeEvidence(
            runtime,
            tuple(
                ActivatedPluginManifest(
                    plugin_id=item.plugin_id,
                    manifest=(
                        manifest := PluginManifest.from_mapping(
                            json.loads((self.root / item.plugin_id / "plugin.json").read_text())
                        )
                    ),
                    name=manifest.name,
                    version=manifest.version,
                    manifest_path=self.root / item.plugin_id / "plugin.json",
                    manifest_digest=manifest_contract_digest(manifest),
                    runtime_artifact_revision=item.runtime_artifact_revision,
                )
                for item in runtime.activated_manifest_digests
                if (self.root / item.plugin_id / "plugin.json").exists()
            ),
        )
        catalog = fixture.FunctionToolOptionsCatalog(
            home=self.home, plugin_source_roots=(self.root,), mounted_runtime=self.mounted
        )
        self.addCleanup(catalog.close)
        query = fixture.QUERY | {"model_contract_id": requirement.payload["model_contract_id"]}
        snapshot = catalog.issue(**query)
        self.bindings = catalog.resolve(
            tool_options_snapshot_id=snapshot.tool_options_snapshot_id,
            binding_ids=[snapshot.options[0].binding_id],
            **query,
        )
        self.document = replace(
            document(execution_profile=profile),
            agent_provider_id=AGENT_PROVIDER,
            agent_provider_plugin_id=AGENT_PLUGIN,
            model_provider_id=fixture.MODEL_PROVIDER,
            model_provider_plugin_id=fixture.MODEL_PLUGIN,
            model_id=fixture.MODEL_ID,
            function_tool_bindings=self.bindings,
        )
        self.prepared_model = prepare_function_tool_model(
            home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=self.mounted,
            document=self.document,
        )
        value = function_session_binding(profile)
        for key in (
            "agent_provider_id",
            "agent_provider_plugin_id",
            "model_provider_id",
            "model_provider_plugin_id",
            "model_id",
        ):
            value[key] = getattr(self.document, key)
        for prefix, plugin in (("agent", AGENT_PLUGIN), ("model", fixture.MODEL_PLUGIN)):
            activation = next(
                item for item in runtime.activated_manifest_digests if item.plugin_id == plugin
            )
            value[prefix + "_manifest_digest"] = activation.manifest_digest
            value[prefix + "_runtime_artifact_revision"] = activation.runtime_artifact_revision
        self.scope = self.prepared_model.authority_scope
        value.update(
            model_authority_scope_digest=self.scope.digest,
            model_tools_authority_scope=to_json_compatible(self.scope.payload),
            function_tool_bindings=[
                to_json_compatible(item.payload) for item in self.bindings.bindings
            ],
            function_tool_binding_set_digest=self.bindings.digest,
            runtime_requirement_digest=AgentRunSequentialRuntimeRequirementDescriptor(
                provider_id=AGENT_PROVIDER,
                provider_plugin_id=AGENT_PLUGIN,
                execution_profile=self.profile,
            ).digest,
        )
        self.binding = SequentialAgentRunBinding(value)
        self.connection = connect_database(database_path(self.home))
        self.addCleanup(self.connection.close)
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.storage = sqlite_session(self.connection, self.transactions)
        self.history = self.storage.history.current()
        # Derived fixtures remount their plugin generation. Their independently
        # owned Run storage must not borrow the stopped mount's connection owner.
        selected_storage = self.enterContext(select_core_storage(self.home))
        self.run_storage = RunStorage(selected_storage.conversation_storage(), self.history)
        self.addCleanup(self.run_storage.close)
        self.store, self.events = (
            SQLiteRuntimeStore(self.connection),
            SQLiteEventStore(self.connection),
        )
        self.runtime = RuntimeService(
            runtime=self.store, events=self.events, transactions=self.transactions
        )
        if model_policy is not None:
            # Canonical initialization captures the persisted current policy.
            # Install an explicitly requested fixture policy before that owner
            # runs, and retain its real revision for the callback constructor.
            with self.storage.transaction() as scope:
                current = self.storage.agent_run_policy.inspect()
                model_policy = self.storage.agent_run_policy.replace_policy(
                    expected_revision=current.revision,
                    policy=model_policy.policy,
                    scope=scope,
                )
        else:
            with self.storage.read_snapshot():
                model_policy = self.storage.agent_run_policy.inspect()
        if session_initializer is None:
            from tests.integration.agents.function_tools.execution.test_session_authority import (
                initialize_session,
            )

            session_initializer = initialize_session
        # Model claim writers consume the canonical delegation and Move-prefix
        # projection. A manually assembled Job/Run is not an admitted session.
        self.claim = session_initializer(
            home=self.home, binding=self.binding, storage_provider=self.run_storage.provider
        )
        self.job, self.run = self.claim.job, self.claim.run
        job, run = self.job, self.run
        self.worker = str(uuid4())
        self.outer = _OuterSession()
        from branespace.kernel.domain.tools.agent.authority.execution_authority import (
            TypedToolExecutionAuthorityScope,
        )
        from branespace.kernel.domain.tools.agent.authority.read_authority import (
            TypedToolReadAuthorityScope,
        )

        tool_binding = self.bindings.bindings[0]
        scope_type = (
            TypedToolExecutionAuthorityScope
            if tool_binding.payload["schema_version"] == 2
            else TypedToolReadAuthorityScope
        )
        scope = scope_type(tool_binding)
        self.leaf = FunctionToolLeafScope(scope.schema_id, scope.payload)
        self.admission = FunctionToolRunAdmission(
            storage=self.run_storage,
            expected_history=self.history,
            binding=self.binding,
            job_id=job.id,
            run_id=run.id,
            worker_generation=self.worker,
            leaf_scopes=(self.leaf,),
            read_initial_boundary=self.current_boundary,
            read_current_boundary=self.current_boundary,
        )
        self.addCleanup(self.admission.close)
        self.grants = SQLiteScopedPermissionGrantStore(self.connection)
        from branespace.kernel.services.permissions.scoped_grants import (
            ScopedPermissionGrantService,
        )

        grant_service = ScopedPermissionGrantService(
            grants=self.grants,
            events=self.events,
            transactions=self.transactions,
        )
        with self.transactions.transaction() as scope:
            for capability, risk, authority in (
                ("model.infer", RiskClass.HIGH, self.scope),
                ("model.infer", RiskClass.HIGH, self.admission.context_egress_scope),
                (
                    tool_binding.payload["capability_name"],
                    RiskClass(tool_binding.payload["effective_policy"]["risk_floor"]),
                    self.leaf,
                ),
                ("agent.run.tool_use", RiskClass.CRITICAL, self.admission.agent_use_scopes[0]),
            ):
                grant_service.grant_in_current_transaction(
                    scope=scope,
                    caller_plugin_id=AGENT_PLUGIN,
                    capability_name=capability,
                    risk_class=risk,
                    authority_scope_schema_id=authority.schema_id,
                    authority_scope=authority.payload,
                    authority_scope_digest=authority.digest,
                    actor_id="local.node.operator",
                )
        with self.run_storage.write("fixture_requirements") as phase:
            self.requirements = self.admission.derive_requirements(phase=phase, scope=phase.scope)
        self.now = datetime(2026, 9, 6, 12, tzinfo=UTC)
        self.deadline = (self.now + timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.custody = RunToolCustody(
            bindings=self.bindings,
            run_id=run.id,
            worker_generation=self.worker,
            model_scope=self.scope,
            tool_scopes=self.admission.agent_use_scopes,
            expires_at=self.deadline,
            **(
                {"maximum_model_rounds": model_policy.policy.maximum_model_rounds}
                if model_policy is not None
                else {}
            ),
        )
        self.identity = SequentialAgentModelCallbackIdentity(
            invocation_id=self.claim.job.payload["invocation_id"] if self.claim else str(uuid4()),
            job_id=job.id,
            run_id=run.id,
            initiator=AgentRunInitiator.for_local_operator(command_origin="local.cli").payload,
            agent_provider_id=AGENT_PROVIDER,
            agent_provider_plugin_id=AGENT_PLUGIN,
            binding_digest=self.binding.digest,
            authority_scope_schema_id="agent.run.sequential.authority_scope.v1",
            authority_scope_digest=self.claim.authority_scope.digest
            if self.claim
            else "sha256:" + "1" * 64,
            delegation_id=self.claim.delegation.delegation_id if self.claim else str(uuid4()),
            delegation_scope_digest=self.claim.delegation.scope.digest
            if self.claim
            else "sha256:" + "2" * 64,
            delegation_revision_at_admission=1,
            model_provider_id=fixture.MODEL_PROVIDER,
            model_provider_plugin_id=fixture.MODEL_PLUGIN,
            model_id=fixture.MODEL_ID,
            model_authority_scope_schema_id=self.scope.schema_id,
            model_authority_scope_digest=self.scope.digest,
            memory_mode="disabled",
            worker_generation_id=self.worker,
            execution_profile=self.profile,
        )
        self.bound = _BoundFunctionToolModel(**self.bound_arguments())
        with self.bound._storage.read("test.run.initialize") as phase:
            self.moves = FunctionToolModelMoves(
                phase=phase,
                bound=self.bound,
                deadline=self.deadline,
                utc_now=lambda: self.now,
                model_policy=model_policy,
            )
        self.addCleanup(self.moves.close)

    def current_boundary(self, scope, selected, *, phase):
        self.run_storage.require_phase(phase, scope=scope)
        if not self.outer.current:
            raise ValueError("private outer boundary")
        self.assertTrue(set(selected) <= {item.digest for item in self.bindings.bindings})
        return self.evidence

    def bound_arguments(self):
        return dict(
            artifact_inputs=self.artifacts,
            home=self.home,
            plugin_source_roots=(self.root,),
            document=self.document,
            prepared=self.prepared_model,
            admission=self.admission,
            custody=self.custody,
            identity=self.identity,
            session=self.outer,
            storage=self.run_storage,
            expected_history=self.history,
        )

    def set_response(self, response):
        self.control.write_text(json.dumps(response))

    def invoke(self, **changes):
        return self.moves.invoke(
            **(
                dict(
                    layout=SequentialAgentResolvedModelLayout(
                        references=(SequentialAgentModelLayoutReference("base", 0),),
                        text_inputs=(PRIVATE_INPUT,),
                    ),
                    generation={},
                    transcript=self.custody.transcript_handle(),
                )
                | changes
            )
        )

    def requests(self):
        path = self.control.with_suffix(".calls")
        return (
            []
            if not path.exists()
            else [json.loads(line) for line in path.read_text().splitlines()]
        )

    def revoke_model(self):
        with self.transactions.transaction():
            self.grants.revoke(
                caller_plugin_id=AGENT_PLUGIN,
                capability_name="model.infer",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id=self.scope.schema_id,
                authority_scope_digest=self.scope.digest,
                revoked_by="local.node.operator",
            )

    def test_model_revocation_before_admission_creates_no_move_or_disclosure(self):
        self.revoke_model()
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            self.invoke()
        self.assertEqual(self.requests(), [])
        self.assertEqual(self.store.list_moves_for_run(self.run.id), ())

    def test_late_revocation_before_handler_settles_known_failure_without_provider_call(self):
        release = self.custody.release_for_model

        def revoke_after_release(*args, **kwargs):
            value = release(*args, **kwargs)
            self.revoke_model()
            return value

        with (
            patch.object(self.custody, "release_for_model", side_effect=revoke_after_release),
            self.assertRaises(SequentialAgentModelCallbackUnavailable),
        ):
            self.invoke()
        self.assertEqual(self.requests(), [])
        self.assertIs(self.store.list_moves_for_run(self.run.id)[0].state, MoveState.FAILED)

    @contextmanager
    def lost_commit_ack(self, method, operation=None):
        writer = getattr(RunStorage, method)
        lost = []

        @contextmanager
        def unacknowledged(owner, *args):
            with writer(owner, *args) as phase:
                yield phase
            if owner is self.run_storage and (operation is None or args == (operation,)):
                lost.append(True)
                raise TransactionCommitOutcomeUnknownError("synthetic lost acknowledgement")

        try:
            with patch.object(RunStorage, method, unacknowledged):
                yield
        finally:
            self.assertEqual(lost, [True])

    def test_lost_intent_ack_preserves_running_prefix_without_provider_call(self):
        with (
            self.lost_commit_ack("model_start_writer"),
            self.assertRaises(SequentialMoveOutcomeUnknown),
        ):
            self.invoke()
        self.assertEqual(self.requests(), [])
        self.assertIs(self.store.list_moves_for_run(self.run.id)[0].state, MoveState.RUNNING)

    def test_lost_terminal_ack_never_releases_or_replays_known_response(self):
        with (
            self.lost_commit_ack("write", "model_move_settle"),
            self.assertRaises(SequentialMoveOutcomeUnknown),
        ):
            self.invoke()
        self.assertEqual(len(self.requests()), 1)
        self.assertIs(self.store.list_moves_for_run(self.run.id)[0].state, MoveState.COMPLETED)
        with self.assertRaises(ToolCustodyError):
            self.custody.transcript_handle()
        with self.assertRaises((ToolCustodyError, SequentialAgentModelCallbackUnavailable)):
            self.invoke()
        self.assertEqual(len(self.requests()), 1)

    def test_failed_live_receipt_capture_after_t1_keeps_running_move_and_no_effect(self):
        with (
            patch(
                "branespace.app.services.agents.tools.execution.model_moves.SequentialMoveRecord",
                side_effect=ValueError("synthetic live receipt capture failure"),
            ),
            self.assertRaises(SequentialMoveOutcomeUnknown),
        ):
            self.invoke()
        self.assertEqual(self.requests(), [])
        self.assertIs(self.store.list_moves_for_run(self.run.id)[0].state, MoveState.RUNNING)
        self.assertEqual(self.moves._records, [])

    def test_cross_run_or_worker_custody_cannot_be_attached_to_identical_model(self):
        for run_id, worker in ((str(uuid4()), self.worker), (self.run.id, str(uuid4()))):
            custody = RunToolCustody(
                bindings=self.bindings,
                run_id=run_id,
                worker_generation=worker,
                model_scope=self.scope,
                tool_scopes=self.admission.agent_use_scopes,
                expires_at=self.deadline,
            )
            with self.assertRaises(ToolCustodyError):
                _BoundFunctionToolModel(**(self.bound_arguments() | {"custody": custody}))
            custody.close()
        self.assertEqual(self.requests(), [])

    def test_mixed_response_is_invalid_and_persists_no_private_provider_fields(self):
        self.set_response(
            {
                "schema_version": 1,
                "response_kind": "assistant",
                "assistant_text": PRIVATE_OUTPUT,
                "stop_reason": "complete",
                "proposal": {
                    "tool_alias": "tool_0001",
                    "arguments_json": "private malformed argument",
                },
            }
        )
        with (
            self.assertLogs(level="WARNING") as logs,
            self.assertRaises(SequentialAgentModelCallbackUnavailable),
        ):
            self.invoke()
        self.assertEqual(len(self.requests()), 1)
        self.assertIs(self.store.list_moves_for_run(self.run.id)[0].state, MoveState.FAILED)
        payload = json.dumps(
            [to_json_compatible(event.payload) for event in self.events.list_events()]
        )
        self.assertNotIn(PRIVATE_OUTPUT, payload)
        self.assertNotIn("private malformed argument", payload)
        self.assert_failure_log(
            logs,
            phase="model_response",
            outcome="response_invalid",
            private="private malformed argument",
        )

    def test_sanitized_batch_rejection_completes_model_move_without_tool_move(self):
        self.set_response(
            {
                "schema_version": 1,
                "response_kind": "malformed_proposal",
                "malformed_reason": "proposal_batch_unsupported",
            }
        )
        result = self.invoke()
        self.assertIs(result.move.state, MoveState.COMPLETED)
        self.assertEqual(result.response.payload["response_kind"], "malformed_proposal")
        self.assertEqual(self.store.list_moves_for_run(self.run.id), (result.move,))

    def test_stale_available_option_never_creates_a_move(self):
        self.unavailable.touch()
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            self.invoke()
        self.assertEqual(self.requests(), [])
        self.assertEqual(self.store.list_moves_for_run(self.run.id), ())

    def test_session_loss_after_settlement_suppresses_response_and_erases_custody(self):
        self.outer.delivery = False
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            self.invoke()
        self.assertEqual(len(self.requests()), 1)
        self.assertIs(self.store.list_moves_for_run(self.run.id)[0].state, MoveState.COMPLETED)
        with self.assertRaises(ToolCustodyError):
            self.custody.transcript_handle()

    def test_real_mounted_model_completes_two_serial_moves_before_releasing_private_response(self):
        for ordinal in (1, 2):
            result = self.invoke()
            self.assertEqual(result.response.payload["assistant_text"], PRIVATE_OUTPUT)
            self.assertEqual(result.move.sequence, ordinal)
            self.assertIs(result.move.state, MoveState.COMPLETED)
        self.assertEqual(len(self.requests()), 2)
        self.assertEqual(self.requests()[0]["tool_exchange"], [])
        self.assertEqual(self.requests()[0]["model"], {"requested_model_id": fixture.MODEL_ID})
        self.assertEqual(
            self.requests()[0]["tool_definition_set_digest"],
            self.scope.payload["tool_context"]["tool_definition_set_digest"],
        )
        payload = json.dumps(
            [to_json_compatible(event.payload) for event in self.events.list_events()]
        )
        for private in (PRIVATE_INPUT, PRIVATE_OUTPUT, '"tool_definitions"', '"tool_exchange"'):
            self.assertNotIn(private, payload)
        self.assertEqual(
            len(
                self.events.list_events_by_type(event_types=("kernel.model.invocation.completed",))
            ),
            2,
        )

    def execute_proposed_tool(self):
        arguments = {"document_id": "private-request-marker"}
        self.set_response(
            {
                "schema_version": 1,
                "response_kind": "tool_proposal",
                "proposal": {"tool_alias": "tool_0001", "arguments_json": json.dumps(arguments)},
            }
        )
        source = self.invoke()
        call_id = str(uuid4())
        proposal = self.custody.admit_proposal(
            source_model_move_id=source.move.id,
            model_call_id=call_id,
            **source.response.payload["proposal"],
        )
        binding = self.bindings.bindings[0]
        raw = approval_payload()
        raw.update(
            execution_profile=self.profile,
            approval_id=str(uuid4()),
            challenge_id=str(uuid4()),
            nonce=str(uuid4()),
            job_id=self.job.id,
            run_id=self.run.id,
            worker_generation=self.worker,
            source_model_move_id=source.move.id,
            proposal_id=call_id,
            saved_profile_tool_binding_set_digest=self.bindings.digest,
            saved_profile_tool_binding_digest=binding.digest,
            agent_use_scope_digest=self.admission.agent_use_scopes[0].digest,
            leaf_scope_schema_id=self.leaf.schema_id,
            leaf_scope_digest=self.leaf.digest,
            leaf_consumer_requirement_digest=self.requirements[0].digest,
            provider={key: binding.payload[key] for key in raw["provider"]},
            destination_model={
                "provider_id": self.identity.model_provider_id,
                "provider_plugin_id": self.identity.model_provider_plugin_id,
                "model_id": self.identity.model_id,
                "authority_scope_schema_id": self.scope.schema_id,
                "authority_scope_digest": self.scope.digest,
            },
            canonical_request_digest=binding.request_commitment(arguments),
            issued_at=self.now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            deadline=self.deadline,
        )
        prepared = ToolOperationApproval(raw)
        approved = prepared.transition(
            "approved",
            expected_revision=1,
            now=raw["issued_at"],
            presenter_decision_proof_digest=DIGEST,
        )
        approvals = SQLiteToolOperationApprovalStore(
            self.connection, transactions=self.transactions
        )
        with self.transactions.transaction() as scope:
            approvals.create_prepared(scope=scope, approval=prepared)
            approvals.compare_and_set(
                scope=scope,
                expected=prepared,
                replacement=approved,
                transitioned_at=raw["issued_at"],
            )
        journal = FunctionToolInvocationJournal(
            storage=self.run_storage,
            expected_history=self.history,
            bindings=self.bindings,
            limits=RunToolLimits.from_bindings(
                self.bindings, issued_at=raw["issued_at"], deadline=self.deadline
            ),
            run_id=self.run.id,
            worker_generation=self.worker,
            requirements=self.requirements,
            agent_use_scopes=self.admission.agent_use_scopes,
            leaf_scopes=((self.leaf.schema_id, self.leaf.digest),),
            model_scope=self.scope,
            require_current=self.admission.require_current,
            utc_now=lambda: self.now,
        )
        self.addCleanup(journal.close)
        projection = resolve_typed_tool_projection(
            self.evidence.runtime, projection_id=binding.payload["projection_id"]
        )
        executor = LocalFunctionToolExecutor(
            bindings=self.bindings,
            custody=self.custody,
            journal=journal,
            prepared=((projection, lambda response: LocalToolSettlement("succeeded")),),
        )
        self.addCleanup(executor.close)
        result = executor.invoke(
            proposal=proposal.handle,
            tool=proposal.tool,
            arguments=proposal.arguments,
            approval=approved,
        )
        self.assertEqual(result.observation.payload["settlement"], "succeeded")
        self.assertIs(self.store.list_moves_for_run(self.run.id)[-1].state, MoveState.COMPLETED)
        return result

    def test_actual_tool_move_and_private_result_feed_the_next_exact_model(self):
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        self.execute_proposed_tool()
        self.set_response(
            {
                "schema_version": 1,
                "response_kind": "assistant",
                "assistant_text": PRIVATE_OUTPUT,
                "stop_reason": "complete",
            }
        )
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with meter.enabled(), meter.measure("next_model"):
            result = self.invoke()
        self.assertTrue(meter.report()["valid"])
        acquisitions = [
            call
            for call in meter.calls
            if call["method"] == "execute"
            and not call["driver_internal"]
            and any("tool_invocations/readback_set.py:" in site for site in call["sites"])
            and any(site.endswith(":_require_completed_prefix") for site in call["sites"])
        ]
        self.assertEqual(len(acquisitions), 1)
        self.assertEqual(result.move.sequence, 3)
        self.assertEqual(
            [move.move_type for move in self.store.list_moves_for_run(self.run.id)],
            [
                "agent.run.model_inference.v1",
                "agent.run.tool_invocation.v1",
                "agent.run.model_inference.v1",
            ],
        )
        exchange = self.requests()[-1]["tool_exchange"]
        self.assertEqual([entry["kind"] for entry in exchange], ["proposal", "success"])
        self.assertEqual(
            json.loads(exchange[-1]["canonical_json_content"]), {"text": PRIVATE_TOOL_RESULT}
        )
        self.assertNotIn("discarded private tool trace", repr(exchange))
        payload = json.dumps(
            [to_json_compatible(event.payload) for event in self.events.list_events()]
        )
        for marker in (
            PRIVATE_INPUT,
            PRIVATE_OUTPUT,
            PRIVATE_TOOL_RESULT,
            "private-request-marker",
            "discarded private tool trace",
        ):
            self.assertNotIn(marker, payload)

    def test_revoked_result_source_cannot_be_disclosed_to_a_still_authorized_model(self):
        self.execute_proposed_tool()
        with self.transactions.transaction():
            self.grants.revoke(
                caller_plugin_id=AGENT_PLUGIN,
                capability_name="document.read",
                risk_class=RiskClass.LOW,
                authority_scope_schema_id=self.leaf.schema_id,
                authority_scope_digest=self.leaf.digest,
                revoked_by="local.node.operator",
            )
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            self.invoke()
        self.assertEqual(len(self.requests()), 1)
        self.assertEqual(len(self.store.list_moves_for_run(self.run.id)), 2)

    def test_unavailable_model_claim_read_is_not_an_observed_grant_denial(self):
        self._assert_unavailable_admission("require_current", ())

    def test_unavailable_model_preparation_read_is_not_an_observed_grant_denial(self):
        self._assert_unavailable_admission("invoke_in_move", (MoveState.FAILED,))

    def _assert_unavailable_admission(self, method, expected_moves):
        with (
            patch.object(
                _BoundFunctionToolModel,
                method,
                side_effect=FunctionToolAdmissionError("tool_run_admission_unavailable"),
            ) as read,
            self.assertRaises(SequentialAgentModelCallbackUnavailable) as raised,
        ):
            self.invoke()
        read.assert_called_once()
        self.assertEqual(raised.exception.reason_code, "unavailable")
        self.assertEqual(self.requests(), [])
        self.assertEqual(
            tuple(move.state for move in self.store.list_moves_for_run(self.run.id)), expected_moves
        )

    def test_provider_exception_preserves_running_move_and_prohibits_retry(self):
        self.set_response("raise")
        with (
            self.assertLogs(level="WARNING") as logs,
            self.assertRaises(SequentialMoveOutcomeUnknown),
        ):
            self.invoke()
        self.assertEqual(len(self.requests()), 1)
        self.assertIs(self.store.list_moves_for_run(self.run.id)[0].state, MoveState.RUNNING)
        self.assertEqual(self.store.get_run(self.run.id), self.run)
        with self.assertRaises((ToolCustodyError, SequentialAgentModelCallbackUnavailable)):
            self.invoke()
        self.assertEqual(len(self.requests()), 1)
        self.assert_failure_log(
            logs,
            phase="provider_handler",
            outcome="outcome_unknown",
            private="private provider error",
        )

    def test_context_construction_failure_settles_failed_without_provider_call(self):
        private = "private context initialization failure"
        with (
            patch(
                "branespace.app.services.governance.capabilities.invocations.membrane."
                "ProviderInvocationContext",
                side_effect=ValueError(private),
            ) as constructor,
            self.assertLogs(level="WARNING") as logs,
            self.assertRaises(SequentialAgentModelCallbackUnavailable),
        ):
            self.invoke()
        constructor.assert_called_once()
        self.assertEqual(self.requests(), [])
        self.assertIs(self.store.list_moves_for_run(self.run.id)[0].state, MoveState.FAILED)
        self.assert_failure_log(
            logs, phase="context_setup", outcome="provider_failed", private=private
        )

    def test_context_cleanup_failure_preserves_running_move_and_prohibits_retry(self):
        private = "private context cleanup failure"
        invalidate = ProviderInvocationContext._invalidate_operation_scope

        def fail_cleanup(context):
            invalidate(context)
            raise RuntimeError(private)

        with (
            patch.object(
                ProviderInvocationContext,
                "_invalidate_operation_scope",
                autospec=True,
                side_effect=fail_cleanup,
            ) as cleanup,
            self.assertLogs(level="WARNING") as logs,
            self.assertRaises(SequentialMoveOutcomeUnknown),
        ):
            self.invoke()
        cleanup.assert_called_once()
        self.assertEqual(len(self.requests()), 1)
        self.assertIs(self.store.list_moves_for_run(self.run.id)[0].state, MoveState.RUNNING)
        self.assertEqual(self.store.get_run(self.run.id), self.run)
        with self.assertRaises((ToolCustodyError, SequentialAgentModelCallbackUnavailable)):
            self.invoke()
        self.assertEqual(len(self.requests()), 1)
        self.assert_failure_log(
            logs, phase="context_cleanup", outcome="outcome_unknown", private=private
        )

    def assert_failure_log(self, logs, *, phase, outcome, private):
        failures = [
            record
            for record in logs.records
            if record.getMessage().startswith("provider_invocation_failure ")
            and f"phase={phase} " in record.getMessage()
        ]
        self.assertEqual(len(failures), 1)
        failure = failures[0]
        started = self.events.list_events_by_type(event_types=("kernel.model.invocation.started",))
        self.assertEqual(len(started), 1)
        terminal = self.events.list_events_by_type(
            event_types=(
                "kernel.model.invocation.completed",
                "kernel.model.invocation.failed",
                "kernel.model.invocation.response_invalid",
            )
        )
        terminal_type = {
            "provider_failed": "kernel.model.invocation.failed",
            "response_invalid": "kernel.model.invocation.response_invalid",
        }.get(outcome)
        self.assertEqual(len(terminal), int(terminal_type is not None))
        if terminal:
            self.assertEqual(terminal[0].event_type, terminal_type)
            self.assertEqual(
                terminal[0].payload["invocation_id"], started[0].payload["invocation_id"]
            )
        self.assertEqual(len(self.store.list_moves_for_run(self.run.id)), 1)
        self.assertEqual(
            failure.getMessage(),
            "provider_invocation_failure "
            f"invocation={started[0].payload['invocation_id']} phase={phase} outcome={outcome} "
            "code=unavailable",
        )
        for record in logs.records:
            self.assertIsNone(record.exc_info)
            self.assertIsNone(record.exc_text)
            self.assertIsNone(record.stack_info)
        for marker in (private, PRIVATE_INPUT, PRIVATE_OUTPUT):
            self.assertNotIn(marker, repr(logs.output))
            self.assertNotIn(marker, repr([record.__dict__ for record in logs.records]))
