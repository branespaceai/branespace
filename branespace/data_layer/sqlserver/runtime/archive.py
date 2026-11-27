"""SQL Server native database backups in the owner's streamed private archive."""

import hashlib
import json
import math
import os
import re
import stat
import tempfile
import time
import zipfile
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace

import pyodbc

from branespace.data_layer.common.native_files.archive import private_archive as _archive
from branespace.data_layer.common.native_files.sqlserver import shared_media
from branespace.data_layer.sqlserver.database.catalog import (
    catalog_profile,
    identifier,
    require_catalog,
    sequence_states,
)
from branespace.data_layer.sqlserver.database.connection import (
    SQLServerDestination,
    open_connection,
)
from branespace.data_layer.sqlserver.database.snapshot import native_snapshot
from branespace.data_layer.sqlserver.database.statements import (
    _bind,
    native_error_number,
    row,
    rows,
)
from branespace.data_layer.sqlserver.extensions.record_recovery import archive_record_catalog
from branespace.data_layer.sqlserver.runtime.privileges import _require_operator, recovery_database
from branespace.data_layer.sqlserver.transactions.unit_of_work import in_transaction
from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from branespace.kernel.domain.substrate.storage import (
    CoreStorageFingerprint,
    CoreStorageUnavailable,
    storage_payload_digest,
)

TOOL_VERSION = "branespace-sqlserver-backup-v1"
_CHUNK = 1024 * 1024
_MAX_METADATA = 16 * 1024 * 1024


class NativeRestoreOutcomeUnknown(CoreStorageUnavailable):
    """A native replacement was dispatched; inspect instead of replaying it."""


@dataclass(frozen=True, slots=True)
class NativeCoreArchive:
    fingerprint: CoreStorageFingerprint
    archive_digest: str
    size: int
    tool_version: str = TOOL_VERSION


def _deadline(deadline):
    if time.monotonic() >= deadline:
        raise CoreStorageUnavailable("SQL Server recovery deadline elapsed.")


def _command(connection, statement, parameters=None, *, deadline):
    """Consume every native result; closing an unfinished BACKUP can cancel it."""
    _deadline(deadline)
    previous = connection._native.timeout
    connection._native.timeout = max(1, math.ceil(deadline - time.monotonic()))
    try:
        sql, values = _bind(statement, parameters)
        with closing(connection.cursor()) as cursor:
            cursor.execute(sql, *values)
            results = []
            while True:
                if cursor.description is not None:
                    # Native verification commands have only bounded diagnostic rows.
                    for record in cursor:
                        if len(results) >= 128:
                            raise CoreStorageUnavailable(
                                "SQL Server native verification returned unexpected results."
                            )
                        results.append(tuple(record))
                if not cursor.nextset():
                    return tuple(results)
    except pyodbc.Error as error:
        code = native_error_number(error)
        raise CoreStorageUnavailable(
            f"SQL Server native recovery was not confirmed (code {code})."
        ) from None
    finally:
        connection._native.timeout = previous


def _hash(stream, deadline):
    stream.seek(0)
    digest, size = hashlib.sha256(), 0
    while chunk := stream.read(_CHUNK):
        _deadline(deadline)
        digest.update(chunk)
        size += len(chunk)
    stream.seek(0)
    return digest.hexdigest(), size


def _files(connection, database=None):
    database = connection.destination.database if database is None else database
    return list(
        rows(
            connection,
            "SELECT file_id,name AS logical_name,type,physical_name FROM "
            + identifier(database)
            + ".sys.database_files ORDER BY file_id",
        )
    )


def _logical(files):
    return [{k: item[k] for k in ("file_id", "logical_name", "type")} for item in files]


def _validate_files(files):
    if (
        type(files) is not list
        or not files
        or any(
            type(item) is not dict
            or set(item) != {"file_id", "logical_name", "type"}
            or type(item["file_id"]) is not int
            or item["file_id"] < 1
            or type(item["type"]) is not int
            or item["type"] not in {0, 1}
            or type(item["logical_name"]) is not str
            or not 1 <= len(item["logical_name"]) <= 128
            or any(ord(c) < 32 for c in item["logical_name"])
            for item in files
        )
        or len({item["file_id"] for item in files}) != len(files)
        or len({item["logical_name"] for item in files}) != len(files)
        or {item["type"] for item in files} != {0, 1}
    ):
        raise CoreStorageUnavailable("SQL Server native database file inventory is unsupported.")


