from __future__ import annotations

import asyncio
import json
import tempfile
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import branespace.app.services.memory.operation_coordination.plans.currentness as plans_currentness_1
import branespace.app.services.memory.operation_coordination.plans.runtime_evidence as plans_runtime_evidence_2
from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import (
    ProviderContractSidecarResult,
    load_and_mount_plugin_runtime,
    mount_plugin_runtime,
)
from branespace.app.services.memory.provider_databases.queries import (
    _prepare_memory_provider_database,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_CONTRACT_DIGEST,
    MEMORY_OBSERVE_CONTRACT_ID,
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.services.permissions.scoped_grants import (
    ScopedPermissionGrantService,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

CORE_PLUGIN_ROOT = PROJECT_ROOT / "plugins"
OPERATION_BINDING_DIGEST = "sha256:" + ("a" * 64)
_UNRELATED_DIGEST = "sha256:" + ("d" * 64)


@dataclass(frozen=True, slots=True)
class FixtureProvider:
    plugin_id: str
    provider_id: str
    plugin_dir: Path
    marker_path: Path


class MemoryDatabaseFacetFixture:
    def __init__(self, root: Path, *, storage_provider=None) -> None:
        self.root = root
        self.storage_provider = storage_provider
        self._mounted = ExitStack()
        self.app_home = ensure_home(root / ".branespace")
        if storage_provider is None:
            initialize_selected_core(self.app_home)
        self.plugin_root = root / "plugins"
        self.plugin_root.mkdir()
        self.source_roots = (self.plugin_root,)
        steward_dir = self.plugin_root / "core-memory"
        steward_dir.mkdir()
        steward_manifest = json.loads(
            (CORE_PLUGIN_ROOT / "core.memory" / "plugin.json").read_text(encoding="utf-8")
        )
        _write_json(steward_dir / "plugin.json", steward_manifest)

    def add_provider(self, suffix: str) -> FixtureProvider:
        plugin_id = f"ai.branespace.fixture.memory_{suffix}"
        provider_id = f"fixture.memory_{suffix}.observe"
        plugin_dir = self.plugin_root / f"memory-{suffix}"
        plugin_dir.mkdir()
        marker_path = self.root / f"handler-{suffix}-called"
        (plugin_dir / "runtime.py").write_text(
            _runtime_source(
                provider_id=provider_id,
                marker_path=marker_path,
            ),
            encoding="utf-8",
        )
        _write_json(
            plugin_dir / "plugin.json",
            _provider_manifest(plugin_id=plugin_id),
        )
        self._install_enable_activate(plugin_id)
        return FixtureProvider(
            plugin_id=plugin_id,
            provider_id=provider_id,
            plugin_dir=plugin_dir,
            marker_path=marker_path,
        )

    def mount(self):
        mounted = load_and_mount_plugin_runtime(
            home=self.app_home,
            plugin_source_roots=self.source_roots,
            storage_provider=self.storage_provider,
        )
        return self._track(mounted)

    def remount(self, loading_result):
        # The original mount owns storage. Stop all borrowed views before it.
        return self._track(
            mount_plugin_runtime(
                home=self.app_home,
                loading_result=replace(loading_result, _owned_storage=None),
                source_roots=self.source_roots,
            )
        )

    def _track(self, mounted):
        self._mounted.callback(lambda: asyncio.run(mounted.stop()))
        return mounted

    def close(self):
        self._mounted.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def prepare(self, mounted: Any, provider: FixtureProvider):
        return _prepare_memory_provider_database(
            home=self.app_home,
            plugin_source_roots=self.source_roots,
            mounted_runtime=mounted,
            provider_id=provider.provider_id,
            capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
            operation_binding_digest=OPERATION_BINDING_DIGEST,
        )

    def _install_enable_activate(self, plugin_id: str) -> None:
        install_plugin(
            home=self.app_home,
            storage_provider=self.storage_provider,
            plugin_id=plugin_id,
            plugin_source_roots=self.source_roots,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        enable_plugin(
            home=self.app_home,
            storage_provider=self.storage_provider,
            plugin_id=plugin_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        result = activate_plugin(
            home=self.app_home,
            storage_provider=self.storage_provider,
            plugin_id=plugin_id,
            plugin_source_roots=self.source_roots,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        if not result.activated:
            raise AssertionError(result.failure_detail)
        if any((self.app_home / "data" / "plugins").rglob("*.sqlite3")):
            raise AssertionError("Memory fixture activation created a private database")


@contextmanager
def _provider_fixture(suffix: str):
    with (
        tempfile.TemporaryDirectory() as tmpdir,
        MemoryDatabaseFacetFixture(Path(tmpdir)) as fixture,
    ):
        yield fixture, fixture.add_provider(suffix)


@contextmanager
def _mounted_provider(suffix: str):
    with _provider_fixture(suffix) as (fixture, provider):
        yield fixture, fixture.mount(), provider


def _provider_manifest(*, plugin_id: str) -> dict[str, Any]:
    return {
        "id": plugin_id,
        "name": plugin_id,
        "version": "0.1.0",
        "type": "provider",
        "entrypoints": {"python": "runtime:register"},
        "capabilities": {
            "provides": [
                {
                    "name": MEMORY_OBSERVE_CAPABILITY_NAME,
                    "risk_class": "high",
                    "contract_references": [
                        {
                            "steward_plugin_id": (MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID),
                            "contract_id": MEMORY_OBSERVE_CONTRACT_ID,
                            "contract_digest": MEMORY_OBSERVE_CONTRACT_DIGEST,
                        }
                    ],
                }
            ],
            "requires": [],
        },
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "runtime_artifacts": ["runtime.py"],
        "settings_schema": {},
    }


def _drift_memory_contract_package(fixture: MemoryDatabaseFacetFixture) -> None:
    manifest_path = fixture.plugin_root / "core-memory" / "plugin.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["capabilities"]["contracts"][0]["semantic_profile"]["document"] += (
        "\nUnaccepted test drift."
    )
    _write_json(manifest_path, manifest)


def _grant_exact_authority(joined: object, participant: Any) -> None:
    binding = participant.binding
    scope = participant.authority_scope
    app_home = joined.fixture.memory.app_home  # type: ignore[attr-defined]
    with closing(connect_database(database_path(app_home))) as connection:
        service = ScopedPermissionGrantService(
            grants=SQLiteScopedPermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        )
        service.grant(
            caller_plugin_id=binding.caller_plugin_id,
            capability_name=binding.capability_name,
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=scope.schema_id,
            authority_scope_digest=scope.digest,
            authority_scope=scope.payload,
            actor_id=None,
        )


def _exact_route(mounted: Any, provider: FixtureProvider) -> tuple[Any, ...]:
    runtime = mounted.loading_result
    descriptor = next(
        candidate
        for candidate in runtime.active_capabilities.descriptors_for(MEMORY_OBSERVE_CAPABILITY_NAME)
        if candidate.provider_id == provider.provider_id
    )
    activation = next(
        candidate
        for candidate in runtime.activated_manifest_digests
        if candidate.plugin_id == provider.plugin_id
    )
    contract = next(
        candidate
        for candidate in runtime.provider_contract_sidecars
        if candidate.provider_id == provider.provider_id
    )
    load_result = next(
        candidate
        for candidate in runtime.plugin_results
        if candidate.plugin_id == provider.plugin_id
    )
    handler = next(
        candidate
        for candidate in runtime.provider_handlers
        if candidate.provider_id == provider.provider_id
    )
    return descriptor, activation, contract, load_result, handler


def _unrelated_sidecar(selected: ProviderContractSidecarResult) -> ProviderContractSidecarResult:
    return ProviderContractSidecarResult(
        provider_id=selected.provider_id,
        provider_plugin_id=selected.provider_plugin_id,
        capability_name=selected.capability_name,
        activated_manifest_digest=selected.activated_manifest_digest,
        runtime_artifact_revision=selected.runtime_artifact_revision,
        steward_plugin_id=selected.steward_plugin_id,
        contract_id="memory.observe.unrelated.v1",
        contract_digest=_UNRELATED_DIGEST,
    )


def _mount_with_unrelated_sidecar(
    fixture: MemoryDatabaseFacetFixture,
    provider: FixtureProvider,
) -> tuple[Any, tuple[Any, ...]]:
    mounted = fixture.mount()
    route = _exact_route(mounted, provider)
    return _remount_with_sidecars(
        fixture,
        mounted,
        route,
        (route[2], _unrelated_sidecar(route[2])),
    )


def _remount_with_sidecars(
    fixture: MemoryDatabaseFacetFixture,
    mounted: Any,
    route: tuple[Any, ...],
    sidecars: tuple[ProviderContractSidecarResult, ...],
) -> tuple[Any, tuple[Any, ...]]:
    runtime = mounted.loading_result
    selected_load_result = route[3]
    altered_load_result = replace(
        selected_load_result,
        provider_contract_sidecars=sidecars,
    )
    altered_runtime = replace(
        runtime,
        plugin_results=tuple(
            altered_load_result if result is selected_load_result else result
            for result in runtime.plugin_results
        ),
        provider_contract_sidecars=sidecars,
    )
    altered_mounted = fixture.remount(altered_runtime)
    return altered_mounted, (route[0], route[1], route[2], altered_load_result, route[4])


def _profile_currentness(
    fixture: MemoryDatabaseFacetFixture,
    mounted: Any,
    provider: FixtureProvider,
    route: tuple[Any, ...],
    *,
    provider_evidence: Any | None = None,
):
    source = plans_runtime_evidence_2._source_evidence(
        home=fixture.app_home,
        source_roots=plans_runtime_evidence_2._source_roots(fixture.source_roots),
    )
    evidence = provider_evidence
    if evidence is None:
        evidence = plans_runtime_evidence_2._resolve_memory_provider_prebinding_runtime_evidence(
            runtime_snapshot=mounted.loading_result,
            capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
            contract_identity=(
                route[2].steward_plugin_id,
                route[2].contract_id,
                route[2].contract_digest,
            ),
            provider_id=provider.provider_id,
            source=source,
        )
    return plans_currentness_1._capture_memory_provider_runtime_currentness(
        home=fixture.app_home,
        plugin_source_roots=fixture.source_roots,
        runtime_snapshot=mounted.loading_result,
        source=source,
        evidence=evidence,
    )


def _runtime_source(*, provider_id: str, marker_path: Path) -> str:
    return f"""
from pathlib import Path

MARKER = Path({str(marker_path)!r})

def handle(_request, _provider_context):
    MARKER.write_text("called", encoding="utf-8")
    raise AssertionError("Task 7 must not invoke the provider handler")

def register(context):
    context.provide_capability(
        provider_id={provider_id!r},
        capability_name={MEMORY_OBSERVE_CAPABILITY_NAME!r},
        risk_class="high",
        handler=handle,
    )
    context.declare_provider_contract(
        provider_id={provider_id!r},
        steward_plugin_id={MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={MEMORY_OBSERVE_CONTRACT_ID!r},
        contract_digest={MEMORY_OBSERVE_CONTRACT_DIGEST!r},
    )
""".strip()


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def selected_corpus_binding(
    prepared, *, scope_id="synthetic-scope", observation_id="synthetic-observation"
):
    """Capture typed coordinates for the synthetic host preparation, never SQL."""
    from branespace.app.services.memory.provider_databases.corpus_binding import (
        MemoryCorpusOperationBinding,
    )
    from branespace.kernel.ports.memory.corpus import MemoryCorpusOwner, MemoryObservationIdentity

    binding = prepared.binding
    purpose = binding.capability_name.removeprefix("memory.")
    causal = "synthetic-causal"
    observation = (
        MemoryObservationIdentity(observation_id, binding.operation_binding_digest, causal)
        if purpose == "observe"
        else None
    )
    return MemoryCorpusOperationBinding(
        MemoryCorpusOwner(binding.provider_plugin_id, scope_id),
        purpose,
        binding.operation_binding_digest,
        None,
        causal,
        observation,
    )
