from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path

from branespace.app.runtime.plugins.manifest_io import load_plugin_manifest
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_CONTRACT_DIGEST
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CONTRACT_DIGEST
from branespace.kernel.domain.models.model_inference_contextual import (
    MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from tests.support.plugins.catalog import PLUGIN_SOURCE_ROOTS, conformance_plugin_directory
from tests.support.substrate.home import initialized_home
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT


class FirstPartyProviderRuntimeContractSidecarTests(unittest.TestCase):
    def test_current_snapshots_publish_exact_sidecars_after_a_fresh_process_mount(
        self,
    ) -> None:
        cases = (
            (
                "provider.openai",
                {
                    "model.infer": "default",
                    "model.embed": "embedding",
                    "image.generate": "image_generation",
                    "web.search": "web_search",
                },
            ),
            (
                "provider.ollama",
                {
                    "model.infer": "local",
                    "model.embed": "embedding",
                    "ollama.runtime.inspect": "inspect",
                    "ollama.runtime.setup": "setup",
                },
            ),
        )
        for directory, providers in cases:
            plugin_id = f"ai.branespace.{directory}"
            manifest = load_plugin_manifest(conformance_plugin_directory(directory) / "plugin.json")
            with (
                self.subTest(plugin_id=plugin_id),
                tempfile.TemporaryDirectory() as tmpdir,
                ExitStack() as stack,
            ):
                app_home = initialized_home(Path(tmpdir))
                installed, activated = _install_enable_activate(
                    app_home=app_home,
                    plugin_id=plugin_id,
                )
                runtime = stack.enter_context(
                    load_plugin_runtime_providers(
                        home=app_home,
                        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    )
                )
                self.assertEqual(manifest.id, plugin_id)
                self.assertEqual(
                    {cap.name for cap in manifest.capabilities.provides}, set(providers)
                )
                expected_sidecars = {
                    (
                        f"{plugin_id}.{providers[cap.name]}",
                        cap.name,
                        ref.contract_id,
                        ref.contract_digest,
                    )
                    for cap in manifest.capabilities.provides
                    for ref in cap.contract_references
                }
                self.assertLessEqual(
                    _required_model_sidecars(
                        inference_provider_id=f"{plugin_id}.{providers['model.infer']}",
                        embedding_provider_id=f"{plugin_id}.{providers['model.embed']}",
                    ),
                    expected_sidecars,
                )
                identity = _only_identity(runtime, plugin_id)

                self.assertEqual(installed.version, manifest.version)
                self.assertEqual(activated.manifest_digest, manifest_contract_digest(manifest))
                self.assertEqual(identity.manifest_digest, activated.manifest_digest)
                self.assertEqual(
                    identity.runtime_artifact_revision,
                    activated.runtime_artifact_revision,
                )
                self.assertIsNotNone(identity.runtime_artifact_revision)
                _assert_runtime_sidecars(
                    self,
                    runtime=runtime,
                    plugin_id=plugin_id,
                    identity=identity,
                    expected_sidecars=expected_sidecars,
                )

                fresh = _fresh_process_runtime(
                    app_home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                )
                self.assertEqual(
                    {tuple(item) for item in fresh["sidecars"]},
                    expected_sidecars,
                )
                self.assertEqual(
                    fresh["identities"],
                    [
                        [
                            plugin_id,
                            identity.manifest_digest,
                            identity.runtime_artifact_revision,
                        ]
                    ],
                )


def _install_enable_activate(*, app_home: Path, plugin_id: str):
    installed = install_plugin(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        actor_id="current-snapshot-system-test",
    )
    enable_plugin(
        home=app_home,
        plugin_id=plugin_id,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        actor_id="current-snapshot-system-test",
    )
    activated = activate_plugin(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        actor_id="current-snapshot-system-test",
    )
    if not activated.activated:
        raise AssertionError(f"provider activation failed: {activated.failure_detail}")
    return installed, activated


def _required_model_sidecars(
    *,
    inference_provider_id: str,
    embedding_provider_id: str,
) -> set[tuple[str, str, str, str]]:
    return {
        (
            inference_provider_id,
            "model.infer",
            "model.infer.v1",
            MODEL_INFER_CONTRACT_DIGEST,
        ),
        (
            inference_provider_id,
            "model.infer",
            "model.infer.contextual.v1",
            MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
        ),
        (
            embedding_provider_id,
            "model.embed",
            "model.embed.v1",
            MODEL_EMBED_CONTRACT_DIGEST,
        ),
    }


def _assert_runtime_sidecars(
    testcase: unittest.TestCase,
    *,
    runtime,
    plugin_id: str,
    identity,
    expected_sidecars: set[tuple[str, str, str, str]],
) -> None:
    sidecars = tuple(
        item for item in runtime.provider_contract_sidecars if item.provider_plugin_id == plugin_id
    )
    testcase.assertEqual(
        {
            (
                item.provider_id,
                item.capability_name,
                item.contract_id,
                item.contract_digest,
            )
            for item in sidecars
        },
        expected_sidecars,
    )
    for item in sidecars:
        testcase.assertEqual(item.activated_manifest_digest, identity.manifest_digest)
        testcase.assertEqual(
            item.runtime_artifact_revision,
            identity.runtime_artifact_revision,
        )


def _fresh_process_runtime(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
) -> dict[str, object]:
    script = """
import json
import sys
from pathlib import Path

from branespace.app.services.extensions.runtime import load_plugin_runtime_providers

runtime = load_plugin_runtime_providers(
    home=Path(sys.argv[1]),
    plugin_source_roots=tuple(Path(value) for value in sys.argv[2:]),
)
print(json.dumps({
    "sidecars": [
        [
            item.provider_id,
            item.capability_name,
            item.contract_id,
            item.contract_digest,
        ]
        for item in runtime.provider_contract_sidecars
    ],
    "identities": [
        [
            item.plugin_id,
            item.manifest_digest,
            item.runtime_artifact_revision,
        ]
        for item in runtime.activated_manifest_digests
    ],
}, sort_keys=True))
runtime.close()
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
            str(app_home),
            *(str(root) for root in plugin_source_roots),
        ],
        cwd=PROJECT_ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(completed.stdout)


def _only_identity(runtime, plugin_id: str):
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
