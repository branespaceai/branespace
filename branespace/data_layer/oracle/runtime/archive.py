"""Native Oracle Data Pump archives under exact same-instance recovery custody."""

import hashlib
import json
import os
import re
import stat
import tempfile
import time
import zipfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import oracledb

from branespace.data_layer.oracle.database.catalog import (
    _VIEWS,
    fixed_catalog,
    identifier,
    native_definition,
    require_catalog,
    sequence_states,
    validate_native_manifest,
    vector_dimensions,
)
from branespace.data_layer.oracle.database.connection import open_connection
from branespace.data_layer.oracle.database.snapshot import table_columns
from branespace.data_layer.oracle.database.statements import execute, row, rows
from branespace.data_layer.oracle.extensions.record_recovery import (
    validate_manifest as validate_record_manifest,
)
from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys
from branespace.kernel.domain.substrate.storage import (
    CoreStorageFingerprint,
    CoreStorageUnavailable,
    storage_payload_digest,
)

TOOL_VERSION = "branespace-oracle-datapump-v1"
_MAX_METADATA = 16 * 1024 * 1024
_CHUNK = 1024 * 1024


class NativeRestoreOutcomeUnknown(CoreStorageUnavailable):
    """Replacement was entered; inspection, never automatic retry, must follow."""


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
    while chunk := stream.read(_CHUNK):
        _deadline(deadline)
        digest.update(chunk)
        size += len(chunk)
    stream.seek(0)
    return digest.hexdigest(), size


def _job(fingerprint, purpose):
    if purpose not in {"E", "V", "R"} or type(fingerprint) is not CoreStorageFingerprint:
        raise CoreStorageUnavailable("Oracle native job identity is invalid.")
    return "BR_" + purpose + "_" + fingerprint.digest[:24].upper()


def _unavailable(error):
    codes = sorted(set(re.findall(r"(?:ORA|DPY|DPI)-[0-9]{4,5}", str(error))))
    code = getattr(error.args[0], "code", None) if error.args else None
    suffix = (
        " (" + ",".join(codes) + ")"
        if codes
        else f" (native code {code})"
        if type(code) is int
        else ""
    )
    return CoreStorageUnavailable("Oracle Data Pump is unavailable" + suffix + ".")


@contextmanager
def _native_connection(destination, **options):
    # Sanitize native facts inside the connection boundary, which otherwise
    # intentionally hides driver details from ordinary application callers.
    with open_connection(destination, **options) as connection:
        try:
            yield connection
        except oracledb.Error as error:
            raise _unavailable(error) from None


def _directory_access(connection, directory):
    return {
        item["privilege"]
        for item in rows(
            connection,
            "SELECT privilege FROM all_tab_privs WHERE table_schema='SYS' AND table_name=:1 "
            "AND privilege IN ('READ','WRITE') AND (grantee IN (USER,'PUBLIC') OR "
            "grantee IN (SELECT role FROM session_roles))",
            (directory,),
        )
    }


def _require_directory(connection, operator, runtime):
    directory = operator.backup_directory
    if not directory or re.fullmatch(r"[A-Z][A-Z0-9_]{0,29}", directory) is None:
        raise CoreStorageUnavailable("Oracle backup requires a provisioned backup directory.")
    actual = row(
        connection,
        "SELECT SYS_CONTEXT('USERENV','SESSION_USER') AS principal, "
        "SYS_CONTEXT('USERENV','CURRENT_SCHEMA') AS namespace FROM dual",
    )
    if actual != {"principal": operator.namespace, "namespace": operator.namespace}:
        raise CoreStorageUnavailable("Oracle backup requires its exact schema owner.")
    if _directory_access(connection, directory) != {"READ", "WRITE"}:
        raise CoreStorageUnavailable("Oracle backup owner requires scoped directory access.")
    with _native_connection(runtime, namespace_required=False) as ordinary:
        if _directory_access(ordinary, directory):
            raise CoreStorageUnavailable(
                "Oracle backup directory must exclude the runtime account."
            )
    return directory


