from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from branespace.app.services.plugin_management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.plugin_runtime import load_plugin_runtime_providers
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import initialize_database
from branespace.kernel.domain.extensions.plugins import PluginLifecycleState
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tools.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

PLUGIN_ROOT = PROJECT_ROOT / "plugins"
MODEL_CONTRACT_DIGEST = "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391"


class FirstPartyProviderRuntimeContractSidecarTests(unittest.TestCase):
    def test_openai_and_ollama_release_rollover_republishes_exact_sidecars(self) -> None:
        cases = (
            (
                "provider.openai",
                "ai.branespace.provider.openai",
                "ai.branespace.provider.openai.default",
                (
                    "ai.branespace.provider.openai.default",
                    "ai.branespace.provider.openai.embedding",
                ),
                "0.1.6",
            ),
            (
                "provider.ollama",
                "ai.branespace.provider.ollama",
                "ai.branespace.provider.ollama.local",
                (
                    "ai.branespace.provider.ollama.local",
                    "ai.branespace.provider.ollama.embedding",
                ),
                "0.1.9",
            ),
        )
        for directory_name, plugin_id, provider_id, provider_ids, current_version in cases:
            with self.subTest(plugin_id=plugin_id), tempfile.TemporaryDirectory() as tmpdir:
                root = Path(tmpdir)
                app_home = ensure_home(root / ".branespace")
                initialize_database(app_home)
                source_root = root / "plugins"
                copy_provider_release(
                    source_root=source_root,
                    directory_name=directory_name,
                    version="0.1.1",
                    legacy=True,
                )

                install_enable_activate(
                    app_home=app_home,
                    plugin_id=plugin_id,
                    source_root=source_root,
                )
                old_runtime = load_plugin_runtime_providers(
                    home=app_home,
                    plugin_source_roots=(source_root,),
                )
                old_identity = only_identity(old_runtime, plugin_id)
                self.assertEqual(old_runtime.provider_contract_sidecars, ())
                self.assertIsNone(old_identity.runtime_artifact_revision)

                copy_provider_release(
                    source_root=source_root,
                    directory_name=directory_name,
                    version=current_version,
                    legacy=False,
                )

                replacement = install_plugin(
                    home=app_home,
                    plugin_id=plugin_id,
                    plugin_source_roots=(source_root,),
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    actor_id="test-user",
                )
                self.assertTrue(replacement.release_replaced)
                self.assertEqual(replacement.state, PluginLifecycleState.INSTALLED.value)
                inactive_runtime = load_plugin_runtime_providers(
                    home=app_home,
                    plugin_source_roots=(source_root,),
                )
                self.assertEqual(inactive_runtime.provider_contract_sidecars, ())
                self.assertNotIn(
                    provider_id,
                    tuple(
                        descriptor.provider_id
                        for descriptor in inactive_runtime.active_capabilities.descriptors()
                    ),
                )

                enable_plugin(
                    home=app_home,
                    plugin_id=plugin_id,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    actor_id="test-user",
                )
                new_activation = activate_plugin(
                    home=app_home,
                    plugin_id=plugin_id,
                    plugin_source_roots=(source_root,),
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    actor_id="test-user",
                )
                self.assertTrue(new_activation.activated)
                self.assertFalse(new_activation.already_activated)
                new_runtime = load_plugin_runtime_providers(
                    home=app_home,
                    plugin_source_roots=(source_root,),
                )
                new_sidecar = only_sidecar(new_runtime, provider_id)
                new_identity = only_identity(new_runtime, plugin_id)

                self.assertEqual(new_sidecar.contract_digest, MODEL_CONTRACT_DIGEST)
                self.assertEqual(
                    new_sidecar.runtime_artifact_revision, new_identity.runtime_artifact_revision
                )
                self.assertEqual(
                    new_sidecar.activated_manifest_digest, new_identity.manifest_digest
                )
                self.assertNotEqual(old_identity.manifest_digest, new_identity.manifest_digest)
                self.assertEqual(new_identity.manifest_digest, new_activation.manifest_digest)
                fresh = fresh_process_runtime(app_home=app_home, source_root=source_root)
                self.assertEqual(set(fresh["provider_ids"]), set(provider_ids))
                self.assertEqual(set(fresh["sidecars"]), set(provider_ids))
                self.assertEqual(
                    fresh["runtime_artifact_revisions"],
                    [new_identity.runtime_artifact_revision],
                )


def copy_provider_release(
    *,
    source_root: Path,
    directory_name: str,
    version: str,
    legacy: bool,
) -> None:
    shutil.copytree(
        PLUGIN_ROOT / "core.models",
        source_root / "core.models",
        dirs_exist_ok=True,
    )
    destination = source_root / directory_name
    if destination.exists():
        shutil.rmtree(destination)
    shutil.copytree(PLUGIN_ROOT / directory_name, destination)
    manifest_path = destination / "plugin.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["version"] = version
    if legacy:
        manifest.pop("runtime_artifacts", None)
        runtime_path = next(destination.glob("*_provider.py"))
        source = runtime_path.read_text(encoding="utf-8")
        declaration_start = source.index("    context.declare_provider_contract(")
        next_declaration = source.index(
            "    context.declare_model_inference_authority(",
            declaration_start,
        )
        runtime_path.write_text(
            source[:declaration_start] + source[next_declaration:],
            encoding="utf-8",
        )
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def fresh_process_runtime(*, app_home: Path, source_root: Path) -> dict[str, object]:
    script = """
import json
import sys
from pathlib import Path

from branespace.app.services.plugin_runtime import load_plugin_runtime_providers

runtime = load_plugin_runtime_providers(
    home=Path(sys.argv[1]),
    plugin_source_roots=(Path(sys.argv[2]),),
)
print(json.dumps({
    "provider_ids": [item.provider_id for item in runtime.active_capabilities.descriptors()],
    "sidecars": [item.provider_id for item in runtime.provider_contract_sidecars],
    "runtime_artifact_revisions": [
        item.runtime_artifact_revision
        for item in runtime.activated_manifest_digests
        if item.runtime_artifact_revision is not None
    ],
}, sort_keys=True))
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
        [sys.executable, "-c", script, str(app_home), str(source_root)],
        cwd=PROJECT_ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(completed.stdout)


def install_enable_activate(*, app_home: Path, plugin_id: str, source_root: Path) -> None:
    install_plugin(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=(source_root,),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        actor_id="test-user",
    )
    enable_plugin(
        home=app_home,
        plugin_id=plugin_id,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        actor_id="test-user",
    )
    result = activate_plugin(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=(source_root,),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        actor_id="test-user",
    )
    if not result.activated:
        raise AssertionError(f"provider activation failed: {result.failure_detail}")


def only_sidecar(runtime, provider_id: str):
    matches = tuple(
        sidecar
        for sidecar in runtime.provider_contract_sidecars
        if sidecar.provider_id == provider_id
    )
    if len(matches) != 1:
        raise AssertionError(f"expected one sidecar for {provider_id}, got {len(matches)}")
    return matches[0]


def only_identity(runtime, plugin_id: str):
    matches = tuple(
        identity
        for identity in runtime.activated_manifest_digests
        if identity.plugin_id == plugin_id
    )
    if len(matches) != 1:
        raise AssertionError(f"expected one identity for {plugin_id}, got {len(matches)}")
    return matches[0]


if __name__ == "__main__":
    unittest.main()
