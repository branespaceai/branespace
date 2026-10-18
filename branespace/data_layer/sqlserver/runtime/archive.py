"""Schema-scoped native SQL Server bulk archives under existing recovery custody."""

import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import tempfile
import time
import zipfile
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path

from branespace.data_layer.sqlserver.database.catalog import (
    identifier,
    require_catalog,
    sequence_states,
)
from branespace.data_layer.sqlserver.database.statements import execute
from branespace.data_layer.sqlserver.extensions.record_recovery import (
    archive_record_catalog,
    drop_later_record_tables,
    reconstruct_record_tables,
)
from branespace.data_layer.sqlserver.transactions.unit_of_work import (
    SQLServerUnitOfWork,
    in_transaction,
)
from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from branespace.kernel.domain.substrate.storage import (
    CoreStorageFingerprint,
    CoreStorageUnavailable,
    storage_payload_digest,
)

TOOL_VERSION = "branespace-sqlserver-native-bcp-v1"
_CHUNK = 1024 * 1024
_MAX_METADATA = 16 * 1024 * 1024


class NativeRestoreOutcomeUnknown(CoreStorageUnavailable):
    """Replacement entered; exact inspection, never automatic replay, must follow."""


@dataclass(frozen=True, slots=True)
class NativeCoreArchive:
    fingerprint: CoreStorageFingerprint
    archive_digest: str
    size: int
    tool_version: str = TOOL_VERSION


def _deadline(deadline):
    if time.monotonic() >= deadline:
        raise CoreStorageUnavailable("SQL Server recovery deadline elapsed.")


