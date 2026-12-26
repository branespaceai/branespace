"""Real grant/Run transactions with deterministic registered local-tool evidence.

The fixture's existing leaf scope is the whole fixed documents collection; its
business document id never participates in scope derivation. No product scope
resolver or external provider is inferred from this fixture.
"""

from __future__ import annotations

import copy
import pickle
import unittest
from dataclasses import replace
from datetime import datetime
from unittest.mock import patch

from branespace.app.runtime.agent_worker.recipe import AgentRunSequentialWorkerLaunchRecipe
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.tools.authority.admission import (
    FunctionToolAdmissionError,
    FunctionToolLeafScope,
    FunctionToolRunAdmission,
    FunctionToolRuntimeEvidence,
)
from branespace.app.services.agents.tools.execution.operations import (
    FunctionToolInvocationJournal,
)
from branespace.app.services.agents.tools.preparation.tools import (
    resolve_typed_tool_projection,
)
from branespace.app.services.extensions.runtime.facets.agent_tool_facets import (
    materialize_function_tool_contributions,
)
from branespace.app.services.extensions.runtime.facets.requirement_normalization import (
    AgentRunSequentialWorkerRuntimeFacet,
)
from branespace.app.services.extensions.runtime.loading.dtos import (
    ActivatedPluginManifestDigest,
    ProviderContractSidecarResult,
)
from branespace.app.services.extensions.runtime.loading.queries import PluginRuntimeLoadingResult
from branespace.app.services.extensions.runtime.loading.registration import (
    RuntimeRegistrationContext,
)
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AgentRunSequentialRuntimeRequirementDescriptor,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.extensions.runtime import MoveState, RunState
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from branespace.kernel.domain.tools.agent.declarations.definitions import AgentToolDefinition
from branespace.kernel.domain.tools.agent.declarations.facets import ModelToolContractCompatibility
from branespace.kernel.domain.tools.agent.execution.operations import RunToolLimits
from branespace.kernel.domain.tools.agent.execution.worker_values import ToolObservation
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.contract.tools.agent.test_binding_authority import (
    DIGEST,
    model_scope,
    typed_binding_payload,
)
from tests.contract.tools.agent.test_run_approvals import DEADLINE, ISSUED, NOW, approval_payload
from tests.contract.tools.agent.test_worker_session_v2 import function_session_binding
from tests.integration.agents.function_tools.admission import (
    test_operation_approval_store as store_fixture,
)
from tests.integration.agents.function_tools.storage.test_journal import SelectedJournalFixture
from tests.integration.extensions.runtime_agents import (
    test_function_tool_contributions as contributions,
)
from tests.support.extensions.contract_sidecars import base_manifest_data


