from __future__ import annotations

from contextlib import ExitStack, closing, contextmanager
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.models.embedding import (
    grant_model_embedding_authority,
    revoke_model_embedding_authority,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_embedding_invocations import (
    MODEL_EMBEDDING_EVENT_SOURCE,
    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.support.models.embedding_provider import (
    FIXTURE_CALLER_PLUGIN_ID,
    FIXTURE_MODEL_ID,
    FIXTURE_PROVIDER_ID,
    ModelEmbeddingProviderFixture,
)
from tests.support.models.event_command_faults import canonical_event_fault


def grant_embedding_authority(fixture: ModelEmbeddingProviderFixture):
    with select_core_storage(fixture.app_home) as selected:
        return grant_model_embedding_authority(
            storage_provider=selected.conversation_storage(),
            home=fixture.app_home,
            caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
            provider_id=FIXTURE_PROVIDER_ID,
            model_id=FIXTURE_MODEL_ID,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=(fixture.plugin_source_root,),
            actor_id="test-user",
        )


def revoke_embedding_authority(fixture: ModelEmbeddingProviderFixture):
    with select_core_storage(fixture.app_home) as selected:
        return revoke_model_embedding_authority(
            storage_provider=selected.conversation_storage(),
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


class EmbeddingFactFaultProvider:
    """Fail only acknowledgement of a selected fact in its actual native session."""

    def __init__(self, provider, phase, *, event_type=MODEL_EMBEDDING_STARTED_EVENT_TYPE):
        self.provider, self.phase, self.event_type = provider, phase, event_type
        self.enabled = False

    def __getattr__(self, name):
        return getattr(self.provider, name)

    def append_canonical_event(self, command, *, wait_for_locks=True):
        if not self.enabled or command.event_type != self.event_type:
            return self.provider.append_canonical_event(command, wait_for_locks=wait_for_locks)
        with canonical_event_fault(self.phase):
            return self.provider.append_canonical_event(command, wait_for_locks=wait_for_locks)

    @contextmanager
    def session(self, **options):
        with self.provider.session(**options) as session, self._faults(session):
            yield session

    @contextmanager
    def phase_session(self, **options):
        with self.provider.phase_session(**options) as owner, self._faults(owner._session):
            yield owner

    @contextmanager
    def _faults(self, session):
        written = False
        with ExitStack() as patches:
            if self.enabled:
                append, read = session.events.append, session.events.get_event

                def append_then_arm(**values):
                    nonlocal written
                    event = append(**values)
                    written = written or event.event_type == self.event_type
                    return event

                def read_after_append(event_id):
                    if written and self.phase == "missing":
                        return None
                    if written and self.phase == "readback":
                        raise CoreStorageUnavailable("synthetic embedding readback failure")
                    return read(event_id)

                patches.enter_context(patch.object(session.events, "append", append_then_arm))
                patches.enter_context(patch.object(session.events, "get_event", read_after_append))
            yield session
        if self.enabled and written and self.phase == "cleanup":
            raise CoreStorageUnavailable("synthetic embedding cleanup failure")
