"""Canonical recovery checkpoints preserve revision order without invented admissions."""

import copy
import unittest
from dataclasses import asdict, replace
from types import SimpleNamespace
from uuid import uuid4

from branespace.kernel.domain.substrate.storage import (
    CORE_HISTORY_TRANSITION_EVENT,
    CORE_PROVIDER_ADMITTED_EVENT,
    CORE_STORE_EVENT_SOURCE,
    CoreHistoryTransition,
    CoreStorageRecovery,
    CoreStorageRevision,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)
from branespace.kernel.services.runtime.storage_admission import require_provider_admission_chain


class RecoveryAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
        self.first = CoreStorageRevision(self.identity, 1, "b" * 64, "a" * 64)
        self.second = CoreStorageRevision(self.identity, 2, "c" * 64, "d" * 64)
        self.third = CoreStorageRevision(self.identity, 3, "e" * 64, "f" * 64)
        self.migrations = "1" * 64
        self.recovery = CoreStorageRecovery(self.first, self.second, "2" * 64, self.migrations)
        self.transition = CoreHistoryTransition(
            identity=self.identity,
            restore_id=str(uuid4()),
            intent_digest="3" * 64,
            departed_history_id=self.identity.history_id,
            departed_generation=0,
            backup_history_id=self.identity.history_id,
            backup_event_id=str(uuid4()),
            backup_event_sequence=2,
            history_id=str(uuid4()),
            cutover_iat=1,
            backup_digest="4" * 64,
            fingerprint_digest="2" * 64,
            tail_digest="5" * 64,
            review_digest="6" * 64,
            exclusions_digest="7" * 64,
            anchor_id=str(uuid4()),
            anchor_digest="8" * 64,
            recovery=self.recovery,
        )

    def event(self, transition=None, *, sequence=3):
        return SimpleNamespace(
            sequence=sequence,
            event_type=CORE_HISTORY_TRANSITION_EVENT,
            source=CORE_STORE_EVENT_SOURCE,
            actor_id="local.node.operator",
            payload=(transition or self.transition).to_payload(),
        )

    def admission(self, before, after, *, sequence=4):
        return SimpleNamespace(
            sequence=sequence,
            event_type=CORE_PROVIDER_ADMITTED_EVENT,
            source=CORE_STORE_EVENT_SOURCE,
            actor_id="local.node.operator",
            payload={
                **after.to_payload(),
                "previous_binding_digest": before.binding_digest,
                "migration_digest": self.migrations,
            },
        )

    def require(self, events, revision):
        require_provider_admission_chain(
            events,
            initialization_sequence=1,
            revision=revision,
            migration_digest=self.migrations,
        )

    def test_recovery_checkpoint_then_real_later_admission(self):
        self.require([self.event()], self.second)
        self.require([self.event(), self.admission(self.second, self.third)], self.third)
        with self.assertRaises(CoreStorageUnavailable):
            self.require([self.event()], self.first)

    def test_ordinary_history_transition_does_not_change_revision(self):
        ordinary = self.event(replace(self.transition, recovery=None), sequence=4)
        self.require([ordinary], self.first)
        self.require([self.admission(self.first, self.second, sequence=3), ordinary], self.second)
        with self.assertRaises(CoreStorageUnavailable):
            self.require([ordinary], self.second)

    def test_recovery_after_prior_admission_keeps_exact_source(self):
        transition = replace(
            self.transition, recovery=replace(self.recovery, source=self.second, target=self.third)
        )
        prefix = self.admission(self.first, self.second, sequence=3)
        self.require([prefix, self.event(transition, sequence=4)], self.third)
        for field in ("binding_digest", "artifact_digest"):
            with self.subTest(field=field), self.assertRaises(CoreStorageUnavailable):
                wrong = replace(
                    transition,
                    recovery=replace(
                        transition.recovery, source=replace(self.second, **{field: "9" * 64})
                    ),
                )
                self.require([prefix, self.event(wrong, sequence=4)], self.third)

    def test_duplicate_or_reordered_checkpoint_is_rejected(self):
        for events in (
            [self.event(), self.event(sequence=4)],
            [self.admission(self.second, self.third), self.event()],
            [self.event(sequence=1)],
        ):
            with self.subTest(events=events), self.assertRaises(CoreStorageUnavailable):
                self.require(events, self.third)

    def test_recovery_cannot_claim_another_schema_or_event_authority(self):
        wrong = replace(self.transition, recovery=replace(self.recovery, migration_digest="9" * 64))
        with self.assertRaises(CoreStorageUnavailable):
            self.require([self.event(wrong)], self.second)
        for field, value in (
            ("source", "untrusted.plugin"),
            ("actor_id", "untrusted.publisher"),
            ("event_type", "unrelated.event"),
        ):
            event = self.event()
            setattr(event, field, value)
            with self.subTest(field=field), self.assertRaises(CoreStorageUnavailable):
                self.require([event], self.second)

    def test_provenance_roundtrip_is_closed_and_fingerprint_bound(self):
        payload = self.transition.to_payload()
        self.assertEqual(CoreHistoryTransition.from_payload(payload), self.transition)
        self.assertEqual(CoreStorageRecovery.from_payload(asdict(self.recovery)), self.recovery)
        for change in ("unknown_field", "missing_route", "changed_fingerprint", "null_recovery"):
            wrong = copy.deepcopy(payload)
            if change == "unknown_field":
                wrong["recovery"]["extra"] = True
            elif change == "missing_route":
                del wrong["recovery"]["route"]
            elif change == "changed_fingerprint":
                wrong["recovery"]["fingerprint_digest"] = "9" * 64
            else:
                wrong["recovery"] = None
            with self.subTest(change=change), self.assertRaises(CoreStorageUnavailable):
                CoreHistoryTransition.from_payload(wrong)

    def test_same_revision_downgrade_and_foreign_identity_have_no_forward_route(self):
        for source, target in (
            (self.second, self.second),
            (self.second, self.first),
            (
                self.first,
                replace(self.second, identity=replace(self.identity, store_id=str(uuid4()))),
            ),
        ):
            with self.subTest(source=source), self.assertRaises(CoreStorageUnavailable):
                replace(self.recovery, source=source, target=target)

    def schema_plan(self):
        return replace(
            self.recovery,
            route="forward_schema.v1",
            source_migration_digest="9" * 64,
            transformation_digest="a" * 64,
        )

    def test_schema_plan_cannot_enter_canonical_history_until_prepared(self):
        plan = self.schema_plan()
        self.assertFalse(plan.prepared)
        self.assertEqual(plan.plan, plan)
        with self.assertRaises(CoreStorageUnavailable):
            replace(self.transition, recovery=plan)
        for changes in (
            {"prepared_fingerprint_digest": "b" * 64},
            {"prepared_archive_digest": "c" * 64},
            {"prepared_tool_version": "native-v1"},
        ):
            with self.subTest(changes=changes), self.assertRaises(CoreStorageUnavailable):
                replace(plan, **changes)

    def test_prepared_schema_receipt_binds_transformation_and_target_admission(self):
        plan = self.schema_plan()
        complete = replace(
            plan,
            prepared_fingerprint_digest="b" * 64,
            prepared_archive_digest="c" * 64,
            prepared_tool_version="native-v1",
        )
        self.assertTrue(complete.prepared)
        self.assertEqual(complete.plan, plan)
        transition = replace(self.transition, recovery=complete)
        self.assertEqual(CoreHistoryTransition.from_payload(transition.to_payload()), transition)
        self.require([self.event(transition)], self.second)
        with self.assertRaises(CoreStorageUnavailable):
            self.require([self.event(transition)], self.first)
        with self.assertRaises(CoreStorageUnavailable):
            replace(complete, prepared_fingerprint_digest=plan.fingerprint_digest)

    def test_schema_receipt_rejects_mismatched_preceding_schema(self):
        plan = replace(self.schema_plan(), source=self.second, target=self.third)
        complete = replace(
            plan,
            prepared_fingerprint_digest="b" * 64,
            prepared_archive_digest="c" * 64,
            prepared_tool_version="native-v1",
        )
        transition = replace(self.transition, recovery=complete)
        prefix = self.admission(self.first, self.second, sequence=3)
        with self.assertRaises(CoreStorageUnavailable):
            self.require([prefix, self.event(transition, sequence=4)], self.third)
        prefix.payload["migration_digest"] = complete.source_migration_digest
        self.require([prefix, self.event(transition, sequence=4)], self.third)


if __name__ == "__main__":
    unittest.main()
