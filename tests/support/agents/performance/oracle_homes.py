"""Canonical prompt homes and cold byte restoration in the owned Oracle container.

The dedicated container is checked before every administrative operation. No
DSN, container name, schema name or filesystem path supplied by a caller can
replace its recorded custody. Credentials are private fixture inputs only.
"""

import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from statistics import median
from unittest import TestCase
from uuid import uuid4

from . import oracle
from .budgets import SCENARIOS, sample_counts
from .fixture import execute, initialize, model_server, mounted
from .homes import FixedHomes


def _container(directory):
    return oracle.inspect_owned(directory)["container_id"]


def _inside(directory, arguments, *, input=None, timeout=180):
    result = subprocess.run(
        ["docker", "exec", "-i", _container(directory), *arguments],
        input=input,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if result.returncode:
        diagnostic = dict(
            exit_code=result.returncode,
            oracle_codes=sorted(set(re.findall(r"ORA-\d{5}", result.stdout + result.stderr))),
        )
        path = Path(directory) / ("native-failure-" + uuid4().hex + ".json")
        oracle._write(path, json.dumps(diagnostic))
        raise RuntimeError("Owned Oracle fixture operation failed; see " + path.name + ".")
    return result.stdout


def _sql(directory, commands):
    return _inside(
        directory,
        ["sqlplus", "-s", "/", "as", "sysdba"],
        input=("WHENEVER SQLERROR EXIT FAILURE\n" + commands + "\nEXIT\n"),
    )


def snapshot(directory, scale, *, restore=False, artifact=None):
    if scale not in {"small", "large"}:
        raise ValueError("Unknown Oracle snapshot.")
    if artifact is not None and (
        type(artifact) is not str or re.fullmatch(r"[0-9a-f]{64}", artifact) is None
    ):
        raise ValueError("Oracle prepared snapshot requires an exact artifact.")
    # Both paths are literals owned inside this disposable container. Copies
    # happen only after Oracle acknowledges a clean shutdown, never live files.
    _sql(directory, "SHUTDOWN IMMEDIATE;")
    target = (
        "/opt/oracle/prompt-snapshots/"
        + ("prepared/" + artifact + "/" if artifact is not None else "")
        + scale
    )
    try:
        if restore:
            command = (
                f"test -f {target}/SHA256SUMS && cd {target}/data && sha256sum -c ../SHA256SUMS >/dev/null "
                "&& find /opt/oracle/oradata -mindepth 1 -maxdepth 1 -exec rm -rf -- {} + "
                f"&& cp -a --reflink=auto {target}/data/. /opt/oracle/oradata/ "
                f"&& cd /opt/oracle/oradata && sha256sum -c {target}/SHA256SUMS >/dev/null"
            )
        else:
            command = (
                f"test ! -e {target} && mkdir -p {target}/data "
                f"&& cp -a --reflink=auto /opt/oracle/oradata/. {target}/data/ "
                f"&& cd {target}/data && find . -type f -print0 | sort -z | xargs -0 sha256sum > ../SHA256SUMS"
            )
        _inside(directory, ["bash", "-c", command], timeout=600)
        digest = _inside(directory, ["sha256sum", target + "/SHA256SUMS"]).split()[0]
    finally:
        _sql(directory, "STARTUP;\nALTER PLUGGABLE DATABASE ALL OPEN;")
    return digest


class LogicalOracleSnapshots:
    """Restore only this fixture's two schemas without restarting its instance.

    The caller holds FixedHomes.exclusive across capture/restore and the whole
    child lifetime. Data Pump files remain private inside the owned container.
    Logical rows, sequence state, input bytes and the instance lifetime are
    verified independently; this makes no physical-datafile identity claim.
    """

    _directory_name = "BRANE_PROMPT_FIXED"
    _directory_path = "/opt/oracle/prompt-logical-snapshots"

    def __init__(self, root, directory):
        self.homes = FixedHomes(root)
        self.fixture = Path(directory).resolve()
        owner = json.loads((self.homes.root / "owner.json").read_text())["fixture_id"].replace(
            "-", ""
        )
        if re.fullmatch(r"[0-9a-f]{32}", owner) is None:
            raise RuntimeError("Logical snapshots require a generated fixed-home identity.")
        self._directory_name = "BR_PROMPT_" + owner[:20].upper()
        self._directory_path += "/" + owner
        self.target = json.loads((self.homes.root / "destination.json").read_text())
        self.roles = (self.target["operator_user"], self.target["runtime_user"])
        if (
            re.fullmatch(r"BRANE_T_[0-9A-F]{12}", self.roles[0]) is None
            or re.fullmatch(r"BRANE_R_[0-9A-F]{12}", self.roles[1]) is None
            or self.target["namespace"] != self.roles[0]
        ):
            raise RuntimeError("Logical restore requires the exact generated fixture roles.")
        self._owned()
        self.manifests = self.homes.root / "logical-database-snapshots"

    def _owned(self):
        status = oracle.inspect_owned(self.fixture)
        if (
            not status["running"]
            or status["health"] != "healthy"
            or self.target["host"] != "127.0.0.1"
            or self.target["port"] != status["port"]
            or self.target["service_name"] != "FREEPDB1"
            or self.target["transport"] != "local-tcp"
        ):
            raise RuntimeError("Logical snapshot target escaped its owned Oracle fixture.")
        return status

    @contextmanager
    def _admin(self):
        import oracledb

        status = self._owned()
        secret = json.loads((self.fixture / "credentials.json").read_text())
        connection = oracledb.connect(
            user=secret["user"],
            password=secret["password"],
            host="127.0.0.1",
            port=status["port"],
            service_name="FREEPDB1",
            mode=oracledb.AUTH_MODE_SYSDBA,
            tcp_connect_timeout=5,
            retry_count=0,
        )
        connection.call_timeout = 30_000
        try:
            yield connection
        finally:
            connection.close()

    @staticmethod
    def _identity(cursor):
        row = cursor.execute(
            "SELECT d.dbid,i.instance_name,TO_CHAR(i.startup_time,'YYYY-MM-DD HH24:MI:SS'),"
            "SYS_CONTEXT('USERENV','CON_NAME') FROM v$database d CROSS JOIN v$instance i"
        ).fetchone()
        if row[3] != "FREEPDB1":
            raise RuntimeError("Logical snapshot is not in the owned test PDB.")
        return dict(database_id=row[0], instance_name=row[1], startup_time=row[2], pdb=row[3])

    def _idle(self, cursor):
        count = cursor.execute(
            "SELECT COUNT(*) FROM v$session WHERE username IN (:1,:2)",
            self.roles,
        ).fetchone()[0]
        if count:
            raise RuntimeError("Close every fixture client before restoring its schemas.")

    @staticmethod
    def _encoded(value):
        def extra(item):
            if isinstance(item, bytes):
                return {"bytes": item.hex()}
            if isinstance(item, Decimal):
                return {"decimal": str(item)}
            if isinstance(item, (date, datetime)):
                return {"datetime": item.isoformat()}
            if callable(getattr(item, "read", None)):
                return item.read()
            if callable(getattr(item, "tolist", None)):
                return item.tolist()
            raise TypeError("Unrecognized native logical snapshot value.")

        return json.dumps(
            value,
            default=extra,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode()

    def _fingerprint(self, connection, *, record=None):
        result = {}
        with connection.cursor() as cursor:
            for role in self.roles:
                tables = cursor.execute(
                    "SELECT table_name FROM dba_tables WHERE owner=:1 "
                    "AND nested='NO' AND secondary='N' ORDER BY table_name",
                    [role],
                ).fetchall()
                for (table,) in tables:
                    if re.fullmatch(r"[A-Z][A-Z0-9_$#]*", table) is None:
                        raise RuntimeError("Fixture table identity is not a plain identifier.")
                    columns = cursor.execute(
                        "SELECT column_name,data_type,data_length,data_precision,data_scale,nullable "
                        "FROM dba_tab_columns WHERE owner=:1 AND table_name=:2 ORDER BY column_id",
                        [role, table],
                    ).fetchall()
                    # Read each LOB inline with its row instead of adding one
                    # fixture-only network call per payload during restoration.
                    cursor.execute(f'SELECT * FROM "{role}"."{table}"', fetch_lobs=False)
                    rows = []
                    while batch := cursor.fetchmany(1024):
                        rows.extend(hashlib.sha256(self._encoded(row)).hexdigest() for row in batch)
                    result[role + "." + table] = dict(
                        columns=columns,
                        rows=len(rows),
                        digest=hashlib.sha256("".join(sorted(rows)).encode()).hexdigest(),
                    )
                sequences = cursor.execute(
                    "SELECT CASE WHEN i.table_name IS NULL THEN s.sequence_name "
                    "ELSE i.table_name||'.'||i.column_name END,"
                    "s.min_value,s.max_value,s.increment_by,s.cycle_flag,s.order_flag,s.cache_size,s.last_number "
                    "FROM dba_sequences s LEFT JOIN dba_tab_identity_cols i "
                    "ON i.owner=s.sequence_owner AND i.sequence_name=s.sequence_name "
                    "WHERE s.sequence_owner=:1 ORDER BY 1",
                    [role],
                ).fetchall()
                result[role + ".sequences"] = sequences
        result["external_grants"] = self._external_grants(connection)
        encoded = self._encoded(result)
        if record is not None:
            record.update(json.loads(encoded))
        return hashlib.sha256(encoded).hexdigest()

    def _sequence_statements(self, components):
        statements = []
        for role in self.roles:
            for record in components.get(role + ".sequences", ()):
                if not isinstance(record, (list, tuple)) or len(record) != 8:
                    raise RuntimeError("Invalid fixed Oracle sequence definition.")
                name, minimum, maximum, increment, cycle, ordered, cache, frontier = record
                if (
                    type(name) is not str
                    or re.fullmatch(r"[A-Z][A-Z0-9_$#]*(\.[A-Z][A-Z0-9_$#]*)?", name) is None
                    or any(
                        type(value) is not int
                        for value in (minimum, maximum, increment, cache, frontier)
                    )
                    or not minimum <= frontier <= maximum
                    or increment == 0
                    or cache not in (0,)
                    and cache < 2
                    or cycle not in ("Y", "N")
                    or ordered not in ("Y", "N")
                ):
                    raise RuntimeError("Invalid fixed Oracle sequence definition.")
                options = (
                    f"START WITH {frontier} MINVALUE {minimum} MAXVALUE {maximum} INCREMENT BY {increment} "
                    + ("CYCLE " if cycle == "Y" else "NOCYCLE ")
                    + ("ORDER " if ordered == "Y" else "NOORDER ")
                    + (f"CACHE {cache}" if cache else "NOCACHE")
                )
                if "." in name:
                    table, column = name.split(".")
                    statements.append(
                        f'ALTER TABLE "{role}"."{table}" MODIFY "{column}" '
                        f"GENERATED AS IDENTITY ({options})"
                    )
                else:
                    statements.append(f'ALTER SEQUENCE "{role}"."{name}" RESTART {options}')
        return statements

    def _prepare_sequence_frontiers(self, connection, components):
        # A cached LAST_NUMBER is an allocation frontier, not the next cached
        # value. Set the disposable seed and every restore to that same next
        # value without disabling caching or excluding it from the fingerprint.
        with connection.cursor() as cursor:
            unsupported = cursor.execute(
                "SELECT COUNT(*) FROM dba_sequences WHERE sequence_owner IN (:1,:2) AND "
                "(scale_flag='Y' OR extend_flag='Y' OR sharded_flag='Y' OR session_flag='Y' OR keep_value='Y')",
                self.roles,
            ).fetchone()[0]
            if unsupported:
                raise RuntimeError("Fixed Oracle snapshots require ordinary persistent sequences.")
            statements = self._sequence_statements(components)
            identity_tables = {
                (role, name.partition(".")[0])
                for role in self.roles
                for name, *_ in components.get(role + ".sequences", ())
                if "." in name
            }
            invalid_sql = (
                "SELECT o.owner,o.object_type,o.object_name,t.table_owner,t.table_name "
                "FROM dba_objects o LEFT JOIN dba_triggers t ON o.object_type='TRIGGER' "
                "AND t.owner=o.owner AND t.trigger_name=o.object_name "
                "WHERE o.owner IN (:1,:2) AND o.status!='VALID' ORDER BY 1,2,3"
            )
            if cursor.execute(invalid_sql, self.roles).fetchall():
                raise RuntimeError("Fixed Oracle schema is invalid before resetting its sequences.")
            for statement in statements:
                cursor.execute(statement)
            # ALTER TABLE on an identity column invalidates its table triggers.
            # Recompile only those dependencies, without replacing source or changing grants.
            invalid = cursor.execute(invalid_sql, self.roles).fetchall()
            for owner, kind, name, table_owner, table in invalid:
                if (
                    kind != "TRIGGER"
                    or owner != table_owner
                    or (owner, table) not in identity_tables
                    or re.fullmatch(r"[A-Z][A-Z0-9_$#]*", name) is None
                ):
                    raise RuntimeError(
                        "Unexpected invalid dependency after resetting Oracle sequences."
                    )
            for owner, _, name, _, _ in invalid:
                cursor.execute(f'ALTER TRIGGER "{owner}"."{name}" COMPILE REUSE SETTINGS')
            if invalid and cursor.execute(invalid_sql, self.roles).fetchall():
                raise RuntimeError("Oracle identity table triggers could not be recompiled.")

    def _restore_difference(self, manifest, actual, digest, identity):
        """Retain schema/count/hash differences, never any selected row value."""
        expected = manifest.get("logical_components")
        changes = (
            None
            if expected is None
            else {
                name: dict(expected=expected.get(name), actual=actual.get(name))
                for name in sorted(expected.keys() | actual.keys())
                if expected.get(name) != actual.get(name)
            }
        )
        path = self.manifests / ("restore-difference-" + uuid4().hex + ".json")
        oracle._write(
            path,
            json.dumps(
                dict(
                    schema="owned-oracle-logical-difference.v1",
                    snapshot=manifest["dump_file"],
                    expected_sha256=manifest["logical_sha256"],
                    actual_sha256=digest,
                    expected_instance=manifest["instance"],
                    actual_instance=identity,
                    expected_components_available=expected is not None,
                    changed_components=changes,
                    actual_components=actual if expected is None else None,
                ),
                sort_keys=True,
            )
            + "\n",
        )
        return path

    def _grant_statement(self, grant):
        owner, name, grantee, privilege, grantable = grant
        if (
            owner != "SYS"
            or grantee not in self.roles
            or grantable != "NO"
            or (privilege, name)
            not in {
                ("EXECUTE", "DBMS_LOCK"),
                ("EXECUTE", "DBMS_CRYPTO"),
                ("EXECUTE", "DBMS_FLASHBACK"),
                ("SELECT", "V_$SYSTEM_PARAMETER"),
            }
        ):
            raise RuntimeError("External logical fixture grant is outside its exact custody.")
        return f'GRANT {privilege} ON "SYS"."{name}" TO "{grantee}"'

    def _external_grants(self, connection):
        with connection.cursor() as cursor:
            values = cursor.execute(
                "SELECT owner,table_name,grantee,privilege,grantable FROM dba_tab_privs "
                "WHERE owner='SYS' AND grantee IN (:1,:2) ORDER BY table_name,grantee,privilege",
                self.roles,
            ).fetchall()
        for value in values:
            self._grant_statement(value)
        return values

    def _manifest_path(self, scale, artifact):
        if scale not in {"small", "large"}:
            raise ValueError("Unknown logical Oracle snapshot scale.")
        if artifact is not None and (
            type(artifact) is not str or re.fullmatch(r"[0-9a-f]{64}", artifact) is None
        ):
            raise ValueError("Logical Oracle snapshot requires an exact source artifact.")
        return self.manifests / ((artifact or "seed") + "-" + scale + ".json")

    def _dump_digest(self, filename):
        return _inside(self.fixture, ["sha256sum", self._directory_path + "/" + filename]).split()[
            0
        ]

    def _pump(self, connection, operation, filename, *, users_only=False):
        name = "BR_P_" + uuid4().hex[:24].upper()
        with connection.cursor() as cursor:
            handle = cursor.callfunc("DBMS_DATAPUMP.OPEN", int, [operation, "SCHEMA", None, name])
            cursor.callproc(
                "DBMS_DATAPUMP.ADD_FILE", [handle, filename, self._directory_name, None, 1]
            )
            cursor.callproc(
                "DBMS_DATAPUMP.ADD_FILE", [handle, name + ".log", self._directory_name, None, 3]
            )
            cursor.callproc(
                "DBMS_DATAPUMP.METADATA_FILTER",
                [handle, "SCHEMA_EXPR", "IN ('" + "','".join(self.roles) + "')"],
            )
            cursor.callproc("DBMS_DATAPUMP.SET_PARAMETER", [handle, "KEEP_MASTER", 1])
            if operation == "EXPORT":
                cursor.callproc("DBMS_DATAPUMP.SET_PARAMETER", [handle, "USER_METADATA", 1])
                cursor.callproc(
                    "DBMS_DATAPUMP.SET_PARAMETER",
                    [
                        handle,
                        "FLASHBACK_SCN",
                        cursor.callfunc("DBMS_FLASHBACK.GET_SYSTEM_CHANGE_NUMBER", int, []),
                    ],
                )
                cursor.callproc("DBMS_DATAPUMP.SET_PARAMETER", [handle, "CHECKSUM", 1])
                cursor.callproc(
                    "DBMS_DATAPUMP.SET_PARAMETER", [handle, "CHECKSUM_ALGORITHM", "SHA256"]
                )
            else:
                cursor.callproc("DBMS_DATAPUMP.SET_PARAMETER", [handle, "VERIFY_CHECKSUM", 1])
                cursor.callproc(
                    "DBMS_DATAPUMP.METADATA_FILTER",
                    [
                        handle,
                        "INCLUDE_PATH_EXPR" if users_only else "EXCLUDE_PATH_EXPR",
                        "IN ('USER')",
                    ],
                )
            cursor.callproc("DBMS_DATAPUMP.START_JOB", [handle])
            deadline, errors, observed_codes = time.monotonic() + 300, 0, set()
            while time.monotonic() < deadline:
                state, count, valid = cursor.var(str, 128), cursor.var(int), cursor.var(int)
                restarts, entries = cursor.var(int), cursor.var(int)
                codes = cursor.var(str, 2000)
                cursor.execute(
                    """DECLARE s ku$_Status; BEGIN
                    DBMS_DATAPUMP.GET_STATUS(:h, 1+2+4+8, 1, :state, s);
                    :errors := s.job_status.error_count;
                    :restarts := s.job_status.restart_count;
                    :entries := 0; :codes := NULL;
                    :valid := CASE WHEN s.job_status.job_name=:name AND
                        s.job_status.operation=:operation AND s.job_status.job_mode='SCHEMA'
                        AND s.job_status.restart_count=0 THEN 1 ELSE 0 END;
                    IF s.error IS NOT NULL AND s.error.COUNT>0 THEN
                        :entries := s.error.COUNT;
                        :errors := GREATEST(:errors,1);
                        FOR i IN 1..s.error.COUNT LOOP
                            FOR n IN 1..REGEXP_COUNT(s.error(i).LogText,'ORA-[0-9]{5}') LOOP
                                :codes := SUBSTR(:codes || REGEXP_SUBSTR(s.error(i).LogText,
                                    'ORA-[0-9]{5}',1,n) || ',',1,1900);
                            END LOOP;
                        END LOOP;
                    END IF;
                END;""",
                    h=handle,
                    state=state,
                    errors=count,
                    valid=valid,
                    name=name,
                    operation=operation,
                    restarts=restarts,
                    entries=entries,
                    codes=codes,
                )
                errors = max(errors, count.getvalue() or 0)
                observed_codes.update(re.findall(r"ORA-\d{5}", codes.getvalue() or ""))
                terminal = state.getvalue() in {"COMPLETED", "STOPPED", "NOT RUNNING"}
                if (
                    valid.getvalue() != 1
                    or type(count.getvalue()) is not int
                    or count.getvalue() < 0
                    or terminal
                    and (state.getvalue() != "COMPLETED" or errors)
                ):
                    oracle._write(
                        self.fixture / ("native-pump-" + name + ".json"),
                        json.dumps(
                            dict(
                                operation=operation,
                                job=name,
                                state=state.getvalue(),
                                error_count=count.getvalue(),
                                maximum_error_count=errors,
                                valid=valid.getvalue(),
                                restarts=restarts.getvalue(),
                                error_entries=entries.getvalue(),
                                oracle_codes=sorted(observed_codes),
                                private_log=name + ".log",
                            )
                        ),
                    )
                    raise RuntimeError(
                        "Owned logical snapshot job did not complete cleanly; no retry."
                    )
                if state.getvalue() == "COMPLETED":
                    cursor.callproc("DBMS_DATAPUMP.DETACH", [handle])
                    cursor.execute('DROP TABLE "SYS"."' + name + '" PURGE')
                    return
            raise RuntimeError("Owned logical snapshot job exceeded its bound; no retry.")

    def capture(self, scale, *, artifact=None):
        manifest = self._manifest_path(scale, artifact)
        if manifest.exists():
            raise RuntimeError("An immutable logical Oracle snapshot already exists.")
        if not self.manifests.exists():
            self.manifests.mkdir(mode=0o700)
            _inside(self.fixture, ["mkdir", "-p", "/opt/oracle/prompt-logical-snapshots"])
            _inside(self.fixture, ["mkdir", "-m", "700", self._directory_path])
            _sql(
                self.fixture,
                "ALTER SESSION SET CONTAINER=FREEPDB1;\n"
                f"CREATE DIRECTORY {self._directory_name} AS '{self._directory_path}';",
            )
        filename = (artifact or "seed") + "-" + scale + ".dmp"
        with self._admin() as connection, connection.cursor() as cursor:
            self._idle(cursor)
            components = {}
            self._fingerprint(connection, record=components)
            self._prepare_sequence_frontiers(connection, components)
            identity, before = (
                self._identity(cursor),
                self._fingerprint(connection, record=components),
            )
            external = self._external_grants(connection)
            self._pump(connection, "EXPORT", filename)
            if self._identity(cursor) != identity or self._fingerprint(connection) != before:
                raise RuntimeError("Fixture changed while capturing its logical Oracle snapshot.")
        oracle._write(
            manifest,
            json.dumps(
                dict(
                    schema="owned-oracle-logical-snapshot.v1",
                    container_id=self._owned()["container_id"],
                    instance=identity,
                    roles=self.roles,
                    logical_sha256=before,
                    dump_file=filename,
                    dump_sha256=self._dump_digest(filename),
                    logical_components=components,
                    sequence_frontiers_prepared=True,
                    external_grants=external,
                    scale=scale,
                    source_artifact=artifact,
                ),
                sort_keys=True,
            )
            + "\n",
        )
        return before

    def restore(self, scale, *, artifact=None):
        manifest = json.loads(self._manifest_path(scale, artifact).read_text())
        expected_file = (artifact or "seed") + "-" + scale + ".dmp"
        if (
            manifest.get("schema") != "owned-oracle-logical-snapshot.v1"
            or manifest["container_id"] != self._owned()["container_id"]
            or manifest["roles"] != list(self.roles)
            or manifest["dump_file"] != expected_file
            or manifest["scale"] != scale
            or manifest["source_artifact"] != artifact
            or self._dump_digest(expected_file) != manifest["dump_sha256"]
        ):
            raise RuntimeError("Logical Oracle snapshot custody or bytes changed.")
        components = manifest.get("logical_components")
        if (
            components is not None
            and hashlib.sha256(self._encoded(components)).hexdigest() != manifest["logical_sha256"]
        ):
            raise RuntimeError("Logical Oracle component evidence differs from its fixed digest.")
        if manifest.get("sequence_frontiers_prepared") is True:
            self._sequence_statements(components)
        grants = [self._grant_statement(value) for value in manifest["external_grants"]]
        pending = self.manifests / "restore-in-progress.json"
        oracle._write(pending, json.dumps(dict(snapshot=expected_file, outcome="unknown")) + "\n")
        with self._admin() as connection, connection.cursor() as cursor:
            self._idle(cursor)
            before = self._identity(cursor)
            if before != manifest["instance"]:
                raise RuntimeError("The Oracle instance restarted between samples.")
            for role in reversed(self.roles):
                cursor.execute('DROP USER "' + role + '" CASCADE')
            # Schema exports omit grants on SYS-owned packages. Create only
            # the two users first, restore those exact grants, then admit the
            # schema whose virtual columns depend on their compiled functions.
            self._pump(connection, "IMPORT", expected_file, users_only=True)
            for statement in grants:
                cursor.execute(statement)
            self._pump(connection, "IMPORT", expected_file)
            if manifest.get("sequence_frontiers_prepared") is True:
                self._prepare_sequence_frontiers(connection, manifest["logical_components"])
            components = {}
            identity, digest = (
                self._identity(cursor),
                self._fingerprint(connection, record=components),
            )
            if identity != manifest["instance"] or digest != manifest["logical_sha256"]:
                difference = self._restore_difference(manifest, components, digest, identity)
                raise RuntimeError(
                    "Logical Oracle restore differs from its fixed seed; see "
                    + difference.name
                    + "."
                )
        pending.unlink()
        return dict(
            schema="owned-oracle-logical-restore.v1",
            database_sha256=digest,
            database_snapshot_kind="logical_schema_datapump",
            dump_sha256=manifest["dump_sha256"],
            instance_identity=identity,
            instance_before=before,
            instance_after=identity,
            database_restarted=False,
            container_id=manifest["container_id"],
        )

    def describe(self, scale, *, artifact=None):
        manifest = json.loads(self._manifest_path(scale, artifact).read_text())
        return dict(
            database_snapshot_kind="logical_schema_datapump",
            instance_identity=manifest["instance"],
            dump_sha256=manifest["dump_sha256"],
            container_id=manifest["container_id"],
        )


@contextmanager
def credentials(root, directory):
    oracle.inspect_owned(directory)
    values = json.loads((Path(root) / "credentials.json").read_text())
    names = ("BRANE_PROMPT_ORACLE_OPERATOR", "BRANE_PROMPT_ORACLE_RUNTIME")
    before = {name: os.environ.get(name) for name in names}
    try:
        for name, value in zip(names, (values["operator"], values["runtime"]), strict=True):
            os.environ[name] = value
        yield
    finally:
        for name, value in before.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def _create_roles(root, directory):
    from tests.support.substrate.oracle import OracleFixture

    environment = oracle.test_environment(directory)
    os.environ["BRANESPACE_TEST_ORACLE_FIXTURE"] = environment["BRANESPACE_TEST_ORACLE_FIXTURE"]

    class SeedRoles(OracleFixture, TestCase):
        initialize_storage = False

    SeedRoles.setUpClass()
    # The container owns these users until disposal. No native home instance is
    # eligible and no schema is dropped or created outside this recorded owner.
    with SeedRoles.admin() as connection, connection.cursor() as cursor:
        for user in SeedRoles.created_users:
            cursor.execute(f"ALTER USER {user} QUOTA UNLIMITED ON USERS")
    oracle._write(
        Path(root) / "credentials.json",
        json.dumps(
            {"operator": SeedRoles.owner.password(), "runtime": SeedRoles.runtime.password()}
        ),
    )
    target = dict(
        host="127.0.0.1",
        port=SeedRoles.native["port"],
        service_name="FREEPDB1",
        namespace=SeedRoles.owner.namespace,
        operator_user=SeedRoles.owner.user,
        runtime_user=SeedRoles.runtime.user,
        operator_secret_ref="env:BRANE_PROMPT_ORACLE_OPERATOR",
        runtime_secret_ref="env:BRANE_PROMPT_ORACLE_RUNTIME",
        transport="local-tcp",
    )
    oracle._write(
        Path(root) / "destination.json",
        json.dumps(target, sort_keys=True, separators=(",", ":")) + "\n",
    )
    return target


def _counts(session):
    from branespace.data_layer.oracle.database.statements import row

    return {
        table: int(row(session._connection, "SELECT COUNT(*) AS total FROM " + table)["total"])
        for table in ("events", "jobs", "runs", "moves", "branes", "relations")
    }


def _grow(home, targets, *, progress=None):
    """Use canonical writers; pad unrelated records to the fixed SQLite sizes."""
    from branespace.app.runtime.storage.selection import select_core_storage
    from branespace.kernel.domain.substrate.branes import RelationParticipant
    from branespace.kernel.services.branes.service import BraneRegistryService
    from branespace.kernel.services.extensions.runtime.service import RuntimeService

    with select_core_storage(home) as selected:
        provider = selected.conversation_storage()
        with provider.session(readonly=True) as session, session.read_snapshot():
            counts = _counts(session)
        with provider.session() as session:
            runtime = RuntimeService(
                runtime=session.runtime, events=session.events, transactions=session.transactions
            )
            graph = BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session.transactions,
            )
            with session.transaction() as scope:
                anchor = graph.create_brane_in_current_transaction(
                    scope=scope,
                    brane_type="fixture.performance.anchor",
                    actor_id="local.node.operator",
                )
                neighbor = graph.create_brane_in_current_transaction(
                    scope=scope,
                    brane_type="fixture.performance.object",
                    actor_id="local.node.operator",
                )
            for kind in ("jobs", "branes", "relations", "events"):
                while counts[kind] < targets[kind]:
                    with session.transaction() as scope:
                        for _ in range(min(500, targets[kind] - counts[kind])):
                            common = dict(scope=scope, actor_id="local.node.operator")
                            if kind == "jobs":
                                job = runtime.create_job_in_current_transaction(
                                    **common,
                                    job_type="fixture.performance.task",
                                    payload={"ordinal": counts[kind]},
                                )
                                runtime.transition_job_in_current_transaction(
                                    **common, job_id=job.id, state="running"
                                )
                                run = runtime.create_run_in_current_transaction(
                                    **common, job_id=job.id
                                )
                                runtime.transition_run_in_current_transaction(
                                    **common, run_id=run.id, state="running"
                                )
                                move = runtime.create_move_in_current_transaction(
                                    **common,
                                    run_id=run.id,
                                    move_type="fixture.performance.move",
                                    payload={},
                                )
                                runtime.transition_move_in_current_transaction(
                                    **common, move_id=move.id, state="running"
                                )
                                runtime.transition_move_in_current_transaction(
                                    **common, move_id=move.id, state="completed"
                                )
                                runtime.transition_run_in_current_transaction(
                                    **common, run_id=run.id, state="completed"
                                )
                                runtime.transition_job_in_current_transaction(
                                    **common, job_id=job.id, state="completed"
                                )
                            elif kind == "branes":
                                graph.create_brane_in_current_transaction(
                                    **common, brane_type="fixture.performance.node"
                                )
                            elif kind == "relations":
                                graph.create_relation_in_current_transaction(
                                    **common,
                                    relation_type="fixture.performance.related",
                                    participants=(
                                        RelationParticipant("source", "brane", anchor.id, 1),
                                        RelationParticipant("target", "brane", neighbor.id, 2),
                                    ),
                                )
                            else:
                                session.events.append(
                                    event_type="fixture.performance.background",
                                    source="fixture",
                                    actor_id=None,
                                    payload={"ordinal": counts[kind]},
                                )
                            counts[kind] += 1
                    with session.read_snapshot():
                        counts = _counts(session)
                if progress is not None:
                    progress("padding", dict(kind=kind, counts=counts))
        provider.close()
    return counts


def build(root, directory, sqlite_root, *, logical=False, progress=None):
    """Build once; select logical restoration explicitly for persistent-instance runs."""
    from branespace.app.runtime.storage.selection import initialize_selected_core
    from branespace.bootstrap.home.paths import ensure_home

    from .scenarios import prepare

    homes = FixedHomes.create(root)
    _create_roles(homes.root, directory)
    snapshots = LogicalOracleSnapshots(root, directory) if logical else None
    expected = json.loads((Path(sqlite_root) / "datasets.json").read_text())
    result = {}
    with homes.exclusive(), credentials(root, directory), model_server() as server:

        def initializer(work):
            home = ensure_home(work / ".branespace")
            initialize_selected_core(
                home, engine="oracle", destination=homes.root / "destination.json"
            )
            return home

        metadata = initialize(homes.work, server.server_port, home_initializer=initializer)
        if progress is not None:
            progress("initialized", {})
        metadata["engine"], metadata["oracle_container"] = "oracle", str(Path(directory).resolve())
        (homes.work / "case.json").write_text(json.dumps(metadata) + "\n")
        with mounted(homes.work, metadata) as (service, worker, _runtime):
            short = service.create_session(
                command_origin="local.cli",
                authority_scope=f"app_home:{service.app_home}",
                idempotency_key="fixed-short-conversation",
            ).session.session_id

            async def history():
                for conversation, turns in ((metadata["conversation_id"], 200), (short, 20)):
                    for index in range(turns):
                        await execute(
                            service,
                            worker,
                            metadata | {"conversation_id": conversation},
                            key=f"oracle-seed-{conversation}-{index}",
                        )
                        if progress is not None and (index + 1) % 20 == 0:
                            progress("history", dict(conversation_turns=turns, completed=index + 1))

            asyncio.run(history())
        metadata["short_conversation_id"] = short
        (homes.work / "case.json").write_text(json.dumps(metadata) + "\n")
        metadata = prepare(homes.work, role_set="full")
        if progress is not None:
            progress("scenarios_prepared", {})
        for scale in ("small",):
            counts = _grow(
                homes.work / metadata["home"], expected[scale]["counts"], progress=progress
            )
            # Optimizer maintenance belongs only to this owned test schema.
            target = json.loads((homes.root / "destination.json").read_text())
            _sql(
                directory,
                "ALTER SESSION SET CONTAINER=FREEPDB1;\nBEGIN DBMS_STATS.GATHER_SCHEMA_STATS('"
                + target["namespace"]
                + "', options=>'GATHER', estimate_percent=>100); END;\n/",
            )
            db_digest = snapshots.capture(scale) if snapshots else snapshot(directory, scale)
            if progress is not None:
                progress("captured", dict(scale=scale, database_sha256=db_digest))
            result[scale] = dict(
                counts=counts, database_sha256=db_digest, input_sha256=homes.capture(scale)
            )
            if snapshots:
                result[scale].update(snapshots.describe(scale))
            if scale == "small":
                (homes.work / "case.json").write_text(
                    json.dumps(metadata | {"conversation_id": short}) + "\n"
                )
                result["short"] = dict(result[scale], input_sha256=homes.capture("short"))
                (homes.work / "case.json").write_text(json.dumps(metadata) + "\n")
        (homes.root / "datasets.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def prepare_source(root, directory, *, logical=False):
    """Upgrade the immutable seed once; never reseed conversation history."""
    from branespace.app.runtime.storage.maintenance import maintain_selected_core
    from branespace.app.runtime.storage.selection import admitted_provider

    homes = FixedHomes(root)
    original = json.loads((homes.root / "datasets.json").read_text())
    snapshots = LogicalOracleSnapshots(root, directory) if logical else None
    if logical and original["small"].get("database_snapshot_kind") != "logical_schema_datapump":
        raise RuntimeError("Logical preparation requires its immutable same-instance logical seed.")
    admitted_provider.cache_clear()
    artifact = admitted_provider(engine="oracle").artifact_digest
    with homes.exclusive(), credentials(root, directory):
        homes.restore("small")
        restored = (
            snapshots.restore("small")["database_sha256"]
            if snapshots
            else snapshot(directory, "small", restore=True)
        )
        if restored != original["small"]["database_sha256"]:
            raise RuntimeError("The original Oracle seed changed.")
        metadata = json.loads((homes.work / "case.json").read_text())
        maintain_selected_core(homes.work / metadata["home"])
        digest = (
            snapshots.capture("small", artifact=artifact)
            if snapshots
            else snapshot(directory, "small", artifact=artifact)
        )
        result = {}
        for scale, conversation in (
            ("small", metadata["conversation_id"]),
            ("short", metadata["short_conversation_id"]),
        ):
            (homes.work / "case.json").write_text(
                json.dumps(metadata | {"conversation_id": conversation}) + "\n"
            )
            result[scale] = original[scale] | dict(
                source_artifact=artifact,
                database_sha256=digest,
                input_sha256=homes.capture(scale, artifact=artifact),
                seed_database_sha256=original[scale]["database_sha256"],
            )
            if snapshots:
                result[scale].update(snapshots.describe("small", artifact=artifact))
        (homes.root / "prepared-datasets.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def measure_logical_matrix(root, directory, sqlite_results, output):
    """Three fresh-process queued pairs per scenario in one running Oracle instance."""
    from branespace.app.runtime.storage.selection import admitted_provider

    from .budgets import require_oracle_first_budget
    from .runner import await_catalog_expiry

    homes, output = FixedHomes(root), Path(output)
    snapshots = LogicalOracleSnapshots(root, directory)
    expected = json.loads((homes.root / "prepared-datasets.json").read_text())["small"]
    if expected.get("database_snapshot_kind") != "logical_schema_datapump":
        raise RuntimeError("The new Oracle matrix never uses a physical restart-per-sample seed.")
    artifact = expected["source_artifact"]
    admitted_provider.cache_clear()
    if admitted_provider(engine="oracle").artifact_digest != artifact:
        raise RuntimeError("The logical fixture does not belong to this source artifact.")
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    measured, failures = {}, []
    with homes.exclusive(), credentials(root, directory):
        private = json.loads((homes.root / "credentials.json").read_text())
        private["admin"] = json.loads((Path(directory) / "credentials.json").read_text())[
            "password"
        ]

        def safe(value):
            for secret in private.values():
                value = value.replace(secret, "<generated-native-secret>")
            return value

        for scenario in SCENARIOS:
            key, samples = "small-" + scenario, []
            for index in range(3):
                restored = homes.restore("small", artifact=artifact)
                database = snapshots.restore("small", artifact=artifact)
                if (
                    database["database_sha256"] != expected["database_sha256"]
                    or database["instance_identity"] != expected["instance_identity"]
                ):
                    raise RuntimeError("The same-instance Oracle sample lost its fixed seed.")
                catalog = "restored" if scenario in ("fixed_tools", "routed_mcp") else "fresh"
                await_catalog_expiry(homes.work, catalog)
                command = [
                    sys.executable,
                    "-m",
                    "tools.development.prompt_stage_rehearsal",
                    "child",
                    str(homes.root),
                    "--scenario",
                    scenario,
                    "--entrypoint",
                    "queued",
                    "--catalog-state",
                    catalog,
                    "--role-set",
                    "full",
                    "--prompts",
                    "2",
                    "--timer-mode",
                    "full",
                ]
                # Build the child environment after the credential context has
                # supplied its two transient secret references, never before it.
                environment = dict(os.environ)
                try:
                    child = subprocess.run(
                        command,
                        cwd=Path(__file__).resolve().parents[4],
                        env=environment,
                        capture_output=True,
                        text=True,
                        timeout=300,
                    )
                except subprocess.TimeoutExpired as error:
                    captured = []
                    for text in (error.stdout, error.stderr):
                        if text:
                            captured.append(
                                text.decode(errors="replace") if isinstance(text, bytes) else text
                            )
                    (output / f"{key}-{index}.log").write_text(safe("\n".join(captured)))
                    failures.append(f"{key} sample {index}: exceeded 300-second bound; no retry")
                    break
                (output / f"{key}-{index}.log").write_text(safe(child.stderr))
                if child.returncode:
                    (output / f"{key}-{index}-failed.log").write_text(safe(child.stdout))
                    failures.append(f"{key} sample {index}: failed; no retry")
                    break
                value = json.loads(child.stdout)
                if (
                    value.get("state") != "completed"
                    or value.get("second_prompt", {}).get("state") != "completed"
                ):
                    failures.append(f"{key} sample {index}: both queued prompts must complete")
                    break
                value.update(
                    restored,
                    **{key: item for key, item in database.items() if key != "schema"},
                    database_restore=database,
                    source_artifact=artifact,
                    sample=index,
                    seed_database_sha256=expected["seed_database_sha256"],
                )
                samples.append(value)
                (output / f"{key}-{index}.json").write_text(json.dumps(value, indent=2) + "\n")
            (output / (key + ".json")).write_text(json.dumps(samples, indent=2) + "\n")
            if len(samples) != 3:
                continue
            reference = Path(sqlite_results) / (key + ".json")
            if not reference.is_file():
                failures.append(key + ": exact SQLite comparison samples missing")
                continue
            try:
                measured[key], misses = require_oracle_first_budget(
                    samples, json.loads(reference.read_text()), scenario
                )
                failures.extend(key + ": " + miss for miss in misses)
            except (AssertionError, KeyError, TypeError, ValueError) as error:
                failures.append(key + ": " + str(error))
    result = dict(
        schema="oracle-first-fixed-logical-matrix.v1",
        measurements=measured,
        failures=failures,
        source_artifact=artifact,
        instance_identity=expected["instance_identity"],
        database_snapshot_kind="logical_schema_datapump",
        database_restarted=False,
        scenarios=list(SCENARIOS),
        samples_per_scenario=3,
        scales=["small"],
        passed=not failures and len(measured) == len(SCENARIOS),
    )
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def measure_matrix(root, directory, sqlite_results, output):
    from .runner import await_catalog_expiry

    homes, output = FixedHomes(root), Path(output)
    output.mkdir(parents=True, exist_ok=False)
    prepared = homes.root / "prepared-datasets.json"
    expected = json.loads(
        (prepared if prepared.exists() else homes.root / "datasets.json").read_text()
    )
    failures, measured = [], {}
    with homes.exclusive(), credentials(root, directory):
        for scale in ("small", "short"):
            for scenario in SCENARIOS:
                key, samples = f"{scale}-{scenario}", []
                for index in range(3):
                    artifact = expected[scale].get("source_artifact")
                    restored = homes.restore(scale, artifact=artifact)
                    digest = snapshot(
                        directory,
                        "small" if scale == "short" else scale,
                        restore=True,
                        artifact=artifact,
                    )
                    if digest != expected[scale]["database_sha256"]:
                        raise RuntimeError("Oracle snapshot bytes changed.")
                    catalog_state = (
                        "restored" if scenario in ("fixed_tools", "routed_mcp") else "fresh"
                    )
                    await_catalog_expiry(homes.work, catalog_state)
                    command = [
                        sys.executable,
                        "-m",
                        "tools.development.prompt_stage_rehearsal",
                        "child",
                        str(homes.root),
                        "--scenario",
                        scenario,
                        "--entrypoint",
                        "queued",
                        "--catalog-state",
                        catalog_state,
                        "--role-set",
                        "full",
                        "--prompts",
                        "2",
                    ]
                    try:
                        child = subprocess.run(
                            command,
                            capture_output=True,
                            text=True,
                            timeout=180,
                        )
                    except subprocess.TimeoutExpired as error:
                        captured = []
                        for value in (error.stdout, error.stderr):
                            if value:
                                captured.append(
                                    value.decode(errors="replace")
                                    if isinstance(value, bytes)
                                    else value
                                )
                        (output / f"{key}-{index}.log").write_text("\n".join(captured))
                        failures.append(f"{key} sample {index}: exceeded 180-second bound")
                        continue
                    if child.returncode:
                        (output / f"{key}-{index}.log").write_text(child.stdout + child.stderr)
                        failures.append(
                            f"{key} sample {index}: failed; private diagnostic retained"
                        )
                        continue
                    samples.append(
                        json.loads(child.stdout)
                        | restored
                        | {"sample": index, "database_sha256": digest}
                        | ({} if artifact is None else {"source_artifact": artifact})
                    )
                (output / (key + ".json")).write_text(json.dumps(samples, indent=2) + "\n")
                if len(samples) == 3:
                    value = median(sample_counts(sample)["local_send_ms"] for sample in samples)
                    reference = Path(sqlite_results) / (key + ".json")
                    sqlite = json.loads(reference.read_text()) if reference.exists() else []
                    if len(sqlite) != 3:
                        measured[key] = dict(local_send_ms=value, maximum_ms=None)
                        failures.append(f"{key}: SQLite reference requires three completed samples")
                        continue
                    comparison = compare_pair(samples, sqlite)
                    measured[key] = comparison
                    if comparison["warm_ratio"] > 2:
                        failures.append(f"{key}: warm ratio {comparison['warm_ratio']:.3f} > 2")
    result = dict(measured=measured, failures=failures)
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def compare_pair(oracle, sqlite):
    """Cold budgets stay unchanged; the engine ratio uses the second prompt."""
    if any(len(values) != 3 for values in (oracle, sqlite)):
        raise ValueError("Engine comparison needs three completed pairs per engine.")
    if any(
        sample.get("state") != "completed"
        or sample.get("second_prompt", {}).get("state") != "completed"
        for values in (oracle, sqlite)
        for sample in values
    ):
        raise ValueError("Engine comparison cannot substitute a cold or missing warm sample.")
    result = {}
    for engine, values in (("oracle", oracle), ("sqlite", sqlite)):
        for prompt, key in (("cold", None), ("warm", "second_prompt")):
            counts = [sample_counts(sample if key is None else sample[key]) for sample in values]
            for metric in ("local_send_ms", "local_final_ms"):
                result[f"{engine}_{prompt}_{metric}"] = median(row[metric] for row in counts)
    for prompt in ("cold", "warm"):
        result[prompt + "_ratio"] = (
            result[f"oracle_{prompt}_local_send_ms"] / result[f"sqlite_{prompt}_local_send_ms"]
        )
    result["maximum_ms"] = result["sqlite_warm_local_send_ms"] * 2
    return result


def ledger(home, *, after=None, plans=None):
    """Content-free markers through the real selected native session."""
    from branespace.app.runtime.storage.selection import select_core_storage
    from branespace.data_layer.oracle.database.statements import rows

    with select_core_storage(home) as selected:
        provider = selected.conversation_storage()
        try:
            with provider.session(readonly=True) as session, session.read_snapshot():
                if after is None:
                    return session.events.head_sequence()
                milestones = [
                    dict(
                        event_type=row["event_type"],
                        created_at=row["created_at"],
                        job_terminal=bool(row["job_terminal"]),
                    )
                    for row in rows(
                        session._connection,
                        "SELECT event_type,created_at,CASE WHEN event_type='kernel.job.state_changed' "
                        "AND JSON_VALUE(payload_json,'$.to_state') IN ('completed','failed','cancelled') "
                        "THEN 1 ELSE 0 END AS job_terminal FROM events WHERE sequence>:after ORDER BY sequence",
                        {"after": after},
                    )
                ]
        finally:
            provider.close()
    # Native execution coverage is complete; plans use a separate fixture-only
    # operator connection after the timed workers have stopped.
    from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
    from branespace.data_layer.oracle.database.connection import open_connection
    from branespace.data_layer.oracle.database.destination import OracleCoreDestination

    root = Path(home).parent.parent
    # This is the ordinary setup input, not the canonical settled descriptor.
    # The adapter validates the same non-secret coordinates before connecting.
    target = OracleCoreDestination(**json.loads((root / "destination.json").read_bytes()))
    with open_connection(target.operator(default_secret_vault_registry())) as connection:
        query_plans = plans.explain_oracle(connection)
    return milestones, query_plans
