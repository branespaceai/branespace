"""Qualified native PostgreSQL archive custody; no shell, recovery replay or password argv."""

import hashlib
import json
import os
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from branespace.data_layer.postgresql.database.archive_envelope import MAGIC, pack, unpack
from branespace.data_layer.postgresql.database.catalog import require_catalog
from branespace.data_layer.postgresql.database.connection import (
    _report_custody_failure,
    _verified_tls_root,
)
from branespace.data_layer.postgresql.database.native_catalog import (
    archive_entries,
    require_archive_environment,
    validate_manifest,
)
from branespace.data_layer.postgresql.extensions.record_recovery import (
    archive_entries as record_archive_entries,
)
from branespace.data_layer.postgresql.extensions.record_recovery import (
    validate_manifest as validate_record_manifest,
)
from branespace.data_layer.postgresql.transactions.unit_of_work import postgresql_read_snapshot
from branespace.kernel.domain.substrate.storage import (
    CoreStorageFingerprint,
    CoreStorageUnavailable,
    storage_payload_digest,
)

TOOL_VERSION = "17.11"
_MAX_TOC = 1024 * 1024


class NativeRestoreOutcomeUnknown(CoreStorageUnavailable):
    """Replacement entered native execution; only exact readback may settle it."""


@dataclass(frozen=True, slots=True)
class NativeCoreArchive:
    fingerprint: CoreStorageFingerprint
    archive_digest: str
    archive_size: int
    tool_version: str = TOOL_VERSION


@dataclass(frozen=True, slots=True)
class PostgreSQLTools:
    pg_dump: Path
    pg_restore: Path

    def _command(self, kind, arguments):
        executable = self.pg_dump if kind == "pg_dump" else self.pg_restore
        if not isinstance(executable, Path) or not executable.is_absolute():
            raise CoreStorageUnavailable("Qualified native PostgreSQL tools are unavailable.")
        return [str(executable), *arguments]

    def _run(self, kind, arguments, *, environment=None, source=None, output=None, deadline):
        """Retain and reap the exact native child through every interruption."""
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise CoreStorageUnavailable("Native PostgreSQL deadline elapsed.")
        process = None
        with tempfile.TemporaryFile() as captured:
            try:
                process = subprocess.Popen(
                    self._command(kind, arguments),
                    stdin=subprocess.DEVNULL if source is None else source,
                    stdout=captured if output is None else output,
                    stderr=subprocess.DEVNULL,
                    env={"LC_ALL": "C"} if environment is None else environment,
                    close_fds=True,
                    start_new_session=True,
                )
                code = process.wait(timeout=remaining)
                if code != 0:
                    raise CoreStorageUnavailable("Native PostgreSQL operation was not confirmed.")
                if output is not None:
                    return b""
                captured.seek(0)
                result = captured.read(_MAX_TOC + 1)
                if len(result) > _MAX_TOC:
                    raise CoreStorageUnavailable("Native PostgreSQL metadata exceeds its bound.")
                return result
            except OSError, subprocess.SubprocessError:
                raise CoreStorageUnavailable(
                    "Native PostgreSQL operation was not confirmed."
                ) from None
            finally:
                if process is not None and process.poll() is None:
                    with suppress(ProcessLookupError):
                        os.killpg(process.pid, signal.SIGKILL)
                    # A second interruption must not abandon a child which can
                    # still read credentials or modify the selected namespace.
                    while process.poll() is None:
                        try:
                            process.wait()
                        except KeyboardInterrupt:
                            continue

    def qualify(self, *, deadline):
        for kind in ("pg_dump", "pg_restore"):
            actual = self._run(kind, ["--version"], deadline=deadline)
            if actual != f"{kind} (PostgreSQL) {TOOL_VERSION}\n".encode():
                raise CoreStorageUnavailable("Native PostgreSQL tool version is unsupported.")


