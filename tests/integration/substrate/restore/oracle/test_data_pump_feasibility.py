"""Native Oracle feasibility only; not Core recovery or release qualification.

Run only against an explicitly supplied disposable Oracle fixture. A DBA-created
DIRECTORY and generated fixture administrator credentials are required. All users,
tables, grants and dump files below are newly owned by this test.
"""

import hashlib
import json
import os
import secrets
import tempfile
import time
import unittest
from array import array
from decimal import Decimal
from pathlib import Path

try:
    import oracledb
except ModuleNotFoundError:
    oracledb = None

_AVAILABLE = bool(
    oracledb
    and os.environ.get("BRANESPACE_TEST_ORACLE_FIXTURE")
    and os.environ.get("BRANESPACE_TEST_ORACLE_PUMP_DIRECTORY")
    and os.environ.get("BRANESPACE_TEST_ORACLE_ADMIN_PASSWORD")
)


def _status(connection, handle):
    with connection.cursor() as cursor:
        state, errors, restarts = cursor.var(str, 128), cursor.var(int), cursor.var(int)
        codes = cursor.var(str, 4096)
        cursor.execute(
            """DECLARE s ku$_Status; BEGIN
                DBMS_DATAPUMP.GET_STATUS(:h, 1+4+8, 0, :state, s);
                :errors := s.job_status.error_count;
                :restarts := s.job_status.restart_count;
                :codes := NULL;
                IF s.wip IS NOT NULL THEN
                    FOR i IN 1..s.wip.COUNT LOOP
                        :codes := :codes || REGEXP_SUBSTR(s.wip(i).LogText,'ORA-[0-9]+') || ',';
                    END LOOP;
                END IF;
                IF s.error IS NOT NULL THEN
                    FOR i IN 1..s.error.COUNT LOOP
                        :codes := :codes || REGEXP_SUBSTR(s.error(i).LogText,'ORA-[0-9]+') || ',';
                    END LOOP;
                END IF;
            END;""",
            h=handle,
            state=state,
            errors=errors,
            restarts=restarts,
            codes=codes,
        )
        return (
            state.getvalue(),
            errors.getvalue(),
            restarts.getvalue(),
            tuple(value for value in (codes.getvalue() or "").split(",") if value),
        )


def _wait(connection, handle):
    deadline = time.monotonic() + 180
    codes = set()
    while time.monotonic() < deadline:
        observed = _status(connection, handle)
        codes.update(observed[3])
        if observed[0] in {"COMPLETED", "STOPPED", "NOT RUNNING"}:
            return (*observed[:3], tuple(sorted(codes)))
        time.sleep(0.25)
    raise TimeoutError("Disposable Data Pump job did not reach a terminal state.")


def _pump(connection, operation, directory, filename, job, owner, *, verify=False):
    with connection.cursor() as cursor:
        handle = cursor.callfunc("DBMS_DATAPUMP.OPEN", int, [operation, "TABLE", None, job])
        cursor.callproc("DBMS_DATAPUMP.ADD_FILE", [handle, filename, directory, None, 1])
        cursor.callproc(
            "DBMS_DATAPUMP.METADATA_FILTER", [handle, "SCHEMA_EXPR", "= '" + owner + "'"]
        )
        cursor.callproc(
            "DBMS_DATAPUMP.METADATA_FILTER",
            [handle, "NAME_EXPR", "IN ('NATIVE_ROWS','NATIVE_CHILDREN')", "TABLE"],
        )
        cursor.callproc("DBMS_DATAPUMP.SET_PARAMETER", [handle, "KEEP_MASTER", 1])
        if operation == "EXPORT":
            cursor.callproc("DBMS_DATAPUMP.SET_PARAMETER", [handle, "CHECKSUM", 1])
            cursor.callproc("DBMS_DATAPUMP.SET_PARAMETER", [handle, "CHECKSUM_ALGORITHM", "SHA256"])
            scn = cursor.callfunc("DBMS_FLASHBACK.GET_SYSTEM_CHANGE_NUMBER", int, [])
            cursor.callproc("DBMS_DATAPUMP.SET_PARAMETER", [handle, "FLASHBACK_SCN", scn])
        else:
            cursor.callproc(
                "DBMS_DATAPUMP.SET_PARAMETER", [handle, "TABLE_EXISTS_ACTION", "REPLACE"]
            )
            # Oracle documents these parameters as mutually exclusive.
            cursor.callproc(
                "DBMS_DATAPUMP.SET_PARAMETER",
                [handle, "VERIFY_ONLY" if verify else "VERIFY_CHECKSUM", 1],
            )
        cursor.callproc("DBMS_DATAPUMP.START_JOB", [handle])
        return handle


