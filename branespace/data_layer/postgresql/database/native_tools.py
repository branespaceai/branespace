"""Qualified native PostgreSQL archive custody; no shell, recovery replay or password argv."""

import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass, replace
from pathlib import Path
from uuid import uuid4

from psycopg import sql
from psycopg.conninfo import make_conninfo

from branespace.data_layer.common.native_files import resources
from branespace.data_layer.common.native_files.archive import private_archive as _archive
from branespace.data_layer.postgresql.database.archive_envelope import (
    MAGIC,
    PREPARED_MAGIC,
    pack,
    prepared_fingerprint,
    unpack,
)
from branespace.data_layer.postgresql.database.catalog import VECTOR_READ_VIEWS, require_catalog
from branespace.data_layer.postgresql.database.connection import (
    _report_custody_failure,
    _verified_tls_root,
    open_connection,
)
from branespace.data_layer.postgresql.database.migrations import (
    forward_recovery_catalog,
    run_forward_migrations,
)
from branespace.data_layer.postgresql.database.native_catalog import (
    archive_entries,
    require_archive_environment,
    validate_manifest,
)
from branespace.data_layer.postgresql.database.schema import _initialization_lock
from branespace.data_layer.postgresql.database.snapshot import native_snapshot
from branespace.data_layer.postgresql.extensions.record_recovery import (
    archive_entries as record_archive_entries,
)
from branespace.data_layer.postgresql.extensions.record_recovery import (
    validate_manifest as validate_record_manifest,
)
from branespace.data_layer.postgresql.runtime.history import inspect_current_history
from branespace.data_layer.postgresql.runtime.privileges import require_maintenance_privileges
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
        child_environment = dict({"LC_ALL": "C"} if environment is None else environment)
        if os.name == "nt" and os.environ.get("SYSTEMROOT"):
            child_environment["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
        process = None
        with tempfile.TemporaryFile() as captured:
            try:
                process = subprocess.Popen(
                    self._command(kind, arguments),
                    stdin=subprocess.DEVNULL if source is None else source,
                    stdout=captured if output is None else output,
                    stderr=subprocess.DEVNULL,
                    env=child_environment,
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
                        if os.name == "posix":
                            os.killpg(process.pid, signal.SIGKILL)
                        else:
                            process.kill()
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
            expected = f"{kind} (PostgreSQL) {TOOL_VERSION}".encode()
            if actual not in (expected + b"\n", expected + b"\r\n"):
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


def _hash(stream, deadline):
    stream.seek(0)
    digest, size = hashlib.sha256(), 0
    while chunk := stream.read(1024 * 1024):
        if time.monotonic() >= deadline:
            raise CoreStorageUnavailable("Native archive hashing deadline elapsed.")
        digest.update(chunk)
        size += len(chunk)
    stream.seek(0)
    if size < len(MAGIC) or stream.read(len(MAGIC)) not in {MAGIC, PREPARED_MAGIC}:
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
            # The admitted writer routine has one TEXT argument. Keep its
            # signature intact: the exact roster/fingerprint still decides
            # which functions belong to this schema, including their bodies.
            names_valid = (
                len(fields) == 3
                and re.fullmatch(r"[a-z][a-z0-9_]*\((?:text)?\)", fields[1]) is not None
                if kind == "FUNCTION"
                else all(re.fullmatch(r"[a-z][a-z0-9_]*", x) for x in fields[1:-1])
            )
            if (
                kind
                not in {
                    "TABLE",
                    "VIEW",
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
                or not names_valid
                or (kind == "VIEW" and fields[1] not in VECTOR_READ_VIEWS)
            ):
                raise CoreStorageUnavailable("Native archive contains an unsupported object.")
            item = [kind, "<core>", *fields[1:-1]]
        result.append(item)
    ordered = sorted(result)
    if not ordered or len({tuple(x) for x in ordered}) != len(ordered):
        raise CoreStorageUnavailable("Native archive object roster is ambiguous.")
    return ordered


def _require_roster(
    tools,
    stream,
    namespace,
    deadline,
    objects,
    records,
    *,
    profile="managed",
    expected_profile=None,
):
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
    if expected_profile is not None:
        expected = expected_profile
    if expected != {
        "schema_version": 1,
        "tool_version": TOOL_VERSION,
        "object_count": len(roster),
        "roster_digest": storage_payload_digest(roster),
    }:
        raise CoreStorageUnavailable("Native archive differs from the admitted object roster.")
    stream.seek(0)


def export_core(
    snapshot,
    tools,
    destination,
    archive_path,
    *,
    timeout=60,
    prepared=False,
    expected_archive_profile=None,
):
    """Export one exact native snapshot; caller retains external and native exclusion."""
    snapshot.require_active()
    _target(snapshot._owner, destination)
    deadline = min(_deadline(timeout), snapshot._deadline)
    tools.qualify(deadline=deadline)
    fingerprint = snapshot.fingerprint()
    catalog = require_catalog(
        snapshot._connection,
        profile=snapshot.profile,
        migrations=snapshot.migrations,
        expected_profile=snapshot.expected_profile,
    )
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
                "--dbname=" + make_conninfo(dbname=destination.database),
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
            expected_profile=expected_archive_profile,
        )
        pack(
            native,
            archive,
            objects,
            deadline,
            records=records,
            fingerprint=fingerprint if prepared else None,
        )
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
    expected_profile=None,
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
        if "fingerprint" in metadata and prepared_fingerprint(metadata) != expected_fingerprint:
            raise CoreStorageUnavailable("Prepared archive fingerprint differs from fixed custody.")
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
            tools,
            archive,
            destination.namespace,
            deadline,
            objects,
            records,
            profile=profile,
            expected_profile=expected_profile,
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
    expected_profile=None,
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
        expected_profile=expected_profile,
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


def _database(connection, name):
    return connection.execute(
        "SELECT oid, datname, datdba, encoding, datcollate, datctype, datlocprovider, "
        "datlocale, daticurules, datcollversion FROM pg_database WHERE datname=%s",
        (name,),
    ).fetchone()


class RecoveryWorkspace:
    def __init__(self, destination, connection, control, identity, deadline):
        self._namespace = self
        self._operator, self._connection = destination, connection
        self._control, self._identity, self._deadline = control, identity, deadline

    def _require_open(self):
        if self._connection.closed or self._control.closed or time.monotonic() >= self._deadline:
            raise CoreStorageUnavailable("PostgreSQL recovery workspace custody is unavailable.")
        if _database(self._control, self._operator.database) != self._identity:
            raise CoreStorageUnavailable("PostgreSQL recovery workspace identity changed.")


@contextmanager
def native_workspace(operator, control, *, deadline, record_path):
    """Never reuse a name, adopt partial output, or force-drop an uncertain database.

    The operator must already have CREATEDB. Create with connections disabled,
    revoke PUBLIC before enabling access, and compare the source locale. A failed
    operation retains its protected workspace and content-free locator for review.
    """
    facts = control.execute(
        "SELECT rolsuper OR rolcreatedb AS allowed FROM pg_roles WHERE rolname=current_user"
    ).fetchone()
    if not facts or not facts["allowed"]:
        raise CoreStorageUnavailable(
            "PostgreSQL forward recovery requires operator CREATEDB authority."
        )
    source = _database(control, operator.database)
    destination = replace(operator, database="brane_recovery_" + uuid4().hex)
    # This locator cannot authorize resumption or cleanup; only this live owner
    # retains the verified OID and operator identity used below.
    with _archive(record_path, create=True) as record:
        record.write(
            json.dumps(
                dict(
                    schema="branespace.postgresql_recovery_workspace.v1",
                    database=destination.database,
                    source_database=operator.database,
                    namespace=operator.namespace,
                ),
                sort_keys=True,
            ).encode()
        )
        record.flush()
        os.fsync(record.fileno())
    provider = {"c": "libc", "i": "icu", "b": "builtin"}.get(
        source["datlocprovider"] if source else None
    )
    if provider is None:
        raise CoreStorageUnavailable("PostgreSQL recovery locale provider is unsupported.")
    options = [sql.SQL("TEMPLATE template0 ALLOW_CONNECTIONS false")]
    values = {
        "ENCODING": source["encoding"],
        "LOCALE_PROVIDER": provider,
        "LC_COLLATE": source["datcollate"],
        "LC_CTYPE": source["datctype"],
    }
    if provider in {"icu", "builtin"}:
        values["ICU_LOCALE" if provider == "icu" else "BUILTIN_LOCALE"] = source["datlocale"]
    if source["daticurules"] is not None:
        values["ICU_RULES"] = source["daticurules"]
    if source["datcollversion"] is not None:
        values["COLLATION_VERSION"] = source["datcollversion"]
    options.extend(
        sql.SQL("{} {}").format(sql.SQL(key), sql.Literal(value)) for key, value in values.items()
    )
    control.execute(
        sql.SQL("CREATE DATABASE {} {}").format(
            sql.Identifier(destination.database), sql.SQL(" ").join(options)
        )
    )
    identity = _database(control, destination.database)
    try:
        if identity is None or source is None or identity["oid"] == source["oid"]:
            raise CoreStorageUnavailable("PostgreSQL recovery workspace creation is unconfirmed.")
        control.execute(
            sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(
                sql.Identifier(destination.database)
            )
        )
        if any(
            identity[key] != source[key]
            for key in identity
            if key not in {"oid", "datname", "datdba"}
        ):
            raise CoreStorageUnavailable(
                "PostgreSQL recovery workspace locale differs from the source."
            )
        control.execute(
            sql.SQL("ALTER DATABASE {} ALLOW_CONNECTIONS true").format(
                sql.Identifier(destination.database)
            )
        )
        with open_connection(destination, namespace_required=False) as connection:
            workspace = RecoveryWorkspace(destination, connection, control, identity, deadline)
            workspace._require_open()
            yield workspace
            workspace._require_open()
        if _database(control, destination.database) != identity:
            raise CoreStorageUnavailable(
                "PostgreSQL recovery workspace identity changed before cleanup."
            )
        # No FORCE: an unexpected participant preserves the workspace for review.
        control.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(destination.database)))
        if _database(control, destination.database) is not None:
            raise CoreStorageUnavailable("PostgreSQL recovery workspace cleanup is unconfirmed.")
    except BaseException as error:
        error.add_note(
            f"Recovery workspace locator retained at {record_path}; no operation was retried."
        )
        raise


