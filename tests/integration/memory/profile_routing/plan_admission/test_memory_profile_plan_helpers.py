from __future__ import annotations

import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import branespace.app.services.memory.operation_coordination.plans.preparation as preparation
import branespace.app.services.memory.operation_coordination.plans.runtime_evidence as runtime_evidence
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_RECALL_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
)
from tests.support.memory.operations.operation_plans import (
    CALLER_PLUGIN_ID,
    _activation,
    _assert_unavailable,
    _recall_selection,
    _total_calls,
)
from tests.support.memory.profiles.profile_routes import (
    _build_model_only_caller_fixture,
    _profile_route_and_provider,
    _recall_contract_identity,
)


@contextmanager
def _model_only_caller(*, include_unrelated_contract_conflict=False):
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        fixture = _build_model_only_caller_fixture(
            root, include_unrelated_contract_conflict=include_unrelated_contract_conflict
        )
        with fixture.runtime:
            yield fixture, root / "model-only-caller-provider-calls.log"


class MemoryProfilePlanHelperTests(unittest.TestCase):
    def test_model_only_agent_composes_through_private_route_while_generic_prepare_rejects(
        self,
    ) -> None:
        with _model_only_caller() as (fixture, call_log):
            selection = _recall_selection(
                fixture,
                provider_number=1,
                ordinal=0,
            )
            caller_activation = _activation(fixture, CALLER_PLUGIN_ID)
            source, provider_evidence = _profile_route_and_provider(
                fixture,
                capability_name=MEMORY_RECALL_CAPABILITY_NAME,
                contract_identity=_recall_contract_identity(),
                provider_id=selection.provider_id,
            )

            self.assertEqual(
                fixture.runtime.active_capabilities.required_by_plugin(CALLER_PLUGIN_ID),
                (MODEL_INFER_CAPABILITY_NAME,),
            )
            self.assertNotIn(
                CALLER_PLUGIN_ID,
                tuple(record.manifest.id for record in source.records),
            )
            _assert_unavailable(
                self,
                lambda: preparation.prepare_memory_recall_participant(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                    runtime_snapshot=fixture.runtime,
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    selection=selection,
                ),
            )

            composed = runtime_evidence._compose_memory_runtime_evidence(
                caller_activation=caller_activation,
                provider_evidence=provider_evidence,
            )
            participant = preparation._prepare_memory_recall_participant_from_exact_evidence(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                runtime_snapshot=fixture.runtime,
                source=source,
                caller_activation=caller_activation,
                provider_evidence=provider_evidence,
                selection=selection,
            )

            self.assertIs(composed.caller_activation, caller_activation)
            self.assertIs(participant.caller_activation, caller_activation)
            self.assertEqual(participant.provider, provider_evidence.provider)
            equal_but_unsealed = replace(caller_activation)
            self.assertEqual(equal_but_unsealed, caller_activation)
            self.assertIsNot(equal_but_unsealed, caller_activation)
            _assert_unavailable(
                self,
                lambda: preparation._prepare_memory_recall_participant_from_exact_evidence(
                    home=fixture.app_home,
                    plugin_source_roots=(fixture.source_root,),
                    runtime_snapshot=fixture.runtime,
                    source=source,
                    caller_activation=equal_but_unsealed,
                    provider_evidence=provider_evidence,
                    selection=selection,
                ),
            )
            self.assertEqual(_total_calls(fixture), 0)
            self.assertFalse(call_log.exists())


if __name__ == "__main__":
    unittest.main()
