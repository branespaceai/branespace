"""MySQL-owned SQL backup/restore; host receipts authorize exact same-instance recovery."""

import hashlib
import json
import os
import re
import shutil
import signal
import ssl
import stat
import subprocess
import tempfile
import time
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path

from branespace.data_layer.mysql.database.catalog import (
    require_catalog,
    sequence_states,
    validate_foreign_references,
)
from branespace.data_layer.mysql.database.connection import _SUBSTRATE_TABLES, _tls_context
from branespace.data_layer.mysql.extensions.record_recovery import (
    account,
    drop_record_tables,
    fixed_record_catalog,
    record_grant_statements,
    validate_record_catalog,
)
from branespace.data_layer.mysql.runtime.privileges import RUNTIME_ROUTINES
from branespace.data_layer.mysql.transactions.unit_of_work import in_transaction
from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from branespace.kernel.domain.substrate.storage import (
    CoreStorageFingerprint,
    CoreStorageUnavailable,
    storage_payload_digest,
)

TOOL_VERSION = "branespace-mysql-native-sql-v1"
_HEADER = b"-- Branespace native MySQL backup v1 "
_MAX_METADATA = 16 * 1024 * 1024
_CHUNK_BYTES = 1024 * 1024


class NativeRestoreOutcomeUnknown(CoreStorageUnavailable):
    """Native replacement entered; exact readback, never automatic replay, must follow."""


@dataclass(frozen=True, slots=True)
class NativeCoreArchive:
    fingerprint: CoreStorageFingerprint
    archive_digest: str
    size: int
    tool_version: str = TOOL_VERSION


def _deadline(deadline):
    if time.monotonic() >= deadline:
        raise CoreStorageUnavailable("MySQL recovery deadline elapsed.")


@dataclass(frozen=True)
class MySQLTools:
    mysqldump: Path
    mysql: Path

    def _command(self, kind, arguments):
        if kind not in {"mysqldump", "mysql"}:
            raise CoreStorageUnavailable("Unknown native MySQL operation.")
        executable = getattr(self, kind)
        if not isinstance(executable, Path) or not executable.is_absolute():
            raise CoreStorageUnavailable("Native MySQL tool path must be absolute.")
        return [str(executable), *arguments]

    def _run(self, kind, arguments, *, deadline, source=None, output=None):
        _deadline(deadline)
        process = None
        with tempfile.TemporaryFile() as captured, tempfile.TemporaryFile() as errors:
            try:
                process = subprocess.Popen(
                    self._command(kind, arguments),
                    stdin=subprocess.DEVNULL if source is None else source,
                    stdout=captured if output is None else output,
                    stderr=errors,
                    env={"LC_ALL": "C", "PATH": os.defpath},
                    close_fds=True,
                    start_new_session=True,
                )
                code = process.wait(timeout=max(0.001, deadline - time.monotonic()))
                if code:
                    errors.seek(0)
                    # Native diagnostics can contain SQL values and connection data.
                    # Retain only numeric server error codes in the public failure.
                    codes = re.findall(
                        rb"(?:\bERROR\s+|\bGot error:\s*)([0-9]{3,5})\b", errors.read(8192)
                    )
                    details = ",".join(value.decode("ascii") for value in codes[:4]) or "unknown"
                    raise CoreStorageUnavailable(
                        f"Native MySQL {kind} failed (exit {code}; server codes {details})."
                    )
                if output is not None:
                    return b""
                captured.seek(0)
                result = captured.read(8193)
                if len(result) > 8192:
                    raise CoreStorageUnavailable("Native MySQL metadata output is excessive.")
                return result
            except OSError, subprocess.SubprocessError:
                raise CoreStorageUnavailable("Native MySQL operation was not confirmed.") from None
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
        values = []
        for kind in ("mysqldump", "mysql"):
            result = self._run(
                kind, ["--no-defaults", "--no-login-paths", "--version"], deadline=deadline
            )
            match = re.match(
                rb"(?:[^\r\n]*[/\\])?" + kind.encode() + rb"(?:\.exe)?\s+Ver (8\.4\.[0-9]+)\b",
                result,
            )
            if match is None or b"MariaDB" in result:
                raise CoreStorageUnavailable("Native MySQL tools require the selected 8.4 series.")
            values.append(match[1].decode("ascii"))
        if values[0] != values[1]:
            raise CoreStorageUnavailable("Native MySQL dump and restore tools must match.")
        return values[0]


