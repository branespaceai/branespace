"""Real Memory and relevance coexistence in one disposable selected-store home."""

import asyncio
import json
import shutil
import unittest
from uuid import uuid4

from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.management.settings import (
    get_plugin_settings,
    replace_plugin_settings,
)
from branespace.app.services.models.embedding.authority_commands import (
    grant_model_embedding_authority,
)
from branespace.app.services.models.inference.authority_commands import (
    grant_model_inference_authority,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_RECALL_CONTRACT_DIGEST,
    MEMORY_RECALL_CONTRACT_ID,
    MEMORY_RECALL_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.ports.memory.corpus import MemoryCorpusOwner
from tests.integration.memory.provider_database.test_selected_actual_plugin import (
    InstalledMemoryContract,
)
from tests.support.memory.providers import installed


class _InstalledMemoryProbe(InstalledMemoryContract, unittest.TestCase):
    """Reuse exact runtime/grant requests; the caller owns the shared instance."""


def rehearse_memory(*, home, catalog, plugin_root, storage, client, mount, session_id, fixture):
    _install_memory(home=home, catalog=catalog, plugin_root=plugin_root, storage=storage)
    _configure_memory(home=home, catalog=catalog, storage=storage)
    return _exercise_memory(
        home=home,
        catalog=catalog,
        storage=storage,
        client=client,
        mount=mount,
        session_id=session_id,
        fixture=fixture,
    )


def _install_memory(*, home, catalog, plugin_root, storage):
    plugin = plugin_root / "memory"
    manifest = json.loads((plugin / "plugin.json").read_text())
    assert manifest["id"] == installed.PLUGIN_ID and not manifest["migrations"]
    destination = catalog / "memory"
    destination.mkdir()
    for name in ("plugin.json", *manifest["runtime_artifacts"]):
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(plugin / name, target)
    installed._write_inference(catalog)
    installed.source._write_caller(catalog)
    caller_path = catalog / "memory_plan_caller" / "plugin.json"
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
    for plugin_id in (
        installed.source.MODEL_PROVIDER_PLUGIN_ID,
        installed.PLUGIN_ID,
        installed.source.CALLER_PLUGIN_ID,
    ):
        arguments = dict(
            home=home,
            storage_provider=storage,
            plugin_id=plugin_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        install_plugin(**arguments, plugin_source_roots=(catalog,))
        enable_plugin(**arguments)
        result = activate_plugin(**arguments, plugin_source_roots=(catalog,))
        assert result.activated, result.failure_code


def _configure_memory(*, home, catalog, storage):
    target = get_plugin_settings(
        home=home, plugin_id="ai.branespace.relevance.local_vector", storage_provider=storage
    ).snapshot.settings["embedding_target"]
    with storage.session(readonly=True) as session, session.read_snapshot():
        current = session.settings.get(plugin_id=installed.PLUGIN_ID)
    replace_plugin_settings(
        storage_provider=storage,
        home=home,
        plugin_source_roots=(catalog,),
        plugin_id=installed.PLUGIN_ID,
        expected_revision=None if current is None else current.revision,
        settings={
            "retention_target": {
                "provider_id": installed.source.MODEL_INFER_PROVIDER_ID,
                "model_id": installed.source.RETENTION_MODEL_ID,
            },
            "embedding_target": dict(target),
        },
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    for grant, provider_id, model_id in (
        (
            grant_model_inference_authority,
            installed.source.MODEL_INFER_PROVIDER_ID,
            installed.source.RETENTION_MODEL_ID,
        ),
        (
            grant_model_embedding_authority,
            target["provider_id"],
            target["model_id"],
        ),
    ):
        grant(
            storage_provider=storage,
            home=home,
            caller_plugin_id=installed.PLUGIN_ID,
            provider_id=provider_id,
            model_id=model_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=(catalog,),
            actor_id="disposable-rehearsal",
        )


def _exercise_memory(*, home, catalog, storage, client, mount, session_id, fixture):
    asyncio.run(client.app.state.plugin_runtime.stop())
    client.close()
    client, maintenance = mount()
    probe = _InstalledMemoryProbe()
    probe.home, probe.provider, probe.source_root = home, storage, catalog
    probe.mounted = client.app.state.plugin_runtime
    probe.owner = MemoryCorpusOwner(installed.PLUGIN_ID, "fixture.combined.memory.v1")
    probe.private = home / "data" / "plugins" / installed.PLUGIN_ID / "plugin.sqlite3"

    def request(path, body):
        response = client.post(path, json=body)
        assert response.status_code == 200, (path, response.status_code, response.text)
        return response.json()

    query_body = {"focus_session_id": session_id, "max_results": 24}
    before_search = request("/api/v1/relevance-federations/query", query_body)
    assert before_search["results"]
    calls = fixture.provider_call_count
    observe = probe.materialize("observe")
    denied, envelope = probe.invoke(observe, "observe")
    assert denied.invocation_state == "authority_denied", denied
    with storage.session(readonly=True) as session, session.read_snapshot():
        assert (
            session.memory_corpus.read_receipt(
                owner=probe.owner, observation_id=envelope.observation_id
            )
            is None
        )
    assert fixture.provider_call_count == calls
    probe.grant(observe, "observe")
    observed, envelope = probe.invoke(probe.materialize("observe"), "observe")
    assert observed.invocation_state == "succeeded", observed
    assert observed.response.payload["disposition"] == "retained"
    with storage.session(readonly=True) as session, session.read_snapshot():
        receipt = session.memory_corpus.read_receipt(
            owner=probe.owner, observation_id=envelope.observation_id
        )
        assert [item.proposition for item in receipt.items] == [installed.PROPOSITION]
    probe.assert_no_sidecar()
    calls = fixture.provider_call_count
    asyncio.run(client.app.state.plugin_runtime.stop())
    client.close()
    client, maintenance = mount()
    probe.mounted = client.app.state.plugin_runtime
    assert fixture.provider_call_count == calls, "Restart must not re-embed Memory"
    listed = request("/api/v1/memory/items/query", {"limit": 25})
    assert [item["text"] for item in listed["items"]] == [installed.PROPOSITION]
    recall = probe.materialize("recall")
    probe.grant(recall, "recall")
    recalled = probe.invoke(recall, "recall")
    assert recalled.invocation_state == "succeeded", recalled
    assert [item["text"] for item in recalled.response.payload["items"]] == [installed.PROPOSITION]
    item = receipt.items[0]
    forget = dict(
        action_id=str(uuid4()),
        memory_id=item.memory_id,
        memory_scope_id=probe.owner.memory_scope_id,
        expected_revision=item.revision,
    )
    for _ in range(2):
        assert request("/api/v1/memory/items/forget", forget)["outcome"] == "forgotten"
    assert request("/api/v1/memory/items/query", {"limit": 25})["items"] == []
    recalled = probe.invoke(probe.materialize("recall"), "recall")
    assert recalled.invocation_state == "succeeded", recalled
    assert recalled.response.payload["items"] == []
    after_search = request("/api/v1/relevance-federations/query", query_body)
    assert after_search["results"] == before_search["results"]
    probe.assert_no_sidecar()
    assert not any(path.is_file() for path in (home / "objects").rglob("*"))
    print(
        "PASS Memory retention, restart, recall and HTTP forgetting share the selected "
        "database with unchanged conversation search and no structured-content files",
        flush=True,
    )
    return client, maintenance
