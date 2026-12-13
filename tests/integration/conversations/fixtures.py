"""Message setup and transaction controls for conversation tests."""

from contextlib import contextmanager
from pathlib import Path

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.agents.conversations import append_text_message, create_text_message
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.conversations.fixtures import CONVERSATION_PLUGIN_SOURCE_ROOT


def initialized_home(tmpdir: str) -> Path:
    app_home = ensure_home(Path(tmpdir) / ".branespace")
    initialize_selected_core(app_home)
    return app_home


def seed_sqlite_text(home: Path, text: str):
    return create_text_message(
        home=home,
        plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
        text=text,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        storage_provider=SQLiteConversationStorageProvider(database_path(home)),
    )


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