class _Pump:
    """Connection-local native jobs and files; no application authority is minted."""

    def __init__(self, connection, directory, owner, require_custody, deadline):
        self.connection, self.directory, self.owner = connection, directory, owner
        self.require_custody, self.deadline = require_custody, deadline
        self.error_codes = set()
        self.cleanup_jobs, self.owned_files = {}, set()

    def check(self):
        self.require_custody()
        _deadline(self.deadline)
        self.connection.call_timeout = max(1, int((self.deadline - time.monotonic()) * 1000))

    def exists(self, filename):
        self.check()
        with self.connection.cursor() as cursor:
            return (
                cursor.execute("SELECT BFILENAME(:1,:2) FROM dual", [self.directory, filename])
                .fetchone()[0]
                .fileexists()
            )

    def remove(self, filename):
        if self.exists(filename):
            with self.connection.cursor() as cursor:
                cursor.callproc("UTL_FILE.FREMOVE", [self.directory, filename])
        self.owned_files.discard(filename)

    def download(self, filename, target):
        self.check()
        with self.connection.cursor() as cursor:
            source = cursor.execute(
                "SELECT BFILENAME(:1,:2) FROM dual", [self.directory, filename]
            ).fetchone()[0]
            digest, position = hashlib.sha256(), 1
            while True:
                self.check()
                chunk = source.read(position, _CHUNK)
                if not chunk:
                    break
                digest.update(chunk)
                if target is not None:
                    target.write(chunk)
                position += len(chunk)
            return digest.hexdigest(), position - 1

    def upload(self, filename, source, expected):
        self.check()
        if self.exists(filename):
            raise CoreStorageUnavailable("Oracle native staging requires prior-job inspection.")
        with self.connection.cursor() as cursor:
            kind = self.connection.gettype("SYS.UTL_FILE.FILE_TYPE")
            handle = cursor.callfunc(
                "UTL_FILE.FOPEN", kind, [self.directory, filename, "wb", 32767]
            )
            self.owned_files.add(filename)
            try:
                digest, size = hashlib.sha256(), 0
                while chunk := source.read(32767):
                    self.check()
                    digest.update(chunk)
                    size += len(chunk)
                    cursor.callproc("UTL_FILE.PUT_RAW", [handle, chunk, False])
            finally:
                cursor.callproc("UTL_FILE.FCLOSE", [handle])
        if (digest.hexdigest(), size) != expected or self.download(filename, None) != expected:
            raise CoreStorageUnavailable("Oracle native staged bytes differ from their archive.")

    def status(self, handle, name, operation):
        self.check()
        with self.connection.cursor() as cursor:
            state, errors, restarts = cursor.var(str, 128), cursor.var(int), cursor.var(int)
            valid = cursor.var(int)
            codes = cursor.var(str, 2048)
            cursor.execute(
                """DECLARE s ku$_Status; BEGIN
                    DBMS_DATAPUMP.GET_STATUS(:h, 1+2+4+8, 0, :state, s);
                    :errors := s.job_status.error_count;
                    :codes := NULL;
                    :restarts := s.job_status.restart_count;
                    :valid := CASE WHEN s.job_status.job_name=:name AND
                        s.job_status.operation=:operation AND s.job_status.job_mode='TABLE'
                        AND s.job_description.owner=:owner THEN 1 ELSE 0 END;
                    IF s.wip IS NOT NULL THEN
                        FOR i IN 1..s.wip.COUNT LOOP
                            IF REGEXP_LIKE(s.wip(i).LogText,'ORA-[0-9]+') THEN
                                :errors := GREATEST(:errors,1);
                                :codes := SUBSTR(:codes || REGEXP_SUBSTR(s.wip(i).LogText,'ORA-[0-9]+') || ',',1,2000);
                            END IF;
                        END LOOP;
                    END IF;
                    IF s.error IS NOT NULL THEN
                        FOR i IN 1..s.error.COUNT LOOP
                            :errors := GREATEST(:errors,1);
                            :codes := SUBSTR(:codes || REGEXP_SUBSTR(s.error(i).LogText,'ORA-[0-9]+') || ',',1,2000);
                        END LOOP;
                    END IF;
                END;""",
                h=handle,
                state=state,
                errors=errors,
                codes=codes,
                restarts=restarts,
                valid=valid,
                name=name,
                operation=operation,
                owner=self.owner,
            )
            if valid.getvalue() != 1 or restarts.getvalue() != 0:
                raise CoreStorageUnavailable("Oracle native job differs from its exact operation.")
            self.error_codes.update(re.findall(r"ORA-[0-9]{5}", codes.getvalue() or ""))
            return state.getvalue(), errors.getvalue()

    def wait(self, handle, name, operation):
        errors = 0
        while True:
            state, observed = self.status(handle, name, operation)
            if type(observed) is not int or observed < 0:
                raise CoreStorageUnavailable("Oracle native job status is incomplete.")
            errors = max(errors, observed)
            if state in {"COMPLETED", "STOPPED", "NOT RUNNING"}:
                if state != "COMPLETED" or errors:
                    raise CoreStorageUnavailable(
                        "Oracle Data Pump did not complete without errors"
                        + (
                            " (" + ",".join(sorted(self.error_codes)) + ")"
                            if self.error_codes
                            else ""
                        )
                        + "."
                    )
                return
            if state not in {"DEFINING", "EXECUTING", "IDLING", "COMPLETING", "STOPPING"}:
                raise CoreStorageUnavailable("Oracle native job state is unsupported.")
            time.sleep(min(0.1, max(0, self.deadline - time.monotonic())))

    def finish(self, handle, name):
        self.check()
        with self.connection.cursor() as cursor:
            cursor.callproc("DBMS_DATAPUMP.DETACH", [handle])
            # VERIFY_ONLY may already have removed its master table.
            if cursor.execute("SELECT 1 FROM user_tables WHERE table_name=:1", [name]).fetchone():
                cursor.execute("DROP TABLE " + identifier(name) + " PURGE")

    def inspect(self, name, operation):
        """Wait/read back an existing exact job. Never start or resume it."""
        self.check()
        with self.connection.cursor() as cursor:
            existing = cursor.execute(
                "SELECT operation,job_mode FROM user_datapump_jobs WHERE job_name=:1", [name]
            ).fetchone()
            if existing is None:
                if cursor.execute(
                    "SELECT 1 FROM user_tables WHERE table_name=:1", [name]
                ).fetchone():
                    raise CoreStorageUnavailable("Oracle native job metadata is unrecognized.")
                return
            if existing != (operation, "TABLE"):
                raise CoreStorageUnavailable("Oracle native job identity conflicts.")
            handle = cursor.callfunc("DBMS_DATAPUMP.ATTACH", int, [name])
        self.wait(handle, name, operation)
        self.finish(handle, name)

    def run(self, operation, name, filename, *, verify=False):
        self.stage = "open"
        try:
            self._run(operation, name, filename, verify=verify)
        except oracledb.Error as error:
            raise CoreStorageUnavailable(
                str(_unavailable(error)) + " Stage: " + self.stage + "."
            ) from None

    def _run(self, operation, name, filename, *, verify=False):
        self.check()
        with self.connection.cursor() as cursor:
            if cursor.execute("SELECT 1 FROM user_objects WHERE object_name=:1", [name]).fetchone():
                raise CoreStorageUnavailable("Oracle native job requires prior inspection.")
            # Obtain the one export SCN before creating native job state. The
            # caller retains the database writer/DDL barrier throughout.
            scn = (
                cursor.callfunc("DBMS_FLASHBACK.GET_SYSTEM_CHANGE_NUMBER", int, [])
                if operation == "EXPORT"
                else None
            )
            if operation == "EXPORT" or verify:
                self.cleanup_jobs[name] = operation
            handle = cursor.callfunc("DBMS_DATAPUMP.OPEN", int, [operation, "TABLE", None, name])
            self.stage = "define"
            cursor.callproc("DBMS_DATAPUMP.ADD_FILE", [handle, filename, self.directory, None, 1])
            if operation == "EXPORT":
                self.owned_files.add(filename)
            cursor.callproc(
                "DBMS_DATAPUMP.METADATA_FILTER", [handle, "SCHEMA_EXPR", "= '" + self.owner + "'"]
            )
            cursor.callproc("DBMS_DATAPUMP.SET_PARAMETER", [handle, "KEEP_MASTER", 1])
            if operation == "EXPORT":
                cursor.callproc("DBMS_DATAPUMP.SET_PARAMETER", [handle, "CHECKSUM", 1])
                cursor.callproc(
                    "DBMS_DATAPUMP.SET_PARAMETER", [handle, "CHECKSUM_ALGORITHM", "SHA256"]
                )
                cursor.callproc("DBMS_DATAPUMP.SET_PARAMETER", [handle, "FLASHBACK_SCN", scn])
            else:
                cursor.callproc(
                    "DBMS_DATAPUMP.SET_PARAMETER", [handle, "TABLE_EXISTS_ACTION", "REPLACE"]
                )
                cursor.callproc(
                    "DBMS_DATAPUMP.SET_PARAMETER",
                    [handle, "VERIFY_ONLY" if verify else "VERIFY_CHECKSUM", 1],
                )
            # Exactly one dispatch. Failure from here never implies that the
            # server stopped; the deterministic job remains available to inspect.
            self.stage = "start"
            cursor.callproc("DBMS_DATAPUMP.START_JOB", [handle])
        self.stage = "wait"
        self.wait(handle, name, operation)
        self.stage = "finish"
        self.finish(handle, name)
        self.cleanup_jobs.pop(name, None)

    def cancel_readonly(self, name, operation):
        """Cancel only a capture/verification job created by this exact attempt."""
        self.check()
        with self.connection.cursor() as cursor:
            existing = cursor.execute(
                "SELECT operation,job_mode FROM user_datapump_jobs WHERE job_name=:1", [name]
            ).fetchone()
            if existing is None:
                if cursor.execute(
                    "SELECT 1 FROM user_tables WHERE table_name=:1", [name]
                ).fetchone():
                    raise CoreStorageUnavailable("Oracle temporary job cleanup needs inspection.")
                return
            if existing != (operation, "TABLE"):
                raise CoreStorageUnavailable("Oracle temporary job identity differs.")
            handle = cursor.callfunc("DBMS_DATAPUMP.ATTACH", int, [name])
            state, _ = self.status(handle, name, operation)
            if state == "COMPLETED":
                self.finish(handle, name)
            else:
                cursor.callproc("DBMS_DATAPUMP.STOP_JOB", [handle, 1, 0, 0])
                if cursor.execute(
                    "SELECT 1 FROM user_tables WHERE table_name=:1", [name]
                ).fetchone():
                    raise CoreStorageUnavailable("Oracle temporary job cleanup is incomplete.")


