"""Frozen v3 exact SQLite screen; source/output admission is a trusted fixture input."""

import argparse
import hashlib
import json
import sqlite3
import tempfile
import time
from dataclasses import replace
from pathlib import Path

from .artifact_membership import (
    ArtifactDatabase,
    ArtifactMembership,
    CanonicalReference,
    SlotDatabase,
    TwoSlotMembership,
    prepare,
)
from .versioned_screen import (
    SCOPES,
    cold_views,
    combine,
    expected,
    metadata_writes,
    refused,
    storage_counts,
    summarize,
    vector,
)

FROZEN_CONTRACT_SHA256 = "e68e3a7a3745e7f9857a91c6d783e6b0bb157f4522ab499e3a404536550d6327"


def canonical_source(scope, source, version):
    """Independent trusted test source facts, never reconstructed from vector storage."""
    body = json.dumps([*scope, source, version], separators=(",", ":")).encode()
    return CanonicalReference(source, version, "sha256:" + hashlib.sha256(body).hexdigest())


def proposed_artifact(scope, source, version, payload=None):
    if version is None:
        return None
    return prepare(
        scope,
        canonical_source(scope, source, version),
        vector(scope, source, version) if payload is None else payload,
    )


def exercise(size, path):
    db = ArtifactDatabase(path)
    candidate = ArtifactMembership(db, canonical_source)
    versions = {scope: dict.fromkeys(range(size), "A") for scope in SCOPES}
    pins = {scope: {} for scope in SCOPES}
    ordinary, reclaim = [], []
    try:
        for scope in SCOPES:
            candidate.initialize(scope, expected(scope, versions[scope]))
            candidate.pin(scope, 0)
            pins[scope][0] = expected(scope, versions[scope])

        def mutate(scope, source, version):
            candidate.mutate(scope, source, version, candidate.head(scope).source_revision)

        def stage(scope, source, version, payload=None):
            return candidate.stage(
                scope, {source: proposed_artifact(scope, source, version, payload)}
            )

        def publish(scope, source, version, payload=None):
            generation = stage(scope, source, version, payload)
            candidate.publish(scope, generation)
            versions[scope][source] = version
            candidate.reclaim(scope)
            return generation

        for step in range(1, 65):
            source = (step - 1) // 4
            version = ("B", "A", None, "A")[(step - 1) % 4]
            for scope in SCOPES:
                with db.window() as mutation:
                    mutate(scope, source, version)
                refused(
                    lambda s=scope: candidate.release_view(s, candidate.head(s).generation),
                    "Source mutation failed to fence warm release",
                )
                with db.window() as publication:
                    generation = stage(scope, source, version)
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

        with db.window() as custody:
            for scope in SCOPES:
                mutate(scope, 16, "C")
                abandoned = stage(scope, 16, "C")
                cold_views(candidate, scope, versions[scope], pins)
                candidate.abandon(scope, abandoned)
                candidate.reclaim(scope)
                mutate(scope, 16, "A")
                publish(scope, 16, "A")
                mutate(scope, 17, "B")
                stale = stage(scope, 17, "B")
                mutate(scope, 17, "A")
                refused(lambda s=scope, g=stale: candidate.publish(s, g), "Stale source published")
                candidate.abandon(scope, stale)
                publish(scope, 17, "A")
                mutate(scope, 18, "B")
                first, second = stage(scope, 18, "B"), stage(scope, 18, "B")
                refused(lambda s=scope: stage(s, 18, "B"), "Third pending operation admitted")
                candidate.publish(scope, first)
                versions[scope][18] = "B"
                refused(lambda s=scope, g=second: candidate.publish(s, g), "Stale base published")
                candidate.abandon(scope, second)
                mutate(scope, 18, "A")
                publish(scope, 18, "A")

                # B was physically reclaimed. Its byte-bound ID still cannot be forged.
                original = proposed_artifact(scope, 0, "B")
                assert not db.read(
                    "SELECT version FROM payloads WHERE owner=? AND privacy=? "
                    "AND source=0 AND version=?",
                    (*scope, original.identity),
                )
                mutate(scope, 0, "B")
                forged = replace(original, payload=b"x" * 64)
                wrong_content = prepare(
                    scope,
                    replace(original.source, content_id="sha256:" + "0" * 64),
                    original.payload,
                )
                other = SCOPES[1] if scope == SCOPES[0] else SCOPES[0]
                for invalid in (
                    forged,
                    wrong_content,
                    proposed_artifact(other, 0, "B"),
                    replace(original, space="sha256:" + "3" * 64),
                    replace(original, facet="sha256:" + "4" * 64),
                ):
                    refused(
                        lambda s=scope, a=invalid: candidate.stage(s, {0: a}),
                        "Forged artifact or mismatched captured lineage admitted",
                    )

                # New output for the same source version is a distinct derived artifact.
                candidate.release_pin(scope, 0)
                del pins[scope][0]
                alternative_bytes = vector(scope, 0, "Z")
                alternative = publish(scope, 0, "B", alternative_bytes)
                candidate.pin(scope, alternative)
                candidate.cache.clear()
                alternative_view = candidate.inspect_membership(scope, alternative)
                assert alternative_view[0] == (0, "B", alternative_bytes)
                pins[scope][alternative] = alternative_view
                mutate(scope, 0, "A")
                publish(scope, 0, "A")
                mutate(scope, 0, "B")
                current = publish(scope, 0, "B")
                cold_views(candidate, scope, versions[scope], pins)
                assert candidate.inspect_membership(scope, current)[0] == (0, "B", original.payload)
                assert candidate.inspect_membership(scope, alternative)[0] == (
                    0,
                    "B",
                    alternative_bytes,
                )
                refused(
                    lambda s=scope, g=current: candidate.publish(s, g), "Operation published twice"
                )
                mutate(scope, 0, "A")
                publish(scope, 0, "A")

        unknown_scope, other_scope = SCOPES
        mutate(unknown_scope, 20, "U")
        unknown = stage(unknown_scope, 20, "U")
        competing = stage(unknown_scope, 20, "U")
        candidate.unknown(unknown_scope, unknown)
        refused(
            lambda: candidate.publish(unknown_scope, competing),
            "Unknown failed to fence publication",
        )
        candidate.abandon(unknown_scope, competing)
        refused(lambda: candidate.abandon(unknown_scope, unknown), "Unknown silently abandoned")
        refused(lambda: stage(unknown_scope, 20, "U"), "Unknown failed to fence stage")
        mutate(unknown_scope, 21, "B")
        refused(
            lambda: candidate.release_view(unknown_scope, candidate.head(unknown_scope).generation),
            "Unpublished canonical source revision released",
        )
        mutate(other_scope, 20, "B")
        publish(other_scope, 20, "B")
        mutate(other_scope, 20, "A")
        publish(other_scope, 20, "A")
        for scope in SCOPES:
            cold_views(candidate, scope, versions[scope], pins)
        with db.window() as warm:
            current = candidate.head(other_scope).generation
            candidate.release_view(other_scope, current)
            candidate.release_view(other_scope, current)
        assert warm.counts["payload_bytes_returned"] == 0
        with db.window() as retirement:
            for scope in SCOPES:
                for generation in tuple(pins[scope]):
                    candidate.release_pin(scope, generation)
                pins[scope].clear()
                candidate.reclaim(scope)
        final = {}
        for scope in SCOPES:
            cold_views(candidate, scope, versions[scope], pins)
            counts = storage_counts(db, scope)
            counts["artifacts"] = db.read(
                "SELECT COUNT(*) FROM artifacts WHERE owner=? AND privacy=?", scope
            )[0][0]
            assert counts["members"] == size
            assert counts["payloads"] == counts["artifacts"] == size + int(scope == unknown_scope)
            assert counts["generations"] == 1 + int(scope == unknown_scope)
            assert counts["pending"] == int(scope == unknown_scope)
            assert counts["changes"] == 2 * int(scope == unknown_scope)
            assert counts["dirty"] == counts["held"] == 0
            final["/".join(scope)] = counts
        assert candidate._generation(unknown_scope, unknown)[2] == "unknown"
        failures = []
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
            "correctness": "passed",
            "failures": failures,
            "ordinary": summarize(ordinary),
            "ordinary_reclamation": summarize(reclaim),
            "custody_scenarios": custody.report(),
            "two_warm_releases": warm.report(),
            "pin_retirement": retirement.report(),
            "after_pin_release": final,
        }
    finally:
        db.close()


