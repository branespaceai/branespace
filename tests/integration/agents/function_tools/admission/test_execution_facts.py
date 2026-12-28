"""Immutable expected values preserve fresh Run admission and mutable-binding fences."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.execution.currentness import (
    durable as currentness_durable,
)
from branespace.app.services.agents.tools.authority.admission import (
    FunctionToolAdmissionError,
    FunctionToolRunAdmission,
)
from branespace.app.services.agents.tools.authority.execution_facts import (
    admit_function_tool_execution_facts,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.contract.tools.agent.test_run_approvals import approval_payload
from tests.contract.tools.agent.test_worker_session_v2 import function_session_binding
from tests.integration.agents.function_tools.admission import (
    test_operation_approval_store as store_fixture,
)
from tests.integration.agents.function_tools.admission import test_run_admission as fixture
from tests.integration.agents.runs.sequential.execution.test_session_initialization import (
    _initialize,
)
from tests.support.substrate.home import initialized_home


class FunctionToolExecutionFactsTests(unittest.TestCase):
    pass


class FunctionToolExecutionFactsAdmissionTests(fixture.RunAdmissionFixture, unittest.TestCase):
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
            parents = store_fixture.create_approval_parents(runtime, phase.scope)
            phase.session.transactions.accept_phase_owned_writes(phase.scope)
        self.prepared = ToolOperationApproval(approval_payload() | parents)
        self.arrange_admission()

    def grant(self):
        with self.run_storage.write("fixture_grants") as phase:
            grants = ScopedPermissionGrantService(
                grants=phase.session.scoped_permissions,
                events=phase.session.events,
                transactions=phase.session.transactions,
            )
            self.grant_authorities(grants, phase.scope)
            phase.session.transactions.accept_phase_owned_writes(phase.scope)

    def derive(self):
        with self.run_storage.write("fixture_derive") as phase:
            return self.gate.derive_requirements(phase=phase, scope=phase.scope)

    def new_gate(self, execution_facts=None):
        return FunctionToolRunAdmission(**self.gate_inputs(), execution_facts=execution_facts)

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


class FunctionToolDurableLineageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.binding = SequentialAgentRunBinding(function_session_binding())
        app_home = initialized_home(temporary.name)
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


if __name__ == "__main__":
    unittest.main()
