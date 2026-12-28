"""Actual staged gateway and selected Profile, with fixture outer Run/consent.

No database records cross providers. The outer worker/model proposal and human
operation decision are test seams; catalog, grants, admission and dispatch are real.
"""

import asyncio
import json
import shutil
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from branespace.app.services.agents.tools.authority.admission import (
    FunctionToolLeafScope,
    FunctionToolRunAdmission,
    FunctionToolRuntimeEvidence,
)
from branespace.app.services.agents.tools.execution.custody import RunToolCustody
from branespace.app.services.agents.tools.execution.operations import FunctionToolInvocationJournal
from branespace.app.services.agents.tools.preparation.options import FunctionToolOptionsCatalog
from branespace.app.services.agents.tools.preparation.profile import prepare_function_tool_profile
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.governance.connections import create_connection
from branespace.app.services.governance.connections.catalog.authority import RemoteCatalogAuthority
from branespace.app.services.governance.connections.catalog.discovery import RemoteCatalogDiscovery
from branespace.app.services.governance.connections.execution.tools import (
    RemoteFunctionToolExecutor,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from branespace.kernel.domain.tools.agent.declarations.bindings import CONNECTION_COMMITMENT_FIELDS
from branespace.kernel.domain.tools.agent.execution.operations import RunToolLimits
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.contract.tools.agent.test_binding_authority import DIGEST
from tests.contract.tools.agent.test_run_approvals import approval_payload
from tests.integration.agents.function_tool_preparation.profiles import test_preparation
from tests.integration.agents.function_tool_preparation.storage import fixture as profiles
from tests.integration.agents.function_tools.storage.test_journal import SelectedJournalFixture
from tests.integration.extensions.mcp_gateway.commands import test_recipient_review as recipients
from tests.support.extensions.mcp_gateway import fault_server, reply, save_client_selection, tool
from tests.support.plugins.catalog import conformance_plugin_directory
from tests.support.secrets.recording_vault import RecordingReadWriteVault
from tools.repository.repository_paths import REPOSITORY_ROOT

TOKEN = "synthetic-selected-tool-bearer"
REFERENCE = "env:SYNTHETIC_MCP_NEVER_READ"


class RemoteExecutionFixture(profiles.ProfileFixture):
    proof = recipients.StaticRecipientReviewTests.proof
    arrange_runtime = SelectedJournalFixture.arrange_runtime
    records = SelectedJournalFixture.records

    def arrange(self, *, static=False):
        self.arrange_profile(static=static)
        computer = self.prepare_computer()
        self.outer = self.profile.bind_memory_disabled(computer=computer)
        self.bindings = self.profile.record.document.function_tool_bindings
        self.arrange_runtime()
        self.leaves = tuple(
            FunctionToolLeafScope(item.authority_scope.schema_id, item.authority_scope.payload)
            for item in self.profile.remote_tools
        )
        self.gate = self.new_gate()
        self.addCleanup(self.gate.close)

    def arrange_profile(self, *, static=False, catalog_tools=None):
        asyncio.run(self.mounted.stop())
        shutil.copytree(REPOSITORY_ROOT / "plugins/core.tools", self.root / "core.tools")
        for name in ("provider.mcp", "integration.mcp", "core.remote_tool_catalog_caller"):
            original = (
                REPOSITORY_ROOT / "plugins" / name
                if name.startswith("core.")
                else conformance_plugin_directory(name)
            )
            source = self.root / name
            shutil.copytree(original, source)
            values = dict(
                home=self.home,
                plugin_id=json.loads((source / "plugin.json").read_text())["id"],
                command_origin="local.cli",
                storage_provider=self.provider,
            )
            install_plugin(plugin_source_roots=(self.root,), **values)
            enable_plugin(**values)
            self.assertTrue(activate_plugin(plugin_source_roots=(self.root,), **values).activated)
        self.mount()
        self.generation_id = str(uuid4())
        self.presenters = InMemoryWebShellPresenterRegistry(
            host_generation_id=self.generation_id,
            shell_origin=recipients.ORIGIN,
            actor_id="local.node.operator",
            authority_scope="app_home:" + str(self.home),
        )
        self.addCleanup(self.presenters.close)
        self.session = self.presenters.redeem(
            bootstrap=WebShellPresenterBootstrap(self.presenters.handoff_code),
            shell_origin=recipients.ORIGIN,
            actor_id="local.node.operator",
            authority_scope="app_home:" + str(self.home),
            host_generation_id=self.generation_id,
        )
        self.catalog_authority = RemoteCatalogAuthority(
            home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=self.mounted,
            presenter_registry=self.presenters,
            storage_provider=self.provider,
        )
        self.addCleanup(self.catalog_authority.close)
        kind = "static_bearer" if static else "public"
        self.connection = create_connection(
            home=self.home,
            plugin_source_roots=(self.root,),
            connection_type_id="ai.branespace.integration.mcp." + kind,
            display_name="Selected remote tool",
            settings={"endpoint": "https://mcp.example/synthetic"},
            secret_refs={"bearer_token": REFERENCE} if static else {},
            command_origin="local.cli",
            storage_provider=self.provider,
        )
        self.query = dict(
            source_id="ai.branespace.integration.mcp.source." + kind,
            connection_id=self.connection.connection_id,
        )
        options = self.catalog_authority.client_options(**self.query)
        save_client_selection(self.catalog_authority, query=self.query, options=options)
        review = self.catalog_authority.inspect_saved(**self.query)
        self.catalog_authority.authorize(
            **self.query,
            authority_requirement_id=review.authority_requirement_id,
            expected_selection_revision=review.selection_revision,
            expected_grant_revision=review.grant_revision,
            idempotency_key=str(uuid4()),
            command_origin="local.http",
            **(
                {"presenter_proof": self.proof(review, host_generation_id=self.generation_id)}
                if static
                else {}
            ),
        )
        self.vault = RecordingReadWriteVault()
        if static:
            self.vault.store_secret(SecretRef.parse(REFERENCE), SecretValue(TOKEN))
        self.discovery = RemoteCatalogDiscovery(authority=self.catalog_authority, vault=self.vault)
        self.addCleanup(self.discovery.close)
        handler = next(
            item.handler
            for item in self.generation.provider_handlers
            if item.capability_name == "mcp.catalog.read"
        )
        self.http = handler.__wrapped__.__globals__["http"]
        catalog = [tool("synthetic")] if catalog_tools is None else catalog_tools
        with fault_server(self.http, lambda body, _: reply(body, {"tools": catalog})):
            result = self.discovery.discover(
                authority_requirement_id=review.authority_requirement_id, command_origin="local.cli"
            )
        self.assertEqual(result.status, "observed", result)
        options = FunctionToolOptionsCatalog(
            home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=self.mounted,
            remote_catalog=self.discovery,
        )
        self.addCleanup(options.close)
        snapshot = options.issue(
            **profiles.QUERY, remote_catalog_operation_ids=(result.operation_id,)
        )
        bindings = options.resolve(
            **profiles.QUERY,
            tool_options_snapshot_id=snapshot.tool_options_snapshot_id,
            binding_ids=[o.binding_id for o in snapshot.options if o.source_class == "remote_mcp"],
        )
        resource = self.mounted.computer_resources.inspection_records(
            durable_quarantined_physical_resource_lock_ids=()
        )[0].descriptor.resource_reference
        self.computer_reference = resource
        selection = (
            self.mounted.computer_resources.resolve_current_selection_id_for_resource_reference(
                resource_reference=resource, durable_quarantined_physical_resource_lock_ids=()
            )
        )
        with self.provider.session() as storage:
            self.preset = (
                profiles.preset_service(storage)
                .replace(
                    preset_id=self.preset.preset_id,
                    expected_revision=self.preset.revision,
                    document=replace(
                        self.document,
                        function_tool_bindings=bindings,
                        computer_selection_id=selection,
                    ),
                    timestamp=profiles.TIME,
                    **profiles.ORIGIN,
                )
                .record
            )
        self.profile = prepare_function_tool_profile(
            **self.arguments(), remote_catalog=self.discovery
        )

    def prepare_computer(self):
        computer = test_preparation.prepare_sequential_run_computer_resource(
            app_home=self.home,
            catalog=self.mounted.computer_resources,
            prepared_resource=self.mounted.computer_resources.prepare_resource_for_challenge(
                resource_reference=self.computer_reference,
                durable_quarantined_physical_resource_lock_ids=(),
            ),
            presenter_id=test_preparation.SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
            approval_method=test_preparation.SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
            predicate_count=1,
            computer_allowance=1,
            delegation_lifetime_seconds=600,
            challenge_token=test_preparation.SequentialRunChallengeToken.generate().to_transport_value(),
            storage_provider=self.provider,
        )
        self.addCleanup(computer._revoke_initial_challenge_preparation)
        return computer

    def new_gate(self, **changes):
        return FunctionToolRunAdmission(
            **(
                dict(
                    storage=self.run_storage,
                    expected_history=self.history,
                    binding=self.outer,
                    job_id=self.parents["job_id"],
                    run_id=self.parents["run_id"],
                    worker_generation=self.parents["worker_generation"],
                    leaf_scopes=self.leaves,
                    read_initial_boundary=self.current_boundary,
                    read_current_boundary=self.current_boundary,
                    remote_tools=self.profile.remote_tools,
                )
                | changes
            )
        )

    def current_boundary(self, scope, selected, *, phase):
        self.run_storage.require_phase(phase, scope=scope)
        return FunctionToolRuntimeEvidence(self.profile.agent.generation, self.profile._manifests)

    def grant_rows(self):
        return (
            ("agent.run.tool_use", RiskClass.CRITICAL, self.gate.agent_use_scopes[0]),
            ("mcp.tool.invoke", RiskClass.CRITICAL, self.leaves[0]),
            ("model.infer", RiskClass.HIGH, self.gate.model_scope),
            ("model.infer", RiskClass.HIGH, self.gate.context_egress_scope),
        )

    def prepare_execution(self, *, approve=True):
        with self.provider.session() as storage, storage.transaction() as transaction_scope:
            grants = ScopedPermissionGrantService(
                grants=storage.scoped_permissions,
                events=storage.events,
                transactions=storage.transactions,
            )
            for capability, risk, scope in self.grant_rows():
                grants.grant_in_current_transaction(
                    scope=transaction_scope,
                    caller_plugin_id=self.outer.payload["agent_provider_plugin_id"],
                    capability_name=capability,
                    risk_class=risk,
                    authority_scope_schema_id=scope.schema_id,
                    authority_scope_digest=scope.digest,
                    authority_scope=scope.payload,
                    actor_id="fixture.operator",
                )
        with self.run_storage.write("derive_tool_requirements") as phase:
            requirements = self.gate.derive_requirements(scope=phase.scope, phase=phase)
        self.now = datetime.now(UTC).replace(microsecond=0)
        self.issued = self.now.strftime("%Y-%m-%dT%H:%M:%SZ")
        self.deadline = (self.now + timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.custody = RunToolCustody(
            bindings=self.bindings,
            run_id=self.parents["run_id"],
            worker_generation=self.parents["worker_generation"],
            model_scope=self.gate.model_scope,
            tool_scopes=self.gate.agent_use_scopes,
            expires_at=self.deadline,
        )
        self.addCleanup(self.custody.close)
        binding = self.bindings.bindings[0]
        self.proposal = self.custody.admit_proposal(
            source_model_move_id=self.parents["source_model_move_id"],
            model_call_id=str(uuid4()),
            tool_alias=binding.definition.payload["tool_alias"],
            arguments_json='{"message":"private-request-marker"}',
        )
        if approve:
            self._approve_initial_proposal(requirements)
        self.journal = FunctionToolInvocationJournal(
            storage=self.run_storage,
            expected_history=self.history,
            bindings=self.bindings,
            limits=RunToolLimits.from_bindings(
                self.bindings, issued_at=self.issued, deadline=self.deadline
            ),
            run_id=self.parents["run_id"],
            worker_generation=self.parents["worker_generation"],
            requirements=requirements,
            agent_use_scopes=self.gate.agent_use_scopes,
            leaf_scopes=tuple((leaf.schema_id, leaf.digest) for leaf in self.leaves),
            model_scope=self.gate.model_scope,
            require_current=self.gate.require_current,
            require_settlement_current=self.gate.require_settlement_current,
        )
        self.addCleanup(self.journal.close)
        self.executor = RemoteFunctionToolExecutor(
            admission=self.gate, journal=self.journal, custody=self.custody
        )
        self.addCleanup(self.executor.close)

    def _approve_initial_proposal(self, requirements):
        binding = self.bindings.bindings[0]
        _, commitment, move, call = self.custody.require_proposal(
            self.proposal.handle,
            tool=self.proposal.tool,
            arguments=self.proposal.arguments,
        )
        raw = approval_payload()
        raw.update(
            **self.parents,
            approval_id=str(uuid4()),
            challenge_id=str(uuid4()),
            nonce=str(uuid4()),
            proposal_id=call,
            saved_profile_tool_binding_set_digest=self.bindings.digest,
            saved_profile_tool_binding_digest=binding.digest,
            agent_use_scope_digest=self.gate.agent_use_scopes[0].digest,
            leaf_scope_schema_id=self.leaves[0].schema_id,
            leaf_scope_digest=self.leaves[0].digest,
            leaf_consumer_requirement_digest=requirements[0].digest,
            provider={key: binding.payload[key] for key in raw["provider"]},
            destination_model={
                "provider_id": self.outer.payload["model_provider_id"],
                "provider_plugin_id": self.outer.payload["model_provider_plugin_id"],
                "model_id": self.outer.payload["model_id"],
                "authority_scope_schema_id": self.gate.model_scope.schema_id,
                "authority_scope_digest": self.gate.model_scope.digest,
            },
            source_class=binding.payload["source_class"],
            authentication_class=binding.payload["authentication_class"],
            **{key: binding.payload[key] for key in CONNECTION_COMMITMENT_FIELDS},
            endpoint_digest=binding.payload["endpoint_digest"],
            canonical_request_digest=commitment,
            effect_class=binding.payload["effective_policy"]["effect_floor"],
            data_egress_class=binding.payload["effective_policy"]["data_egress_floor"],
            issued_at=self.issued,
            deadline=self.deadline,
        )
        prepared = ToolOperationApproval(raw)
        self.approved = prepared.transition(
            "approved",
            expected_revision=1,
            now=self.issued,
            presenter_decision_proof_digest=DIGEST,
        )
        with self.run_storage.write("fixture_approve_proposal") as phase:
            phase.session.tool_approvals.create_prepared(scope=phase.scope, approval=prepared)
            phase.session.tool_approvals.compare_and_set(
                scope=phase.scope,
                expected=prepared,
                replacement=self.approved,
                transitioned_at=self.issued,
            )

    def invoke(self):
        return self.executor.invoke(
            proposal=self.proposal.handle,
            tool=self.proposal.tool,
            arguments=self.proposal.arguments,
            approval=self.approved,
        )
