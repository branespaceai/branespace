"""Run the frozen shared_intervals_v2 SQLite representation/custody screen."""

import argparse
import hashlib
import json
import sqlite3
import struct
import tempfile
import time
from collections import Counter
from pathlib import Path

from .versioned import VersionDatabase, VersionedMembership

SCOPES = (("owner-a", "private-a"), ("owner-b", "private-b"))
FROZEN_CONTRACT_SHA256 = "9dd75c28a5071bd05f5e9578d12ff7f5ae31d890b0f7a5dd0c1101cd7a7baf78"


def vector(scope, source, version):
    offset = SCOPES.index(scope) * 10000 + source * 16 + ord(version)
    return struct.pack("<16f", *(offset + component / 16 for component in range(16)))


def expected(scope, versions):
    return tuple(
        (source, version, vector(scope, source, version))
        for source, version in sorted(versions.items())
        if version is not None
    )


def refused(action, message):
    try:
        action()
    except ValueError:
        return
    raise AssertionError(message)


def metadata_writes(work):
    return sum(work.get("metadata_" + action, 0) for action in ("insert", "update", "delete"))


def combine(*works):
    result = Counter()
    for work in works:
        result.update(work)
    return result


def summarize(works):
    total = combine(*works)
    return {
        "operations": len(works),
        "total": dict(sorted(total.items())),
        "peak_metadata_writes": max(map(metadata_writes, works), default=0),
        "peak_payload_insert": max((x.get("payload_insert", 0) for x in works), default=0),
        "peak_vm_steps": max((x.get("vm_steps", 0) for x in works), default=0),
        "amortized_vm_steps": total["vm_steps"] / len(works) if works else 0,
    }


def cold_views(candidate, scope, versions, pins):
    candidate.cache.clear()
    head = candidate.head(scope)
    assert candidate.inspect_membership(scope, head.generation) == expected(scope, versions)
    assert head.published_count == len(expected(scope, versions))
    for generation, snapshot in pins[scope].items():
        assert candidate.inspect_membership(scope, generation) == snapshot
        if generation != head.generation:
            refused(
                lambda g=generation: candidate.release_view(scope, g),
                "Historical custody incorrectly authorized result release",
            )


def storage_counts(db, scope):
    # Full counts belong exclusively to the out-of-band exact test oracle.
    return {
        table: db.read(f"SELECT COUNT(*) FROM {table} WHERE owner=? AND privacy=?", scope)[0][0]
        for table in ("payloads", "members", "generations", "pending", "held", "dirty", "changes")
    }


