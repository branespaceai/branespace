from __future__ import annotations

import json
import shutil
from pathlib import Path

from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.app.services.memory.operation_authority.authority_commands import (
    grant_memory_observe_authority,
    grant_memory_recall_authority,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObserveParticipant,
    PreparedMemoryRecallParticipant,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID,
)
from tests.support.memory.operations import operation_plans as plan_fixtures
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import initialized_home

_MIGRATION_SQL = """
CREATE TABLE bridge_probe (
    probe_key TEXT PRIMARY KEY NOT NULL,
    probe_value INTEGER NOT NULL
);
""".strip()


def _build_database_fixture(root: Path) -> plan_fixtures._Fixture:
    app_home = initialized_home(root)
    source_root = root / "plugins"
    steward_dir = source_root / "core.memory"
    steward_dir.mkdir(parents=True)
    shutil.copy2(plan_fixtures.CORE_MEMORY_MANIFEST, steward_dir / "plugin.json")
    steward_manifest_path = steward_dir / "plugin.json"
    steward_manifest = json.loads(steward_manifest_path.read_text(encoding="utf-8"))
    if steward_manifest["entrypoints"] != {} or steward_manifest.get("runtime_artifacts", []) != []:
        raise AssertionError("contract steward fixture must remain source-only")
    plan_fixtures._write_caller(source_root)
    logs = (
        plan_fixtures._write_provider(source_root, provider_number=1),
        plan_fixtures._write_provider(source_root, provider_number=2),
    )
    for provider_number in (1, 2):
        plugin_dir = source_root / f"memory_plan_provider_{provider_number}"
        manifest_path = plugin_dir / "plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["migrations"] = ["migrations/001_memory.sql"]
        plan_fixtures._write_json(manifest_path, manifest)
        migration_path = _migration_path_from_source_root(
            source_root,
            provider_number=provider_number,
        )
        migration_path.parent.mkdir(parents=True)
        migration_path.write_text(_MIGRATION_SQL + "\n", encoding="utf-8")
    _install_fixture_plugins(app_home, source_root)
    runtime = load_plugin_runtime_providers(
        home=app_home,
        plugin_source_roots=(source_root,),
    )
    if MEMORY_OBSERVE_CONTRACT_STEWARD_PLUGIN_ID in {
        activation.plugin_id for activation in runtime.activated_manifest_digests
    }:
        raise AssertionError("source-only contract steward acquired lifecycle authority")
    return plan_fixtures._Fixture(
        app_home=app_home,
        source_root=source_root,
        runtime=runtime,
        call_logs=logs,
    )


def _install_fixture_plugins(app_home: Path, source_root: Path) -> None:
    for plugin_id in (
        plan_fixtures.PROVIDER_ONE_PLUGIN_ID,
        plan_fixtures.PROVIDER_TWO_PLUGIN_ID,
        plan_fixtures.CALLER_PLUGIN_ID,
    ):
        install_enable_activate_plugin(app_home, plugin_id, source_root)


def _observe_participant(fixture: plan_fixtures._Fixture):
    return plan_fixtures._prepare_observe_participant(
        fixture,
        plan_fixtures._observe_selection(
            fixture,
            provider_number=1,
            ordinal=3,
        ),
    )


def _recall_participant(fixture: plan_fixtures._Fixture):
    return plan_fixtures._prepare_recall_participant(
        fixture,
        plan_fixtures._recall_selection(
            fixture,
            provider_number=1,
            ordinal=5,
        ),
    )


def _grant_exact_authority(fixture, participant) -> None:
    arguments = {
        "home": fixture.app_home,
        "storage_provider": fixture.runtime._publication_metadata.storage_provider,
        "caller_plugin_id": participant.binding.caller_plugin_id,
        "selection": participant.selection,
        "command_origin": LOCAL_CLI_COMMAND_ORIGIN,
        "plugin_source_roots": (fixture.source_root,),
    }
    if type(participant) is PreparedMemoryObserveParticipant:
        grant_memory_observe_authority(**arguments)
    elif type(participant) is PreparedMemoryRecallParticipant:
        grant_memory_recall_authority(**arguments)
    else:
        raise TypeError("unsupported Memory participant fixture")


def _migration_path_from_source_root(source_root: Path, *, provider_number: int) -> Path:
    return source_root / f"memory_plan_provider_{provider_number}" / "migrations" / "001_memory.sql"