def _pump_for(lease, connection, deadline):
    operator, runtime = lease._namespace._operator, lease._namespace._runtime
    directory = _require_directory(connection, operator, runtime)
    return _Pump(connection, directory, operator.namespace, lease._require_open, deadline)


@contextmanager
def _staging_pump(lease, deadline):
    pump = None
    try:
        with _native_connection(lease._namespace._operator) as connection:
            pump = _pump_for(lease, connection, deadline)
            yield pump
    except BaseException as failure:
        if pump is not None and (pump.cleanup_jobs or pump.owned_files):
            try:
                with _native_connection(lease._namespace._operator) as connection:
                    cleanup = _pump_for(lease, connection, time.monotonic() + 20)
                    for name, operation in pump.cleanup_jobs.items():
                        cleanup.cancel_readonly(name, operation)
                    for filename in pump.owned_files:
                        cleanup.remove(filename)
            except Exception:
                failure.add_note("Oracle temporary backup state requires explicit inspection.")
        raise


def _metadata(snapshot, fingerprint, catalog, sequences, version, native):
    return {
        "format": TOOL_VERSION,
        "fingerprint": fingerprint.to_payload(),
        "catalog": catalog,
        "sequences": sequences,
        "server_version": version,
        "namespace": snapshot._owner._namespace._operator.namespace,
        "native_digest": native[0],
        "native_size": native[1],
    }


