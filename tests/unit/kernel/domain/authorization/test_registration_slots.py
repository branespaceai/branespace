from __future__ import annotations

import unittest
from uuid import uuid4

from branespace.kernel.domain.external_authorizations.registrations import (
    ExternalRegistrationConflict,
    ExternalRegistrationIdentity,
    ExternalRegistrationSlot,
)


def registered(digit="1"):
    return ExternalRegistrationIdentity(str(uuid4()), "sha256:" + digit * 64)


class ExternalRegistrationSlotTests(unittest.TestCase):
    def test_each_publication_atomically_replaces_one_exact_current_record(self):
        empty = ExternalRegistrationSlot("sha256:" + "a" * 64)
        first, second = registered(), registered("2")
        current = empty.publish(expected=empty, replacement=first, supersedes=None)
        replaced = current.publish(expected=current, replacement=second, supersedes=first)
        self.assertEqual((empty.current, current.current, replaced.current), (None, first, second))
        self.assertEqual((empty.revision, current.revision, replaced.revision), (0, 1, 2))
        for expected, supersedes in ((empty, first), (current, None), (current, second)):
            with self.assertRaises(ExternalRegistrationConflict):
                current.publish(expected=expected, replacement=second, supersedes=supersedes)

    def test_retirement_targets_only_current_and_an_empty_slot_retains_its_revision(self):
        empty = ExternalRegistrationSlot("sha256:" + "a" * 64)
        first = registered()
        current = empty.publish(expected=empty, replacement=first, supersedes=None)
        retired = current.retire(expected=current, retiring=first)
        self.assertEqual((retired.current, retired.revision), (None, 2))
        with self.assertRaises(ExternalRegistrationConflict):
            retired.publish(expected=empty, replacement=registered(), supersedes=None)
        self.assertEqual(
            retired.publish(expected=retired, replacement=registered(), supersedes=None).revision, 3
        )
        for slot, expected, target in (
            (empty, empty, first),
            (retired, retired, first),
            (current, current, registered()),
            (current, empty, first),
        ):
            with self.assertRaises(ExternalRegistrationConflict):
                slot.retire(expected=expected, retiring=target)

    def test_independent_slots_cannot_replace_or_retire_each_other(self):
        first = ExternalRegistrationSlot("sha256:" + "a" * 64, 1, registered())
        other = ExternalRegistrationSlot("sha256:" + "b" * 64, 1, registered("2"))
        for expected, supersedes in ((other, first.current), (first, other.current)):
            with self.assertRaises(ExternalRegistrationConflict):
                first.publish(expected=expected, replacement=registered(), supersedes=supersedes)
        with self.assertRaises(ExternalRegistrationConflict):
            first.retire(expected=other, retiring=other.current)
        changed = first.publish(expected=first, replacement=registered(), supersedes=first.current)
        self.assertEqual(other.revision, 1)
        self.assertEqual(changed.revision, 2)

    def test_same_identity_replacement_coercions_and_revision_overflow_reject(self):
        item = registered()
        current = ExternalRegistrationSlot("sha256:" + "a" * 64, 1, item)
        with self.assertRaises(ExternalRegistrationConflict):
            current.publish(
                expected=current,
                replacement=ExternalRegistrationIdentity(
                    item.registration_id, "sha256:" + "2" * 64
                ),
                supersedes=item,
            )
        for revision in (True, -1, "1", 2**63):
            with self.assertRaises(ExternalRegistrationConflict):
                ExternalRegistrationSlot(current.slot_digest, revision, item)
        exhausted = ExternalRegistrationSlot(current.slot_digest, 2**63 - 1, item)
        with self.assertRaises(ExternalRegistrationConflict):
            exhausted.publish(expected=exhausted, replacement=registered(), supersedes=item)
