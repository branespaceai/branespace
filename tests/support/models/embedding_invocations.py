from __future__ import annotations

from contextlib import closing

from branespace.app.services.models.embedding import (
    grant_model_embedding_authority,
    revoke_model_embedding_authority,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_embedding_invocations import (
    MODEL_EMBEDDING_EVENT_SOURCE,
)
from tests.support.models.embedding_provider import (
    FIXTURE_CALLER_PLUGIN_ID,
    FIXTURE_MODEL_ID,
    FIXTURE_PROVIDER_ID,
    ModelEmbeddingProviderFixture,
)


def grant_embedding_authority(fixture: ModelEmbeddingProviderFixture):
    return grant_model_embedding_authority(
        home=fixture.app_home,
        caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
        provider_id=FIXTURE_PROVIDER_ID,
        model_id=FIXTURE_MODEL_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        plugin_source_roots=(fixture.plugin_source_root,),
        actor_id="test-user",
    )


def revoke_embedding_authority(fixture: ModelEmbeddingProviderFixture):
    return revoke_model_embedding_authority(
        home=fixture.app_home,
        caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
        provider_id=FIXTURE_PROVIDER_ID,
        model_id=FIXTURE_MODEL_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        plugin_source_roots=(fixture.plugin_source_root,),
        actor_id="test-user",
    )


def all_events(fixture: ModelEmbeddingProviderFixture):
    with closing(connect_database(database_path(fixture.app_home))) as connection:
        return SQLiteEventStore(connection).list_events()


def embedding_event_types(fixture: ModelEmbeddingProviderFixture) -> tuple[str, ...]:
    return tuple(
        event.event_type
        for event in all_events(fixture)
        if event.source == MODEL_EMBEDDING_EVENT_SOURCE
    )


def forbidden_payload_key_present(value, *, forbidden: frozenset[str]) -> bool:
    if isinstance(value, dict):
        return any(
            key in forbidden or forbidden_payload_key_present(item, forbidden=forbidden)
            for key, item in value.items()
        )
    if isinstance(value, list | tuple):
        return any(forbidden_payload_key_present(item, forbidden=forbidden) for item in value)
    return False
