"""Reviewed shell proposals use a real selected SQLite workspace and host-sealed test resources."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, get_ident
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.server.features.agents.agent_runs._sequential_composition_projections import (
    _operation_query_projection_from_result,
)
from branespace.app.services.agents.runs.core.context import AgentRunConversationHistorySource
from branespace.app.services.agents.runs.function_tools.preparation.initial import (
    PreparedFunctionToolInitialConsent,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.contracts import (
    SequentialComputerCallbackUnavailable,
    validate_run_delegated_request,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.persistence import (
    SequentialRunInitialChallengeShellReviewChanged,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.plan import (
    _prepare_result_and_computer_plan,
)
from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
    PreparedFunctionToolRunRoles,
)
from branespace.app.services.computer_executions.approvals.shell_selection import (
    ShellReviewRequired,
    ShellSelectionConflict,
    ShellSelectionUnavailable,
    inspect_shell_selection,
    read_conversation_computer_plan,
    save_shell_selection,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunRequest
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionValue,
    SequentialRunChallengeToken,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
    seal_sequential_run_computer_policy,
    sequential_run_computer_limits_from_direct,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
    sequential_computer_binding_from_direct,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_worker_contracts import (
    AgentRunSequentialComputerPlan,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID,
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
    ComputerExecutionRequest,
)
from branespace.kernel.domain.computer.resources.resource_declarations import (
    ComputerResourceShellProfile,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    derive_computer_selection_id,
)
from branespace.kernel.domain.substrate.settings import SETTING_EVENT_TYPE
from branespace.surfaces.http.features.agents.agent_runs.sequential.execution_schemas import (
    SequentialComputerOperationApprovalQueryResponse,
)
from tests.integration.agents.runs.sequential.execution.test_session_initialization import (
    _binding as fixture_agent_binding,
)
from tests.support.computer.service import fixtures
from tests.unit.app.services.agent_sessions import test_sequential_presenter_binding as presenter

from . import test_request_consent as consent
from .web_operation_fixtures import _operation_computer_plan, _TimestampSequence

POWERSHELL = ComputerResourceShellProfile(
    "shell.windows.powershell.desktop.v1",
    r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe",
    "sha256:" + "1" * 64,
    "shell.powershell.desktop.v1",
)
WORK = r"C:\workspace\turn"


class ReviewedShellSelectionTests(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        initialize_selected_core(self.home)
        self.storage = self.enterContext(select_core_storage(self.home)).conversation_storage()
        self.catalog = SimpleNamespace(
            resolve_current_resource_reference_for_selection=self.resolve,
            inspect_ready_selection=self.observe,
        )
        self.set_resource()
        self.mounted = SimpleNamespace(
            loading_result=SimpleNamespace(
                _publication_metadata=SimpleNamespace(
                    home=self.home.resolve(), history=self.storage.expected_history
                )
            ),
            computer_resources=self.catalog,
        )

    def set_resource(
        self,
        profiles=(POWERSHELL,),
        *,
        contract=COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
    ):
        _, _, self.binding, self.resource = fixtures._resource_values(
            contract_id=contract, shell_profiles=profiles
        )
        self.selection = derive_computer_selection_id(
            provider_id=self.binding.provider_id,
            provider_plugin_id=self.binding.provider_plugin_id,
            provider_resource_id=self.binding.provider_resource_id,
        )

    def resolve(self, *, selection_id, durable_quarantined_physical_resource_lock_ids):
        self.assertEqual(selection_id, self.selection)
        self.assertEqual(durable_quarantined_physical_resource_lock_ids, ())
        return self.binding.resource_reference

    def observe(self, *, resource_reference, durable_quarantined_physical_resource_lock_ids):
        self.assertEqual(resource_reference, self.binding.resource_reference)
        self.assertEqual(durable_quarantined_physical_resource_lock_ids, ())
        return self.selection, self.resource.descriptor, self.binding

    def inspect(self):
        return inspect_shell_selection(
            home=self.home,
            storage_provider=self.storage,
            mounted_runtime=self.mounted,
            computer_selection_id=self.selection,
        )

    def save(self, choice, view, **changes):
        return save_shell_selection(
            **{
                "home": self.home,
                "storage_provider": self.storage,
                "mounted_runtime": self.mounted,
                "computer_selection_id": self.selection,
                "choice": choice,
                "review_token": view.review_token,
                "expected_revision": view.selection_revision,
                "actor_id": "local.node.operator",
                "command_origin": "local.http",
                **changes,
            }
        )

    def plan(self):
        return read_conversation_computer_plan(
            storage_provider=self.storage,
            expected_history=self.storage.expected_history,
            descriptor=self.resource.descriptor,
            binding=self.binding,
        )

    def history(self):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            return [
                event
                for event in session.events.list_events_by_type(event_types=(SETTING_EVENT_TYPE,))
                if event.payload["scope_type"] == "computer.resource.shell_selection"
            ]

    def function_tool_roles(self):
        resource = SimpleNamespace(mounted_resource=self.resource, binding=self.binding)
        roles = PreparedFunctionToolRunRoles(
            profile=None,
            computer=SimpleNamespace(_prepared_resource_for_currentness=lambda: resource),
            binding=None,
            _scope=None,
            _surface=None,
            _challenge_expires=None,
            _owner_thread=get_ident(),
        )
        return roles.with_conversation_computer_plan(
            storage_provider=self.storage, expected_history=self.storage.expected_history
        )

    def displayed_plan(self, shell):
        limits = sequential_run_computer_limits_from_direct(
            self.resource.descriptor.limits, platform_family=self.binding.platform_family
        )
        policy = seal_sequential_run_computer_policy(
            presenter_id=SEQUENTIAL_RUN_COMPUTER_CLI_PRESENTER_ID,
            approval_method=SEQUENTIAL_RUN_COMPUTER_CLI_APPROVAL_METHOD,
            limits=limits,
            predicate_count=1,
            computer_allowance=1,
            delegation_lifetime_seconds=600,
        )
        delegated = sequential_computer_binding_from_direct(
            self.binding, policy_digest=policy.digest, limits_digest=limits.digest
        )
        agent = SequentialAgentRunBinding(
            dict(fixture_agent_binding().payload)
            | {
                "host_generation_id": self.binding.host_generation_id,
                "computer_binding": delegated,
            }
        )
        evidence = SimpleNamespace(
            model=SimpleNamespace(
                authority_snapshot=SimpleNamespace(
                    provider_class="cloud_api", data_egress_class="external_provider"
                )
            )
        )
        computer = SimpleNamespace(
            policy=policy,
            limits=limits,
            _prepared_resource_for_currentness=lambda: SimpleNamespace(
                mounted_resource=self.resource
            ),
        )
        issued = datetime(2026, 8, 1, tzinfo=UTC)
        result, _ = _prepare_result_and_computer_plan(
            binding=agent,
            evidence=evidence,
            computer=computer,
            request=AgentRunRequest.from_sequential_payload(
                {"schema_version": 1, "goal": [{"type": "text", "text": "Test"}]}
            ),
            computer_cwd=WORK,
            computer_predicates=[shell.predicate],
            computer_allowance=1,
            delegation_lifetime_seconds=600,
            challenge_token=SequentialRunChallengeToken.generate(),
            issued=issued,
            challenge_expires=issued + timedelta(seconds=300),
            provisional_delegation_expires=issued + timedelta(seconds=600),
            command_origin="local.cli",
            authority_scope="app_home:/tmp/brane",
            presenter_session_id=None,
        )
        return result.plan.payload

    def test_selected_shell_binds_ordinary_and_function_tool_proposals_without_permission(self):
        first = self.inspect()
        self.assertEqual(
            (first.state, first.selection_revision, first.executable_revision),
            ("not_selected", 0, POWERSHELL.executable_revision),
        )
        for prepare in (self.plan, self.function_tool_roles):
            with self.assertRaisesRegex(ShellReviewRequired, "computer_shell_review_required"):
                prepare()
        self.assertEqual(self.history(), [])
        saved = self.save("powershell", first)
        plan = self.plan()
        roles, tool_predicate = self.function_tool_roles()
        self.assertEqual(saved, self.inspect())
        self.assertEqual((saved.state, saved.selection_revision), ("selected", 1))
        self.assertEqual(self.save("powershell", saved), saved)
        self.assertEqual(len(self.history()), 1)
        self.assertEqual(
            self.history()[0].payload["value"],
            {"choice": "powershell", "revision": 1, "review_digest": first.review_token},
        )
        self.assertEqual(plan.review, saved)
        self.assertEqual(plan.predicate, tool_predicate)
        self.assertEqual(plan, roles._conversation_computer_plan)
        self.assertEqual(
            plan.predicate,
            {
                "schema_id": "computer.execute.predicate.run_delegated.v1",
                "schema_version": 1,
                "predicate_ordinal": 1,
                "approval_requirement": "per_operation",
                "predicate_kind": "advertised_shell",
                "executable": POWERSHELL.executable,
                "dialect_id": POWERSHELL.dialect_id,
                "shell_profile_id": POWERSHELL.shell_profile_id,
                "executable_revision": POWERSHELL.executable_revision,
                "arbitrary_shell_script": True,
            },
        )
        declined = self.save("disabled", saved)
        self.assertEqual(declined.state, "disabled")
        for prepare in (self.plan, self.function_tool_roles):
            with self.assertRaises(ShellReviewRequired):
                prepare()
        with (
            self.storage.session(readonly=True) as session,
            session.read_snapshot(),
            self.assertRaises(ShellReviewRequired),
        ):
            plan.require_current(session)
        self.assertEqual(
            [e.payload["value"]["choice"] for e in self.history()], ["powershell", "disabled"]
        )

    def test_standard_runner_sends_the_advertised_windows_path_to_challenge_custody(self):
        fixture = presenter.SequentialPresenterBindingTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        runner = fixture.runner
        runner._app_home = self.home
        runner._expected_history = self.storage.expected_history
        runner._storage_provider = self.storage
        runner._computer_resources = self.catalog
        custody = presenter._CapturePreparationCustody()
        runner._challenge_custody = custody
        document = presenter._preset_document_v5(computer_selection_id=self.selection)
        # Capture the validated request before the fixture would create any Run.
        # The request carries the actual local fixture workspace. The independent
        # Windows contract case below validates a Windows path against this same predicate.
        workspace = presenter._workspace(Path(self.enterContext(TemporaryDirectory())))
        args = dict(
            claimed=presenter._claimed_turn(),
            goal_text_blocks=("Hello",),
            artifact_blocks=(),
            conversation_history=AgentRunConversationHistorySource(messages=(), truncated=False),
            workspace=workspace,
            activity_sink=lambda *_: None,
        )
        with patch.object(
            runner, "_current_preset", return_value=SimpleNamespace(document=document)
        ):
            declined = runner.invoke(**args)
            self.assertEqual(declined.reason_code, "computer_shell_review_required")
            self.assertIsNone(custody.request)
            self.save("powershell", self.inspect())
            runner.invoke(**args)
        self.assertEqual(custody.request.payload["computer_predicates"][0], self.plan().predicate)
        self.assertEqual(custody.request.payload["computer_cwd"], str(workspace.work))

    def test_disabled_choice_is_rechecked_in_both_serialized_initial_approval_writers(self):
        selected = self.save("powershell", self.inspect())
        plan = self.plan()
        self.save("disabled", selected)
        fixture = presenter.SequentialPresenterBindingTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.runner._expected_history = self.storage.expected_history
        prepared_plan = self.displayed_plan(plan)
        consent = PreparedFunctionToolInitialConsent(
            profile=None,
            computer=None,
            binding=SimpleNamespace(
                computer_binding_digest=prepared_plan["computer_binding_digest"]
            ),
            prepare_result=SimpleNamespace(plan=SimpleNamespace(payload=prepared_plan)),
            computer_plan=None,
            owner_thread=get_ident(),
            reviewed_conversation_shell=plan,
        )
        with self.storage.session() as session, session.transaction() as scope:
            with self.assertRaises(SequentialRunInitialChallengeShellReviewChanged):
                fixture.runner._revalidate_turn(
                    session,
                    scope=scope,
                    claimed=None,
                    prepare_request=None,
                    conversation_history=None,
                    workspace=None,
                    computer_plan=plan,
                    prepared_plan=prepared_plan,
                )
            with self.assertRaises(SequentialRunInitialChallengeShellReviewChanged):
                consent.require_current(_storage_session=session, _transaction_scope=scope)
        self.assertEqual(
            [event.payload["value"]["choice"] for event in self.history()],
            ["powershell", "disabled"],
        )

    def test_old_release_unknown_dialect_and_changed_binary_cannot_gain_an_implicit_choice(self):
        first = self.inspect()
        saved = self.save("powershell", first)
        for profile in (
            replace(POWERSHELL, executable_revision="sha256:" + "2" * 64),
            replace(POWERSHELL, executable=r"D:\OS\System32\WindowsPowerShell\v1.0\powershell.exe"),
            replace(POWERSHELL, dialect_id="shell.other"),
            replace(POWERSHELL, executable_revision="opaque-v1"),
            None,
        ):
            with self.subTest(profile=profile):
                self.set_resource((profile,) if profile else ())
                current = self.inspect()
                self.assertIn(current.state, ("stale", "unavailable"))
                self.assertNotEqual(current.review_token, saved.review_token)
                with self.assertRaises(ShellSelectionConflict):
                    self.save("powershell", saved)
                with self.assertRaises(ShellReviewRequired):
                    self.plan()
                if current.shell_profile_id is None:
                    with self.assertRaises(ShellSelectionUnavailable):
                        self.save("powershell", current)
        self.assertEqual(self.save("disabled", self.inspect()).state, "disabled")
        self.assertEqual(len(self.history()), 2)

    def test_cold_reference_rotation_preserves_review_but_release_and_principal_drift_do_not(self):
        saved = self.save("powershell", self.inspect())
        original_binding = self.binding
        original_plan = self.plan()
        original_display = self.displayed_plan(original_plan)
        with patch.object(fixtures, "RESOURCE_REFERENCE", "00000000-0000-4000-8000-000000000094"):
            self.set_resource()
        self.assertNotEqual(self.binding.resource_reference, original_binding.resource_reference)
        self.assertEqual(self.inspect(), saved)
        plan = self.plan()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            prepared = self.displayed_plan(plan)
            self.assertNotEqual(prepared["computer_binding_digest"], self.binding.digest)
            self.assertEqual(prepared["resource_reference"], self.binding.resource_reference)
            plan.require_current(session, prepared_plan=prepared)
            with self.assertRaises(ShellReviewRequired):
                original_plan.require_current(session, prepared_plan=prepared)
            for change in (
                {"computer_binding_digest": original_display["computer_binding_digest"]},
                {"computer_binding_digest": self.binding.digest},
                {"policy_digest": "sha256:" + "3" * 64},
                {"limits_digest": "sha256:" + "4" * 64},
                {
                    "computer_predicates": [
                        plan.predicate | {"approval_requirement": "run_delegated"}
                    ]
                },
            ):
                with self.subTest(change=tuple(change)), self.assertRaises(ShellReviewRequired):
                    plan.require_current(session, prepared_plan=dict(prepared) | change)
        for field, replacement in (
            ("MANIFEST_DIGEST", "sha256:" + "d" * 64),
            ("ARTIFACT_REVISION", "sha256:" + "e" * 64),
            ("HOST_PRINCIPAL_REVISION", "new-test-principal"),
        ):
            with self.subTest(field=field), patch.object(fixtures, field, replacement):
                self.set_resource()
                self.assertEqual(self.inspect().state, "stale")
                with self.assertRaises(ShellReviewRequired):
                    self.plan()
        self.assertEqual(len(self.history()), 1)

    def test_concurrent_conflicting_decisions_require_a_new_review(self):
        view = self.inspect()
        barrier = Barrier(2)

        def save(choice):
            barrier.wait(timeout=10)
            try:
                return self.save(choice, view).state
            except ShellSelectionConflict:
                return "conflict"

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(save, ("powershell", "disabled")))
        self.assertEqual(outcomes.count("conflict"), 1)
        self.assertEqual(self.inspect().selection_revision, 1)
        self.assertEqual(len(self.history()), 1)

    def test_wrong_actor_origin_workspace_or_displayed_review_writes_nothing(self):
        view = self.inspect()
        for change in (
            {"actor_id": "plugin.test"},
            {"command_origin": "remote.http"},
            {"review_token": "sha256:" + "0" * 64},
            {"expected_revision": 1},
            {"home": self.home / "different"},
        ):
            with (
                self.subTest(change=tuple(change)),
                self.assertRaises((ShellSelectionConflict, ShellSelectionUnavailable)),
            ):
                self.save("powershell", view, **change)
        self.assertEqual(self.history(), [])

    def test_actual_request_contract_preserves_full_script_and_cwd_and_refuses_substitution(self):
        self.save("powershell", self.inspect())
        plan = AgentRunSequentialComputerPlan(
            {
                "schema_id": "agent.run.sequential.computer_plan.v1",
                "schema_version": 1,
                "role_alias": "computer",
                "safe_resource_descriptor": self.resource.descriptor.payload,
                "approved_cwd": WORK,
                "approved_predicates": [self.plan().predicate],
                "allowance_total": 1,
                "delegation_expires_at": "2099-12-31T23:59:59Z",
                "principal_class": "current_user",
                "computer_output_flow_id": SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
                "mediated_callbacks_only": True,
                "agent_worker_containment": "none",
            }
        )
        arguments = [
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "Write-Output 'review fixture'",
        ]
        payload = {
            "schema_version": 1,
            "executable": POWERSHELL.executable,
            "arguments": arguments,
            "cwd": WORK,
        }
        request, approved = validate_run_delegated_request(payload, plan=plan)
        self.assertEqual(tuple(request.arguments), tuple(arguments))
        self.assertEqual(request.cwd, WORK)
        self.assertEqual(approved["approval_requirement"], "per_operation")
        for changed in ({"cwd": r"C:\unreviewed"}, {"executable": r"C:\unreviewed\powershell.exe"}):
            with (
                self.subTest(changed=changed),
                self.assertRaises(SequentialComputerCallbackUnavailable),
            ):
                validate_run_delegated_request(payload | changed, plan=plan)
        self.assertEqual(len(self.history()), 1)

    def _windows_web_approval(self, *, advertised):
        fixture = consent.RequestCommandConsentTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.request = ComputerExecutionRequest.from_payload(
            {
                "schema_version": 1,
                "executable": POWERSHELL.executable,
                "arguments": [
                    "-NoLogo",
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    "Write-Output 1",
                ],
                "cwd": WORK,
            },
            contract_id=self.resource.descriptor.contract_id,
        )
        predicates = None
        if advertised:
            self.save("powershell", self.inspect())
            predicates = [self.plan().predicate]
        fixture.web.operation_limits = self.resource.descriptor.limits
        fixture.presenter = fixture.web._presenter(
            computer_plan=_operation_computer_plan(
                fixture.request, descriptor=self.resource.descriptor, predicates=predicates
            ),
            timestamps=_TimestampSequence("2026-07-26T12:01:00Z", "2026-07-26T12:03:00Z"),
        )
        return fixture

    def test_selected_windows_powershell_requires_an_individual_decision_on_each_proposal(self):
        fixture = self._windows_web_approval(advertised=True)
        reviewed = []

        def review():
            packet = fixture.web._wait_for_packet(fixture.presenter)
            query = fixture.presenter.get_computer_operation_approval(
                presenter_session_id=fixture.web.session.presenter_session_id
            )
            self.assertFalse(query.can_remember_for_request)
            self.assertIsNone(query.folder)
            response = SequentialComputerOperationApprovalQueryResponse.from_projection(
                _operation_query_projection_from_result(query),
                request_scope=True,
                folder_scope=True,
            ).model_dump(mode="json", exclude_unset=True)
            self.assertNotIn("can_remember_for_request", response)
            self.assertNotIn("folder_for_request", response)
            self.assertEqual(response["packet"]["fingerprint"], packet.fingerprint)
            for kind in (consent.REQUEST_TARGET, consent.FOLDER_TARGET):
                decision = fixture.web._command(
                    packet,
                    SequentialRunApprovalDecisionValue.APPROVE,
                    proof_changes={"target_kind": kind},
                )
                self.assertEqual(
                    fixture.presenter.decide_computer_operation_approval(decision).state.value,
                    "unavailable",
                )
            self.assertEqual(fixture.web._read_approval(query.approval_id).state.value, "prepared")
            once = fixture.web._command(packet, SequentialRunApprovalDecisionValue.APPROVE)
            self.assertEqual(
                fixture.presenter.decide_computer_operation_approval(once).state.value, "approved"
            )
            reviewed.append((query.approval_id, packet.approval_plan_commitment))

        fixture.review = review
        first = fixture.propose(1, fixture.request)
        fixture.web._consume_and_release(first, fixture.request)
        fixture.web.utc.set("2026-07-26T12:03:00Z")
        fixture.propose(2, fixture.request)
        self.assertEqual(len(reviewed), 2)
        self.assertNotEqual(reviewed[0][0], reviewed[1][0])
        self.assertNotEqual(reviewed[0][1], reviewed[1][1])
        with fixture.web.run_storage.read("fixture.command.consent") as phase:
            self.assertEqual(
                list(
                    phase.session.events.list_events_by_type(
                        event_types=("kernel.sequential_computer.request_approval",)
                    )
                ),
                [],
            )

    def test_other_windows_exact_executable_predicate_preserves_explicit_request_consent(self):
        fixture = self._windows_web_approval(advertised=False)
        fixture.begin()
        fixture.review = None
        fixture.propose(2, fixture.request)
        with fixture.web.run_storage.read("fixture.command.consent") as phase:
            events = phase.session.events.list_events_by_type(
                event_types=("kernel.sequential_computer.request_approval",)
            )
        self.assertEqual([event.payload["decision"] for event in events], ["remember", "reuse"])

    def test_posix_still_uses_original_literal_and_does_not_create_any_shell_choice(self):
        self.set_resource((), contract=COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID)
        self.assertIsNone(self.inspect())
        plan = self.plan()
        self.assertIsNone(plan.review)
        self.assertEqual(
            (
                plan.predicate["executable"],
                plan.predicate["predicate_kind"],
                plan.predicate["approval_requirement"],
            ),
            ("/usr/bin/env", "exact_executable", "per_operation"),
        )
        self.assertEqual(self.history(), [])
