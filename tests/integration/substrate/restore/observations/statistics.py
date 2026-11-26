"""Verify statistics remain bound to the admitted storage history."""

from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


class HistoryStatisticsContract:
    """Verify statistics remain bound to the admitted storage history."""

    def _statistics_observation(self):
        from branespace.kernel.domain.substrate.native_stats import (
            INPUT_TOKENS,
            NativeStatsObservation,
        )

        return NativeStatsObservation(
            str(uuid4()),
            "test.agent",
            "model.infer",
            "test.model",
            "test.provider",
            {INPUT_TOKENS: 7},
        )

    def _statistics_summary(self, repository):
        from branespace.kernel.services.substrate.events.token_usage import token_usage_summary

        return token_usage_summary(repository, days=30, today=datetime.now(UTC).date())

    def _history_head(self, history):
        with self.provider(history).session(readonly=True) as session, session.read_snapshot():
            return session.events.head_sequence()

    def _assert_statistics_unavailable(self, repository, current):
        from branespace.kernel.domain.substrate.native_stats import AgentRunStatsScope

        head = self._history_head(current)
        for operation in (
            lambda: repository.record(self._statistics_observation()),
            lambda: self._statistics_summary(repository),
            lambda: repository.read_agent_runs((AgentRunStatsScope("invocation", "job", "run"),)),
            repository.rebuild,
        ):
            with self.assertRaises(CoreStorageUnavailable):
                operation()
        self.assertEqual(self._history_head(current), head)

    def test_statistics_round_trip_retains_current_history_after_transition(self):
        history = self.publish_next(self.enroll())
        repository = self.statistics_repository(history)
        observation = self._statistics_observation()
        repository.record(observation)
        repository.record(observation)
        expected = self._statistics_summary(repository)
        self.assertEqual(expected.input_tokens, 7)
        self.assertEqual(expected.reported_calls, 1)
        reopened = self.statistics_repository(history)
        reopened.rebuild()
        self.assertEqual(self._statistics_summary(reopened), expected)

    def test_statistics_captured_before_enrollment_reject_late_optional_reporting(self):
        from branespace.kernel.services.substrate.events.native_stats import InvocationNativeStats

        repository = self.statistics_repository()
        observation = self._statistics_observation()
        recorder = InvocationNativeStats(
            repository,
            **{
                key: value
                for key, value in observation.payload.items()
                if key not in {"metrics", "schema_version"}
            },
        )
        recorder.record(observation.metrics)
        current = self.enroll()
        head = self._history_head(current)
        recorder.finish()
        recorder.finish()
        self.assertEqual(self._history_head(current), head)
        self._assert_statistics_unavailable(repository, current)
        self.assertEqual(
            self._statistics_summary(self.statistics_repository(current)).reported_calls, 0
        )

    def test_statistics_pinned_before_transition_cannot_read_or_change_new_history(self):
        history = self.enroll()
        repository = self.statistics_repository(history)
        repository.record(self._statistics_observation())
        current = self.publish_next(history)
        self._assert_statistics_unavailable(repository, current)
        self.assertEqual(
            self._statistics_summary(self.statistics_repository(current)).reported_calls, 1
        )

    def test_statistics_reject_foreign_history_without_disclosure_or_mutation(self):
        current = self.publish_next(self.enroll())
        for foreign in (
            replace(current, history_id=str(uuid4())),
            replace(current, identity=replace(current.identity, store_id=str(uuid4()))),
            replace(current, transition_digest="0" * 64),
        ):
            self._assert_statistics_unavailable(self.statistics_repository(foreign), current)