def _restore_workspace(workspace, tools, archive, objects, records):
    destination, connection = workspace._operator, workspace._connection
    # pg_restore's schema filter selects contained objects, not creation of the
    # namespace itself. Only this newly owned database receives this DDL.
    connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(destination.namespace)))
    if objects:
        extensions = {(obj["extension_schema"], obj["extension_version"]) for obj in objects}
        if len(extensions) != 1:
            raise CoreStorageUnavailable("Native vector archive has ambiguous extension custody.")
        schema, version = next(iter(extensions))
        if schema == destination.namespace:
            raise CoreStorageUnavailable("Native vector extension cannot own the Core namespace.")
        if schema == "public":
            # template0 assigns public to pg_database_owner. The admitted vector
            # profile requires the extension and its schema to have the same
            # exact operator owner as Core, including in this disposable database.
            connection.execute(
                sql.SQL("ALTER SCHEMA public OWNER TO {}").format(sql.Identifier(destination.user))
            )
        else:
            connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        connection.execute(
            sql.SQL("CREATE EXTENSION vector WITH SCHEMA {} VERSION {}").format(
                sql.Identifier(schema), sql.Literal(version)
            )
        )
        require_archive_environment(connection, objects)
    with _environment(destination) as environment:
        tools._run(
            "pg_restore",
            [
                "--single-transaction",
                "--exit-on-error",
                "--no-owner",
                "--no-acl",
                "--schema=" + destination.namespace,
                "--dbname=" + make_conninfo(dbname=destination.database),
            ],
            environment=environment,
            source=archive,
            deadline=workspace._deadline,
        )
    with connection.transaction():
        for obj in objects:
            if obj["granted"]:
                connection.execute(
                    sql.SQL("GRANT SELECT,INSERT,DELETE ON {} TO {}").format(
                        sql.Identifier(obj["table"]), sql.Identifier(obj["runtime_user"])
                    )
                )
        for obj in records:
            connection.execute(
                sql.SQL("GRANT SELECT,INSERT ON {} TO {}").format(
                    sql.SQL(",").join(map(sql.Identifier, obj["tables"])),
                    sql.Identifier(obj["runtime_user"]),
                )
            )


