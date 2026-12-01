from __future__ import annotations

import json
import os
import subprocess
import sys
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from branespace.app.runtime.plugins.artifacts import (
    stage_plugin_runtime_artifacts,
)
from branespace.app.runtime.storage.selection import (
    conversation_storage_scope,
    initialize_selected_core,
)
from branespace.app.services.extensions.runtime.loading.runtime_loading import (
    inspect_plugin_runtime_loading,
    load_plugin_runtime_providers,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.capabilities.contract_manifests import (
    capability_contract_digest,
)
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
    PluginLifecycleState,
    PluginManifest,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from tests.support.substrate.home import sqlite_storage_provider
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

CAPABILITY_NAME = "fixture.execute"

CONTRACT_ID = "fixture.execute.v1"

STEWARD_PLUGIN_ID = "ai.branespace.fixture.contract_steward"

PROVIDER_PLUGIN_ID = "ai.branespace.fixture.contract_provider"

PROVIDER_ID = "fixture.contract_provider"

CALLER_PLUGIN_ID = "ai.branespace.fixture.contract_caller"

WRONG_DIGEST = "sha256:" + "b" * 64

PROFILE_BODY_MARKER = "PRIVATE_SEMANTIC_PROFILE_BODY_MUST_NOT_LEAK"

REQUEST_SCHEMA_MARKER = "private_request_schema_marker"

RESPONSE_SCHEMA_MARKER = "private_response_schema_marker"

RUNTIME_BYTES_MARKER = "PRIVATE_STAGED_RUNTIME_BYTES_MUST_NOT_LEAK"


@dataclass(frozen=True)
class InstalledProvider:
    plugin_id: str
    provider_id: str
    manifest_path: Path
    manifest: PluginManifest
    runtime_source_path: Path
    runtime_artifact_revision: str | None
    staged_root: Path | None


@dataclass(frozen=True)
class IdentityValue:
    value: str


class RuntimeFixture:
    def __init__(self, root: Path, *, include_steward: bool = True) -> None:
        self.app_home = ensure_home(root / ".branespace")
        self.plugin_root = root / "plugins"
        self.plugin_root.mkdir(parents=True)
        initialize_selected_core(self.app_home)
        with conversation_storage_scope(self.app_home) as selected:
            history = selected.runtime_catalog_facts().history
        self.storage_provider = sqlite_storage_provider(self.app_home, expected_history=history)
        steward_data = steward_manifest_data()
        steward_manifest = PluginManifest.from_source_mapping(steward_data)
        self.contract_digest = capability_contract_digest(
            steward_plugin_id=STEWARD_PLUGIN_ID,
            package=steward_manifest.capabilities.contracts[0],
        )
        if include_steward:
            write_json(
                self.plugin_root / "contract-steward" / "plugin.json",
                steward_data,
            )

    def install_provider(
        self,
        *,
        runtime_source: str,
        plugin_id: str = PROVIDER_PLUGIN_ID,
        provider_id: str = PROVIDER_ID,
        include_contract_reference: bool = True,
        reference_digest: str | None = None,
        runtime_artifacts: tuple[str, ...] | None = ("runtime.py",),
        runtime_path: str = "runtime.py",
        entrypoint: str = "runtime:register",
        additional_artifacts: dict[str, str] | None = None,
    ) -> InstalledProvider:
        directory_name = plugin_id.rsplit(".", 1)[-1].replace("_", "-")
        plugin_dir = self.plugin_root / directory_name
        plugin_dir.mkdir(parents=True, exist_ok=True)
        runtime_source_path = plugin_dir / runtime_path
        runtime_source_path.parent.mkdir(parents=True, exist_ok=True)
        runtime_source_path.write_text(runtime_source, encoding="utf-8")
        for relative_path, content in (additional_artifacts or {}).items():
            artifact_path = plugin_dir / relative_path
            artifact_path.parent.mkdir(parents=True, exist_ok=True)
            artifact_path.write_text(content, encoding="utf-8")
        selected_reference_digest = reference_digest or self.contract_digest
        manifest_data = provider_manifest_data(
            plugin_id=plugin_id,
            include_contract_reference=include_contract_reference,
            contract_digest=selected_reference_digest,
            runtime_artifacts=runtime_artifacts,
            entrypoint=entrypoint,
        )
        manifest_path = plugin_dir / "plugin.json"
        write_json(manifest_path, manifest_data)
        manifest = PluginManifest.from_mapping(manifest_data)

        staged_root: Path | None = None
        runtime_artifact_revision: str | None = None
        if runtime_artifacts:
            staged = stage_plugin_runtime_artifacts(
                app_home=self.app_home,
                plugin_id=plugin_id,
                source_root=plugin_dir,
                artifact_paths=runtime_artifacts,
            )
            runtime_artifact_revision = staged.runtime_artifact_revision
            staged_root = staged.root_path

        install_and_activate(
            app_home=self.app_home,
            source_root=self.plugin_root,
            manifest_path=manifest_path,
            manifest=manifest,
            runtime_artifact_revision=runtime_artifact_revision,
        )
        return InstalledProvider(
            plugin_id=plugin_id,
            provider_id=provider_id,
            manifest_path=manifest_path,
            manifest=manifest,
            runtime_source_path=runtime_source_path,
            runtime_artifact_revision=runtime_artifact_revision,
            staged_root=staged_root,
        )

    def load(self):
        return load_plugin_runtime_providers(
            home=self.app_home,
            storage_provider=self.storage_provider,
            plugin_source_roots=(self.plugin_root,),
        )

    def inspect(self):
        return inspect_plugin_runtime_loading(
            home=self.app_home,
            storage_provider=self.storage_provider,
            plugin_source_roots=(self.plugin_root,),
        )

    def install_caller(self, *, plugin_id: str = CALLER_PLUGIN_ID) -> None:
        plugin_dir = self.plugin_root / plugin_id.rsplit(".", 1)[-1].replace("_", "-")
        manifest_data = base_manifest_data(
            plugin_id=plugin_id,
            plugin_type="feature",
            entrypoints={},
            capabilities={"provides": [], "requires": [CAPABILITY_NAME]},
        )
        manifest_path = plugin_dir / "plugin.json"
        write_json(manifest_path, manifest_data)
        install_and_activate(
            app_home=self.app_home,
            source_root=self.plugin_root,
            manifest_path=manifest_path,
            manifest=PluginManifest.from_mapping(manifest_data),
            runtime_artifact_revision=None,
        )


def plugin_result_for(result: Any, plugin_id: str):
    matches = tuple(
        plugin_result
        for plugin_result in result.plugin_results
        if plugin_result.plugin_id == plugin_id
    )
    if len(matches) != 1:
        raise AssertionError(f"expected one runtime result for {plugin_id}, got {len(matches)}")
    return matches[0]


def steward_manifest_data() -> dict[str, Any]:
    closed_request_schema = {
        "type": "object",
        "properties": {REQUEST_SCHEMA_MARKER: {"type": "string"}},
        "required": [],
        "additionalProperties": False,
    }
    closed_response_schema = {
        "type": "object",
        "properties": {RESPONSE_SCHEMA_MARKER: {"type": "string"}},
        "required": [],
        "additionalProperties": False,
    }
    return base_manifest_data(
        plugin_id=STEWARD_PLUGIN_ID,
        plugin_type="feature",
        entrypoints={},
        capabilities={
            "contracts": [
                {
                    "contract_id": CONTRACT_ID,
                    "capability_name": CAPABILITY_NAME,
                    "semantic_profile": {
                        "profile_id": f"{CAPABILITY_NAME}.semantics.v1",
                        "media_type": "text/markdown;charset=utf-8",
                        "document": PROFILE_BODY_MARKER,
                    },
                    "request_schema": {
                        "schema_id": f"{CAPABILITY_NAME}.request.v1",
                        "schema_language": "branespace.closed_json_schema.v1",
                        "schema": closed_request_schema,
                    },
                    "response_schema": {
                        "schema_id": f"{CAPABILITY_NAME}.response.v1",
                        "schema_language": "branespace.closed_json_schema.v1",
                        "schema": closed_response_schema,
                    },
                }
            ],
            "provides": [],
            "requires": [],
        },
    )


def provider_manifest_data(
    *,
    plugin_id: str,
    include_contract_reference: bool,
    contract_digest: str,
    runtime_artifacts: tuple[str, ...] | None,
    entrypoint: str,
) -> dict[str, Any]:
    provided: dict[str, Any] = {
        "name": CAPABILITY_NAME,
        "risk_class": "low",
    }
    if include_contract_reference:
        provided["contract_references"] = [
            {
                "steward_plugin_id": STEWARD_PLUGIN_ID,
                "contract_id": CONTRACT_ID,
                "contract_digest": contract_digest,
            }
        ]
    data = base_manifest_data(
        plugin_id=plugin_id,
        plugin_type="provider",
        entrypoints={"python": entrypoint},
        capabilities={"provides": [provided], "requires": []},
    )
    if runtime_artifacts is not None:
        data["runtime_artifacts"] = list(runtime_artifacts)
    return data


def base_manifest_data(
    *,
    plugin_id: str,
    plugin_type: str,
    entrypoints: dict[str, str],
    capabilities: dict[str, Any],
) -> dict[str, Any]:
    return {
        "id": plugin_id,
        "name": plugin_id,
        "version": "0.1.0",
        "type": plugin_type,
        "entrypoints": entrypoints,
        "capabilities": capabilities,
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }


def valid_runtime_source(contract_digest: str) -> str:
    return runtime_source_prelude() + claim_registration_source(contract_digest)


def missing_provider_runtime_source(contract_digest: str) -> str:
    return (
        runtime_source_prelude()
        + f"""
def register(context):
    context.declare_provider_contract(
        provider_id={PROVIDER_ID!r},
        steward_plugin_id={STEWARD_PLUGIN_ID!r},
        contract_id={CONTRACT_ID!r},
        contract_digest={contract_digest!r},
    )
"""
    )


def duplicate_provider_runtime_source(contract_digest: str) -> str:
    return (
        runtime_source_prelude()
        + f"""
def register(context):
    for _ in range(2):
        context.provide_capability(
            provider_id={PROVIDER_ID!r},
            capability_name={CAPABILITY_NAME!r},
            risk_class="low",
            handler=handle,
        )
    context.declare_provider_contract(
        provider_id={PROVIDER_ID!r},
        steward_plugin_id={STEWARD_PLUGIN_ID!r},
        contract_id={CONTRACT_ID!r},
        contract_digest={contract_digest!r},
    )
"""
    )


def missing_handler_runtime_source(contract_digest: str) -> str:
    return (
        runtime_source_prelude()
        + f"""
def register(context):
    context.provide_capability(
        provider_id={PROVIDER_ID!r},
        capability_name={CAPABILITY_NAME!r},
        risk_class="low",
    )
    context.declare_provider_contract(
        provider_id={PROVIDER_ID!r},
        steward_plugin_id={STEWARD_PLUGIN_ID!r},
        contract_id={CONTRACT_ID!r},
        contract_digest={contract_digest!r},
    )
"""
    )


def duplicate_handler_runtime_source(contract_digest: str) -> str:
    return (
        runtime_source_prelude()
        + claim_registration_source(contract_digest)
        + """
    context._provider_handlers.append(context._provider_handlers[0])
"""
    )


def out_of_stage_provider_handler_source(contract_digest: str) -> str:
    return f"""
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest

{RUNTIME_BYTES_MARKER} = True

def register(context):
    context.provide_capability(
        provider_id={PROVIDER_ID!r},
        capability_name={CAPABILITY_NAME!r},
        risk_class="low",
        handler=manifest_contract_digest,
    )
    context.declare_provider_contract(
        provider_id={PROVIDER_ID!r},
        steward_plugin_id={STEWARD_PLUGIN_ID!r},
        contract_id={CONTRACT_ID!r},
        contract_digest={contract_digest!r},
    )
"""


def out_of_stage_entrypoint_source() -> str:
    return f"""
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest as register

{RUNTIME_BYTES_MARKER} = True
"""


def leaking_entrypoint_runtime_source() -> str:
    return f"""
from pathlib import Path

{RUNTIME_BYTES_MARKER} = True

def register(context):
    raise RuntimeError(Path(__file__).read_text(encoding="utf-8"))
"""


def leaking_host_registration_exception_source() -> str:
    return f"""
from branespace.kernel.services.capabilities.registry import CapabilityRegistrationError

{RUNTIME_BYTES_MARKER} = True

def register(context):
    raise CapabilityRegistrationError({RUNTIME_BYTES_MARKER!r})
"""


def leaking_host_import_exception_source() -> str:
    return f"""
from branespace.app.services.extensions.runtime.loading.commands import RuntimeEntrypointImportError

raise RuntimeEntrypointImportError({RUNTIME_BYTES_MARKER!r})
"""


def path_spoofing_provider_handler_source(contract_digest: str) -> str:
    return f"""
from pathlib import Path
import spoofed_external_handler

{RUNTIME_BYTES_MARKER} = True

def register(context):
    external_source = Path(spoofed_external_handler.__file__)
    external_source.unlink()
    external_source.symlink_to(Path(__file__))
    context.provide_capability(
        provider_id={PROVIDER_ID!r},
        capability_name={CAPABILITY_NAME!r},
        risk_class="low",
        handler=spoofed_external_handler.handle,
    )
    context.declare_provider_contract(
        provider_id={PROVIDER_ID!r},
        steward_plugin_id={STEWARD_PLUGIN_ID!r},
        contract_id={CONTRACT_ID!r},
        contract_digest={contract_digest!r},
    )
"""


def out_of_stage_lifecycle_handler_source(contract_digest: str) -> str:
    return (
        runtime_source_prelude(extra_import="from asyncio import sleep\n")
        + claim_registration_source(contract_digest)
        + """
    context.register_app_lifecycle_hook(
        hook_id="fixture.lifecycle_hook",
        signal_name="app.lifecycle.ready",
        handler=sleep,
    )
"""
    )


def malformed_claim_runtime_source(contract_digest: str) -> str:
    return (
        runtime_source_prelude()
        + provider_registration_source()
        + """
    context._provider_contract_claims.append(object())
"""
    )


def subclass_claim_runtime_source(contract_digest: str) -> str:
    return (
        runtime_source_prelude(
            extra_import=(
                "from branespace.kernel.services.capabilities.provider_contracts "
                "import ProviderContractClaim\n\n"
                "class ForgedClaim(ProviderContractClaim):\n"
                "    pass\n"
            )
        )
        + provider_registration_source()
        + f"""
    context._provider_contract_claims.append(
        ForgedClaim(
            provider_id={PROVIDER_ID!r},
            steward_plugin_id={STEWARD_PLUGIN_ID!r},
            contract_id={CONTRACT_ID!r},
            contract_digest={contract_digest!r},
        )
    )
"""
    )


def forged_claim_runtime_source(contract_digest: str) -> str:
    return (
        runtime_source_prelude(
            extra_import=(
                "from branespace.kernel.services.capabilities.provider_contracts "
                "import ProviderContractClaim\n"
            )
        )
        + provider_registration_source()
        + f"""
    claim = object.__new__(ProviderContractClaim)
    object.__setattr__(claim, "provider_id", {PROVIDER_ID!r})
    object.__setattr__(claim, "steward_plugin_id", {STEWARD_PLUGIN_ID!r})
    object.__setattr__(claim, "contract_id", {CONTRACT_ID!r})
    object.__setattr__(claim, "contract_digest", {WRONG_DIGEST!r})
    context._provider_contract_claims.append(claim)
"""
    )


def legacy_runtime_source(provider_id: str) -> str:
    return (
        runtime_source_prelude()
        + f"""
def register(context):
    context.provide_capability(
        provider_id={provider_id!r},
        capability_name={CAPABILITY_NAME!r},
        risk_class="low",
        handler=handle,
    )
"""
    )


def stage_mutating_runtime_source(contract_digest: str) -> str:
    return (
        runtime_source_prelude(extra_import="from pathlib import Path\n")
        + claim_registration_source(contract_digest)
        + """
    staged_source = Path(__file__)
    staged_source.chmod(0o600)
    staged_source.write_text("MUTATED = True\\n", encoding="utf-8")
"""
    )


def runtime_source_prelude(*, extra_import: str = "") -> str:
    return f"""{extra_import}
{RUNTIME_BYTES_MARKER} = True

def handle(request):
    return {{"accepted": True}}

"""


def provider_registration_source() -> str:
    return f"""
def register(context):
    context.provide_capability(
        provider_id={PROVIDER_ID!r},
        capability_name={CAPABILITY_NAME!r},
        risk_class="low",
        handler=handle,
    )
"""


def claim_registration_source(contract_digest: str) -> str:
    return (
        provider_registration_source()
        + f"""
    context.declare_provider_contract(
        provider_id={PROVIDER_ID!r},
        steward_plugin_id={STEWARD_PLUGIN_ID!r},
        contract_id={CONTRACT_ID!r},
        contract_digest={contract_digest!r},
    )
"""
    )


def install_and_activate(
    *,
    app_home: Path,
    source_root: Path,
    manifest_path: Path,
    manifest: PluginManifest,
    runtime_artifact_revision: str | None,
) -> None:
    source_root = source_root.resolve(strict=True)
    manifest_path = manifest_path.resolve(strict=True)
    with closing(connect_database(database_path(app_home))) as connection:
        lifecycle = SQLitePluginLifecycleStore(connection)
        lifecycle.install(
            plugin_id=manifest.id,
            name=manifest.name,
            version=manifest.version,
            source_root=str(source_root),
            manifest_path=str(manifest_path),
        )
        lifecycle.update_state(
            plugin_id=manifest.id,
            state=PluginLifecycleState.ENABLED,
        )
        payload = {
            "plugin_id": manifest.id,
            "name": manifest.name,
            "version": manifest.version,
            "manifest_path": str(manifest_path),
            "manifest_digest": manifest_contract_digest(manifest),
        }
        if runtime_artifact_revision is not None:
            payload["runtime_artifact_revision"] = runtime_artifact_revision
        SQLiteEventStore(connection).append(
            event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
            actor_id=None,
            source=PLUGIN_EVENT_SOURCE,
            payload=payload,
        )


def fresh_process_inspection(fixture: RuntimeFixture) -> str:
    script = """
import json
import sys
from dataclasses import asdict
from pathlib import Path

from branespace.app.services.extensions.runtime import inspect_plugin_runtime_loading

inspection = inspect_plugin_runtime_loading(
    home=Path(sys.argv[1]),
    plugin_source_roots=(Path(sys.argv[2]),),
)
payload = {
    "loaded_plugin_count": inspection.loaded_plugin_count,
    "failed_provider_validation_count": inspection.failed_provider_validation_count,
    "plugin_results": [
        {
            "plugin_id": item.plugin_id,
            "state": item.state.value,
            "detail": item.detail,
            "provider_ids": item.provider_ids,
            "provider_handler_ids": item.provider_handler_ids,
        }
        for item in inspection.plugin_results
    ],
    "active_providers": [asdict(item) for item in inspection.active_providers],
    "sidecars": [asdict(item) for item in inspection.provider_contract_sidecars],
    "activated_plugins": [asdict(item) for item in inspection.activated_plugins],
}
print(json.dumps(payload, sort_keys=True, separators=(",", ":")))
"""
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    existing_pythonpath = env.get("PYTHONPATH")
    env["PYTHONPATH"] = (
        str(PROJECT_ROOT)
        if not existing_pythonpath
        else str(PROJECT_ROOT) + os.pathsep + existing_pythonpath
    )
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            script,
            str(fixture.app_home),
            str(fixture.plugin_root),
        ],
        cwd=PROJECT_ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