def _tools(directory=None):
    paths = []
    for kind in ("mysqldump", "mysql"):
        found = (
            shutil.which(kind)
            if directory is None
            else Path(directory) / (kind + ".exe" if os.name == "nt" else kind)
        )
        if found is None or not Path(found).is_absolute():
            raise CoreStorageUnavailable("Install MySQL client tools or select their directory.")
        paths.append(Path(found))
    return MySQLTools(*paths)


def _quote(value):
    if type(value) is not str or "\x00" in value:
        raise CoreStorageUnavailable("Native MySQL connection field is invalid.")
    return (
        '"'
        + (
            value.replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("\n", "\\n")
            .replace("\r", "\\r")
            .replace("\t", "\\t")
        )
        + '"'
    )


@contextmanager
def _configuration(destination):
    # Resolve the existing adapter's exact TLS policy once. The native child gets
    # private copies, not a mutable caller-supplied CA path or ambient login file.
    context = _tls_context(destination)
    try:
        password = destination.password()
        if type(password) is not str or not password or "\x00" in password:
            raise ValueError
    except Exception:
        raise CoreStorageUnavailable("Native MySQL credential is unavailable.") from None
    with tempfile.TemporaryDirectory(prefix="brane-mysql-native-") as folder:
        directory = Path(folder).resolve()
        values = {
            "host": destination.host,
            "port": str(destination.port),
            "user": destination.user,
            "password": password,
            "protocol": "TCP",
            "default-character-set": "utf8mb4",
            "ssl-mode": "DISABLED" if context is None else "VERIFY_IDENTITY",
        }
        if context is not None:
            certificates = context.get_ca_certs(binary_form=True)
            if not certificates:
                raise CoreStorageUnavailable("Native MySQL TLS trust is unavailable.")
            ca = directory / "ca.pem"
            with os.fdopen(os.open(ca, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
                stream.write("".join(ssl.DER_cert_to_PEM_cert(value) for value in certificates))
            values["ssl-ca"] = str(ca)
        path = directory / "client.cnf"
        raw = "[client]\n" + "".join(f"{key}={_quote(value)}\n" for key, value in values.items())
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
            if stream.write(raw) != len(raw):
                raise CoreStorageUnavailable("Native MySQL configuration write was incomplete.")
        yield ["--defaults-file=" + str(path), "--no-login-paths"]


@contextmanager
def _archive(path, *, create=False):
    if not isinstance(path, Path) or not path.is_absolute():
        raise CoreStorageUnavailable("Native MySQL archive requires an absolute private path.")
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
            raise CoreStorageUnavailable("Native MySQL archive custody is unavailable.")
        # The native child writes to this same offset. Do not buffer its header.
        with os.fdopen(descriptor, "r+b" if create else "rb", buffering=0) as stream:
            descriptor = None
            yield stream
    except OSError:
        raise CoreStorageUnavailable("Native MySQL archive custody is unavailable.") from None
    finally:
        if descriptor is not None:
            os.close(descriptor)


def _hash(stream, deadline):
    stream.seek(0)
    digest, size = hashlib.sha256(), 0
    while chunk := stream.read(_CHUNK_BYTES):
        _deadline(deadline)
        digest.update(chunk)
        size += len(chunk)
    stream.seek(0)
    return digest.hexdigest(), size


def export_core(snapshot, archive_path, *, native_tool_directory=None):
    snapshot.require_active()
    tools = _tools(native_tool_directory)
    version = tools.version(deadline=snapshot._deadline)
    fingerprint = snapshot.fingerprint()
    catalog = require_catalog(
        snapshot._connection,
        transactions=snapshot._transactions,
        runtime=snapshot._owner._namespace._runtime,
    )
    sequences = sequence_states(snapshot._connection)
    header = {
        "format": TOOL_VERSION,
        "native_version": version,
        "fingerprint": fingerprint.to_payload(),
        "sequences": sequences,
        "catalog": catalog,
    }
    raw = (
        _HEADER
        + json.dumps(
            header, allow_nan=False, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode("ascii")
        + b"\n"
    )
    if len(raw) > _MAX_METADATA:
        raise CoreStorageUnavailable("Native MySQL archive metadata is excessive.")
    destination = snapshot._owner._namespace._operator
    with _configuration(destination) as connection, _archive(archive_path, create=True) as stream:
        if stream.write(raw) != len(raw):
            raise CoreStorageUnavailable("Native MySQL metadata write was incomplete.")
        tools._run(
            "mysqldump",
            [
                *connection,
                "--single-transaction",
                "--quick",
                "--hex-blob",
                "--no-tablespaces",
                "--set-gtid-purged=OFF",
                "--skip-add-locks",
                "--skip-lock-tables",
                "--skip-comments",
                "--routines",
                "--triggers",
                "--skip-events",
                destination.database,
            ],
            output=stream,
            deadline=snapshot._deadline,
        )
        native_end = stream.tell()
        if native_end <= len(raw):
            raise CoreStorageUnavailable("Native MySQL backup contains no database SQL.")
        # MySQL keeps table grants when dropping fixed tables, but dynamic
        # replacement revokes its prior grants and DROP PROCEDURE removes EXECUTE.
        # Include exact captured rights in this same native import, so completed
        # replacement with lost acknowledgement can be inspected without replay.
        runtime = snapshot._owner._namespace._runtime
        statements = [
            *record_grant_statements(catalog.get("record_fields", [])),
            *(
                f"GRANT EXECUTE ON PROCEDURE `{runtime.database}`.`{routine}` "
                f"TO {account(runtime.user + '@' + runtime.account_host)}"
                for routine in sorted(RUNTIME_ROUTINES)
            ),
        ]
        footer = (
            "\n-- Branespace scoped runtime grants\n" + ";\n".join(statements) + ";\n"
        ).encode("ascii")
        if stream.write(footer) != len(footer):
            raise CoreStorageUnavailable("Native MySQL grant write was incomplete.")
        os.fsync(stream.fileno())
        digest, size = _hash(stream, snapshot._deadline)
        if size != native_end + len(footer) or sequence_states(snapshot._connection) != sequences:
            raise CoreStorageUnavailable("Native MySQL backup or its source changed.")
        _header(stream, fingerprint, snapshot._deadline)
        snapshot.require_open()
    return NativeCoreArchive(fingerprint, digest, size)


def _header(stream, fingerprint, deadline):
    _deadline(deadline)
    stream.seek(0)
    raw = stream.readline(_MAX_METADATA + 1)
    if len(raw) > _MAX_METADATA or not raw.startswith(_HEADER) or not raw.endswith(b"\n"):
        raise CoreStorageUnavailable("Native MySQL backup metadata is invalid.")
    try:
        header = json.loads(
            raw[len(_HEADER) :],
            object_pairs_hook=json_object_without_duplicate_keys,
            parse_constant=lambda _value: (_ for _ in ()).throw(ValueError()),
        )
    except ValueError, TypeError, UnicodeError, RecursionError:
        raise CoreStorageUnavailable("Native MySQL backup metadata is invalid.") from None
    expected = json.loads(json.dumps(fingerprint.to_payload()))
    if (
        type(header) is not dict
        or set(header) != {"format", "native_version", "fingerprint", "sequences", "catalog"}
        or header["format"] != TOOL_VERSION
        or type(header["native_version"]) is not str
        or re.fullmatch(r"8\.4\.[0-9]+", header["native_version"]) is None
        or header["fingerprint"] != expected
        or storage_payload_digest(header["catalog"]) != fingerprint.schema_digest
        or storage_payload_digest(header["sequences"]) != fingerprint.sequences_digest
    ):
        raise CoreStorageUnavailable("Native MySQL backup differs from its retained fingerprint.")
    return header, stream.tell()


def _archive_catalog(header, current, runtime_account):
    catalog = header["catalog"]
    if type(catalog) is not dict or set(catalog) != set(current):
        raise CoreStorageUnavailable("MySQL archive catalog shape is invalid.")
    try:
        validate_record_catalog(catalog, _SUBSTRATE_TABLES, runtime_account=runtime_account)
        if fixed_record_catalog(catalog) != fixed_record_catalog(current):
            raise CoreStorageUnavailable(
                "MySQL backup fixed schema differs from its admitted profile."
            )
    except KeyError, TypeError, ValueError:
        raise CoreStorageUnavailable("MySQL archive native catalog is invalid.") from None
    return catalog


class PreparedNativeReplacement:
    def __init__(
        self,
        lease,
        archive,
        fingerprint,
        catalog,
        deadline,
        current_catalog,
        tools,
        arguments,
        sql_offset,
    ):
        self._lease, self._archive, self._fingerprint = lease, archive, fingerprint
        self._catalog, self._deadline = catalog, deadline
        self._current_catalog = current_catalog
        self._tools, self._arguments, self._sql_offset = tools, arguments, sql_offset
        self._closed = self._entered = False

    def _require_open(self):
        if self._closed:
            raise CoreStorageUnavailable("Prepared MySQL replacement is closed.")
        _deadline(self._deadline)
        self._lease._require_open()

    def replace(self):
        self._require_open()
        if self._entered:
            raise CoreStorageUnavailable("MySQL replacement cannot be dispatched again.")
        connection = self._lease._connection
        if (
            in_transaction(connection)
            or require_catalog(connection, runtime=self._lease._namespace._runtime)
            != self._current_catalog
        ):
            raise CoreStorageUnavailable("MySQL replacement target changed after preparation.")
        self._entered = True
        try:
            # Only current authenticated dynamic objects/grants are removed here.
            # Native mysqldump SQL owns table/data/routine/trigger reconstruction.
            drop_record_tables(
                connection,
                self._current_catalog.get("record_fields", []),
                require_current=self._require_open,
            )
            self._archive.seek(self._sql_offset)
            self._tools._run(
                "mysql",
                [
                    *self._arguments,
                    "--binary-mode",
                    "--batch",
                    "--skip-reconnect",
                    "--local-infile=0",
                    "--skip-auto-rehash",
                    "--database=" + self._lease._namespace._operator.database,
                ],
                source=self._archive,
                deadline=self._deadline,
            )
            self._require_open()
            validate_foreign_references(connection, self._catalog)
            remaining = int(self._deadline - time.monotonic())
            if remaining < 1:
                raise CoreStorageUnavailable("MySQL replacement inspection deadline elapsed.")
            return self._lease.confirm_replacement(self._fingerprint, timeout=min(remaining, 300))
        except BaseException as error:
            self._lease._unknown = True
            if not isinstance(error, Exception):
                error.add_note("MySQL replacement requires inspection before any further action.")
                raise
            raise NativeRestoreOutcomeUnknown(
                "MySQL replacement outcome requires exact inspection."
            ) from None

    def close(self):
        self._closed = True


@contextmanager
def _verified_archive(
    *,
    archive_path,
    expected_archive_digest,
    expected_fingerprint,
    current_catalog,
    runtime_account,
    version,
    deadline,
):
    with _archive(archive_path) as source, tempfile.TemporaryFile(buffering=0) as archive:
        # Retain private verified bytes: the original archive path may change later.
        while chunk := source.read(_CHUNK_BYTES):
            _deadline(deadline)
            archive.write(chunk)
        archive.flush()
        digest, _size = _hash(archive, deadline)
        if type(expected_archive_digest) is not str or digest != expected_archive_digest:
            raise CoreStorageUnavailable("MySQL archive differs from retained provenance.")
        header, sql_offset = _header(archive, expected_fingerprint, deadline)
        if header["native_version"] != version:
            raise CoreStorageUnavailable("MySQL restore tools differ from the captured version.")
        catalog = _archive_catalog(header, current_catalog, runtime_account)
        yield archive, catalog, sql_offset


def verify_core_archive(
    *,
    archive_path,
    archive_digest,
    fingerprint,
    current_catalog,
    runtime,
    native_tool_directory=None,
):
    """Verify retained native bytes/header/schema without entering replacement."""
    if type(fingerprint) is not CoreStorageFingerprint:
        raise CoreStorageUnavailable("MySQL archive requires its exact retained fingerprint.")
    deadline = time.monotonic() + 300
    version = _tools(native_tool_directory).version(deadline=deadline)
    with _verified_archive(
        archive_path=archive_path,
        expected_archive_digest=archive_digest,
        expected_fingerprint=fingerprint,
        current_catalog=current_catalog,
        runtime_account=runtime.user + "@" + runtime.account_host,
        version=version,
        deadline=deadline,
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
        raise CoreStorageUnavailable("MySQL replacement requires bounded exact backup custody.")
    lease._require_open()
    expected, current = expected_fingerprint.history, lease._candidate_history
    if (expected.identity, expected.anchor_id, expected.anchor_digest) != (
        current.identity,
        current.anchor_id,
        current.anchor_digest,
    ):
        raise CoreStorageUnavailable("MySQL replacement belongs to another deployment.")
    deadline = time.monotonic() + timeout
    current_catalog = require_catalog(lease._connection, runtime=lease._namespace._runtime)
    tools = _tools(native_tool_directory)
    version = tools.version(deadline=deadline)
    runtime = lease._namespace._runtime
    with (
        _verified_archive(
            archive_path=archive_path,
            expected_archive_digest=expected_archive_digest,
            expected_fingerprint=expected_fingerprint,
            current_catalog=current_catalog,
            runtime_account=runtime.user + "@" + runtime.account_host,
            version=version,
            deadline=deadline,
        ) as (archive, catalog, sql_offset),
        _configuration(lease._namespace._operator) as arguments,
    ):
        prepared = PreparedNativeReplacement(
            lease,
            archive,
            expected_fingerprint,
            catalog,
            deadline,
            current_catalog,
            tools,
            arguments,
            sql_offset,
        )
        try:
            yield prepared
        finally:
            prepared.close()