def prepare_archive(
    owner, tools, archive_path, archive_digest, fingerprint, recovery, prepared_path
):
    catalog = forward_recovery_catalog(recovery.source_migration_digest)
    deadline = time.monotonic() + 300
    tools.qualify(deadline=deadline)
    # The exclusive locator below reserves this attempt before native mutation.
    # export_core later creates a new archive; partial output is never adopted.
    locator = Path(str(prepared_path) + ".workspace.json")
    if prepared_path.exists() or locator.exists():
        raise CoreStorageUnavailable("PostgreSQL recovery preparation output already exists.")
    with (
        _verified_archive(
            tools,
            owner._operator,
            archive_path,
            archive_digest,
            fingerprint,
            runtime_user=owner._runtime.user,
            deadline=deadline,
            profile="personal",
            expected_profile=catalog.declaration.archive_profile,
        ) as (archive, objects, records),
        open_connection(owner._operator) as control,
        _initialization_lock(control, owner._operator.namespace),
    ):
        current = inspect_current_history(
            control, expected_store_id=owner._revision.identity.store_id
        )
        owner._selection(control, current)
        require_maintenance_privileges(control, owner._runtime)
        with native_workspace(
            owner._operator, control, deadline=deadline, record_path=locator
        ) as workspace:
            _restore_workspace(workspace, tools, archive, objects, records)
            with native_snapshot(
                workspace,
                workspace._connection,
                fingerprint.history,
                recovery.source,
                timeout=max(1, int(deadline - time.monotonic())),
                profile="personal",
                migrations=catalog.source,
                expected_profile=catalog.declaration.catalog_profile,
            ) as snapshot:
                if snapshot.fingerprint() != fingerprint:
                    raise CoreStorageUnavailable(
                        "Restored recovery source differs from its fixed fingerprint."
                    )
            workspace._require_open()
            run_forward_migrations(workspace._connection, migrations=catalog.target)
            with native_snapshot(
                workspace,
                workspace._connection,
                fingerprint.history,
                recovery.source,
                timeout=max(1, int(deadline - time.monotonic())),
                profile="personal",
                migrations=catalog.target,
                admission_migration_digest=catalog.source_digest,
            ) as snapshot:
                prepared = export_core(
                    snapshot,
                    tools,
                    workspace._operator,
                    prepared_path,
                    timeout=max(1, int(deadline - time.monotonic())),
                    prepared=True,
                )
                actual = prepared.fingerprint
                if (actual.history, actual.event_id, actual.event_sequence) != (
                    fingerprint.history,
                    fingerprint.event_id,
                    fingerprint.event_sequence,
                ):
                    raise CoreStorageUnavailable(
                        "Recovery transformation changed canonical history."
                    )
    return prepared


