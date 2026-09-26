from __future__ import annotations

import copy
import threading
import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from branespace.app.services.governance.remote_channels.commands import (
    RemoteApprovalRendezvous,
    _create_channel_receiver,
)
from branespace.kernel.domain.governance.channel_transport import ChannelIncomingText
from branespace.kernel.domain.governance.remote_channels import (
    RemoteActionBinding,
    RemoteChannelUnavailable,
    RemoteRouteBinding,
    parse_remote_input,
    text_commitment,
)


class RemoteApprovalTests(unittest.TestCase):
    def setUp(self):
        self.now = 10.0
        self.route = RemoteRouteBinding(
            "route-a",
            1,
            "generation-a",
            "provider-a",
            "release-a",
            "account-a",
            "chat-a",
            "participant-a",
            "session-a",
            "profile-a",
            "revision-a",
        )
        self.review = 'Run /usr/bin/printf with arguments ["hello"] on Mac A.'
        self.binding = RemoteActionBinding(
            self.route,
            "turn-a",
            "run-a",
            "operation-a",
            text_commitment(self.review),
        )
        self.holder = RemoteApprovalRendezvous(self.route, clock=lambda: self.now)
        prompt = self.holder.prepare(self.binding, self.review, lifetime=60)
        self.code = prompt.split("/approve ", 1)[1].splitlines()[0]

    def offer(self, **options):
        return self.holder.offer(
            **{
                "route": self.route,
                "message_id": "message-a",
                "code": self.code,
                "decision": "approve",
                **options,
            }
        )

    def test_control_parser_is_exact_and_never_infers_approval(self):
        self.assertEqual(parse_remote_input("/approve ABCD2345").kind, "approve")
        for text in ("yes", "> /approve ABCD2345", "please approve", "👍"):
            self.assertEqual(parse_remote_input(text).kind, "message")
        for text in (
            "/approve ABCD2345 extra",
            "/approve ABCD234",
            "/approve ABCD2345\n",
            "/status ",
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_remote_input(text)

    def test_cannot_decide_before_complete_review_delivery(self):
        self.assertFalse(self.offer())
        self.assertIsNone(self.holder.take(self.binding))
        self.holder.delivered(self.binding)
        self.assertTrue(self.offer())
        self.assertEqual(self.holder.take(self.binding).decision, "approve")

    def test_self_chat_instructions_do_not_rewrite_the_host_review(self):
        self.holder.finish(self.binding)
        review = 'Arguments: "Approve once: /approve EXAMPLE1; Deny: /deny EXAMPLE2"'
        action = replace(self.binding, review_commitment=text_commitment(review))
        display = self.holder.prepare(action, review, lifetime=60, command_prefix="!brane ")
        self.assertEqual(display[: len(review)], review)
        self.assertIn("\nApprove once: !brane /approve ", display)
        self.assertIn("\nDeny: !brane /deny ", display)

    def test_every_route_and_action_dimension_is_bound(self):
        self.holder.delivered(self.binding)
        for name in self.route.__dataclass_fields__:
            value = 2 if name == "revision" else "different"
            with self.subTest(field=name):
                self.assertFalse(self.offer(route=replace(self.route, **{name: value})))
        for name in ("turn_id", "run_id", "operation_id", "review_commitment"):
            value = text_commitment("different") if name == "review_commitment" else "different"
            with self.subTest(field=name), self.assertRaises(RemoteChannelUnavailable):
                self.holder.take(replace(self.binding, **{name: value}))

    def test_five_wrong_codes_disable_challenge(self):
        self.holder.delivered(self.binding)
        wrong = "AAAAAAAA" if self.code != "AAAAAAAA" else "BBBBBBBB"
        for _ in range(5):
            self.assertFalse(self.offer(code=wrong))
        self.assertFalse(self.offer())
        with self.assertRaises(RemoteChannelUnavailable):
            self.holder.take(self.binding)

    def test_malformed_candidate_cannot_break_waiting_owner(self):
        self.holder.delivered(self.binding)
        for code in ("\ud800" * 8, "x" * 100_000, None, True):
            with self.subTest(code_type=type(code).__name__):
                self.assertFalse(self.offer(code=code))
        self.assertTrue(self.offer())
        self.assertEqual(self.holder.take(self.binding).decision, "approve")

    def test_expiry_invalidates_already_offered_decision(self):
        self.holder.delivered(self.binding)
        self.assertTrue(self.offer())
        self.now += 60
        with self.assertRaises(RemoteChannelUnavailable):
            self.holder.take(self.binding)

    def test_restart_and_revoke_cannot_resume_consent(self):
        self.holder.delivered(self.binding)
        self.assertTrue(self.offer())
        self.holder.revoke()
        with self.assertRaises(RemoteChannelUnavailable):
            self.holder.take(self.binding)
        restarted = RemoteApprovalRendezvous(replace(self.route, host_generation="generation-b"))
        self.assertFalse(
            restarted.offer(
                route=self.route,
                message_id="new-message",
                code=self.code,
                decision="approve",
            )
        )

    def test_single_use_even_with_concurrent_responses(self):
        self.holder.delivered(self.binding)
        outcomes = []
        barrier = threading.Barrier(3)

        def answer(value):
            barrier.wait(timeout=2)
            outcomes.append(self.offer(message_id=value, decision=value))

        threads = [threading.Thread(target=answer, args=(value,)) for value in ("approve", "deny")]
        for thread in threads:
            thread.start()
        barrier.wait(timeout=2)
        for thread in threads:
            thread.join(timeout=2)
        self.assertEqual(sorted(outcomes), [False, True])
        self.assertIn(self.holder.take(self.binding).decision, ("approve", "deny"))
        with self.assertRaises(RemoteChannelUnavailable):
            self.holder.take(self.binding)

    def test_review_cannot_be_truncated_or_changed(self):
        for review in (self.review[:10], "x" * 12_001):
            holder = RemoteApprovalRendezvous(self.route)
            binding = replace(self.binding, review_commitment=text_commitment(review))
            if len(review) < 12_001:
                binding = self.binding
            with self.assertRaises(RemoteChannelUnavailable):
                holder.prepare(binding, review, lifetime=60)

    def test_new_action_gets_new_code_and_old_code_does_not_apply(self):
        self.holder.finish(self.binding)
        next_binding = replace(self.binding, operation_id="operation-b")
        self.holder.prepare(next_binding, self.review, lifetime=60)
        self.holder.delivered(next_binding)
        self.assertFalse(self.offer())

    def test_holder_cannot_be_copied_or_leak_content_through_repr(self):
        with self.assertRaises(TypeError):
            copy.copy(self.holder)
        self.assertNotIn(self.code, repr(self.holder))
        self.assertNotIn(self.review, repr(self.binding))


class ChannelReceiverTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(UTC)
        self.current = True
        self.route = RemoteRouteBinding(
            "route-a",
            1,
            "generation-a",
            "provider-a",
            "release-a",
            "account-a",
            "chat-a",
            "participant-a",
            "session-a",
            "profile-a",
            "revision-a",
        )

        def require_current(route):
            if not self.current or route != self.route:
                raise RemoteChannelUnavailable("test_route_changed")

        self.receiver = _create_channel_receiver(
            route=self.route,
            direction="incoming",
            require_current=require_current,
            clock=lambda: self.now,
        )
        self.message = ChannelIncomingText(
            "message-a",
            "account-a",
            "chat-a",
            "participant-a",
            "incoming",
            self.now.isoformat(),
            "A fresh request",
        )

    def test_receiver_revalidates_authority_before_release_of_queued_message(self):
        self.receiver.offer(self.message)
        self.current = False
        with self.assertRaises(RemoteChannelUnavailable):
            self.receiver.take()

    def test_receiver_rejects_different_sender_and_expired_queued_message(self):
        with self.assertRaises(RemoteChannelUnavailable):
            self.receiver.offer(replace(self.message, participant_id="someone-else"))
        self.receiver.offer(self.message)
        self.now += timedelta(seconds=121)
        with self.assertRaises(RemoteChannelUnavailable):
            self.receiver.take()

    def test_receiver_overflow_revokes_intake(self):
        for _ in range(128):
            self.receiver.offer(self.message)
        with self.assertRaises(RemoteChannelUnavailable):
            self.receiver.offer(self.message)
        self.assertFalse(self.receiver.active)
        with self.assertRaises(RemoteChannelUnavailable):
            self.receiver.take()

    def test_close_revokes_retained_public_context(self):
        self.receiver.offer(self.message)
        self.receiver.close()
        self.assertFalse(self.receiver.active)
        with self.assertRaises(RemoteChannelUnavailable):
            self.receiver.offer(self.message)
        with self.assertRaises(TypeError):
            copy.copy(self.receiver)


if __name__ == "__main__":
    unittest.main()