def _fingerprint(connection):
    digest = hashlib.sha256()
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT id,body,payload,TO_CHAR(amount,'TM9'),vector_data FROM native_rows ORDER BY id"
        )
        for row in cursor:
            for value in row:
                if isinstance(value, oracledb.LOB):
                    position, local = 1, hashlib.sha256()
                    while piece := value.read(position, 1024 * 1024):
                        local.update(piece.encode("utf-8") if isinstance(piece, str) else piece)
                        # Oracle CLOB offsets count UTF-16 code units, unlike
                        # Python's character count for supplementary characters.
                        position += (
                            len(piece.encode("utf-16-le")) // 2
                            if isinstance(piece, str)
                            else len(piece)
                        )
                    encoded = b"lob" + local.digest()
                elif isinstance(value, array):
                    encoded = b"vector" + value.tobytes()
                else:
                    encoded = repr(value).encode("utf-8")
                digest.update(len(encoded).to_bytes(8, "big"))
                digest.update(encoded)
        children = cursor.execute(
            "SELECT id,parent_id,label FROM native_children ORDER BY id"
        ).fetchall()
        digest.update(repr(children).encode("utf-8"))
    return digest.hexdigest()


def _upload(connection, directory, filename, source):
    # The native FILE_TYPE is held by this connection. No database table or
    # process-global package state stores the archive being transferred.
    with connection.cursor() as cursor:
        kind = connection.gettype("SYS.UTL_FILE.FILE_TYPE")
        handle = cursor.callfunc("UTL_FILE.FOPEN", kind, [directory, filename, "wb", 32767])
        try:
            while chunk := source.read(32767):
                cursor.callproc("UTL_FILE.PUT_RAW", [handle, chunk, False])
        finally:
            cursor.callproc("UTL_FILE.FCLOSE", [handle])


