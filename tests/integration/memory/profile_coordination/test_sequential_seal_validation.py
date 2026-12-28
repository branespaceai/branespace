"""Complete sequential Memory seal validation retains exact mutation and retirement fences."""

from __future__ import annotations

import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.memory.operation_authority.authority_commands import (
    _revoke_prepared_memory_operation_authority,
)
from branespace.app.services.memory.operation_contracts.observations import (
    _seal_memory_observe_envelope,
)
from branespace.app.services.memory.operation_invocations.fanout_execution import (
    _invoke_memory_observe_profile_plan,
    _invoke_memory_recall_profile_plan,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.agents.sequential.runtime import sequential_runtime_fixture
from tests.support.memory.operations import operation_plans as plan_fixtures
from tests.support.memory.profiles.profile_fanout import _memory_events_at

from .pair_fixture import bound_memory_fixture

_OWNER = "_PreparedMemoryProfileCoordination"
_SEAL = "_FinalizedProfileCallerSeal"


class SequentialMemorySealValidationTests(unittest.TestCase):
    @contextmanager
    def arranged(self):
        with bound_memory_fixture(self) as fixture:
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


class SequentialMemoryDispatchSnapshotTests(unittest.TestCase):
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
