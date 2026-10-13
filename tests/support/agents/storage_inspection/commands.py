"""SQLite composition of the engine-independent HTTP metadata classifier."""

from pathlib import Path

from branespace.app.services.agents.runs.sequential.http.commands.metadata_classification import (
    SequentialHttpDurableMetadataAdapter,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.agents.delegations.http_metadata import (
    SQLiteSequentialHttpMetadataReader,
)
from branespace.data_layer.sqlite.database.manager import database_path
from tests.support.agents.storage_inspection.runs import (
    SEQUENTIAL_SQLITE_INSPECTION_VOCABULARY,
)


class SQLiteSequentialHttpDurableMetadataAdapter(SequentialHttpDurableMetadataAdapter):
    def __init__(self, *, app_home: Path, timestamp_now=None):
        if not isinstance(app_home, Path):
            raise TypeError("app_home must be a path.")
        super().__init__(
            reader=SQLiteSequentialHttpMetadataReader(
                database_path(resolve_home(app_home)),
                vocabulary=SEQUENTIAL_SQLITE_INSPECTION_VOCABULARY,
            ),
            timestamp_now=timestamp_now,
        )