@contextmanager
def _environment(destination):
    custody = ExitStack()
    try:
        root = _verified_tls_root(destination, custody)
        try:
            password = destination.password()
        except Exception:
            raise CoreStorageUnavailable("Native PostgreSQL credential is unavailable.") from None
        if type(password) is not str or not password or "\x00" in password:
            raise CoreStorageUnavailable("Native PostgreSQL credential is unavailable.")
        value = {
            "LC_ALL": "C",
            "PGHOST": destination.host,
            "PGPORT": str(destination.port),
            "PGDATABASE": destination.database,
            "PGUSER": destination.user,
            "PGPASSWORD": password,
            "PGPASSFILE": os.devnull,
            "PGSERVICEFILE": os.devnull,
            "PGCONNECT_TIMEOUT": "5",
            "PGSSLMODE": "disable" if destination.local_tcp else "verify-full",
            "PGOPTIONS": (
                "-c statement_timeout=60000 -c lock_timeout=5000 -c standard_conforming_strings=on "
                "-c maintenance_work_mem=64MB -c max_parallel_maintenance_workers=0"
            ),
        }
        if root is not None:
            value["PGSSLROOTCERT"] = root
        yield value
    finally:
        primary = sys.exception()
        try:
            custody.close()
        except BaseException as error:
            if primary is not None:
                primary.add_note("Native PostgreSQL credential custody cleanup was not confirmed.")
            elif not isinstance(error, Exception):
                raise
            else:
                _report_custody_failure()


def _deadline(timeout):
    if type(timeout) is not int or not 1 <= timeout <= 300:
        raise CoreStorageUnavailable("Native archive deadline is invalid.")
    return time.monotonic() + timeout


def _target(owner, destination):
    owner._require_open()
    expected = owner._namespace._operator
    if destination != expected:
        raise CoreStorageUnavailable("Native archive destination differs from owned custody.")


@contextmanager
def _archive(path, *, create=False):
    if not isinstance(path, Path) or not path.is_absolute():
        raise CoreStorageUnavailable("Native archive requires an absolute protected path.")
    flags = os.O_NOFOLLOW | os.O_NONBLOCK
    flags |= os.O_RDWR | os.O_CREAT | os.O_EXCL if create else os.O_RDONLY
    descriptor = None
    try:
        descriptor = os.open(path, flags, 0o600)
        facts = os.fstat(descriptor)
        if not stat.S_ISREG(facts.st_mode) or facts.st_uid != os.getuid() or facts.st_mode & 0o077:
            raise CoreStorageUnavailable("Native archive custody is unavailable.")
        # Native children consume the descriptor offset, so Python buffering
        # must never leave a different logical offset after hashing/TOC reads.
        with os.fdopen(descriptor, "r+b" if create else "rb", buffering=0) as stream:
            descriptor = None
            yield stream
    except OSError:
        raise CoreStorageUnavailable("Native archive custody is unavailable.") from None
    finally:
        if descriptor is not None:
            os.close(descriptor)


def _hash(stream, deadline):
    stream.seek(0)
    digest, size = hashlib.sha256(), 0
    while chunk := stream.read(1024 * 1024):
        if time.monotonic() >= deadline:
            raise CoreStorageUnavailable("Native archive hashing deadline elapsed.")
        digest.update(chunk)
        size += len(chunk)
    stream.seek(0)
    if size < len(MAGIC) or stream.read(len(MAGIC)) != MAGIC:
        raise CoreStorageUnavailable("Native archive format is unsupported.")
    stream.seek(0)
    return digest.hexdigest(), size


def _copy_archive(source, target, deadline):
    # An open descriptor pins an inode, not its bytes. Only the private unlinked
    # snapshot is authenticated and later handed to native pg_restore.
    while chunk := source.read(1024 * 1024):
        if time.monotonic() >= deadline:
            raise CoreStorageUnavailable("Native archive snapshot deadline elapsed.")
        target.write(chunk)
    target.seek(0)


