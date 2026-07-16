from __future__ import annotations

import ast
import copy
import hashlib
import importlib.util
import io
import logging
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import tomllib
import traceback
import unittest
from collections.abc import Callable
from contextlib import closing, redirect_stderr, redirect_stdout, suppress
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any
from unittest import mock

import tests.memory_gate_a_graph_proof as memory_gate_a_graph_proof_module
from branespace.app.services.plugins.commands import (
    activate_plugin,
    disable_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.services.branes.service import BraneRegistryService
from tests.memory_gate_a_database_proof import (
    MEMORY_GATE_A_DATABASE_UNAVAILABLE_REASON,
    MEMORY_GATE_A_FAULT_AFTER_BEGIN,
    MEMORY_GATE_A_FAULT_AFTER_COMMIT,
    MEMORY_GATE_A_FAULT_AFTER_OPEN,
    MEMORY_GATE_A_FAULT_AFTER_READ_END,
    MEMORY_GATE_A_FAULT_AFTER_ROLLBACK,
    MEMORY_GATE_A_FAULT_AFTER_WORK,
    MEMORY_GATE_A_FAULT_BEFORE_COMMIT,
    MEMORY_GATE_A_FAULT_BEFORE_READ_END,
    MEMORY_GATE_A_FAULT_BEFORE_ROLLBACK,
    MEMORY_GATE_A_READ_MODE,
    MEMORY_GATE_A_WRITE_MODE,
    MemoryGateADatabaseUnavailable,
    MemoryGateAMigrationEvidence,
    MemoryGateAProviderHandlerReference,
    invoke_memory_gate_a_provider,
    seal_existing_memory_gate_a_database,
)
from tests.memory_gate_a_graph_proof import (
    MEMORY_GATE_A_MATERIALIZATION_EVENT_TYPE,
    MemoryGateAAnchor,
    MemoryGateAGraphProofError,
    MemoryGateAGraphRequest,
    MemoryGateAMaterializationSelection,
    ValidatedMemoryFactProposal,
    commit_memory_fact_proposal,
    default_memory_gate_a_proposal_profile,
    memory_gate_a_proposal_profile_digest,
    reconcile_memory_graph,
    validate_memory_fact_result,
)
from tests.memory_gate_a_lifecycle_proof import (
    PROOF_MIGRATION_RELATIVE_PATH,
    create_migration_only_provider_source,
    initialize_and_activate_migration_only_provider,
)
from tests.memory_gate_a_projection_provider_fixture import (
    FIXTURE_GENERATION,
    FIXTURE_STORE_ID,
    MIGRATION_SQL,
    MemoryGateAProjectionProviderFixture,
)
from tests.memory_gate_a_proof import (
    MEMORY_GATE_A_RECEIPT_EVENT_TYPE,
    MEMORY_GATE_A_SEMANTIC_PLUGIN_ID,
    MEMORY_GATE_A_TRUSTED_INITIATOR_ID,
    MEMORY_GATE_A_TRUSTED_ORIGIN,
    MemoryGateAProofKnownFailure,
    MemoryGateAProofOutcomeUnknown,
    MemoryGateASelection,
    gate_snapshot_for_selection,
    memory_gate_a_contract_intersection_digest,
    memory_gate_a_delivery_key,
    memory_gate_a_projection_operation_binding_digest,
    memory_gate_a_projection_provider_contract_digest,
    resume_memory_gate_a_after_restart,
    run_memory_gate_a_phase_one,
    seal_memory_gate_a_provider_artifact,
)
from tests.memory_gate_a_semantic_host_proof import (
    MemoryGateASemanticProofError,
    canonical_memory_gate_a_json_bytes,
    invoke_memory_gate_a_semantic_artifact,
    memory_gate_a_json_digest,
    seal_memory_gate_a_semantic_artifact,
    validate_memory_gate_a_projection_result,
)

_REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
_SEMANTIC_FIXTURE_SOURCE = Path(__file__).with_name("memory_gate_a_semantic_fixture.py").resolve()
_PROVIDER_FIXTURE_SOURCE = (
    Path(__file__).with_name("memory_gate_a_projection_provider_fixture.py").resolve()
)
_DECLINE_REQUEST_LITERAL = "[fixture:decline]"

_INVENTORY_SQL = """
SELECT store_id, generation, state
FROM memory_gate_a_inventory
WHERE store_id = ? AND generation = ?
""".strip()

_DELIVERY_SQL = """
SELECT
    delivery.payload_digest,
    delivery.store_id,
    delivery.generation,
    projection.item_id,
    projection.content_object_id,
    projection.payload_json
FROM memory_gate_a_delivery AS delivery
JOIN memory_gate_a_projection AS projection
  ON projection.delivery_key = delivery.delivery_key
WHERE delivery.delivery_key = ?
""".strip()

_FRESH_PHASE_ONE_SCRIPT = r"""
import json
import sys
from pathlib import Path

from tests.memory_gate_a_database_proof import (
    MemoryGateAMigrationEvidence,
    MemoryGateAProviderHandlerReference,
    seal_existing_memory_gate_a_database,
)
from tests.memory_gate_a_graph_proof import (
    MemoryGateAGraphRequest,
    default_memory_gate_a_proposal_profile,
    memory_gate_a_proposal_profile_digest,
)
from tests.memory_gate_a_projection_provider_fixture import (
    MemoryGateAProjectionProviderFixture,
)
from tests.memory_gate_a_proof import (
    MemoryGateASelection,
    gate_snapshot_for_selection,
    run_memory_gate_a_phase_one,
    seal_memory_gate_a_provider_artifact,
)
from tests.memory_gate_a_semantic_host_proof import (
    seal_memory_gate_a_semantic_artifact,
)

config = json.loads(sys.stdin.buffer.read().decode("utf-8"))
if type(config) is not dict or config.get("schema_version") != 1:
    raise RuntimeError("fresh phase-one configuration is invalid")

semantic_config = config["semantic_artifact"]
semantic = seal_memory_gate_a_semantic_artifact(
    Path(semantic_config["path"]),
    handler_selector=semantic_config["handler_selector"],
)
if {
    "digest": semantic.digest,
    "device": semantic.device,
    "inode": semantic.inode,
    "size_bytes": semantic.size_bytes,
} != {
    key: semantic_config[key]
    for key in ("digest", "device", "inode", "size_bytes")
}:
    raise RuntimeError("fresh semantic seal mismatched")

provider_config = config["provider"]
provider_reference = MemoryGateAProviderHandlerReference(
    provider_plugin_id=provider_config["provider_plugin_id"],
    provider_id=provider_config["provider_id"],
    artifact_digest=provider_config["artifact_digest"],
    handler_selector=provider_config["handler_selector"],
    contract_digest=provider_config["contract_digest"],
    operation_binding_digest=provider_config["operation_binding_digest"],
)
migration = MemoryGateAMigrationEvidence(**config["migration"])
binding = seal_existing_memory_gate_a_database(
    app_home=Path(config["app_home"]),
    provider=provider_reference,
    plugin_version=config["plugin_version"],
    manifest_path=Path(config["provider_manifest_path"]),
    manifest_digest=config["provider_manifest_digest"],
    store_id=config["store_id"],
    generation=config["generation"],
    expected_migrations=(migration,),
)
database_config = config["provider_database"]
if (
    binding.seal_digest != database_config["seal_digest"]
    or str(binding.database_path) != database_config["path"]
    or str(binding.manifest_path) != config["provider_manifest_path"]
    or binding.database_identity.device != database_config["device"]
    or binding.database_identity.inode != database_config["inode"]
):
    raise RuntimeError("fresh database seal mismatched")

provider_handler = MemoryGateAProjectionProviderFixture()
provider_artifact = seal_memory_gate_a_provider_artifact(
    path=Path(config["provider_artifact"]["path"]),
    handler=provider_handler,
    reference=provider_reference,
)
if {
    "digest": provider_artifact.digest,
    "device": provider_artifact.device,
    "inode": provider_artifact.inode,
    "module_name": provider_artifact.module_name,
    "size_bytes": provider_artifact.size_bytes,
} != {
    key: config["provider_artifact"][key]
    for key in ("digest", "device", "inode", "module_name", "size_bytes")
}:
    raise RuntimeError("fresh provider artifact seal mismatched")

selection = MemoryGateASelection(
    semantic_plugin_id=config["semantic_plugin_id"],
    semantic_artifact=semantic,
    provider_artifact=provider_artifact,
    provider_database=binding,
    initiator_id=config["initiator_id"],
    origin=config["origin"],
    contract_intersection_digest=config["contract_intersection_digest"],
    proposal_profile_digest=config["proposal_profile_digest"],
    projection_profile_token=config["projection_profile_token"],
)
if (
    selection.provider_binding_digest != config["provider_binding_digest"]
    or memory_gate_a_proposal_profile_digest(default_memory_gate_a_proposal_profile())
    != selection.proposal_profile_digest
):
    raise RuntimeError("fresh selection seal mismatched")

request = MemoryGateAGraphRequest.from_payload(config["request"])
result = run_memory_gate_a_phase_one(
    app_home=Path(config["app_home"]),
    request=request,
    selection=selection,
    read_gates=lambda: gate_snapshot_for_selection(selection),
)
if result.state != "materialized" or result.materialization is None:
    raise RuntimeError("fresh phase-one process did not materialize")
sys.stdout.write('{"state":"materialized"}\n')
"""


def _sha256_label(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def _provider_migration_sql() -> str:
    statements = (
        *MIGRATION_SQL,
        """
        INSERT INTO memory_gate_a_inventory (store_id, generation, state)
        VALUES ('primary', 'generation-1', 'ready')
        """.strip(),
    )
    return ";\n".join(statements) + ";\n"


def _create_brane(app_home: Path, *, brane_type: str) -> str:
    with closing(connect_database(database_path(app_home))) as connection:
        service = BraneRegistryService(
            branes=SQLiteBraneStore(connection),
            relations=SQLiteRelationStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        )
        return service.create_brane(brane_type=brane_type, actor_id="test-host").id


def _read_sqlite_scalar(path: Path, statement: str, parameters: tuple[Any, ...] = ()) -> Any:
    with closing(
        sqlite3.connect(
            f"{path.as_uri()}?mode=ro",
            uri=True,
            isolation_level=None,
            cached_statements=0,
        )
    ) as connection:
        row = connection.execute(statement, parameters).fetchone()
    if row is None or len(row) != 1:
        raise AssertionError("expected one SQLite scalar row")
    return row[0]


@dataclass(slots=True)
class _MemoryGateAEnvironment:
    root: Path
    app_home: Path
    semantic_path: Path
    selection: MemoryGateASelection
    provider: MemoryGateAProjectionProviderFixture
    request: MemoryGateAGraphRequest
    gate_flags: dict[str, bool]

    @classmethod
    def create(
        cls,
        root: Path,
        *,
        literal_text: str = "gate-a literal",
        operation_correlation: str = "memory-operation-1",
        plugin_id: str = "tests.memory_gate_a.provider",
        semantic_fixture_source: Path = _SEMANTIC_FIXTURE_SOURCE,
    ) -> _MemoryGateAEnvironment:
        normalized_root = root.resolve(strict=True)
        normalized_semantic_source = semantic_fixture_source.resolve(strict=True)
        if not normalized_semantic_source.is_file():
            raise ValueError("semantic_fixture_source must be an existing file.")
        semantic_path = normalized_root / "external_memory_semantic_fixture.py"
        shutil.copyfile(normalized_semantic_source, semantic_path)
        semantic_path = semantic_path.resolve(strict=True)

        source = create_migration_only_provider_source(
            temporary_root=normalized_root,
            plugin_id=plugin_id,
            name="Memory Gate-A Projection Provider",
            version="0.0.1",
            migration_sql=_provider_migration_sql(),
        )
        activation = initialize_and_activate_migration_only_provider(
            home=normalized_root / ".branespace",
            source=source,
        )
        app_home = activation.plugin_database_path.parents[3]

        provider = MemoryGateAProjectionProviderFixture()
        provider_source = seal_memory_gate_a_semantic_artifact(
            _PROVIDER_FIXTURE_SOURCE,
            handler_selector=type(provider).__qualname__,
        )
        provider_reference = MemoryGateAProviderHandlerReference(
            provider_plugin_id=plugin_id,
            provider_id="tests.memory_gate_a.projection",
            artifact_digest=provider_source.digest,
            handler_selector=type(provider).__qualname__,
            contract_digest=memory_gate_a_projection_provider_contract_digest(),
            operation_binding_digest=memory_gate_a_projection_operation_binding_digest(),
        )
        migration = MemoryGateAMigrationEvidence(
            migration_path=PROOF_MIGRATION_RELATIVE_PATH,
            name=Path(PROOF_MIGRATION_RELATIVE_PATH).stem,
            checksum=activation.migration_sql_digest.removeprefix("sha256:"),
        )
        database_binding = seal_existing_memory_gate_a_database(
            app_home=app_home,
            provider=provider_reference,
            plugin_version=activation.version,
            manifest_path=activation.manifest_path,
            manifest_digest=activation.manifest_digest,
            store_id=FIXTURE_STORE_ID,
            generation=FIXTURE_GENERATION,
            expected_migrations=(migration,),
        )
        provider_artifact = seal_memory_gate_a_provider_artifact(
            path=_PROVIDER_FIXTURE_SOURCE,
            handler=provider,
            reference=provider_reference,
        )
        selection = MemoryGateASelection(
            semantic_plugin_id=MEMORY_GATE_A_SEMANTIC_PLUGIN_ID,
            semantic_artifact=seal_memory_gate_a_semantic_artifact(semantic_path),
            provider_artifact=provider_artifact,
            provider_database=database_binding,
            initiator_id=MEMORY_GATE_A_TRUSTED_INITIATOR_ID,
            origin=MEMORY_GATE_A_TRUSTED_ORIGIN,
            contract_intersection_digest=memory_gate_a_contract_intersection_digest(
                provider_reference
            ),
            proposal_profile_digest=memory_gate_a_proposal_profile_digest(
                default_memory_gate_a_proposal_profile()
            ),
        )

        scope_id = _create_brane(app_home, brane_type="tests.memory_gate_a.scope")
        source_id = _create_brane(app_home, brane_type="tests.memory_gate_a.source")
        request = MemoryGateAGraphRequest(
            operation_correlation=operation_correlation,
            literal_text=literal_text,
            scope_anchor=MemoryGateAAnchor("brane", scope_id),
            source_anchors=(MemoryGateAAnchor("brane", source_id),),
        )
        return cls(
            root=normalized_root,
            app_home=app_home,
            semantic_path=semantic_path,
            selection=selection,
            provider=provider,
            request=request,
            gate_flags={
                "permission_allowed": True,
                "policy_allowed": True,
                "locality_allowed": True,
                "trust_allowed": True,
                "lifecycle_active": True,
                "suppressed": False,
            },
        )

    def read_gates(self) -> Any:
        return gate_snapshot_for_selection(self.selection, **self.gate_flags)

    def phase_one(
        self,
        *,
        request: MemoryGateAGraphRequest | None = None,
        graph_fault: Callable[[str], None] | None = None,
    ) -> Any:
        return run_memory_gate_a_phase_one(
            app_home=self.app_home,
            request=self.request if request is None else request,
            selection=self.selection,
            read_gates=self.read_gates,
            graph_fault=graph_fault,
        )

    def resume(
        self,
        *,
        operation_correlation: str | None = None,
        provider_handler: Callable[[Any, Any], Any] | None = None,
        database_fault: Callable[[str], None] | None = None,
        acknowledgement_fault: Callable[[str], None] | None = None,
        receipt_fault: Callable[[str], None] | None = None,
    ) -> Any:
        return resume_memory_gate_a_after_restart(
            app_home=self.app_home,
            operation_correlation=(
                self.request.operation_correlation
                if operation_correlation is None
                else operation_correlation
            ),
            selection=self.selection,
            provider_handler=self.provider if provider_handler is None else provider_handler,
            read_gates=self.read_gates,
            database_fault=database_fault,
            acknowledgement_fault=acknowledgement_fault,
            receipt_fault=receipt_fault,
        )

    def materialization_events(self) -> tuple[Any, ...]:
        with closing(connect_readonly_database(database_path(self.app_home))) as connection:
            return SQLiteEventStore(connection).list_events_by_type(
                event_types=(MEMORY_GATE_A_MATERIALIZATION_EVENT_TYPE,)
            )

    def receipt_events(self) -> tuple[Any, ...]:
        with closing(connect_readonly_database(database_path(self.app_home))) as connection:
            return SQLiteEventStore(connection).list_events_by_type(
                event_types=(MEMORY_GATE_A_RECEIPT_EVENT_TYPE,)
            )

    def object_paths(self) -> tuple[Path, ...]:
        object_root = self.app_home / "objects"
        if not object_root.exists():
            return ()
        return tuple(sorted(path for path in object_root.rglob("*") if path.is_file()))

    def graph_counts(self) -> tuple[int, int]:
        with closing(connect_readonly_database(database_path(self.app_home))) as connection:
            branes = connection.execute(
                "SELECT COUNT(*) FROM branes WHERE brane_type = ?",
                ("tests.memory_gate_a.item",),
            ).fetchone()[0]
            relations = connection.execute(
                "SELECT COUNT(*) FROM relations WHERE relation_type LIKE ?",
                ("tests.memory_gate_a.item_%",),
            ).fetchone()[0]
        return int(branes), int(relations)

    def provider_counts(self) -> tuple[int, int]:
        database_file = self.selection.provider_database.database_path
        return (
            int(
                _read_sqlite_scalar(
                    database_file,
                    "SELECT COUNT(*) FROM memory_gate_a_projection",
                )
            ),
            int(
                _read_sqlite_scalar(
                    database_file,
                    "SELECT COUNT(*) FROM memory_gate_a_delivery",
                )
            ),
        )

    def projection_body(self, evidence: Any) -> dict[str, Any]:
        commit_evidence = evidence.to_phase_two_commit_evidence()
        result = invoke_memory_gate_a_semantic_artifact(
            self.selection.semantic_artifact,
            {
                "commit_evidence": commit_evidence,
                "operation_correlation": evidence.operation_correlation,
                "phase": "post_commit",
                "projection_profile": {
                    "profile_token": self.selection.projection_profile_token,
                    "schema_version": 1,
                },
                "protocol_version": 1,
            },
        )
        return validate_memory_gate_a_projection_result(
            result,
            commit_evidence=commit_evidence,
        )

    def child_phase_one_config(self) -> dict[str, Any]:
        provider = self.selection.provider_database.provider
        migration = self.selection.provider_database.migrations[0]
        return {
            "schema_version": 1,
            "app_home": str(self.app_home),
            "migration": {
                "checksum": migration.checksum,
                "migration_path": migration.migration_path,
                "name": migration.name,
            },
            "plugin_version": self.selection.provider_database.plugin_version,
            "provider": {
                "artifact_digest": provider.artifact_digest,
                "contract_digest": provider.contract_digest,
                "handler_selector": provider.handler_selector,
                "operation_binding_digest": provider.operation_binding_digest,
                "provider_id": provider.provider_id,
                "provider_plugin_id": provider.provider_plugin_id,
            },
            "provider_manifest_digest": self.selection.provider_database.manifest_digest,
            "provider_manifest_path": str(self.selection.provider_database.manifest_path),
            "provider_artifact": {
                "path": str(self.selection.provider_artifact.path),
                "digest": self.selection.provider_artifact.digest,
                "device": self.selection.provider_artifact.device,
                "inode": self.selection.provider_artifact.inode,
                "module_name": self.selection.provider_artifact.module_name,
                "size_bytes": self.selection.provider_artifact.size_bytes,
            },
            "provider_database": {
                "path": str(self.selection.provider_database.database_path),
                "device": self.selection.provider_database.database_identity.device,
                "inode": self.selection.provider_database.database_identity.inode,
                "seal_digest": self.selection.provider_database.seal_digest,
            },
            "provider_binding_digest": self.selection.provider_binding_digest,
            "request": self.request.to_payload(),
            "semantic_artifact": {
                "path": str(self.selection.semantic_artifact.path),
                "digest": self.selection.semantic_artifact.digest,
                "handler_selector": self.selection.semantic_artifact.handler_selector,
                "device": self.selection.semantic_artifact.device,
                "inode": self.selection.semantic_artifact.inode,
                "size_bytes": self.selection.semantic_artifact.size_bytes,
            },
            "semantic_plugin_id": self.selection.semantic_plugin_id,
            "initiator_id": self.selection.initiator_id,
            "origin": self.selection.origin,
            "contract_intersection_digest": self.selection.contract_intersection_digest,
            "proposal_profile_digest": self.selection.proposal_profile_digest,
            "projection_profile_token": self.selection.projection_profile_token,
            "store_id": self.selection.provider_database.store_id,
            "generation": self.selection.provider_database.generation,
        }


def _projection_request(
    environment: _MemoryGateAEnvironment,
    *,
    evidence: Any,
    delivery_key: str,
    projection_body: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], str]:
    body = environment.projection_body(evidence) if projection_body is None else projection_body
    payload_digest = memory_gate_a_json_digest(body)
    return (
        {
            "delivery_key": delivery_key,
            "generation": environment.selection.provider_database.generation,
            "operation": "projection",
            "payload_digest": payload_digest,
            "projection_body": body,
            "protocol_version": 1,
            "store_id": environment.selection.provider_database.store_id,
        },
        payload_digest,
    )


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
                        "tests.memory_gate_a_graph_proof._exact_dict",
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
                    "tests.memory_gate_a_graph_proof._exact_dict",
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
                    "tests.memory_gate_a_proof.invoke_memory_gate_a_semantic_artifact",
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
                    "tests.memory_gate_a_proof.invoke_memory_gate_a_semantic_artifact",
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


class MemoryGateADeliveryReplayTests(unittest.TestCase):
    def test_happy_resume_writes_one_effect_and_second_resume_skips_provider(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            environment.phase_one()

            first = environment.resume()
            second = environment.resume(provider_handler=MemoryGateAProjectionProviderFixture())

            self.assertTrue(first.provider_invoked)
            self.assertEqual(first.receipt.acknowledgement_state, "committed")
            self.assertFalse(second.provider_invoked)
            self.assertEqual(second.receipt, first.receipt)
            self.assertEqual(environment.provider_counts(), (1, 1))
            self.assertEqual(len(environment.receipt_events()), 1)

    def test_provider_commit_then_acknowledgement_loss_replays_exact_key(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            environment.phase_one()

            def lose_acknowledgement(stage: str) -> None:
                if stage == "after_provider_return":
                    raise RuntimeError("lost provider acknowledgement")

            with self.assertRaises(MemoryGateAProofOutcomeUnknown):
                environment.resume(acknowledgement_fault=lose_acknowledgement)
            self.assertEqual(environment.provider_counts(), (1, 1))
            self.assertEqual(environment.receipt_events(), ())

            retried = environment.resume()

            self.assertTrue(retried.provider_invoked)
            self.assertEqual(retried.receipt.acknowledgement_state, "already_committed")
            self.assertEqual(environment.provider_counts(), (1, 1))
            self.assertEqual(len(environment.receipt_events()), 1)

    def test_gate_revocation_after_phase_two_between_provider_calls_and_before_receipt(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            environment.phase_one()

            def revoke_after_phase_two(artifact: Any, request: dict[str, Any]) -> Any:
                result = invoke_memory_gate_a_semantic_artifact(artifact, request)
                if request.get("phase") == "post_commit":
                    environment.gate_flags["suppressed"] = True
                return result

            with (
                mock.patch(
                    "tests.memory_gate_a_proof.invoke_memory_gate_a_semantic_artifact",
                    side_effect=revoke_after_phase_two,
                ),
                self.assertRaises(MemoryGateAProofKnownFailure),
            ):
                environment.resume()

            self.assertEqual(environment.provider_counts(), (0, 0))
            self.assertEqual(environment.receipt_events(), ())

        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            environment.phase_one()
            modes: list[str] = []

            def revoke_after_readiness(**kwargs: Any) -> Any:
                result = invoke_memory_gate_a_provider(**kwargs)
                modes.append(kwargs["mode"])
                if kwargs["mode"] == MEMORY_GATE_A_READ_MODE:
                    environment.gate_flags["suppressed"] = True
                return result

            with (
                mock.patch(
                    "tests.memory_gate_a_proof.invoke_memory_gate_a_provider",
                    side_effect=revoke_after_readiness,
                ),
                self.assertRaises(MemoryGateAProofKnownFailure),
            ):
                environment.resume()

            self.assertEqual(modes, [MEMORY_GATE_A_READ_MODE])
            self.assertEqual(environment.provider_counts(), (0, 0))
            self.assertEqual(environment.receipt_events(), ())

        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            environment.phase_one()

            def revoke_before_receipt(stage: str) -> None:
                if stage == "after_provider_return":
                    environment.gate_flags["suppressed"] = True

            with self.assertRaises(MemoryGateAProofKnownFailure):
                environment.resume(acknowledgement_fault=revoke_before_receipt)

            self.assertEqual(environment.provider_counts(), (1, 1))
            self.assertEqual(environment.receipt_events(), ())

    def test_suppression_after_receipt_blocks_qualification_without_replay(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            environment.phase_one()
            environment.resume()
            environment.gate_flags["suppressed"] = True

            with (
                mock.patch(
                    "tests.memory_gate_a_proof.invoke_memory_gate_a_semantic_artifact",
                    side_effect=AssertionError("Phase 2 ran despite suppression"),
                ),
                self.assertRaises(MemoryGateAProofKnownFailure),
            ):
                environment.resume()

            self.assertEqual(environment.provider_counts(), (1, 1))
            self.assertEqual(len(environment.receipt_events()), 1)

    def test_database_after_commit_fault_is_unknown_then_exactly_replayed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            environment.phase_one()

            def lose_database_commit(stage: str) -> None:
                if stage == MEMORY_GATE_A_FAULT_AFTER_COMMIT:
                    raise RuntimeError("lost database commit result")

            with self.assertRaises(MemoryGateAProofOutcomeUnknown):
                environment.resume(database_fault=lose_database_commit)
            self.assertEqual(environment.provider_counts(), (1, 1))
            self.assertEqual(environment.receipt_events(), ())

            retried = environment.resume()

            self.assertEqual(retried.receipt.acknowledgement_state, "already_committed")
            self.assertEqual(environment.provider_counts(), (1, 1))

    def test_receipt_append_fault_rolls_back_then_provider_replays(self) -> None:
        for fault_stage in ("before_receipt_append", "after_receipt_append"):
            with self.subTest(stage=fault_stage), tempfile.TemporaryDirectory() as temporary:
                environment = _MemoryGateAEnvironment.create(Path(temporary))
                environment.phase_one()

                def fail_receipt(stage: str, expected_stage: str = fault_stage) -> None:
                    if stage == expected_stage:
                        raise RuntimeError("injected receipt append fault")

                with self.assertRaises(RuntimeError):
                    environment.resume(receipt_fault=fail_receipt)
                self.assertEqual(environment.provider_counts(), (1, 1))
                self.assertEqual(environment.receipt_events(), ())

                retried = environment.resume()

                self.assertTrue(retried.provider_invoked)
                self.assertEqual(retried.receipt.acknowledgement_state, "already_committed")
                self.assertEqual(environment.provider_counts(), (1, 1))
                self.assertEqual(len(environment.receipt_events()), 1)

    def test_receipt_commit_and_readback_faults_reconcile_without_provider_replay(self) -> None:
        for fault_stage in ("after_receipt_commit", "after_receipt_readback"):
            with self.subTest(stage=fault_stage), tempfile.TemporaryDirectory() as temporary:
                environment = _MemoryGateAEnvironment.create(Path(temporary))
                environment.phase_one()

                def fail_receipt(stage: str, expected_stage: str = fault_stage) -> None:
                    if stage == expected_stage:
                        raise RuntimeError("injected receipt uncertainty")

                with self.assertRaises(MemoryGateAProofOutcomeUnknown):
                    environment.resume(receipt_fault=fail_receipt)
                self.assertEqual(environment.provider_counts(), (1, 1))
                self.assertEqual(len(environment.receipt_events()), 1)

                retried = environment.resume()

                self.assertFalse(retried.provider_invoked)
                self.assertEqual(environment.provider_counts(), (1, 1))
                self.assertEqual(len(environment.receipt_events()), 1)

    def test_same_key_changed_payload_is_conflict_without_second_effect(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            evidence = environment.phase_one().materialization
            delivery_key = memory_gate_a_delivery_key(
                evidence=evidence,
                selection=environment.selection,
            )
            request, payload_digest = _projection_request(
                environment,
                evidence=evidence,
                delivery_key=delivery_key,
            )
            first = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_WRITE_MODE,
                handler=environment.provider,
                request=request,
                delivery_key=delivery_key,
                payload_digest=payload_digest,
            )
            self.assertEqual(first.invocation_state, "completed")

            changed_body = copy.deepcopy(request["projection_body"])
            changed_body["literal_envelope"]["text"] = "changed replay payload"
            changed_request, changed_digest = _projection_request(
                environment,
                evidence=evidence,
                delivery_key=delivery_key,
                projection_body=changed_body,
            )
            second = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_WRITE_MODE,
                handler=environment.provider,
                request=changed_request,
                delivery_key=delivery_key,
                payload_digest=changed_digest,
            )

            self.assertNotEqual(changed_digest, payload_digest)
            self.assertEqual(second.invocation_state, "failed")
            self.assertEqual(environment.provider_counts(), (1, 1))

    def test_missing_inventory_fails_readiness_before_projection(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            environment.phase_one()
            with closing(
                sqlite3.connect(environment.selection.provider_database.database_path)
            ) as connection:
                connection.execute("DELETE FROM memory_gate_a_inventory")
                connection.commit()

            provider_dispatches: list[tuple[str, dict[str, Any]]] = []

            def record_provider_dispatch(**kwargs: Any) -> Any:
                provider_dispatches.append((kwargs["mode"], copy.deepcopy(kwargs["request"])))
                return invoke_memory_gate_a_provider(**kwargs)

            with (
                mock.patch(
                    "tests.memory_gate_a_proof.invoke_memory_gate_a_provider",
                    side_effect=record_provider_dispatch,
                ),
                self.assertRaises(MemoryGateAProofKnownFailure),
            ):
                environment.resume()

            self.assertEqual(environment.provider_counts(), (0, 0))
            self.assertEqual(environment.receipt_events(), ())
            self.assertEqual(
                provider_dispatches,
                [
                    (
                        MEMORY_GATE_A_READ_MODE,
                        {
                            "generation": FIXTURE_GENERATION,
                            "operation": "readiness",
                            "protocol_version": 1,
                            "store_id": FIXTURE_STORE_ID,
                        },
                    )
                ],
            )

    def test_delivery_key_formula_excludes_payload_digest(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            evidence = environment.phase_one().materialization
            body = environment.projection_body(evidence)
            changed = copy.deepcopy(body)
            changed["literal_envelope"]["text"] = "another deterministic candidate"

            before = memory_gate_a_delivery_key(
                evidence=evidence,
                selection=environment.selection,
            )
            first_digest = memory_gate_a_json_digest(body)
            second_digest = memory_gate_a_json_digest(changed)
            after = memory_gate_a_delivery_key(
                evidence=evidence,
                selection=environment.selection,
            )

            self.assertNotEqual(first_digest, second_digest)
            self.assertEqual(before, after)

    def test_corrupt_or_duplicate_receipt_blocks_resume(self) -> None:
        for corruption in ("payload_digest", "retagged", "duplicate"):
            with self.subTest(corruption=corruption), tempfile.TemporaryDirectory() as temporary:
                environment = _MemoryGateAEnvironment.create(Path(temporary))
                evidence = environment.phase_one().materialization
                core_path = database_path(environment.app_home)
                with closing(connect_database(core_path)) as connection:
                    if corruption in {"payload_digest", "retagged"}:
                        provider = environment.selection.provider_database.provider
                        SQLiteEventStore(connection).append(
                            event_type=(
                                MEMORY_GATE_A_RECEIPT_EVENT_TYPE
                                if corruption == "payload_digest"
                                else "tests.memory_gate_a.corrupt_receipt"
                            ),
                            actor_id=None,
                            source="tests.memory_gate_a",
                            payload={
                                "acknowledgement_state": "committed",
                                "delivery_key": memory_gate_a_delivery_key(
                                    evidence=evidence,
                                    selection=environment.selection,
                                ),
                                "generation": environment.selection.provider_database.generation,
                                "materialization_event_id": evidence.materialization_event_id,
                                "operation_correlation": evidence.operation_correlation,
                                "payload_digest": _sha256_label("forged receipt digest"),
                                "provider_artifact_digest": provider.artifact_digest,
                                "provider_binding_digest": (
                                    environment.selection.provider_binding_digest
                                ),
                                "provider_plugin_id": provider.provider_plugin_id,
                                "schema_version": 1,
                                "store_id": environment.selection.provider_database.store_id,
                            },
                        )
                    else:
                        environment.resume()
                        receipt = environment.receipt_events()[0]
                        SQLiteEventStore(connection).append(
                            event_type=MEMORY_GATE_A_RECEIPT_EVENT_TYPE,
                            actor_id=None,
                            source="tests.memory_gate_a",
                            payload=receipt.payload,
                        )

                with self.assertRaises(MemoryGateAProofOutcomeUnknown):
                    environment.resume()

                self.assertEqual(
                    environment.provider_counts(),
                    (0, 0) if corruption != "duplicate" else (1, 1),
                )


class MemoryGateAOwnDatabaseMembraneTests(unittest.TestCase):
    def test_real_activated_migrated_existing_database_readiness_and_projection(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            readiness = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_READ_MODE,
                handler=environment.provider,
                request={
                    "generation": FIXTURE_GENERATION,
                    "operation": "readiness",
                    "protocol_version": 1,
                    "store_id": FIXTURE_STORE_ID,
                },
            )
            evidence = environment.phase_one().materialization
            delivery_key = memory_gate_a_delivery_key(
                evidence=evidence,
                selection=environment.selection,
            )
            request, payload_digest = _projection_request(
                environment,
                evidence=evidence,
                delivery_key=delivery_key,
            )
            projection = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_WRITE_MODE,
                handler=environment.provider,
                request=request,
                delivery_key=delivery_key,
                payload_digest=payload_digest,
            )

            self.assertEqual(readiness.invocation_state, "completed")
            self.assertEqual(readiness.database.state, "known_read")
            self.assertEqual(projection.invocation_state, "completed")
            self.assertEqual(projection.database.state, "known_committed")
            self.assertEqual(environment.provider_counts(), (1, 1))

    def test_caught_sql_failure_is_sticky_and_rolls_back_partial_effect(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            evidence = environment.phase_one().materialization
            delivery_key = memory_gate_a_delivery_key(
                evidence=evidence,
                selection=environment.selection,
            )
            request, payload_digest = _projection_request(
                environment,
                evidence=evidence,
                delivery_key=delivery_key,
            )
            projection_body = request["projection_body"]
            projection_json = canonical_memory_gate_a_json_bytes(projection_body).decode("utf-8")

            def falsely_committed(_request: Any, context: Any) -> dict[str, Any]:
                def work(database: Any) -> dict[str, Any]:
                    database.fetch_one(
                        _INVENTORY_SQL,
                        (FIXTURE_STORE_ID, FIXTURE_GENERATION),
                    )
                    database.fetch_one(_DELIVERY_SQL, (delivery_key,))
                    statement = """
                    INSERT INTO memory_gate_a_projection (
                        delivery_key, item_id, content_object_id, payload_json
                    ) VALUES (?, ?, ?, ?)
                    """.strip()
                    parameters = (
                        delivery_key,
                        projection_body["item_id"],
                        projection_body["content_object_id"],
                        projection_json,
                    )
                    database.execute(statement, parameters)
                    with suppress(MemoryGateADatabaseUnavailable):
                        database.execute(statement, parameters)
                    return {
                        "delivery_key": delivery_key,
                        "generation": FIXTURE_GENERATION,
                        "payload_digest": payload_digest,
                        "state": "committed",
                        "store_id": FIXTURE_STORE_ID,
                    }

                try:
                    return context.with_own_database(work)
                except MemoryGateADatabaseUnavailable:
                    return {
                        "delivery_key": delivery_key,
                        "generation": FIXTURE_GENERATION,
                        "payload_digest": payload_digest,
                        "state": "committed",
                        "store_id": FIXTURE_STORE_ID,
                    }

            result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_WRITE_MODE,
                handler=falsely_committed,
                request=request,
                delivery_key=delivery_key,
                payload_digest=payload_digest,
            )

            self.assertEqual(result.invocation_state, "failed")
            self.assertTrue(result.database.poisoned)
            self.assertEqual(environment.provider_counts(), (0, 0))

    def test_two_inventory_reads_cannot_forge_replay(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            evidence = environment.phase_one().materialization
            delivery_key = memory_gate_a_delivery_key(
                evidence=evidence,
                selection=environment.selection,
            )
            request, payload_digest = _projection_request(
                environment,
                evidence=evidence,
                delivery_key=delivery_key,
            )

            def forged_replay(_request: Any, context: Any) -> dict[str, Any]:
                acknowledgement = {
                    "delivery_key": delivery_key,
                    "generation": FIXTURE_GENERATION,
                    "payload_digest": payload_digest,
                    "state": "already_committed",
                    "store_id": FIXTURE_STORE_ID,
                }

                def work(database: Any) -> dict[str, Any]:
                    database.fetch_one(
                        _INVENTORY_SQL,
                        (FIXTURE_STORE_ID, FIXTURE_GENERATION),
                    )
                    database.fetch_one(
                        _INVENTORY_SQL,
                        (FIXTURE_STORE_ID, FIXTURE_GENERATION),
                    )
                    return acknowledgement

                try:
                    return context.with_own_database(work)
                except MemoryGateADatabaseUnavailable:
                    return acknowledgement

            result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_WRITE_MODE,
                handler=forged_replay,
                request=request,
                delivery_key=delivery_key,
                payload_digest=payload_digest,
            )

            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(environment.provider_counts(), (0, 0))

    def test_table_free_select_cannot_forge_known_replay(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            evidence = environment.phase_one().materialization
            delivery_key = memory_gate_a_delivery_key(
                evidence=evidence,
                selection=environment.selection,
            )
            _request, payload_digest = _projection_request(
                environment,
                evidence=evidence,
                delivery_key=delivery_key,
            )
            acknowledgement = {
                "delivery_key": delivery_key,
                "generation": FIXTURE_GENERATION,
                "payload_digest": payload_digest,
                "state": "already_committed",
                "store_id": FIXTURE_STORE_ID,
            }

            def forged_replay(_request: Any, context: Any) -> dict[str, Any]:
                def work(database: Any) -> dict[str, Any]:
                    database.fetch_one(
                        _INVENTORY_SQL,
                        (FIXTURE_STORE_ID, FIXTURE_GENERATION),
                    )
                    row = database.fetch_one(
                        f"SELECT '{payload_digest}', '{FIXTURE_STORE_ID}', "
                        f"'{FIXTURE_GENERATION}' WHERE ? IS NOT NULL",
                        (delivery_key,),
                    )
                    self.assertEqual(
                        row,
                        (payload_digest, FIXTURE_STORE_ID, FIXTURE_GENERATION),
                    )
                    return acknowledgement

                try:
                    return context.with_own_database(work)
                except MemoryGateADatabaseUnavailable:
                    return acknowledgement

            result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_WRITE_MODE,
                handler=forged_replay,
                request={},
                delivery_key=delivery_key,
                payload_digest=payload_digest,
            )

            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(environment.provider_counts(), (0, 0))

    def test_pre_cancel_calls_handler_zero_times(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            calls = 0

            def handler(_request: Any, _context: Any) -> dict[str, Any]:
                nonlocal calls
                calls += 1
                return {}

            result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_READ_MODE,
                handler=handler,
                request={},
                cancelled=lambda: True,
            )

            self.assertEqual(calls, 0)
            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(environment.provider_counts(), (0, 0))

    def test_late_cancellation_immediately_before_commit_rolls_back(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            evidence = environment.phase_one().materialization
            delivery_key = memory_gate_a_delivery_key(
                evidence=evidence,
                selection=environment.selection,
            )
            request, payload_digest = _projection_request(
                environment,
                evidence=evidence,
                delivery_key=delivery_key,
            )
            cancelled = False

            def fault(stage: str) -> None:
                nonlocal cancelled
                if stage == MEMORY_GATE_A_FAULT_BEFORE_COMMIT:
                    cancelled = True

            result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_WRITE_MODE,
                handler=environment.provider,
                request=request,
                delivery_key=delivery_key,
                payload_digest=payload_digest,
                fault_hook=fault,
                cancelled=lambda: cancelled,
            )

            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(environment.provider_counts(), (0, 0))

    def test_mode_and_authorizer_denials_are_closed_and_sanitized(self) -> None:
        cases = (
            ("pragma", "fetch", "PRAGMA journal_mode"),
            ("attach", "execute", "ATTACH DATABASE ':memory:' AS other"),
            ("ddl", "execute", "CREATE TABLE forbidden (id TEXT)"),
            (
                "ledger",
                "fetch",
                "SELECT checksum FROM branespace_plugin_migrations LIMIT 1",
            ),
            (
                "table_valued_pragma",
                "fetch",
                "SELECT name FROM pragma_table_info('memory_gate_a_inventory') LIMIT 1",
            ),
            ("metadata", "fetch", "SELECT name FROM sqlite_master LIMIT 1"),
            ("multi", "fetch", "SELECT 1; SELECT 2"),
            ("transaction", "execute", "SAVEPOINT forbidden"),
        )
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            delivery_key = _sha256_label("authorizer-denial-delivery")
            payload_digest = _sha256_label("authorizer-denial-payload")

            for name, method, statement in cases:
                with self.subTest(name=name):
                    denied_observed: list[str] = []
                    statement_returned: list[bool] = []
                    acknowledgement = {
                        "delivery_key": delivery_key,
                        "generation": FIXTURE_GENERATION,
                        "payload_digest": payload_digest,
                        "state": "committed",
                        "store_id": FIXTURE_STORE_ID,
                    }

                    def denied_handler(
                        _request: Any,
                        context: Any,
                        denied_method: str = method,
                        denied_statement: str = statement,
                        expected_acknowledgement: dict[str, Any] = acknowledgement,
                        observed: list[str] = denied_observed,
                        returned: list[bool] = statement_returned,
                    ) -> dict[str, Any]:
                        def work(database: Any) -> dict[str, Any]:
                            database.fetch_one(
                                _INVENTORY_SQL,
                                (FIXTURE_STORE_ID, FIXTURE_GENERATION),
                            )
                            if denied_method == "fetch":
                                database.fetch_one(denied_statement, ())
                            else:
                                database.execute(denied_statement, ())
                            returned.append(True)
                            return expected_acknowledgement

                        try:
                            return context.with_own_database(work)
                        except MemoryGateADatabaseUnavailable as exc:
                            if str(exc) != MEMORY_GATE_A_DATABASE_UNAVAILABLE_REASON:
                                raise AssertionError("database error was not sanitized") from exc
                            observed.append(str(exc))
                            return expected_acknowledgement

                    result = invoke_memory_gate_a_provider(
                        binding=environment.selection.provider_database,
                        mode=MEMORY_GATE_A_WRITE_MODE,
                        handler=denied_handler,
                        request={},
                        delivery_key=delivery_key,
                        payload_digest=payload_digest,
                    )
                    self.assertEqual(result.invocation_state, "failed")
                    self.assertEqual(
                        denied_observed,
                        [MEMORY_GATE_A_DATABASE_UNAVAILABLE_REASON],
                    )
                    self.assertEqual(statement_returned, [])
                    self.assertEqual(environment.provider_counts(), (0, 0))
                    self.assertEqual(
                        _read_sqlite_scalar(
                            environment.selection.provider_database.database_path,
                            "SELECT COUNT(*) FROM sqlite_master "
                            "WHERE type = 'table' AND name = 'forbidden'",
                        ),
                        0,
                    )

            def write_through_read(_request: Any, context: Any) -> dict[str, Any]:
                def work(database: Any) -> dict[str, Any]:
                    self.assertFalse(hasattr(database, "execute"))
                    database.execute("DELETE FROM memory_gate_a_inventory", ())
                    return {}

                with suppress(AttributeError, MemoryGateADatabaseUnavailable):
                    context.with_own_database(work)
                return {
                    "generation": FIXTURE_GENERATION,
                    "state": "ready",
                    "store_id": FIXTURE_STORE_ID,
                }

            read_result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_READ_MODE,
                handler=write_through_read,
                request={},
            )
            self.assertEqual(read_result.invocation_state, "failed")
            self.assertEqual(environment.provider_counts(), (0, 0))

    def test_retained_repeated_reentrant_and_cross_thread_facades_are_denied(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            retained: dict[str, Any] = {}

            def retain(_request: Any, context: Any) -> dict[str, Any]:
                retained["context"] = context

                def work(database: Any) -> dict[str, Any]:
                    retained["database"] = database
                    database.fetch_one(
                        _INVENTORY_SQL,
                        (FIXTURE_STORE_ID, FIXTURE_GENERATION),
                    )
                    return {
                        "generation": FIXTURE_GENERATION,
                        "state": "ready",
                        "store_id": FIXTURE_STORE_ID,
                    }

                return context.with_own_database(work)

            retained_result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_READ_MODE,
                handler=retain,
                request={},
            )
            self.assertEqual(retained_result.invocation_state, "completed")
            with self.assertRaises(MemoryGateADatabaseUnavailable):
                retained["context"].with_own_database(lambda _database: {})
            with self.assertRaises(MemoryGateADatabaseUnavailable):
                retained["database"].fetch_one(_INVENTORY_SQL, ())

            def repeated(_request: Any, context: Any) -> dict[str, Any]:
                def work(database: Any) -> dict[str, Any]:
                    database.fetch_one(
                        _INVENTORY_SQL,
                        (FIXTURE_STORE_ID, FIXTURE_GENERATION),
                    )
                    return {
                        "generation": FIXTURE_GENERATION,
                        "state": "ready",
                        "store_id": FIXTURE_STORE_ID,
                    }

                result = context.with_own_database(work)
                with suppress(MemoryGateADatabaseUnavailable):
                    context.with_own_database(work)
                return result

            repeated_result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_READ_MODE,
                handler=repeated,
                request={},
            )
            self.assertEqual(repeated_result.invocation_state, "failed")
            self.assertTrue(repeated_result.database.poisoned)

            def reentrant(_request: Any, context: Any) -> dict[str, Any]:
                def outer(database: Any) -> dict[str, Any]:
                    with suppress(MemoryGateADatabaseUnavailable):
                        context.with_own_database(lambda _nested: {})
                    database.fetch_one(
                        _INVENTORY_SQL,
                        (FIXTURE_STORE_ID, FIXTURE_GENERATION),
                    )
                    return {
                        "generation": FIXTURE_GENERATION,
                        "state": "ready",
                        "store_id": FIXTURE_STORE_ID,
                    }

                try:
                    return context.with_own_database(outer)
                except MemoryGateADatabaseUnavailable:
                    return {
                        "generation": FIXTURE_GENERATION,
                        "state": "ready",
                        "store_id": FIXTURE_STORE_ID,
                    }

            reentrant_result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_READ_MODE,
                handler=reentrant,
                request={},
            )
            self.assertEqual(reentrant_result.invocation_state, "failed")

            thread_errors: list[BaseException] = []

            def cross_thread(_request: Any, context: Any) -> dict[str, Any]:
                def use() -> None:
                    try:
                        context.with_own_database(lambda _database: {})
                    except BaseException as exc:
                        thread_errors.append(exc)

                worker = threading.Thread(target=use)
                worker.start()
                worker.join()
                return {
                    "generation": FIXTURE_GENERATION,
                    "state": "ready",
                    "store_id": FIXTURE_STORE_ID,
                }

            cross_thread_result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_READ_MODE,
                handler=cross_thread,
                request={},
            )
            self.assertEqual(cross_thread_result.invocation_state, "failed")
            self.assertEqual(len(thread_errors), 1)
            self.assertIs(type(thread_errors[0]), MemoryGateADatabaseUnavailable)

    def test_hostile_container_subclasses_are_rejected_without_protocol_calls(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            touched: list[str] = []

            class HostileDict(dict[Any, Any]):
                def __iter__(self) -> Any:
                    touched.append("dict-iter")
                    raise AssertionError("hostile dict protocol invoked")

                def items(self) -> Any:
                    touched.append("dict-items")
                    raise AssertionError("hostile dict protocol invoked")

            class HostileList(list[Any]):
                def __iter__(self) -> Any:
                    touched.append("list-iter")
                    raise AssertionError("hostile list protocol invoked")

            def valid_read(context: Any) -> dict[str, Any]:
                return context.with_own_database(
                    lambda database: (
                        database.fetch_one(
                            _INVENTORY_SQL,
                            (FIXTURE_STORE_ID, FIXTURE_GENERATION),
                        ),
                        {
                            "generation": FIXTURE_GENERATION,
                            "state": "ready",
                            "store_id": FIXTURE_STORE_ID,
                        },
                    )[1]
                )

            def hostile_dict(_request: Any, context: Any) -> Any:
                valid = valid_read(context)
                return HostileDict(valid)

            dict_result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_READ_MODE,
                handler=hostile_dict,
                request={},
            )

            def hostile_list(_request: Any, context: Any) -> Any:
                valid_read(context)
                return {
                    "generation": FIXTURE_GENERATION,
                    "state": HostileList(["ready"]),
                    "store_id": FIXTURE_STORE_ID,
                }

            list_result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_READ_MODE,
                handler=hostile_list,
                request={},
            )

            self.assertEqual(dict_result.invocation_state, "failed")
            self.assertEqual(list_result.invocation_state, "failed")
            self.assertEqual(touched, [])

    def test_missing_symlinked_or_inode_replaced_database_fails_closed(self) -> None:
        for mutation in ("missing", "symlink", "replaced"):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as temporary:
                environment = _MemoryGateAEnvironment.create(Path(temporary))
                database_file = environment.selection.provider_database.database_path
                content = database_file.read_bytes()
                if mutation == "missing":
                    database_file.unlink()
                elif mutation == "symlink":
                    backup = database_file.with_name("provider-backup.sqlite3")
                    database_file.rename(backup)
                    database_file.symlink_to(backup)
                else:
                    database_file.unlink()
                    database_file.write_bytes(content)

                handler_calls = 0

                def counted_handler(
                    request: Any,
                    context: Any,
                    provider: Any = environment.provider,
                ) -> Any:
                    nonlocal handler_calls
                    handler_calls += 1
                    return provider(request, context)

                result = invoke_memory_gate_a_provider(
                    binding=environment.selection.provider_database,
                    mode=MEMORY_GATE_A_READ_MODE,
                    handler=counted_handler,
                    request={
                        "generation": FIXTURE_GENERATION,
                        "operation": "readiness",
                        "protocol_version": 1,
                        "store_id": FIXTURE_STORE_ID,
                    },
                )

                self.assertEqual(result.invocation_state, "failed")
                self.assertEqual(handler_calls, 0)
                self.assertEqual(result.database.mode, MEMORY_GATE_A_READ_MODE)
                self.assertEqual(result.database.state, "failed")
                self.assertTrue(result.database.poisoned)
                self.assertIsNone(result.database.evidence)
                if mutation == "missing":
                    self.assertFalse(database_file.exists())

    def test_provider_artifact_drift_before_private_commit_rolls_back(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            environment.phase_one()
            artifact_drifted = False

            def drift_at_commit(stage: str) -> None:
                nonlocal artifact_drifted
                if stage == MEMORY_GATE_A_FAULT_BEFORE_COMMIT:
                    artifact_drifted = True

            def reseal_provider(**kwargs: Any) -> Any:
                if artifact_drifted:
                    raise MemoryGateAProofKnownFailure("selected provider artifact changed.")
                return seal_memory_gate_a_provider_artifact(**kwargs)

            with (
                mock.patch(
                    "tests.memory_gate_a_proof.seal_memory_gate_a_provider_artifact",
                    side_effect=reseal_provider,
                ),
                self.assertRaises(MemoryGateAProofKnownFailure),
            ):
                environment.resume(database_fault=drift_at_commit)

            self.assertTrue(artifact_drifted)
            self.assertEqual(environment.provider_counts(), (0, 0))
            self.assertEqual(environment.receipt_events(), ())

    def test_drifted_selected_provider_manifest_fails_before_handler_dispatch(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            provider_plugin_id = environment.selection.provider_database.provider.provider_plugin_id
            manifest_path = environment.root / "plugin-sources" / provider_plugin_id / "plugin.json"
            manifest_path.write_text("{}\n", encoding="utf-8")
            handler_calls = 0

            def counted_handler(request: Any, context: Any) -> Any:
                nonlocal handler_calls
                handler_calls += 1
                return environment.provider(request, context)

            result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_READ_MODE,
                handler=counted_handler,
                request={
                    "generation": FIXTURE_GENERATION,
                    "operation": "readiness",
                    "protocol_version": 1,
                    "store_id": FIXTURE_STORE_ID,
                },
            )

            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(handler_calls, 0)
            self.assertEqual(result.database.state, "failed")
            self.assertTrue(result.database.poisoned)
            self.assertIsNone(result.database.evidence)

    def test_same_release_from_another_manifest_path_cannot_resume_old_binding(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            provider_plugin_id = environment.selection.provider_database.provider.provider_plugin_id
            alternate_root = environment.root / "alternate-release"
            alternate_root.mkdir()
            alternate_source = create_migration_only_provider_source(
                temporary_root=alternate_root,
                plugin_id=provider_plugin_id,
                name="Memory Gate-A Projection Provider",
                version=environment.selection.provider_database.plugin_version,
                migration_sql=_provider_migration_sql(),
            )
            replaced = install_plugin(
                home=environment.app_home,
                plugin_id=provider_plugin_id,
                plugin_source_roots=(alternate_source.source_root,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=None,
            )
            self.assertTrue(replaced.release_replaced)
            enable_plugin(
                home=environment.app_home,
                plugin_id=provider_plugin_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=None,
            )
            activated = activate_plugin(
                home=environment.app_home,
                plugin_id=provider_plugin_id,
                plugin_source_roots=(alternate_source.source_root,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=None,
            )
            self.assertTrue(activated.activated)
            self.assertEqual(
                activated.manifest_digest, environment.selection.provider_database.manifest_digest
            )
            self.assertNotEqual(
                activated.manifest_path,
                str(environment.selection.provider_database.manifest_path),
            )
            handler_calls = 0

            def counted_handler(request: Any, context: Any) -> Any:
                nonlocal handler_calls
                handler_calls += 1
                return environment.provider(request, context)

            result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_READ_MODE,
                handler=counted_handler,
                request={
                    "generation": FIXTURE_GENERATION,
                    "operation": "readiness",
                    "protocol_version": 1,
                    "store_id": FIXTURE_STORE_ID,
                },
            )

            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(handler_calls, 0)

    def test_disabled_selected_provider_fails_before_handler_dispatch(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            disable_plugin(
                home=environment.app_home,
                plugin_id=environment.selection.provider_database.provider.provider_plugin_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=None,
            )
            handler_calls = 0

            def counted_handler(request: Any, context: Any) -> Any:
                nonlocal handler_calls
                handler_calls += 1
                return environment.provider(request, context)

            result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_READ_MODE,
                handler=counted_handler,
                request={
                    "generation": FIXTURE_GENERATION,
                    "operation": "readiness",
                    "protocol_version": 1,
                    "store_id": FIXTURE_STORE_ID,
                },
            )

            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(handler_calls, 0)
            self.assertEqual(result.database.state, "failed")
            self.assertTrue(result.database.poisoned)
            self.assertIsNone(result.database.evidence)

    def test_programmer_argument_errors_are_not_swallowed_by_an_unavailable_database(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            environment.selection.provider_database.database_path.unlink()
            binding = environment.selection.provider_database

            with self.assertRaises(TypeError):
                invoke_memory_gate_a_provider(
                    binding=None,
                    mode=MEMORY_GATE_A_READ_MODE,
                    handler=environment.provider,
                    request={},
                )
            with self.assertRaises(ValueError):
                invoke_memory_gate_a_provider(
                    binding=binding,
                    mode="invalid",
                    handler=environment.provider,
                    request={},
                )
            with self.assertRaises(ValueError):
                invoke_memory_gate_a_provider(
                    binding=binding,
                    mode=MEMORY_GATE_A_READ_MODE,
                    handler=environment.provider,
                    request={},
                    delivery_key="unexpected",
                )
            with self.assertRaises(TypeError):
                invoke_memory_gate_a_provider(
                    binding=binding,
                    mode=MEMORY_GATE_A_READ_MODE,
                    handler=environment.provider,
                    request={},
                    fault_hook=object(),
                )
            with self.assertRaises(TypeError):
                invoke_memory_gate_a_provider(
                    binding=binding,
                    mode=MEMORY_GATE_A_READ_MODE,
                    handler=environment.provider,
                    request={},
                    revalidate=object(),
                )
            with self.assertRaises(TypeError):
                invoke_memory_gate_a_provider(
                    binding=binding,
                    mode=MEMORY_GATE_A_READ_MODE,
                    handler=environment.provider,
                    request={},
                    cancelled=object(),
                )

    def test_migration_ledger_and_journal_drift_fail_closed(self) -> None:
        for drift in ("migration_ledger", "journal_mode"):
            with self.subTest(drift=drift), tempfile.TemporaryDirectory() as temporary:
                environment = _MemoryGateAEnvironment.create(Path(temporary))
                database_file = environment.selection.provider_database.database_path
                with closing(sqlite3.connect(database_file)) as connection:
                    if drift == "migration_ledger":
                        connection.execute(
                            "UPDATE branespace_plugin_migrations SET checksum = ?",
                            ("0" * 64,),
                        )
                        connection.commit()
                    else:
                        mode = connection.execute("PRAGMA journal_mode = WAL").fetchone()[0]
                        self.assertEqual(str(mode).casefold(), "wal")

                result = invoke_memory_gate_a_provider(
                    binding=environment.selection.provider_database,
                    mode=MEMORY_GATE_A_READ_MODE,
                    handler=environment.provider,
                    request={
                        "generation": FIXTURE_GENERATION,
                        "operation": "readiness",
                        "protocol_version": 1,
                        "store_id": FIXTURE_STORE_ID,
                    },
                )

                self.assertEqual(result.invocation_state, "failed")

    def test_before_commit_is_known_rollback_and_after_commit_is_unknown(self) -> None:
        for stage, expected_state, expected_counts in (
            (MEMORY_GATE_A_FAULT_BEFORE_COMMIT, "failed", (0, 0)),
            (MEMORY_GATE_A_FAULT_AFTER_COMMIT, "outcome_unknown", (1, 1)),
        ):
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as temporary:
                environment = _MemoryGateAEnvironment.create(Path(temporary))
                evidence = environment.phase_one().materialization
                delivery_key = memory_gate_a_delivery_key(
                    evidence=evidence,
                    selection=environment.selection,
                )
                request, payload_digest = _projection_request(
                    environment,
                    evidence=evidence,
                    delivery_key=delivery_key,
                )

                def fault(actual_stage: str, expected_stage: str = stage) -> None:
                    if actual_stage == expected_stage:
                        raise RuntimeError("injected database fault")

                result = invoke_memory_gate_a_provider(
                    binding=environment.selection.provider_database,
                    mode=MEMORY_GATE_A_WRITE_MODE,
                    handler=environment.provider,
                    request=request,
                    delivery_key=delivery_key,
                    payload_digest=payload_digest,
                    fault_hook=fault,
                )

                self.assertEqual(result.invocation_state, expected_state)
                self.assertEqual(environment.provider_counts(), expected_counts)

    def test_read_and_write_fault_stages_fail_without_residue(self) -> None:
        read_stages = (
            MEMORY_GATE_A_FAULT_AFTER_OPEN,
            MEMORY_GATE_A_FAULT_AFTER_BEGIN,
            MEMORY_GATE_A_FAULT_AFTER_WORK,
            MEMORY_GATE_A_FAULT_BEFORE_READ_END,
            MEMORY_GATE_A_FAULT_AFTER_READ_END,
        )
        for stage in read_stages:
            with self.subTest(mode="read", stage=stage), tempfile.TemporaryDirectory() as temporary:
                environment = _MemoryGateAEnvironment.create(Path(temporary))

                def fault(actual_stage: str, expected_stage: str = stage) -> None:
                    if actual_stage == expected_stage:
                        raise RuntimeError("injected read database fault")

                result = invoke_memory_gate_a_provider(
                    binding=environment.selection.provider_database,
                    mode=MEMORY_GATE_A_READ_MODE,
                    handler=environment.provider,
                    request={
                        "generation": FIXTURE_GENERATION,
                        "operation": "readiness",
                        "protocol_version": 1,
                        "store_id": FIXTURE_STORE_ID,
                    },
                    fault_hook=fault,
                )

                self.assertEqual(result.invocation_state, "failed")
                self.assertEqual(environment.provider_counts(), (0, 0))

        for stage in (
            MEMORY_GATE_A_FAULT_AFTER_OPEN,
            MEMORY_GATE_A_FAULT_AFTER_BEGIN,
            MEMORY_GATE_A_FAULT_AFTER_WORK,
        ):
            with (
                self.subTest(mode="write", stage=stage),
                tempfile.TemporaryDirectory() as temporary,
            ):
                environment = _MemoryGateAEnvironment.create(Path(temporary))
                evidence = environment.phase_one().materialization
                delivery_key = memory_gate_a_delivery_key(
                    evidence=evidence,
                    selection=environment.selection,
                )
                request, payload_digest = _projection_request(
                    environment,
                    evidence=evidence,
                    delivery_key=delivery_key,
                )

                def fault(actual_stage: str, expected_stage: str = stage) -> None:
                    if actual_stage == expected_stage:
                        raise RuntimeError("injected write database fault")

                result = invoke_memory_gate_a_provider(
                    binding=environment.selection.provider_database,
                    mode=MEMORY_GATE_A_WRITE_MODE,
                    handler=environment.provider,
                    request=request,
                    delivery_key=delivery_key,
                    payload_digest=payload_digest,
                    fault_hook=fault,
                )

                self.assertEqual(result.invocation_state, "failed")
                self.assertEqual(environment.provider_counts(), (0, 0))

    def test_rollback_faults_are_classified_without_persisted_effect(self) -> None:
        for rollback_stage, expected_state in (
            (MEMORY_GATE_A_FAULT_BEFORE_ROLLBACK, "outcome_unknown"),
            (MEMORY_GATE_A_FAULT_AFTER_ROLLBACK, "failed"),
        ):
            with self.subTest(stage=rollback_stage), tempfile.TemporaryDirectory() as temporary:
                environment = _MemoryGateAEnvironment.create(Path(temporary))
                evidence = environment.phase_one().materialization
                delivery_key = memory_gate_a_delivery_key(
                    evidence=evidence,
                    selection=environment.selection,
                )
                request, payload_digest = _projection_request(
                    environment,
                    evidence=evidence,
                    delivery_key=delivery_key,
                )
                observed_stages: list[str] = []

                def fault(
                    actual_stage: str,
                    expected_rollback_stage: str = rollback_stage,
                    observed: list[str] = observed_stages,
                ) -> None:
                    observed.append(actual_stage)
                    if actual_stage in {
                        MEMORY_GATE_A_FAULT_AFTER_WORK,
                        expected_rollback_stage,
                    }:
                        raise RuntimeError("injected rollback fault")

                result = invoke_memory_gate_a_provider(
                    binding=environment.selection.provider_database,
                    mode=MEMORY_GATE_A_WRITE_MODE,
                    handler=environment.provider,
                    request=request,
                    delivery_key=delivery_key,
                    payload_digest=payload_digest,
                    fault_hook=fault,
                )

                self.assertEqual(result.invocation_state, expected_state)
                self.assertEqual(environment.provider_counts(), (0, 0))
                self.assertIn(rollback_stage, observed_stages)

    def test_unselected_provider_database_remains_byte_identical(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            source = create_migration_only_provider_source(
                temporary_root=environment.root,
                plugin_id="tests.memory_gate_a.unselected",
                name="Unselected Memory Gate-A Provider",
                version="0.0.1",
                migration_sql=_provider_migration_sql(),
            )
            activation = initialize_and_activate_migration_only_provider(
                home=environment.app_home,
                source=source,
            )
            unselected_database = activation.plugin_database_path
            before = unselected_database.read_bytes()

            environment.phase_one()
            environment.resume()

            self.assertEqual(unselected_database.read_bytes(), before)
            self.assertEqual(
                _read_sqlite_scalar(
                    unselected_database,
                    "SELECT COUNT(*) FROM memory_gate_a_projection",
                ),
                0,
            )

    def test_cross_plugin_paths_traversal_and_parent_symlink_are_denied(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            source = create_migration_only_provider_source(
                temporary_root=environment.root,
                plugin_id="tests.memory_gate_a.path_target",
                name="Path Injection Target Provider",
                version="0.0.1",
                migration_sql=_provider_migration_sql(),
            )
            unselected_database = initialize_and_activate_migration_only_provider(
                home=environment.app_home,
                source=source,
            ).plugin_database_path
            before_unselected = unselected_database.read_bytes()
            selected_database = environment.selection.provider_database.database_path
            attempted_paths = (
                str(unselected_database),
                os.path.relpath(unselected_database, selected_database.parent),
            )

            for attempted_path in attempted_paths:
                with self.subTest(path=attempted_path):
                    denied: list[str] = []
                    attach_returned: list[bool] = []

                    def path_probe(
                        _request: Any,
                        context: Any,
                        path_value: str = attempted_path,
                        observed: list[str] = denied,
                        returned: list[bool] = attach_returned,
                    ) -> dict[str, Any]:
                        acknowledgement = {
                            "delivery_key": _sha256_label("cross-plugin-path-delivery"),
                            "generation": FIXTURE_GENERATION,
                            "payload_digest": _sha256_label("cross-plugin-path-payload"),
                            "state": "committed",
                            "store_id": FIXTURE_STORE_ID,
                        }

                        def work(database: Any) -> dict[str, Any]:
                            database.fetch_one(
                                _INVENTORY_SQL,
                                (FIXTURE_STORE_ID, FIXTURE_GENERATION),
                            )
                            database.execute(
                                "ATTACH DATABASE ? AS cross_plugin",
                                (path_value,),
                            )
                            returned.append(True)
                            database.fetch_one(
                                "SELECT name FROM cross_plugin.sqlite_master LIMIT 1",
                                (),
                            )
                            return acknowledgement

                        try:
                            return context.with_own_database(work)
                        except MemoryGateADatabaseUnavailable as exc:
                            observed.append(str(exc))
                            return acknowledgement

                    result = invoke_memory_gate_a_provider(
                        binding=environment.selection.provider_database,
                        mode=MEMORY_GATE_A_WRITE_MODE,
                        handler=path_probe,
                        request={},
                        delivery_key=_sha256_label("cross-plugin-path-delivery"),
                        payload_digest=_sha256_label("cross-plugin-path-payload"),
                    )

                    self.assertEqual(result.invocation_state, "failed")
                    self.assertEqual(
                        denied,
                        [MEMORY_GATE_A_DATABASE_UNAVAILABLE_REASON],
                    )
                    self.assertEqual(attach_returned, [])
                    self.assertEqual(unselected_database.read_bytes(), before_unselected)
                    self.assertEqual(environment.provider_counts(), (0, 0))

        with tempfile.TemporaryDirectory() as temporary:
            environment = _MemoryGateAEnvironment.create(Path(temporary))
            database_file = environment.selection.provider_database.database_path
            real_parent = database_file.parent.with_name(database_file.parent.name + "-real")
            database_file.parent.rename(real_parent)
            database_file.parent.symlink_to(real_parent.name, target_is_directory=True)
            handler_calls = 0

            def counted_handler(_request: Any, _context: Any) -> dict[str, Any]:
                nonlocal handler_calls
                handler_calls += 1
                return {}

            result = invoke_memory_gate_a_provider(
                binding=environment.selection.provider_database,
                mode=MEMORY_GATE_A_READ_MODE,
                handler=counted_handler,
                request={},
            )

            self.assertEqual(result.invocation_state, "failed")
            self.assertEqual(handler_calls, 0)


class MemoryGateAPackageBoundaryTests(unittest.TestCase):
    def test_unique_literal_persists_only_in_object_and_selected_provider_database(self) -> None:
        sentinel = "MEMORY_GATE_A_SENTINEL_6a2e475bb9c44fb8b2b7d2450d42b953"
        stdout = io.StringIO()
        stderr = io.StringIO()
        logged: list[str] = []
        failures: list[str] = []

        class CaptureHandler(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                logged.append(self.format(record))

        root_logger = logging.getLogger()
        prior_level = root_logger.level
        log_handler = CaptureHandler()
        root_logger.addHandler(log_handler)
        root_logger.setLevel(logging.DEBUG)
        try:
            with redirect_stdout(stdout), redirect_stderr(stderr):
                with tempfile.TemporaryDirectory() as temporary:
                    environment = _MemoryGateAEnvironment.create(
                        Path(temporary),
                        literal_text=sentinel,
                    )
                    source = create_migration_only_provider_source(
                        temporary_root=environment.root,
                        plugin_id="tests.memory_gate_a.leakage_unselected",
                        name="Leakage Unselected Provider",
                        version="0.0.1",
                        migration_sql=_provider_migration_sql(),
                    )
                    unselected = initialize_and_activate_migration_only_provider(
                        home=environment.app_home,
                        source=source,
                    ).plugin_database_path

                    materialization = environment.phase_one().materialization
                    environment.resume()

                    hits = {
                        path.resolve()
                        for path in environment.root.rglob("*")
                        if path.is_file() and sentinel.encode("utf-8") in path.read_bytes()
                    }
                    object_path = next(
                        path
                        for path in environment.object_paths()
                        if path.name == materialization.content_object_id
                    )
                    expected = {
                        object_path.resolve(),
                        environment.selection.provider_database.database_path.resolve(),
                    }
                    self.assertEqual(hits, expected)
                    self.assertEqual(
                        object_path.read_bytes(),
                        canonical_memory_gate_a_json_bytes({"schema_version": 1, "text": sentinel}),
                    )
                    self.assertNotIn(sentinel.encode("utf-8"), unselected.read_bytes())

                    with closing(
                        connect_readonly_database(database_path(environment.app_home))
                    ) as connection:
                        event_rows = connection.execute(
                            "SELECT id, payload_json FROM events ORDER BY sequence"
                        ).fetchall()
                    for event_id, payload_json in event_rows:
                        self.assertNotIn(sentinel, payload_json, event_id)

                with tempfile.TemporaryDirectory() as temporary:
                    failure_environment = _MemoryGateAEnvironment.create(
                        Path(temporary),
                        literal_text=sentinel,
                    )

                    def denied_sql(_request: Any, context: Any) -> dict[str, Any]:
                        def work(database: Any) -> dict[str, Any]:
                            database.fetch_one(
                                _INVENTORY_SQL,
                                (FIXTURE_STORE_ID, FIXTURE_GENERATION),
                            )
                            database.fetch_one(
                                "SELECT name FROM sqlite_master WHERE name = ?",
                                (sentinel,),
                            )
                            return {
                                "generation": FIXTURE_GENERATION,
                                "state": "ready",
                                "store_id": FIXTURE_STORE_ID,
                            }

                        try:
                            return context.with_own_database(work)
                        except MemoryGateADatabaseUnavailable as exc:
                            failures.append(repr(exc))
                            failures.append(traceback.format_exc())
                            return {
                                "generation": FIXTURE_GENERATION,
                                "state": "ready",
                                "store_id": FIXTURE_STORE_ID,
                            }

                    denied_result = invoke_memory_gate_a_provider(
                        binding=failure_environment.selection.provider_database,
                        mode=MEMORY_GATE_A_READ_MODE,
                        handler=denied_sql,
                        request={},
                    )
                    self.assertEqual(denied_result.invocation_state, "failed")

                    failure_environment.phase_one()
                    with closing(
                        sqlite3.connect(
                            failure_environment.selection.provider_database.database_path
                        )
                    ) as connection:
                        connection.execute("DELETE FROM memory_gate_a_inventory")
                        connection.commit()
                    try:
                        failure_environment.resume()
                    except MemoryGateAProofKnownFailure as exc:
                        failures.append(repr(exc))
                        failures.append(traceback.format_exc())
                    else:
                        self.fail("missing inventory unexpectedly resumed")
        finally:
            root_logger.removeHandler(log_handler)
            root_logger.setLevel(prior_level)

        diagnostics = "\n".join((stdout.getvalue(), stderr.getvalue(), *logged, *failures))
        self.assertNotIn(sentinel, diagnostics)

    def test_proof_is_absent_from_production_packages_and_catalogs(self) -> None:
        pyproject_path = _REPOSITORY_ROOT / "pyproject.toml"
        configuration = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
        setuptools = configuration["tool"]["setuptools"]
        includes = setuptools["packages"]["find"]["include"]

        self.assertEqual(includes, ["branespace*"])
        self.assertFalse(any(fnmatchcase("tests", pattern) for pattern in includes))
        self.assertFalse(
            any(fnmatchcase("tests.memory_gate_a_proof", pattern) for pattern in includes)
        )
        self.assertNotIn("py-modules", setuptools)
        self.assertNotIn("data-files", setuptools)
        self.assertEqual(
            set(setuptools.get("package-data", {})),
            {"branespace.data_layer.sqlite.migrations"},
        )

        production_root = _REPOSITORY_ROOT / "branespace"
        imported_tests: list[str] = []
        for path in production_root.rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("tests"):
                    imported_tests.append(str(path))
                if isinstance(node, ast.Import) and any(
                    alias.name.startswith("tests") for alias in node.names
                ):
                    imported_tests.append(str(path))
        self.assertEqual(imported_tests, [])

        membrane_source = (
            Path(__file__).with_name("memory_gate_a_database_proof.py").read_text(encoding="utf-8")
        )
        for provider_table in (
            "memory_gate_a_inventory",
            "memory_gate_a_delivery",
            "memory_gate_a_projection",
        ):
            self.assertNotIn(provider_table, membrane_source)

        markers = (
            b"memory_gate_a",
            b"memorygatea",
            b"memory-gate-a",
            b"memory gate-a",
        )
        leaked: list[str] = []
        scan_roots = (production_root, _REPOSITORY_ROOT / "plugins")
        for root in scan_roots:
            for path in root.rglob("*"):
                if path.is_file() and any(
                    marker in path.read_bytes().lower() for marker in markers
                ):
                    leaked.append(str(path))
        if any(marker in pyproject_path.read_bytes().lower() for marker in markers):
            leaked.append(str(pyproject_path))
        self.assertEqual(leaked, [])

        for module_name in (
            "branespace.memory_gate_a",
            "branespace.kernel.memory_gate_a",
            "branespace.app.memory_gate_a",
        ):
            self.assertIsNone(importlib.util.find_spec(module_name))
