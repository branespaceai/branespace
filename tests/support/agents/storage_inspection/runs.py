"""Fresh-process SQLite adapter for metadata-only sequential Run inspection."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path

from branespace.app.services.agents.runs.sequential.inspection.inspection import (
    SequentialInspectionSnapshot,
    SequentialInspectionStructuralInvalid,
    SequentialInspectionUnavailable,
)
from branespace.app.services.agents.runs.sequential.inspection.move_facts import (
    _move_evidence as _move_evidence,
)
from branespace.app.services.agents.runs.sequential.inspection.snapshot import (
    sequential_inspection_snapshot_from_rows as sequential_inspection_snapshot_from_sqlite_rows,
)
from branespace.app.services.agents.runs.sequential.inspection.snapshot import (
    validate_sequential_inspection_move_chunk as validate_sequential_inspection_move_chunk,
)
from branespace.app.services.agents.runs.sequential.inspection.vocabulary import (
    SEQUENTIAL_INSPECTION_VOCABULARY,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.agents.delegations.inspection import (
    SQLiteSequentialInspectionReader,
    SQLiteSequentialInspectionReadError,
    SQLiteSequentialInspectionStructuralError,
    SQLiteSequentialInspectionVocabulary,
)
from branespace.data_layer.sqlite.database.manager import database_path

SEQUENTIAL_SQLITE_INSPECTION_VOCABULARY = SQLiteSequentialInspectionVocabulary(
    **asdict(SEQUENTIAL_INSPECTION_VOCABULARY)
)
_VOCABULARY = SEQUENTIAL_SQLITE_INSPECTION_VOCABULARY


class SQLiteSequentialInspectionSnapshotReader:
    """Effect-free adapter; each operation opens only the existing SQLite DB."""

    __slots__ = ("_reader",)

    def __init__(self, *, app_home: Path) -> None:
        if not isinstance(app_home, Path):
            raise TypeError("app_home must be a path.")
        home = resolve_home(app_home)
        self._reader = SQLiteSequentialInspectionReader(
            database_path(home),
            vocabulary=SEQUENTIAL_SQLITE_INSPECTION_VOCABULARY,
        )

    def read_sequential_inspection_snapshot(
        self,
        *,
        job_id: str,
        after_sequence: int,
        page_limit: int,
    ) -> SequentialInspectionSnapshot | None:
        try:
            rows = self._reader.read(
                job_id=job_id,
                after_sequence=after_sequence,
                page_limit=page_limit,
                move_chunk_validator=validate_sequential_inspection_move_chunk,
            )
            if rows is None:
                return None
            return sequential_inspection_snapshot_from_sqlite_rows(rows)
        except SQLiteSequentialInspectionStructuralError as exc:
            raise SequentialInspectionStructuralInvalid(
                "sequential inspection rows are contradictory."
            ) from exc
        except SQLiteSequentialInspectionReadError as exc:
            raise SequentialInspectionUnavailable(
                "sequential inspection rows are unavailable."
            ) from exc
        except SequentialInspectionStructuralInvalid:
            raise
        except Exception as exc:
            raise SequentialInspectionStructuralInvalid(
                "sequential inspection fact rows are invalid."
            ) from exc
