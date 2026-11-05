from __future__ import annotations

import asyncio
import copy
import shutil
import tempfile
import unittest
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.resource_profile import (
    prepare_sequential_run_computer_resource,
)
from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SequentialBoundModelEffectCustody,
)
from branespace.app.services.agents.runs.sequential.construction.initial import (
    challenge as challenge_service,
)
from branespace.app.services.agents.runs.sequential.construction.initial import (
    challenge_persistence as persistence,
)
from branespace.app.services.agents.runs.sequential.construction.initial import (
    currentness as currentness_service,
)
from branespace.app.services.agents.runs.sequential.construction.initial.challenge import (
    PreparedLocalCliSequentialResponseConstructionRun,
    SequentialRunResponseConstructionInitialChallengePreparationState,
    SequentialRunResponseConstructionInitialChallengeState,
    _mint_prepared_local_cli_sequential_response_construction_run,
    _open_approved_sequential_response_construction_initial_challenge,
    _prepare_local_cli_sequential_run_response_construction_initial_challenge,
    _present_and_approve_local_cli_sequential_response_construction_run,
)
from branespace.app.services.agents.runs.sequential.construction.initial.challenge_contracts import (
    ApprovedSequentialRunResponseConstructionInitialChallenge,
)
from branespace.app.services.agents.runs.sequential.construction.initial.currentness import (
    _capture_sequential_run_response_construction_initial_currentness_custody,
)
from branespace.app.services.agents.runs.sequential.construction.preparation.owner import (
    _mint_prepared_sequential_run_response_construction_composition,
)
from branespace.app.services.agents.runs.sequential.construction.preparation.preflight import (
    _resolve_sequential_response_construction_preflight,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.contracts import (
    SEQUENTIAL_EXECUTION_CURRENT,
    SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.surface import (
    _LOCAL_CLI_SURFACE,
)
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.models.inference.bound_invocations import (
    _preseal_model_inference_child,
)
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationSession,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.kernel.domain.agents.construction import (
    sequential_response_construction as contract,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plan_validation import (
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_DISPLAYED_PLAN_SCHEMA_ID,
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_PREPARE_REQUEST_SCHEMA_ID,
    SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_ID,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    SequentialRunResponseConstructionDisplayedPlan,
    SequentialRunResponseConstructionPrepareRequest,
    SequentialRunResponseConstructionPrepareResult,
    build_sequential_run_response_construction_prepare_result,
    new_sequential_run_response_construction_challenge_packet,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallengeInvalidationCode,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunChallengeToken,
    SequentialRunPrepareResult,
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_execution_authority import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
    sequential_agent_run_authority_scope,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_worker_contracts import (
    AgentRunSequentialComputerPlan,
)
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionAdmissionReason,
)
from tests.support.agents.sequential.runtime import (
    AGENT_PROVIDER_ID,
    _binding,
    sequential_runtime_fixture,
)
from tests.support.plugins.catalog import conformance_plugin_directory
from tests.support.secrets.recording_vault import RecordingReadWriteVault

_TOKEN = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
_PROVIDER_PLUGIN_ID = "ai.branespace.provider.public_text_link_filter"
_PROVIDER_ID = "ai.branespace.provider.public_text_link_filter.default"
_SOURCE = (
    "def handle(request, context):\n"
    "    return {'schema_version': 1, 'output': "
    "[{'type': 'text', 'text': request['goal'][0]['text']}]}\n"
)


@dataclass(slots=True)
class _Arrangement:
    base: object
    mounted: object
    runtime_scope: object
    binding: SequentialAgentRunBinding
    authority_scope: SequentialAgentRunAuthorityScope
    prepare_result: SequentialRunResponseConstructionPrepareResult
    preflight: object
    currentness: object
    prepared: object
    owner: PreparedLocalCliSequentialResponseConstructionRun
    issued_at: str
    accessed_at: str
    approved_at: str
    postapproval_at: str


class _Terminal:
    def __init__(self, approved: bool) -> None:
        self.approved = approved
        self.calls = 0

    def __enter__(self):
        return self

    def __exit__(self, *_values: object) -> None:
        return None

    def present_and_confirm_prepared(
        self,
        *,
        display_bytes: bytes,
        expected_phrase: bytes,
    ) -> bool:
        self.calls += 1
        if b"response_construction" not in display_bytes or not expected_phrase.startswith(b"run "):
            raise AssertionError("selected v2 plan was not rendered exactly")
        return self.approved


class SequentialResponseConstructionInitialChallengeTests(unittest.TestCase):
    def test_capture_prepare_and_owner_are_exact_v2_only(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            self.assertIs(
                arranged.prepared.state,
                SequentialRunResponseConstructionInitialChallengePreparationState.PREPARED,
            )
            self.assertIs(arranged.currentness.prepare_result, arranged.prepare_result)
            self.assertIs(arranged.prepared.token_custody.prepare_result, arranged.prepare_result)
            self.assertFalse(arranged.prepared.token_custody.claimed)
            self.assertNotIsInstance(
                arranged.currentness.prepare_result, SequentialRunPrepareResult
            )
            self.assertNotIn("challenge_token", repr(arranged.owner))
            with self.assertRaises(TypeError):
                copy.copy(arranged.owner)

    def test_present_approve_retains_unclaimed_custody_without_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            before = _lifecycle_counts(arranged.base.app_home)
            with self.assertRaisesRegex(
                TypeError,
                "^selected v2 initial Run challenge is unavailable\\.$",
            ):
                _mint_prepared_local_cli_sequential_response_construction_run(
                    app_home=arranged.base.app_home,
                    prepare_result=arranged.prepare_result,
                    prepared_challenge=arranged.prepared,
                    binding=arranged.binding,
                    authority_scope=arranged.authority_scope,
                    computer_policy=arranged.owner._computer_policy,
                    computer_limits=arranged.owner._computer_limits,
                )
            terminal = _Terminal(True)
            destination = _destination()
            result = _present(arranged, terminal=terminal, destination=destination)

            self.assertIs(
                result.state, SequentialRunResponseConstructionInitialChallengeState.APPROVED
            )
            self.assertIsNone(result.challenge)
            self.assertFalse(arranged.prepared.token_custody.claimed)
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), before)
            self.assertEqual(terminal.calls, 1)
            self.assertEqual(destination._state, "published")
            self.assertIs(destination._token_custody, arranged.prepared.token_custody)
            self.assertIs(destination._currentness, arranged.currentness)
            repeated_terminal = _Terminal(True)
            duplicate = _present(
                arranged,
                terminal=repeated_terminal,
                destination=destination,
            )
            self.assertIs(
                duplicate.state,
                SequentialRunResponseConstructionInitialChallengeState.APPROVED,
            )
            self.assertEqual(repeated_terminal.calls, 0)

    def test_presenter_deny_invalidates_and_exposes_no_live_custody(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            before = _lifecycle_counts(arranged.base.app_home)
            result = _present(
                arranged,
                terminal=_Terminal(False),
                destination=_destination(),
            )

            self.assertIs(
                result.state,
                SequentialRunResponseConstructionInitialChallengeState.APPROVAL_DENIED,
            )
            self.assertIs(
                result.challenge.invalidation_code,
                SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.PRESENTER_DENIED,
            )
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), before)

    def test_expiry_maps_without_presenting_or_exposing_custody(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            terminal = _Terminal(True)
            expires = datetime.strptime(
                arranged.prepared.challenge.payload["expires_at"],
                "%Y-%m-%dT%H:%M:%SZ",
            ).replace(tzinfo=UTC)
            result = _present(
                arranged,
                terminal=terminal,
                destination=_destination(),
                transaction_time=(expires + timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            )

            self.assertIs(
                result.state,
                SequentialRunResponseConstructionInitialChallengeState.CHALLENGE_EXPIRED,
            )
            self.assertEqual(terminal.calls, 0)

    def test_construction_drift_precedes_overlapping_ordinary_drift(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            terminal = _Terminal(True)
            with (
                patch.object(
                    currentness_service,
                    "_revalidate_sequential_response_construction_preflight",
                    return_value=ConstructionAdmissionReason.IDENTITY_DRIFT,
                ),
                patch.object(
                    currentness_service,
                    "_inspect_sequential_agent_runtime_currentness",
                    return_value=SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
                ),
            ):
                result = _present(
                    arranged,
                    terminal=terminal,
                    destination=_destination(),
                )

            self.assertIs(
                result.challenge.invalidation_code,
                SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.RESPONSE_CONSTRUCTION_CHANGED,
            )
            self.assertEqual(terminal.calls, 0)

    def test_outer_authority_and_selected_host_generation_are_construction_drift(self) -> None:
        for drift in ("outer_authority", "selected_host_generation"):
            with (
                self.subTest(drift=drift),
                tempfile.TemporaryDirectory() as temporary,
                _arranged(Path(temporary)) as arranged,
            ):
                composition = arranged.currentness._composition
                if drift == "outer_authority":
                    replacement = sequential_agent_run_authority_scope(
                        initiator=AgentRunInitiator.for_local_operator(command_origin="local.cli"),
                        binding=arranged.binding,
                        plan_commitment="hmac-sha256:" + ("b" * 64),
                    )
                    object.__setattr__(composition, "authority_scope", replacement)
                    arranged.owner._authority_scope = replacement
                else:
                    catalog = arranged.mounted.computer_resources
                    original = catalog._host_generation_id
                    catalog._host_generation_id = str(uuid4())
                try:
                    result = _present(
                        arranged,
                        terminal=_Terminal(True),
                        destination=_destination(),
                    )
                finally:
                    if drift == "outer_authority":
                        object.__setattr__(
                            composition,
                            "authority_scope",
                            arranged.authority_scope,
                        )
                        arranged.owner._authority_scope = arranged.authority_scope
                    else:
                        catalog._host_generation_id = original
                self.assertIs(
                    result.challenge.invalidation_code,
                    SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.RESPONSE_CONSTRUCTION_CHANGED,
                )

    def test_preapproval_unavailable_leaves_prepared_row_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            terminal = _Terminal(True)
            with patch.object(
                currentness_service,
                "_revalidate_sequential_response_construction_preflight",
                return_value=ConstructionAdmissionReason.UNAVAILABLE,
            ):
                result = _present(
                    arranged,
                    terminal=terminal,
                    destination=_destination(),
                )
            durable = persistence.read_durable_sequential_run_response_construction_challenge(
                app_home=arranged.base.app_home,
                storage_provider=runtime_storage_provider(
                    arranged.base.app_home, arranged.mounted.loading_result
                ),
                expected_history=None,
                challenge_id=arranged.prepared.challenge.challenge_id,
            )

            self.assertIs(
                result.state, SequentialRunResponseConstructionInitialChallengeState.UNAVAILABLE
            )
            self.assertIs(durable.state, SequentialRunSupervisedChallengeState.PREPARED)
            self.assertEqual(terminal.calls, 0)

    def test_postapproval_ordinary_drift_retains_v1_equivalent_code(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            with patch.object(
                currentness_service,
                "_inspect_sequential_agent_runtime_currentness",
                side_effect=(
                    SEQUENTIAL_EXECUTION_CURRENT,
                    SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
                ),
            ):
                result = _present(
                    arranged,
                    terminal=_Terminal(True),
                    destination=_destination(),
                )

            self.assertIs(
                result.state,
                SequentialRunResponseConstructionInitialChallengeState.APPROVAL_DENIED,
            )
            self.assertIs(
                result.challenge.invalidation_code,
                SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED,
            )

    def test_postapproval_unavailable_leaves_row_approved(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, _arranged(Path(temporary)) as arranged:
            with patch.object(
                currentness_service,
                "_inspect_sequential_agent_runtime_currentness",
                side_effect=(
                    SEQUENTIAL_EXECUTION_CURRENT,
                    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
                ),
            ):
                result = _present(
                    arranged,
                    terminal=_Terminal(True),
                    destination=_destination(),
                )
            durable = persistence.read_durable_sequential_run_response_construction_challenge(
                app_home=arranged.base.app_home,
                storage_provider=runtime_storage_provider(
                    arranged.base.app_home, arranged.mounted.loading_result
                ),
                expected_history=None,
                challenge_id=arranged.prepared.challenge.challenge_id,
            )

            self.assertIs(
                result.state, SequentialRunResponseConstructionInitialChallengeState.UNAVAILABLE
            )
            self.assertIs(durable.state, SequentialRunSupervisedChallengeState.APPROVED)
            self.assertIsNone(durable.invalidation_code)


@contextmanager
def _arranged(root: Path):
    with sequential_runtime_fixture(
        root,
        handler_source=_SOURCE,
        memory_mode="disabled",
        consumed_challenge_token=_TOKEN,
    ) as base:
        destination = base.source_root / "response_transform"
        shutil.copytree(
            conformance_plugin_directory("provider.public_text_link_filter"),
            destination,
        )
        _activate_provider(base.app_home, base.source_root)
        runtime = load_plugin_runtime_providers(
            home=base.app_home,
            plugin_source_roots=(base.source_root,),
        )
        mounted = mount_plugin_runtime(
            home=base.app_home,
            loading_result=runtime,
            source_roots=(base.source_root,),
        )
        runtime_scope = mounted.open_operation_scope()
        currentness = None
        prepared = None
        try:
            child = _preseal_model_inference_child(
                caller_activation=base.model_child.caller_activation,
                provider=base.model_child.provider,
                provider_activation=base.model_child.provider_activation,
                provider_contract=base.model_child.provider_contract,
                authority_scope=base.model_child.authority_scope,
                loading_result=runtime,
                app_home=base.app_home,
                plugin_source_roots=(base.source_root,),
                mounted_runtime=mounted,
                storage_provider=runtime_storage_provider(base.app_home, runtime),
            )
            computer = _computer(mounted, app_home=base.app_home)
            facet = next(
                value
                for value in runtime.agent_run_sequential_worker_facets
                if value.provider_id == AGENT_PROVIDER_ID
            )
            binding = _binding(
                runtime=runtime,
                child=child,
                computer_binding=computer.binding,
                requirement_digest=facet.runtime_requirement.digest,
                recipe=facet.worker_launch_recipe,
            )
            selection = contract.AgentRunSequentialResponseConstructionSelection(
                {
                    "schema_id": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_SCHEMA_ID,
                    "schema_version": 1,
                    "operator_provider_ids": [_PROVIDER_ID],
                }
            )
            discovery = discover_source_plugins((base.source_root,))
            if discovery.errors or discovery.conflicts:
                raise AssertionError("selected-v2 source discovery failed")
            preflight = _resolve_sequential_response_construction_preflight(
                selection=selection,
                command_origin="local.cli",
                source_records=discovery.records,
                mounted_runtime=mounted,
                runtime_snapshot=runtime,
                app_home=base.app_home,
                source_roots=(base.source_root,),
            )
            issued, accessed, approved, postapproval, expires = _times()
            descriptor = computer._prepared_resource_for_currentness().mounted_resource.descriptor
            computer_plan = AgentRunSequentialComputerPlan(
                {
                    **base.computer_plan.payload,
                    "safe_resource_descriptor": descriptor.payload,
                }
            )
            prepare_result = _prepare_result(
                base=base,
                computer=computer,
                binding=binding,
                computer_plan=computer_plan,
                preflight=preflight,
                issued_at=issued,
                expires_at=expires,
            )
            initiator = AgentRunInitiator.for_local_operator(command_origin="local.cli")
            authority_scope = sequential_agent_run_authority_scope(
                initiator=initiator,
                binding=binding,
                plan_commitment=prepare_result.plan_commitment,
            )
            model = SequentialBoundModelEffectCustody(
                app_home=base.app_home,
                plugin_source_roots=(base.source_root,),
                child=child,
                vault=RecordingReadWriteVault(),
            )
            currentness = _capture_sequential_run_response_construction_initial_currentness_custody(
                app_home=base.app_home,
                plugin_source_roots=(base.source_root,),
                mounted_runtime=mounted,
                runtime_scope=runtime_scope,
                initiator=initiator,
                binding=binding,
                authority_scope=authority_scope,
                prepare_result=prepare_result,
                preflight=preflight,
                request=base.request,
                worker_settings=base.worker_settings,
                computer_plan=computer_plan,
                worker_recipe=facet.worker_launch_recipe,
                computer=computer,
                model=model,
            )
            preparation = _mint_prepared_sequential_run_response_construction_composition(
                app_home=base.app_home,
                surface=_LOCAL_CLI_SURFACE,
                prepare_result=prepare_result,
                binding=binding,
                authority_scope=authority_scope,
                computer_policy=computer.policy,
                computer_limits=computer.limits,
                currentness=currentness,
                memory_owner=None,
                issued_at=issued,
            )
            registration = preparation._claim_for_initial_challenge(
                surface=_LOCAL_CLI_SURFACE,
            )
            with patch.object(
                SQLiteConversationSession, "transaction_utc_timestamp", return_value=issued
            ):
                preparation_result = (
                    _prepare_local_cli_sequential_run_response_construction_initial_challenge(
                        registration_custody=registration,
                    )
                )
            owner = preparation_result.prepared
            if type(owner) is not PreparedLocalCliSequentialResponseConstructionRun:
                raise AssertionError("selected-v2 challenge did not prepare")
            prepared = owner._prepared_challenge
            yield _Arrangement(
                base=base,
                mounted=mounted,
                runtime_scope=runtime_scope,
                binding=binding,
                authority_scope=authority_scope,
                prepare_result=prepare_result,
                preflight=preflight,
                currentness=currentness,
                prepared=prepared,
                owner=owner,
                issued_at=issued,
                accessed_at=accessed,
                approved_at=approved,
                postapproval_at=postapproval,
            )
        finally:
            if prepared is not None and prepared.challenge is not None:
                challenge_service._revoke_registered(
                    app_home=base.app_home,
                    registered=prepared.challenge,
                )
            if currentness is not None:
                challenge_service._revoke_currentness(currentness)
            with suppress(Exception):
                runtime_scope.revoke()
            asyncio.run(mounted.stop())


def _activate_provider(app_home: Path, source_root: Path) -> None:
    install_plugin(
        home=app_home,
        plugin_id=_PROVIDER_PLUGIN_ID,
        plugin_source_roots=(source_root,),
        command_origin="local.cli",
        actor_id="test-user",
    )
    enable_plugin(
        home=app_home,
        plugin_id=_PROVIDER_PLUGIN_ID,
        command_origin="local.cli",
        actor_id="test-user",
    )
    activation = activate_plugin(
        home=app_home,
        plugin_id=_PROVIDER_PLUGIN_ID,
        plugin_source_roots=(source_root,),
        command_origin="local.cli",
        actor_id="test-user",
    )
    if not activation.activated:
        raise AssertionError("selected-v2 provider activation failed")


def _computer(mounted, *, app_home: Path):
    records = mounted.computer_resources.inspection_records(
        durable_quarantined_physical_resource_lock_ids=(),
    )
    record = next(
        value
        for value in records
        if value.descriptor.display_label == "Sequential fixture computer"
    )
    raw = mounted.computer_resources.prepare_resource_for_challenge(
        resource_reference=record.descriptor.resource_reference,
        durable_quarantined_physical_resource_lock_ids=(),
    )
    return prepare_sequential_run_computer_resource(
        app_home=app_home,
        storage_provider=runtime_storage_provider(app_home, mounted.loading_result),
        catalog=mounted.computer_resources,
        prepared_resource=raw,
        presenter_id=SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
        approval_method=SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
        predicate_count=1,
        computer_allowance=1,
        delegation_lifetime_seconds=300,
        challenge_token=_TOKEN,
    )


def _prepare_result(
    *,
    base,
    computer,
    binding: SequentialAgentRunBinding,
    computer_plan: AgentRunSequentialComputerPlan,
    preflight,
    issued_at: str,
    expires_at: str,
) -> SequentialRunResponseConstructionPrepareResult:
    bound = binding.payload
    predicates = computer_plan.payload["approved_predicates"]
    request = SequentialRunResponseConstructionPrepareRequest(
        {
            "schema_id": SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_PREPARE_REQUEST_SCHEMA_ID,
            "schema_version": 2,
            "agent_provider_id": bound["agent_provider_id"],
            "model_provider_id": bound["model_provider_id"],
            "model_id": bound["model_id"],
            "presenter_session_id": None,
            "memory_mode": bound["memory_mode"],
            "memory_recall_provider_id": bound["memory_recall_provider_id"],
            "memory_observe_provider_id": bound["memory_observe_provider_id"],
            "memory_scope_id": bound["memory_scope_id"],
            "resource_reference": bound["computer_binding"]["resource_reference"],
            "computer_cwd": computer_plan.payload["approved_cwd"],
            "computer_predicates": predicates,
            "computer_allowance": 1,
            "delegation_lifetime_seconds": 300,
            "request": base.request.payload,
            "response_construction_selection": preflight.display.payload["selection"],
        }
    )
    descriptor = computer._prepared_resource_for_currentness().mounted_resource.descriptor
    packet = new_sequential_run_response_construction_challenge_packet(
        challenge_id=str(uuid4()),
        safe_computer_resource_descriptor=descriptor,
        prepare_request=request,
        challenge_token=SequentialRunChallengeToken.from_transport_value(_TOKEN),
    )
    model_scope = base.model_child.authority_scope.payload
    plan = SequentialRunResponseConstructionDisplayedPlan(
        {
            "schema_id": SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_DISPLAYED_PLAN_SCHEMA_ID,
            "schema_version": 2,
            "execution_profile": "agent.run.sequential.trusted_host.v1",
            "challenge_id": packet.challenge_id,
            "invocation_id": str(uuid4()),
            "host_generation_id": bound["host_generation_id"],
            "command_name": "kernel.agent_runs.invoke",
            "command_origin": "local.cli",
            "actor_id": "local.node.operator",
            "authority_scope": f"app_home:{base.app_home}",
            "presenter_id": computer.policy.payload["presenter_id"],
            "approval_method": computer.policy.payload["approval_method"],
            "warning_id": SEQUENTIAL_RUN_RESPONSE_CONSTRUCTION_WARNING_ID,
            "presenter_nonce": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
            "presenter_session_id": None,
            "agent_worker_trust_class": "trusted_local_plugin",
            "agent_worker_containment": "none",
            "agent_provider_id": bound["agent_provider_id"],
            "agent_provider_plugin_id": bound["agent_provider_plugin_id"],
            "agent_runtime_artifact_revision": bound["agent_runtime_artifact_revision"],
            "model_provider_id": bound["model_provider_id"],
            "model_provider_plugin_id": bound["model_provider_plugin_id"],
            "model_id": bound["model_id"],
            "model_provider_class": model_scope["provider"]["provider_class"],
            "model_data_egress_class": model_scope["data_egress"]["class"],
            "memory_mode": bound["memory_mode"],
            "memory_plugin_id": bound["memory_plugin_id"],
            "memory_recall_provider_id": bound["memory_recall_provider_id"],
            "memory_observe_provider_id": bound["memory_observe_provider_id"],
            "memory_scope_id": bound["memory_scope_id"],
            "resource_reference": descriptor.resource_reference,
            "resource_descriptor_digest": descriptor.descriptor_digest,
            "principal_class": "current_user",
            "computer_cwd": computer_plan.payload["approved_cwd"],
            "computer_predicates": predicates,
            "computer_allowance": 1,
            "delegation_lifetime_seconds": 300,
            "concurrency": 1,
            "agent_binding_digest": binding.digest,
            "computer_binding_digest": binding.computer_binding_digest,
            "policy_digest": computer.policy.digest,
            "limits_digest": computer.limits.digest,
            "computer_output_flow_id": computer_plan.payload["computer_output_flow_id"],
            "issued_at": issued_at,
            "challenge_expires_at": expires_at,
            "request_schema_id": "agent.run.request.v1",
            "request": base.request.payload,
            "response_construction": preflight.display.payload,
            "response_construction_display_digest": preflight.display_digest,
        }
    )
    return build_sequential_run_response_construction_prepare_result(packet, plan)


def _destination() -> ApprovedSequentialRunResponseConstructionInitialChallenge:
    return _open_approved_sequential_response_construction_initial_challenge()


def _present(
    arranged: _Arrangement,
    *,
    terminal: _Terminal,
    destination: ApprovedSequentialRunResponseConstructionInitialChallenge,
    transaction_time: str | None = None,
):
    with (
        patch.object(
            challenge_service,
            "_current_utc_timestamp",
            side_effect=(
                arranged.accessed_at,
                arranged.approved_at,
                arranged.postapproval_at,
                arranged.postapproval_at,
            ),
        ),
        patch(
            "branespace.app.services.agents.runs.sequential.construction.initial.challenge_presenter.open_local_computer_execution_controlling_terminal",
            return_value=terminal,
        ),
        patch.object(
            SQLiteConversationSession,
            "transaction_utc_timestamp",
            return_value=(arranged.approved_at if transaction_time is None else transaction_time),
        ),
    ):
        return _present_and_approve_local_cli_sequential_response_construction_run(
            arranged.owner,
            approved_destination=destination,
        )


def _times() -> tuple[str, str, str, str, str]:
    issued = datetime.now(UTC).replace(microsecond=0) - timedelta(seconds=3)
    return tuple(
        value.strftime("%Y-%m-%dT%H:%M:%SZ")
        for value in (
            issued,
            issued + timedelta(seconds=1),
            issued + timedelta(seconds=2),
            issued + timedelta(seconds=3),
            issued + timedelta(seconds=300),
        )
    )  # type: ignore[return-value]


def _lifecycle_counts(app_home: Path) -> tuple[int, int, int]:
    with closing(connect_existing_database(database_path(app_home))) as connection:
        return tuple(
            connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("jobs", "runs", "agent_run_sequential_delegations")
        )  # type: ignore[return-value]


if __name__ == "__main__":
    unittest.main()