def normalized_archive_roster(raw, namespace):
    """Normalize only native OIDs and deployment owner/schema labels, never object names."""
    if len(raw) > _MAX_TOC:
        raise CoreStorageUnavailable("Native archive table of contents exceeds its bound.")
    try:
        lines = raw.decode("utf-8").splitlines()
    except UnicodeError:
        raise CoreStorageUnavailable("Native archive table of contents is invalid.") from None
    result = []
    for line in lines:
        if not line or line.startswith(";"):
            continue
        found = re.fullmatch(r"[0-9]+; [0-9]+ [0-9]+ ([A-Z ]+) (.+)", line)
        if found is None:
            raise CoreStorageUnavailable("Native archive table of contents is invalid.")
        kind, body = found.groups()
        fields = body.split()
        if kind == "SCHEMA":
            if len(fields) != 3 or fields[:2] != ["-", namespace]:
                raise CoreStorageUnavailable("Native archive contains a foreign schema.")
            item = [kind, "<core>"]
        else:
            if (
                kind
                not in {
                    "TABLE",
                    "TABLE DATA",
                    "SEQUENCE",
                    "SEQUENCE SET",
                    "FUNCTION",
                    "INDEX",
                    "TRIGGER",
                    "CONSTRAINT",
                    "FK CONSTRAINT",
                }
                or len(fields) not in {3, 4}
                or fields[0] != namespace
                or any(not re.fullmatch(r"[a-z][a-z0-9_]*(?:\(\))?", x) for x in fields[1:-1])
            ):
                raise CoreStorageUnavailable("Native archive contains an unsupported object.")
            item = [kind, "<core>", *fields[1:-1]]
        result.append(item)
    ordered = sorted(result)
    if not ordered or len({tuple(x) for x in ordered}) != len(ordered):
        raise CoreStorageUnavailable("Native archive object roster is ambiguous.")
    return ordered


def _require_roster(tools, stream, namespace, deadline, objects, records, *, profile="managed"):
    if profile not in {"managed", "personal"}:
        raise CoreStorageUnavailable("Native archive ownership profile is invalid.")
    stream.seek(0)
    raw = tools._run("pg_restore", ["--list"], source=stream, deadline=deadline)
    roster = normalized_archive_roster(raw, namespace)
    additions = archive_entries(objects) + record_archive_entries(records)
    if any(row not in roster for row in additions):
        raise CoreStorageUnavailable("Native archive objects are missing.")
    roster = [row for row in roster if row not in additions]
    try:
        expected = json.loads(
            resources.files(__package__).joinpath("archive_profile.json").read_text()
        )
    except OSError, ValueError:
        raise CoreStorageUnavailable("Native archive profile is unavailable.") from None
    if profile == "personal":
        expected = expected.get("personal")
    else:
        expected.pop("personal", None)
    if expected != {
        "schema_version": 1,
        "tool_version": TOOL_VERSION,
        "object_count": len(roster),
        "roster_digest": storage_payload_digest(roster),
    }:
        raise CoreStorageUnavailable("Native archive differs from the admitted object roster.")
    stream.seek(0)


def export_core(snapshot, tools, destination, archive_path, *, timeout=60):
    """Export one exact native snapshot; caller retains external and native exclusion."""
    snapshot.require_active()
    _target(snapshot._owner, destination)
    deadline = min(_deadline(timeout), snapshot._deadline)
    tools.qualify(deadline=deadline)
    fingerprint = snapshot.fingerprint()
    catalog = require_catalog(snapshot._connection, profile=snapshot.profile)
    objects, records = catalog.get("native_vectors", []), catalog.get("record_fields", [])
    with (
        _archive(archive_path, create=True) as archive,
        tempfile.TemporaryFile(buffering=0) as native,
        _environment(destination) as environment,
    ):
        tools._run(
            "pg_dump",
            [
                "--format=custom",
                "--no-owner",
                "--no-acl",
                "--schema=" + destination.namespace,
                "--snapshot=" + snapshot.export_snapshot(),
            ],
            environment=environment,
            output=native,
            deadline=deadline,
        )
        _require_roster(
            tools,
            native,
            destination.namespace,
            deadline,
            objects,
            records,
            profile=snapshot.profile,
        )
        pack(native, archive, objects, deadline, records=records)
        archive.flush()
        os.fsync(archive.fileno())
        digest, size = _hash(archive, deadline)
        # Sequences and native catalogs require the retained exclusion as well as MVCC.
        if snapshot.fingerprint() != fingerprint:
            raise CoreStorageUnavailable("Native snapshot changed during archive export.")
    return NativeCoreArchive(fingerprint, digest, size)