def read_prepared_archive(tools, destination, archive_path, digest, runtime_user):
    """Read exact inert facts from an archive bound by the independent restore intent."""
    deadline = time.monotonic() + 60
    tools.qualify(deadline=deadline)
    with (
        _archive(archive_path) as source,
        tempfile.TemporaryFile(buffering=0) as envelope,
        tempfile.TemporaryFile(buffering=0) as native,
    ):
        _copy_archive(source, envelope, deadline)
        if _hash(envelope, deadline)[0] != digest:
            raise CoreStorageUnavailable("Prepared PostgreSQL archive differs from fixed custody.")
        metadata = unpack(envelope, native, deadline)
        fingerprint = prepared_fingerprint(metadata)
        from branespace.data_layer.postgresql.database.native_catalog import validate_manifest
        from branespace.data_layer.postgresql.extensions.record_recovery import (
            validate_manifest as validate_records,
        )

        names = [name for name, _count in fingerprint.table_counts]
        validate_manifest(metadata["native_vectors"], table_names=names, runtime_user=runtime_user)
        validate_records(metadata["record_fields"], table_names=names, runtime_user=runtime_user)
        _require_roster(
            tools,
            native,
            destination.namespace,
            deadline,
            metadata["native_vectors"],
            metadata["record_fields"],
            profile="personal",
        )
        return fingerprint
