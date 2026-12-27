from __future__ import annotations

import atexit
import ctypes
import errno
import functools
import os
import shutil
import sys
import tempfile
import threading
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.storage import selection as storage_selection
from branespace.app.runtime.storage.selection import admitted_provider, initialize_selected_core
from branespace.bootstrap.home.paths import ensure_home
from branespace.bootstrap.storage import files as storage_files
from branespace.bootstrap.storage.binding import CoreStorageBinding
from branespace.bootstrap.storage.files import publish_binding
from branespace.data_layer.sqlite.database import manager as sqlite_manager
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    load_migrations,
    run_migrations,
)
from branespace.data_layer.sqlite.runtime.initialization import (
    _HEADER_CHECKSUM,
    _HEADER_SQL,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore

_ORIGINAL_ENSURE_HOME = ensure_home
_ORIGINAL_INITIALIZE_SELECTED_CORE = initialize_selected_core
_ORIGINAL_ADMITTED_PROVIDER = admitted_provider
_ORIGINAL_PUBLISH_BINDING = publish_binding
_ORIGINAL_INITIALIZE_DATABASE = sqlite_manager.initialize_database
_ORIGINAL_INITIALIZE_DATABASE_WITH_RESULT = sqlite_manager.initialize_database_with_result
_ORIGINAL_LOAD_MIGRATIONS = load_migrations
_ORIGINAL_RUN_MIGRATIONS = run_migrations
_ORIGINAL_OS_REPLACE = os.replace
_SCHEMA_TEMPLATE_LOCK = threading.Lock()
_SCHEMA_TEMPLATE_DIR: tempfile.TemporaryDirectory[str] | None = None
_SCHEMA_TEMPLATE_DB: Path | None = None


_NONFATAL_EXCLUSIVE_RENAME_ERRNOS = frozenset(
    code
    for name in ("EEXIST", "ENOTSUP", "EOPNOTSUPP", "EINVAL", "ENOSYS", "EXDEV")
    if (code := getattr(errno, name, None)) is not None
)


@functools.lru_cache(maxsize=1)
def _process_libc() -> ctypes.CDLL:
    if os.name != "posix":
        raise OSError("POSIX libc is unavailable on this platform")
    return ctypes.CDLL(None, use_errno=True)


def _rename_noreplace(src: Path, dst: Path) -> bool:
    """Atomically publish src at dst; decline rather than use non-exclusive replace."""
    if os.name != "posix" or os.replace is not _ORIGINAL_OS_REPLACE:
        return False
    if sys.platform == "darwin":
        libc = _process_libc()
        if not hasattr(libc, "renamex_np"):
            return False
        fn = libc.renamex_np
        fn.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        fn.restype = ctypes.c_int
        ctypes.set_errno(0)
        rc = fn(os.fsencode(src), os.fsencode(dst), 0x00000004)  # RENAME_EXCL
    elif sys.platform.startswith("linux"):
        libc = _process_libc()
        if not hasattr(libc, "renameat2"):
            return False
        fn = libc.renameat2
        fn.argtypes = [
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_uint,
        ]
        fn.restype = ctypes.c_int
        ctypes.set_errno(0)
        rc = fn(-100, os.fsencode(src), -100, os.fsencode(dst), 1)  # AT_FDCWD, RENAME_NOREPLACE
    else:
        return False
    if rc == 0:
        return True
    err = ctypes.get_errno()
    if err in _NONFATAL_EXCLUSIVE_RENAME_ERRNOS:
        return False
    raise OSError(err, os.strerror(err), str(src), None, str(dst))


def _cleanup_schema_template() -> None:
    global _SCHEMA_TEMPLATE_DB
    global _SCHEMA_TEMPLATE_DIR
    if _SCHEMA_TEMPLATE_DIR is not None:
        _SCHEMA_TEMPLATE_DIR.cleanup()
        _SCHEMA_TEMPLATE_DIR = None
        _SCHEMA_TEMPLATE_DB = None


def _ensure_schema_template() -> Path:
    """Build one immutable, identity-free 73-migration SQLite schema file per process."""
    global _SCHEMA_TEMPLATE_DB
    global _SCHEMA_TEMPLATE_DIR
    with _SCHEMA_TEMPLATE_LOCK:
        if _SCHEMA_TEMPLATE_DB is not None and _SCHEMA_TEMPLATE_DB.is_file():
            return _SCHEMA_TEMPLATE_DB
        temp_dir = tempfile.TemporaryDirectory(prefix="branespace-test-schema-")
        try:
            template_db = Path(temp_dir.name) / "schema_template.sqlite3"
            with closing(connect_database(template_db)) as connection:
                run_migrations(connection, load_migrations())
            os.chmod(template_db, 0o400)
        except BaseException:
            temp_dir.cleanup()
            raise
        _SCHEMA_TEMPLATE_DIR = temp_dir
        _SCHEMA_TEMPLATE_DB = template_db
        atexit.register(_cleanup_schema_template)
        return template_db


def _can_use_schema_template(root_path: Path, raw_home: Path) -> bool:
    if os.name != "posix":
        return False
    if (
        ensure_home is not _ORIGINAL_ENSURE_HOME
        or initialize_selected_core is not _ORIGINAL_INITIALIZE_SELECTED_CORE
        or storage_selection.admitted_provider is not _ORIGINAL_ADMITTED_PROVIDER
        or storage_files.publish_binding is not _ORIGINAL_PUBLISH_BINDING
        or sqlite_manager.load_migrations is not _ORIGINAL_LOAD_MIGRATIONS
        or sqlite_manager.run_migrations is not _ORIGINAL_RUN_MIGRATIONS
    ):
        return False
    if root_path.is_symlink() or (root_path.exists() and not root_path.is_dir()):
        return False
    return not (raw_home.is_symlink() or (raw_home.exists() and not raw_home.is_dir()))


def _home_has_existing_storage_state(app_home: Path) -> bool:
    for subdir_name in ("config", "data"):
        subdir = app_home / subdir_name
        if subdir.exists() and any(subdir.iterdir()):
            return True
    return False


def sqlite_schema_home(root: Path | str, *, directory: str = ".branespace") -> Path:
    """Prepare a fresh SQLite test home without selecting a storage provider."""
    root = Path(root)
    raw_home = root / directory
    eligible = _can_use_schema_template(root, raw_home)
    app_home = ensure_home(raw_home)
    if (
        not eligible
        or sqlite_manager.initialize_database is not _ORIGINAL_INITIALIZE_DATABASE
        or sqlite_manager.initialize_database_with_result
        is not _ORIGINAL_INITIALIZE_DATABASE_WITH_RESULT
        or sqlite_manager.connect_database is not connect_database
        or _home_has_existing_storage_state(app_home)
    ):
        sqlite_manager.initialize_database(app_home)
        return app_home

    path = database_path(app_home)
    with _ensure_schema_template().open("rb") as source:
        target = path.open("xb")
        try:
            with target:
                os.fchmod(target.fileno(), 0o600)
                shutil.copyfileobj(source, target)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
    return app_home


def initialized_home(root: Path | str) -> Path:
    root_path = Path(root)
    raw_home = root_path / ".branespace"
    if not _can_use_schema_template(root_path, raw_home):
        app_home = ensure_home(raw_home)
        initialize_selected_core(app_home)
        return app_home

    app_home = ensure_home(raw_home)
    if _home_has_existing_storage_state(app_home):
        initialize_selected_core(app_home)
        return app_home

    schema_template = _ensure_schema_template()
    descriptor = admitted_provider()
    candidate = CoreStorageBinding(
        provider_id=descriptor.provider_id,
        profile=descriptor.profile,
        contract_id=descriptor.contract_id,
        artifact_digest=descriptor.artifact_digest,
        initial_artifact_digest=descriptor.artifact_digest,
        destination=descriptor.destination,
        destination_digest=None,
        store_id=str(uuid4()),
        history_id=str(uuid4()),
        initialization_id=str(uuid4()),
    )
    tmp_db = app_home / "data" / f".staged-{uuid4().hex}.sqlite3"
    try:
        shutil.copyfile(schema_template, tmp_db)
        os.chmod(tmp_db, 0o600)
        with closing(connect_database(tmp_db)) as connection:
            connection.execute("BEGIN IMMEDIATE")
            for statement in _HEADER_SQL:
                connection.execute(statement)
            connection.execute(
                "INSERT INTO core_bootstrap_receipt VALUES (1, ?, ?, ?, ?, ?)",
                (*candidate.identity.to_payload().values(), _HEADER_CHECKSUM),
            )
            connection.execute("COMMIT")
        staged = publish_binding(app_home, candidate)
        if staged != candidate or not _rename_noreplace(tmp_db, database_path(app_home)):
            tmp_db.unlink(missing_ok=True)
            initialize_selected_core(app_home)
            return app_home
    except BaseException:
        tmp_db.unlink(missing_ok=True)
        raise

    initialize_selected_core(app_home)
    return app_home


def durable_snapshot(app_home: Path):
    with closing(connect_database(database_path(app_home))) as connection:
        events = SQLiteEventStore(connection).list_events()
        relation_rows = connection.execute(
            "SELECT id, relation_type, source_event_id FROM relations ORDER BY id"
        ).fetchall()
        job_rows = connection.execute("SELECT id, state FROM jobs ORDER BY id").fetchall()
        run_rows = connection.execute("SELECT id, state FROM runs ORDER BY id").fetchall()
        move_rows = connection.execute(
            "SELECT id, state, sequence FROM moves ORDER BY id"
        ).fetchall()
    return (
        events,
        tuple(tuple(row) for row in relation_rows),
        tuple(tuple(row) for row in job_rows),
        tuple(tuple(row) for row in run_rows),
        tuple(tuple(row) for row in move_rows),
    )


def sqlite_storage_provider(app_home: Path, *, expected_history=None):
    """Compose the explicitly SQLite test profile without opening or initializing it."""
    from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
        SQLiteConversationStorageProvider,
    )

    return SQLiteConversationStorageProvider(
        database_path(app_home),
        expected_identity=None if expected_history is None else expected_history.identity,
        expected_history=expected_history,
    )


def pinned_sqlite_provider(app_home: Path):
    """Pin an initialized SQLite test home's history without keeping a session open."""
    base = sqlite_storage_provider(app_home)
    with base.session(readonly=True) as session, session.read_snapshot():
        history = session.history.current()
    return sqlite_storage_provider(app_home, expected_history=history)


def sqlite_session(connection, transactions=None):
    """Explicit native test composition, preserving the caller's writer identity."""
    from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
        SQLiteConversationSession,
    )

    return SQLiteConversationSession(connection, transactions=transactions)


def sqlite_session_arguments(connection, transactions=None):
    session = sqlite_session(connection, transactions)
    with session.read_snapshot():
        history = session.history.current()
    return {"storage": session, "expected_history": history}