def registered_evidence(
    *, tool_handler=contributions.handle, document_package=None, execution=False
):
    """Use real registration/materialization, including the explicit v2 opt-in."""
    if execution:
        declaration = contributions.declaration

        def execution_declaration():
            value = declaration()
            value["execution_context"] = {
                "schema_id": "agent.tool.execution_context.v1",
                "schema_version": 1,
                "host_services": [],
            }
            value["policy"]["effect_floor"] = "non_idempotent_write"
            return value

        with patch.object(contributions, "declaration", execution_declaration):
            return registered_evidence(tool_handler=tool_handler, document_package=document_package)
    if document_package is not None:
        with patch.object(contributions, "package_payload", lambda: document_package):
            return registered_evidence(tool_handler=tool_handler)
    session = function_session_binding()
    contexts, activated = {}, {}
    family, policy, projection = contributions.provider_declarations()
    for plugin_id, raw in (
        (contributions.STEWARD, contributions.manifest_data(contributions.STEWARD, steward=True)),
        (contributions.PROVIDER_PLUGIN, contributions.manifest_data(contributions.PROVIDER_PLUGIN)),
        *[
            (
                session[prefix + "_provider_plugin_id"],
                base_manifest_data(
                    plugin_id=session[prefix + "_provider_plugin_id"],
                    plugin_type="provider",
                    entrypoints={"python": "runtime:register"},
                    capabilities={
                        "provides": [
                            {
                                "name": capability,
                                "risk_class": "high",
                                "contract_references": [
                                    {
                                        "steward_plugin_id": session[
                                            prefix + "_contract_steward_plugin_id"
                                        ],
                                        "contract_id": session[prefix + "_contract_id"],
                                        "contract_digest": session[prefix + "_contract_digest"],
                                    }
                                ],
                            }
                        ],
                        "requires": ["model.infer"] if prefix == "agent" else [],
                        "contract_requirements": [
                            {
                                "name": "model.infer",
                                "accepts": [
                                    {
                                        "steward_plugin_id": session[
                                            "model_contract_steward_plugin_id"
                                        ],
                                        "contract_id": session["model_contract_id"],
                                        "contract_digest": session["model_contract_digest"],
                                    }
                                ],
                            }
                        ]
                        if prefix == "agent"
                        else [],
                    },
                ),
            )
            for prefix, capability in (("agent", "agent.run"), ("model", "model.infer"))
        ],
    ):
        manifest = PluginManifest.from_mapping(raw)
        activated[plugin_id] = ActivatedPluginManifest(
            plugin_id,
            manifest.name,
            manifest.version,
            "/fixture/" + plugin_id + "/plugin.json",
            manifest_contract_digest(manifest),
            manifest,
            DIGEST,
        )
        contexts[plugin_id] = RuntimeRegistrationContext(plugin_id)
    contexts[contributions.STEWARD].declare_agent_tool_contract(family=family)
    reader = contexts[contributions.PROVIDER_PLUGIN]
    reader.provide_capability(
        provider_id=contributions.PROVIDER,
        capability_name="document.read",
        risk_class="low",
        handler=tool_handler,
    )
    reader.declare_provider_contract(
        provider_id=contributions.PROVIDER,
        steward_plugin_id=contributions.STEWARD,
        contract_id="document.read.v1",
        contract_digest=family.policy.payload["contract_digest"],
    )
    reader.declare_agent_tool_policy(declaration=policy)
    reader.declare_agent_tool_projection(declaration=projection)
    for prefix, capability in (("agent", "agent.run"), ("model", "model.infer")):
        context = contexts[session[prefix + "_provider_plugin_id"]]
        context.provide_capability(
            provider_id=session[prefix + "_provider_id"],
            capability_name=capability,
            risk_class="high",
            **({"handler": contributions.handle} if prefix == "model" else {}),
        )
        context.declare_provider_contract(
            provider_id=session[prefix + "_provider_id"],
            steward_plugin_id=session[prefix + "_contract_steward_plugin_id"],
            contract_id=session[prefix + "_contract_id"],
            contract_digest=session[prefix + "_contract_digest"],
        )
        owner = activated[context.plugin_id]
        session[prefix + "_manifest_digest"] = owner.manifest_digest
        session[prefix + "_runtime_artifact_revision"] = owner.runtime_artifact_revision
    agent = contexts[session["agent_provider_plugin_id"]]
    agent.declare_agent_run_worker_handler(
        provider_id=session["agent_provider_id"],
        execution_profile=session["execution_profile"],
        staged_module_name="worker",
        handler_name="handle",
        host_derived_tool_leaf_requirements=True,
    )
    compatibility = ModelToolContractCompatibility(
        {
            "schema_id": "model.infer.tool_contract_compatibility.v1",
            "schema_version": 1,
            "provider_id": session["model_provider_id"],
            "model_id": session["model_id"],
            "contract_steward_plugin_id": session["model_contract_steward_plugin_id"],
            "contract_id": session["model_contract_id"],
            "contract_digest": session["model_contract_digest"],
        }
    )
    contexts[session["model_provider_plugin_id"]].declare_model_tool_contract_compatibility(
        facet=compatibility
    )
    providers = tuple(
        item for context in contexts.values() for item in context._provider_descriptors
    )
    handlers = tuple(item for context in contexts.values() for item in context._provider_handlers)
    sidecars = []
    for _prefix, capability, provider_id, owner_id, steward, contract_id, digest in (
        (
            None,
            "document.read",
            contributions.PROVIDER,
            contributions.PROVIDER_PLUGIN,
            contributions.STEWARD,
            "document.read.v1",
            family.policy.payload["contract_digest"],
        ),
        *(
            (
                prefix,
                capability,
                session[prefix + "_provider_id"],
                session[prefix + "_provider_plugin_id"],
                session[prefix + "_contract_steward_plugin_id"],
                session[prefix + "_contract_id"],
                session[prefix + "_contract_digest"],
            )
            for prefix, capability in (("agent", "agent.run"), ("model", "model.infer"))
        ),
    ):
        owner = activated[owner_id]
        sidecars.append(
            ProviderContractSidecarResult(
                provider_id,
                owner_id,
                capability,
                owner.manifest_digest,
                DIGEST,
                steward,
                contract_id,
                digest,
            )
        )
    registry = ActiveCapabilityRegistry.from_descriptors(
        active_plugins=tuple(
            ActivePluginDescriptor(item.plugin_id, item.manifest.capabilities.requires)
            for item in activated.values()
        ),
        providers=providers,
    )
    registry.seal()
    facets = tuple(
        item
        for owner in activated.values()
        for item in materialize_function_tool_contributions(
            owner,
            context=contexts[owner.plugin_id],
            providers=tuple(p for p in providers if p.provider_plugin_id == owner.plugin_id),
            handlers=tuple(h for h in handlers if h.provider_plugin_id == owner.plugin_id),
            sidecars=tuple(sidecars),
        )
    )
    recipe = AgentRunSequentialWorkerLaunchRecipe(
        provider_id=session["agent_provider_id"],
        provider_plugin_id=session["agent_provider_plugin_id"],
        activated_manifest_digest=session["agent_manifest_digest"],
        runtime_artifact_revision=DIGEST,
        runtime_artifact_paths=("runtime.py", "worker.py"),
        staged_module_name="worker",
        handler_name="handle",
        execution_profile=session["execution_profile"],
    )
    worker = AgentRunSequentialWorkerRuntimeFacet(
        provider=next(p for p in providers if p.capability_name == "agent.run"),
        requirement=AgentRunSequentialRuntimeRequirementDescriptor(
            provider_id=recipe.provider_id,
            provider_plugin_id=recipe.provider_plugin_id,
            execution_profile=recipe.execution_profile,
        ),
        recipe=recipe,
    )
    runtime = PluginRuntimeLoadingResult(
        plugin_results=(),
        active_capabilities=registry,
        activated_manifest_digests=tuple(
            ActivatedPluginManifestDigest(item.plugin_id, item.manifest_digest, DIGEST)
            for item in activated.values()
        ),
        provider_handlers=handlers,
        provider_contract_sidecars=tuple(sidecars),
        function_tool_contributions=facets,
        agent_run_sequential_worker_facets=(worker,),
    )
    resolved = resolve_typed_tool_projection(runtime, projection_id=contributions.PROJECTION)
    selection = typed_binding_payload()
    selection.update(dict(resolved.projection.payload))
    selection.update(
        source_id=contributions.PROVIDER_PLUGIN,
        provider_plugin_id=contributions.PROVIDER_PLUGIN,
        activated_manifest_digest=resolved.provider_contribution.activated_manifest_digest,
        runtime_artifact_revision=DIGEST,
        steward_activated_manifest_digest=resolved.steward_contribution.activated_manifest_digest,
        steward_runtime_artifact_revision=DIGEST,
        model_tool_compatibility_digest=compatibility.digest,
    )
    definition = AgentToolDefinition.create(
        tool_alias="tool_0001",
        public_name=selection["public_name"],
        public_description=selection["public_description"],
        arguments_schema=family.request_projection.arguments_schema,
    )
    selection.update(
        {key: value for key, value in definition.payload.items() if key != "tool_alias"}
    )
    if family.execution_context is not None:
        selection = dict(
            resolved.saved_execution_binding(
                host_service_bindings=(),
                binding_id=selection["binding_id"],
                snapshot_id=selection["tool_options_snapshot_id"],
                ordinal=selection["ordinal"],
                model_compatibility_digest=selection["model_tool_compatibility_digest"],
                model_options_observation_digest=selection["model_options_observation_digest"],
            ).payload
        )
    bindings = SavedToolBindingSet((SavedToolBinding(selection),))
    model = model_scope(bindings)
    session.update(
        model_authority_scope_digest=model.digest,
        model_tools_authority_scope=to_json_compatible(model.payload),
        function_tool_bindings=[selection],
        function_tool_binding_set_digest=bindings.digest,
    )
    return (
        SequentialAgentRunBinding(session),
        bindings,
        FunctionToolRuntimeEvidence(runtime, tuple(activated.values())),
    )