@unittest.skipUnless(_AVAILABLE, "requires a disposable Oracle Data Pump fixture and directory")
class OracleDataPumpFeasibilityTests(unittest.TestCase):
    def setUp(self):
        ready = json.loads(
            (Path(os.environ["BRANESPACE_TEST_ORACLE_FIXTURE"]) / "ready.json").read_text()
        )
        self.native = dict(
            host="127.0.0.1",
            port=ready["port"],
            service_name=ready["service_name"],
            tcp_connect_timeout=5,
            retry_count=0,
        )
        self.directory = os.environ["BRANESPACE_TEST_ORACLE_PUMP_DIRECTORY"]
        self.assertRegex(self.directory, r"\A[A-Z][A-Z0-9_]{0,29}\Z")
        suffix = secrets.token_hex(6).upper()
        self.owner, self.runtime = "BRANE_DP_" + suffix, "BRANE_DR_" + suffix
        self.password, self.runtime_password = (
            "R" + secrets.token_hex(22) + "x9" for _ in range(2)
        )
        self.files = []
        self.created_users = []
        self.addCleanup(self._cleanup)
        with self._admin() as connection, connection.cursor() as cursor:
            for user, password in (
                (self.owner, self.password),
                (self.runtime, self.runtime_password),
            ):
                cursor.execute(
                    f'CREATE USER {user} IDENTIFIED BY "{password}" '
                    "DEFAULT TABLESPACE USERS QUOTA 100M ON USERS"
                )
                self.created_users.append(user)
                cursor.execute("GRANT CREATE SESSION TO " + user)
            cursor.execute(
                "GRANT CREATE TABLE,CREATE VIEW,CREATE TRIGGER,CREATE SEQUENCE TO " + self.owner
            )
            cursor.execute("GRANT EXECUTE ON SYS.DBMS_FLASHBACK TO " + self.owner)
            cursor.execute("GRANT READ,WRITE ON DIRECTORY " + self.directory + " TO " + self.owner)
            cursor.execute(
                f"CREATE TABLE {self.runtime}.untouched (id NUMBER PRIMARY KEY,value VARCHAR2(80))"
            )
            cursor.execute(f"INSERT INTO {self.runtime}.untouched VALUES (1,'other namespace')")
            connection.commit()

    def _admin(self):
        return oracledb.connect(
            user="sys",
            password=os.environ["BRANESPACE_TEST_ORACLE_ADMIN_PASSWORD"],
            mode=oracledb.AUTH_MODE_SYSDBA,
            **self.native,
        )

    def _connect(self, *, runtime=False):
        connection = oracledb.connect(
            user=self.runtime if runtime else self.owner,
            password=self.runtime_password if runtime else self.password,
            **self.native,
        )
        connection.call_timeout = 20000
        return connection

    def _file(self, purpose):
        name = self.owner.lower() + "_" + purpose + ".dmp"
        self.files.append(name)
        return name

    def _cleanup(self):
        if self.owner in self.created_users:
            with self._connect() as connection, connection.cursor() as cursor:
                # Only these exact newly created jobs belong to this test. A
                # failed native test is never retried as a recovery operation.
                for job in ("BRANE_EXPORT", "BRANE_VERIFY", "BRANE_CORRUPT", "BRANE_IMPORT"):
                    if cursor.execute(
                        "SELECT 1 FROM user_datapump_jobs WHERE job_name=:1", [job]
                    ).fetchone():
                        handle = cursor.callfunc("DBMS_DATAPUMP.ATTACH", int, [job])
                        state = _status(connection, handle)[0]
                        if state not in {"COMPLETED", "STOPPED", "NOT RUNNING"}:
                            cursor.callproc("DBMS_DATAPUMP.STOP_JOB", [handle, 1, 0, 0])
                        else:
                            cursor.callproc("DBMS_DATAPUMP.DETACH", [handle])
                    if cursor.execute(
                        "SELECT 1 FROM user_tables WHERE table_name=:1", [job]
                    ).fetchone():
                        cursor.execute("DROP TABLE " + job + " PURGE")
                for name in self.files:
                    exists = (
                        cursor.execute("SELECT BFILENAME(:1,:2) FROM dual", [self.directory, name])
                        .fetchone()[0]
                        .fileexists()
                    )
                    if exists:
                        cursor.callproc("UTL_FILE.FREMOVE", [self.directory, name])
        with self._admin() as connection, connection.cursor() as cursor:
            for user in reversed(self.created_users):
                cursor.execute("DROP USER " + user + " CASCADE")

    def _finish(self, connection, handle, job):
        with connection.cursor() as cursor:
            cursor.callproc("DBMS_DATAPUMP.DETACH", [handle])
            # VERIFY_ONLY may remove its master table despite KEEP_MASTER=1.
            if cursor.execute("SELECT 1 FROM user_tables WHERE table_name=:1", [job]).fetchone():
                cursor.execute("DROP TABLE " + job + " PURGE")

    def test_native_roundtrip_checksums_scope_and_reconnect_without_replay(self):
        original, copied, corrupt = self._file("export"), self._file("copy"), self._file("corrupt")
        with self._connect() as connection, connection.cursor() as cursor:
            privileges = {row[0] for row in cursor.execute("SELECT privilege FROM session_privs")}
            self.assertFalse(any("ANY" in value or "DATABASE" in value for value in privileges))
            self.assertEqual(cursor.execute("SELECT role FROM session_roles").fetchall(), [])
            cursor.execute(
                "CREATE TABLE native_rows (id NUMBER GENERATED BY DEFAULT AS IDENTITY (NOCACHE) PRIMARY KEY,"
                "body CLOB,payload BLOB,amount NUMBER(28,12),vector_data VECTOR(3,FLOAT32))"
            )
            cursor.execute(
                "CREATE TABLE native_children (id NUMBER PRIMARY KEY,"
                "parent_id NUMBER REFERENCES native_rows(id),label VARCHAR2(80))"
            )
            cursor.execute(
                "INSERT INTO native_rows(body,amount) VALUES (:1,:2)",
                ["Unicode 🧠\n", Decimal("123456789.000000000007")],
            )
            for vector in (
                array("f", [0.25, 0.5, 0.75]),
                array("f", [-0.0, 1.401298464324817e-45, 0.5]),
            ):
                cursor.execute("INSERT INTO native_rows(vector_data) VALUES (:1)", [vector])
            payload = connection.createlob(oracledb.DB_TYPE_BLOB)
            for offset in range(0, 2 * 1024 * 1024, 32768):
                payload.write(b"s" * 32768, offset + 1)
            cursor.execute("INSERT INTO native_rows(payload) VALUES (:1)", [payload])
            cursor.execute("INSERT INTO native_children VALUES (1,1,'retained')")
            connection.commit()
            cursor.execute(
                "CREATE VECTOR INDEX native_ann ON native_rows(vector_data) ORGANIZATION NEIGHBOR PARTITIONS "
                "DISTANCE COSINE WITH TARGET ACCURACY 90 PARAMETERS(TYPE IVF,NEIGHBOR PARTITIONS 1) PARALLEL 1 ONLINE"
            )
            before = _fingerprint(connection)
            sequences = cursor.execute(
                "SELECT last_number FROM user_sequences ORDER BY sequence_name"
            ).fetchall()
            handle = _pump(
                connection, "EXPORT", self.directory, original, "BRANE_EXPORT", self.owner
            )
            self.assertEqual(_wait(connection, handle), ("COMPLETED", 0, 0, ()))
            cursor.callproc("DBMS_DATAPUMP.DETACH", [handle])
            self.assertEqual(
                cursor.execute(
                    "SELECT state FROM user_datapump_jobs WHERE job_name='BRANE_EXPORT'"
                ).fetchone(),
                ("NOT RUNNING",),
            )
            handle = cursor.callfunc("DBMS_DATAPUMP.ATTACH", int, ["BRANE_EXPORT"])
            self.assertEqual(_status(connection, handle), ("COMPLETED", 0, 0, ()))
            self._finish(connection, handle, "BRANE_EXPORT")
            dump = cursor.execute(
                "SELECT BFILENAME(:1,:2) FROM dual", [self.directory, original]
            ).fetchone()[0]
            with tempfile.TemporaryFile() as local:
                position = 1
                while piece := dump.read(position, 1024 * 1024):
                    local.write(piece)
                    position += len(piece)
                self.assertGreater(position - 1, 2 * 1024 * 1024)
                cursor.callproc("UTL_FILE.FREMOVE", [self.directory, original])
                local.seek(0)
                _upload(connection, self.directory, copied, local)
                handle = _pump(
                    connection,
                    "IMPORT",
                    self.directory,
                    copied,
                    "BRANE_VERIFY",
                    self.owner,
                    verify=True,
                )
                self.assertEqual(_wait(connection, handle), ("COMPLETED", 0, 0, ()))
                self._finish(connection, handle, "BRANE_VERIFY")
                self.assertEqual(_fingerprint(connection), before)
                local.seek(0)
                offset = 0
                while piece := local.read(65536):
                    if (index := piece.find(b"s" * 512)) >= 0:
                        local.seek(offset + index)
                        local.write(b"t")
                        break
                    offset += len(piece)
                else:
                    self.fail("Synthetic binary content was absent from native uncompressed dump.")
                local.seek(0)
                _upload(connection, self.directory, corrupt, local)
                handle = _pump(
                    connection,
                    "IMPORT",
                    self.directory,
                    corrupt,
                    "BRANE_CORRUPT",
                    self.owner,
                    verify=True,
                )
                observed = _wait(connection, handle)
                self.assertTrue(observed[1] or observed[3], observed)
                self._finish(connection, handle, "BRANE_CORRUPT")
                self.assertEqual(_fingerprint(connection), before)
            cursor.execute("DROP TABLE native_children PURGE")
            cursor.execute("DROP TABLE native_rows PURGE")
            handle = _pump(connection, "IMPORT", self.directory, copied, "BRANE_IMPORT", self.owner)
            cursor.callproc("DBMS_DATAPUMP.DETACH", [handle])
        # Observe the same server job through a new connection; START_JOB is not
        # called again. A disconnected client is not proof that import stopped.
        with self._connect() as connection, connection.cursor() as cursor:
            handle = cursor.callfunc("DBMS_DATAPUMP.ATTACH", int, ["BRANE_IMPORT"])
            self.assertEqual(_wait(connection, handle), ("COMPLETED", 0, 0, ()))
            self._finish(connection, handle, "BRANE_IMPORT")
            self.assertEqual(_fingerprint(connection), before)
            self.assertEqual(
                cursor.execute(
                    "SELECT last_number FROM user_sequences ORDER BY sequence_name"
                ).fetchall(),
                sequences,
            )
            self.assertEqual(
                cursor.execute(
                    "SELECT index_type,status FROM user_indexes WHERE index_name='NATIVE_ANN'"
                ).fetchone(),
                ("VECTOR", "VALID"),
            )
        with self._connect(runtime=True) as connection, connection.cursor() as cursor:
            self.assertEqual(
                cursor.execute(
                    "SELECT privilege FROM user_tab_privs WHERE table_name=:1", [self.directory]
                ).fetchall(),
                [],
            )
            self.assertEqual(
                cursor.execute("SELECT id,value FROM untouched").fetchall(),
                [(1, "other namespace")],
            )

    def test_scoped_schema_roundtrip_preserves_views_and_native_dependents(self):
        workspace = "BRANE_WS_" + self.owner.removeprefix("BRANE_DP_")
        with self._admin() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"CREATE USER {workspace} NO AUTHENTICATION "
                "DEFAULT TABLESPACE USERS QUOTA 100M ON USERS"
            )
            self.created_users.append(workspace)
            cursor.execute(
                "GRANT CREATE SESSION,CREATE TABLE,CREATE VIEW,CREATE TRIGGER,CREATE SEQUENCE TO "
                + workspace
            )
            cursor.execute("GRANT EXECUTE ON SYS.DBMS_LOCK TO " + workspace)
            cursor.execute("GRANT EXECUTE ON SYS.DBMS_FLASHBACK TO " + workspace)
            cursor.execute("GRANT READ,WRITE ON DIRECTORY " + self.directory + " TO " + workspace)
            cursor.execute(
                f"ALTER USER {workspace} GRANT CONNECT THROUGH {self.owner} WITH NO ROLES"
            )

        def pump(connection, operation, filename, job, source, target=None):
            with connection.cursor() as cursor:
                handle = cursor.callfunc(
                    "DBMS_DATAPUMP.OPEN", int, [operation, "SCHEMA", None, job]
                )
                cursor.callproc(
                    "DBMS_DATAPUMP.ADD_FILE", [handle, filename, self.directory, None, 1]
                )
                cursor.callproc(
                    "DBMS_DATAPUMP.METADATA_FILTER", [handle, "SCHEMA_EXPR", "= '" + source + "'"]
                )
                cursor.callproc(
                    "DBMS_DATAPUMP.METADATA_FILTER",
                    [handle, "NAME_EXPR", "IN ('NATIVE_ROWS','NATIVE_CHILDREN')", "TABLE"],
                )
                cursor.callproc(
                    "DBMS_DATAPUMP.METADATA_FILTER",
                    [handle, "NAME_EXPR", "IN ('NATIVE_VIEW')", "VIEW"],
                )
                cursor.callproc(
                    "DBMS_DATAPUMP.METADATA_FILTER",
                    [handle, "INCLUDE_PATH_EXPR", "IN ('TABLE','VIEW')"],
                )

                cursor.callproc("DBMS_DATAPUMP.SET_PARAMETER", [handle, "KEEP_MASTER", 1])
                if operation == "EXPORT":
                    cursor.callproc("DBMS_DATAPUMP.SET_PARAMETER", [handle, "CHECKSUM", 1])
                    cursor.callproc(
                        "DBMS_DATAPUMP.SET_PARAMETER", [handle, "CHECKSUM_ALGORITHM", "SHA256"]
                    )
                else:
                    cursor.callproc("DBMS_DATAPUMP.SET_PARAMETER", [handle, "VERIFY_CHECKSUM", 1])
                    cursor.callproc(
                        "DBMS_DATAPUMP.SET_PARAMETER", [handle, "TABLE_EXISTS_ACTION", "REPLACE"]
                    )
                    cursor.callproc(
                        "DBMS_DATAPUMP.METADATA_REMAP", [handle, "REMAP_SCHEMA", source, target]
                    )
                    cursor.callproc(
                        "DBMS_DATAPUMP.METADATA_FILTER",
                        [handle, "EXCLUDE_PATH_EXPR", "IN ('GRANT')"],
                    )
                cursor.callproc("DBMS_DATAPUMP.START_JOB", [handle])
            status = _wait(connection, handle)
            print(
                json.dumps(
                    {"operation": operation, "proxy": target == workspace, "status": status}
                ),
                flush=True,
            )
            self.assertEqual(status, ("COMPLETED", 0, 0, ()))
            self._finish(connection, handle, job)

        original, prepared = self._file("proxy_source"), self._file("proxy_prepared")
        with self._connect() as source, source.cursor() as cursor:
            cursor.execute(
                "CREATE TABLE native_rows (id NUMBER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY, "
                "body CLOB, vector_data VECTOR(3,FLOAT32))"
            )
            cursor.execute(
                "CREATE TABLE native_children (id NUMBER PRIMARY KEY,parent_id NUMBER REFERENCES native_rows(id))"
            )
            cursor.execute(
                "INSERT INTO native_rows(body,vector_data) VALUES (:1,:2)",
                ["immutable source", array("f", [0.25, 0.5, 0.75])],
            )
            cursor.execute("INSERT INTO native_children VALUES (1,1)")
            source.commit()
            cursor.execute("GRANT SELECT ON native_rows TO " + self.runtime)
            cursor.execute(
                "CREATE VECTOR INDEX native_ann ON native_rows(vector_data) ORGANIZATION NEIGHBOR PARTITIONS "
                "DISTANCE COSINE WITH TARGET ACCURACY 90 "
                "PARAMETERS(TYPE IVF,NEIGHBOR PARTITIONS 1) PARALLEL 1 ONLINE"
            )
            cursor.execute(
                "CREATE VIEW native_view AS SELECT id,body FROM native_rows WITH READ ONLY"
            )
            cursor.execute("GRANT SELECT ON native_view TO " + self.runtime)
            cursor.execute("CREATE TABLE native_excluded (id NUMBER)")
            cursor.execute("CREATE VIEW native_excluded_view AS SELECT id FROM native_excluded")
            cursor.execute("CREATE SEQUENCE native_excluded_sequence")
            pump(source, "EXPORT", original, "BRANE_EXPORT", self.owner)

        with oracledb.connect(
            user=self.owner + "[" + workspace + "]", password=self.password, **self.native
        ) as scratch:
            scratch.call_timeout = 20000
            with scratch.cursor() as cursor:
                identity = cursor.execute(
                    "SELECT USER,SYS_CONTEXT('USERENV','SESSION_USER'),SYS_CONTEXT('USERENV','PROXY_USER'),"
                    "SYS_CONTEXT('USERENV','CURRENT_SCHEMA') FROM dual"
                ).fetchone()
                self.assertEqual(identity, (workspace, workspace, self.owner, workspace))
                self.assertEqual(cursor.execute("SELECT role FROM session_roles").fetchall(), [])
                self.assertFalse(
                    any(
                        "ANY" in p[0] or "DATABASE" in p[0]
                        for p in cursor.execute("SELECT privilege FROM session_privs")
                    )
                )
            pump(scratch, "IMPORT", original, "BRANE_IMPORT", self.owner, workspace)
            with scratch.cursor() as cursor:
                self.assertEqual(
                    cursor.execute("SELECT COUNT(*) FROM native_view").fetchone(), (1,)
                )
                self.assertEqual(
                    cursor.execute(
                        "SELECT referenced_owner FROM user_dependencies "
                        "WHERE name='NATIVE_VIEW' AND referenced_name='NATIVE_ROWS'"
                    ).fetchone(),
                    (workspace,),
                )
                self.assertEqual(
                    cursor.execute(
                        "SELECT read_only FROM user_views WHERE view_name='NATIVE_VIEW'"
                    ).fetchone(),
                    ("Y",),
                )
                self.assertEqual(
                    cursor.execute(
                        "SELECT object_name FROM user_objects WHERE object_name LIKE 'NATIVE_EXCLUDED%'"
                    ).fetchall(),
                    [],
                )
                self.assertEqual(
                    cursor.execute("SELECT COUNT(*) FROM native_children").fetchone(), (1,)
                )
                grants = cursor.execute(
                    "SELECT table_name,grantee,privilege,grantor FROM user_tab_privs_made"
                ).fetchall()
                print(
                    json.dumps(
                        {"workspace_native_grants": grants, "driver_username": scratch.username}
                    ),
                    flush=True,
                )
                self.assertFalse(
                    any(g[0] in ("NATIVE_ROWS", "NATIVE_CHILDREN", "NATIVE_VIEW") for g in grants)
                )
                self.assertEqual(
                    cursor.execute(
                        "SELECT index_type,status FROM user_indexes WHERE index_name='NATIVE_ANN'"
                    ).fetchone(),
                    ("VECTOR", "VALID"),
                )
                cursor.execute("ALTER TABLE native_rows ADD future_value NUMBER DEFAULT 7 NOT NULL")
            with (
                self._connect(runtime=True) as ordinary,
                ordinary.cursor() as cursor,
                self.assertRaises(oracledb.DatabaseError),
            ):
                cursor.execute(f"SELECT COUNT(*) FROM {workspace}.native_rows")
            pump(scratch, "EXPORT", prepared, "BRANE_EXPORT", workspace)

        with self._connect() as source, source.cursor() as cursor:
            self.assertEqual(
                cursor.execute(
                    "SELECT COUNT(*) FROM user_tab_columns "
                    "WHERE table_name='NATIVE_ROWS' AND column_name='FUTURE_VALUE'"
                ).fetchone(),
                (0,),
            )
            cursor.execute("DROP VIEW native_view")
            cursor.execute("DROP TABLE native_children PURGE")
            cursor.execute("DROP TABLE native_rows PURGE")
            pump(source, "IMPORT", prepared, "BRANE_IMPORT", workspace, self.owner)
            self.assertEqual(
                cursor.execute("SELECT future_value FROM native_rows").fetchall(), [(7,)]
            )
            self.assertEqual(cursor.execute("SELECT COUNT(*) FROM native_view").fetchone(), (1,))
            self.assertEqual(
                cursor.execute(
                    "SELECT COUNT(*) FROM user_objects WHERE object_name LIKE 'NATIVE_EXCLUDED%'"
                ).fetchone(),
                (3,),
            )

            self.assertEqual(
                cursor.execute("SELECT COUNT(*) FROM native_children").fetchone(), (1,)
            )
            self.assertEqual(
                cursor.execute(
                    "SELECT r_owner FROM user_constraints WHERE table_name='NATIVE_CHILDREN' AND constraint_type='R'"
                ).fetchone(),
                (self.owner,),
            )
        print(
            json.dumps(
                {
                    "qualified": False,
                    "schema_view_native_roundtrip": True,
                    "ordinary_runtime_excluded": True,
                    "global_privileges_added": False,
                }
            ),
            flush=True,
        )
