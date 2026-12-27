from __future__ import annotations

import unittest

from branespace.app.services.extensions.domain_records.dtos import DomainRecordSemanticRow
from branespace.app.services.extensions.domain_records.semantic_authorities import (
    DomainRecordSemanticAuthorityError,
    DomainRecordSemanticAuthorityPartition,
    compose_domain_record_semantic_authorities,
)


class DomainRecordSemanticAuthorityCompositionTests(unittest.TestCase):
    def test_round_robin_prevents_one_authority_from_consuming_the_bound(self) -> None:
        snapshot = compose_domain_record_semantic_authorities(
            (
                _partition("b", 2, (_row("b-new", 90), _row("b-old", 80))),
                _partition("a", 7, (_row("a-new", 900), _row("a-old", 800))),
            ),
            limit=3,
        )

        self.assertEqual(
            tuple(row.record_id for row in snapshot.rows),
            ("a-new", "b-new", "a-old"),
        )
        self.assertTrue(all(row.authority_coordinate_digest for row in snapshot.rows))
        self.assertRegex(snapshot.corpus_watermark or "", r"^sha256:[0-9a-f]{64}$")

    def test_watermark_tracks_revisions_independently_of_authority_order(self) -> None:
        a, b = _partition("a", 1, ()), _partition("b", 2, ())
        baseline = compose_domain_record_semantic_authorities((a, b), limit=3)
        reordered = compose_domain_record_semantic_authorities((b, a), limit=3)
        changed = compose_domain_record_semantic_authorities((a, _partition("b", 3, ())), limit=3)

        self.assertEqual(baseline.corpus_watermark, reordered.corpus_watermark)
        self.assertNotEqual(baseline.corpus_watermark, changed.corpus_watermark)

    def test_one_unavailable_authority_fails_the_combined_snapshot(self) -> None:
        with self.assertRaisesRegex(
            DomainRecordSemanticAuthorityError,
            "one semantic domain-record authority is unavailable",
        ):
            compose_domain_record_semantic_authorities(
                (_partition("a", 1, ()), None),  # type: ignore[arg-type]
                limit=3,
            )

    def test_non_positive_authority_revision_fails_closed(self) -> None:
        with self.assertRaises(DomainRecordSemanticAuthorityError):
            compose_domain_record_semantic_authorities(
                (_partition("a", 0, ()),),
                limit=3,
            )

    def test_brane_id_collisions_fail_closed_in_either_order(self) -> None:
        version = _uuid(3)
        overlap = _uuid(4)
        for message, left, right in (
            ("duplicate stable", _row("same", 3), _row("same", 4, version_brane_id=_uuid(2))),
            (
                "duplicate version",
                _row("first", 3, version_brane_id=version),
                _row("second", 4, version_brane_id=version),
            ),
            ("overlap", _row(overlap, 3), _row("second", 4, version_brane_id=overlap)),
        ):
            a, b = _partition("a", 1, (left,)), _partition("b", 2, (right,))
            for partitions in ((a, b), (b, a)):
                with (
                    self.subTest(collision=message, first=partitions[0].authority_id),
                    self.assertRaisesRegex(DomainRecordSemanticAuthorityError, message),
                ):
                    compose_domain_record_semantic_authorities(partitions, limit=3)


def _partition(
    authority_id: str,
    corpus_revision: int,
    rows: tuple[DomainRecordSemanticRow, ...],
) -> DomainRecordSemanticAuthorityPartition:
    digit = "1" if authority_id == "a" else "2"
    return DomainRecordSemanticAuthorityPartition(
        authority_id=authority_id,
        authority_coordinate_digest="sha256:" + digit * 64,
        corpus_revision=corpus_revision,
        latest_local_event_sequence=0,
        rows=rows,
    )


def _row(
    record_id: str,
    changed: int,
    *,
    version_brane_id: str | None = None,
) -> DomainRecordSemanticRow:
    return DomainRecordSemanticRow(
        declaring_plugin_id="example.records",
        record_type_id="example.record.v1",
        declaration_digest="sha256:" + "3" * 64,
        record_id=record_id,
        revision=1,
        current_version_brane_id=version_brane_id or _uuid(changed),
        content_object_id="sha256:" + "4" * 64,
        label=record_id,
        summary=record_id,
        semantic_text=record_id,
        created_event_sequence=1,
        changed_event_sequence=changed,
        changed_at="2026-08-31T00:00:00.000Z",
    )


def _uuid(number: int) -> str:
    return f"00000000-0000-4000-8000-{number:012d}"


if __name__ == "__main__":
    unittest.main()
