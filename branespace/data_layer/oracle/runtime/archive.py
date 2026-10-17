"""Typed Core-only Oracle archives; no executable SQL is accepted from an archive."""

import hashlib
import json
import math
import os
import stat
import struct
import tempfile
import time
from array import array
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import oracledb

from branespace.data_layer.oracle.agents.memory.native_layout import create_generation_sql
from branespace.data_layer.oracle.database.catalog import (
    fixed_catalog,
    identifier,
    native_definition,
    require_catalog,
    sequence_states,
    validate_native_manifest,
    vector_dimensions,
)
from branespace.data_layer.oracle.database.snapshot import (
    _part,
    _value,
    context_rows,
    table_columns,
)
from branespace.data_layer.oracle.database.statements import execute, rows
from branespace.data_layer.oracle.extensions.record_recovery import (
    create_record_objects,
    drop_record_objects,
    restore_record_grants,
)
from branespace.data_layer.oracle.extensions.record_recovery import (
    validate_manifest as validate_record_manifest,
)
from branespace.data_layer.oracle.models.native_vector_indexes import create_ivf_index_sql
from branespace.data_layer.oracle.models.native_vector_layout import INDEX_RECIPE, create_layout_sql
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from branespace.kernel.domain.substrate.storage import (
    CoreStorageFingerprint,
    CoreStorageUnavailable,
    storage_payload_digest,
)

TOOL_VERSION = "branespace-oracle-logical-v4"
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
        raise CoreStorageUnavailable("Oracle recovery deadline elapsed.")


@contextmanager
def _archive(path, *, create=False):
    if not isinstance(path, Path) or not path.is_absolute():
        raise CoreStorageUnavailable("Oracle archive requires an absolute protected path.")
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
            raise CoreStorageUnavailable("Oracle archive custody is unavailable.")
        with os.fdopen(descriptor, "r+b" if create else "rb") as stream:
            descriptor = None
            yield stream
    except OSError:
        raise CoreStorageUnavailable("Oracle archive custody is unavailable.") from None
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
        raise CoreStorageUnavailable("Oracle archive row exceeds its 64 MiB encoded bound.")
    stream.write(raw)


def _read(stream, deadline):
    _deadline(deadline)
    raw = stream.readline(_MAX_LINE + 1)
    if not raw or len(raw) > _MAX_LINE or not raw.endswith(b"\n"):
        raise CoreStorageUnavailable("Oracle archive record is truncated or exceeds its bound.")
    try:
        return json.loads(
            raw,
            object_pairs_hook=json_object_without_duplicate_keys,
            parse_constant=lambda _value: (_ for _ in ()).throw(ValueError()),
        )
    except ValueError, TypeError, UnicodeError, RecursionError:
        raise CoreStorageUnavailable("Oracle archive record is invalid.") from None


def _encode(value):
    # The same tags drive fingerprints and archives. Float hex preserves the
    # exact binary value, including signed zero; NUMBER uses decimal text.
    encoded = _value(value)
    return [encoded[:1].decode("ascii"), encoded[1:].decode("utf-8")]


def _decode(value, column):
    if type(value) is not list or len(value) != 2 or any(type(item) is not str for item in value):
        raise CoreStorageUnavailable("Oracle archive value shape is invalid.")
    tag, text = value
    kind = column["data_type"]
    try:
        if tag == "N" and text == "":
            result = None
        elif tag == "S" and kind in {"VARCHAR2", "CHAR", "CLOB"}:
            result = text
        elif tag == "I" and kind == "NUMBER":
            result = int(text)
        elif tag == "D" and kind == "NUMBER":
            result = Decimal(text)
        elif tag == "X" and kind == "RAW":
            result = bytes.fromhex(text)
        elif tag == "F" and kind == "BINARY_DOUBLE":
            result = float.fromhex(text)
            if not math.isfinite(result):
                raise ValueError
        elif tag == "V" and kind == "VECTOR":
            dimensions = vector_dimensions(column)
            if not 8 <= len(text) <= 65_536 or len(text) % 8:
                raise ValueError
            raw = bytes.fromhex(text)
            count = len(raw) // 4
            if len(raw) * 2 != len(text) or (dimensions is not None and count != dimensions):
                raise ValueError
            result = array("f", struct.unpack(f"<{count}f", raw))
        else:
            raise ValueError
        if _encode(result) != value:
            raise ValueError
        return result
    except ValueError, ArithmeticError:
        raise CoreStorageUnavailable("Oracle archive value is invalid.") from None