def run(sizes=(256, 1024, 4096)):
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="brane-vector-artifact-") as directory:
        results = [exercise(size, Path(directory) / f"{size}.sqlite") for size in sizes]
    for category in ("ordinary", "ordinary_reclamation"):
        if len({result[category]["total"]["vm_steps"] for result in results}) > 1:
            for result in results:
                result["failures"].append(f"{category} VM work varies with corpus size")
    folder = Path(__file__).parent
    sources = (
        "prototypes.py",
        "versioned.py",
        "versioned_screen.py",
        "artifact_membership.py",
        "artifact_screen.py",
        "test_artifacts.py",
    )
    return {
        "scope": "SQLite exact oracle; trusted source/output admission fixture; no native ANN claim",
        "frozen_contract_sha256": FROZEN_CONTRACT_SHA256,
        "sqlite_version": sqlite3.sqlite_version,
        "source_sha256": {
            name: hashlib.sha256((folder / name).read_bytes()).hexdigest() for name in sources
        },
        "elapsed_seconds_including_oracles": round(time.monotonic() - started, 6),
        "results": results,
    }


TWO_SLOT_CONTRACT_SHA256 = "a4a9315e04e0d36a78ea4bdfb864fc52f02e88902bd3cb686b51247cf10013a3"


def exercise_two_slots(size, path):
    db = SlotDatabase(path)
    candidate = TwoSlotMembership(db, canonical_source)
    versions = {scope: dict.fromkeys(range(size), "A") for scope in SCOPES}
    pins = {scope: {} for scope in SCOPES}
    callbacks, reclaim, mutations, initialization, queries, pin_admissions = [], [], [], [], [], []

    def measured(category, operation):
        with db.window() as work:
            result = operation()
        category.append(work.report())
        return result

    try:
        for scope in SCOPES:
            measured(
                initialization,
                lambda scope=scope: candidate.initialize(scope, expected(scope, versions[scope])),
            )
            measured(pin_admissions, lambda scope=scope: candidate.pin(scope, 0))
            pins[scope][0] = expected(scope, versions[scope])
        for step in range(1, 65):
            source = (step - 1) // 4
            version = ("B", "A", None, "A")[(step - 1) % 4]
            for scope in SCOPES:
                measured(
                    mutations,
                    lambda scope=scope, source=source, version=version: candidate.mutate(
                        scope, source, version, candidate.head(scope).source_revision
                    ),
                )
                generation = measured(callbacks, lambda scope=scope: candidate.begin(scope))
                while not measured(
                    callbacks,
                    lambda scope=scope, generation=generation: candidate.catchup_page(
                        scope, generation
                    ),
                ):
                    pass
                measured(
                    callbacks,
                    lambda scope=scope, generation=generation, source=source, version=version: (
                        candidate.apply_page(
                            scope, generation, {source: proposed_artifact(scope, source, version)}
                        )
                    ),
                )
                measured(
                    callbacks,
                    lambda scope=scope, generation=generation: candidate.seal(scope, generation),
                )
                measured(
                    callbacks,
                    lambda scope=scope, generation=generation: candidate.publish(scope, generation),
                )
                versions[scope][source] = version
                if step == 32:
                    measured(
                        pin_admissions,
                        lambda scope=scope, generation=generation: candidate.pin(scope, generation),
                    )
                    pins[scope][generation] = expected(scope, versions[scope])
                measured(reclaim, lambda scope=scope: candidate.reclaim(scope))
                cold_views(candidate, scope, versions[scope], pins)
                with db.window() as query:
                    binding = candidate.binding(scope)
                    with candidate.query(binding) as read:
                        actual = read()
                    candidate.release_current(binding)
                queries.append(query.report())
                oracle = tuple(
                    (i, proposed_artifact(scope, i, v).identity, payload)
                    for i, v, payload in expected(scope, versions[scope])
                )
                assert actual == oracle
        for scope in SCOPES:
            while not measured(callbacks, lambda scope=scope: candidate.drain_standby_page(scope)):
                pass
        ordinary_total = combine(*callbacks)
        failures = []
        placements = sum(
            ordinary_total.get(name, 0)
            for name in ("payload_insert", "serving_insert", "serving_update")
        )
        if placements > 3 * 96:
            failures.append(
                "artifact plus two serving placements exceeded three per non-tombstone output"
            )
        if ordinary_total.get("payload_bytes_returned", 0):
            failures.append("maintenance reconstructed existing payloads in Python")
        with db.window() as pin_release:
            for scope in SCOPES:
                for generation in tuple(pins[scope]):
                    candidate.release_pin(scope, generation)
                pins[scope].clear()
        for scope in SCOPES:
            for _ in range(256):
                if not measured(reclaim, lambda scope=scope: candidate.reclaim(scope)):
                    break
            else:
                raise AssertionError("Bounded cleanup did not settle")
        final = {}
        for scope in SCOPES:
            cold_views(candidate, scope, versions[scope], pins)
            counts = storage_counts(db, scope)
            for table in ("slots", "serving", "artifacts", "pins", "operations"):
                counts[table] = db.read(
                    f"SELECT COUNT(*) FROM {table} WHERE owner=? AND privacy=?", scope
                )[0][0]
            counts["immutable_bytes"] = db.read(
                "SELECT SUM(length(data)) FROM payloads WHERE owner=? AND privacy=?", scope
            )[0][0]
            counts["serving_bytes"] = db.read(
                "SELECT SUM(length(data)) FROM serving WHERE owner=? AND privacy=?", scope
            )[0][0]
            assert counts["slots"] == 2
            assert counts["serving"] == 2 * size
            assert counts["payloads"] == counts["artifacts"] == counts["members"] == size
            assert counts["generations"] == 1
            assert all(
                counts[t] == 0
                for t in ("pending", "held", "dirty", "changes", "pins", "operations")
            )
            final["/".join(scope)] = counts
        return {
            "candidate": candidate.name,
            "initial_sources_per_namespace": size,
            "namespace_count": 2,
            "publications": 128,
            "non_tombstone_outputs": 96,
            "correctness": "passed",
            "failures": failures,
            "placements": placements,
            "initialization": summarize(initialization),
            "canonical_mutations": summarize(mutations),
            "maintenance_callbacks_including_final_catchup": summarize(callbacks),
            "cleanup_callbacks": summarize(reclaim),
            "query_oracles": summarize(queries),
            "pin_admission": summarize(pin_admissions),
            "pin_release": pin_release.report(),
            "after_pin_release": final,
        }
    finally:
        db.close()


