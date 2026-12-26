"""Message setup and transaction controls for conversation tests."""

import tempfile
from contextlib import contextmanager
from pathlib import Path

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.conversations import (
    append_text_message,
    create_text_message,
    window_conversation_messages,
)
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.conversations.fixtures import CONVERSATION_PLUGIN_SOURCE_ROOT
from tests.support.models.scoped_authority import grant_scoped_model_infer, scoped_fixture
from tests.support.substrate.home import initialized_home


def seed_sqlite_text(home: Path, text: str):
    return create_text_message(
        home=home,
        plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
        text=text,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        storage_provider=SQLiteConversationStorageProvider(database_path(home)),
    )


@contextmanager
def seeded_conversation(text: str, *following: str):
    with tempfile.TemporaryDirectory() as root:
        home = initialized_home(root)
        first = seed_sqlite_text(home, text)
        for message in following:
            append_sqlite_text(home, first.conversation_id, message)
        yield home, first


def append_sqlite_text(home: Path, conversation_id: str, text: str):
    return append_text_message(
        home=home,
        plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
        conversation_id=conversation_id,
        text=text,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        storage_provider=SQLiteConversationStorageProvider(database_path(home)),
    )


@contextmanager
def model_turn_home(text: str, *, grant: bool = True, provider_raises: bool = False):
    with tempfile.TemporaryDirectory() as tmpdir:
        home, plugin_root, _ = scoped_fixture(Path(tmpdir), provider_raises=provider_raises)
        with select_core_storage(home) as selected:
            storage = selected.conversation_storage()
            roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_root)
            if grant:
                grant_scoped_model_infer(home, model_id="deterministic.echo")
            created = create_text_message(
                home=home,
                plugin_source_roots=roots,
                text=text,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                storage_provider=storage,
            )
            yield home, storage, roots, created


def content_window(home, storage, conversation_id):
    return window_conversation_messages(
        home=home,
        conversation_id=conversation_id,
        limit=10,
        include_content=True,
        storage_provider=storage,
    )


@contextmanager
def fail_after_link(relation_type):
    """Raise after the real linked write so the caller must roll back its graph."""
    from unittest.mock import patch

    from branespace.app.services.agents.conversations.messages import message_graph
    from branespace.kernel.domain.substrate.branes import BraneValidationError

    publish = message_graph.record_message_graph_with_links
    generated = []

    def interrupted(**arguments):
        record, links = publish(**arguments)
        for link in links:
            if link.relation_type == relation_type:
                generated.append(link)
                raise BraneValidationError("private relation diagnostic")
        return record, links

    with patch.object(message_graph, "record_message_graph_with_links", interrupted):
        yield generated
