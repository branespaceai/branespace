"""Install the unchanged Memory release with deterministic, local test models."""

import asyncio
import json
import os
import shutil
import unittest
from pathlib import Path

from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.management.settings import replace_plugin_settings
from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
from branespace.app.services.models.embedding.authority_commands import (
    grant_model_embedding_authority,
)
from branespace.app.services.models.inference.authority_commands import (
    grant_model_inference_authority,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_RECALL_CONTRACT_DIGEST,
    MEMORY_RECALL_CONTRACT_ID,
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_STRUCTURED_CONTRACT_DIGEST,
    MODEL_INFER_STRUCTURED_CONTRACT_ID,
)
from tests.integration.memory.observation import memory_observe_invocation_runtime as source
from tests.support.models import embedding_provider as embeddings

PLUGIN_ID = "ai.branespace.memory.local_vector"
PROPOSITION = "Synthetic selected-database Memory fact"


def build_fixture(test):
    configured = os.environ.get("BRANESPACE_MEMORY_PLUGIN_SOURCE")
    if not configured:
        raise unittest.SkipTest("Memory plugin source not configured")
    plugin = Path(configured)
    manifest = json.loads((plugin / "plugin.json").read_text())
    if manifest["id"] != PLUGIN_ID:
        raise AssertionError("The actual Memory plugin is required")
    test.home = ensure_home(test.home)
    test.source_root = test.home / "sources"
    test.source_root.mkdir()
    destination = test.source_root / "memory"
    destination.mkdir()
    # Copy the release as declared, without changing its identity, handlers,
    # migrations or contracts. Synthetic models belong to separate fixtures.
    for name in ("plugin.json", *manifest["runtime_artifacts"], *manifest["migrations"]):
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(plugin / name, target)
    source._write_memory_contract_steward(test.source_root)
    embeddings._copy_contract_steward(test.source_root)
    source._write_caller(test.source_root)
    caller_path = test.source_root / "memory_plan_caller" / "plugin.json"
    caller = json.loads(caller_path.read_text())
    caller["capabilities"]["requires"].append("memory.recall")
    caller["capabilities"]["contract_requirements"].append(
        {
            "name": "memory.recall",
            "accepts": [
                {
                    "steward_plugin_id": MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
                    "contract_id": MEMORY_RECALL_CONTRACT_ID,
                    "contract_digest": MEMORY_RECALL_CONTRACT_DIGEST,
                }
            ],
        }
    )
    caller_path.write_text(json.dumps(caller))
    embeddings._write_provider_plugin(
        test.source_root,
        provider_call_log_path=test.home / "embedding-calls.log",
        behavior="valid",
    )
    _write_inference(test.source_root)
    for plugin_id in (
        source.EMBEDDING_PROVIDER_PLUGIN_ID,
        source.MODEL_PROVIDER_PLUGIN_ID,
        PLUGIN_ID,
        source.CALLER_PLUGIN_ID,
    ):
        arguments = dict(
            home=test.home,
            storage_provider=test.provider,
            plugin_id=plugin_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        install_plugin(**arguments, plugin_source_roots=(test.source_root,))
        enable_plugin(**arguments)
        result = activate_plugin(**arguments, plugin_source_roots=(test.source_root,))
        test.assertTrue(result.activated, result)
    test.mounted = load_and_mount_plugin_runtime(
        memory_native_vector_layouts=getattr(test, "native_vector_layouts", None),
        storage_provider=test.provider,
        home=test.home,
        plugin_source_roots=(test.source_root,),
    )
    test.addCleanup(lambda: asyncio.run(test.mounted.stop()))
    with test.provider.session(readonly=True) as session, session.read_snapshot():
        current_settings = session.settings.get(plugin_id=PLUGIN_ID)
    replace_plugin_settings(
        storage_provider=test.provider,
        home=test.home,
        plugin_source_roots=(test.source_root,),
        plugin_id=PLUGIN_ID,
        settings={
            "retention_target": {
                "provider_id": source.MODEL_INFER_PROVIDER_ID,
                "model_id": source.RETENTION_MODEL_ID,
            },
            "embedding_target": {
                "provider_id": source.EMBEDDING_PROVIDER_ID,
                "model_id": source.EMBEDDING_MODEL_ID,
            },
        },
        expected_revision=None if current_settings is None else current_settings.revision,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        runtime_snapshot=test.mounted.loading_result,
    )
    for grant, provider_id, model_id in (
        (
            grant_model_inference_authority,
            source.MODEL_INFER_PROVIDER_ID,
            source.RETENTION_MODEL_ID,
        ),
        (grant_model_embedding_authority, source.EMBEDDING_PROVIDER_ID, source.EMBEDDING_MODEL_ID),
    ):
        grant(
            storage_provider=test.provider,
            home=test.home,
            caller_plugin_id=PLUGIN_ID,
            provider_id=provider_id,
            model_id=model_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=(test.source_root,),
            actor_id="fixture-user",
        )


def _write_inference(source_root):
    directory = source_root / "retention"
    directory.mkdir()
    reference = {
        "steward_plugin_id": "ai.branespace.core.models",
        "contract_id": MODEL_INFER_STRUCTURED_CONTRACT_ID,
        "contract_digest": MODEL_INFER_STRUCTURED_CONTRACT_DIGEST,
    }
    manifest = source._base_manifest(
        plugin_id=source.MODEL_PROVIDER_PLUGIN_ID,
        plugin_type="provider",
        entrypoints={"python": "runtime:register"},
        runtime_artifacts=["runtime.py"],
        capabilities={
            "provides": [
                {"name": "model.infer", "risk_class": "high", "contract_references": [reference]}
            ],
            "requires": [],
        },
    )
    (directory / "plugin.json").write_text(json.dumps(manifest))
    result = json.dumps(
        {"decision": "retain", "propositions": [PROPOSITION]}, sort_keys=True, separators=(",", ":")
    )
    (directory / "runtime.py").write_text(f"""
def handle(request):
    return {{'schema_version': 1, 'outcome': 'complete', 'value_canonical_json': {result!r}}}
def register(context):
    context.provide_capability(provider_id={source.MODEL_INFER_PROVIDER_ID!r},
        capability_name='model.infer', risk_class='high', handler=handle)
    context.declare_provider_contract(provider_id={source.MODEL_INFER_PROVIDER_ID!r},
        **{reference!r})
    context.declare_model_inference_authority(provider_id={source.MODEL_INFER_PROVIDER_ID!r},
        provider_class='deterministic_test', data_egress_class='none', connection_type_id=None)
""")
