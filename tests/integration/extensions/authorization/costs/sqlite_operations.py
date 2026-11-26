"""Audit actual SQLite transaction boundaries beneath named storage operations.

This complements portable operation-contract assertions. An autocommit SELECT is
reported as a separate read submission, not as proof of an independent engine
snapshot: an outstanding cursor can share native snapshot lifetime. Savepoints
inside a transaction never count as another transaction. Protocol SQL stays
visible and every execute/batch belongs to exactly one bucket.
"""

from collections import Counter

from .analysis import _validate
from .native_calls import primary_trace

_READ = frozenset({"SELECT"})
_WRITE = frozenset({"INSERT", "UPDATE", "DELETE", "REPLACE"})


def operation_ledger(raw):
    _validate(raw)
    if raw["engine"] != "sqlite":
        raise ValueError("Native SQLite boundaries cannot classify another adapter.")
    phases = {row["id"]: row for row in raw["phases"]}
    active, rows, protocol = {}, [], []

    def begin(call, kind, *, inherited=False):
        phase = phases.get(call["phases"][-1]) if call["phases"] else None
        row = dict(
            id=len(rows) + 1,
            kind=kind,
            connection=call["connection"],
            owner=None if phase is None else phase["name"],
            workflow_step=call.get("step"),
            inherited=inherited,
            first_call=call["id"],
            last_call=call["id"],
            calls=[],
            outcome="open",
        )
        rows.append(row)
        return row

    for call in raw["calls"]:
        if call["fixture"] is not None or call["native_parent"] is not None:
            continue
        method = call["method"]
        if method not in {"execute", "executemany", "commit", "rollback", "__exit__"}:
            continue
        trace = primary_trace(call, raw["statements"])
        kind = None if trace is None else raw["statements"][trace["statement"]]["kind"]
        connection = call["connection"]
        before, after = call["in_transaction"], call.get("in_transaction_after")
        row = active.get(connection)
        if row is None and before:
            row = active[connection] = begin(call, "transaction", inherited=True)
        if row is None and after and not before:
            row = active[connection] = begin(call, "transaction")
        if row is None and kind in _READ | _WRITE:
            row = begin(call, "autocommit_read" if kind in _READ else "autocommit_write")
            row["outcome"] = call["outcome"]
        if method in {"execute", "executemany"}:
            if row is None:
                protocol.append(call["id"])
            else:
                row["calls"].append(call["id"])
        if row is not None:
            row["last_call"] = call["id"]
            if active.get(connection) is row and after is False:
                row["outcome"] = (
                    (
                        kind.lower()
                        if kind in {"COMMIT", "ROLLBACK"}
                        else method
                        if method in {"commit", "rollback"}
                        else "closed"
                    )
                    if call["outcome"] == "returned"
                    else "raised"
                )
                del active[connection]

    return dict(
        counts=dict(Counter(row["kind"] for row in rows)),
        acquisitions=rows,
        protocol_calls=protocol,
        unclosed=[row["id"] for row in active.values()],
        inherited=[row["id"] for row in rows if row["inherited"]],
        unattributed=[row["id"] for row in rows if row["owner"] is None],
    )
