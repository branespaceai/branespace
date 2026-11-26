"""Immutable expected values preserve fresh Run admission and mutable-binding fences."""

from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.execution.currentness import (
    durable as currentness_durable,
)
from branespace.app.services.agents.tools.authority import admission as admission_module
from branespace.app.services.agents.tools.authority import execution_facts as facts_module
from branespace.app.services.agents.tools.authority.admission import (
    FunctionToolAdmissionError,
    FunctionToolLeafScope,
    FunctionToolRunAdmission,
)
from branespace.app.services.agents.tools.authority.execution_facts import (
    FunctionToolExecutionFacts,
    FunctionToolGrantFacts,
    admit_function_tool_execution_facts,
    require_function_tool_execution_facts,
)
from branespace.kernel.domain.agents.sequential.contracts import (
    sequential_session_metadata as metadata_module,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.runtime import JobState, MoveState, RunState
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from branespace.kernel.domain.tools.agent.authority.disclosure import (
    sequential_function_tool_context_egress_scope_v5,
)
from branespace.kernel.domain.tools.agent.authority.read_authority import (
    TypedToolReadAuthorityScope,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
    ModelToolsAuthorityScope,
)
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.contract.tools.agent.test_run_approvals import approval_payload
from tests.contract.tools.agent.test_worker_session_v2 import function_session_binding
from tests.integration.agents.function_tools.admission import test_run_admission as fixture
from tests.integration.agents.runs.sequential.execution.test_session_initialization import (
    _initialize,
    _initialized_home,
)


class FunctionToolExecutionFactsTests(unittest.TestCase):
    def test_both_profiles_preserve_kernel_bytes_and_digest_protocols(self):
        for profile in (FUNCTION_TOOLS_PROFILE, CONTEXTUAL_FUNCTION_TOOLS_PROFILE):
            with self.subTest(profile=profile):
                binding = SequentialAgentRunBinding(function_session_binding(profile))
                facts = admit_function_tool_execution_facts(binding)
                model = ModelToolsAuthorityScope(
                    binding.payload["model_authority_scope_schema_id"],
                    binding.payload["model_tools_authority_scope"],
                )
                context = sequential_function_tool_context_egress_scope_v5(binding)
                self.assertEqual(facts.binding_bytes, canonical_json_bytes(binding.payload))
                self.assertEqual(facts.binding_digest, binding.digest)
                self.assertEqual(
                    facts.caller_plugin_id, binding.payload["agent_provider_plugin_id"]
                )
                for actual, expected in (
                    (facts.model_scope, model),
                    (facts.context_scope, context),
                ):
                    self.assertEqual(actual.schema_id, expected.schema_id)
                    self.assertEqual(actual.digest, expected.digest)
                    self.assertEqual(actual.payload_bytes, canonical_json_bytes(expected.payload))
                    self.assertIs(type(actual), FunctionToolGrantFacts)
                    self.assertIs(type(actual.schema_id), str)
                    self.assertIs(type(actual.digest), str)
                    self.assertIs(type(actual.payload_bytes), bytes)
                self.assertIs(type(facts.binding_bytes), bytes)
                self.assertIs(type(facts.binding_digest), str)
                self.assertIs(type(facts.caller_plugin_id), str)
                self.assertIs(require_function_tool_execution_facts(binding, facts), facts)

    def test_values_are_detached_from_mutable_array_backing(self):
        binding = SequentialAgentRunBinding(function_session_binding())
        facts = admit_function_tool_execution_facts(binding)
        before = tuple(facts)
        for target, attribute in ((facts, "binding_digest"), (facts.model_scope, "digest")):
            with self.subTest(attribute=attribute), self.assertRaises((AttributeError, TypeError)):
                object.__setattr__(target, attribute, "changed")
        tools = binding.payload["function_tool_bindings"]
        original = tools._values
        try:
            tools._values = ()
            self.assertEqual(tuple(facts), before)
            with self.assertRaises(ValueError):
                require_function_tool_execution_facts(binding, facts)
        finally:
            tools._values = original
        self.assertIs(require_function_tool_execution_facts(binding, facts), facts)

    def test_receiving_owner_rejects_foreign_binding_even_with_same_disclosure_scope(self):
        binding = SequentialAgentRunBinding(function_session_binding())
        facts = admit_function_tool_execution_facts(binding)
        changed = to_json_compatible(binding.payload)
        changed["host_generation_id"] = str(uuid4())
        changed["computer_binding"]["host_generation_id"] = changed["host_generation_id"]
        foreign = SequentialAgentRunBinding(changed)
        foreign_facts = admit_function_tool_execution_facts(foreign)
        self.assertEqual(foreign_facts.context_scope, facts.context_scope)
        self.assertNotEqual(foreign_facts.binding_digest, facts.binding_digest)
        with self.assertRaisesRegex(ValueError, "^function_tool_execution_facts_invalid$"):
            require_function_tool_execution_facts(foreign, facts)

    def test_matching_binding_bytes_cannot_substitute_forged_scope_or_foreign_value_types(self):
        class ForeignFacts(FunctionToolExecutionFacts):
            __slots__ = ()

        class ForeignText(str):
            pass

        binding = SequentialAgentRunBinding(function_session_binding())
        facts = admit_function_tool_execution_facts(binding)
        forged = (
            tuple(facts),
            ForeignFacts(*facts),
            facts._replace(caller_plugin_id="fixture.other"),
            facts._replace(binding_digest="sha256:" + "0" * 64),
            facts._replace(binding_bytes=bytearray(facts.binding_bytes)),
            facts._replace(memory_evidence_bytes=b"{}"),
            facts._replace(memory_evidence_bytes=bytearray(b"{}")),
            facts._replace(memory_evidence_bytes=b'{"x":1,"x":2}'),
            facts._replace(model_scope=facts.context_scope),
            facts._replace(context_scope=facts.context_scope._replace(payload_bytes=b"{}")),
            facts._replace(context_scope=facts.context_scope._replace(digest="sha256:" + "0" * 64)),
            facts._replace(
                model_scope=facts.model_scope._replace(
                    schema_id=ForeignText(facts.model_scope.schema_id)
                )
            ),
        )
        for index, candidate in enumerate(forged):
            with (
                self.subTest(candidate=index),
                self.assertRaisesRegex(ValueError, "^function_tool_execution_facts_invalid$"),
            ):
                require_function_tool_execution_facts(binding, candidate)


class FunctionToolExecutionFactsAdmissionTests(unittest.TestCase):
    authority_rows = fixture.FunctionToolRunAdmissionTests.authority_rows

    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        initialize_selected_core(home)
        self.provider = self.enterContext(select_core_storage(home)).conversation_storage()
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.run_storage = RunStorage(self.provider, self.history)
        self.addCleanup(self.run_storage.close)
        with self.run_storage.write("fixture_runtime") as phase:
            runtime = RuntimeService(
                runtime=phase.session.runtime,
                events=phase.session.events,
                transactions=phase.session.transactions,
            )
            job = runtime.create_job_in_current_transaction(
                scope=phase.scope,
                job_type="agent.run.v1",
                payload={"schema_version": 1},
                actor_id="local.node.operator",
            )
            runtime.transition_job_in_current_transaction(
                scope=phase.scope,
                job_id=job.id,
                state=JobState.RUNNING,
                actor_id="local.node.operator",
            )
            run = runtime.create_run_in_current_transaction(
                scope=phase.scope,
                job_id=job.id,
                actor_id="local.node.operator",
            )
            runtime.transition_run_in_current_transaction(
                scope=phase.scope,
                run_id=run.id,
                state=RunState.RUNNING,
                actor_id="local.node.operator",
            )
            move = runtime.create_move_in_current_transaction(
                scope=phase.scope,
                run_id=run.id,
                move_type="agent.run.model_inference.v1",
                payload={"schema_version": 1},
                actor_id="local.node.operator",
            )
            for state in (MoveState.RUNNING, MoveState.COMPLETED):
                runtime.transition_move_in_current_transaction(
                    scope=phase.scope,
                    move_id=move.id,
                    state=state,
                    actor_id="local.node.operator",
                )
            phase.session.transactions.accept_phase_owned_writes(phase.scope)
        self.prepared = ToolOperationApproval(
            approval_payload()
            | {
                "job_id": job.id,
                "run_id": run.id,
                "source_model_move_id": move.id,
            }
        )
        self.outer, self.bindings, self.evidence = fixture.registered_evidence()
        scope = TypedToolReadAuthorityScope(self.bindings.bindings[0])
        self.leaf = FunctionToolLeafScope(scope.schema_id, scope.payload)
        self.calls = []
        self.boundary_failure = False
        self.gate = self.new_gate()
        self.addCleanup(self.gate.close)

    def current_boundary(self, scope, selected_bindings, *, phase):
        self.run_storage.require_phase(phase, scope=scope)
        self.assertTrue(set(selected_bindings) <= {item.digest for item in self.bindings.bindings})
        self.calls.append("outer_worker_and_selected_provider_currentness")
        if self.boundary_failure:
            raise ValueError("private-boundary-diagnostic")
        return self.evidence

    def grant(self):
        with self.run_storage.write("fixture_grants") as phase:
            grants = ScopedPermissionGrantService(
                grants=phase.session.scoped_permissions,
                events=phase.session.events,
                transactions=phase.session.transactions,
            )
            for capability, risk, authority in self.authority_rows():
                grants.grant_in_current_transaction(
                    scope=phase.scope,
                    caller_plugin_id=self.outer.payload["agent_provider_plugin_id"],
                    capability_name=capability,
                    risk_class=risk,
                    authority_scope_schema_id=authority.schema_id,
                    authority_scope=authority.payload,
                    authority_scope_digest=authority.digest,
                    actor_id="fixture.operator",
                )
            phase.session.transactions.accept_phase_owned_writes(phase.scope)

    def derive(self):
        with self.run_storage.write("fixture_derive") as phase:
            return self.gate.derive_requirements(phase=phase, scope=phase.scope)

    def new_gate(self, execution_facts=None):
        return FunctionToolRunAdmission(
            binding=self.outer,
            job_id=self.prepared.payload["job_id"],
            run_id=self.prepared.payload["run_id"],
            worker_generation=self.prepared.payload["worker_generation"],
            leaf_scopes=(self.leaf,),
            read_initial_boundary=self.current_boundary,
            read_current_boundary=self.current_boundary,
            execution_facts=execution_facts,
            storage=self.run_storage,
            expected_history=self.history,
        )

    def use_admitted_facts(self):
        facts = admit_function_tool_execution_facts(self.outer)
        self.gate = self.new_gate(facts)
        self.addCleanup(self.gate.close)
        return facts

    def release(self):
        with self.run_storage.write("fixture_model_release") as phase:
            self.gate.require_model_release(
                phase=phase, scope=phase.scope, source_binding_digests=()
            )

    def test_cold_handoffs_derive_scopes_but_hot_releases_reuse_expected_bytes(self):
        with patch.object(
            facts_module,
            "sequential_function_tool_context_egress_scope_v5",
            wraps=facts_module.sequential_function_tool_context_egress_scope_v5,
        ) as derive_scope:
            self.use_admitted_facts()
            self.assertEqual(derive_scope.call_count, 2)
            self.grant()
            self.derive()
            fresh_payloads = []
            with self.run_storage.read("fixture_grant_type") as phase:
                grant_store = type(phase.session.scoped_permissions)
            read_grant = grant_store.get_current_with_event_revision

            def read(store, **key):
                observed = read_grant(store, **key)
                record, _ = observed
                if record is not None:
                    fresh_payloads.append(record.authority_scope)
                return observed

            before = len(self.calls)
            with (
                patch.object(
                    grant_store, "get_current_with_event_revision", autospec=True, side_effect=read
                ),
                patch.object(
                    admission_module, "canonical_json_bytes", wraps=canonical_json_bytes
                ) as encode,
            ):
                for _ in range(3):
                    self.release()
            self.assertEqual(derive_scope.call_count, 2)
            self.assertEqual(len(self.calls) - before, 3)
            self.assertEqual(len(fresh_payloads), 6)
            self.assertEqual(encode.call_count, 6)
            self.assertTrue(
                all(
                    call.args[0] is payload
                    for call, payload in zip(encode.call_args_list, fresh_payloads, strict=True)
                )
            )

    def test_public_scope_adapters_cannot_mutate_later_execution_or_grant_reads(self):
        facts = self.use_admitted_facts()
        self.grant()
        self.derive()
        for attribute, expected in (
            ("model_scope", facts.model_scope),
            ("context_egress_scope", facts.context_scope),
        ):
            with self.subTest(scope=attribute):
                adapter = getattr(self.gate, attribute)
                changed = {"mutation_marker": "caller_owned_adapter"}
                object.__setattr__(adapter, "payload", changed)
                self.assertIs(adapter.payload, changed)
                current = getattr(self.gate, attribute)
                self.assertIsNot(current, adapter)
                self.assertEqual(current.schema_id, expected.schema_id)
                self.assertEqual(current.digest, expected.digest)
                self.assertEqual(canonical_json_bytes(current.payload), expected.payload_bytes)
                self.release()

    def test_reused_facts_cannot_hide_revoked_model_grant(self):
        self.use_admitted_facts()
        self.grant()
        self.derive()
        self.release()
        authority = self.gate.context_egress_scope
        with self.run_storage.write("fixture_revoke") as phase:
            ScopedPermissionGrantService(
                grants=phase.session.scoped_permissions,
                events=phase.session.events,
                transactions=phase.session.transactions,
            ).revoke_in_current_transaction(
                scope=phase.scope,
                caller_plugin_id=self.outer.payload["agent_provider_plugin_id"],
                capability_name="model.infer",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id=authority.schema_id,
                authority_scope_digest=authority.digest,
                actor_id="fixture.operator",
            )
            phase.session.transactions.accept_phase_owned_writes(phase.scope)
        with self.assertRaisesRegex(FunctionToolAdmissionError, "tool_scoped_grant_required"):
            self.release()

    def test_reused_facts_cannot_hide_changed_source_evidence(self):
        self.use_admitted_facts()
        self.grant()
        self.derive()
        self.release()
        self.evidence = replace(
            self.evidence, runtime=replace(self.evidence.runtime, provider_handlers=())
        )
        with self.assertRaises(FunctionToolAdmissionError):
            self.release()
        with self.run_storage.read("fixture_moves") as phase:
            self.assertEqual(
                len(phase.session.runtime.list_moves_for_run(self.prepared.payload["run_id"])), 1
            )

    def test_admitted_digest_does_not_replace_live_binding_or_owner_custody_check(self):
        facts = self.use_admitted_facts()
        arguments = dict(
            storage=self.gate._storage,
            expected_history=self.gate._history,
            binding_digest=facts.binding_digest,
            job_id=self.prepared.payload["job_id"],
            run_id=self.prepared.payload["run_id"],
            worker_generation=self.prepared.payload["worker_generation"],
        )
        self.assertIs(self.gate.require_model_session(**arguments), self.outer)
        original = self.outer.payload
        changed = to_json_compatible(original)
        changed["host_generation_id"] = str(uuid4())
        changed["computer_binding"]["host_generation_id"] = changed["host_generation_id"]
        replacement = SequentialAgentRunBinding(changed)
        try:
            object.__setattr__(self.outer, "payload", replacement.payload)
            with self.assertRaisesRegex(FunctionToolAdmissionError, "tool_model_session_invalid"):
                self.gate.require_model_session(**arguments)
        finally:
            object.__setattr__(self.outer, "payload", original)
        self.gate.close()
        with self.assertRaisesRegex(FunctionToolAdmissionError, "tool_model_session_invalid"):
            self.gate.require_model_session(**arguments)


class FunctionToolDurableLineageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.binding = SequentialAgentRunBinding(function_session_binding())
        app_home = _initialized_home(Path(temporary.name))
        selected = self.enterContext(select_core_storage(app_home))
        initialized = _initialize(
            app_home, binding=self.binding, storage_provider=selected.conversation_storage()
        )
        self.assertIsNotNone(initialized.custody)
        self.claim = initialized.custody.claim_for_worker_launch()
        self.lineage = currentness_durable.SequentialRunLineage(
            self.claim.job,
            self.claim.run,
            self.claim.delegation,
            self.binding,
            self.claim.authority_scope,
        )

    def matches(self, **overrides):
        arguments = dict(
            captured_job=self.claim.job,
            captured_run=self.claim.run,
            captured_delegation=self.claim.delegation,
            binding=self.binding,
            authority_scope=self.claim.authority_scope,
            job=self.claim.job,
            run=self.claim.run,
            delegation=self.claim.delegation,
        )
        return self.lineage.matches(**(arguments | overrides))

    def test_lineage_checks_compare_captured_values_without_rebuilding_binding(self):
        with patch.object(
            metadata_module,
            "validate_sequential_agent_run_binding",
            wraps=metadata_module.validate_sequential_agent_run_binding,
        ) as validate_binding:
            for _ in range(3):
                self.assertTrue(self.matches())
            validate_binding.assert_not_called()

    def test_capture_rejects_inconsistent_job_binding_and_delegation(self):
        payload = to_json_compatible(self.claim.job.payload)
        payload["binding_digest"] = "sha256:" + "0" * 64
        with self.assertRaises(ValueError):
            currentness_durable.SequentialRunLineage(
                replace(self.claim.job, payload=payload),
                self.claim.run,
                self.claim.delegation,
                self.binding,
                self.claim.authority_scope,
            )
        with self.assertRaises(ValueError):
            currentness_durable.SequentialRunLineage(
                self.claim.job,
                replace(self.claim.run, job_id=str(uuid4())),
                self.claim.delegation,
                self.binding,
                self.claim.authority_scope,
            )

    def test_captured_and_current_metadata_cannot_rebase_the_fixed_lineage(self):
        payload = to_json_compatible(self.claim.job.payload)
        payload["invocation_id"] = str(uuid4())
        changed = replace(self.claim.job, payload=payload)
        self.assertFalse(self.matches(job=changed, captured_job=changed))
        self.assertFalse(self.matches(captured_job=changed))
        self.assertTrue(self.matches())

    def test_lineage_does_not_cache_lifecycle_state_or_permission(self):
        # State is deliberately outside the fixed coordinates. The currentness
        # owner must independently reject a stopped Run or a revoked grant.
        self.assertTrue(
            self.matches(
                job=replace(self.claim.job, state=JobState.CANCELLED),
                run=replace(self.claim.run, state=RunState.CANCELLED),
            )
        )

    def test_later_checks_reject_changed_binding_and_each_durable_digest(self):
        self.assertTrue(self.matches())
        tools = self.binding.payload["function_tool_bindings"]
        original = tools._values
        try:
            tools._values = ()
            self.assertFalse(self.matches())
        finally:
            tools._values = original
        self.assertTrue(self.matches())
        changed_payload = to_json_compatible(self.claim.job.payload)
        changed_payload["binding_digest"] = "sha256:" + "0" * 64
        self.assertFalse(self.matches(job=replace(self.claim.job, payload=changed_payload)))
        for scope, key in (
            (self.claim.authority_scope, "binding_digest"),
            (self.claim.delegation.scope, "agent_binding_digest"),
        ):
            with self.subTest(scope=key):
                original_payload = scope.payload
                changed = to_json_compatible(original_payload)
                changed[key] = "sha256:" + "0" * 64
                try:
                    object.__setattr__(scope, "payload", changed)
                    self.assertFalse(self.matches())
                finally:
                    object.__setattr__(scope, "payload", original_payload)
                self.assertTrue(self.matches())


if __name__ == "__main__":
    unittest.main()