class RunAdmissionFixture:
    def arrange_admission(self):
        self.outer, self.bindings, self.evidence = registered_evidence()
        from branespace.kernel.domain.tools.agent.authority.read_authority import (
            TypedToolReadAuthorityScope,
        )

        scope = TypedToolReadAuthorityScope(self.bindings.bindings[0])
        self.leaf = FunctionToolLeafScope(scope.schema_id, scope.payload)
        self.calls = []
        self.boundary_failure = False
        self.gate = self.new_gate()
        self.addCleanup(self.gate.close)

    def gate_inputs(self):
        return dict(
            binding=self.outer,
            job_id=self.prepared.payload["job_id"],
            run_id=self.prepared.payload["run_id"],
            worker_generation=self.prepared.payload["worker_generation"],
            leaf_scopes=(self.leaf,),
            read_initial_boundary=self.current_boundary,
            read_current_boundary=self.current_boundary,
            storage=self.run_storage,
            expected_history=self.history,
        )

    def current_boundary(self, scope, selected_bindings, *, phase):
        self.run_storage.require_phase(phase, scope=scope)
        self.assertTrue(set(selected_bindings) <= {item.digest for item in self.bindings.bindings})
        self.calls.append("outer_worker_and_selected_provider_currentness")
        if self.boundary_failure:
            raise ValueError("private-boundary-diagnostic")
        return self.evidence

    def authority_rows(self):
        return (
            ("agent.run.tool_use", RiskClass.CRITICAL, self.gate.agent_use_scopes[0]),
            ("document.read", RiskClass.LOW, self.leaf),
            ("model.infer", RiskClass.HIGH, self.gate.model_scope),
            ("model.infer", RiskClass.HIGH, self.gate.context_egress_scope),
        )

    def grant_authorities(self, grants, scope, *, omit=(), omit_scopes=(), caller=None):
        for capability, risk, authority in self.authority_rows():
            if capability not in omit and authority.schema_id not in omit_scopes:
                grants.grant_in_current_transaction(
                    scope=scope,
                    caller_plugin_id=caller or self.outer.payload["agent_provider_plugin_id"],
                    capability_name=capability,
                    risk_class=risk,
                    authority_scope_schema_id=authority.schema_id,
                    authority_scope=authority.payload,
                    authority_scope_digest=authority.digest,
                    actor_id="fixture.operator",
                )


