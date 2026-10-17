"""Mounted Memory provider fixture using the public scoped corpus, never SQL."""

import asyncio
from unittest.mock import patch

from tests.support.memory.providers import plugin as pins

RUNTIME = r"""
import base64
from uuid import uuid4
from branespace.plugin_api.memory.corpus_v1 import MemoryCorpusGeneration, MemoryRetainedItem


def confirm(context, generation):
    space = None if generation is None else generation.vector_space
    context.embedding_generation.confirm_current(
        generation_pin=None if generation is None else generation.generation_pin,
        embedding_provider_id=None if space is None else space.payload['provider_id'],
        embedding_model_id=None if space is None else space.model_id,
        vector_space_schema_id=None if space is None else space.payload['schema_id'],
        vector_space_digest=None if space is None else space.digest,
    )


def resolve_observe_pin(query, context):
    generation = context.provider_database.snapshot().generation
    space = None if generation is None else generation.vector_space
    return {
        'schema_id': 'memory.active_generation_pin.v1',
        'state': 'empty' if generation is None else 'active',
        'generation_pin': None if generation is None else generation.generation_pin,
        'embedding_provider_id': None if space is None else space.payload['provider_id'],
        'embedding_model_id': None if space is None else space.model_id,
        'vector_space_schema_id': None if space is None else space.payload['schema_id'],
        'vector_space_digest': None if space is None else space.digest,
    }

resolve_recall_pin = resolve_observe_pin


def handle_observe(request, context):
    def reserve(view):
        generation = view.snapshot().generation
        confirm(context, generation)
        return generation, view.reserve()
    generation, receipt = context.provider_database.with_transaction(reserve)
    if receipt.disposition == 'declined':
        return {'schema_version': 1, 'disposition': 'declined'}
    if request.text_inputs == ('decline',):
        def decline(view):
            confirm(context, view.snapshot().generation)
            return view.decline()
        context.provider_database.with_transaction(decline)
        return {'schema_version': 1, 'disposition': 'declined'}
    response = context.embed_documents(text_inputs=request.text_inputs)
    def retain(view):
        if view.snapshot().generation != generation:
            raise ValueError('Synthetic fixture generation changed')
        if generation is not None:
            confirm(context, generation)
        target = generation
        if target is None:
            space = response.vector_space
            target = MemoryCorpusGeneration(str(uuid4()), space,
                context.embedding_generation.desired_embedding_settings_revision)
            context.embedding_generation.confirm_established(
                generation_pin=target.generation_pin,
                embedding_provider_id=space.payload['provider_id'],
                embedding_model_id=space.model_id,
                vector_space_schema_id=space.payload['schema_id'],
                vector_space_digest=space.digest,
                desired_embedding_settings_revision=target.desired_settings_revision,
            )
        items = tuple(MemoryRetainedItem(str(uuid4()), 1, text,
            base64.b64decode(row['data'])) for text, row in zip(
            request.text_inputs, response.payload['vectors'], strict=True))
        return view.retain(generation=target, items=items)
    context.provider_database.with_transaction(retain)
    return {'schema_version': 1, 'disposition': 'retained'}


def handle_recall(request, context):
    def read(view):
        generation = view.snapshot().generation
        confirm(context, generation)
        return generation
    context.provider_database.with_transaction(read)
    context.embed_query()
    def candidates(view):
        confirm(context, view.snapshot().generation)
        return view.read_page()
    rows = context.provider_database.with_transaction(candidates)
    return {'schema_version': 1, 'items': [{'text': row.item.proposition} for row in rows]}
"""


def build_fixture(test, root):
    def write_provider(source_root, *, handler_log):
        plugin_dir = source_root / "memory_pin_materialization"
        plugin_dir.mkdir()
        manifest = pins._base_manifest(
            plugin_id=pins.MEMORY_PLUGIN_ID,
            plugin_type="provider",
            entrypoints={"python": "runtime:register"},
            runtime_artifacts=["runtime.py"],
            capabilities={
                "provides": [
                    pins._memory_provision(pins.MEMORY_OBSERVE_CAPABILITY_NAME),
                    pins._memory_provision(pins.MEMORY_RECALL_CAPABILITY_NAME),
                ],
                "requires": [pins.MODEL_EMBED_CAPABILITY_NAME],
                "contract_requirements": [
                    {
                        "name": pins.MODEL_EMBED_CAPABILITY_NAME,
                        "accepts": [pins.embedding_fixtures._contract_reference()],
                    }
                ],
            },
            settings_schema={
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "embedding_target": pins.model_selector_schema(pins.MODEL_EMBED_CAPABILITY_NAME)
                },
                "required": ["embedding_target"],
            },
        )
        pins.embedding_fixtures._write_json(plugin_dir / "plugin.json", manifest)
        registration = pins._memory_runtime_source(handler_log).split("def register(context):", 1)[
            1
        ]
        (plugin_dir / "runtime.py").write_text(RUNTIME + "\ndef register(context):" + registration)

    with patch.object(pins, "_write_memory_provider", side_effect=write_provider):
        fixture = pins._build_fixture(root)
    test.addCleanup(lambda: asyncio.run(fixture.mounted_runtime.stop()))
    test.assertFalse((fixture.app_home / "data" / "plugins").exists())
    return fixture