@dataclass(frozen=True)
class SQLServerTools:
    bcp: Path

    def _command(self, arguments):
        if not isinstance(self.bcp, Path) or not self.bcp.is_absolute():
            raise CoreStorageUnavailable("Native SQL Server tool path must be absolute.")
        return [str(self.bcp), *arguments]

    def _run(self, arguments, *, deadline, password=None, metadata=False):
        _deadline(deadline)
        if password is not None and (
            type(password) is not str or not password or any(c in password for c in "\x00\r\n")
        ):
            raise CoreStorageUnavailable("Native SQL Server password input is unsupported.")
        process = None
        with (
            tempfile.TemporaryFile() as credentials,
            tempfile.TemporaryFile() as output,
            tempfile.TemporaryFile() as errors,
        ):
            if password is not None:
                credentials.write(password.encode("utf-8") + b"\n")
                credentials.seek(0)
            environment = {"LC_ALL": "C.UTF-8", "PATH": os.defpath}
            if os.name == "nt" and os.environ.get("SYSTEMROOT"):
                environment["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
            try:
                process = subprocess.Popen(
                    self._command(arguments),
                    stdin=credentials if password is not None else subprocess.DEVNULL,
                    stdout=output,
                    stderr=errors,
                    env=environment,
                    close_fds=True,
                    start_new_session=True,
                )
                code = process.wait(timeout=max(0.001, deadline - time.monotonic()))
                if code:
                    output.seek(0)
                    errors.seek(0)
                    # BCP failures can include row data. Keep only numeric native codes.
                    codes = re.findall(
                        rb"NativeError\s*=\s*(-?[0-9]{1,10})\b",
                        output.read(8192) + errors.read(8192),
                    )
                    details = ",".join(value.decode("ascii") for value in codes[:4]) or "unknown"
                    raise CoreStorageUnavailable(
                        f"Native SQL Server bulk copy failed (exit {code}; server codes {details})."
                    )
                if not metadata:
                    return b""
                output.seek(0)
                value = output.read(8193)
                if len(value) > 8192:
                    raise CoreStorageUnavailable("Native SQL Server metadata is excessive.")
                return value
            except OSError, subprocess.SubprocessError:
                raise CoreStorageUnavailable(
                    "Native SQL Server operation was not confirmed."
                ) from None
            finally:
                if process is not None and process.poll() is None:
                    with suppress(ProcessLookupError):
                        if os.name == "posix":
                            os.killpg(process.pid, signal.SIGKILL)
                        else:
                            process.kill()
                    while process.poll() is None:
                        try:
                            process.wait()
                        except KeyboardInterrupt:
                            continue

    def version(self, *, deadline):
        value = self._run(["-v"], deadline=deadline, metadata=True)
        match = re.search(rb"\bVersion:\s*(18\.[0-9]+\.[0-9]+\.[0-9]+)\b", value)
        if match is None:
            raise CoreStorageUnavailable("Native SQL Server recovery requires BCP 18.")
        return match[1].decode("ascii")

    def transfer(self, direction, destination, table, path, *, deadline):
        if direction not in {"out", "in"} or not isinstance(path, Path) or not path.is_absolute():
            raise CoreStorageUnavailable("Native SQL Server transfer is invalid.")
        try:
            password = destination.password()
        except Exception:
            raise CoreStorageUnavailable("Native SQL Server credential is unavailable.") from None
        # Table-form BCP import parses owner.table itself; SQL bracket quoting becomes a literal name.
        identifier(destination.namespace)
        identifier(table)
        target, operation = destination.namespace + "." + table, direction
        if direction == "out":
            # The personal capture owner holds the ordinary writer gate. A
            # separate native reader must see committed rows without waiting on
            # that lock or exposing an uncommitted replacement. All tables are
            # stable under capture exclusion; each query uses a native snapshot.
            target = (
                "SET TRANSACTION ISOLATION LEVEL SNAPSHOT; SELECT * FROM "
                + identifier(destination.namespace)
                + "."
                + identifier(table)
            )
            operation = "queryout"
        arguments = [
            target,
            operation,
            str(path),
            "-S",
            f"tcp:{destination.host},{destination.port}",
            "-d",
            destination.database,
            "-U",
            destination.user,
            "-n",
            "-q",
            "-l",
            "5",
            "-m",
            "1",
            "-Yo" if destination.local_tcp else "-Ys",
        ]
        if destination.tls_server_name:
            arguments += ["-H", destination.tls_server_name]
        if direction == "in":
            arguments += ["-E", "-k"]
        self._run(arguments, deadline=deadline, password=password)


def _tools(directory=None):
    found = (
        shutil.which("bcp")
        if directory is None
        else Path(directory) / ("bcp.exe" if os.name == "nt" else "bcp")
    )
    if found is None or not Path(found).is_absolute():
        raise CoreStorageUnavailable("Install Microsoft BCP tools or select their directory.")
    return SQLServerTools(Path(found))


@contextmanager
def _archive(path, *, create=False):
    if not isinstance(path, Path) or not path.is_absolute():
        raise CoreStorageUnavailable("SQL Server archive requires an absolute private path.")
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
            raise CoreStorageUnavailable("SQL Server archive custody is unavailable.")
        with os.fdopen(descriptor, "r+b" if create else "rb") as stream:
            descriptor = None
            yield stream
    except OSError:
        raise CoreStorageUnavailable("SQL Server archive custody is unavailable.") from None
    finally:
        if descriptor is not None:
            os.close(descriptor)


def _hash(stream, deadline):
    stream.seek(0)
    digest, size = hashlib.sha256(), 0
    while chunk := stream.read(_CHUNK):
        _deadline(deadline)
        digest.update(chunk)
        size += len(chunk)
    stream.seek(0)
    return digest.hexdigest(), size


def _member(table):
    identifier(table)
    return "tables/" + table + ".bcp"


def export_core(snapshot, archive_path, *, native_tool_directory=None):
    snapshot.require_active()
    tools = _tools(native_tool_directory)
    version = tools.version(deadline=snapshot._deadline)
    fingerprint = snapshot.fingerprint()
    catalog = require_catalog(snapshot._connection)
    sequences = sequence_states(snapshot._connection)
    raw = json.dumps(
        {
            "format": TOOL_VERSION,
            "native_version": version,
            "fingerprint": fingerprint.to_payload(),
            "catalog": catalog,
            "sequences": sequences,
        },
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("ascii")
    if len(raw) > _MAX_METADATA:
        raise CoreStorageUnavailable("SQL Server backup metadata is excessive.")
    with (
        tempfile.TemporaryDirectory(prefix="brane-bcp-") as folder,
        _archive(archive_path, create=True) as stream,
    ):
        with zipfile.ZipFile(
            stream, "w", compression=zipfile.ZIP_STORED, allowZip64=True
        ) as packed:
            metadata = zipfile.ZipInfo("metadata.json")
            metadata.create_system = 3
            metadata.external_attr = (stat.S_IFREG | 0o600) << 16
            packed.writestr(metadata, raw)
            for table, count in fingerprint.table_counts:
                snapshot.require_open()
                path = Path(folder).resolve() / (table + ".bcp")
                with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"):
                    pass
                # An empty native-format table is an empty file. Exclusion and
                # the captured fingerprint already establish the exact row count.
                if count:
                    tools.transfer(
                        "out",
                        snapshot._connection.destination,
                        table,
                        path,
                        deadline=snapshot._deadline,
                    )
                with _archive(path) as retained:
                    size = os.fstat(retained.fileno()).st_size
                    if count and not size:
                        raise CoreStorageUnavailable("Native SQL Server export is empty.")
                    info = zipfile.ZipInfo(_member(table))
                    info.create_system = 3
                    info.external_attr = (stat.S_IFREG | 0o600) << 16
                    with packed.open(info, "w", force_zip64=True) as target:
                        while chunk := retained.read(_CHUNK):
                            _deadline(snapshot._deadline)
                            if target.write(chunk) != len(chunk):
                                raise CoreStorageUnavailable(
                                    "Native SQL Server archive write was incomplete."
                                )
                path.unlink()
        stream.flush()
        os.fsync(stream.fileno())
        digest, size = _hash(stream, snapshot._deadline)
        if sequence_states(snapshot._connection) != sequences:
            raise CoreStorageUnavailable("SQL Server source changed during capture.")
        snapshot.require_open()
    return NativeCoreArchive(fingerprint, digest, size)


def _header(packed, fingerprint, catalog, version, *, runtime_user):
    infos = packed.infolist()
    names = [info.filename for info in infos]
    expected = {"metadata.json", *(_member(table) for table, _ in fingerprint.table_counts)}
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
        or set(header) != {"format", "native_version", "fingerprint", "catalog", "sequences"}
        or header["format"] != TOOL_VERSION
        or header["native_version"] != version
        or header["fingerprint"] != json.loads(json.dumps(fingerprint.to_payload()))
        or storage_payload_digest(header["catalog"]) != fingerprint.schema_digest
        or storage_payload_digest(header["sequences"]) != fingerprint.sequences_digest
    ):
        raise CoreStorageUnavailable("SQL Server backup differs from retained provenance.")
    try:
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
    return restored_catalog, sequences


class PreparedNativeReplacement:
    def __init__(
        self, lease, fingerprint, catalog, sequences, deadline, tools, directory, current_catalog
    ):
        self._lease, self._fingerprint, self._catalog = lease, fingerprint, catalog
        self._sequences, self._deadline = sequences, deadline
        self._tools, self._directory = tools, directory
        self._current_catalog = current_catalog
        self._closed = self._entered = False

    def _require_open(self):
        if self._closed:
            raise CoreStorageUnavailable("Prepared SQL Server replacement is closed.")
        _deadline(self._deadline)
        self._lease._require_open()

    def replace(self):
        self._require_open()
        if self._entered:
            raise CoreStorageUnavailable("SQL Server replacement cannot be dispatched again.")
        connection = self._lease._connection
        if in_transaction(connection) or require_catalog(connection) != self._current_catalog:
            raise CoreStorageUnavailable("SQL Server replacement target changed after preparation.")
        self._entered = True
        try:
            namespace = identifier(connection.destination.namespace)
            execute(connection, "SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            execute(connection, "BEGIN TRANSACTION")
            drop_later_record_tables(
                connection,
                self._current_catalog,
                self._catalog,
                runtime_user=self._lease._namespace._runtime.user,
                require_current=self._require_open,
            )
            reconstruct_record_tables(
                connection,
                self._current_catalog,
                self._catalog,
                runtime_user=self._lease._namespace._runtime.user,
                require_current=self._require_open,
            )
            for table, _count in self._fingerprint.table_counts:
                self._require_open()
                name = namespace + "." + identifier(table)
                execute(connection, "DISABLE TRIGGER ALL ON " + name)
                execute(connection, "ALTER TABLE " + name + " NOCHECK CONSTRAINT ALL")
            for table, _count in self._fingerprint.table_counts:
                self._require_open()
                execute(connection, "DELETE FROM " + namespace + "." + identifier(table))
            # BCP owns separate connections; release table locks while retaining
            # namespace exclusion. Replacement may be partial on interruption.
            execute(connection, "COMMIT TRANSACTION")
            for table, count in self._fingerprint.table_counts:
                self._require_open()
                if not count:
                    continue
                self._tools.transfer(
                    "in",
                    connection.destination,
                    table,
                    self._directory / (table + ".bcp"),
                    deadline=self._deadline,
                )
            execute(connection, "BEGIN TRANSACTION")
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
            SQLServerUnitOfWork(connection)._validate_deferred_references()
            self._require_open()
            execute(connection, "COMMIT TRANSACTION")
            remaining = int(self._deadline - time.monotonic())
            if remaining < 1:
                raise CoreStorageUnavailable("SQL Server replacement inspection deadline elapsed.")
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
                error.add_note("SQL Server replacement requires inspection before further action.")
                raise
            unknown = NativeRestoreOutcomeUnknown(
                "SQL Server replacement outcome requires exact inspection."
            )
            if cleanup_unknown:
                unknown.add_note("Native connection cleanup could not be confirmed.")
            raise unknown from None

    def close(self):
        self._closed = True


@contextmanager
def _verified_archive(
    archive_path, archive_digest, fingerprint, catalog, version, deadline, *, runtime_user
):
    with (
        _archive(archive_path) as source,
        tempfile.TemporaryFile() as held,
    ):
        while chunk := source.read(_CHUNK):
            _deadline(deadline)
            held.write(chunk)
        held.flush()
        digest, _size = _hash(held, deadline)
        if type(archive_digest) is not str or digest != archive_digest:
            raise CoreStorageUnavailable("SQL Server archive differs from retained provenance.")
        packed = None
        try:
            try:
                packed = zipfile.ZipFile(held, "r")
                restored_catalog, sequences = _header(
                    packed, fingerprint, catalog, version, runtime_user=runtime_user
                )
                for table, count in fingerprint.table_counts:
                    if count and packed.getinfo(_member(table)).file_size == 0:
                        raise CoreStorageUnavailable("Native SQL Server table export is empty.")
            except CoreStorageUnavailable:
                raise
            except zipfile.BadZipFile, EOFError, RuntimeError:
                raise CoreStorageUnavailable("Native SQL Server archive is invalid.") from None
            yield packed, restored_catalog, sequences
        finally:
            if packed is not None:
                packed.close()


def verify_core_archive(
    *,
    archive_path,
    archive_digest,
    fingerprint,
    current_catalog,
    runtime_user,
    native_tool_directory=None,
):
    """Verify authenticated native bytes without opening any replacement writer."""
    if type(fingerprint) is not CoreStorageFingerprint:
        raise CoreStorageUnavailable("SQL Server archive requires its exact fingerprint.")
    deadline = time.monotonic() + 300
    version = _tools(native_tool_directory).version(deadline=deadline)
    with _verified_archive(
        archive_path,
        archive_digest,
        fingerprint,
        current_catalog,
        version,
        deadline,
        runtime_user=runtime_user,
    ):
        return fingerprint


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
        raise CoreStorageUnavailable("SQL Server replacement belongs to another deployment.")
    deadline = time.monotonic() + timeout
    catalog = require_catalog(lease._connection)
    tools = _tools(native_tool_directory)
    version = tools.version(deadline=deadline)
    with (
        _verified_archive(
            archive_path,
            expected_archive_digest,
            expected_fingerprint,
            catalog,
            version,
            deadline,
            runtime_user=lease._namespace._runtime.user,
        ) as (packed, restored_catalog, sequences),
        tempfile.TemporaryDirectory(prefix="brane-bcp-held-") as folder,
    ):
        directory = Path(folder).resolve()
        try:
            for table, _count in expected_fingerprint.table_counts:
                path = directory / (table + ".bcp")
                with (
                    packed.open(_member(table)) as origin,
                    _archive(path, create=True) as target,
                ):
                    while chunk := origin.read(_CHUNK):
                        _deadline(deadline)
                        if target.write(chunk) != len(chunk):
                            raise CoreStorageUnavailable(
                                "Native SQL Server extraction was incomplete."
                            )
                    target.flush()
        except zipfile.BadZipFile, EOFError, RuntimeError:
            raise CoreStorageUnavailable("Native SQL Server archive is invalid.") from None
        prepared = PreparedNativeReplacement(
            lease,
            expected_fingerprint,
            restored_catalog,
            sequences,
            deadline,
            tools,
            directory,
            catalog,
        )
        try:
            yield prepared
        finally:
            prepared.close()
