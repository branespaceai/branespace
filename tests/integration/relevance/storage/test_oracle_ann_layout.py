"""Native layout feasibility, not application integration or qualification.

Opt in with BRANESPACE_TEST_ORACLE_ANN_CONTAINER pointing to a local Oracle Free
test container. Only a random synthetic schema is created and removed. No Core
home, application credentials, server settings or existing schemas are changed.
"""

import json
import math
import os
import random
import re
import secrets
import subprocess
import time
import unittest
from array import array

try:
    import oracledb
except ModuleNotFoundError:
    oracledb = None

_CONTAINER = os.environ.get("BRANESPACE_TEST_ORACLE_ANN_CONTAINER")
_SPACES = ((1, 768), (2, 1536), (3, 1536))


@unittest.skipUnless(oracledb and _CONTAINER, "requires an explicit local Oracle ANN fixture")
class OracleNativeANNLayoutTests(unittest.TestCase):
    def setUp(self):
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", _CONTAINER) is None:
            raise ValueError("Invalid disposable Oracle fixture.")
        self.owner = "BRANE_ANN_" + secrets.token_hex(6).upper()
        self.password = "R" + secrets.token_hex(24) + "z9"
        published = subprocess.check_output(
            ["docker", "port", _CONTAINER, "1521/tcp"], text=True, timeout=10
        ).splitlines()
        ports = {int(line.rsplit(":", 1)[1]) for line in published}
        if len(ports) != 1:
            raise ValueError("Ambiguous disposable Oracle fixture port.")
        self.port = ports.pop()
        self._system_sql(
            f'CREATE USER {self.owner} IDENTIFIED BY "{self.password}" QUOTA 128M ON USERS;'
        )
        self.addCleanup(self._system_sql, f"DROP USER {self.owner} CASCADE;")
        self._system_sql(
            f"GRANT CREATE SESSION, CREATE TABLE TO {self.owner};\n"
            f"GRANT SELECT ON SYS.V_$SQL TO {self.owner};\n"
            f"GRANT SELECT ON SYS.V_$SQL_PLAN TO {self.owner};"
        )

    def _system_sql(self, statement):
        result = subprocess.run(
            ["docker", "exec", "-i", _CONTAINER, "sqlplus", "-s", "/", "as", "sysdba"],
            input=(
                "set echo off feedback off verify off\nwhenever sqlerror exit failure\n"
                "alter session set container=FREEPDB1;\n" + statement + "\nexit\n"
            ),
            text=True,
            capture_output=True,
            timeout=30,
        )
        if result.returncode:
            codes = sorted(set(re.findall(r"ORA-\d+", result.stdout + result.stderr)))
            raise RuntimeError("Disposable ANN fixture failed: " + ",".join(codes))

    def _connect(self):
        connection = oracledb.connect(
            user=self.owner,
            password=self.password,
            host="127.0.0.1",
            port=self.port,
            service_name="FREEPDB1",
            tcp_connect_timeout=5,
            retry_count=0,
        )
        connection.call_timeout = 20_000
        return connection

    def _create_space(self, connection, space_id, width):
        with connection.cursor() as cursor:
            table, index = f"vectors_s{space_id}", f"ann_s{space_id}"
            cursor.execute(
                "INSERT INTO spaces VALUES (:1,:2,:3)",
                (space_id, width, f"synthetic-model-{space_id}"),
            )
            cursor.execute(
                f"CREATE TABLE {table} ("
                f"space_id NUMBER NOT NULL CHECK(space_id={space_id}), "
                "document_id NUMBER NOT NULL, "
                f"embedding VECTOR({width}, FLOAT32) NOT NULL, "
                "PRIMARY KEY(document_id), "
                "FOREIGN KEY(space_id) REFERENCES spaces(space_id), "
                "FOREIGN KEY(document_id) REFERENCES documents(document_id) ON DELETE CASCADE)"
            )
            rng = random.Random(space_id)
            vectors = []
            for number in range(512):
                values = [rng.uniform(-0.01, 0.01) for _ in range(width)]
                values[number % 8] = 1
                if number == 0:
                    values = [1.0] + [0.0] * (width - 1)
                norm = math.sqrt(sum(value * value for value in values))
                vectors.append(
                    (space_id, number + 1, array("f", [value / norm for value in values]))
                )
            cursor.setinputsizes(None, None, oracledb.DB_TYPE_VECTOR)
            # Exercise the actual storage contract's batch bound. A separate
            # 512-vector experiment lost its connection at 1536 dimensions.
            for offset in range(0, len(vectors), 32):
                cursor.executemany(
                    f"INSERT INTO {table} VALUES (:1,:2,:3)", vectors[offset : offset + 32]
                )
            connection.commit()
            cursor.execute(
                f"CREATE VECTOR INDEX {index} ON {table}(embedding) "
                "ORGANIZATION NEIGHBOR PARTITIONS DISTANCE COSINE WITH TARGET ACCURACY 95 "
                "PARAMETERS(type IVF, neighbor partitions 8)"
            )

    def _nearest(self, cursor, space_id, width, *, approximate):
        row_limit = (
            "FETCH APPROXIMATE FIRST 10 ROWS ONLY WITH TARGET ACCURACY 95"
            if approximate
            else "FETCH EXACT FIRST 10 ROWS ONLY"
        )
        statement = (
            f"SELECT /* {self.owner}_SPACE_{space_id} */ document_id FROM vectors_s{space_id} "
            "ORDER BY VECTOR_DISTANCE(embedding,:query_vector,COSINE) " + row_limit
        )
        cursor.execute(statement, query_vector=array("f", [1.0] + [0.0] * (width - 1)))
        return statement, tuple(row[0] for row in cursor.fetchall())

    def _executed_index_plan(self, cursor, statement, space_id):
        # Only this fixture's exact executed synthetic statement is inspected.
        cursor.execute(
            "SELECT sql_id FROM v$sql WHERE parsing_schema_name=:owner AND sql_text=:query_text "
            "ORDER BY last_active_time DESC FETCH FIRST 1 ROW ONLY",
            owner=self.owner,
            query_text=statement,
        )
        sql_id = cursor.fetchone()[0]
        cursor.execute(
            "SELECT operation,options,object_name FROM v$sql_plan WHERE sql_id=:id ORDER BY id",
            id=sql_id,
        )
        plan = tuple(cursor.fetchall())
        prefix = f"VECTOR$ANN_S{space_id}$"
        self.assertTrue(any(row[2] and row[2].startswith(prefix) for row in plan))
        return plan

    def test_independent_native_spaces_and_source_deletion(self):
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute("CREATE TABLE documents (document_id NUMBER PRIMARY KEY)")
            cursor.execute(
                "CREATE TABLE spaces (space_id NUMBER PRIMARY KEY, dimensions NUMBER NOT NULL, "
                "model_id VARCHAR2(40) NOT NULL UNIQUE)"
            )
            cursor.executemany("INSERT INTO documents VALUES (:1)", [(i,) for i in range(1, 514)])
            for space_id, width in _SPACES:
                self._create_space(connection, space_id, width)
                before = time.monotonic()
                statement, approximate = self._nearest(cursor, space_id, width, approximate=True)
                elapsed = time.monotonic() - before
                _, exact = self._nearest(cursor, space_id, width, approximate=False)
                self.assertEqual(approximate[0], 1)
                self.assertEqual(len(approximate), 10)
                recall = len(set(approximate) & set(exact)) / 10
                self.assertGreaterEqual(recall, 0.8)
                plan = self._executed_index_plan(cursor, statement, space_id)
                print(
                    json.dumps(
                        {
                            "engine": connection.version,
                            "space": space_id,
                            "dimensions": width,
                            "rows": 512,
                            "batch_bound": 32,
                            "recall_at_10": recall,
                            "query_seconds": round(elapsed, 4),
                            "executed_plan": plan,
                        }
                    ),
                    flush=True,
                )

            # Challenge distinct native constraints, with other coordinates valid.
            for space_id, document_id, width in ((2, 513, 768), (1, 9999, 768), (1, 513, 767)):
                with self.assertRaises(oracledb.DatabaseError):
                    cursor.execute(
                        "INSERT INTO vectors_s1 VALUES (:1,:2,:3)",
                        (space_id, document_id, array("f", [1.0] + [0.0] * (width - 1))),
                    )
            cursor.execute("SAVEPOINT before_delete")
            cursor.execute("DELETE FROM documents WHERE document_id=1")
            for space_id, width in _SPACES:
                cursor.execute(f"SELECT count(*) FROM vectors_s{space_id} WHERE document_id=1")
                self.assertEqual(cursor.fetchone()[0], 0)
                _, after = self._nearest(cursor, space_id, width, approximate=True)
                self.assertNotIn(1, after)
            cursor.execute("ROLLBACK TO before_delete")
            for space_id, width in _SPACES:
                _, restored = self._nearest(cursor, space_id, width, approximate=True)
                self.assertEqual(restored[0], 1)
            connection.commit()

        # Native data and indexes survive the connection used for provisioning.
        with self._connect() as reopened, reopened.cursor() as cursor:
            for space_id, width in _SPACES:
                _, result = self._nearest(cursor, space_id, width, approximate=True)
                self.assertEqual(result[0], 1)
                cursor.execute(
                    f"SELECT DISTINCT VECTOR_DIMENSION_COUNT(embedding) FROM vectors_s{space_id}"
                )
                self.assertEqual(cursor.fetchall(), [(width,)])


if __name__ == "__main__":
    unittest.main()