def custody_two_slots(path):
    db = SlotDatabase(path)
    candidate = TwoSlotMembership(db, canonical_source)
    categories = {}

    def observed(name, action, *args):
        with db.window() as work:
            result = action(*args)
        categories.setdefault(name, []).append(work.report())
        return result

    def mutations(scope, targets):
        for source, version in targets.items():
            observed(
                "canonical_mutations",
                lambda source=source, version=version: candidate.mutate(
                    scope, source, version, candidate.head(scope).source_revision
                ),
            )

    def begin(scope):
        generation = observed("preparation", candidate.begin, scope)
        while not observed("preparation", candidate.catchup_page, scope, generation):
            pass
        return generation

    def apply(scope, generation, targets):
        items = list(targets.items())
        for offset in range(0, len(items), 32):
            observed(
                "preparation",
                candidate.apply_page,
                scope,
                generation,
                {i: proposed_artifact(scope, i, v) for i, v in items[offset : offset + 32]},
            )

    def cleanup(scope, name):
        for _ in range(128):
            if not observed(name, candidate.reclaim, scope):
                return
        raise AssertionError("Custody cleanup did not settle")

    try:
        for scope in SCOPES:
            observed(
                "initialization",
                candidate.initialize,
                scope,
                expected(scope, dict.fromkeys(range(256), "A")),
            )
        scope = SCOPES[0]
        observed("pin_admission", candidate.pin, scope, 0)
        mutations(scope, dict.fromkeys(range(96), "B"))
        generation = begin(scope)
        apply(scope, generation, dict.fromkeys(range(96), "B"))
        while not observed("known_abandonment", candidate.abandon_page, scope, generation):
            pass
        cleanup(scope, "abandonment_cleanup")
        mutations(scope, dict.fromkeys(range(96), "A"))
        mutations(scope, dict.fromkeys(range(32, 256)))
        generation = begin(scope)
        apply(scope, generation, {i: "A" if i < 32 else None for i in range(256)})
        observed("preparation", candidate.seal, scope, generation)
        observed("promotion", candidate.publish, scope, generation)
        while not observed("final_catchup", candidate.drain_standby_page, scope):
            pass
        cleanup(scope, "pinned_cleanup")
        assert len(candidate.inspect_membership(scope, 0)) == 256
        pinned_bytes = db.read(
            "SELECT SUM(length(data)) FROM payloads WHERE owner=? AND privacy=?", scope
        )[0][0]
        observed("pin_release", candidate.release_pin, scope, 0)
        cleanup(scope, "pin_retirement_cleanup")
        assert max(p.get("payload_delete", 0) for p in categories["pin_retirement_cleanup"]) <= 32
        assert db.read("SELECT COUNT(*) FROM payloads WHERE owner=? AND privacy=?", scope) == [
            (32,)
        ]
        unknown_scope = SCOPES[1]
        mutations(unknown_scope, dict.fromkeys(range(128), "B"))
        unknown = begin(unknown_scope)
        apply(unknown_scope, unknown, dict.fromkeys(range(96), "B"))
        observed("unknown_capture", candidate.unknown, unknown_scope, unknown)
        cleanup(unknown_scope, "unknown_preserving_cleanup")
        retained = db.read(
            "SELECT bytes FROM operations WHERE owner=? AND privacy=?", unknown_scope
        )[0][0]
        assert retained == 96 * 64
        assert db.read(
            "SELECT COUNT(*) FROM payloads WHERE owner=? AND privacy=?", unknown_scope
        ) == [(352,)]
        return {
            "correctness": "passed",
            "large_pin_bytes_after_256_to_32_shrink": pinned_bytes,
            "unknown_output_count": 96,
            "unknown_bytes": retained,
            "unknown_application_callbacks": 3,
            "categories": {name: summarize(works) for name, works in categories.items()},
        }
    finally:
        db.close()


