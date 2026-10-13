"""Typed Core-only SQLServer archives; no executable SQL is accepted from an archive."""

import hashlib
import json
import math
import os
import stat
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from branespace.data_layer.sqlserver.database.catalog import (
    identifier,
    require_catalog,
    sequence_states,
)
from branespace.data_layer.sqlserver.database.snapshot import (
    _part,
    _value,
    context_rows,
    table_columns,
)
from branespace.data_layer.sqlserver.database.statements import execute
from branespace.data_layer.sqlserver.transactions.unit_of_work import in_transaction
from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from branespace.kernel.domain.substrate.storage import (
    CoreStorageFingerprint,
    CoreStorageUnavailable,
    storage_payload_digest,
)

TOOL_VERSION = "branespace-sqlserver-logical-v1"
_MAX_LINE = 64 * 1024 * 1024


class NativeRestoreOutcomeUnknown(CoreStorageUnavailable):
    """A replacement was entered; inspection, never automatic retry, must follow."""


@dataclass(frozen=True, slots=True)
class NativeCoreArchive:
    fingerprint: CoreStorageFingerprint
    archive_digest: str
    size: int
    tool_version: str = TOOL_VERSION


def _deadline(deadline):
    if time.monotonic() >= deadline:
        raise CoreStorageUnavailable("SQLServer recovery deadline elapsed.")


@contextmanager
def _archive(path, *, create=False):
    if not isinstance(path, Path) or not path.is_absolute():
        raise CoreStorageUnavailable("SQLServer archive requires an absolute protected path.")
    flags = os.O_NOFOLLOW | os.O_NONBLOCK
    flags |= os.O_RDWR | os.O_CREAT | os.O_EXCL if create else os.O_RDONLY
    descriptor = None
    try:
        descriptor = os.open(path, flags, 0o600)
        facts = os.fstat(descriptor)
        if (
            not stat.S_ISREG(facts.st_mode)
            or facts.st_uid != os.getuid()
            or facts.st_mode & 0o077
            or facts.st_nlink != 1
        ):
            raise CoreStorageUnavailable("SQLServer archive custody is unavailable.")
        with os.fdopen(descriptor, "r+b" if create else "rb") as stream:
            descriptor = None
            yield stream
    except OSError:
        raise CoreStorageUnavailable("SQLServer archive custody is unavailable.") from None
    finally:
        if descriptor is not None:
            os.close(descriptor)


def _hash(stream, deadline):
    stream.seek(0)
    digest, size = hashlib.sha256(), 0
    while chunk := stream.read(1024 * 1024):
        _deadline(deadline)
        digest.update(chunk)
        size += len(chunk)
    stream.seek(0)
    return digest.hexdigest(), size