def _backup(connection, database, media, deadline):
    media.prepare_server_write()
    _command(
        connection,
        "DECLARE @path nvarchar(4000)=%(path)s; BACKUP DATABASE "
        + identifier(database)
        + " TO DISK=@path WITH COPY_ONLY,CHECKSUM,INIT",
        {"path": media.server_path},
        deadline=deadline,
    )
    media.seal()


def _restore(connection, database, media, source_files, target_files, deadline):
    media.require_held()
    _validate_files(source_files)
    if len(source_files) != len(target_files) or [f["type"] for f in source_files] != [
        f["type"] for f in target_files
    ]:
        raise CoreStorageUnavailable("SQL Server recovery database file layout differs.")
    declarations, moves, parameters = (
        ["@path nvarchar(4000)=%(path)s"],
        [],
        {"path": media.server_path},
    )
    for index, (source, target) in enumerate(zip(source_files, target_files, strict=True)):
        name, path = f"name{index}", f"path{index}"
        declarations += [f"@{name} nvarchar(128)=%({name})s", f"@{path} nvarchar(4000)=%({path})s"]
        parameters[name], parameters[path] = source["logical_name"], target["physical_name"]
        moves.append(f"MOVE @{name} TO @{path}")
    _command(connection, "USE master", deadline=deadline)
    _command(
        connection,
        "DECLARE "
        + ",".join(declarations)
        + "; RESTORE DATABASE "
        + identifier(database)
        + " FROM DISK=@path WITH REPLACE,CHECKSUM,RESTRICTED_USER,"
        + ",".join(moves),
        parameters,
        deadline=deadline,
    )
    _command(connection, "USE " + identifier(database), deadline=deadline)
    media.require_held()


def _backup_destination(snapshot_destination, database, operator_destination):
    destination = snapshot_destination
    if operator_destination is not None:
        if type(operator_destination) is not SQLServerDestination:
            raise CoreStorageUnavailable("SQL Server preparation operator is unavailable.")
        workspace = recovery_database(operator_destination.database)
        if (
            snapshot_destination != replace(operator_destination, database=workspace)
            or snapshot_destination.password is not operator_destination.password
            or database != workspace
        ):
            raise CoreStorageUnavailable("SQL Server preparation workspace differs.")
        destination = operator_destination
    database = destination.database if database is None else database
    if database not in {destination.database, recovery_database(destination.database)}:
        raise CoreStorageUnavailable("SQL Server backup belongs to an unrelated database.")
    return destination, database


def export_core(
    snapshot, archive_path, *, native_tool_directory=None, database=None, operator_destination=None
):
    """Capture the whole selected database; no external utility or row reconstruction."""
    snapshot.require_active()
    destination, database = _backup_destination(
        snapshot._connection.destination, database, operator_destination
    )
    deadline = snapshot._deadline
    with shared_media(destination.backup_media) as shared, shared.create() as media:
        fingerprint = snapshot.fingerprint()
        catalog, sequences = (
            snapshot.catalog(),
            sequence_states(snapshot._connection),
        )
        with open_connection(destination, maintenance=True) as connection:
            _require_operator(connection)
            files = _logical(_files(connection, database))
            _validate_files(files)
            version = row(
                connection,
                "SELECT CONVERT(varchar(40),SERVERPROPERTY('ProductVersion')) AS version",
            )["version"]
            _backup(connection, database, media, deadline)
        raw = json.dumps(
            {
                "format": TOOL_VERSION,
                "native_version": version,
                "fingerprint": fingerprint.to_payload(),
                "catalog": catalog,
                "sequences": sequences,
                "files": files,
            },
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
        ).encode("ascii")
        if len(raw) > _MAX_METADATA:
            raise CoreStorageUnavailable("SQL Server backup metadata is excessive.")
        with _archive(archive_path, create=True) as stream:
            with zipfile.ZipFile(
                stream, "w", compression=zipfile.ZIP_STORED, allowZip64=True
            ) as packed:
                for name in ("metadata.json", "database.bak"):
                    info = zipfile.ZipInfo(name)
                    info.create_system, info.external_attr = 3, (stat.S_IFREG | 0o600) << 16
                    if name == "metadata.json":
                        packed.writestr(info, raw)
                    else:
                        with packed.open(info, "w", force_zip64=True) as target:
                            while chunk := media.stream.read(_CHUNK):
                                _deadline(deadline)
                                if target.write(chunk) != len(chunk):
                                    raise CoreStorageUnavailable(
                                        "SQL Server archive write was incomplete."
                                    )
            stream.flush()
            os.fsync(stream.fileno())
            digest, size = _hash(stream, deadline)
            media.require_held()
            if sequence_states(snapshot._connection) != sequences:
                raise CoreStorageUnavailable("SQL Server source changed during capture.")
            snapshot.require_active()
        media.remove()
        return NativeCoreArchive(fingerprint, digest, size)


