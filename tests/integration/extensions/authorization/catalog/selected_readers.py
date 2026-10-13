"""Fault concrete SQLite closure only at the catalog's selected session boundary."""

from contextlib import ExitStack, contextmanager
from unittest.mock import patch

from branespace.app.services.governance.connections.catalog import credentials
from branespace.data_layer.sqlite.database import manager


@contextmanager
def selected_readers(catalog, connect):
    provider = catalog._provider

    class Readers:
        @contextmanager
        def session(self, **kwargs):
            with ExitStack() as cleanup:
                # Only this owner's session creation uses the concrete fixture.
                # Provider callbacks and unrelated readers keep their own composition.
                with patch.object(
                    manager, "connect_readonly_database", lambda path, **_: connect(path)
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