def _write(stream, value):
    raw = (
        json.dumps(
            value, allow_nan=False, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode("ascii")
        + b"\n"
    )
    if len(raw) > _MAX_LINE:
        raise CoreStorageUnavailable("SQLServer archive row exceeds its 64 MiB encoded bound.")
    stream.write(raw)


def _read(stream, deadline):
    _deadline(deadline)
    raw = stream.readline(_MAX_LINE + 1)
    if not raw or len(raw) > _MAX_LINE or not raw.endswith(b"\n"):
        raise CoreStorageUnavailable("SQLServer archive record is truncated or exceeds its bound.")
    try:
        return json.loads(
            raw,
            object_pairs_hook=json_object_without_duplicate_keys,
            parse_constant=lambda _value: (_ for _ in ()).throw(ValueError()),
        )
    except ValueError, TypeError, UnicodeError, RecursionError:
        raise CoreStorageUnavailable("SQLServer archive record is invalid.") from None


def _encode(value):
    # The same tags drive fingerprints and archives. Float hex preserves the
    # exact binary value, including signed zero; DECIMAL uses decimal text.
    encoded = _value(value)
    return [encoded[:1].decode("ascii"), encoded[1:].decode("utf-8")]


def _decode(value, column):
    if type(value) is not list or len(value) != 2 or any(type(item) is not str for item in value):
        raise CoreStorageUnavailable("SQLServer archive value shape is invalid.")
    tag, text = value
    kind = column["data_type"]
    try:
        if tag == "N" and text == "":
            result = None
        elif tag == "S" and kind in {"nvarchar", "nchar"}:
            result = text
        elif tag == "I" and kind in {"bigint", "tinyint", "int"}:
            result = int(text)
        elif tag == "D" and kind == "decimal":
            result = Decimal(text)
        elif tag == "X" and kind in {"binary", "varbinary"}:
            result = bytes.fromhex(text)
        elif tag == "F" and kind == "float":
            result = float.fromhex(text)
            if not math.isfinite(result):
                raise ValueError
        else:
            raise ValueError
        if _encode(result) != value:
            raise ValueError
        return result
    except ValueError, ArithmeticError:
        raise CoreStorageUnavailable("SQLServer archive value is invalid.") from None


def export_core(snapshot, archive_path):
    snapshot.require_active()
    fingerprint = snapshot.fingerprint()
    catalog = require_catalog(snapshot._connection)
    sequences = sequence_states(snapshot._connection)
    header = {
        "format": TOOL_VERSION,
        "fingerprint": fingerprint.to_payload(),
        "sequences": sequences,
    }
    with _archive(archive_path, create=True) as stream:
        _write(stream, header)
        for table, _count in fingerprint.table_counts:
            _write(stream, ["table", table])
            with context_rows(snapshot._connection, catalog, table) as records:
                for values in records:
                    snapshot.require_open()
                    _write(stream, ["row", [_encode(value) for value in values]])
            _write(stream, ["end", table])
        _write(stream, ["complete"])
        stream.flush()
        os.fsync(stream.fileno())
        digest, size = _hash(stream, snapshot._deadline)
        # Validate the bytes actually retained, not only the pre-export state.
        _verify(stream, catalog, fingerprint, snapshot._deadline)
        if sequence_states(snapshot._connection) != sequences:
            raise CoreStorageUnavailable("SQLServer sequence changed during excluded export.")
        snapshot.require_open()
    return NativeCoreArchive(fingerprint, digest, size)


def _records(stream, catalog, fingerprint, deadline):
    """Parse a finite table roster and stream typed records in archive order."""
    for table, expected_count in fingerprint.table_counts:
        if _read(stream, deadline) != ["table", table]:
            raise CoreStorageUnavailable("SQLServer archive table roster differs.")
        columns = table_columns(catalog, table)
        for _ in range(expected_count):
            record = _read(stream, deadline)
            if (
                type(record) is not list
                or len(record) != 2
                or record[0] != "row"
                or type(record[1]) is not list
                or len(record[1]) != len(columns)
            ):
                raise CoreStorageUnavailable("SQLServer archive row inventory differs.")
            yield (
                table,
                tuple(
                    _decode(value, column) for value, column in zip(record[1], columns, strict=True)
                ),
            )
        if _read(stream, deadline) != ["end", table]:
            raise CoreStorageUnavailable("SQLServer archive table count differs.")
    if _read(stream, deadline) != ["complete"] or stream.read(1):
        raise CoreStorageUnavailable("SQLServer archive contains unexpected trailing records.")


def _header(stream, fingerprint, deadline):
    stream.seek(0)
    header = _read(stream, deadline)
    # JSON round-trip canonicalizes dataclass tuples to the archive's lists.
    expected = json.loads(json.dumps(fingerprint.to_payload()))
    if (
        type(header) is not dict
        or set(header) != {"format", "fingerprint", "sequences"}
        or header["format"] != TOOL_VERSION
        or header["fingerprint"] != expected
        or storage_payload_digest(header["sequences"]) != fingerprint.sequences_digest
    ):
        raise CoreStorageUnavailable("SQLServer archive differs from its admitted fingerprint.")
    return header


def _verify(stream, catalog, fingerprint, deadline):
    header = _header(stream, fingerprint, deadline)
    if storage_payload_digest(catalog) != fingerprint.schema_digest or [
        table for table, _count in fingerprint.table_counts
    ] != sorted(item["table_name"] for item in catalog["tables"]):
        raise CoreStorageUnavailable("SQLServer archive requires the exact admitted schema.")
    sequences = header["sequences"]
    expected_sequences = [
        (item["table_name"], item["column_name"]) for item in catalog["identities"]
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
        raise CoreStorageUnavailable("SQLServer archive identity sequence roster differs.")
    digest = hashlib.sha256()
    records = _records(stream, catalog, fingerprint, deadline)
    try:
        for table, count in fingerprint.table_counts:
            _part(digest, table.encode("ascii"))
            _part(
                digest,
                storage_payload_digest(
                    [item["column_name"] for item in table_columns(catalog, table)]
                ).encode("ascii"),
            )
            for _ in range(count):
                actual, values = next(records)
                if actual != table:
                    raise CoreStorageUnavailable("SQLServer archive row order differs.")
                _part(digest, b"row")
                for value in values:
                    _part(digest, _value(value))
            _part(digest, str(count).encode("ascii"))
        if next(records, None) is not None or digest.hexdigest() != fingerprint.rows_digest:
            raise CoreStorageUnavailable(
                "SQLServer archive row content differs from its fingerprint."
            )
    except StopIteration:
        raise CoreStorageUnavailable("SQLServer archive row inventory is incomplete.") from None
    finally:
        records.close()
    return sequences


class PreparedNativeReplacement:
    def __init__(self, lease, archive, fingerprint, catalog, sequences, deadline):
        self._lease, self._archive, self._fingerprint = lease, archive, fingerprint
        self._catalog, self._sequences, self._deadline = catalog, sequences, deadline
        self._closed = self._entered = False

    def _require_open(self):
        if self._closed:
            raise CoreStorageUnavailable("Prepared SQLServer replacement is closed.")
        _deadline(self._deadline)
        self._lease._require_open()

    def replace(self):
        self._require_open()
        if self._entered:
            raise CoreStorageUnavailable("SQLServer replacement cannot be dispatched again.")
        connection = self._lease._connection
        if in_transaction(connection) or require_catalog(connection) != self._catalog:
            raise CoreStorageUnavailable("SQLServer replacement target changed after preparation.")
        self._entered = True
        try:
            execute(connection, "BEGIN TRANSACTION")
            # SQL Server supports transactional DDL. Disable only this closed
            # Core table roster; checks and triggers are restored before COMMIT.
            namespace = identifier(connection.destination.namespace)
            for table, _count in self._fingerprint.table_counts:
                self._require_open()
                name = namespace + "." + identifier(table)
                execute(connection, "DISABLE TRIGGER ALL ON " + name)
                execute(connection, "ALTER TABLE " + name + " NOCHECK CONSTRAINT ALL")
            for table, _count in self._fingerprint.table_counts:
                self._require_open()
                execute(connection, "DELETE FROM " + namespace + "." + identifier(table))
            _header(self._archive, self._fingerprint, self._deadline)
            records = _records(self._archive, self._catalog, self._fingerprint, self._deadline)
            identity_tables = {item["table_name"] for item in self._catalog["identities"]}
            identity_insert = None
            try:
                for table, values in records:
                    self._require_open()
                    if identity_insert is not None and identity_insert != table:
                        execute(
                            connection,
                            "SET IDENTITY_INSERT "
                            + namespace
                            + "."
                            + identifier(identity_insert)
                            + " OFF",
                        )
                        identity_insert = None
                    if table in identity_tables and identity_insert is None:
                        execute(
                            connection,
                            "SET IDENTITY_INSERT " + namespace + "." + identifier(table) + " ON",
                        )
                        identity_insert = table
                    columns = table_columns(self._catalog, table)
                    execute(
                        connection,
                        "INSERT INTO "
                        + namespace
                        + "."
                        + identifier(table)
                        + " ("
                        + ",".join(identifier(c["column_name"]) for c in columns)
                        + ") VALUES ("
                        + ",".join("%(" + str(index) + ")s" for index in range(1, len(columns) + 1))
                        + ")",
                        values,
                    )
            finally:
                records.close()
            if identity_insert is not None:
                execute(
                    connection,
                    "SET IDENTITY_INSERT " + namespace + "." + identifier(identity_insert) + " OFF",
                )
            for item in self._sequences:
                self._require_open()
                name = namespace + "." + identifier(item["table_name"])
                execute(
                    connection,
                    "DBCC CHECKIDENT ('"
                    + name
                    + "', RESEED,"
                    + str(item["last_number"] - 1)
                    + ") WITH NO_INFOMSGS",
                )
            for table, _count in self._fingerprint.table_counts:
                self._require_open()
                name = namespace + "." + identifier(table)
                execute(connection, "ALTER TABLE " + name + " WITH CHECK CHECK CONSTRAINT ALL")
                execute(connection, "ENABLE TRIGGER ALL ON " + name)
            from branespace.data_layer.sqlserver.transactions.unit_of_work import (
                SQLServerUnitOfWork,
            )

            SQLServerUnitOfWork(connection)._validate_deferred_references()
            self._require_open()
            execute(connection, "COMMIT TRANSACTION")
            remaining = int(self._deadline - time.monotonic())
            if remaining < 1:
                raise CoreStorageUnavailable("SQLServer replacement inspection deadline elapsed.")
            return self._lease.confirm_replacement(self._fingerprint, timeout=min(remaining, 300))
        except BaseException as error:
            self._lease._unknown = True
            cleanup_unknown = False
            try:
                execute(connection, "IF @@TRANCOUNT>0 ROLLBACK TRANSACTION")
            except BaseException:
                try:
                    connection.close()
                except BaseException:
                    cleanup_unknown = True
            if not isinstance(error, Exception):
                error.add_note(
                    "SQLServer replacement requires inspection before any further action."
                )
                raise
            unknown = NativeRestoreOutcomeUnknown(
                "SQLServer replacement outcome requires exact inspection."
            )
            if cleanup_unknown:
                unknown.add_note("SQLServer recovery connection cleanup could not be confirmed.")
            raise unknown from None

    def close(self):
        self._closed = True


@contextmanager
def prepare_replacement(
    lease, *, archive_path, expected_archive_digest, expected_fingerprint, timeout=300
):
    if (
        type(timeout) is not int
        or not 1 <= timeout <= 300
        or type(expected_fingerprint) is not CoreStorageFingerprint
    ):
        raise CoreStorageUnavailable("SQLServer replacement requires bounded exact backup custody.")
    lease._require_open()
    expected, current = expected_fingerprint.history, lease._candidate_history
    if (expected.identity, expected.anchor_id, expected.anchor_digest) != (
        current.identity,
        current.anchor_id,
        current.anchor_digest,
    ):
        raise CoreStorageUnavailable("SQLServer replacement belongs to another deployment.")
    deadline = time.monotonic() + timeout
    catalog = require_catalog(lease._connection)
    with _archive(archive_path) as source, tempfile.TemporaryFile() as archive:
        # An inode is not immutable. Authenticate a private, unlinked copy and
        # retain that exact descriptor through dispatch, never reopen the path.
        while chunk := source.read(1024 * 1024):
            _deadline(deadline)
            archive.write(chunk)
        archive.flush()
        digest, _size = _hash(archive, deadline)
        if type(expected_archive_digest) is not str or digest != expected_archive_digest:
            raise CoreStorageUnavailable("SQLServer archive differs from retained provenance.")
        sequences = _verify(archive, catalog, expected_fingerprint, deadline)
        prepared = PreparedNativeReplacement(
            lease, archive, expected_fingerprint, catalog, sequences, deadline
        )
        try:
            yield prepared
        finally:
            prepared.close()
