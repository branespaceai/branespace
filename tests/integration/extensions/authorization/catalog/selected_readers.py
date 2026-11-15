"""Fault concrete SQLite closure only at the catalog's selected session boundary."""

from contextlib import ExitStack, contextmanager
from dataclasses import replace
from unittest.mock import patch

from branespace.app.services.governance.connections.catalog import credentials
from branespace.data_layer.sqlite.database import manager


@contextmanager
def selected_readers(catalog, connect):
    # Fault a fresh native close, rather than a healthy pooled transport return.
    provider = replace(catalog._provider, connection_owner=None)

    class Readers:
        @contextmanager
        def phase_session(self, **kwargs):
            with ExitStack() as cleanup:
                with patch.object(manager, "connect_readonly_database", connect):
                    phase = cleanup.enter_context(provider.phase_session(**kwargs))
                yield phase

        @contextmanager
        def session(self, **kwargs):
            with ExitStack() as cleanup:
                # Only this owner's session creation uses the concrete fixture.
                # Provider callbacks and unrelated readers keep their own composition.
                with patch.object(
                    manager, "connect_readonly_database", connect
                ):
                    session = cleanup.enter_context(provider.session(**kwargs))
                yield session

    with patch.object(catalog, "_provider", Readers()):
        yield


@contextmanager
def bearer_readers(catalog, connect):
    original = credentials._require_oauth_bearer_current

    def read(context):
        with selected_readers(catalog, connect):
            return original(context)

    with patch.object(credentials, "_require_oauth_bearer_current", read):
        yield
