"""Selected-store corpus setup for the real sequential Memory fixtures."""

import struct
from uuid import uuid4

from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.models.embedding.authority_commands import (
    grant_model_embedding_authority,
)
from branespace.app.services.models.embedding.bindings import (
    resolve_model_embedding_operation_binding,
)
from branespace.kernel.ports.memory.corpus import (
    MemoryCorpusGeneration,
    MemoryCorpusOwner,
    MemoryObservationIdentity,
    MemoryRetainedItem,
)
from tests.support.memory.operations.operation_plans import PROVIDER_ONE_PLUGIN_ID, _provider_id
from tests.support.models import embedding_provider as embedding


def configure_recall_corpus(source_root):
    path = source_root / "memory_plan_provider_1" / "runtime.py"
    source = path.read_text()
    old_read = """    rows = context.provider_database.with_transaction(
        lambda database: database.read_page()
    )"""
    new_read = """    context.provider_database.with_transaction(
        lambda database: confirm_generation(context, database)
    )
    context.embed_query()

    def read(database):
        confirm_generation(context, database)
        return database.read_page()
    rows = context.provider_database.with_transaction(read)"""
    if source.count(old_read) != 1:
        raise AssertionError("Selected Recall fixture body changed")
    source = source.replace(old_read, new_read)
    source = source.replace(
        "    def decline(database):\n",
        "    def decline(database):\n        confirm_generation(context, database)\n",
    )
    for kind in ("observe", "recall"):
        source += (
            "    context.declare_memory_active_generation_pin_resolver(\n"
            f"        provider_id={_provider_id(1, kind)!r}, resolver=resolve_pin,\n"
            "    )\n"
        )
    source += """

def generation_fields(generation):
    return {
        "generation_pin": generation.generation_pin,
        "embedding_provider_id": generation.vector_space.payload["provider_id"],
        "embedding_model_id": generation.vector_space.model_id,
        "vector_space_schema_id": generation.vector_space.payload["schema_id"],
        "vector_space_digest": generation.vector_space.digest,
    }


def confirm_generation(context, database):
    context.embedding_generation.confirm_current(**generation_fields(database.snapshot().generation))


def resolve_pin(query, context):
    generation = context.provider_database.snapshot().generation
    return {
        "schema_id": "memory.active_generation_pin.v1",
        "state": "active",
        **generation_fields(generation),
    }
"""
    path.write_text(source, encoding="utf-8")


def seed_recall_corpus(fixture, scope_id, items):
    provider = runtime_storage_provider(fixture.app_home, fixture.runtime)
    binding = resolve_model_embedding_operation_binding(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        runtime_snapshot=fixture.runtime,
        caller_plugin_id=PROVIDER_ONE_PLUGIN_ID,
        provider_id=embedding.FIXTURE_PROVIDER_ID,
        model_id=embedding.FIXTURE_MODEL_ID,
        storage_provider=provider,
    )
    owner = MemoryCorpusOwner(PROVIDER_ONE_PLUGIN_ID, scope_id)
    generation = MemoryCorpusGeneration(
        "fixture.sequential.generation.v1", binding.vector_space, "fixture.settings.v1"
    )
    observation = MemoryObservationIdentity(str(uuid4()), "sha256:" + "a" * 64, str(uuid4()))
    with provider.session() as session, session.transaction() as scope:
        session.memory_corpus.reserve(
            owner=owner, observation=observation, expected_generation_pin=None, scope=scope
        )
        session.memory_corpus.retain(
            owner=owner,
            observation=observation,
            expected_generation_pin=None,
            generation=generation,
            items=tuple(
                MemoryRetainedItem(str(uuid4()), 1, text, struct.pack("<ffff", 1, 0, 0, 0))
                for text in items
            ),
            scope=scope,
        )
    grant_model_embedding_authority(
        home=fixture.app_home,
        storage_provider=provider,
        plugin_source_roots=(fixture.source_root,),
        caller_plugin_id=PROVIDER_ONE_PLUGIN_ID,
        provider_id=embedding.FIXTURE_PROVIDER_ID,
        model_id=embedding.FIXTURE_MODEL_ID,
        command_origin="local.cli",
    )
