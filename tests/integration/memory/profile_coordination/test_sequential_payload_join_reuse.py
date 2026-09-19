"""Immutable payload reuse preserves each live outer custody and exit check."""

from __future__ import annotations

import unittest
from collections.abc import Mapping
from dataclasses import replace
from types import MappingProxyType
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.memory.preparation import (
    outer_prebinding as outer_owner,
)
from branespace.app.services.memory.operation_authority import caller_execution_identity as owner
from tests.integration.memory.profile_coordination import test_sequential_payload_witness as fixture

_IDENTITY = "_MemoryProfileCallerExecutionIdentity"
_OUTER = "_AgentRunSequentialMemoryOuterPrebinding"


class SequentialPayloadJoinReuseTests(unittest.TestCase):
    setUp = fixture.SequentialPayloadWitnessTests.setUp
    assert_no_effects = fixture.SequentialPayloadWitnessTests.assert_no_effects

    def outer_join(self, **changes):
        values = self.values | {"execution_identity": self.identity} | changes
        outer = values.pop("outer_prebinding")
        return outer._revalidate_retained_execution_join_structure(**values)

    def test_hot_checks_reuse_immutable_payloads_and_keep_live_outer_exit_checks(self):
        with (
            patch.object(
                owner, "_require_payload_witness", side_effect=AssertionError("payload scan")
            ) as reads,
            patch.object(
                owner,
                "_validate_sequential_plan_join",
                side_effect=AssertionError("cold plan join"),
            ) as joins,
            patch.object(
                owner, "canonical_json_bytes", side_effect=AssertionError("payload encoding")
            ) as encodings,
        ):
            self.identity._revalidate_structure()
            self.identity._revalidate_structure()
            reads.assert_not_called()
            joins.assert_not_called()
            encodings.assert_not_called()

        snapshots = []
        prove = owner._MemoryProfileCallerExecutionIdentity._require_sequential_payloads

        def capture(identity, **values):
            result = prove(identity, **values)
            snapshots.append(result)
            return result

        with patch.object(
            owner._MemoryProfileCallerExecutionIdentity, "_require_sequential_payloads", capture
        ):
            result = self.outer_join()
        self.assertEqual(len(snapshots), 2)
        self.assertIs(result, snapshots[-1][0])
        self.assertIs(result, snapshots[0][0])
        with self.assertRaises(TypeError):
            result["function_tool_bindings"] = ()
        self.assertIs(type(result["function_tool_bindings"]), tuple)
        self.assertEqual(len(result["function_tool_bindings"]), 3)

        plan_snapshot = self.identity._snapshot_for_plan(self.values["recall_plan"])
        metadata = plan_snapshot._materialize()
        provider_id = metadata.participants[0].selection.provider_id
        object.__setattr__(metadata.participants[0].selection, "provider_id", "changed copy")
        self.assertEqual(
            plan_snapshot._materialize().participants[0].selection.provider_id, provider_id
        )
        self.identity._revalidate_structure()

    def test_foreign_custody_rejects_and_detached_payloads_are_never_inspected(self):
        touched = []

        class ForeignOuter:
            def _revalidate_retained_execution_join_structure(self, **values):
                touched.append("outer")
                raise AssertionError("foreign outer was dispatched")

        class ForeignParticipant:
            @property
            def provider(self):
                touched.append("participant")
                raise AssertionError("foreign participant was inspected")

        class ForeignPayload(Mapping):
            def __getitem__(self, key):
                touched.append("payload")
                raise AssertionError("foreign payload was inspected")

            def __iter__(self):
                touched.append("payload")
                return iter(())

            def __len__(self):
                touched.append("payload")
                return 0

        with (
            patch.object(self.identity, _IDENTITY + "__outer_prebinding", ForeignOuter()),
            self.assertRaises(RuntimeError),
        ):
            self.identity._revalidate_structure()
        for identity in (object(), object.__new__(owner._MemoryProfileCallerExecutionIdentity)):
            with self.subTest(identity=type(identity).__name__), self.assertRaises(RuntimeError):
                self.outer_join(execution_identity=identity)
        published_payload = self.outer_join()
        for name in ("binding", "authority_scope"):
            record = self.values[name]
            original = record.payload
            try:
                object.__setattr__(record, "payload", MappingProxyType(ForeignPayload()))
                with self.subTest(payload=name):
                    self.identity._revalidate_structure()
                    self.assertIs(self.outer_join(), published_payload)
            finally:
                object.__setattr__(record, "payload", original)
        for name in ("recall_plan", "observe_plan"):
            plan = self.values[name]
            original = plan.participants
            try:
                object.__setattr__(plan, "participants", (ForeignParticipant(),))
                with self.subTest(plan=name), self.assertRaises(RuntimeError):
                    self.identity._revalidate_structure()
            finally:
                object.__setattr__(plan, "participants", original)
        self.assertEqual(touched, [])
        self.identity._revalidate_structure()

    def test_live_outer_join_mutation_still_precedes_identity_and_evidence_fences(self):
        outer = self.values["outer_prebinding"]
        evidence = getattr(outer, _OUTER + "__evidence")
        original = outer_owner._require_sequential_outer_execution_values
        for target, field, replacement in (
            (outer, _OUTER + "__evidence", replace(evidence)),
            (self.identity, _IDENTITY + "__outer_prebinding", object()),
            (self.identity, _IDENTITY + "__recall_plan", replace(self.values["recall_plan"])),
            (self.identity, _IDENTITY + "__state", "revoked"),
        ):
            before = getattr(target, field)
            visited = []

            def mutate(
                *, target=target, field=field, replacement=replacement, visited=visited, **values
            ):
                original(**values)
                setattr(target, field, replacement)
                visited.append(True)

            try:
                with (
                    self.subTest(field=field),
                    patch.object(outer_owner, "_require_sequential_outer_execution_values", mutate),
                    self.assertRaises(RuntimeError),
                ):
                    self.identity._revalidate_structure()
            finally:
                setattr(target, field, before)
            self.assertEqual(visited, [True])
            self.identity._revalidate_structure()

    def test_outer_join_ignores_detached_payload_edits_but_rejects_custody_changes(self):
        original = outer_owner._require_sequential_outer_execution_values
        binding = self.values["binding"]
        authority = self.values["authority_scope"]
        for target, field, replacement, denied in (
            (binding, "payload", MappingProxyType({"detached": "binding"}), False),
            (authority, "payload", MappingProxyType({"detached": "authority"}), False),
            (self.identity, _IDENTITY + "__binding", replace(binding), True),
            (self.identity, _IDENTITY + "__state", "revoked", True),
        ):
            before = getattr(target, field)
            visited = []

            def mutate(
                *, target=target, field=field, replacement=replacement, visited=visited, **values
            ):
                original(**values)
                object.__setattr__(target, field, replacement)
                visited.append(True)

            try:
                with (
                    self.subTest(field=field),
                    patch.object(outer_owner, "_require_sequential_outer_execution_values", mutate),
                ):
                    if denied:
                        with self.assertRaises(RuntimeError):
                            self.identity._revalidate_structure()
                    else:
                        self.identity._revalidate_structure()
                        self.assertEqual(
                            len(
                                self.identity._require_sequential_payloads(**self.values)[0][
                                    "function_tool_bindings"
                                ]
                            ),
                            3,
                        )
            finally:
                object.__setattr__(target, field, before)
            self.assertEqual(visited, [True])
            self.identity._revalidate_structure()