def export_core(snapshot, archive_path):
    snapshot.require_active()
    fingerprint = snapshot.fingerprint()
    catalog = require_catalog(snapshot._connection, transactions=snapshot._transactions)
    sequences = sequence_states(snapshot._connection)
    header = {
        "format": TOOL_VERSION,
        "fingerprint": fingerprint.to_payload(),
        "sequences": sequences,
        "catalog": catalog,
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
            raise CoreStorageUnavailable("Oracle sequence changed during excluded export.")
        snapshot.require_open()
    return NativeCoreArchive(fingerprint, digest, size)


def _records(stream, catalog, fingerprint, deadline):
    """Parse a finite table roster and stream typed records in archive order."""
    for table, expected_count in fingerprint.table_counts:
        if _read(stream, deadline) != ["table", table]:
            raise CoreStorageUnavailable("Oracle archive table roster differs.")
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
                raise CoreStorageUnavailable("Oracle archive row inventory differs.")
            yield (
                table,
                tuple(
                    _decode(value, column) for value, column in zip(record[1], columns, strict=True)
                ),
            )
        if _read(stream, deadline) != ["end", table]:
            raise CoreStorageUnavailable("Oracle archive table count differs.")
    if _read(stream, deadline) != ["complete"] or stream.read(1):
        raise CoreStorageUnavailable("Oracle archive contains unexpected trailing records.")


def _header(stream, fingerprint, deadline):
    stream.seek(0)
    header = _read(stream, deadline)
    # JSON round-trip canonicalizes dataclass tuples to the archive's lists.
    expected = json.loads(json.dumps(fingerprint.to_payload()))
    if (
        type(header) is not dict
        or set(header) != {"format", "fingerprint", "sequences", "catalog"}
        or header["format"] != TOOL_VERSION
        or header["fingerprint"] != expected
        or storage_payload_digest(header["sequences"]) != fingerprint.sequences_digest
        or storage_payload_digest(header["catalog"]) != fingerprint.schema_digest
    ):
        raise CoreStorageUnavailable("Oracle archive differs from its admitted fingerprint.")
    return header


def _verify(stream, catalog, fingerprint, deadline):
    header = _header(stream, fingerprint, deadline)
    if (
        header["catalog"] != catalog
        or storage_payload_digest(catalog) != fingerprint.schema_digest
        or [table for table, _count in fingerprint.table_counts]
        != sorted(item["table_name"] for item in catalog["tables"])
    ):
        raise CoreStorageUnavailable("Oracle archive requires the exact admitted schema.")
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
            for item in sequences
        )
        or sorted((item["table_name"], item["column_name"]) for item in sequences)
        != sorted(expected_sequences)
    ):
        raise CoreStorageUnavailable("Oracle archive identity sequence roster differs.")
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
                    raise CoreStorageUnavailable("Oracle archive row order differs.")
                _part(digest, b"row")
                for value in values:
                    _part(digest, _value(value))
            _part(digest, str(count).encode("ascii"))
        if next(records, None) is not None or digest.hexdigest() != fingerprint.rows_digest:
            raise CoreStorageUnavailable("Oracle archive row content differs from its fingerprint.")
    except StopIteration:
        raise CoreStorageUnavailable("Oracle archive row inventory is incomplete.") from None
    finally:
        records.close()
    return sequences


def _archive_catalog(header, current, runtime_user):
    """Authenticate fixed DDL against the current adapter; dynamic DDL is generated locally."""
    catalog = header["catalog"]
    if type(catalog) is not dict or set(catalog) - {"native_vectors", "record_fields"} != set(
        current
    ) - {"native_vectors", "record_fields"}:
        raise CoreStorageUnavailable("Oracle archive catalog shape is invalid.")
    try:
        record_fields = validate_record_manifest(
            catalog.get("record_fields", []), runtime_user=runtime_user
        )
        objects = validate_native_manifest(
            catalog.get("native_vectors", []),
            table_names=[item["table_name"] for item in catalog["tables"]],
            record_fields=record_fields,
            runtime_user=runtime_user,
        )
        if fixed_catalog(catalog) != fixed_catalog(current):
            raise CoreStorageUnavailable(
                "Oracle archive fixed schema differs from its admitted profile."
            )
        for obj in objects:
            if not obj["present"]:
                continue
            columns = table_columns(catalog, obj["table"])
            expected = native_definition(obj)["columns"]
            if len(columns) != len(expected) or any(
                c["column_name"] != name
                or c["data_type"] != kind
                or c["nullable"] != "N"
                or (kind == "VECTOR" and vector_dimensions(c) != size)
                for c, (name, kind, size) in zip(columns, expected, strict=True)
            ):
                raise CoreStorageUnavailable(
                    "Oracle archive native columns differ from their recipe."
                )
    except KeyError, TypeError, ValueError:
        raise CoreStorageUnavailable("Oracle archive catalog is invalid.") from None
    return catalog