def _header(packed, fingerprint, catalog, *, runtime_user, migrations=None, expected_profile=None):
    infos = packed.infolist()
    names = [info.filename for info in infos]
    expected = {"metadata.json", "database.bak"}
    if len(names) != len(set(names)) or set(names) != expected:
        raise CoreStorageUnavailable("Native SQL Server archive members differ.")
    if any(
        info.flag_bits & 1
        or info.compress_type != zipfile.ZIP_STORED
        or stat.S_IFMT(info.external_attr >> 16) != stat.S_IFREG
        for info in infos
    ):
        raise CoreStorageUnavailable("Native SQL Server archive member type is invalid.")
    if packed.getinfo("metadata.json").file_size > _MAX_METADATA:
        raise CoreStorageUnavailable("Native SQL Server metadata is excessive.")
    try:
        header = json.loads(
            packed.read("metadata.json"),
            object_pairs_hook=json_object_without_duplicate_keys,
            parse_constant=lambda _value: (_ for _ in ()).throw(ValueError()),
        )
    except ValueError, TypeError, UnicodeError, RecursionError:
        raise CoreStorageUnavailable("Native SQL Server metadata is invalid.") from None
    if (
        type(header) is not dict
        or set(header)
        != {"format", "native_version", "fingerprint", "catalog", "sequences", "files"}
        or header["format"] != TOOL_VERSION
        or type(header["native_version"]) is not str
        or re.fullmatch(r"17\.[0-9.]+", header["native_version"]) is None
        or header["fingerprint"] != json.loads(json.dumps(fingerprint.to_payload()))
        or storage_payload_digest(header["catalog"]) != fingerprint.schema_digest
        or storage_payload_digest(header["sequences"]) != fingerprint.sequences_digest
    ):
        raise CoreStorageUnavailable("SQL Server backup differs from retained provenance.")
    try:
        if expected_profile is not None:
            if catalog_profile(header["catalog"], migrations=migrations) != expected_profile:
                raise CoreStorageUnavailable(
                    "SQL Server backup differs from its trusted historical schema."
                )
            # The release-owned historical profile validates fixed definitions;
            # exact dynamic layouts still pass the existing closed manifest checks.
            catalog = header["catalog"]
        restored_catalog = archive_record_catalog(
            header["catalog"], catalog, runtime_user=runtime_user
        )
    except KeyError, TypeError, ValueError, RuntimeError:
        raise CoreStorageUnavailable(
            "SQL Server backup native definitions or ownership are invalid."
        ) from None
    if sorted(item["table_name"] for item in restored_catalog["tables"]) != [
        name for name, _count in fingerprint.table_counts
    ]:
        raise CoreStorageUnavailable("SQL Server backup table roster differs.")
    sequences = header["sequences"]
    expected_sequences = [
        (item["table_name"], item["column_name"]) for item in restored_catalog["identities"]
    ]
    if (
        type(sequences) is not list
        or any(
            type(item) is not dict
            or set(item) != {"table_name", "column_name", "last_number"}
            or type(item["last_number"]) is not int
            or not 1 <= item["last_number"] <= 9223372036854775807
            for item in sequences
        )
        or sorted((item["table_name"], item["column_name"]) for item in sequences)
        != sorted(expected_sequences)
    ):
        raise CoreStorageUnavailable("SQL Server identity sequence roster differs.")
    _validate_files(header["files"])
    if packed.getinfo("database.bak").file_size <= 0:
        raise CoreStorageUnavailable("SQL Server native backup is empty.")
    return restored_catalog, sequences, header["files"]


