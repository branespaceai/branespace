"""Explain the exact synthetic fixture reads after the timed run has finished.

Only the disposable runner installs this observer. SQL and bindings stay in
memory until EXPLAIN, then are discarded. Reports contain hashes and plans.
"""

import re
from copy import deepcopy
from hashlib import sha256


class ReadPlans:
    def __init__(self):
        self._reads = {}

    def observe(self, arguments, *, many=False):
        sql = arguments[0]
        if many or not sql.lstrip().upper().startswith(("SELECT", "WITH")):
            return
        digest = sha256(sql.encode()).hexdigest()
        if digest not in self._reads:
            if len(self._reads) >= 2000:
                raise RuntimeError("Synthetic statement inventory exceeded its bound.")
            try:
                bindings = deepcopy(arguments[1] if len(arguments) > 1 else ())
            except TypeError, ValueError:
                # Oracle EXPLAIN does not execute the request. Opaque driver
                # values must not be retained or cause a diagnostic LOB read.
                value = arguments[1]
                bindings = (
                    {key: None for key in value}
                    if isinstance(value, dict)
                    else tuple(None for _ in value)
                )
            self._reads[digest] = sql, bindings

    def explain(self, connection):
        rows = []
        physical = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        bounded = {
            "core_bootstrap_receipt",
            "core_storage_changes",
            "core_storage_commit_state",
            "local_identity_bindings",
            "local_identity_fact_state",
            "worker_wake_state",
            "kernel_migrations",
            "core_schema_migrations",
            "plugin_domain_record_corpus_revision",
        }
        try:
            for digest, (sql, bindings) in sorted(self._reads.items()):
                try:
                    plan = [
                        row[3] for row in connection.execute("EXPLAIN QUERY PLAN " + sql, bindings)
                    ]
                except Exception as error:
                    rows.append(dict(statement_sha256=digest, error=type(error).__name__))
                else:
                    aliases = {name: name for name in physical}
                    for match in re.finditer(
                        r"\b(?:FROM|JOIN)\s+([a-z_][a-z_0-9]*)\s+(?:AS\s+)?([a-z_][a-z_0-9]*)",
                        sql,
                        re.I,
                    ):
                        name, alias = match.groups()
                        if name in physical and alias.upper() not in {
                            "WHERE",
                            "ON",
                            "JOIN",
                            "LEFT",
                            "RIGHT",
                            "CROSS",
                            "INNER",
                            "ORDER",
                            "GROUP",
                            "LIMIT",
                            "UNION",
                            "INDEXED",
                        }:
                            aliases[alias] = name
                    scans = [
                        detail
                        for detail in plan
                        if (match := re.match(r"SCAN (\w+)(?:\s|$)", detail))
                        and aliases.get(match[1]) in physical - bounded
                    ]
                    rows.append(dict(statement_sha256=digest, plan=plan, growing_table_scans=scans))
        finally:
            self._reads.clear()
        return rows

    def explain_oracle(self, connection):
        from uuid import uuid4

        result = []
        with connection.cursor() as cursor:
            cursor.execute("SELECT table_name FROM user_tables")
            growing = {row[0] for row in cursor} - {
                "CORE_BOOTSTRAP_RECEIPT", "ORACLE_STORAGE_CHANGES", "CORE_STORAGE_COMMIT_STATE",
                "LOCAL_IDENTITY_BINDINGS", "LOCAL_IDENTITY_FACT_STATE", "WORKER_WAKE_STATE",
                "KERNEL_MIGRATIONS", "CORE_SCHEMA_MIGRATIONS", "PLUGIN_DOMAIN_RECORD_CORPUS_REVISION",
                "PLAN_TABLE",
            }
        try:
            with connection.cursor() as cursor:
                cursor.execute("CREATE TABLE plan_table AS SELECT * FROM sys.plan_table$ WHERE 1=0")
        except Exception:
            # A previous sample can have created this operator-only plan table.
            with connection.cursor() as cursor:
                cursor.execute("SELECT COUNT(*) FROM plan_table WHERE 1=0")
        try:
            for digest, (sql, bindings) in sorted(self._reads.items()):
                identity = uuid4().hex[:30]
                try:
                    with connection.cursor() as cursor:
                        cursor.execute(
                            "EXPLAIN PLAN SET STATEMENT_ID='" + identity + "' FOR " + sql, bindings
                        )
                        cursor.execute(
                            "SELECT operation,options,object_name FROM plan_table WHERE statement_id=:1 ORDER BY id",
                            (identity,),
                        )
                        plan = [
                            dict(operation=row[0], options=row[1], object=row[2]) for row in cursor
                        ]
                        cursor.execute("DELETE FROM plan_table WHERE statement_id=:1", (identity,))
                    scans = [
                        row
                        for row in plan
                        if row["operation"] == "TABLE ACCESS"
                        and row["options"] == "FULL"
                        and row["object"] in growing
                    ]
                    result.append(
                        dict(statement_sha256=digest, plan=plan, growing_table_scans=scans)
                    )
                except Exception as error:
                    result.append(dict(statement_sha256=digest, error=type(error).__name__))
        finally:
            self._reads.clear()
            connection.rollback()
        return result
