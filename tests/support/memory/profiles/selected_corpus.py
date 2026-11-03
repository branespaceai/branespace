"""Real selected-store generations for the profile fanout and Agent fixtures."""

import json
import struct
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.models.embedding.authority_commands import (
    grant_model_embedding_authority,
)
from branespace.app.services.models.embedding.bindings import (
    resolve_model_embedding_operation_binding,
)
from branespace.kernel.ports.memory.corpus import (
    MemoryCorpusGeneration,
    MemoryCorpusOwner,
    MemoryForgetAction,
    MemoryObservationIdentity,
    MemoryRetainedItem,
)
from tests.support.memory.operations import operation_plans
from tests.support.models import embedding_provider as embedding
from tests.support.plugins.lifecycle import install_enable_activate_plugin

SCOPE_ID = "fixture.memory.scope.personal.v1"


def configure_generation_providers(home, source_root):
    """Declare the deterministic embedding dependency before source activation."""
    embedding._copy_contract_steward(source_root)
    embedding._write_provider_plugin(
        source_root, provider_call_log_path=source_root / "embedding.log", behavior="valid"
    )
    install_enable_activate_plugin(home, embedding.FIXTURE_PROVIDER_PLUGIN_ID, source_root)
    for number in (1, 2):
        root = source_root / f"memory_plan_provider_{number}"
        manifest_path = root / "plugin.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["capabilities"]["requires"].append("model.embed")
        manifest["capabilities"].setdefault("contract_requirements", []).append(
            {"name": "model.embed", "accepts": [embedding._contract_reference()]}
        )
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        path = root / "runtime.py"
        source = path.read_text()
        for kind in ("observe", "recall"):
            source += (
                "    context.declare_memory_active_generation_pin_resolver(\n"
                f"        provider_id={operation_plans._provider_id(number, kind)!r},\n"
                "        resolver=resolve_pin,\n"
                "    )\n"
            )
        source += """

def confirm_generation(context, database):
    generation = database.snapshot().generation
    context.embedding_generation.confirm_current(
        generation_pin=generation.generation_pin,
        embedding_provider_id=generation.vector_space.payload["provider_id"],
        embedding_model_id=generation.vector_space.model_id,
        vector_space_schema_id=generation.vector_space.payload["schema_id"],
        vector_space_digest=generation.vector_space.digest,
    )
    return generation


def resolve_pin(query, context):
    generation = context.provider_database.snapshot().generation
    if generation is None:
        raise RuntimeError("Fixture requires an initialized corpus generation")
    return {
        "schema_id": "memory.active_generation_pin.v1",
        "state": "active",
        "generation_pin": generation.generation_pin,
        "embedding_provider_id": generation.vector_space.payload["provider_id"],
        "embedding_model_id": generation.vector_space.model_id,
        "vector_space_schema_id": generation.vector_space.payload["schema_id"],
        "vector_space_digest": generation.vector_space.digest,
    }
"""
        path.write_text(source, encoding="utf-8")


def initialize_generations(fixture):
    """Prepare stable pins with no visible items before profile admission.

    A retained then forgotten setup item exercises the real lifecycle. It gives
    Observe and Recall one stable vector generation without fabricating tables,
    bypassing constraints or weakening pinned-read checks.
    """
    provider = fixture.runtime._publication_metadata.storage_provider
    for number in (1, 2):
        plugin_id = operation_plans._provider_plugin_id(number)
        binding = resolve_model_embedding_operation_binding(
            home=fixture.app_home,
            plugin_source_roots=(fixture.source_root,),
            runtime_snapshot=fixture.runtime,
            caller_plugin_id=plugin_id,
            provider_id=embedding.FIXTURE_PROVIDER_ID,
            model_id=embedding.FIXTURE_MODEL_ID,
        )
        generation = MemoryCorpusGeneration(
            f"fixture.profile.generation.{number}", binding.vector_space, "fixture.settings.v1"
        )
        memory_id = str(uuid4())
        owner = MemoryCorpusOwner(plugin_id, SCOPE_ID)
        with provider.session() as session, session.transaction() as scope:
            _retain(session.memory_corpus, owner, generation, memory_id, "setup item", scope)
            session.memory_corpus.record_forget(
                owner=owner,
                action=MemoryForgetAction(str(uuid4()), memory_id, 1),
                outcome="forgotten",
                scope=scope,
            )
        if read_items(fixture.app_home, plugin_id):
            raise AssertionError("Fixture setup item remained visible")
        grant_model_embedding_authority(
            home=fixture.app_home,
            plugin_source_roots=(fixture.source_root,),
            storage_provider=provider,
            caller_plugin_id=plugin_id,
            provider_id=embedding.FIXTURE_PROVIDER_ID,
            model_id=embedding.FIXTURE_MODEL_ID,
            command_origin="local.cli",
        )


def seed_item(home, plugin_id, text):
    owner = MemoryCorpusOwner(plugin_id, SCOPE_ID)
    with (
        select_core_storage(home) as selected,
        selected.conversation_storage().session() as session,
        session.transaction() as scope,
    ):
        generation = session.memory_corpus.snapshot(owner=owner).generation
        if generation is None:
            raise AssertionError("Fixture corpus has no prepared generation")
        _retain(session.memory_corpus, owner, generation, str(uuid4()), text, scope)


def _retain(store, owner, generation, memory_id, text, scope):
    current = store.snapshot(owner=owner).generation
    expected_pin = None if current is None else current.generation_pin
    observation = MemoryObservationIdentity(str(uuid4()), "sha256:" + "a" * 64, str(uuid4()))
    store.reserve(
        owner=owner, observation=observation, expected_generation_pin=expected_pin, scope=scope
    )
    store.retain(
        owner=owner,
        observation=observation,
        expected_generation_pin=expected_pin,
        generation=generation,
        items=(MemoryRetainedItem(memory_id, 1, text, struct.pack("<ffff", 1, 0, 0, 0)),),
        scope=scope,
    )


def read_items(home, plugin_id):
    if (home / "data" / "plugins").exists():
        raise AssertionError("Profile fixture created a private database")
    with (
        select_core_storage(home) as selected,
        selected.conversation_storage().session(readonly=True) as session,
        session.read_snapshot(),
    ):
        return tuple(
            sorted(
                item.proposition for item in session.memory_corpus.query_items(plugin_id=plugin_id)
            )
        )
