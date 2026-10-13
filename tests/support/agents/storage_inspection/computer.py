"""SQLite composition for private run-delegated operation inspection."""

from __future__ import annotations

from pathlib import Path

from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.inspection import (
    SequentialRunComputerOperationInspectionSnapshot,
    SequentialRunComputerOperationInspectionStructuralInvalid,
    SequentialRunComputerOperationInspectionUnavailable,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.agents.delegations.computer_operation_inspection import (
    SQLiteSequentialComputerOperationInspectionReader,
    SQLiteSequentialComputerOperationInspectionReadError,
    SQLiteSequentialComputerOperationInspectionRows,
    SQLiteSequentialComputerOperationInspectionStructuralError,
)
from branespace.data_layer.sqlite.database.manager import database_path


class SQLiteSequentialRunComputerOperationInspectionSnapshotReader:
    """Effect-free adapter whose every read opens one fresh readonly connection."""

    __slots__ = ("_reader",)

    def __init__(self, *, app_home: Path) -> None:
        if not isinstance(app_home, Path):
            raise TypeError("app_home must be a path.")
        self._reader = SQLiteSequentialComputerOperationInspectionReader(
            database_path(resolve_home(app_home))
        )

    def read_sequential_run_computer_operation_inspection_snapshot(
        self,
        *,
        operation_id: str,
    ) -> SequentialRunComputerOperationInspectionSnapshot | None:
        try:
            rows = self._reader.read(operation_id=operation_id)
        except SQLiteSequentialComputerOperationInspectionStructuralError as exc:
            raise SequentialRunComputerOperationInspectionStructuralInvalid(
                "run-delegated operation rows are contradictory."
            ) from exc
        except SQLiteSequentialComputerOperationInspectionReadError as exc:
            raise SequentialRunComputerOperationInspectionUnavailable(
                "run-delegated operation rows are unavailable."
            ) from exc
        if rows is None:
            return None
        return _snapshot_from_rows(rows)


def _snapshot_from_rows(
    rows: SQLiteSequentialComputerOperationInspectionRows,
) -> SequentialRunComputerOperationInspectionSnapshot:
    if type(rows) is not SQLiteSequentialComputerOperationInspectionRows:
        raise SequentialRunComputerOperationInspectionStructuralInvalid(
            "run-delegated operation rows are not exact."
        )
    return SequentialRunComputerOperationInspectionSnapshot(
        operation=rows.operation,
        job=rows.job,
        run=rows.run,
        move=rows.move,
        delegation=rows.delegation,
        active_operation=rows.active_operation,
        events=rows.events,
        move_lifecycle_events=rows.move_lifecycle_events,
        relations=rows.relations,
        reservation=rows.reservation,
        prior_computer_move_count=rows.prior_computer_move_count,
        completed_computer_move_count=rows.completed_computer_move_count,
        running_computer_move_count=rows.running_computer_move_count,
    )