@contextmanager
def _verified_archive(
    archive_path,
    archive_digest,
    fingerprint,
    catalog,
    deadline,
    *,
    runtime_user,
    migrations=None,
    expected_profile=None,
):
    with _archive(archive_path) as source, tempfile.TemporaryFile() as held:
        while chunk := source.read(_CHUNK):
            _deadline(deadline)
            if held.write(chunk) != len(chunk):
                raise CoreStorageUnavailable("SQL Server archive copy was incomplete.")
        held.flush()
        digest, _ = _hash(held, deadline)
        if type(archive_digest) is not str or digest != archive_digest:
            raise CoreStorageUnavailable("SQL Server archive differs from retained provenance.")
        try:
            with zipfile.ZipFile(held) as packed:
                catalog, sequences, files = _header(
                    packed,
                    fingerprint,
                    catalog,
                    runtime_user=runtime_user,
                    migrations=migrations,
                    expected_profile=expected_profile,
                )
                yield packed, catalog, sequences, files
        except zipfile.BadZipFile, EOFError:
            raise CoreStorageUnavailable("SQL Server native archive is invalid.") from None


def verify_core_archive(
    *,
    archive_path,
    archive_digest,
    fingerprint,
    current_catalog,
    runtime_user,
    native_tool_directory=None,
    migrations=None,
    expected_profile=None,
):
    if type(fingerprint) is not CoreStorageFingerprint:
        raise CoreStorageUnavailable("SQL Server archive requires its exact fingerprint.")
    deadline = time.monotonic() + 300
    with _verified_archive(
        archive_path,
        archive_digest,
        fingerprint,
        current_catalog,
        deadline,
        runtime_user=runtime_user,
        migrations=migrations,
        expected_profile=expected_profile,
    ) as (packed, *_):
        # Consume CRC verification in bounded chunks, without opening any SQL writer.
        with packed.open("database.bak") as stream:
            while stream.read(_CHUNK):
                _deadline(deadline)
        return fingerprint


def _workspace(connection):
    name = recovery_database(connection.destination.database)
    facts = row(
        connection,
        "SELECT name,state,user_access,is_read_only,is_trustworthy_on,is_db_chaining_on,"
        "snapshot_isolation_state,CASE WHEN owner_sid=SUSER_SID() THEN 1 ELSE 0 END AS owned "
        "FROM sys.databases WHERE name=%(name)s",
        {"name": name},
    )
    if facts != {
        "name": name,
        "state": 0,
        "user_access": 2,
        "is_read_only": False,
        "is_trustworthy_on": False,
        "is_db_chaining_on": False,
        "snapshot_isolation_state": 1,
        "owned": 1,
    }:
        raise CoreStorageUnavailable(
            "SQL Server recovery requires its preprovisioned restricted database."
        )
    if rows(
        connection, "SELECT name FROM " + identifier(name) + ".sys.objects WHERE is_ms_shipped=0"
    ):
        raise CoreStorageUnavailable(
            "SQL Server recovery workspace is not empty; inspect retained state."
        )
    if rows(
        connection,
        "SELECT name FROM " + identifier(name) + ".sys.database_principals "
        "WHERE type IN ('S','U','G','E','X') AND name NOT IN ('dbo','guest','INFORMATION_SCHEMA','sys')",
    ):
        raise CoreStorageUnavailable("SQL Server recovery workspace has an unrelated principal.")
    return name, _files(connection, name)


def _verify_in_workspace(lease, media, files, fingerprint, shared, deadline):
    connection, source = lease._connection, lease._connection.destination.database
    _require_operator(connection)
    workspace, targets = _workspace(connection)
    with shared.create() as empty:
        _backup(connection, workspace, empty, deadline)
        _restore(connection, workspace, media, files, targets, deadline)
        if _command(
            connection,
            "DBCC CHECKDB(" + identifier(workspace) + ") WITH NO_INFOMSGS,ALL_ERRORMSGS",
            deadline=deadline,
        ):
            raise CoreStorageUnavailable("SQL Server native database verification failed.")
        revision = getattr(
            lease, "_source_revision", getattr(lease._namespace, "expected_revision", None)
        )
        with native_snapshot(
            lease,
            connection,
            fingerprint.history,
            revision,
            timeout=max(1, min(300, math.ceil(deadline - time.monotonic()))),
            admission_migration_digest=getattr(lease, "_source_migration", None),
        ) as snapshot:
            if snapshot.fingerprint() != fingerprint:
                raise CoreStorageUnavailable(
                    "SQL Server recovered database differs from its backup fingerprint."
                )
        _restore(connection, workspace, empty, _logical(targets), targets, deadline)
        _command(connection, "USE " + identifier(source), deadline=deadline)
        if _workspace(connection) != (workspace, targets):
            raise CoreStorageUnavailable("SQL Server recovery workspace reset differs.")
        lease._require_open()
        empty.remove()


