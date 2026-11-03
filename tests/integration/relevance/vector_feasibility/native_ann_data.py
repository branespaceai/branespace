"""Frozen synthetic artifact populations and independent exact ranking oracle."""

import hashlib
import math
import random
import struct
from dataclasses import dataclass

from .artifact_membership import CanonicalReference, prepare

DIMENSIONS, LIMIT, EPOCH, REVISION = 16, 20, 2, 100
SCOPES = (("owner-a", "private-a"), ("owner-b", "private-b"))
CASES = tuple((n, history) for n in (256, 4096) for history in (0, 2048, 32768))


def normalized(values):
    length = math.sqrt(sum(value * value for value in values))
    return struct.pack("<16f", *(value / length for value in values))


def components(payload):
    return struct.unpack("<16f", payload)


def distance(left, right):
    a, b = components(left), components(right)
    return 1 - sum(x * y for x, y in zip(a, b, strict=True)) / math.sqrt(
        sum(x * x for x in a) * sum(y * y for y in b)
    )


QUERIES = tuple(normalized([1, 0, i * 0.005, *([0] * 13)]) for i in range(8))


@dataclass(frozen=True)
class Artifact:
    identity: str
    source: int
    category: str
    payload: bytes
    start: int | None
    end: int | None

    def member(self, epoch):
        return (
            self.start is not None
            and self.start <= epoch
            and (self.end is None or self.end > epoch)
        )


def population(n, historical, scope=SCOPES[0]):
    rng = random.Random(730_2026 + SCOPES.index(scope))
    obsolete = min(n // 2, historical)
    result = []

    def append(source, category, radius, start, end, version):
        direction = [rng.uniform(-1, 1) for _ in range(DIMENSIONS - 1)]
        length = math.sqrt(sum(value * value for value in direction))
        payload = normalized([1, *(radius * value / length for value in direction)])
        reference = CanonicalReference(
            source, version, hashlib.sha256(f"{scope}:{source}:{version}".encode()).hexdigest()
        )
        artifact = prepare(scope, reference, payload)
        result.append(Artifact(artifact.identity, source, category, payload, start, end))

    for source in range(n):
        append(
            source,
            "current",
            0.25 + source * 0.5 / n,
            2 if source < obsolete else 0,
            None,
            "v2" if source < obsolete else "v1",
        )
    for index in range(historical):
        source = index if index < obsolete else n + index
        append(
            source, "obsolete" if index < obsolete else "deleted", 0.001 + index * 1e-8, 0, 2, "v1"
        )
    for category in ("staged", "unknown", "abandoned"):
        for source in range(64):
            append(
                source,
                category,
                0.002 + source * 1e-7,
                None,
                None,
                "v2" if source < obsolete else "v1",
            )
    return tuple(result)


def exact(rows, query, epoch=EPOCH):
    return sorted(
        ((distance(row.payload, query), row.identity) for row in rows if row.member(epoch)),
        key=lambda item: (item[0], item[1]),
    )


def assess(rows, query, identities):
    oracle = exact(rows, query)
    threshold = oracle[LIMIT - 1][0]
    equivalent = {identity for value, identity in oracle if value <= threshold + 1e-7}
    current = {identity for _, identity in oracle}
    return {
        "count": len(identities),
        "unique": len(set(identities)) == len(identities),
        "membership_correct": set(identities) <= current,
        "recall": len(set(identities) & equivalent) / LIMIT,
    }


def failures(measurement, n):
    checks = {
        "result_count": measurement["count"] == LIMIT,
        "unique": measurement["unique"],
        "membership": measurement["membership_correct"],
        "recall": measurement["recall"] >= 0.9,
        "ann_plan": measurement["ann_plan"],
        "candidate_work": measurement["candidate_rows"] is not None
        and measurement["candidate_rows"] <= max(4096, 2 * n),
        "logical_reads": measurement["logical_reads"] is not None
        and measurement["logical_reads"] <= 65536,
        "spill": measurement["spill_bytes"] == 0,
        "payload_bytes": measurement["payload_bytes"] <= 1280,
        "dispatches": measurement["dispatches"] <= 4,
        "payload_identity": measurement["payload_correct"],
    }
    return [name for name, valid in checks.items() if not valid]
