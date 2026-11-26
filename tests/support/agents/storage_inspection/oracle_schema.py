"""Schema, sequence and grant checks for an owned Oracle snapshot."""

import hashlib
import json
import re
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

from tests.support.agents.performance import oracle


class OracleSnapshotSchema:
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
