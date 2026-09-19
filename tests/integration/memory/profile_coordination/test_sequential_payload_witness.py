"""Published Memory metadata isolates inputs while live custody remains exact."""

from __future__ import annotations

import cProfile
import unittest
from collections.abc import Mapping
from dataclasses import fields, replace
from types import MappingProxyType
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.preparation.initial import (
    prepare_function_tool_initial_consent,
)
from branespace.app.services.memory.operation_authority import caller_execution_identity as owner
from branespace.app.services.memory.operation_authority import prepared_pair_snapshot as snapshot
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.models.model_inference_authority import ModelInferenceAuthorityScope
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.scopes import ModelToolsAuthorityScope
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_remote_authority as remote_fixture,
)
from tests.unit.agents.run_contracts import test_function_tool_initial_challenges as consent

_PREFIX = "_MemoryProfileCallerExecutionIdentity"


class SequentialPayloadWitnessTests(unittest.TestCase):
    def setUp(self):
        self.fixture = remote_fixture.RemoteFunctionToolAuthorityTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp(with_memory=True, tool_names=("first", "second", "third"))
        self.fixture.authorize(self.fixture.grants.inspect())
        _, request, _ = consent.payloads(self.fixture.profile.record.document.execution_profile)
        profile = self.fixture.profile
        request["request"]["metadata"]["branespace.conversation_turn.v1"].update(
            preset_id=profile.record.preset_id,
            preset_revision=profile.record.revision,
            conversation_authority_agent_provider_id=profile.record.document.agent_provider_id,
            conversation_authority_agent_provider_plugin_id=profile.record.document.agent_provider_plugin_id,
        )
        prepared = prepare_function_tool_initial_consent(
            profile=self.fixture.profile,
            computer=self.fixture.computer,
            memory=self.fixture.grants._memory,
            request=request["request"],
            computer_cwd=request["computer_cwd"],
            computer_predicates=request["computer_predicates"],
        )
        self.addCleanup(prepared.memory_owner.revoke)
        self.identity = prepared.memory_owner._execution_identity
        self.values = {
            key: getattr(self.identity, _PREFIX + "__" + key)
            for key in (
                "outer_prebinding",
                "binding",
                "authority_scope",
                "recall_plan",
                "observe_plan",
            )
        }
        self.assertEqual(
            self.values["binding"].payload["schema_id"], "agent.run.sequential.binding.v2"
        )
        self.assertEqual(len(self.values["binding"].payload["function_tool_bindings"]), 3)
        self.before_events = self.fixture.harness.events.list_events()
        self.addCleanup(self.assert_no_effects)

    def assert_no_effects(self):
        self.assertEqual(self.fixture.harness.requests(), [])
        self.assertFalse(self.fixture.memory_log.exists())
        self.assertEqual(self.fixture.harness.events.list_events(), self.before_events)

    def prove(self, **changed):
        return self.identity._require_sequential_payloads(**(self.values | changed))

    def test_hot_proofs_consume_immutable_facts_without_rebuilding_schemas(self):
        with (
            patch.object(
                owner,
                "_validate_sequential_identity_structure",
                side_effect=AssertionError("cold validator"),
            ),
            patch.object(
                SequentialAgentRunBinding,
                "__post_init__",
                side_effect=AssertionError("binding constructor"),
            ),
            patch.object(
                SequentialAgentRunAuthorityScope,
                "__post_init__",
                side_effect=AssertionError("scope constructor"),
            ),
            patch.object(
                snapshot, "_require_payload_witness", side_effect=AssertionError("payload rescan")
            ),
        ):
            self.identity._revalidate_structure()
            self.identity._revalidate_structure()
        payload, authority = self.prove()
        self.assertIs(type(payload), MappingProxyType)
        self.assertIs(type(payload["function_tool_bindings"]), tuple)
        with self.assertRaises(TypeError):
            payload["function_tool_bindings"] = ()
        with self.assertRaises(TypeError):
            authority["binding_digest"] = "changed"
        self.assertIs(self.prove()[0], payload)
        for key, value in self.values.items():
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                self.prove(**{key: object()})
            if key in ("binding", "authority_scope", "recall_plan", "observe_plan"):
                with self.subTest(copied=key), self.assertRaises(RuntimeError):
                    self.prove(**{key: replace(value)})

    def test_detached_payload_edits_are_ignored_but_record_substitution_is_rejected(self):
        class HostileMapping(Mapping):
            def __init__(self, value):
                self.value, self.lookups = value, 0

            def __iter__(self):
                return iter(self.value)

            def __len__(self):
                return len(self.value)

            def items(self):
                return self.value.items()

            def __getitem__(self, key):
                self.lookups += 1
                raise AssertionError("foreign mapping lookup")

        published = self.prove()
        for key in ("binding", "authority_scope"):
            record = self.values[key]
            original = record.payload
            hostile = HostileMapping(to_json_compatible(original))
            for replacement in (to_json_compatible(original), MappingProxyType(hostile)):
                try:
                    object.__setattr__(record, "payload", replacement)
                    with self.subTest(root=key):
                        self.identity._revalidate_structure()
                        self.assertIs(self.prove()[0], published[0])
                finally:
                    object.__setattr__(record, "payload", original)
            self.assertEqual(hostile.lookups, 0)
        array = self.values["binding"].payload["function_tool_bindings"]
        backing = array._values
        for replacement in (list(backing), tuple(list(backing)), ({"changed": True},)):
            try:
                array._values = replacement
                with self.subTest(backing=type(replacement).__name__):
                    self.assertIs(self.prove()[0], published[0])
            finally:
                array._values = backing
        binding = self.values["binding"]
        original_class = type(binding)
        try:
            object.__setattr__(binding, "__class__", SequentialAgentRunAuthorityScope)
            with self.assertRaises(RuntimeError):
                self.prove()
        finally:
            object.__setattr__(binding, "__class__", original_class)
        changed = self.changed_values(tools=True)
        original_roots = tuple(self.values[key].payload for key in ("binding", "authority_scope"))
        try:
            for key in ("binding", "authority_scope"):
                object.__setattr__(self.values[key], "payload", changed[key].payload)
            self.assertIs(self.prove()[0], published[0])
        finally:
            for key, payload in zip(("binding", "authority_scope"), original_roots, strict=True):
                object.__setattr__(self.values[key], "payload", payload)
        self.identity._revalidate_structure()

    def changed_values(self, *, tools=False):
        payload = to_json_compatible(self.values["binding"].payload)
        if tools:
            bindings = SavedToolBindingSet(
                tuple(SavedToolBinding(item) for item in payload["function_tool_bindings"][:-1])
            )
            base = payload["model_tools_authority_scope"]
            model = ModelInferenceAuthorityScope(
                {
                    key: base[key]
                    for key in ("schema_version", "provider", "model", "data_egress", "connection")
                }
            )
            scope = ModelToolsAuthorityScope.from_binding_set(
                execution_profile=payload["execution_profile"],
                model=model,
                bindings=bindings,
            )
            payload.update(
                function_tool_bindings=[
                    to_json_compatible(item.payload) for item in bindings.bindings
                ],
                function_tool_binding_set_digest=bindings.digest,
                model_tools_authority_scope=to_json_compatible(scope.payload),
                model_authority_scope_digest=scope.digest,
            )
        else:
            payload["agent_settings_revision"] = "synthetic.changed.settings.revision"
        binding = SequentialAgentRunBinding(payload)
        scope = to_json_compatible(self.values["authority_scope"].payload)
        scope["binding_digest"] = binding.digest
        authority = SequentialAgentRunAuthorityScope(scope)
        return self.values | {"binding": binding, "authority_scope": authority}

    def test_cold_validation_never_adopts_coherent_drift_after_its_original_capture(self):
        values = self.values | {
            "binding": replace(self.values["binding"]),
            "authority_scope": replace(self.values["authority_scope"]),
        }
        changed = self.changed_values()
        original = owner._validate_sequential_identity_structure
        calls = []

        def validated_then_changed(**kwargs):
            result = original(**kwargs)
            calls.append(True)
            if len(calls) == 1:
                # Both B records independently pass their real closed schemas;
                # the original retained A bytes must still remain authoritative.
                for key in ("binding", "authority_scope"):
                    object.__setattr__(kwargs[key], "payload", changed[key].payload)
            return result

        with (
            patch.object(owner, "_validate_sequential_identity_structure", validated_then_changed),
            self.assertRaises(RuntimeError),
        ):
            owner._mint_sequential_memory_profile_caller_execution_identity(**values)
        self.assertGreaterEqual(len(calls), 1)
        self.identity._revalidate_structure()

    def test_participant_materialization_decodes_only_that_participants_graph(self):
        counts = []
        for size in (1, 8, 32):
            plan, pair = self.scaling_pair(snapshot, size)
            retained = pair._plan(plan)
            profiler = cProfile.Profile()
            profiler.enable()
            materialized = [
                retained._participant(item)._materialize() for item in plan.participants
            ]
            profiler.disable()
            counts.append(
                sum(
                    row.callcount
                    for row in profiler.getstats()
                    if getattr(row.code, "co_name", None) == "decode"
                )
            )
            for original, detached in zip(plan.participants, materialized, strict=True):
                self.assertIsNot(detached, original)
                self.assertEqual(detached.binding.digest, original.binding.digest)
                self.assertEqual(detached.selection, original.selection)
            with self.assertRaises(ValueError):
                retained._participant(replace(plan.participants[0]))
        self.assertEqual(counts, [counts[0] * size for size in (1, 8, 32)])

        field = _PREFIX + "__plan_snapshots"
        original = getattr(self.identity, field)
        touched = []

        class Foreign:
            def _require_tokens(self):
                touched.append(True)
                raise AssertionError("foreign snapshot callback")

        try:
            for replacement in (Foreign(), (Foreign(), original[1]), tuple(reversed(original))):
                setattr(self.identity, field, replacement)
                with self.assertRaises(RuntimeError):
                    self.identity._snapshot_for_plan(self.values["recall_plan"])
        finally:
            setattr(self.identity, field, original)
        self.assertEqual(touched, [])
        self.assertIs(self.identity._snapshot_for_plan(self.values["recall_plan"]), original[0])

    def scaling_pair(self, implementation, size):
        # This is a representation-only graph probe. Repeated participant DTOs
        # are not an authorized fanout and never enter the cold publisher.
        original_plan = self.values["recall_plan"]
        plan = object.__new__(type(original_plan))
        for field in fields(original_plan):
            object.__setattr__(plan, field.name, getattr(original_plan, field.name))
        participants = tuple(replace(original_plan.participants[0]) for _ in range(size))
        object.__setattr__(plan, "participants", participants)
        encoder = implementation._Capture()
        root = encoder.encode(plan)
        participant_roots = tuple(encoder.encode(item) for item in participants)
        tokens = (
            object(),
            object(),
            object(),
            plan,
            self.values["observe_plan"],
            participants,
            self.values["observe_plan"].participants,
            plan.caller_activation,
            (),
        )
        pair = implementation._PreparedMemoryPairSnapshot(
            implementation._MINT,
            tokens,
            tuple(encoder.nodes),
            (None, root, None, (participant_roots, ())),
            (),
            (),
            (),
        )
        return plan, pair

    def test_outer_join_exit_cannot_hide_revocation_or_ref_drift(self):
        from branespace.app.services.agents.runs.sequential.memory.preparation import (
            outer_prebinding as outer,
        )

        validate = outer._require_sequential_outer_execution_values
        original_binding = self.values["binding"]
        copied = replace(original_binding)
        visited = []

        def validate_then_swap(**kwargs):
            validate(**kwargs)
            setattr(self.identity, _PREFIX + "__binding", copied)
            visited.append(True)

        try:
            with (
                patch.object(
                    outer, "_require_sequential_outer_execution_values", validate_then_swap
                ),
                self.assertRaises(RuntimeError),
            ):
                self.identity._revalidate_structure()
        finally:
            setattr(self.identity, _PREFIX + "__binding", original_binding)
        self.assertEqual(visited, [True])
        self.identity._revalidate_structure()

        def validate_then_revoke(**kwargs):
            validate(**kwargs)
            self.identity._revoke()

        with (
            patch.object(outer, "_require_sequential_outer_execution_values", validate_then_revoke),
            self.assertRaises(RuntimeError),
        ):
            self.identity._revalidate_structure()
        with self.assertRaises(RuntimeError):
            self.prove()