def export_core(snapshot, archive_path):
    snapshot.require_active()
    fingerprint = snapshot.fingerprint()
    catalog = require_catalog(snapshot._connection, transactions=snapshot._transactions)
    sequences = sequence_states(snapshot._connection)
    name = _job(fingerprint, "E")
    filename = name.lower() + ".dmp"
    try:
        with (
            _archive(archive_path, create=True) as stream,
            _staging_pump(snapshot._owner, snapshot._deadline) as pump,
        ):
            if pump.exists(filename):
                raise CoreStorageUnavailable("Oracle export requires prior-job inspection.")
            pump.run("EXPORT", name, filename)
            with zipfile.ZipFile(
                stream, "w", compression=zipfile.ZIP_STORED, allowZip64=True
            ) as archive:
                with archive.open("core.dmp", "w", force_zip64=True) as target:
                    native = pump.download(filename, target)
                encoded = json.dumps(
                    _metadata(
                        snapshot,
                        fingerprint,
                        catalog,
                        sequences,
                        pump.connection.version,
                        native,
                    ),
                    allow_nan=False,
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=True,
                ).encode("ascii")
                if len(encoded) > _MAX_METADATA:
                    raise CoreStorageUnavailable(
                        "Oracle backup catalog metadata exceeds its bound."
                    )
                archive.writestr("manifest.json", encoded)
            stream.flush()
            os.fsync(stream.fileno())
            digest, size = _hash(stream, snapshot._deadline)
            if snapshot.fingerprint() != fingerprint:
                raise CoreStorageUnavailable("Oracle data changed during native capture.")
            pump.remove(filename)
            return NativeCoreArchive(fingerprint, digest, size)
    except oracledb.Error as error:
        raise _unavailable(error) from None


