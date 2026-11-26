"""Explain the exact synthetic fixture reads after the timed run has finished.

Only the disposable runner installs this observer. SQL and bindings stay in
memory until EXPLAIN, then are discarded. Reports contain hashes and plans.
"""

import re
from copy import deepcopy
from hashlib import sha256

# SQLite's plan labels omit SQL scopes. Bytecode is used only to corroborate
# ambiguous aliases, never to excuse a physical scan or a LIMIT predicate.
_CURSOR_NEUTRAL = frozenset(
    {
        "Init",
        "Goto",
        "Gosub",
        "Return",
        "InitCoroutine",
        "EndCoroutine",
        "Yield",
        "Halt",
        "HaltIfNull",
        "Once",
        "If",
        "IfNot",
        "IfNullRow",
        "IfPos",
        "IfNotZero",
        "IfSmaller",
        "DecrJumpZero",
        "Jump",
        "Integer",
        "Int64",
        "Real",
        "String",
        "String8",
        "Blob",
        "Null",
        "SoftNull",
        "Variable",
        "Move",
        "Copy",
        "SCopy",
        "IntCopy",
        "Column",
        "ColumnsUsed",
        "Rowid",
        "IdxRowid",
        "RowData",
        "Sequence",
        "NewRowid",
        "MakeRecord",
        "ResultRow",
        "Insert",
        "IdxInsert",
        "Delete",
        "IdxDelete",
        "ResetSorter",
        "SorterInsert",
        "SorterData",
        "NullRow",
        "SeekGE",
        "SeekGT",
        "SeekLE",
        "SeekLT",
        "SeekRowid",
        "NotExists",
        "Found",
        "NotFound",
        "NoConflict",
        "IdxGE",
        "IdxGT",
        "IdxLE",
        "IdxLT",
        "DeferredSeek",
        "FinishSeek",
        "SeekEnd",
        "Next",
        "Prev",
        "Sort",
        "SorterNext",
        "SorterSort",
        "SorterCompare",
        "Close",
        "SeekHit",
        "IfNotOpen",
        "SequenceTest",
        "Add",
        "Subtract",
        "Multiply",
        "Divide",
        "Remainder",
        "Concat",
        "BitAnd",
        "BitOr",
        "ShiftLeft",
        "ShiftRight",
        "AddImm",
        "MustBeInt",
        "RealAffinity",
        "Cast",
        "Affinity",
        "ApplyType",
        "TypeCheck",
        "Eq",
        "Ne",
        "Lt",
        "Le",
        "Gt",
        "Ge",
        "ElseEq",
        "IsNull",
        "NotNull",
        "And",
        "Or",
        "Not",
        "BitNot",
        "ZeroOrNull",
        "Compare",
        "IsTrue",
        "Function",
        "Function0",
        "PureFunc",
        "CollSeq",
        "AggStep",
        "AggStep1",
        "AggInverse",
        "AggValue",
        "AggFinal",
        "Transaction",
        "TableLock",
        "ReadCookie",
        "VerifyCookie",
        "Expire",
        "Noop",
        "Explain",
        "OffsetLimit",
        "Offset",
        "IfNoHope",
        "FilterAdd",
        "Filter",
        "BloomFilter",
        "RowSetAdd",
        "RowSetRead",
        "RowSetTest",
        "BeginSubrtn",
        "ReleaseReg",
        "ClrSubtype",
        "GetSubtype",
        "SetSubtype",
    }
)


def _physical_scan_tables(program, roots):
    """Prove absence only for recognized cursor ownership and scan opcodes."""
    owners, scans, errors = {}, set(), []
    for row in program:
        _, opcode, cursor, value, database, *_ = row
        if opcode in {"OpenRead", "ReopenIdx"}:
            # Unknown P5 modes could interpret P2 as a register, not a rootpage.
            owner = roots.get(value) if database == 0 and row[6] in (0, 2) else None
            if owner is None:
                errors.append("unresolved physical cursor")
            owners.setdefault(cursor, set()).add(owner or "?")
        elif opcode in {"OpenEphemeral", "OpenAutoindex", "OpenPseudo", "SorterOpen"}:
            owners.setdefault(cursor, set()).add(None)
        elif opcode == "OpenDup":
            source = owners.get(value)
            if source is None:
                errors.append("unresolved duplicate cursor")
            owners.setdefault(cursor, set()).update(source or {"?"})
        elif opcode in {"Rewind", "Last", "Count"}:
            scans.add(cursor)
        elif opcode not in _CURSOR_NEUTRAL:
            errors.append("unrecognized opcode: " + opcode)
    if any(len(values) != 1 for values in owners.values()):
        errors.append("ambiguous reused cursor")
    if scans - owners.keys():
        errors.append("unresolved scan cursor")
    return {
        table
        for cursor in scans
        for table in owners.get(cursor, ())
        if table is not None and table != "?"
    }, sorted(set(errors))