class PreparedNativeReplacement:
    """Exact held archive and child credential custody; usable only once, while open."""

    def __init__(
        self,
        lease,
        tools,
        destination,
        archive,
        environment,
        fingerprint,
        deadline,
        objects,
        current_objects,
        records,
        current_records,
    ):
        self._lease, self._tools, self._destination = lease, tools, destination
        self._archive, self._environment = archive, environment
        self._fingerprint, self._deadline = fingerprint, deadline
        self._objects, self._current_objects = objects, current_objects
        self._records, self._current_records = records, current_records
        self._closed = self._entered = False

    def replace(self):
        """Caller first persists irreversible intent entry; failures are never retried."""
        from psycopg import sql
        from psycopg.conninfo import make_conninfo

        if self._closed or self._entered:
            raise CoreStorageUnavailable("Prepared replacement is no longer available.")
        self._lease._require_open()
        if self._deadline <= time.monotonic():
            raise CoreStorageUnavailable("Prepared replacement deadline elapsed.")
        self._entered = True
        try:
            # Replacement is already recorded as entered by the caller. Remove only
            # inspected derived tables, with RESTRICT, while the namespace stays closed.
            # A failure here or later stays outcome-unknown; it never authorizes replay.
            tables = [obj["table"] for obj in self._current_objects if obj["present"]]
            tables += [name for obj in self._current_records for name in obj["tables"]]
            if tables:
                with self._lease._connection.transaction():
                    self._bound_statement()
                    self._lease._connection.execute(
                        sql.SQL("DROP TABLE {}").format(
                            sql.SQL(",").join(sql.Identifier(table) for table in tables)
                        )
                    )
            functions = [name for obj in self._current_records for name in obj["functions"]]
            if functions:
                with self._lease._connection.transaction():
                    self._bound_statement()
                    self._lease._connection.execute(
                        sql.SQL("DROP FUNCTION {}").format(
                            sql.SQL(",").join(
                                sql.SQL("{}()").format(sql.Identifier(name)) for name in functions
                            )
                        )
                    )
            self._tools._run(
                "pg_restore",
                [
                    "--single-transaction",
                    "--exit-on-error",
                    "--clean",
                    "--if-exists",
                    "--no-owner",
                    "--no-acl",
                    "--schema=" + self._destination.namespace,
                    "--dbname=" + make_conninfo(dbname=self._destination.database),
                ],
                environment=self._environment,
                source=self._archive,
                deadline=self._deadline,
            )
            # pg_dump deliberately omits ACLs. Reapply only exact, observed native
            # runtime grants from the authenticated envelope, not journal completion.
            with self._lease._connection.transaction():
                for obj in self._objects:
                    if obj["granted"]:
                        self._bound_statement()
                        self._lease._connection.execute(
                            sql.SQL("GRANT SELECT,INSERT,DELETE ON {} TO {}").format(
                                sql.Identifier(obj["table"]), sql.Identifier(obj["runtime_user"])
                            )
                        )
                for obj in self._records:
                    self._bound_statement()
                    self._lease._connection.execute(
                        sql.SQL("GRANT SELECT,INSERT ON {} TO {}").format(
                            sql.SQL(",").join(map(sql.Identifier, obj["tables"])),
                            sql.Identifier(obj["runtime_user"]),
                        )
                    )
            remaining = int(self._deadline - time.monotonic())
            if remaining < 1:
                raise CoreStorageUnavailable("Replacement inspection deadline elapsed.")
            return self._lease.confirm_replacement(self._fingerprint, timeout=remaining)
        except BaseException as error:
            self._lease._unknown = True
            if not isinstance(error, Exception):
                error.add_note("Native replacement requires inspection before any further action.")
                raise
            raise NativeRestoreOutcomeUnknown(
                "Native replacement outcome requires exact inspection."
            ) from None

    def _bound_statement(self):
        milliseconds = int((self._deadline - time.monotonic()) * 1000)
        if milliseconds < 1:
            raise CoreStorageUnavailable("Native replacement deadline elapsed.")
        self._lease._connection.execute(
            "SELECT set_config('statement_timeout',%s,true)", (str(milliseconds),)
        )

    def close(self):
        self._closed = True
        self._environment = None


