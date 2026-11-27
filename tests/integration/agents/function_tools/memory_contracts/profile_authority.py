"""Memory profile authority and revision checks at the model boundary."""

import sys
from contextlib import contextmanager
from types import FunctionType
from unittest.mock import patch

from branespace.app.services.memory.operation_coordination.active_generation import (
    profile_validation,
)
from branespace.data_layer.common.transactions.connections import ConnectionOwner


class MemoryProfileAuthorityChecks:
    def test_memory_authority_reads_one_set_in_its_admitted_phase(self):
        from branespace.app.services.memory.operation_coordination.profiles.pair_currentness import (
            _MemoryProfileCoordinationPairCurrentnessSeal as Pair,
        )

        custody = self.consume()
        provider = type(self.mounted.loading_result._publication_metadata.storage_provider)
        inspect = Pair._inspect_agent_execution_pair_currentness
        acquired = []

        def read_pair(pair, **values):
            session = values.get("storage_session")
            if session is None:
                return inspect(pair, **values)
            store = session.scoped_permissions
            with (
                patch.object(
                    store,
                    "get_current_set_with_event_revisions",
                    wraps=store.get_current_set_with_event_revisions,
                ) as read,
                patch.object(
                    provider, "phase_session", side_effect=AssertionError("nested acquisition")
                ),
            ):
                result = inspect(pair, **values)
            self.assertEqual(read.call_count, 1)
            acquired.append(read.call_args.kwargs["grants"])
            return result

        with (
            patch.object(Pair, "_inspect_agent_execution_pair_currentness", read_pair),
            patch.object(
                provider,
                "memory_pair_authority_facts",
                side_effect=AssertionError("standalone pair read"),
            ),
        ):
            self.assert_published(self.execute(custody))
        self.assertTrue(acquired)
        self.assertTrue(
            all(
                {"memory.recall", "memory.observe"} <= {grant.capability_name for grant in grants}
                for grants in acquired
            )
        )

    def test_shared_runtime_observations_retire_before_real_provider_calls(self):
        custody = self.consume()
        codes = {
            entry.handler.__code__
            for entry in self.mounted.loading_result.provider_handlers
            if type(entry.handler) is FunctionType
        }
        original = ConnectionOwner.lease
        active, leases, calls, violations = [], [], [], []

        @contextmanager
        def leased(owner, *args, **kwargs):
            with original(owner, *args, **kwargs) as lease:
                leases.append(lease)
                active.append(lease)
                try:
                    yield lease
                finally:
                    active.remove(lease)

        previous = sys.getprofile()

        def profile(frame, event, argument):
            if event == "call" and frame.f_code in codes:
                calls.append(frame.f_code.co_name)
                if active:
                    violations.append(frame.f_code.co_name)
            if previous is not None:
                previous(frame, event, argument)

        try:
            sys.setprofile(profile)
            with patch.object(ConnectionOwner, "lease", leased):
                self.assert_published(self.execute(custody))
        finally:
            sys.setprofile(previous)
        self.assertTrue(calls)
        self.assertTrue(leases)
        self.assertFalse(violations)
        self.assertFalse(active)
        self.assertTrue(all(not lease._active for lease in leases))

    def test_profile_lane_authority_shares_facts_without_repreparing_the_lane(self):
        from branespace.app.services.memory.operation_coordination.active_generation import (
            profile_participant_admission,
        )
        from branespace.app.services.memory.operation_coordination.plans import participant_read

        custody = self.consume()
        inspect_lane = profile_participant_admission._inspect_profile_lane_authority
        validation_mixin = profile_validation._MemoryProfileValidationMixin
        validate_lane = validation_mixin._validate_profile_lane_runtime_currentness_after_static
        provider = type(self.provider)
        acquire = provider.memory_participant_facts
        phase_name = (
            "_resource_read_phase" if hasattr(provider, "_resource_read_phase") else "phase_session"
        )
        phase = getattr(provider, phase_name)
        reader_type = type(self.mounted._published_currentness.reader)
        calls = []

        def repeat_validation(owner, **kwargs):
            # Adding pure validators must not add another acquisition.
            for _ in range(3):
                validate_lane(owner, **kwargs)

        def inspect_once(owner, **kwargs):
            requests = []
            session = kwargs.get("storage_session")
            facts_owner = provider if session is None else type(session)
            acquire_facts = acquire if session is None else facts_owner.memory_participant_facts

            def read(selected, request, **options):
                requests.append(request)
                return acquire_facts(selected, request, **options)

            with (
                patch.object(facts_owner, "memory_participant_facts", read),
                patch.object(
                    provider, phase_name, autospec=True, side_effect=phase
                ) as acquisitions,
                patch.object(
                    provider, "session", side_effect=AssertionError("Independent session")
                ),
                patch.object(
                    reader_type, "read", side_effect=AssertionError("Independent runtime read")
                ),
                patch.object(
                    participant_read,
                    "permission_read_session",
                    side_effect=AssertionError("Separate grant acquisition"),
                ),
                patch.object(
                    participant_read._MemoryParticipantRead,
                    "_require_participant",
                    side_effect=AssertionError("Admitted lane was prepared again"),
                ),
                patch.object(
                    profile_validation._MemoryProfileValidationMixin,
                    "_validate_profile_lane_runtime_currentness_after_static",
                    repeat_validation,
                ),
            ):
                result = inspect_lane(owner, **kwargs)
            self.assertEqual(len(requests), 1)
            self.assertEqual(acquisitions.call_count, 1 if session is None else 0)
            calls.append(requests[0].authority.scoped_grants[0].capability_name)
            return result

        with patch.object(
            profile_participant_admission, "_inspect_profile_lane_authority", inspect_once
        ):
            self.assert_published(self.execute(custody))
        self.assertEqual(set(calls), {"memory.recall", "memory.observe"})

    def test_profile_lane_authority_full_read_preserves_admitted_identity_seals(self):
        from branespace.app.services.memory.operation_coordination.active_generation import (
            profile_participant_admission,
        )
        from branespace.app.services.memory.operation_coordination.plans import participant_facts

        custody = self.consume()
        inspect_lane = profile_participant_admission._inspect_profile_lane_authority
        calls = []

        def inspect_full(owner, **kwargs):
            if kwargs.get("storage_session") is not None:
                return inspect_lane(owner, **kwargs)
            # An unavailable retained frontier requires the full selected read;
            # it must validate the existing lane, including Observe's retention seal.
            with patch.object(participant_facts, "_participant_request", return_value=None):
                result = inspect_lane(owner, **kwargs)
            calls.append(result)
            return result

        with patch.object(
            profile_participant_admission, "_inspect_profile_lane_authority", inspect_full
        ):
            self.assert_published(self.execute(custody))
        self.assertTrue(calls)
        self.assertTrue(all(state is None for state in calls))