def _source_bindings(sql, physical):
    # Do not mistake a literal or comment for a FROM/JOIN declaration. All
    # candidate bindings are retained: nested aliases must never overwrite one
    # another. Unsupported/ambiguous bytecode cannot remove a scan flag.
    clean = re.sub(r"'(?:''|[^'])*'|--[^\n]*|/\*.*?\*/", " ", sql, flags=re.S)
    bindings = {name: {name} for name in physical}
    for match in re.finditer(
        r"\b(?:FROM|JOIN)\s+([a-z_][a-z_0-9]*)\s+(?:AS\s+)?([a-z_][a-z_0-9]*)",
        clean,
        re.I,
    ):
        name, alias = (value.lower() for value in match.groups())
        if alias.upper() not in {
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
            "NOT",
            "HAVING",
            "EXCEPT",
            "INTERSECT",
        }:
            bindings.setdefault(alias, set()).add(name)
    return bindings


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
        schema = tuple(
            connection.execute(
                "SELECT type,name,tbl_name,rootpage FROM sqlite_master WHERE type IN ('table','index')"
            )
        )
        physical = {row[1].lower() for row in schema if row[0] == "table"}
        roots = {row[3]: row[2].lower() for row in schema if row[3] > 0}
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
                    aliases = _source_bindings(sql, physical)
                    for detail in plan:
                        if materialized := re.match(r"(?:MATERIALIZE|CO-ROUTINE) (\w+)$", detail):
                            name = materialized[1].lower()
                            # A CTE used without an outer alias has no FROM alias
                            # declaration. Its actual plan producer is evidence
                            # of a nonphysical candidate, not proof of which
                            # identically named SCAN consumed it.
                            aliases.setdefault(name, set()).add("<plan:" + name + ">")
                    scans, cte_scans, uncertain, bytecode = [], [], [], None
                    for detail in plan:
                        match = re.match(r"SCAN (\w+)(?:\s|$)", detail)
                        names = set() if match is None else aliases.get(match[1].lower(), set())
                        candidates = names & (physical - bounded)
                        if not candidates:
                            continue
                        if len(names) > 1:
                            if bytecode is None:
                                try:
                                    bytecode = _physical_scan_tables(
                                        connection.execute("EXPLAIN " + sql, bindings),
                                        roots,
                                    )
                                except Exception as error:
                                    bytecode = set(), [type(error).__name__]
                            actual, errors = bytecode
                            if not errors and not candidates & actual:
                                cte_scans.append(detail)
                                continue
                            uncertain.append(
                                dict(scan=detail, reasons=errors or ["ambiguous SQL alias"])
                            )
                        scans.append(detail)
                    result = dict(statement_sha256=digest, plan=plan, growing_table_scans=scans)
                    if cte_scans:
                        result["proven_nonphysical_alias_scans"] = cte_scans
                    if uncertain:
                        result["unverified"] = uncertain
                    rows.append(result)
        finally:
            self._reads.clear()
        return rows

    def explain_oracle(self, connection):
        from uuid import uuid4

        result = []
        with connection.cursor() as cursor:
            cursor.execute("SELECT table_name FROM user_tables")
            growing = {row[0] for row in cursor} - {
                "CORE_BOOTSTRAP_RECEIPT",
                "ORACLE_STORAGE_CHANGES",
                "CORE_STORAGE_COMMIT_STATE",
                "LOCAL_IDENTITY_BINDINGS",
                "LOCAL_IDENTITY_FACT_STATE",
                "WORKER_WAKE_STATE",
                "KERNEL_MIGRATIONS",
                "CORE_SCHEMA_MIGRATIONS",
                "PLUGIN_DOMAIN_RECORD_CORPUS_REVISION",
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
