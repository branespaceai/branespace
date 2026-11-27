"""MySQL-owned SQL backup/restore; host receipts authorize exact same-instance recovery."""

import hashlib
import json
import os
import re
import shutil
import signal
import ssl
import subprocess
import tempfile
import time
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace

from branespace.data_layer.common.native_files.archive import private_archive as _archive
from branespace.data_layer.mysql.database.catalog import (
    catalog_profile,
    identifier,
    require_catalog,
    sequence_states,
    validate_foreign_references,
)
from branespace.data_layer.mysql.database.connection import (
    _SUBSTRATE_TABLES,
    _tls_context,
    open_connection,
)
from branespace.data_layer.mysql.database.migrations import (
    forward_recovery_catalog,
    run_forward_migrations,
)
from branespace.data_layer.mysql.database.schema import _initialization_lock
from branespace.data_layer.mysql.database.snapshot import native_snapshot
from branespace.data_layer.mysql.database.statements import execute, row
from branespace.data_layer.mysql.extensions.record_recovery import (
    account,
    drop_record_tables,
    fixed_record_catalog,
    record_grant_statements,
    validate_record_catalog,
)
from branespace.data_layer.mysql.runtime.history import inspect_current_history
from branespace.data_layer.mysql.runtime.privileges import (
    RUNTIME_ROUTINES,
    _require_operator,
    recovery_database,
    require_maintenance_privileges,
    require_runtime_privileges,
)
from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork, in_transaction
from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreStorageFingerprint,
    CoreStorageUnavailable,
    CoreStoreIdentity,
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
        environment = {"LC_ALL": "C", "PATH": os.defpath}
        if os.name == "nt" and os.environ.get("SYSTEMROOT"):
            environment["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
        process = None
        with tempfile.TemporaryFile() as captured, tempfile.TemporaryFile() as errors:
            try:
                process = subprocess.Popen(
                    self._command(kind, arguments),
                    stdin=subprocess.DEVNULL if source is None else source,
                    stdout=captured if output is None else output,
                    stderr=errors,
                    env=environment,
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
    catalog = snapshot.catalog()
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
        footer = _grant_footer(catalog, runtime)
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


def _archive_catalog(header, current, runtime_account, *, expected_profile=None, migrations=None):
    catalog = header["catalog"]
    if type(catalog) is not dict or (current is not None and set(catalog) != set(current)):
        raise CoreStorageUnavailable("MySQL archive catalog shape is invalid.")
    try:
        tables = (
            _SUBSTRATE_TABLES if expected_profile is None else frozenset(expected_profile["tables"])
        )
        validate_record_catalog(catalog, tables, runtime_account=runtime_account)
        if (
            expected_profile is None
            and fixed_record_catalog(catalog) != fixed_record_catalog(current)
        ) or (
            expected_profile is not None
            and catalog_profile(catalog, migrations=migrations) != expected_profile
        ):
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
    expected_profile=None,
    migrations=None,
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
        catalog = _archive_catalog(
            header,
            current_catalog,
            runtime_account,
            expected_profile=expected_profile,
            migrations=migrations,
        )
        yield archive, catalog, sql_offset


def verify_core_archive(
    *,
    archive_path,
    archive_digest,
    fingerprint,
    current_catalog,
    runtime,
    native_tool_directory=None,
    expected_profile=None,
    migrations=None,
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
        expected_profile=expected_profile,
        migrations=migrations,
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


def _grant_footer(catalog, runtime):
    procedures = {
        item["name"]
        for item in catalog["routines"]
        if item["kind"] == "PROCEDURE" and item["name"] in RUNTIME_ROUTINES
    }
    statements = [
        *record_grant_statements(catalog.get("record_fields", [])),
        *(
            f"GRANT EXECUTE ON PROCEDURE `{runtime.database}`.`{routine}` "
            f"TO {account(runtime.user + '@' + runtime.account_host)}"
            for routine in sorted(procedures)
        ),
    ]
    return ("\n-- Branespace scoped runtime grants\n" + ";\n".join(statements) + ";\n").encode(
        "ascii"
    )


def read_prepared_archive(*, archive_path, archive_digest, runtime, native_tool_directory=None):
    deadline = time.monotonic() + 300
    # Decode only inert bounded facts. Independent intent/hash comparison below
    # is required before these facts can authorize replacement.
    with _archive(archive_path) as stream:
        raw = stream.readline(_MAX_METADATA + 1)
        try:
            if len(raw) > _MAX_METADATA or not raw.startswith(_HEADER):
                raise ValueError
            metadata = json.loads(
                raw[len(_HEADER) :], object_pairs_hook=json_object_without_duplicate_keys
            )
            value = dict(metadata["fingerprint"])
            history = dict(value["history"])
            history["identity"] = CoreStoreIdentity(**history["identity"])
            value["history"] = CoreHistoryAdmission(**history)
            value["table_counts"] = tuple(tuple(pair) for pair in value["table_counts"])
            fingerprint = CoreStorageFingerprint(**value)
            if fingerprint.digest != storage_payload_digest(metadata["fingerprint"]):
                raise ValueError
        except ValueError, TypeError, KeyError:
            raise CoreStorageUnavailable("Prepared MySQL fingerprint is invalid.") from None
    expected = json.loads(resources_profile())
    version = _tools(native_tool_directory).version(deadline=deadline)
    with _verified_archive(
        archive_path=archive_path,
        expected_archive_digest=archive_digest,
        expected_fingerprint=fingerprint,
        current_catalog=None,
        runtime_account=runtime.user + "@" + runtime.account_host,
        expected_profile=expected,
        version=version,
        deadline=deadline,
    ):
        return fingerprint


def resources_profile():
    from branespace.data_layer.common.native_files import resources

    return (
        resources.files("branespace.data_layer.mysql.database")
        .joinpath("fingerprint_profile.json")
        .read_text()
    )


@contextmanager
def native_workspace(operator, runtime, control, *, record_path, deadline):
    """One exact DBA-provisioned workspace; no account creation or privilege grant."""
    _require_operator(control, operator.database, recovery=True)
    with open_connection(runtime) as observer:
        require_runtime_privileges(observer, runtime)
    name = recovery_database(operator.database)
    if row(
        control, "SELECT SCHEMA_NAME FROM information_schema.SCHEMATA WHERE SCHEMA_NAME=%s", (name,)
    ):
        raise CoreStorageUnavailable(
            "MySQL recovery workspace already exists; inspect retained state."
        )
    charset = row(
        control,
        "SELECT DEFAULT_CHARACTER_SET_NAME AS charset,DEFAULT_COLLATION_NAME AS collation "
        "FROM information_schema.SCHEMATA WHERE SCHEMA_NAME=DATABASE()",
    )
    if charset != {"charset": "utf8mb4", "collation": "utf8mb4_0900_bin"}:
        raise CoreStorageUnavailable("MySQL recovery source database collation is unsupported.")
    server = row(control, "SELECT @@server_uuid AS identity")["identity"]
    with _archive(record_path, create=True) as record:
        record.write(
            json.dumps(
                {"database": name, "source": operator.database, "server": server}, sort_keys=True
            ).encode()
        )
        os.fsync(record.fileno())
    # A partial CREATE/restore/migration is retained. Never adopt an existing DB.
    execute(
        control,
        "CREATE DATABASE " + identifier(name) + " CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_bin",
    )
    destination = replace(operator, database=name)
    with open_connection(destination, namespace_required=False) as connection:

        def require_current():
            _deadline(deadline)
            observed = row(
                connection,
                "SELECT DATABASE() AS db,@@server_uuid AS server,CURRENT_USER() AS principal",
            )
            if observed != {
                "db": name,
                "server": server,
                "principal": operator.user + "@" + operator.account_host,
            }:
                raise CoreStorageUnavailable("MySQL recovery workspace custody changed.")

        require_current()
        yield destination, connection, require_current
        require_current()
    # Success only. A failure retains the exact workspace and private locator.
    execute(control, "DROP DATABASE " + identifier(name))


def prepare_archive(
    owner,
    *,
    native_tool_directory,
    archive_path,
    archive_digest,
    fingerprint,
    recovery,
    prepared_archive_path,
):
    plan = forward_recovery_catalog(recovery.source_migration_digest)
    deadline = time.monotonic() + 300
    tools = _tools(native_tool_directory)
    version = tools.version(deadline=deadline)
    with (
        _verified_archive(
            archive_path=archive_path,
            expected_archive_digest=archive_digest,
            expected_fingerprint=fingerprint,
            current_catalog=None,
            runtime_account=owner._runtime.user + "@" + owner._runtime.account_host,
            expected_profile=plan.declaration.catalog_profile,
            migrations=plan.source,
            version=version,
            deadline=deadline,
        ) as (archive, catalog, offset),
        open_connection(owner._operator, maintenance=True) as control,
        _initialization_lock(control, owner._operator.database) as lock,
    ):
        transactions = MySQLUnitOfWork(control)
        with transactions.transaction(defer_unstarted=True):
            current = inspect_current_history(control, transactions)
            owner._selection(control, current, transactions)
            require_maintenance_privileges(control, owner._runtime)
        footer = _grant_footer(catalog, owner._runtime)
        archive.seek(-len(footer), os.SEEK_END)
        end = archive.tell()
        if archive.read() != footer or end <= offset:
            raise CoreStorageUnavailable("MySQL native backup grant footer differs.")
        # Strip only the exact authenticated footer from the PRIVATE copied stream.
        # The selected runtime receives no access to the recovery workspace.
        archive.truncate(end)
        archive.seek(offset)
        with native_workspace(
            owner._operator,
            owner._runtime,
            control,
            record_path=prepared_archive_path.with_name(
                prepared_archive_path.name + ".workspace.json"
            ),
            deadline=deadline,
        ) as (destination, connection, require_workspace):

            def require_current():
                lock.require_held()
                require_workspace()

            with _configuration(destination) as arguments:
                tools._run(
                    "mysql",
                    [
                        *arguments,
                        "--binary-mode",
                        "--batch",
                        "--skip-reconnect",
                        "--local-infile=0",
                        "--skip-auto-rehash",
                        "--database=" + destination.database,
                    ],
                    source=archive,
                    deadline=deadline,
                )
            workspace = SimpleNamespace(_operator=destination, _runtime=owner._runtime)
            lease = SimpleNamespace(_namespace=workspace, _require_open=require_current)

            def remaining():
                _deadline(deadline)
                return max(1, min(300, int(deadline - time.monotonic())))

            with native_snapshot(
                lease,
                connection,
                fingerprint.history,
                recovery.source,
                timeout=remaining(),
                migrations=plan.source,
                expected_profile=plan.declaration.catalog_profile,
                captured_grants=catalog["record_fields"],
            ) as snapshot:
                if snapshot.fingerprint() != fingerprint:
                    raise CoreStorageUnavailable(
                        "MySQL recovery workspace differs from original backup."
                    )
            validate_foreign_references(connection, catalog)
            run_forward_migrations(
                connection, require_custody=require_current, migrations=plan.target
            )
            with native_snapshot(
                lease,
                connection,
                fingerprint.history,
                recovery.source,
                timeout=remaining(),
                migrations=plan.target,
                admission_migration_digest=plan.source_digest,
                captured_grants=catalog["record_fields"],
            ) as snapshot:
                prepared = export_core(
                    snapshot, prepared_archive_path, native_tool_directory=native_tool_directory
                )
                if (
                    prepared.fingerprint.history,
                    prepared.fingerprint.event_id,
                    prepared.fingerprint.event_sequence,
                ) != (fingerprint.history, fingerprint.event_id, fingerprint.event_sequence):
                    raise CoreStorageUnavailable(
                        "MySQL preparation changed canonical source history."
                    )
                validate_foreign_references(connection, snapshot.catalog())
            require_current()
        return prepared
