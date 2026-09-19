from __future__ import annotations

import copy
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from typing import Any
from unittest import mock

import tests.system.memory.acceptance.memory_gate_a_graph_proof as memory_gate_a_graph_proof_module
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from tests.system.memory.acceptance.memory_gate_a_graph_materialization import (
    MEMORY_GATE_A_MATERIALIZATION_EVENT_TYPE,
    MemoryGateAMaterializationSelection,
    commit_memory_fact_proposal,
    reconcile_memory_graph,
)
from tests.system.memory.acceptance.memory_gate_a_graph_proof import (
    MemoryGateAAnchor,
    MemoryGateAGraphProofError,
    MemoryGateAGraphRequest,
    ValidatedMemoryFactProposal,
    default_memory_gate_a_proposal_profile,
    validate_memory_fact_result,
)
from tests.system.memory.acceptance.memory_gate_a_proof import (
    MemoryGateAProofKnownFailure,
    MemoryGateAProofOutcomeUnknown,
    MemoryGateASelection,
)
from tests.system.memory.acceptance.memory_gate_a_semantic_host_proof import (
    MemoryGateASemanticProofError,
    canonical_memory_gate_a_json_bytes,
    invoke_memory_gate_a_semantic_artifact,
    seal_memory_gate_a_semantic_artifact,
    validate_memory_gate_a_projection_result,
)
from tests.system.memory.acceptance.memory_gate_a_test_environment import (
    _DECLINE_REQUEST_LITERAL,
    _FRESH_PHASE_ONE_SCRIPT,
    _MemoryGateAEnvironment,
    _sha256_label,
)
from tests.system.memory.acceptance_fixtures.memory_gate_a_projection_provider_fixture import (
    MemoryGateAProjectionProviderFixture,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as _REPOSITORY_ROOT


class MemoryGateASemanticProtocolTests(unittest.TestCase):
    def test_decline_creates_no_object_or_canonical_graph(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(
                Path(temporary),
                literal_text=_DECLINE_REQUEST_LITERAL,
            )

            result = environment.phase_one()

            self.assertEqual(result.state, "declined")
            self.assertEqual(result.decline_reason, "fixture_declined")
            self.assertIsNone(result.materialization)
            self.assertEqual(environment.object_paths(), ())
            self.assertEqual(environment.materialization_events(), ())
            self.assertEqual(environment.graph_counts(), (0, 0))

    def test_both_semantic_phases_are_fresh_process_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            first_proposal = invoke_memory_gate_a_semantic_artifact(
                environment.selection.semantic_artifact,
                environment.request.to_payload(),
            )
            second_proposal = invoke_memory_gate_a_semantic_artifact(
                environment.selection.semantic_artifact,
                environment.request.to_payload(),
            )
            self.assertEqual(first_proposal, second_proposal)
            validated = validate_memory_fact_result(
                first_proposal,
                request=environment.request,
                profile=default_memory_gate_a_proposal_profile(),
            )
            self.assertIs(type(validated), ValidatedMemoryFactProposal)

            materialization = environment.phase_one().materialization
            self.assertIsNotNone(materialization)
            first_projection = environment.projection_body(materialization)
            second_projection = environment.projection_body(materialization)

            self.assertEqual(first_projection, second_projection)
            self.assertEqual(
                first_projection["literal_envelope"]["text"],
                environment.request.literal_text,
            )

    def test_closed_phase_one_result_rejects_routing_mutation_and_unknown_fields(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            base = invoke_memory_gate_a_semantic_artifact(
                environment.selection.semantic_artifact,
                environment.request.to_payload(),
            )
            scope_id = environment.request.scope_anchor.target_id
            source_id = environment.request.source_anchors[0].target_id

            def extra_provider(value: dict[str, Any]) -> None:
                value["provider_id"] = "not-admitted"

            def extra_route(value: dict[str, Any]) -> None:
                value["route"] = "not-admitted"

            def mutate_literal(value: dict[str, Any]) -> None:
                value["literal_envelope"]["text"] = "changed"

            def mutate_object_literal(value: dict[str, Any]) -> None:
                value["object_intents"][0]["literal_envelope"]["text"] = "changed"

            def mutate_scope(value: dict[str, Any]) -> None:
                value["relation_intents"][1]["participants"][1]["target"]["anchor"] = {
                    "target_id": source_id,
                    "target_type": "brane",
                }

            def mutate_source(value: dict[str, Any]) -> None:
                value["relation_intents"][2]["participants"][1]["target"]["anchor"] = {
                    "target_id": scope_id,
                    "target_type": "brane",
                }

            def unknown_local(value: dict[str, Any]) -> None:
                value["relation_intents"][0]["participants"][0]["target"]["ref"] = "unknown"

            def durable_id(value: dict[str, Any]) -> None:
                value["brane_intents"][0]["durable_id"] = "host-id"

            def over_bound(value: dict[str, Any]) -> None:
                value["relation_intents"] = value["relation_intents"] * 6

            for name, mutate in (
                ("extra_provider", extra_provider),
                ("extra_route", extra_route),
                ("literal", mutate_literal),
                ("object_literal", mutate_object_literal),
                ("scope", mutate_scope),
                ("source", mutate_source),
                ("unknown_local", unknown_local),
                ("durable_id", durable_id),
                ("over_bound", over_bound),
            ):
                with self.subTest(name=name):
                    candidate = copy.deepcopy(base)
                    mutate(candidate)
                    with self.assertRaises(MemoryGateAGraphProofError):
                        validate_memory_fact_result(
                            candidate,
                            request=environment.request,
                            profile=default_memory_gate_a_proposal_profile(),
                        )

    def test_phase_one_count_identifier_literal_depth_and_byte_bounds(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            base = invoke_memory_gate_a_semantic_artifact(
                environment.selection.semantic_artifact,
                environment.request.to_payload(),
            )

            def over_objects(value: dict[str, Any]) -> None:
                template = value["object_intents"][0]
                value["object_intents"] = [
                    {**copy.deepcopy(template), "local_ref": f"object_{index}"}
                    for index in range(5)
                ]

            def over_branes(value: dict[str, Any]) -> None:
                template = value["brane_intents"][0]
                value["brane_intents"] = [
                    {**copy.deepcopy(template), "local_ref": f"brane_{index}"} for index in range(5)
                ]

            def over_participants(value: dict[str, Any]) -> None:
                participant = value["relation_intents"][0]["participants"][0]
                value["relation_intents"][0]["participants"] = [
                    copy.deepcopy(participant) for _ in range(9)
                ]

            def over_depth(value: dict[str, Any]) -> None:
                nested: Any = "leaf"
                for _ in range(18):
                    nested = [nested]
                value["unexpected"] = nested

            original_exact_dict = memory_gate_a_graph_proof_module._exact_dict

            def require_count_bound_before_shape(
                *,
                candidate: dict[str, Any],
                downstream_keys: frozenset[str],
            ) -> None:
                def guarded_exact_dict(value: Any, keys: frozenset[str]) -> dict[str, Any]:
                    if keys == downstream_keys:
                        raise AssertionError("shape validation reached before count denial")
                    return original_exact_dict(value, keys)

                with (
                    mock.patch(
                        "tests.system.memory.acceptance.memory_gate_a_graph_proof._exact_dict",
                        side_effect=guarded_exact_dict,
                    ),
                    self.assertRaises(MemoryGateAGraphProofError),
                ):
                    validate_memory_fact_result(
                        candidate,
                        request=environment.request,
                        profile=default_memory_gate_a_proposal_profile(),
                    )

            count_cases = (
                (
                    "objects",
                    over_objects,
                    frozenset({"literal_envelope", "local_ref", "object_role"}),
                ),
                (
                    "branes",
                    over_branes,
                    frozenset({"brane_type", "local_ref"}),
                ),
                (
                    "participants",
                    over_participants,
                    frozenset({"role", "target"}),
                ),
                (
                    "relations",
                    lambda value: value.__setitem__(
                        "relation_intents", value["relation_intents"] * 6
                    ),
                    frozenset({"local_ref", "participants", "relation_type"}),
                ),
            )
            for name, mutate, downstream_keys in count_cases:
                with self.subTest(bound=name):
                    candidate = copy.deepcopy(base)
                    mutate(candidate)
                    require_count_bound_before_shape(
                        candidate=candidate,
                        downstream_keys=downstream_keys,
                    )

            with self.assertRaises(ValueError):
                MemoryGateAGraphRequest(
                    operation_correlation="é" * 129,
                    literal_text="bounded literal",
                    scope_anchor=environment.request.scope_anchor,
                    source_anchors=environment.request.source_anchors,
                )

            for oversized_literal in ("x" * 8193, "é" * 4097):
                with (
                    self.subTest(
                        bound="literal_bytes",
                        literal=oversized_literal[:1],
                    ),
                    self.assertRaises(ValueError),
                ):
                    validate_memory_fact_result(
                        base,
                        request=MemoryGateAGraphRequest(
                            operation_correlation="oversized-literal",
                            literal_text=oversized_literal,
                            scope_anchor=environment.request.scope_anchor,
                            source_anchors=environment.request.source_anchors,
                        ),
                        profile=default_memory_gate_a_proposal_profile(),
                    )

            deep_candidate = copy.deepcopy(base)
            over_depth(deep_candidate)
            with (
                mock.patch(
                    "tests.system.memory.acceptance.memory_gate_a_graph_proof._exact_dict",
                    side_effect=AssertionError("shape validation reached before depth denial"),
                ),
                self.assertRaises(MemoryGateAGraphProofError),
            ):
                validate_memory_fact_result(
                    deep_candidate,
                    request=environment.request,
                    profile=default_memory_gate_a_proposal_profile(),
                )

            with self.assertRaises(ValueError):
                MemoryGateAGraphRequest(
                    operation_correlation="too-many-sources",
                    literal_text="bounded literal",
                    scope_anchor=environment.request.scope_anchor,
                    source_anchors=tuple(
                        MemoryGateAAnchor("brane", f"source-{index}") for index in range(9)
                    ),
                )

            oversized_artifact = environment.root / "oversized-semantic.py"
            oversized_artifact.write_text(
                "import sys\n"
                "sys.stdin.buffer.readline()\n"
                "sys.stdout.write('{\\\"value\\\":\\\"' + ('x' * 70000) + "
                "'\\\"}\\n')\n",
                encoding="utf-8",
            )
            sealed_oversized = seal_memory_gate_a_semantic_artifact(oversized_artifact)
            with self.assertRaises(MemoryGateASemanticProofError):
                invoke_memory_gate_a_semantic_artifact(sealed_oversized, {"phase": "create"})

    def test_provider_callable_substitution_stops_before_private_database_use(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            environment.phase_one()
            database_file = environment.selection.provider_database.database_path
            before = database_file.read_bytes()
            called = 0

            def substituted(_request: Any, _context: Any) -> dict[str, Any]:
                nonlocal called
                called += 1
                return {}

            with self.assertRaises(MemoryGateAProofKnownFailure):
                environment.resume(provider_handler=substituted)

            self.assertEqual(called, 0)
            self.assertEqual(database_file.read_bytes(), before)
            self.assertEqual(environment.provider_counts(), (0, 0))
            self.assertEqual(environment.receipt_events(), ())

    def test_nonselected_semantic_handler_selector_fails_admission(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            selected = environment.selection
            artifact = selected.semantic_artifact
            wrong_handler_artifact = type(artifact)(
                path=artifact.path,
                digest=artifact.digest,
                handler_selector="another_memory_handler",
                device=artifact.device,
                inode=artifact.inode,
                size_bytes=artifact.size_bytes,
            )

            with self.assertRaises(ValueError):
                MemoryGateASelection(
                    semantic_plugin_id=selected.semantic_plugin_id,
                    semantic_artifact=wrong_handler_artifact,
                    provider_artifact=selected.provider_artifact,
                    provider_database=selected.provider_database,
                    initiator_id=selected.initiator_id,
                    origin=selected.origin,
                    contract_intersection_digest=selected.contract_intersection_digest,
                    proposal_profile_digest=selected.proposal_profile_digest,
                )

    def test_closed_phase_two_result_rejects_authority_and_fidelity_mutations(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            evidence = environment.phase_one().materialization
            commit_evidence = evidence.to_phase_two_commit_evidence()
            request = {
                "commit_evidence": commit_evidence,
                "operation_correlation": evidence.operation_correlation,
                "phase": "post_commit",
                "projection_profile": {
                    "profile_token": environment.selection.projection_profile_token,
                    "schema_version": 1,
                },
                "protocol_version": 1,
            }
            base = invoke_memory_gate_a_semantic_artifact(
                environment.selection.semantic_artifact,
                request,
            )

            def extra_route(value: dict[str, Any]) -> None:
                value["provider_plugin_id"] = "not-admitted"

            def missing_relation(value: dict[str, Any]) -> None:
                value["canonical_references"]["relation_ids"].pop("item_scope")

            def extra_relation(value: dict[str, Any]) -> None:
                value["canonical_references"]["relation_ids"]["extra"] = "durable-id"

            def changed_item(value: dict[str, Any]) -> None:
                value["projection_body"]["item_id"] = "changed-item"

            def changed_literal(value: dict[str, Any]) -> None:
                value["projection_body"]["literal_envelope"]["text"] = "changed"

            def changed_scope(value: dict[str, Any]) -> None:
                value["projection_body"]["scope_anchor"]["target_id"] = "changed-scope"

            def changed_source(value: dict[str, Any]) -> None:
                value["projection_body"]["source_anchors"][0]["target_id"] = "changed-source"

            def changed_event(value: dict[str, Any]) -> None:
                value["projection_body"]["materialization_event_id"] = "changed-event"

            def changed_outcome(value: dict[str, Any]) -> None:
                value["outcome"] = "another-outcome"

            for name, mutate in (
                ("extra_route", extra_route),
                ("missing_relation", missing_relation),
                ("extra_relation", extra_relation),
                ("changed_item", changed_item),
                ("changed_literal", changed_literal),
                ("changed_scope", changed_scope),
                ("changed_source", changed_source),
                ("changed_event", changed_event),
                ("changed_outcome", changed_outcome),
            ):
                with self.subTest(name=name):
                    candidate = copy.deepcopy(base)
                    mutate(candidate)
                    with self.assertRaises(MemoryGateASemanticProofError):
                        validate_memory_gate_a_projection_result(
                            candidate,
                            commit_evidence=commit_evidence,
                        )


class MemoryGateAMaterializationTests(unittest.TestCase):
    def test_happy_graph_commit_and_strict_readback(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))

            result = environment.phase_one()
            reconciliation = reconcile_memory_graph(
                app_home=environment.app_home,
                operation_correlation=environment.request.operation_correlation,
                selection=environment.selection.graph_selection,
                profile=default_memory_gate_a_proposal_profile(),
            )

            self.assertEqual(result.state, "materialized")
            self.assertEqual(reconciliation.state, "committed")
            self.assertEqual(reconciliation.evidence, result.materialization)
            self.assertEqual(
                set(result.materialization.relation_ids),
                {"item_content", "item_scope", "item_source_0"},
            )
            self.assertEqual(environment.graph_counts(), (1, 3))

    def test_host_commits_plugin_owned_local_references_without_fixed_topology(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            proposal = invoke_memory_gate_a_semantic_artifact(
                environment.selection.semantic_artifact,
                environment.request.to_payload(),
            )
            proposal["object_intents"][0]["local_ref"] = "literal_blob"
            proposal["brane_intents"][0]["local_ref"] = "fact_node"
            replacements = {
                "content": "literal_blob",
                "item": "fact_node",
                "item_content": "edge_payload",
                "item_scope": "edge_scope",
                "item_source_0": "edge_source",
            }
            for relation in proposal["relation_intents"]:
                relation["local_ref"] = replacements[relation["local_ref"]]
                for participant in relation["participants"]:
                    target = participant["target"]
                    if target["kind"] == "local":
                        target["ref"] = replacements[target["ref"]]
            validated = validate_memory_fact_result(
                proposal,
                request=environment.request,
                profile=default_memory_gate_a_proposal_profile(),
            )

            evidence = commit_memory_fact_proposal(
                app_home=environment.app_home,
                request=environment.request,
                selection=environment.selection.graph_selection,
                profile=default_memory_gate_a_proposal_profile(),
                proposal=validated,
                revalidate=lambda _stage: None,
            )
            reconciliation = reconcile_memory_graph(
                app_home=environment.app_home,
                operation_correlation=environment.request.operation_correlation,
                selection=environment.selection.graph_selection,
                profile=default_memory_gate_a_proposal_profile(),
            )

            self.assertEqual(
                set(evidence.relation_ids),
                {"edge_payload", "edge_scope", "edge_source"},
            )
            self.assertEqual(reconciliation.state, "committed")
            self.assertEqual(reconciliation.evidence, evidence)

    def test_object_put_and_graph_body_faults_leave_no_partial_canonical_graph(self) -> None:
        for stage in ("after_object_put", "after_graph_body"):
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as temporary:
                environment = _MemoryGateAEnvironment.create(Path(temporary))

                def fault(actual_stage: str, expected_stage: str = stage) -> None:
                    if actual_stage == expected_stage:
                        raise RuntimeError("injected graph fault")

                with self.assertRaises(RuntimeError):
                    environment.phase_one(graph_fault=fault)

                self.assertEqual(len(environment.object_paths()), 1)
                self.assertEqual(environment.materialization_events(), ())
                self.assertEqual(environment.graph_counts(), (0, 0))

    def test_unknown_graph_commit_reconciles_before_semantic_redispatch(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))

            def fault(stage: str) -> None:
                if stage == "after_graph_commit":
                    raise RuntimeError("lost graph acknowledgement")

            with self.assertRaises(MemoryGateAProofOutcomeUnknown):
                environment.phase_one(graph_fault=fault)
            environment.semantic_path.unlink()

            retried = environment.phase_one()

            self.assertEqual(retried.state, "materialized")
            self.assertIsNotNone(retried.materialization)
            self.assertEqual(len(environment.materialization_events()), 1)
            self.assertEqual(environment.graph_counts(), (1, 3))

    def test_same_operation_with_changed_request_conflicts_with_durable_truth(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            environment.phase_one()
            changed = MemoryGateAGraphRequest(
                operation_correlation=environment.request.operation_correlation,
                literal_text="changed literal",
                scope_anchor=environment.request.scope_anchor,
                source_anchors=environment.request.source_anchors,
            )

            with self.assertRaises(MemoryGateAProofKnownFailure):
                environment.phase_one(request=changed)

            self.assertEqual(len(environment.materialization_events()), 1)
            self.assertEqual(environment.graph_counts(), (1, 3))

    def test_changed_selection_blocks_strict_reconciliation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            environment.phase_one()
            original = environment.selection.graph_selection
            alternatives = (
                MemoryGateAMaterializationSelection(
                    semantic_plugin_id="tests.memory_gate_a.other_semantic",
                    semantic_artifact_digest=original.semantic_artifact_digest,
                    handler_selector=original.handler_selector,
                    proposal_profile_digest=original.proposal_profile_digest,
                    provider_binding_digest=original.provider_binding_digest,
                    initiator_id=original.initiator_id,
                    origin=original.origin,
                    contract_intersection_digest=original.contract_intersection_digest,
                ),
                MemoryGateAMaterializationSelection(
                    semantic_plugin_id=original.semantic_plugin_id,
                    semantic_artifact_digest=_sha256_label("another semantic artifact"),
                    handler_selector=original.handler_selector,
                    proposal_profile_digest=original.proposal_profile_digest,
                    provider_binding_digest=original.provider_binding_digest,
                    initiator_id=original.initiator_id,
                    origin=original.origin,
                    contract_intersection_digest=original.contract_intersection_digest,
                ),
                MemoryGateAMaterializationSelection(
                    semantic_plugin_id=original.semantic_plugin_id,
                    semantic_artifact_digest=original.semantic_artifact_digest,
                    handler_selector=original.handler_selector,
                    proposal_profile_digest=original.proposal_profile_digest,
                    provider_binding_digest=_sha256_label("another provider binding"),
                    initiator_id=original.initiator_id,
                    origin=original.origin,
                    contract_intersection_digest=original.contract_intersection_digest,
                ),
                MemoryGateAMaterializationSelection(
                    semantic_plugin_id=original.semantic_plugin_id,
                    semantic_artifact_digest=original.semantic_artifact_digest,
                    handler_selector=original.handler_selector,
                    proposal_profile_digest=_sha256_label("another proposal profile"),
                    provider_binding_digest=original.provider_binding_digest,
                    initiator_id=original.initiator_id,
                    origin=original.origin,
                    contract_intersection_digest=original.contract_intersection_digest,
                ),
            )

            for selection in alternatives:
                with self.subTest(selection=selection):
                    reconciliation = reconcile_memory_graph(
                        app_home=environment.app_home,
                        operation_correlation=environment.request.operation_correlation,
                        selection=selection,
                        profile=default_memory_gate_a_proposal_profile(),
                    )
                    self.assertEqual(reconciliation.state, "blocked")
                    self.assertIsNone(reconciliation.evidence)

    def test_partial_or_retagged_operation_evidence_blocks_phase_one_redispatch(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            with closing(connect_database(database_path(environment.app_home))) as connection:
                SQLiteEventStore(connection).append(
                    event_type="tests.memory_gate_a.corrupt_materialization",
                    actor_id=None,
                    source="tests.memory_gate_a",
                    payload={
                        "operation_correlation": environment.request.operation_correlation,
                        "proposal_digest": _sha256_label("partial materialization"),
                    },
                )

            with self.assertRaises(MemoryGateAProofOutcomeUnknown):
                environment.phase_one()

            self.assertEqual(environment.object_paths(), ())
            self.assertEqual(environment.graph_counts(), (0, 0))

    def test_duplicate_or_corrupt_canonical_graph_is_blocked(self) -> None:
        corruptions = (
            "duplicate_materialization",
            "missing_object",
            "relation_weight",
            "brane_provenance",
        )
        for corruption in corruptions:
            with self.subTest(corruption=corruption), tempfile.TemporaryDirectory() as temporary:
                environment = _MemoryGateAEnvironment.create(Path(temporary))
                evidence = environment.phase_one().materialization
                core_path = database_path(environment.app_home)
                if corruption == "missing_object":
                    object_path = next(
                        path
                        for path in environment.object_paths()
                        if path.name == evidence.content_object_id
                    )
                    object_path.unlink()
                else:
                    with closing(connect_database(core_path)) as connection:
                        if corruption == "duplicate_materialization":
                            event = environment.materialization_events()[0]
                            SQLiteEventStore(connection).append(
                                event_type=MEMORY_GATE_A_MATERIALIZATION_EVENT_TYPE,
                                actor_id=None,
                                source="tests.memory_gate_a",
                                payload=event.payload,
                            )
                        elif corruption == "relation_weight":
                            relation_id = next(iter(evidence.relation_ids.values()))
                            connection.execute(
                                "UPDATE relations SET weight = 0.5 WHERE id = ?",
                                (relation_id,),
                            )
                        elif corruption == "brane_provenance":
                            scope = SQLiteBraneStore(connection).get_brane(
                                environment.request.scope_anchor.target_id
                            )
                            connection.execute(
                                "UPDATE branes SET source_event_id = ? WHERE id = ?",
                                (scope.source_event_id, evidence.item_id),
                            )

                reconciliation = reconcile_memory_graph(
                    app_home=environment.app_home,
                    operation_correlation=environment.request.operation_correlation,
                    selection=environment.selection.graph_selection,
                    profile=default_memory_gate_a_proposal_profile(),
                )

                self.assertEqual(reconciliation.state, "blocked")
                self.assertIsNone(reconciliation.evidence)

    def test_missing_or_corrupt_object_anchor_blocks_reconciliation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            anchor = LocalObjectStore(root=environment.app_home / "objects").put(
                b"independent source anchor"
            )
            request = MemoryGateAGraphRequest(
                operation_correlation=environment.request.operation_correlation,
                literal_text=environment.request.literal_text,
                scope_anchor=environment.request.scope_anchor,
                source_anchors=(MemoryGateAAnchor("object", str(anchor.object_id)),),
            )
            environment.phase_one(request=request)
            anchor_path = next(
                path for path in environment.object_paths() if path.name == str(anchor.object_id)
            )
            anchor_path.write_bytes(b"corrupt source anchor")

            reconciliation = reconcile_memory_graph(
                app_home=environment.app_home,
                operation_correlation=request.operation_correlation,
                selection=environment.selection.graph_selection,
                profile=default_memory_gate_a_proposal_profile(),
            )

            self.assertEqual(reconciliation.state, "blocked")
            self.assertIsNone(reconciliation.evidence)

    def test_every_gate_and_suppression_deny_before_object_write(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            denied_flags = (
                "permission_allowed",
                "policy_allowed",
                "locality_allowed",
                "trust_allowed",
                "lifecycle_active",
                "suppressed",
            )

            for flag in denied_flags:
                with self.subTest(flag=flag):
                    environment.gate_flags[flag] = flag == "suppressed"
                    with self.assertRaises(MemoryGateAProofKnownFailure):
                        environment.phase_one()
                    environment.gate_flags[flag] = flag != "suppressed"

            self.assertEqual(environment.object_paths(), ())
            self.assertEqual(environment.materialization_events(), ())
            self.assertEqual(environment.graph_counts(), (0, 0))

    def test_gate_revocation_after_semantic_return_and_during_commit_stops(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))

            def revoke_after_semantic(artifact: Any, request: dict[str, Any]) -> Any:
                result = invoke_memory_gate_a_semantic_artifact(artifact, request)
                environment.gate_flags["suppressed"] = True
                return result

            with (
                mock.patch(
                    "tests.system.memory.acceptance.memory_gate_a_proof.invoke_memory_gate_a_semantic_artifact",
                    side_effect=revoke_after_semantic,
                ),
                self.assertRaises(MemoryGateAProofKnownFailure),
            ):
                environment.phase_one()

            self.assertEqual(environment.object_paths(), ())
            self.assertEqual(environment.graph_counts(), (0, 0))
            self.assertEqual(environment.materialization_events(), ())

        for revocation_stage in ("after_object_put", "after_graph_body"):
            with self.subTest(stage=revocation_stage), tempfile.TemporaryDirectory() as temporary:
                environment = _MemoryGateAEnvironment.create(Path(temporary))

                def revoke(
                    stage: str,
                    expected_stage: str = revocation_stage,
                    target: _MemoryGateAEnvironment = environment,
                ) -> None:
                    if stage == expected_stage:
                        target.gate_flags["suppressed"] = True

                with self.assertRaises(MemoryGateAProofKnownFailure):
                    environment.phase_one(graph_fault=revoke)

                self.assertEqual(len(environment.object_paths()), 1)
                self.assertEqual(environment.graph_counts(), (0, 0))
                self.assertEqual(environment.materialization_events(), ())

    def test_suppression_after_materialization_blocks_continuation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            environment.phase_one()
            environment.gate_flags["suppressed"] = True

            with (
                mock.patch(
                    "tests.system.memory.acceptance.memory_gate_a_proof.invoke_memory_gate_a_semantic_artifact",
                    side_effect=AssertionError("Phase 2 ran despite suppression"),
                ),
                self.assertRaises(MemoryGateAProofKnownFailure),
            ):
                environment.resume()

            self.assertEqual(environment.provider_counts(), (0, 0))
            self.assertEqual(environment.receipt_events(), ())


class MemoryGateARestartContinuationTests(unittest.TestCase):
    def test_fresh_core_process_phase_one_parent_resumes_from_durable_state(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(
                Path(temporary),
                literal_text="fresh-process durable memory",
            )
            operation_correlation = environment.request.operation_correlation
            config = environment.child_phase_one_config()

            completed = subprocess.run(
                (sys.executable, "-B", "-c", _FRESH_PHASE_ONE_SCRIPT),
                cwd=_REPOSITORY_ROOT,
                env={
                    "PATH": os.environ.get("PATH", ""),
                    "PYTHONDONTWRITEBYTECODE": "1",
                },
                input=canonical_memory_gate_a_json_bytes(config) + b"\n",
                capture_output=True,
                timeout=30,
                check=False,
            )
            del config

            self.assertEqual(completed.returncode, 0, completed.stderr.decode("utf-8"))
            self.assertEqual(completed.stderr, b"")
            self.assertEqual(completed.stdout, b'{"state":"materialized"}\n')
            self.assertEqual(environment.provider_counts(), (0, 0))
            self.assertEqual(environment.receipt_events(), ())

            resumed = environment.resume(
                operation_correlation=operation_correlation,
                provider_handler=MemoryGateAProjectionProviderFixture(),
            )

            self.assertEqual(resumed.state, "completed")
            self.assertTrue(resumed.provider_invoked)
            self.assertEqual(resumed.materialization.literal_text, "fresh-process durable memory")
            self.assertEqual(environment.provider_counts(), (1, 1))
            self.assertEqual(len(environment.receipt_events()), 1)
