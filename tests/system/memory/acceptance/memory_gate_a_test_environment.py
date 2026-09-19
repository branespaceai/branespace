from __future__ import annotations

import hashlib
import shutil
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.services.branes.service import BraneRegistryService
from tests.system.memory.acceptance.memory_gate_a_database_bindings import (
    MemoryGateAMigrationEvidence,
    MemoryGateAProviderHandlerReference,
    seal_existing_memory_gate_a_database,
)
from tests.system.memory.acceptance.memory_gate_a_graph_materialization import (
    MEMORY_GATE_A_MATERIALIZATION_EVENT_TYPE,
)
from tests.system.memory.acceptance.memory_gate_a_graph_proof import (
    MemoryGateAAnchor,
    MemoryGateAGraphRequest,
    default_memory_gate_a_proposal_profile,
    memory_gate_a_proposal_profile_digest,
)
from tests.system.memory.acceptance.memory_gate_a_lifecycle_proof import (
    PROOF_MIGRATION_RELATIVE_PATH,
    create_migration_only_provider_source,
    initialize_and_activate_migration_only_provider,
)
from tests.system.memory.acceptance.memory_gate_a_proof import (
    MEMORY_GATE_A_RECEIPT_EVENT_TYPE,
    MEMORY_GATE_A_SEMANTIC_PLUGIN_ID,
    MEMORY_GATE_A_TRUSTED_INITIATOR_ID,
    MEMORY_GATE_A_TRUSTED_ORIGIN,
    MemoryGateASelection,
    gate_snapshot_for_selection,
    memory_gate_a_contract_intersection_digest,
    memory_gate_a_projection_operation_binding_digest,
    memory_gate_a_projection_provider_contract_digest,
    resume_memory_gate_a_after_restart,
    run_memory_gate_a_phase_one,
    seal_memory_gate_a_provider_artifact,
)
from tests.system.memory.acceptance.memory_gate_a_semantic_host_proof import (
    invoke_memory_gate_a_semantic_artifact,
    memory_gate_a_json_digest,
    seal_memory_gate_a_semantic_artifact,
    validate_memory_gate_a_projection_result,
)
from tests.system.memory.acceptance_fixtures.memory_gate_a_projection_provider_fixture import (
    FIXTURE_GENERATION,
    FIXTURE_STORE_ID,
    MIGRATION_SQL,
    MemoryGateAProjectionProviderFixture,
)

_SEMANTIC_FIXTURE_SOURCE = (
    Path(__file__).parent.parent / "acceptance_fixtures" / "memory_gate_a_semantic_fixture.py"
).resolve()
_PROVIDER_FIXTURE_SOURCE = (
    Path(__file__).parent.parent
    / "acceptance_fixtures"
    / "memory_gate_a_projection_provider_fixture.py"
).resolve()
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

from tests.system.memory.acceptance.memory_gate_a_database_bindings import (
    MemoryGateAMigrationEvidence,
    MemoryGateAProviderHandlerReference,
    seal_existing_memory_gate_a_database,
)
from tests.system.memory.acceptance.memory_gate_a_graph_proof import (
    MemoryGateAGraphRequest,
    default_memory_gate_a_proposal_profile,
    memory_gate_a_proposal_profile_digest,
)
from tests.system.memory.acceptance_fixtures.memory_gate_a_projection_provider_fixture import (
    MemoryGateAProjectionProviderFixture,
)
from tests.system.memory.acceptance.memory_gate_a_proof import (
    MemoryGateASelection,
    gate_snapshot_for_selection,
    run_memory_gate_a_phase_one,
    seal_memory_gate_a_provider_artifact,
)
from tests.system.memory.acceptance.memory_gate_a_semantic_host_proof import (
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
