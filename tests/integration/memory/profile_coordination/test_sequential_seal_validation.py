"""Complete sequential Memory seal validation retains exact mutation and retirement fences."""

from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.sequential.memory.execution.observation_adapter import (
    _operation_fact_pair,
)
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.runtime.mounted.observations import (
    RuntimePublicationObservation,
)
from branespace.app.services.memory.operation_authority import (
    caller_execution_identity as identity_module,
)
from branespace.app.services.memory.operation_authority.authority_checks import (
    _MemoryOperationAuthorityInspectionState,
)
from branespace.app.services.memory.operation_authority.authority_commands import (
    _revoke_prepared_memory_operation_authority,
)
from branespace.app.services.memory.operation_authority.caller_execution_identity import (
    _MemoryProfileCallerExecutionIdentity,
)
from branespace.app.services.memory.operation_contracts.dtos import MemoryScopeProfile
from branespace.app.services.memory.operation_contracts.observations import (
    _seal_memory_observe_envelope,
)
from branespace.app.services.memory.operation_coordination.profiles.coordination import (
    _PreparedMemoryProfileCoordination,
)
from branespace.app.services.memory.operation_coordination.profiles.pair_currentness import (
    _MemoryProfileCoordinationCurrentnessPhase,
)
from branespace.app.services.memory.operation_invocations.fanout_execution import (
    _invoke_memory_observe_profile_plan,
    _invoke_memory_recall_profile_plan,
)
from branespace.app.services.memory.operation_invocations.observe_context import (
    _MemoryObserveContextController,
)
from branespace.app.services.memory.operation_invocations.recall_context import (
    _MemoryRecallContextController,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.agents.sequential.runtime import sequential_runtime_fixture
from tests.support.memory.operations import operation_plans as plan_fixtures
from tests.support.memory.profiles.profile_fanout import _memory_events_at

_OWNER = "_PreparedMemoryProfileCoordination"
_SEAL = "_FinalizedProfileCallerSeal"
_PARTICIPANT = "_ProfileScopedParticipantSeal"
_IDENTITY = "_MemoryProfileCallerExecutionIdentity"


class SequentialMemorySealValidationTests(unittest.TestCase):
    @contextmanager
    def arranged(self):
        source = (
            "def handle(request, context):\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': request['goal'][0]['text']}]}\n"
        )
        with (
            tempfile.TemporaryDirectory(prefix="branespace-memory-seal-") as temporary,
            sequential_runtime_fixture(
                Path(temporary), handler_source=source, memory_mode="bound"
            ) as fixture,
        ):
            owners = fixture.memory_owners
            assert owners is not None
            proof = owners.currentness
            lanes = []
            for owner in (proof._recall_owner, proof._observe_owner):
                lanes.append(
                    {
                        "seal": getattr(owner, _OWNER + "__caller_seal"),
                        "capsule": getattr(owner, _OWNER + "__capsule"),
                        "plan": getattr(owner, _OWNER + "__plan"),
                        "participants": getattr(owner, _OWNER + "__participant_seals"),
                        "identity": proof._execution_identity,
                    }
                )
            yield fixture, lanes
            self.assertFalse(fixture.model_call_log.exists())
            self.assertTrue(all(not path.exists() for path in fixture.memory_call_logs))

    @staticmethod
    def complete(lane, **changes):
        return lane["seal"]._revalidate_coordination_structure(
            **(
                {
                    "execution_identity": lane["identity"],
                    "plan": lane["plan"],
                    "participant_seals": lane["participants"],
                }
                | changes
            )
        )

    @staticmethod
    def route(lane):
        return lane["capsule"]._validate_finalized_profile_caller(
            final_plan=lane["plan"],
            execution_identity=lane["identity"],
            caller_seal=lane["seal"],
            participant_seals=lane["participants"],
        )

    def test_pair_checks_share_one_fresh_runtime_read_and_reject_later_revocation(self):
        from tests.integration.memory.profile_routing.caller_evidence.test_caller_bridge_currentness import (
            _runtime_reads,
        )

        with self.arranged() as (fixture, lanes):
            proof = fixture.memory_owners.currentness
            recall, observe = proof._recall_owner, proof._observe_owner
            evidence = getattr(lanes[0]["seal"], _SEAL + "__evidence")
            with _runtime_reads(evidence.outer_prebinding) as reads:
                recall._revalidate_agent_execution_pair(observe)
                self.assertEqual(len(reads), 1)
                recall._revalidate_agent_execution_pair(observe)
                self.assertEqual(len(reads), 2)
                recall._capture_profile_pair_currentness_seal(counterpart=observe)
                self.assertEqual(len(reads), 4)
            disable_plugin(
                home=proof._app_home,
                plugin_source_roots=proof._source_roots,
                plugin_id=proof._recall_plan.participants[0].provider_activation.plugin_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            with self.assertRaises(RuntimeError):
                recall._revalidate_agent_execution_pair(observe)

    def test_pair_capture_retains_full_recheck_for_substituted_pair_validator(self):
        with self.arranged() as (fixture, _):
            proof = fixture.memory_owners.currentness
            recall, observe = proof._recall_owner, proof._observe_owner
            original = _PreparedMemoryProfileCoordination._revalidate_agent_execution_pair
            calls = []

            def changed(owner, counterpart, **kwargs):
                calls.append(owner)
                original(owner, counterpart, **kwargs)
                if len(calls) == 1:
                    disable_plugin(
                        home=proof._app_home,
                        plugin_source_roots=proof._source_roots,
                        plugin_id=proof._recall_plan.participants[0].provider_activation.plugin_id,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    )

            with (
                patch.object(
                    _PreparedMemoryProfileCoordination, "_revalidate_agent_execution_pair", changed
                ),
                self.assertRaises(RuntimeError),
            ):
                recall._capture_profile_pair_currentness_seal(counterpart=observe)
            self.assertEqual(calls, [recall, recall])

    def test_pair_capture_rechecks_mutation_after_final_nested_snapshot(self):
        with self.arranged() as (fixture, lanes):
            proof = fixture.memory_owners.currentness
            recall, observe = proof._recall_owner, proof._observe_owner
            name = _OWNER + "__revalidate_snapshot"
            original = getattr(_PreparedMemoryProfileCoordination, name)
            custody = lanes[0][
                "capsule"
            ]._VolatileMemoryProfilePlanCoordinationCapsule__admission_custody[0]
            handler = custody.admission.provider_currentness._evidence.handler
            # The final plan is an inert, detached custody token. Currentness
            # consumes the live provider evidence, so mutate that exact input.
            self.assertIsNot(handler, lanes[0]["plan"].participants[0].handler)
            original_handler = object.__getattribute__(handler, "handler")
            calls = []

            def changed(owner, **kwargs):
                calls.append(owner)
                original(owner, **kwargs)
                if len(calls) == 4:
                    # The first complete pair check has finished its final
                    # lane validation. Only the next full pair sees this drift.
                    object.__setattr__(handler, "handler", lambda _request, _context: None)

            try:
                with (
                    patch.object(_PreparedMemoryProfileCoordination, name, changed),
                    self.assertRaises(RuntimeError),
                ):
                    recall._capture_profile_pair_currentness_seal(counterpart=observe)
            finally:
                object.__setattr__(handler, "handler", original_handler)
            self.assertGreaterEqual(len(calls), 5)

    def test_failed_pair_observation_closes_it_and_retires_both_owners(self):
        with self.arranged() as (fixture, _):
            proof = fixture.memory_owners.currentness
            recall, observe = proof._recall_owner, proof._observe_owner
            observations = []

            def fail(observation, **_):
                observations.append(observation)
                raise ValueError("fixture observation failure")

            with (
                patch.object(RuntimePublicationObservation, "finish", fail),
                self.assertRaises(RuntimeError),
            ):
                recall._revalidate_agent_execution_pair(observe)
            self.assertEqual(len(observations), 1)
            with self.assertRaises(ValueError):
                observations[0]._require_open()
            for owner in (recall, observe):
                with self.assertRaises(RuntimeError):
                    owner._revalidate_ready()

    def test_complete_seal_and_route_each_check_live_identity_once_with_published_metadata(
        self,
    ):
        with self.arranged() as (_, lanes):
            validate = _MemoryProfileCallerExecutionIdentity._revalidate_structure
            for lane in lanes:
                with (
                    self.subTest(plan=type(lane["plan"]).__name__),
                    patch.object(
                        _MemoryProfileCallerExecutionIdentity,
                        "_revalidate_structure",
                        autospec=True,
                        side_effect=validate,
                    ) as checked,
                    patch.object(
                        identity_module,
                        "_validate_sequential_plan_join",
                        side_effect=AssertionError("cold plan join"),
                    ) as cold_join,
                    patch.object(
                        identity_module,
                        "_require_payload_witness",
                        side_effect=AssertionError("payload scan"),
                    ) as payload_scan,
                ):
                    self.complete(lane)
                    checked.assert_called_once_with(lane["identity"])
                    self.complete(lane)
                    self.assertEqual(checked.call_count, 2)
                    checked.reset_mock()
                    self.route(lane)
                    self.assertEqual(checked.call_count, 1)
                    self.route(lane)
                    self.assertEqual(checked.call_count, 2)
                    cold_join.assert_not_called()
                    payload_scan.assert_not_called()

            recall, observe = lanes
            for changed in (
                {"execution_identity": object()},
                {"execution_identity": object.__new__(_MemoryProfileCallerExecutionIdentity)},
                {"plan": replace(recall["plan"])},
                {"participant_seals": tuple(list(recall["participants"]))},
                {"participant_seals": list(recall["participants"])},
                {"participant_seals": (object(),)},
                {"participant_seals": observe["participants"]},
            ):
                with self.subTest(fields=tuple(changed)), self.assertRaises(RuntimeError):
                    self.complete(recall, **changed)
            evidence = getattr(recall["seal"], _SEAL + "__evidence")
            participant = recall["participants"][0]
            for target, field, value in (
                (evidence, "outer_prebinding", object()),
                (evidence, "profile", "memory_aware"),
                (participant, _PARTICIPANT + "__owner", observe["seal"]),
                (participant, _PARTICIPANT + "__ordinal", 1),
                (participant, _PARTICIPANT + "__state", "revoked"),
                (recall["seal"], _SEAL + "__state", "revoked"),
            ):
                with (
                    self.subTest(field=field),
                    patch.object(target, field, value),
                    self.assertRaises(RuntimeError),
                ):
                    self.complete(recall)
                self.complete(recall)
            original = recall["plan"].participants
            try:
                object.__setattr__(recall["plan"], "participants", (replace(original[0]),))
                with self.assertRaises(RuntimeError):
                    self.complete(recall)
            finally:
                object.__setattr__(recall["plan"], "participants", original)
            self.complete(recall)

    def test_identity_and_evidence_changes_inside_validation_fail_the_final_fences(self):
        with self.arranged() as (_, lanes):
            lane = lanes[0]
            evidence = getattr(lane["seal"], _SEAL + "__evidence")
            original = _MemoryProfileCallerExecutionIdentity._revalidate_structure
            mutations = (
                (lane["identity"], _IDENTITY + "__recall_plan", replace(lane["plan"])),
                (evidence, "outer_prebinding", object()),
            )
            for target, field, replacement in mutations:
                before = getattr(target, field)

                def mutate(identity, *, target=target, field=field, replacement=replacement):
                    original(identity)
                    setattr(target, field, replacement)

                try:
                    with (
                        self.subTest(field=field),
                        patch.object(
                            _MemoryProfileCallerExecutionIdentity, "_revalidate_structure", mutate
                        ),
                        self.assertRaises(RuntimeError),
                    ):
                        self.complete(lane)
                finally:
                    setattr(target, field, before)
                self.complete(lane)

    def test_static_custody_revalidation_cannot_hide_participant_or_identity_revocation(self):
        with self.arranged() as (_, lanes):
            recall, observe = lanes
            for lane, revoke in (
                (recall, recall["participants"][0]._revoke),
                (observe, observe["identity"]._revoke),
            ):
                original = lane["capsule"]._validate_static_custody
                visited = []

                def static_then_revoke(
                    capsule, *, original=original, revoke=revoke, visited=visited
                ):
                    original()
                    visited.append(True)
                    revoke()

                with (
                    self.subTest(plan=type(lane["plan"]).__name__),
                    patch.object(
                        type(lane["capsule"]), "_validate_static_custody", static_then_revoke
                    ),
                    self.assertRaises(RuntimeError),
                ):
                    self.route(lane)
                self.assertEqual(visited, [True])
                with self.assertRaises(RuntimeError):
                    self.complete(lane)

    def test_identity_revoked_after_participant_live_check_cannot_escape_complete_validation(self):
        with self.arranged() as (_, lanes):
            lane = lanes[0]
            participant_type = type(lane["participants"][0])
            original = participant_type._is_live_for_owner
            revoked = []

            def revoke_after_live_check(participant_seal, **kwargs):
                current = original(participant_seal, **kwargs)
                if current and not revoked:
                    revoked.append("started")
                    lane["identity"]._revoke()
                    revoked.append("completed")
                return current

            with (
                patch.object(participant_type, "_is_live_for_owner", revoke_after_live_check),
                self.assertRaises(RuntimeError),
            ):
                self.complete(lane)
            self.assertEqual(revoked, ["started", "completed"])

    def test_identity_revoked_after_live_structure_check_cannot_escape_seal_validation(self):
        with self.arranged() as (_, lanes):
            lane = lanes[0]
            identity_type = _MemoryProfileCallerExecutionIdentity
            original_structure = identity_type._revalidate_structure
            plan_type = type(lane["plan"])
            revoked = []

            def structure_then_revoke(identity):
                result = original_structure(identity)
                if identity is lane["identity"] and not revoked:
                    revoked.append("started")
                    identity._revoke()
                    revoked.append("completed")
                return result

            with (
                patch.object(identity_type, "_revalidate_structure", structure_then_revoke),
                patch.object(
                    plan_type, "__post_init__", side_effect=AssertionError("cold plan validation")
                ) as cold_plan,
                self.assertRaises(RuntimeError),
            ):
                lane["seal"]._revalidate_execution_identity_and_seal_structure(
                    execution_identity=lane["identity"], plan=lane["plan"]
                )
            cold_plan.assert_not_called()
            self.assertEqual(revoked, ["started", "completed"])


class SequentialMemoryDispatchSnapshotTests(unittest.TestCase):
    def test_runtime_fixture_closes_every_selected_storage_owner(self):
        from branespace.data_layer.transactions.connections import ConnectionOwner

        original, owners = ConnectionOwner.__init__, []

        def created(owner, **values):
            original(owner, **values)
            owners.append(owner)

        with patch.object(ConnectionOwner, "__init__", created), self.arranged():
            self.assertTrue(owners)
            self.assertTrue(any(owner.state().owned for owner in owners))
        self.assertTrue(all(owner.state().closed for owner in owners))
        self.assertTrue(all(owner.state().owned == 0 for owner in owners))

    @contextmanager
    def arranged(self):
        original_source = plan_fixtures._runtime_source

        def instrumented_source(**kwargs):
            source = original_source(**kwargs).replace(
                "from __future__ import annotations\n",
                "from __future__ import annotations\nimport json\n",
                1,
            )
            for operation in ("recall", "observe"):
                marker = f"async def handle_{operation}(request, context):\n"
                capture = (
                    '    with open(LOG_PATH + ".requests.jsonl", "a", encoding="utf-8") as out:\n'
                    f'        out.write(json.dumps({{"operation": "{operation}",\n'
                    '            "text_inputs": request.text_inputs,\n'
                    '            "memory_scope_id": context.memory_scope_id,\n'
                    '            "binding_digest": getattr(context, "operation_binding_digest", None)'
                    '}) + "\\n")\n'
                )
                self.assertEqual(source.count(marker), 1)
                source = source.replace(marker, marker + capture, 1)
            return source

        model_source = (
            "def handle(request, context):\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': request['goal'][0]['text']}]}\n"
        )
        with (
            tempfile.TemporaryDirectory(prefix="branespace-memory-dispatch-") as temporary,
            patch.object(plan_fixtures, "_runtime_source", instrumented_source),
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=model_source,
                memory_mode="bound",
                memory_recall_items=("captured fixture memory",),
            ) as fixture,
        ):
            yield fixture
            self.assertFalse(fixture.model_call_log.exists())

    @staticmethod
    def invoke(fixture, operation, callback):
        proof = fixture.memory_owners.currentness
        arguments = {
            "app_home": fixture.app_home,
            "plugin_source_roots": (fixture.source_root,),
            "mounted_runtime": fixture.mounted_runtime,
            "prepared_owner": getattr(proof, f"_{operation}_owner"),
            "command_origin": "local.cli",
            "vault": None,
            "revalidate_outer_flow": callback,
        }
        if operation == "recall":
            return _invoke_memory_recall_profile_plan(
                **arguments,
                text_inputs=("synthetic recall input",),
                parent_operation_id=str(uuid4()),
            )
        return _invoke_memory_observe_profile_plan(
            **arguments,
            envelope=_seal_memory_observe_envelope(
                text_inputs=("synthetic observe input",),
                causal_exclusion_id=str(uuid4()),
            ),
        )

    @staticmethod
    def current_pair_callback(fixture, operation):
        proof = fixture.memory_owners.currentness
        phase = _MemoryProfileCoordinationCurrentnessPhase

        def inspect_pair():
            # Direct fanout owns these phases; the agent wrapper is not invoked.
            state = proof._pair_seal._inspect_agent_execution_pair_currentness(
                app_home=fixture.app_home,
                source_roots=(fixture.source_root,),
                mounted_runtime=fixture.mounted_runtime,
                recall_phase=phase.CLAIMED if operation == "recall" else phase.RETIRED_TERMINAL,
                observe_phase=phase.READY if operation == "recall" else phase.CLAIMED,
            )
            if state is _MemoryOperationAuthorityInspectionState.READY:
                return None
            if state is _MemoryOperationAuthorityInspectionState.DENIED:
                return "authority_denied"
            return "unavailable"

        return inspect_pair

    def test_recall_and_observe_dispatch_use_published_metadata_after_input_mutation(self):
        with self.arranged() as fixture:
            proof = fixture.memory_owners.currentness
            captured = {}
            mutations = []
            foreign_reads = []

            class ForeignHandler:
                @property
                def handler(self):
                    foreign_reads.append("handler")
                    raise AssertionError("detached handler was read")

            def change(target, field, value):
                mutations.append((target, field, getattr(target, field)))
                object.__setattr__(target, field, value)

            try:
                for operation, controller_type in (
                    ("recall", _MemoryRecallContextController),
                    ("observe", _MemoryObserveContextController),
                ):
                    with self.subTest(operation=operation):
                        plan = getattr(proof, f"_{operation}_plan")
                        token = plan.participants[0]
                        snapshot = proof._execution_identity._snapshot_for_plan(plan)._participant(
                            token
                        )
                        expected = snapshot._materialize()
                        captured[operation] = expected
                        change(
                            token,
                            "selection",
                            replace(
                                token.selection,
                                memory_scope=MemoryScopeProfile("fixture.detached.scope.v1"),
                                participant_ordinal=11,
                                participant_required=False,
                            ),
                        )
                        change(token, "handler", ForeignHandler())
                        change(token.binding, "payload", MappingProxyType({"detached": "binding"}))
                        change(
                            token.authority_scope,
                            "payload",
                            MappingProxyType({"detached": "authority"}),
                        )
                        derived = []
                        original_init = controller_type.__init__

                        def capture_context(
                            controller, *, original_init=original_init, derived=derived, **kwargs
                        ):
                            original_init(controller, **kwargs)
                            derived.append(kwargs["participant"])

                        with patch.object(controller_type, "__init__", capture_context):
                            result = self.invoke(
                                fixture, operation, self.current_pair_callback(fixture, operation)
                            )
                        if operation == "observe":
                            facts = _memory_events_at(fixture.app_home)[-2:]
                            provider = fixture.mounted_runtime.loading_result._publication_metadata.storage_provider
                            fact_arguments = {
                                "operation_id": result.lanes[0].lane_operation_id,
                                "parent_operation_id": facts[0].payload["parent_operation_id"],
                            }
                            # The sequential wrapper must match terminal facts using the
                            # same captured semantics, while the original token stays corrupt.
                            with (
                                provider.session(readonly=True) as session,
                                session.read_snapshot(),
                            ):
                                matched = _operation_fact_pair(
                                    session.events,
                                    participant=snapshot._materialize(),
                                    **fact_arguments,
                                )
                                self.assertEqual(
                                    tuple(fact.id for fact in matched),
                                    tuple(fact.id for fact in facts),
                                )
                                with self.assertRaises((KeyError, ValueError)):
                                    _operation_fact_pair(
                                        session.events, participant=token, **fact_arguments
                                    )
                        self.assertEqual(
                            result.fanout_state,
                            "succeeded" if operation == "recall" else "completed",
                            (result.fanout_reason, result.lanes),
                        )
                        self.assertEqual(len(derived), 1)
                        self.assertIsNot(derived[0], token)
                        self.assertEqual(derived[0].selection, expected.selection)
                        # The DTO used by the completed effect cannot alter later metadata.
                        object.__setattr__(derived[0], "selection", token.selection)
                        object.__setattr__(
                            derived[0].binding, "payload", MappingProxyType({"detached": "effect"})
                        )
                        fresh = snapshot._materialize()
                        self.assertEqual(fresh.selection, expected.selection)
                        self.assertEqual(fresh.binding.payload, expected.binding.payload)
                        if operation == "recall":
                            self.assertEqual(
                                tuple(item.text for item in result.items),
                                ("captured fixture memory",),
                            )
            finally:
                for target, field, original in reversed(mutations):
                    object.__setattr__(target, field, original)

            self.assertEqual(foreign_reads, [])
            requests = [
                json.loads(line)
                for line in Path(str(fixture.memory_call_logs[0]) + ".requests.jsonl")
                .read_text(encoding="utf-8")
                .splitlines()
            ]
            self.assertEqual([row["operation"] for row in requests], ["recall", "observe"])
            for row in requests:
                operation = row["operation"]
                self.assertEqual(row["text_inputs"], [f"synthetic {operation} input"])
                self.assertEqual(
                    row["memory_scope_id"],
                    captured[operation].selection.memory_scope.memory_scope_id,
                )
            self.assertEqual(requests[1]["binding_digest"], captured["observe"].binding.digest)
            events = _memory_events_at(fixture.app_home)
            self.assertEqual(len(events), 4)
            for event, operation in zip(
                events, ("recall", "recall", "observe", "observe"), strict=True
            ):
                metadata = captured[operation]
                self.assertEqual(event.payload["binding_digest"], metadata.binding.digest)
                self.assertEqual(
                    event.payload["authority_scope_digest"], metadata.authority_scope.digest
                )
                self.assertEqual(
                    event.payload["selected_provider_id"], metadata.selection.provider_id
                )
                self.assertEqual(
                    event.payload["provider_ordinal"], metadata.selection.participant_ordinal
                )
                self.assertEqual(
                    event.payload["provider_required"], metadata.selection.participant_required
                )
            self.assertFalse(fixture.memory_call_logs[1].exists())

    def test_grant_revocation_during_outer_callback_stops_both_provider_dispatches(self):
        with self.arranged() as fixture:
            proof = fixture.memory_owners.currentness
            for operation in ("recall", "observe"):
                plan = getattr(proof, f"_{operation}_plan")
                participant = (
                    proof._execution_identity._snapshot_for_plan(plan)
                    ._materialize()
                    .participants[0]
                )
                revocations = []

                def revoke_current_grant(*, participant=participant, revocations=revocations):
                    if not revocations:
                        revoked = _revoke_prepared_memory_operation_authority(
                            home=fixture.app_home,
                            storage_provider=(
                                fixture.mounted_runtime.loading_result._publication_metadata.storage_provider
                            ),
                            runtime_snapshot=fixture.mounted_runtime.loading_result,
                            prepared=participant,
                            command_origin="local.cli",
                            actor_id=None,
                        )
                        self.assertTrue(revoked.grant_found)
                        revocations.append(revoked)
                    return None

                with self.subTest(operation=operation):
                    result = self.invoke(fixture, operation, revoke_current_grant)
                    self.assertEqual(len(revocations), 1)
                    self.assertEqual(len(result.lanes), 1)
                    self.assertEqual(result.lanes[0].invocation_state, "authority_denied")
            self.assertTrue(all(not path.exists() for path in fixture.memory_call_logs))

    def test_identity_revocation_during_outer_callback_stops_provider_dispatch(self):
        for operation in ("recall", "observe"):
            with self.subTest(operation=operation), self.arranged() as fixture:
                proof = fixture.memory_owners.currentness
                revocations = []

                def revoke_identity(*, proof=proof, revocations=revocations):
                    proof._execution_identity._revoke()
                    revocations.append(True)
                    return None

                result = self.invoke(fixture, operation, revoke_identity)
                self.assertEqual(revocations, [True])
                self.assertEqual(result.fanout_state, "unavailable")
                self.assertTrue(all(not path.exists() for path in fixture.memory_call_logs))
                self.assertEqual(_memory_events_at(fixture.app_home), ())
