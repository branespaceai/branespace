"""Exclusive OAuth phases and conservative repeated-read candidates.

Counts are Python method calls. Reads with identical expanded SQL are candidates
only within an observed transaction with no intervening non-read/native boundary.
They still require semantic review: SQL identity does not prove that a function
is deterministic or that an independently required observation may be reused.
"""

from collections import Counter, defaultdict

from .native_calls import primary_trace, statement_kind

_EXECUTION = frozenset({"execute", "executemany", "executescript"})
_FETCH = frozenset({"fetchone", "fetchmany", "fetchall"})
_NATIVE_BOUNDARY = frozenset({"commit", "rollback", "__enter__", "__exit__"})


def phase_bucket(call, phases):
    """Choose one outer semantic phase; never sum inclusive parent/child counts."""
    names = {phases[p]["name"] for p in call["phases"]}
    if call["fixture"]:
        return "fixture (excluded)"
    for name, bucket in (
        ("request.prepare", "01 capability preparation"),
        ("refresh.entry", "04 token refresh"),
        ("direct.init__", "03 initial authorization"),
        ("direct.refresh_before_reservation", "05 pre/post refresh checks"),
        ("direct.reserve", "06 resource reservation"),
        ("direct.write.mark_dispatch", "08 resource dispatch record"),
        ("direct.settle", "10 response settlement"),
        ("direct.require_current", "07 resource protocol currentness"),
        ("direct.inspect", "09 resource acknowledgement"),
    ):
        if name in names:
            return bucket
    return "02 invocation entry validation" if "request.execute" in names else "unclassified"


def callsite(call):
    return next(
        (
            site
            for site in call["sites"]
            if not site.startswith(
                "branespace/data_layer/common/transactions/connections/leased_handles.py"
            )
        ),
        "unavailable",
    )


def _validate(raw):
    if not raw.get("valid") or raw.get("observer_errors") or raw.get("unassociated_trace_events"):
        raise ValueError("Native execution evidence is invalid.")
    if raw.get("complete") is False:
        raise ValueError("Native execution evidence is incomplete.")
    calls = raw["calls"]
    if [call["id"] for call in calls] != list(range(1, len(calls) + 1)):
        raise ValueError("Native call identity/order is invalid.")
    observed = defaultdict(Counter)
    for call in calls:
        if call["outcome"] not in {"returned", "raised"}:
            raise ValueError("A native call did not finish.")
        for trace in call["traces"]:
            if type(trace["count"]) is not int or trace["count"] < 1:
                raise ValueError("SQL trace multiplicity is invalid.")
            category = raw["statements"][trace["statement"]]["category"]
            observed[call["window"]][category] += trace["count"]
    windows = {row["name"]: row for row in raw["windows"] if row["name"].startswith("action.")}
    if observed.keys() - windows.keys() or any(
        observed[name] != Counter(row["statements"]) for name, row in windows.items()
    ):
        raise ValueError("Native-call traces do not reconcile to SQLite observation windows.")


def analyze(raw):
    """Return product/fixture totals and complete statement and phase accounting."""
    _validate(raw)
    statements = raw["statements"]
    phases = {phase["id"]: phase for phase in raw["phases"]}
    totals = {"product": Counter(), "fixture": Counter()}
    phase_counts = defaultdict(Counter)
    grouped, seen, duplicates = {}, defaultdict(dict), []
    windows = {}
    for call in raw["calls"]:
        connection, method = call["connection"], call["method"]
        if windows.get(connection) != call["window"]:
            seen[connection].clear()
            windows[connection] = call["window"]
        if method in _NATIVE_BOUNDARY:
            # A successful commit()/rollback() may trace SQL; even a no-op or
            # failed native boundary ends our evidence for reusing prior reads.
            seen[connection].clear()
            totals["fixture" if call["fixture"] else "product"]["native_" + method] += 1
            continue
        if method in _FETCH:
            if call["traces"]:
                seen[connection].clear()
            continue
        if method not in _EXECUTION:
            seen[connection].clear()
            continue
        trace = primary_trace(call, statements)
        sid = None if trace is None else trace["statement"]
        statement = {} if sid is None else statements[sid]
        category = statement.get("category", "UNTRACED")
        kind = statement_kind(statement.get("sql", "")) if sid else "UNTRACED"
        read = method == "execute" and kind == "SELECT"
        owner = "fixture" if call["fixture"] else "product"
        bucket = phase_bucket(call, phases)
        totals[owner][method] += 1
        totals[owner]["read_execute"] += read
        totals[owner]["untraced_execution"] += trace is None
        phase_counts[bucket][method] += 1
        phase_counts[bucket]["read_execute"] += read
        phase_counts[bucket][category] += 1
        if call["fixture"]:
            # Never let excluded fixture activity become a reusable observation.
            seen[connection].clear()
            continue
        key = sid, callsite(call), method
        entry = grouped.setdefault(
            key,
            dict(
                statement=sid,
                site=key[1],
                method=method,
                category=category,
                kind=kind,
                calls=0,
                phases=Counter(),
                equality_ids=set(),
                repeats_same_snapshot=0,
            ),
        )
        entry["calls"] += 1
        entry["phases"][bucket] += 1
        entry["equality_ids"].update(t["equality"] for t in call["traces"])
        # Every non-read execution is a barrier, including PRAGMA, SAVEPOINT,
        # RELEASE, failed SQL, scripts and CTE-prefixed mutations. A nested native
        # call is also conservative: a SQL callback may have its own effects.
        eligible = (
            read
            and call["outcome"] == "returned"
            and call["in_transaction"]
            and not call.get("native_parent")
            and len(call["traces"]) == 1
        )
        if not eligible:
            seen[connection].clear()
            continue
        equality = trace["equality"]
        first = seen[connection].get(equality)
        if first is None:
            seen[connection][equality] = call["id"]
        else:
            duplicates.append(
                dict(
                    first_call=first,
                    repeated_call=call["id"],
                    statement=sid,
                    phase=bucket,
                    site=key[1],
                )
            )
            entry["repeats_same_snapshot"] += 1
        if call.get("in_transaction_after") is False:
            seen[connection].clear()
    entries = []
    for entry in grouped.values():
        entry["distinct_expanded_sql"] = len(entry.pop("equality_ids"))
        entry["sql"] = "" if entry["statement"] is None else statements[entry["statement"]]["sql"]
        entries.append(entry)
    entries.sort(key=lambda entry: (-entry["calls"], entry["statement"] or "", entry["site"]))
    return dict(
        totals=totals, phases=phase_counts, statements=entries, same_snapshot_repeats=duplicates
    )
