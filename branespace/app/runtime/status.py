from __future__ import annotations

from pathlib import Path

from branespace.bootstrap.home.paths import BRANESPACE_HOME_DIRS
from branespace.data_layer.sqlite.database.manager import database_path, inspect_database
from branespace.kernel.domain.status import KernelStatus, StatusCheck, StatusState
from branespace.kernel.services.status.service import StatusService

EVENT_TABLE = "events"
BRANE_REGISTRY_TABLES = frozenset({"branes", "relations", "relation_participants"})
RUNTIME_TABLES = frozenset({"jobs", "runs", "moves"})


def local_status_service(app_home: Path) -> StatusService:
    return StatusService(probes=[LocalNodeStatusProbe(app_home=app_home)])


def local_kernel_status(app_home: Path) -> KernelStatus:
    return local_status_service(app_home).status()


class LocalNodeStatusProbe:
    def __init__(self, *, app_home: Path) -> None:
        self._app_home = app_home

    def checks(self) -> tuple[StatusCheck, ...]:
        db = inspect_database(database_path(self._app_home))
        checks = [
            directories_check(self._app_home),
            database_check(db.exists, db.reachable, db.error),
            migrations_check(
                db.exists,
                db.reachable,
                db.applied_count,
                db.latest_migration,
                db.migration_problem,
            ),
            event_ledger_check(db.exists, db.reachable, db.tables),
            brane_registry_check(db.exists, db.reachable, db.tables),
            runtime_tables_check(db.exists, db.reachable, db.tables),
            object_store_check(self._app_home),
            feature_plugins_check(self._app_home),
        ]
        return tuple(checks)


def directories_check(app_home: Path) -> StatusCheck:
    missing = [
        relative_dir
        for relative_dir in BRANESPACE_HOME_DIRS
        if not (app_home / relative_dir).is_dir()
    ]
    if missing:
        return StatusCheck(
            name="home directories",
            state=StatusState.FAIL,
            detail=f"missing {', '.join(missing)}",
        )
    return StatusCheck(name="home directories", state=StatusState.PASS, detail="present")


def database_check(exists: bool, reachable: bool, error: str | None) -> StatusCheck:
    if not exists:
        return StatusCheck(name="database", state=StatusState.FAIL, detail="missing")
    if not reachable:
        return StatusCheck(
            name="database",
            state=StatusState.FAIL,
            detail=error or "not reachable",
        )
    return StatusCheck(name="database", state=StatusState.PASS, detail="reachable")


def migrations_check(
    exists: bool,
    reachable: bool,
    applied_count: int,
    latest_migration: str | None,
    migration_problem: str | None,
) -> StatusCheck:
    if not exists or not reachable:
        return StatusCheck(name="migrations", state=StatusState.FAIL, detail="database unavailable")
    if applied_count == 0 or latest_migration is None:
        return StatusCheck(name="migrations", state=StatusState.FAIL, detail="none applied")
    if migration_problem is not None:
        return StatusCheck(name="migrations", state=StatusState.FAIL, detail=migration_problem)
    return StatusCheck(
        name="migrations",
        state=StatusState.PASS,
        detail=f"{applied_count} applied, latest {latest_migration}",
    )


def event_ledger_check(exists: bool, reachable: bool, tables: frozenset[str]) -> StatusCheck:
    if not exists or not reachable:
        return StatusCheck(
            name="event ledger", state=StatusState.FAIL, detail="database unavailable"
        )
    if EVENT_TABLE not in tables:
        return StatusCheck(name="event ledger", state=StatusState.FAIL, detail="table missing")
    return StatusCheck(name="event ledger", state=StatusState.PASS, detail="table present")


def brane_registry_check(exists: bool, reachable: bool, tables: frozenset[str]) -> StatusCheck:
    if not exists or not reachable:
        return StatusCheck(
            name="brane registry", state=StatusState.FAIL, detail="database unavailable"
        )
    missing = sorted(BRANE_REGISTRY_TABLES - tables)
    if missing:
        return StatusCheck(
            name="brane registry",
            state=StatusState.FAIL,
            detail=f"missing {', '.join(missing)}",
        )
    return StatusCheck(name="brane registry", state=StatusState.PASS, detail="present")


def runtime_tables_check(exists: bool, reachable: bool, tables: frozenset[str]) -> StatusCheck:
    if not exists or not reachable:
        return StatusCheck(
            name="runtime tables", state=StatusState.FAIL, detail="database unavailable"
        )
    missing = sorted(RUNTIME_TABLES - tables)
    if missing:
        return StatusCheck(
            name="runtime tables",
            state=StatusState.FAIL,
            detail=f"missing {', '.join(missing)}",
        )
    return StatusCheck(name="runtime tables", state=StatusState.PASS, detail="present")


def object_store_check(app_home: Path) -> StatusCheck:
    if not (app_home / "objects").is_dir():
        return StatusCheck(name="object store", state=StatusState.FAIL, detail="directory missing")
    return StatusCheck(name="object store", state=StatusState.PASS, detail="configured")


def feature_plugins_check(app_home: Path) -> StatusCheck:
    enabled_dir = app_home / "plugins" / "enabled"
    if not enabled_dir.is_dir():
        return StatusCheck(
            name="feature plugins", state=StatusState.FAIL, detail="enabled dir missing"
        )
    enabled_count = sum(1 for item in enabled_dir.iterdir())
    return StatusCheck(
        name="feature plugins",
        state=StatusState.PASS,
        detail=f"{enabled_count} enabled",
    )
