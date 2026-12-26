from __future__ import annotations

import tempfile
from contextlib import ExitStack
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.computer_executions import (
    SQLiteComputerExecutionStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork

from .facts import (
    _PROVENANCE_BY_CHALLENGE_ID as _PROVENANCE_BY_CHALLENGE_ID,
)
from .facts import (
    ARTIFACT_REVISION as ARTIFACT_REVISION,
)
from .facts import (
    FIVE_MINUTES_LATER as FIVE_MINUTES_LATER,
)
from .facts import (
    HOST_GENERATION_ID as HOST_GENERATION_ID,
)
from .facts import (
    MANIFEST_DIGEST as MANIFEST_DIGEST,
)
from .facts import (
    NOW as NOW,
)
from .facts import (
    ONE_MINUTE_LATER as ONE_MINUTE_LATER,
)
from .facts import (
    TWO_MINUTES_LATER as TWO_MINUTES_LATER,
)
from .facts import (
    _digest as _digest,
)
from .facts import (
    _prepared_challenge as _prepared_challenge,
)
from .facts import (
    _request as _request,
)
from .facts import (
    _resource_values as _resource_values,
)
from .facts import (
    _timestamp as _timestamp,
)
from .facts import (
    _uuid as _uuid,
)
from .scenarios import ComputerExecutionScenario


class _ComputerExecutionSQLiteFixtureMixin(ComputerExecutionScenario):
    initialize_storage = staticmethod(initialize_database)

    def setUp(self) -> None:
        _PROVENANCE_BY_CHALLENGE_ID.clear()
        with ExitStack() as resources:
            directory = resources.enter_context(tempfile.TemporaryDirectory())
            self.app_home = ensure_home(Path(directory) / ".branespace")
            self.initialize_storage(self.app_home)
            self.connection = connect_existing_database(database_path(self.app_home))
            # Restart tests replace the connection after closing its predecessor.
            resources.callback(lambda: self.connection.close())
            self._bind_stores()
            self._resources = resources.pop_all()

    def _bind_stores(self) -> None:
        self.transactions = SQLiteUnitOfWork(self.connection)
        self.store = SQLiteComputerExecutionStore(
            self.connection,
            transactions=self.transactions,
        )
        self.events = SQLiteEventStore(self.connection)

    def tearDown(self) -> None:
        self._resources.close()