def _read_metadata(archive, fingerprint, connection, current, runtime_user):
    entries = archive.infolist()
    if (
        len(entries) != 2
        or {item.filename for item in entries} != {"manifest.json", "core.dmp"}
        or any(item.compress_type != zipfile.ZIP_STORED or item.flag_bits & 1 for item in entries)
        or not 0 < archive.getinfo("manifest.json").file_size <= _MAX_METADATA
    ):
        raise CoreStorageUnavailable("Oracle archive member inventory is invalid.")
    try:
        value = json.loads(
            archive.read("manifest.json"),
            object_pairs_hook=json_object_without_duplicate_keys,
            parse_constant=lambda _value: (_ for _ in ()).throw(ValueError()),
        )
        if (
            type(value) is not dict
            or set(value)
            != {
                "format",
                "fingerprint",
                "catalog",
                "sequences",
                "server_version",
                "namespace",
                "native_digest",
                "native_size",
            }
            or value["format"] != TOOL_VERSION
            or value["fingerprint"] != json.loads(json.dumps(fingerprint.to_payload()))
            or value["server_version"] != connection.version
            or value["namespace"]
            != row(connection, "SELECT USER AS principal FROM dual")["principal"]
            or storage_payload_digest(value["catalog"]) != fingerprint.schema_digest
            or storage_payload_digest(value["sequences"]) != fingerprint.sequences_digest
            or type(value["native_digest"]) is not str
            or re.fullmatch(r"[0-9a-f]{64}", value["native_digest"]) is None
            or type(value["native_size"]) is not int
            or value["native_size"] <= 0
            or value["native_size"] != archive.getinfo("core.dmp").file_size
        ):
            raise ValueError
        _archive_catalog(value, current, runtime_user)
        _sequence_counters(value)
        return value
    except ValueError, TypeError, KeyError, UnicodeError, RecursionError:
        raise CoreStorageUnavailable(
            "Oracle archive differs from its retained native profile."
        ) from None


def _sequence_counters(metadata):
    identities = {
        (item["table_name"], item["column_name"]): item
        for item in metadata["catalog"]["identities"]
    }
    states = metadata["sequences"]
    if type(states) is not list or len(states) != len(identities):
        raise CoreStorageUnavailable("Oracle identity counter inventory is invalid.")
    counters = {}
    for item in states:
        if type(item) is not dict or set(item) != {"table_name", "column_name", "last_number"}:
            raise CoreStorageUnavailable("Oracle identity counter record is invalid.")
        key = (item["table_name"], item["column_name"])
        definition, counter = identities.get(key), item["last_number"]
        if (
            definition is None
            or key in counters
            or type(counter) is not int
            or not definition["min_value"] <= counter <= definition["max_value"]
        ):
            raise CoreStorageUnavailable("Oracle identity counter is outside its admitted profile.")
        counters[key] = counter
    return counters