def run_two_slots(sizes=(256, 1024, 4096)):
    started = time.monotonic()
    folder = Path(__file__).parent
    names = (
        "prototypes.py",
        "versioned.py",
        "versioned_screen.py",
        "artifact_membership.py",
        "artifact_screen.py",
        "test_artifacts.py",
    )
    hashes = {name: hashlib.sha256((folder / name).read_bytes()).hexdigest() for name in names}
    with tempfile.TemporaryDirectory(prefix="brane-vector-slots-") as directory:
        results = [exercise_two_slots(size, Path(directory) / f"{size}.sqlite") for size in sizes]
        custody = custody_two_slots(Path(directory) / "custody.sqlite")
    for category in ("maintenance_callbacks_including_final_catchup", "cleanup_callbacks"):
        if len({result[category]["total"]["vm_steps"] for result in results}) > 1:
            for result in results:
                result["failures"].append(
                    f"{category} VM work varies with corpus size; inspect before acceptance"
                )
    assert hashes == {
        name: hashlib.sha256((folder / name).read_bytes()).hexdigest() for name in names
    }
    return {
        "scope": "SQLite exact two-slot custody/placement research; POSIX guard surrogate; no native ANN claim",
        "frozen_contract_sha256": TWO_SLOT_CONTRACT_SHA256,
        "sqlite_version": sqlite3.sqlite_version,
        "source_sha256": hashes,
        "source_unchanged": True,
        "elapsed_seconds_including_oracles": round(time.monotonic() - started, 6),
        "unavailable_metrics": [
            "native ANN recall",
            "native index dead entries/rebuilds",
            "WAL bytes",
            "physical retained pages",
        ],
        "results": results,
        "custody": custody,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--two-slots", action="store_true")
    args = parser.parse_args()
    report = run_two_slots() if args.two_slots else run()
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
