"""Catalog snapshots against actual staged, activated and mounted fixture plugins."""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
import unittest
from dataclasses import replace as replace
from pathlib import Path

from branespace.app.runtime.plugins.artifacts import stage_plugin_runtime_artifacts
from branespace.app.runtime.storage.selection import (
    close_selected_storage,
    initialize_selected_core,
)
from branespace.app.services.agents.tools.preparation import options as tool_options  # noqa: F401
from branespace.app.services.agents.tools.preparation.options import (
    FunctionToolOptionsCatalog,
    FunctionToolOptionsConflict,
    FunctionToolOptionsUnavailable,
)
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CONTRACT_DIGEST
from branespace.kernel.domain.models.model_inference_tools import (
    MODEL_INFER_CONTEXTUAL_TOOLS_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_TOOLS_V4_CONTRACT_DIGEST,
    MODEL_INFER_TOOLS_CONTRACT_DIGEST,
)
from tests.integration.agents.function_tools.profiles.test_saved_presets import ORIGIN as ORIGIN
from tests.integration.agents.function_tools.profiles.test_saved_presets import PRESET as PRESET
from tests.integration.agents.function_tools.profiles.test_saved_presets import TIME as TIME
from tests.integration.agents.function_tools.profiles.test_saved_presets import document as document
from tests.integration.extensions.runtime_agents.test_function_tool_contributions import (
    PROJECTION,
    PROVIDER,
    PROVIDER_PLUGIN,
    STEWARD,
    declaration,
    manifest_data,
    provider_declarations,
)
from tests.support.extensions.contract_sidecars import base_manifest_data, install_and_activate
from tools.repository.repository_paths import REPOSITORY_ROOT

MODEL_PLUGIN = "ai.branespace.fixture.tool_model"
MODEL_PROVIDER = MODEL_PLUGIN + ".default"
MODEL_ID = "fixture.tools"
QUERY = {
    "model_provider_id": MODEL_PROVIDER,
    "model_id": MODEL_ID,
    "model_contract_id": "model.infer.tools.v1",
}


def _install(root, home, plugin_id, manifest, source, *, extra_files=None):
    folder = root / plugin_id
    folder.mkdir(parents=True)
    (folder / "runtime.py").write_text(source)
    for name, content in (extra_files or {}).items():
        (folder / name).write_text(content)
    path = folder / "plugin.json"
    path.write_text(json.dumps(manifest))
    stage = stage_plugin_runtime_artifacts(
        app_home=home,
        plugin_id=plugin_id,
        source_root=folder,
        artifact_paths=("runtime.py", *(extra_files or {})),
    )
    install_and_activate(
        app_home=home,
        source_root=root,
        manifest_path=path,
        manifest=PluginManifest.from_mapping(manifest),
        runtime_artifact_revision=stage.runtime_artifact_revision,
    )


class FunctionToolOptionsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name).resolve()
        self.home = ensure_home(self.directory / "home")
        from tests.support.substrate.sqlserver import restore_fixture_runtime_artifact_acls

        self.addCleanup(restore_fixture_runtime_artifact_acls, self.home)
        initialize_selected_core(self.home)
        self.root = self.directory / "plugins"
        shutil.copytree(REPOSITORY_ROOT / "plugins" / "core.models", self.root / "core.models")
        family, policy, projection = provider_declarations()
        tool_handler_source = getattr(
            self,
            "tool_handler_source",
            (
                "def handle(request):\n"
                '    raise AssertionError("Catalogs must never invoke a tool.")'
            ),
        )
        _install(
            self.root,
            self.home,
            STEWARD,
            manifest_data(STEWARD, steward=True),
            f"""
from branespace.plugin_api.runtime.agent_tool_contributions_v1 import AgentToolContractFamily
def register(context):
    context.declare_agent_tool_contract(family=AgentToolContractFamily.from_declaration(
        {declaration()!r}, steward_plugin_id={STEWARD!r}))
""",
        )
        _install(
            self.root,
            self.home,
            PROVIDER_PLUGIN,
            manifest_data(PROVIDER_PLUGIN),
            f"""
{tool_handler_source}
def register(context):
    context.provide_capability(provider_id={PROVIDER!r}, capability_name="document.read",
        risk_class="low", handler=handle)
    context.declare_provider_contract(provider_id={PROVIDER!r}, steward_plugin_id={STEWARD!r},
        contract_id="document.read.v1", contract_digest={family.policy.payload["contract_digest"]!r})
    context.declare_agent_tool_policy(declaration={policy!r})
    context.declare_agent_tool_projection(declaration={projection!r})
    context.declare_agent_tool_projection(declaration={dict(projection, projection_id=PROJECTION + "_second")!r})
""",
        )
        model_contracts = {
            "model.infer.v1": MODEL_INFER_CONTRACT_DIGEST,
            "model.infer.tools.v1": MODEL_INFER_TOOLS_CONTRACT_DIGEST,
            "model.infer.contextual_tools.v1": MODEL_INFER_CONTEXTUAL_TOOLS_CONTRACT_DIGEST,
            "model.infer.contextual_tools.v2": MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_DIGEST,
            "model.infer.contextual_tools.v3": MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_DIGEST,
            "model.infer.contextual_tools.v4": MODEL_INFER_CONTEXTUAL_TOOLS_V4_CONTRACT_DIGEST,
        }
        refs = [
            {
                "steward_plugin_id": "ai.branespace.core.models",
                "contract_id": contract_id,
                "contract_digest": digest,
            }
            for contract_id, digest in model_contracts.items()
        ]
        model_manifest = base_manifest_data(
            plugin_id=MODEL_PLUGIN,
            plugin_type="model_provider",
            entrypoints={"python": "runtime:register"},
            capabilities={
                "provides": [
                    {"name": "model.infer", "risk_class": "high", "contract_references": refs}
                ],
                "requires": [],
            },
        )
        model_manifest["runtime_artifacts"] = ["runtime.py"]
        self.unavailable = self.directory / "model-unavailable"
        model_handler_source = getattr(
            self,
            "model_handler_source",
            (
                "def handle(request, context):\n"
                '    raise AssertionError("Catalogs must never invoke a model.")'
            ),
        )
        _install(
            self.root,
            self.home,
            MODEL_PLUGIN,
            model_manifest,
            f"""
from pathlib import Path
from branespace.plugin_api.runtime.agent_tool_contributions_v1 import ModelToolContractCompatibility
{model_handler_source}
def options(query, context):
    return {{"schema_id": "model.provider_options.v1", "provider_id": {MODEL_PROVIDER!r},
        "capability_name": "model.infer", "options": [{{"model_id": {MODEL_ID!r},
        "availability": "unavailable" if Path({str(self.unavailable)!r}).exists() else "available",
        "resolved_target": None}}]}}
def register(context):
    context.provide_capability(provider_id={MODEL_PROVIDER!r}, capability_name="model.infer",
        risk_class="high", handler=handle)
    for reference in {refs!r}:
        context.declare_provider_contract(provider_id={MODEL_PROVIDER!r}, **reference)
    context.declare_model_inference_authority(provider_id={MODEL_PROVIDER!r}, provider_class="deterministic_test",
        data_egress_class="none", connection_type_id=None)
    context.declare_model_provider_options(provider_id={MODEL_PROVIDER!r}, resolver=options)
    for reference in {refs[1:]!r}:
        context.declare_model_tool_contract_compatibility(facet=ModelToolContractCompatibility({{
            "schema_id": "model.infer.tool_contract_compatibility.v1", "schema_version": 1,
            "provider_id": {MODEL_PROVIDER!r}, "model_id": {MODEL_ID!r},
            "contract_steward_plugin_id": reference["steward_plugin_id"],
            "contract_id": reference["contract_id"], "contract_digest": reference["contract_digest"]}}))
""",
        )
        runtime = load_plugin_runtime_providers(home=self.home, plugin_source_roots=(self.root,))
        try:
            self.assertEqual(
                {
                    item.plugin_id: item.state
                    for item in runtime.plugin_results
                    if item.plugin_id != "ai.branespace.core.models"
                },
                {STEWARD: "loaded", PROVIDER_PLUGIN: "loaded", MODEL_PLUGIN: "loaded"},
            )
            self.mounted = mount_plugin_runtime(
                home=self.home, source_roots=(self.root,), loading_result=runtime
            )
        except BaseException as error:
            close_selected_storage(runtime, error=error)
            raise
        # Other fixtures stop this mount and replace it before cleanup.
        self.addCleanup(lambda: asyncio.run(self.mounted.stop()))
        self.now = 100.0
        self.catalog = FunctionToolOptionsCatalog(
            home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=self.mounted,
            monotonic=lambda: self.now,
        )
        self.addCleanup(self.catalog.close)

    def resolve(self, snapshot, ids, **values):
        return self.catalog.resolve(
            tool_options_snapshot_id=snapshot.tool_options_snapshot_id,
            binding_ids=ids,
            **(QUERY | values),
        )

    def test_model_unavailability_and_unclaimed_model_cannot_resolve_a_snapshot(self):
        snapshot = self.catalog.issue(**QUERY)
        self.unavailable.touch()
        with self.assertRaises(FunctionToolOptionsUnavailable):
            self.resolve(snapshot, [snapshot.options[0].binding_id])
        self.unavailable.unlink()
        with self.assertRaises(FunctionToolOptionsConflict):
            self.resolve(snapshot, [])
        with self.assertRaises(FunctionToolOptionsUnavailable):
            self.catalog.issue(**(QUERY | {"model_id": "fixture.tools.guessed"}))