def _archive_catalog(header, current, runtime_user):
    """Validate fixed DDL and dynamic layout recipes before native reconstruction."""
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


def inspect_native_replacement(lease, fingerprint, deadline):
    """Reconcile only the exact native job named by the retained backup identity."""
    try:
        with _native_connection(lease._namespace._operator) as connection:
            pump = _pump_for(lease, connection, deadline)
            name = _job(fingerprint, "R")
            pump.inspect(name, "IMPORT")
            # A completed import may have lost its acknowledgement before view
            # recompilation. Validate existing view/trigger definitions without
            # changing their source; no table/data replacement or native job is
            # started here. Exact catalog verification must still succeed.
            invalid = rows(
                connection,
                "SELECT object_name,object_type FROM user_objects "
                "WHERE object_type IN ('VIEW','TRIGGER') AND status='INVALID'",
            )
            for view in invalid:
                if view["object_type"] == "VIEW" and view["object_name"] not in _VIEWS:
                    raise CoreStorageUnavailable("Oracle restored view is not admitted.")
                pump.check()
                execute(
                    connection,
                    "ALTER "
                    + view["object_type"]
                    + " "
                    + identifier(view["object_name"])
                    + " COMPILE",
                )
            pump.remove(name.lower() + ".dmp")
    except oracledb.Error as error:
        raise _unavailable(error) from None


class PreparedNativeReplacement:
    def __init__(self, lease, archive, fingerprint, catalog, current, metadata, deadline):
        self._lease, self._archive, self._fingerprint = lease, archive, fingerprint
        self._catalog, self._current_catalog, self._metadata = catalog, current, metadata
        self._deadline, self._closed, self._used = deadline, False, False

    def _require_open(self):
        self._lease._require_open()
        _deadline(self._deadline)
        if self._closed:
            raise CoreStorageUnavailable("Oracle prepared replacement is closed.")

    def replace(self):
        self._require_open()
        if self._used:
            raise CoreStorageUnavailable("Oracle prepared replacement was already dispatched.")
        self._used = True
        name = _job(self._fingerprint, "R")
        phase = "remove_constraints"
        try:
            connection = self._lease._connection
            # Only constraints belonging to this already-admitted Core catalog
            # are removed. An external foreign key still prevents table removal.
            admitted = {item["table_name"] for item in self._current_catalog["tables"]}
            foreign = rows(
                connection,
                "SELECT table_name,constraint_name FROM user_constraints "
                "WHERE constraint_type='R' ORDER BY table_name,constraint_name",
            )
            for item in foreign:
                if item["table_name"] in admitted:
                    self._require_open()
                    execute(
                        connection,
                        "ALTER TABLE "
                        + identifier(item["table_name"])
                        + " DROP CONSTRAINT "
                        + identifier(item["constraint_name"]),
                    )
            phase = "remove_tables"
            for table in self._current_catalog["tables"]:
                self._require_open()
                execute(connection, "DROP TABLE " + identifier(table["table_name"]) + " PURGE")
            phase = "native_import"
            with _native_connection(
                self._lease._namespace._operator, namespace_required=False
            ) as native:
                pump = _pump_for(self._lease, native, self._deadline)
                pump.run("IMPORT", name, name.lower() + ".dmp")
                # Data Pump recreates native vector/record DDL, triggers, grants,
                # indexes and identities. Exact inspection completes view upkeep
                # and file cleanup, including after a lost acknowledgement.
            phase = "identity_counters"
            # Data Pump reconstructs identity counters from populated rows and
            # can lose reserved cached values. Retain their exact captured high
            # water marks, including gaps, as the existing recovery contract requires.
            counters = _sequence_counters(self._metadata)
            observed = {
                (item["table_name"], item["column_name"]): item["last_number"]
                for item in sequence_states(connection)
            }
            for item in self._catalog["identities"]:
                self._require_open()
                key = (item["table_name"], item["column_name"])
                counter = counters[key]
                if observed.get(key) == counter:
                    continue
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
            phase = "fingerprint"
            return self._lease.confirm_replacement(
                self._fingerprint, timeout=max(1, min(300, int(self._deadline - time.monotonic())))
            )
        except BaseException as error:
            self._lease._unknown = True
            if not isinstance(error, Exception):
                error.add_note("Oracle replacement requires inspection before further action.")
                raise
            cause = (
                _unavailable(error)
                if isinstance(error, oracledb.Error)
                else error
                if type(error) is CoreStorageUnavailable
                else None
            )
            raise NativeRestoreOutcomeUnknown(
                "Oracle replacement outcome requires exact inspection (stage "
                + phase
                + "; "
                + type(error).__name__
                + ")."
            ) from cause

    def close(self):
        self._closed = True