class FunctionToolRunAdmissionTests(RunAdmissionFixture, unittest.TestCase):
    create = store_fixture.ToolOperationApprovalStoreTests.create

    def setUp(self):
        store_fixture.ToolOperationApprovalStoreTests.setUp(self)
        self.arrange_admission()
        self.grants = SQLiteScopedPermissionGrantStore(self.connection)

    def new_gate(self):
        selected = select_core_storage(self.home)
        self.addCleanup(selected.close)
        self.run_storage = RunStorage(selected.conversation_storage(), self.history)
        self.addCleanup(self.run_storage.close)
        return FunctionToolRunAdmission(**self.gate_inputs())

    def grant(self, *, omit=(), omit_scopes=(), caller=None):
        with self.transactions.transaction() as transaction_scope:
            grants = ScopedPermissionGrantService(
                grants=self.grants, events=self.storage.events, transactions=self.transactions
            )
            self.grant_authorities(
                grants, transaction_scope, omit=omit, omit_scopes=omit_scopes, caller=caller
            )

    def derive(self):
        with self.run_storage.read("fixture_derive") as phase:
            return self.gate.derive_requirements(scope=phase.scope, phase=phase)

    def test_registered_local_tool_derives_only_after_four_explicit_grants(self):
        for _, _, authority in self.authority_rows():
            omitted = authority.schema_id
            with self.subTest(omitted=omitted):
                self.grant(omit_scopes=(omitted,))
                with self.assertRaisesRegex(
                    FunctionToolAdmissionError, "tool_scoped_grant_required"
                ):
                    self.derive()
                service = ScopedPermissionGrantService(
                    grants=self.grants, events=self.storage.events, transactions=self.transactions
                )
                for capability, risk, granted in self.authority_rows():
                    service.revoke(
                        caller_plugin_id=self.outer.payload["agent_provider_plugin_id"],
                        capability_name=capability,
                        risk_class=risk,
                        authority_scope_schema_id=granted.schema_id,
                        authority_scope_digest=granted.digest,
                        actor_id="fixture.operator",
                    )
        self.grant()
        (requirement,) = self.derive()
        self.assertEqual(
            requirement.payload["agent_provider_plugin_id"],
            self.outer.payload["agent_provider_plugin_id"],
        )
        self.assertEqual(
            requirement.payload["saved_profile_tool_binding_digest"],
            self.bindings.bindings[0].digest,
        )
        self.assertEqual(requirement.payload["capability_name"], "document.read")
        self.assertNotIn(
            "document.read",
            self.evidence.runtime.active_capabilities.required_by_plugin(
                self.outer.payload["agent_provider_plugin_id"]
            ),
        )
        self.assertEqual(
            len(self.runtime_store.list_moves_for_run(self.prepared.payload["run_id"])), 1
        )
        with self.assertRaisesRegex(FunctionToolAdmissionError, "already_bound"):
            self.derive()

    def test_host_or_provider_grants_cannot_substitute_for_the_exact_agent_caller(self):
        for caller in (
            contributions.PROVIDER_PLUGIN,
            "ai.branespace.core.remote_tool_catalog_caller",
        ):
            self.grant(caller=caller)
        with self.assertRaisesRegex(FunctionToolAdmissionError, "tool_scoped_grant_required"):
            self.derive()

    def test_model_consumer_and_worker_facet_never_use_the_dynamic_leaf_exception(self):
        self.grant()
        original = self.evidence
        for field in ("agent_run_sequential_worker_facets", "provider_contract_sidecars"):
            self.evidence = replace(original, runtime=replace(original.runtime, **{field: ()}))
            with self.subTest(field=field), self.assertRaises(FunctionToolAdmissionError):
                self.derive()
        registry = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=tuple(
                ActivePluginDescriptor(item.plugin_id) for item in original.activated_manifests
            ),
            providers=original.runtime.active_capabilities.descriptors(),
        )
        registry.seal()
        self.evidence = replace(
            original, runtime=replace(original.runtime, active_capabilities=registry)
        )
        with self.assertRaisesRegex(
            FunctionToolAdmissionError, "model_consumer_requirement_missing"
        ):
            self.derive()

    def test_stale_provider_package_policy_and_steward_never_derive_a_requirement(self):
        self.grant()
        original = self.evidence
        for field in (
            "function_tool_contributions",
            "provider_handlers",
            "activated_manifest_digests",
        ):
            self.evidence = replace(original, runtime=replace(original.runtime, **{field: ()}))
            with self.subTest(field=field), self.assertRaises(FunctionToolAdmissionError):
                self.derive()
        self.evidence = replace(
            original,
            activated_manifests=tuple(
                item
                for item in original.activated_manifests
                if item.plugin_id != contributions.STEWARD
            ),
        )
        with self.assertRaisesRegex(FunctionToolAdmissionError, "source_unavailable"):
            self.derive()

    def test_boundary_failure_is_redacted_and_closed_run_cannot_mint_requirements(self):
        self.grant()
        self.boundary_failure = True
        with self.assertRaisesRegex(FunctionToolAdmissionError, "^tool_run_admission_unavailable$"):
            self.derive()
        self.boundary_failure = False
        with self.transactions.transaction():
            self.runtime_store.update_run_state(
                run_id=self.prepared.payload["run_id"], state=RunState.FAILED
            )
        with self.assertRaisesRegex(FunctionToolAdmissionError, "tool_run_not_live"):
            self.derive()

    def approved_journal(self):
        self.grant()
        (requirement,) = self.derive()
        raw = approval_payload(self.bindings)
        raw.update(
            {
                key: self.prepared.payload[key]
                for key in ("job_id", "run_id", "source_model_move_id", "worker_generation")
            }
        )
        raw.update(
            agent_use_scope_digest=self.gate.agent_use_scopes[0].digest,
            leaf_consumer_requirement_digest=requirement.digest,
            leaf_scope_schema_id=self.leaf.schema_id,
            leaf_scope_digest=self.leaf.digest,
        )
        self.prepared = ToolOperationApproval(raw)
        self.parents = {key: raw[key] for key in ("job_id", "run_id", "worker_generation")}
        approved = SelectedJournalFixture.approve_via_presenter(self)
        journal = FunctionToolInvocationJournal(
            bindings=self.bindings,
            limits=RunToolLimits.from_bindings(self.bindings, issued_at=ISSUED, deadline=DEADLINE),
            run_id=raw["run_id"],
            worker_generation=raw["worker_generation"],
            requirements=(requirement,),
            agent_use_scopes=self.gate.agent_use_scopes,
            leaf_scopes=((self.leaf.schema_id, self.leaf.digest),),
            model_scope=self.gate.model_scope,
            require_current=self.gate.require_current,
            require_settlement_current=self.gate.require_settlement_current,
            utc_now=lambda: datetime.fromisoformat(NOW),
            storage=self.run_storage,
            expected_history=self.history,
        )
        self.addCleanup(journal.close)
        return approved, journal

    def revoke_leaf(self):
        with self.transactions.transaction() as scope:
            ScopedPermissionGrantService(
                grants=self.grants, events=self.storage.events, transactions=self.transactions
            ).revoke_in_current_transaction(
                scope=scope,
                caller_plugin_id=self.outer.payload["agent_provider_plugin_id"],
                capability_name="document.read",
                risk_class=RiskClass.LOW,
                authority_scope_schema_id=self.leaf.schema_id,
                authority_scope_digest=self.leaf.digest,
                actor_id="fixture.operator",
            )

    def test_approval_cannot_replace_a_revoked_leaf_grant_before_reservation(self):
        approved, journal = self.approved_journal()
        raw = approved.payload
        self.revoke_leaf()
        with self.assertRaisesRegex(FunctionToolAdmissionError, "tool_scoped_grant_required"):
            journal.reserve(approval=approved, arguments={"document_id": "private-request-marker"})
        self.assertEqual(len(self.runtime_store.list_moves_for_run(raw["run_id"])), 1)
        self.assertEqual(self.store.get_by_id(raw["approval_id"]).payload["state"], "approved")

    def test_revocation_after_reservation_is_a_known_failure_before_dispatch(self):
        approved, journal = self.approved_journal()
        seal = journal.reserve(
            approval=approved, arguments={"document_id": "private-request-marker"}
        )
        record = journal.inspect(seal)
        self.assertEqual(len(self.calls), 2)
        self.revoke_leaf()
        with self.assertRaisesRegex(FunctionToolAdmissionError, "tool_scoped_grant_required"):
            journal.mark_dispatch_started(seal)
        self.assertEqual(len(self.calls), 3)
        self.assertIsNone(journal.inspect(seal).dispatch)
        self.assertEqual(
            self.runtime_store.get_move(record.reservation.payload["move_id"]).state,
            MoveState.RUNNING,
        )
        observation = ToolObservation(
            {
                "schema_id": "agent.run.sequential.tool_observation.v1",
                "schema_version": 1,
                "model_call_id": approved.payload["proposal_id"],
                "tool_alias": "tool_0001",
                "settlement": "failed",
                "failure_kind": "user_action_required",
                "effect_certainty": "no_effect",
                "stage": "authorization",
                "recovery": "tool_disabled_for_run",
                "diagnostic_code": "authority_denied",
            }
        )
        settled = journal.settle(seal, observation=observation)
        self.assertIsNone(settled.dispatch)
        self.assertEqual(settled.settlement["settlement"], "failed")
        self.assertEqual(
            self.runtime_store.get_move(record.reservation.payload["move_id"]).state,
            MoveState.COMPLETED,
        )
        self.assertEqual(
            self.runtime_store.get_run(approved.payload["run_id"]).state, RunState.RUNNING
        )

    def test_the_current_run_gate_reaches_a_single_durable_dispatch_marker(self):
        approved, journal = self.approved_journal()
        seal = journal.reserve(
            approval=approved, arguments={"document_id": "private-request-marker"}
        )
        dispatched = journal.mark_dispatch_started(seal)
        self.assertIsNotNone(dispatched.dispatch)
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(
            self.store.get_by_id(approved.payload["approval_id"]).payload["state"], "consumed"
        )
        with self.assertRaisesRegex(RuntimeError, "tool_invocation_seal_consumed"):
            journal.mark_dispatch_started(seal)

    def test_definition_release_rechecks_model_and_each_exact_source_grant(self):
        self.grant()
        self.derive()
        with self.run_storage.read("fixture_model_release") as phase:
            self.gate.require_model_release(
                scope=phase.scope,
                phase=phase,
                source_binding_digests=(self.bindings.bindings[0].digest,),
            )
        self.revoke_leaf()
        with (
            self.run_storage.read("fixture_model_release") as phase,
            self.assertRaisesRegex(FunctionToolAdmissionError, "tool_scoped_grant_required"),
        ):
            self.gate.require_model_release(
                scope=phase.scope,
                phase=phase,
                source_binding_digests=(self.bindings.bindings[0].digest,),
            )

    def test_reentrant_foreign_and_serialized_gate_cannot_be_used(self):
        self.grant()
        with (
            SQLiteUnitOfWork(self.connection).transaction() as foreign,
            self.run_storage.read("fixture_foreign_scope") as phase,
            self.assertRaises(TransactionScopeError),
        ):
            self.gate.derive_requirements(scope=foreign, phase=phase)
        for operation in (copy.copy, copy.deepcopy, pickle.dumps):
            with self.assertRaises(TypeError):
                operation(self.gate)
        self.gate._read_initial_boundary = lambda scope, _, *, phase: self.gate.derive_requirements(
            scope=scope, phase=phase
        )
        with self.assertRaisesRegex(FunctionToolAdmissionError, "tool_run_admission_unavailable"):
            self.derive()
        self.gate.close()
        with self.assertRaisesRegex(FunctionToolAdmissionError, "tool_run_admission_unavailable"):
            self.derive()
