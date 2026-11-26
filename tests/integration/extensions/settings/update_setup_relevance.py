"""Retained relevance route fixtures for update review."""

from types import SimpleNamespace
from unittest.mock import Mock


def retained_relevance(fixture, model):
    import shutil

    from branespace.kernel.domain.relevance.message_source import MESSAGE_SOURCE_PLUGIN_ID
    from tests.integration.relevance.custody.test_selected_projection_coordination import (
        SelectedProjectionContract,
    )
    from tools.repository.repository_paths import REPOSITORY_ROOT

    fixture.plugin(model)
    shutil.copytree(
        REPOSITORY_ROOT / "plugins" / "core.conversations",
        fixture.sources / MESSAGE_SOURCE_PLUGIN_ID,
    )
    activated = fixture.activate(MESSAGE_SOURCE_PLUGIN_ID, (fixture.sources,))
    fixture.assertTrue(activated.activated, activated.failure_detail)
    with fixture.provider.session() as session:
        return SelectedProjectionContract().create(
            session,
            source_plugin_id=MESSAGE_SOURCE_PLUGIN_ID,
            provider_plugin_id=model,
        )


def relevance_owner(record):
    owner = Mock()
    owner.inspect.return_value = SimpleNamespace(
        routes=(
            SimpleNamespace(
                source_plugin_id=record.authorization.payload["source_plugin_id"],
                state=SimpleNamespace(value="permission_needed"),
                settings_review=None,
                connection_review=None,
                embedding_permission=None,
            ),
        )
    )
    return owner