@contextmanager
def _verified_archive(
    connection,
    *,
    archive_path,
    expected_archive_digest,
    expected_fingerprint,
    catalog,
    runtime_user,
    deadline,
):
    with _archive(archive_path) as source, tempfile.TemporaryFile() as held:
        while chunk := source.read(_CHUNK):
            _deadline(deadline)
            held.write(chunk)
        held.flush()
        digest, _ = _hash(held, deadline)
        if type(expected_archive_digest) is not str or digest != expected_archive_digest:
            raise CoreStorageUnavailable("Oracle archive differs from retained provenance.")
        with zipfile.ZipFile(held, "r") as archive:
            metadata = _read_metadata(
                archive, expected_fingerprint, connection, catalog, runtime_user
            )
            yield held, archive, metadata


def verify_core_archive(
    connection, *, archive_path, archive_digest, fingerprint, catalog, runtime_user
):
    """Verify authenticated bytes and native metadata without staging an import."""
    if type(fingerprint) is not CoreStorageFingerprint:
        raise CoreStorageUnavailable("Oracle archive requires its exact retained fingerprint.")
    try:
        with _verified_archive(
            connection,
            archive_path=archive_path,
            expected_archive_digest=archive_digest,
            expected_fingerprint=fingerprint,
            catalog=catalog,
            runtime_user=runtime_user,
            deadline=time.monotonic() + 300,
        ):
            return fingerprint
    except (zipfile.BadZipFile, RuntimeError, OSError) as error:
        if isinstance(error, CoreStorageUnavailable):
            raise
        raise CoreStorageUnavailable("Oracle native archive could not be verified.") from None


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
    try:
        with _verified_archive(
            lease._connection,
            archive_path=archive_path,
            expected_archive_digest=expected_archive_digest,
            expected_fingerprint=expected_fingerprint,
            catalog=catalog,
            runtime_user=lease._namespace._runtime.user,
            deadline=deadline,
        ) as (held, archive, metadata):
            with _staging_pump(lease, deadline) as pump:
                name = _job(expected_fingerprint, "R")
                filename = name.lower() + ".dmp"
                with archive.open("core.dmp", "r") as native:
                    pump.upload(
                        filename, native, (metadata["native_digest"], metadata["native_size"])
                    )
                pump.run("IMPORT", _job(expected_fingerprint, "V"), filename, verify=True)
            prepared = PreparedNativeReplacement(
                lease,
                held,
                expected_fingerprint,
                metadata["catalog"],
                catalog,
                metadata,
                deadline,
            )
            try:
                yield prepared
            finally:
                prepared.close()
                # A failed entered replacement may still be running on the
                # server. Its file/job survive for exact later inspection.
                if not prepared._used:
                    with _native_connection(lease._namespace._operator) as connection:
                        _pump_for(lease, connection, time.monotonic() + 20).remove(filename)
    except oracledb.Error as error:
        raise _unavailable(error) from None
    except (zipfile.BadZipFile, RuntimeError, OSError) as error:
        if isinstance(error, CoreStorageUnavailable):
            raise
        raise CoreStorageUnavailable("Oracle native archive could not be prepared.") from None