@contextmanager
def _verified_archive(
    tools,
    destination,
    archive_path,
    expected_archive_digest,
    expected_fingerprint,
    *,
    runtime_user,
    deadline,
    profile,
):
    if type(expected_fingerprint) is not CoreStorageFingerprint:
        raise CoreStorageUnavailable("Native archive requires its admitted fingerprint.")
    with (
        _archive(archive_path) as source,
        tempfile.TemporaryFile(buffering=0) as envelope,
        tempfile.TemporaryFile(buffering=0) as archive,
    ):
        _copy_archive(source, envelope, deadline)
        digest, _size = _hash(envelope, deadline)
        if type(expected_archive_digest) is not str or digest != expected_archive_digest:
            raise CoreStorageUnavailable("Native archive differs from retained provenance.")
        metadata = unpack(envelope, archive, deadline)
        objects, records = metadata["native_vectors"], metadata["record_fields"]
        validate_manifest(
            objects,
            table_names=[name for name, _count in expected_fingerprint.table_counts],
            runtime_user=runtime_user,
        )
        validate_record_manifest(
            records,
            table_names=[name for name, _count in expected_fingerprint.table_counts],
            runtime_user=runtime_user,
        )
        _require_roster(
            tools, archive, destination.namespace, deadline, objects, records, profile=profile
        )
        yield archive, objects, records


def verify_core_archive(
    tools,
    destination,
    archive_path,
    expected_archive_digest,
    expected_fingerprint,
    *,
    runtime_user,
    profile="managed",
    timeout=60,
):
    """Check authenticated archive bytes and native objects without changing the target.

    The retained digest binds the snapshot captured at backup time. Actual native
    rows and catalog are compared again after replacement, before admission.
    """
    deadline = _deadline(timeout)
    tools.qualify(deadline=deadline)
    with _verified_archive(
        tools,
        destination,
        archive_path,
        expected_archive_digest,
        expected_fingerprint,
        runtime_user=runtime_user,
        deadline=deadline,
        profile=profile,
    ):
        return expected_fingerprint


@contextmanager
def prepare_replacement(
    lease,
    tools,
    destination,
    archive_path,
    expected_archive_digest,
    expected_fingerprint,
    *,
    timeout=60,
    profile="managed",
):
    """Verify and retain exact native inputs before the application marks intent entered."""
    _target(lease, destination)
    deadline = _deadline(timeout)
    tools.qualify(deadline=deadline)
    if type(expected_fingerprint) is not CoreStorageFingerprint:
        raise CoreStorageUnavailable("Native replacement requires the admitted fingerprint.")
    expected, current = expected_fingerprint.history, lease._candidate_history
    if (expected.identity, expected.anchor_id, expected.anchor_digest) != (
        current.identity,
        current.anchor_id,
        current.anchor_digest,
    ):
        raise CoreStorageUnavailable("Native replacement belongs to another deployment.")
    with _verified_archive(
        tools,
        destination,
        archive_path,
        expected_archive_digest,
        expected_fingerprint,
        runtime_user=lease._namespace._runtime.user,
        deadline=deadline,
        profile=profile,
    ) as (archive, objects, records):
        lease._require_open()
        with postgresql_read_snapshot(lease._connection):
            current_catalog = require_catalog(lease._connection, profile=profile)
            current_objects = current_catalog.get("native_vectors", [])
            current_records = current_catalog.get("record_fields", [])
            require_archive_environment(lease._connection, objects)
        with _environment(destination) as environment:
            prepared = PreparedNativeReplacement(
                lease,
                tools,
                destination,
                archive,
                environment,
                expected_fingerprint,
                deadline,
                objects,
                current_objects,
                records,
                current_records,
            )
            try:
                yield prepared
            finally:
                prepared.close()


def replace_core(prepared):
    """Dispatch the one already prepared replacement; no reopening or retry."""
    if type(prepared) is not PreparedNativeReplacement:
        raise CoreStorageUnavailable("Replacement requires its exact prepared native custody.")
    return prepared.replace()