def exercise(size, path):
    db = VersionDatabase(path)
    candidate = VersionedMembership(db)
    versions = {scope: dict.fromkeys(range(size), "A") for scope in SCOPES}
    pins = {scope: {} for scope in SCOPES}
    ordinary, reclaim = [], []
    failures = []
    try:
        for scope in SCOPES:
            candidate.initialize(scope, expected(scope, versions[scope]))
            candidate.pin(scope, 0)
            pins[scope][0] = expected(scope, versions[scope])
        refused(
            lambda: candidate.head((SCOPES[0][0], SCOPES[1][1])),
            "Mixed owner/privacy namespace adopted",
        )

        for step in range(1, 65):
            source = (step - 1) // 4
            version = ("B", "A", None, "A")[(step - 1) % 4]
            for scope in SCOPES:
                old_generation = candidate.head(scope).generation
                with db.window() as mutation:
                    candidate.mutate(scope, source, version, step - 1)
                refused(
                    lambda s=scope, g=old_generation: candidate.release_view(s, g),
                    "Source mutation did not immediately fence stale release",
                )
                target = (version, vector(scope, source, version) if version else None)
                with db.window() as publication:
                    generation = candidate.stage(scope, {source: target})
                    candidate.publish(scope, generation)
                ordinary.append(combine(mutation.report(), publication.report()))
                versions[scope][source] = version
                if step == 32:
                    candidate.pin(scope, generation)
                    pins[scope][generation] = expected(scope, versions[scope])
                with db.window() as cleanup:
                    candidate.reclaim(scope)
                reclaim.append(cleanup.report())
                cold_views(candidate, scope, versions[scope], pins)
                assert candidate.head(scope).source_count == len(expected(scope, versions[scope]))
                assert candidate.release_view(scope, generation) == expected(scope, versions[scope])

        def mutate(scope, source, version):
            candidate.mutate(scope, source, version, candidate.head(scope).source_revision)

        def stage(scope, source, version):
            return candidate.stage(
                scope, {source: (version, vector(scope, source, version) if version else None)}
            )

        def publish(scope, source, version):
            generation = stage(scope, source, version)
            candidate.publish(scope, generation)
            versions[scope][source] = version
            candidate.reclaim(scope)
            return generation

        # Custody failures run separately from the 128 ordinary cost observations.
        with db.window() as custody:
            for scope in SCOPES:
                mutate(scope, 16, "C")
                abandoned = stage(scope, 16, "C")
                cold_views(candidate, scope, versions[scope], pins)
                candidate.abandon(scope, abandoned)
                candidate.reclaim(scope)
                assert not db.read(
                    "SELECT version FROM payloads WHERE owner=? AND privacy=? "
                    "AND source=16 AND version='C'",
                    scope,
                )
                refused(
                    lambda s=scope: candidate.release_view(s, candidate.head(s).generation),
                    "Abandon incorrectly reverted canonical source revision",
                )
                mutate(scope, 16, "A")
                publish(scope, 16, "A")

                mutate(scope, 17, "B")
                stale = stage(scope, 17, "B")
                mutate(scope, 17, "A")
                refused(lambda s=scope, g=stale: candidate.publish(s, g), "Source drift published")
                candidate.abandon(scope, stale)
                publish(scope, 17, "A")

                mutate(scope, 18, "B")
                first, second = stage(scope, 18, "B"), stage(scope, 18, "B")
                refused(lambda s=scope: stage(s, 18, "B"), "Third pending operation admitted")
                candidate.publish(scope, first)
                versions[scope][18] = "B"
                refused(
                    lambda s=scope, g=second: candidate.publish(s, g),
                    "Competing stale base published",
                )
                candidate.abandon(scope, second)
                candidate.reclaim(scope)
                mutate(scope, 18, "A")
                publish(scope, 18, "A")

                mutate(scope, 19, "A")
                refused(
                    lambda s=scope: candidate.stage(s, {19: ("A", b"x" * 64)}),
                    "Immutable version accepted changed bytes",
                )
                publish(scope, 19, "A")

        # The stronger immutable-label claim must survive reclamation too. B for
        # source 0 has no retained reference. Do not invent an unbounded identity
        # registry to conceal the need for canonical version/content binding.
        for scope in SCOPES:
            assert not db.read(
                "SELECT version FROM payloads WHERE owner=? AND privacy=? "
                "AND source=0 AND version='B'",
                scope,
            )
            mutate(scope, 0, "B")
            try:
                changed_identity = candidate.stage(scope, {0: ("B", b"x" * 64)})
            except ValueError:
                pass
            else:
                failures.append(
                    "reclaimed version label accepted different payload in " + "/".join(scope)
                )
                candidate.abandon(scope, changed_identity)
                candidate.reclaim(scope)
            mutate(scope, 0, "A")
            publish(scope, 0, "A")

        for scope in SCOPES:
            cold_views(candidate, scope, versions[scope], pins)
            head = candidate.head(scope)
            with db.window() as warm:
                candidate.release_view(scope, head.generation)
                candidate.release_view(scope, head.generation)
            assert warm.counts["payload_bytes_returned"] == 0

        unknown_scope, other_scope = SCOPES
        mutate(unknown_scope, 20, "U")
        unknown = stage(unknown_scope, 20, "U")
        candidate.unknown(unknown_scope, unknown)
        refused(lambda: candidate.abandon(unknown_scope, unknown), "Unknown silently abandoned")
        refused(lambda: stage(unknown_scope, 20, "U"), "Unknown fence bypassed by stage")
        refused(
            lambda: candidate.release_view(unknown_scope, candidate.head(unknown_scope).generation),
            "Unknown source revision released",
        )
        # Source truth is independent of unknown projection work. This change remains queued.
        mutate(unknown_scope, 21, "B")
        mutate(other_scope, 20, "B")
        publish(other_scope, 20, "B")
        mutate(other_scope, 20, "A")
        publish(other_scope, 20, "A")
        before_release = {"/".join(scope): storage_counts(db, scope) for scope in SCOPES}
        for scope in SCOPES:
            cold_views(candidate, scope, versions[scope], pins)
        with db.window() as retirement:
            for scope in SCOPES:
                for generation in tuple(pins[scope]):
                    candidate.release_pin(scope, generation)
                pins[scope].clear()
                candidate.reclaim(scope)
        after_release = {"/".join(scope): storage_counts(db, scope) for scope in SCOPES}
        for scope in SCOPES:
            cold_views(candidate, scope, versions[scope], pins)
            counts = after_release["/".join(scope)]
            assert counts["members"] == size
            assert counts["payloads"] == size + int(scope == unknown_scope)
            assert counts["generations"] == 1 + int(scope == unknown_scope)
            assert counts["pending"] == int(scope == unknown_scope)
            assert counts["held"] == counts["dirty"] == 0
            assert counts["changes"] == 2 * int(scope == unknown_scope)
        assert candidate._generation(unknown_scope, unknown)[2] == "unknown"
        assert db.read(
            "SELECT data=? FROM payloads WHERE owner=? AND privacy=? AND source=20 AND version='U'",
            (vector(unknown_scope, 20, "U"), *unknown_scope),
        ) == [(1,)]
        # No source corpus/count reads appear in a measured ordinary publication window.
        if any(metadata_writes(work) > 24 for work in ordinary):
            failures.append("ordinary metadata writes > 24")
        if any(
            work.get("payload_insert", 0) > 1
            or work.get("payload_update", 0)
            or work.get("payload_bytes_returned", 0)
            for work in ordinary
        ):
            failures.append("ordinary payload bound violated")
        if any(metadata_writes(work) > 16 for work in reclaim):
            failures.append("ordinary reclamation metadata writes > 16")
        return {
            "candidate": candidate.name,
            "initial_sources_per_namespace": size,
            "namespace_count": 2,
            "membership_and_custody": "passed",
            "failures": failures,
            "ordinary": summarize(ordinary),
            "ordinary_reclamation": summarize(reclaim),
            "custody_scenarios": custody.report(),
            "two_warm_releases": warm.report(),
            "pin_retirement": retirement.report(),
            "before_pin_release": before_release,
            "after_pin_release": after_release,
        }
    finally:
        db.close()


def run(sizes=(256, 1024, 4096)):
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="brane-vector-membership-") as directory:
        results = [exercise(size, Path(directory) / f"{size}.sqlite") for size in sizes]
    for category in ("ordinary", "ordinary_reclamation"):
        if len({result[category]["total"]["vm_steps"] for result in results}) > 1:
            for result in results:
                result["failures"].append(f"{category} VM work varies with corpus size")
    folder = Path(__file__).parent
    sources = ("prototypes.py", "versioned.py", "versioned_screen.py", "test_versioned.py")
    return {
        "scope": "disposable SQLite exact oracle; no native ANN or latency claim",
        "frozen_contract_sha256": FROZEN_CONTRACT_SHA256,
        "sqlite_version": sqlite3.sqlite_version,
        "source_sha256": {
            name: hashlib.sha256((folder / name).read_bytes()).hexdigest() for name in sources
        },
        "elapsed_seconds_including_oracles": round(time.monotonic() - started, 6),
        "results": results,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = run()
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