class PreparedNativeReplacement:
    def __init__(self, lease, fingerprint, media, files, targets, catalog, deadline):
        self._lease, self._fingerprint, self._media = lease, fingerprint, media
        self._files, self._targets, self._catalog, self._deadline = (
            files,
            targets,
            catalog,
            deadline,
        )
        self._closed = self._entered = self._completed = False

    def _require_open(self):
        if self._closed:
            raise CoreStorageUnavailable("Prepared SQL Server replacement is closed.")
        _deadline(self._deadline)
        self._lease._require_open()
        self._media.require_held()

    def replace(self):
        self._require_open()
        if self._entered:
            raise CoreStorageUnavailable("SQL Server replacement cannot be dispatched again.")
        connection = self._lease._connection
        if (
            in_transaction(connection)
            or require_catalog(connection) != self._catalog
            or _files(connection) != self._targets
        ):
            raise CoreStorageUnavailable("SQL Server replacement target changed after preparation.")
        self._entered = True
        try:
            _restore(
                connection,
                connection.destination.database,
                self._media,
                self._files,
                self._targets,
                self._deadline,
            )
            actual = self._lease.confirm_replacement(
                self._fingerprint,
                timeout=max(1, min(300, math.ceil(self._deadline - time.monotonic()))),
            )
            self._completed = True
            return actual
        except BaseException as error:
            self._lease._unknown = True
            if not isinstance(error, Exception):
                error.add_note("SQL Server replacement requires inspection before further action.")
                raise
            raise NativeRestoreOutcomeUnknown(
                "SQL Server native replacement requires exact inspection; it was not replayed."
            ) from None

    def close(self):
        self._closed = True


@contextmanager
def prepare_replacement(
    lease,
    *,
    archive_path,
    expected_archive_digest,
    expected_fingerprint,
    timeout=300,
    native_tool_directory=None,
):
    if (
        type(timeout) is not int
        or not 1 <= timeout <= 300
        or type(expected_fingerprint) is not CoreStorageFingerprint
    ):
        raise CoreStorageUnavailable(
            "SQL Server replacement requires bounded exact backup custody."
        )
    lease._require_open()
    expected, current = expected_fingerprint.history, lease._candidate_history
    if (expected.identity, expected.anchor_id, expected.anchor_digest) != (
        current.identity,
        current.anchor_id,
        current.anchor_digest,
    ):
        raise CoreStorageUnavailable("SQL Server replacement belongs to another instance.")
    deadline = time.monotonic() + timeout
    connection = lease._connection
    catalog, targets = require_catalog(connection), _files(connection)
    with (
        _verified_archive(
            archive_path,
            expected_archive_digest,
            expected_fingerprint,
            catalog,
            deadline,
            runtime_user=lease._namespace._runtime.user,
        ) as (packed, _, _, files),
        shared_media(connection.destination.backup_media) as shared,
        shared.create() as media,
    ):
        with packed.open("database.bak") as source:
            while chunk := source.read(_CHUNK):
                _deadline(deadline)
                if media.stream.write(chunk) != len(chunk):
                    raise CoreStorageUnavailable("SQL Server native staging write was incomplete.")
        media.stream.flush()
        os.fsync(media.stream.fileno())
        media.seal()
        _verify_in_workspace(lease, media, files, expected_fingerprint, shared, deadline)
        prepared = PreparedNativeReplacement(
            lease, expected_fingerprint, media, files, targets, catalog, deadline
        )
        try:
            yield prepared
            if not prepared._entered or prepared._completed:
                media.remove()
        finally:
            prepared.close()


def finish_native_restoration(connection):
    """Restore SQL access while the caller still owns exclusion and closed admission.

    Personal publication calls this before its history transaction. A lost commit
    acknowledgment can then reconcile the history without a separate access-mode
    mutation after publication. SQL access does not publish Core's host admission.
    """
    facts = row(connection, "SELECT user_access FROM sys.databases WHERE database_id=DB_ID()")
    if facts == {"user_access": 0}:
        return
    if facts != {"user_access": 2}:
        raise CoreStorageUnavailable("SQL Server recovery access mode changed.")
    _command(
        connection,
        "ALTER DATABASE " + identifier(connection.destination.database) + " SET MULTI_USER",
        deadline=time.monotonic() + 30,
    )
