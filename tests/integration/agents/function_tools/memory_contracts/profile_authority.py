"""Memory profile authority and revision checks at the model boundary."""

from unittest.mock import patch


class MemoryProfileAuthorityChecks:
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