class ImmutableMemoryCaptureTests(unittest.TestCase):
    @staticmethod
    def roundtrip(value):
        capture = snapshot._Capture()
        root = capture.encode(value)
        return snapshot._materialize(tuple(capture.nodes), root)

    def test_closed_capture_preserves_types_aliases_order_and_detaches_mutable_arrays(self):
        shared = [True, 1, None, "žluťoučký", -(2**63), 2**63 - 1]
        value = {"second": shared, "first": shared}
        materialized = self.roundtrip(value)
        self.assertEqual(tuple(materialized), ("second", "first"))
        self.assertIs(materialized["second"], materialized["first"])
        self.assertIsNot(materialized["second"], shared)
        self.assertIs(type(materialized["second"][0]), bool)
        self.assertIs(type(materialized["second"][1]), int)
        self.assertEqual(materialized["second"], shared)
        encoded = snapshot._Capture()
        root = encoded.encode(value)
        nodes = tuple(encoded.nodes)
        first = snapshot._materialize(nodes, root)
        first["second"].clear()
        self.assertEqual(snapshot._materialize(nodes, root)["second"], shared)

    def test_foreign_classes_and_wrapped_mappings_never_run_callbacks(self):
        touched = []

        class HostileMeta(type):
            def __eq__(self, other):
                touched.append("equality")
                raise AssertionError

            def __hash__(self):
                touched.append("hash")
                raise AssertionError

        class Foreign(metaclass=HostileMeta):
            def __getattribute__(self, name):
                touched.append("getattribute")
                raise AssertionError

        class ForeignMapping(Mapping):
            def __getitem__(self, key):
                touched.append("getitem")
                raise AssertionError

            def __iter__(self):
                touched.append("iter")
                raise AssertionError

            def __len__(self):
                touched.append("len")
                raise AssertionError

        for value in (Foreign(), MappingProxyType(ForeignMapping())):
            with self.assertRaises(ValueError):
                snapshot._Capture().encode(value)
        self.assertEqual(touched, [])

    def test_cycles_and_resource_bounds_fail_before_publication(self):
        cyclic = []
        cyclic.append(cyclic)
        with self.assertRaises(ValueError):
            snapshot._Capture().encode(cyclic)
        for limit, value in (("_MAX_NODES", [0, 1]), ("_MAX_DEPTH", [[0]]), ("_MAX_BYTES", "é")):
            with (
                self.subTest(limit=limit),
                patch.object(snapshot, limit, 1),
                self.assertRaises(ValueError),
            ):
                snapshot._Capture().encode(value)
        with self.assertRaises(ValueError):
            snapshot._Capture().encode(2**257)
