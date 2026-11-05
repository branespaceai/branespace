"""Real selected Run storage for callback integration fixtures."""

from contextlib import contextmanager

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage


@contextmanager
def run_storage(home):
    with select_core_storage(home) as selected:
        provider = selected.conversation_storage()
        with provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        storage = RunStorage(provider, history)
        try:
            yield storage
        finally:
            storage.close()