def _create_native_table(connection, obj):
    if obj["family"] == "message":
        statement = create_layout_sql(
            SimpleNamespace(
                job_id=obj["identity"],
                vector_space=ModelEmbeddingVectorSpace.from_payload(obj["vector_space"]),
            )
        )
    else:
        statement = create_generation_sql(native_definition(obj))
    execute(connection, statement)


def _create_native_index(connection, obj):
    # Rebuild the physical index from its admitted recipe; the logical archive
    # preserves vector bits and index semantics, not Oracle's internal pages.
    recipe = dict(INDEX_RECIPE, neighbor_partitions=obj["partitions"])
    execute(
        connection,
        create_ivf_index_sql(table=obj["table"], index=obj["table"] + "_A", recipe=recipe),
    )


class PreparedNativeReplacement:
    def __init__(self, lease, archive, fingerprint, catalog, current_catalog, sequences, deadline):
        self._lease, self._archive, self._fingerprint = lease, archive, fingerprint
        self._catalog, self._sequences, self._deadline = catalog, sequences, deadline
        self._current_catalog = current_catalog
        self._closed = self._entered = False

    def _require_open(self):
        if self._closed:
            raise CoreStorageUnavailable("Prepared Oracle replacement is closed.")
        _deadline(self._deadline)
        self._lease._require_open()

    def replace(self):
        self._require_open()
        if self._entered:
            raise CoreStorageUnavailable("Oracle replacement cannot be dispatched again.")
        connection = self._lease._connection
        if (
            connection.transaction_in_progress
            or require_catalog(connection) != self._current_catalog
        ):
            raise CoreStorageUnavailable("Oracle replacement target changed after preparation.")
        self._entered = True
        try:
            # No CASCADE: an external foreign reference prevents destruction.
            # DDL commits independently; any entered failure remains closed.
            for obj in self._current_catalog.get("native_vectors", ()):
                if obj["present"]:
                    self._require_open()
                    execute(connection, "DROP TABLE " + identifier(obj["table"]) + " PURGE")
            for obj in self._catalog.get("native_vectors", ()):
                if obj["present"]:
                    self._require_open()
                    _create_native_table(connection, obj)
                    if obj["indexed"] and obj["partitions"] == 1:
                        _create_native_index(connection, obj)
            drop_record_objects(
                connection,
                self._current_catalog.get("record_fields", []),
                require_current=self._require_open,
            )
            create_record_objects(
                connection,
                self._catalog.get("record_fields", []),
                require_current=self._require_open,
            )
            foreign = rows(
                connection,
                "SELECT table_name,constraint_name FROM user_constraints WHERE "
                "constraint_type='R' ORDER BY table_name,constraint_name",
            )
            triggers = rows(
                connection, "SELECT trigger_name FROM user_triggers ORDER BY trigger_name"
            )
            for item in triggers:
                self._require_open()
                execute(
                    connection, "ALTER TRIGGER " + identifier(item["trigger_name"]) + " DISABLE"
                )
            for item in foreign:
                self._require_open()
                execute(
                    connection,
                    "ALTER TABLE "
                    + identifier(item["table_name"])
                    + " DISABLE CONSTRAINT "
                    + identifier(item["constraint_name"]),
                )
            for item in self._catalog["identities"]:
                self._require_open()
                execute(
                    connection,
                    "ALTER TABLE "
                    + identifier(item["table_name"])
                    + " MODIFY ("
                    + identifier(item["column_name"])
                    + " GENERATED BY DEFAULT AS IDENTITY)",
                )
            # All row replacement is one native transaction. DDL before/after
            # it commits independently; any interruption keeps admission closed.
            for table, _count in self._fingerprint.table_counts:
                self._require_open()
                execute(connection, "DELETE FROM " + identifier(table))
            _header(self._archive, self._fingerprint, self._deadline)
            records = _records(self._archive, self._catalog, self._fingerprint, self._deadline)
            try:
                for table, values in records:
                    self._require_open()
                    columns = table_columns(self._catalog, table)
                    parameters = [
                        connection.createlob(oracledb.DB_TYPE_CLOB, value)
                        if column["data_type"] == "CLOB" and value is not None
                        else value
                        for column, value in zip(columns, values, strict=True)
                    ]
                    execute(
                        connection,
                        "INSERT INTO "
                        + identifier(table)
                        + " ("
                        + ",".join(identifier(item["column_name"]) for item in columns)
                        + ") VALUES ("
                        + ",".join(":" + str(index + 1) for index in range(len(columns)))
                        + ")",
                        parameters,
                    )
            finally:
                records.close()
            connection.commit()
            for item in self._catalog["identities"]:
                self._require_open()
                counter = next(
                    value["last_number"]
                    for value in self._sequences
                    if (value["table_name"], value["column_name"])
                    == (item["table_name"], item["column_name"])
                )
                cache = "NOCACHE" if item["cache_size"] == 0 else "CACHE " + str(item["cache_size"])
                execute(
                    connection,
                    "ALTER TABLE "
                    + identifier(item["table_name"])
                    + " MODIFY ("
                    + identifier(item["column_name"])
                    + f" GENERATED ALWAYS AS IDENTITY (START WITH {counter} INCREMENT BY 1 "
                    + f"MINVALUE {item['min_value']} MAXVALUE {item['max_value']} {cache} NOCYCLE NOORDER))",
                )
            for item in foreign:
                self._require_open()
                execute(
                    connection,
                    "ALTER TABLE "
                    + identifier(item["table_name"])
                    + " ENABLE VALIDATE CONSTRAINT "
                    + identifier(item["constraint_name"]),
                )
            for item in triggers:
                self._require_open()
                execute(connection, "ALTER TRIGGER " + identifier(item["trigger_name"]) + " ENABLE")
                # ALTER TABLE invalidates dependent triggers; enabling alone
                # does not recompile them. Exact catalog readback must see all
                # enforcement valid before this replacement can be confirmed.
                execute(
                    connection, "ALTER TRIGGER " + identifier(item["trigger_name"]) + " COMPILE"
                )
            for obj in self._catalog.get("native_vectors", ()):
                self._require_open()
                if obj["indexed"] and obj["partitions"] == 8:
                    _create_native_index(connection, obj)
                if obj["granted"]:
                    execute(
                        connection,
                        "GRANT SELECT,INSERT,DELETE ON "
                        + identifier(obj["table"])
                        + " TO "
                        + identifier(obj["runtime_user"]),
                    )
            restore_record_grants(
                connection,
                self._catalog.get("record_fields", []),
                require_current=self._require_open,
            )
            remaining = int(self._deadline - time.monotonic())
            if remaining < 1:
                raise CoreStorageUnavailable("Oracle replacement inspection deadline elapsed.")
            return self._lease.confirm_replacement(self._fingerprint, timeout=min(remaining, 300))
        except BaseException as error:
            self._lease._unknown = True
            if not isinstance(error, Exception):
                error.add_note("Oracle replacement requires inspection before any further action.")
                raise
            raise NativeRestoreOutcomeUnknown(
                "Oracle replacement outcome requires exact inspection."
            ) from None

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
        raise CoreStorageUnavailable("Oracle replacement requires bounded exact backup custody.")
    lease._require_open()
    expected, current = expected_fingerprint.history, lease._candidate_history
    if (expected.identity, expected.anchor_id, expected.anchor_digest) != (
        current.identity,
        current.anchor_id,
        current.anchor_digest,
    ):
        raise CoreStorageUnavailable("Oracle replacement belongs to another deployment.")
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
            raise CoreStorageUnavailable("Oracle archive differs from retained provenance.")
        archived_catalog = _archive_catalog(
            _header(archive, expected_fingerprint, deadline),
            catalog,
            lease._namespace._runtime.user.upper(),
        )
        sequences = _verify(archive, archived_catalog, expected_fingerprint, deadline)
        prepared = PreparedNativeReplacement(
            lease, archive, expected_fingerprint, archived_catalog, catalog, sequences, deadline
        )
        try:
            yield prepared
        finally:
            prepared.close()
