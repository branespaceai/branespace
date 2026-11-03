"""Private schedule consumers require the complete exact acquisition selector."""

import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

from branespace.app.services.agents.scheduling.storage import PrivateSchedules
from branespace.kernel.domain.agents.scheduling.collections import (
    ScheduleCollectionFacts,
    ScheduleCollectionRequest,
)
from branespace.kernel.domain.agents.scheduling.records import ScheduleConflict
from branespace.kernel.domain.governance.identity import PrincipalScope


class PrivateScheduleCollectionTests(unittest.TestCase):
    def test_full_private_selector_must_match_the_detached_acquisition(self):
        principal = PrincipalScope(str(uuid4()), str(uuid4()))
        request = ScheduleCollectionRequest(principal, "2026-10-31T10:00:00Z", 0)
        adapter = Mock()
        private = PrivateSchedules(
            SimpleNamespace(session=SimpleNamespace(schedules=adapter), principal_scope=principal)
        )
        for substituted in (
            replace(request, principal=PrincipalScope(str(uuid4()), str(uuid4()))),
            replace(request, due_at=None),
            replace(request, occurrence_limit=20),
        ):
            with self.subTest(selector=substituted):
                adapter.read_collection.return_value = ScheduleCollectionFacts(
                    substituted, (), None
                )
                with self.assertRaises(ScheduleConflict):
                    private.read_collection(due_at=request.due_at, occurrence_limit=0)
        expected = ScheduleCollectionFacts(request, (), None)
        adapter.read_collection.return_value = expected
        self.assertIs(private.read_collection(due_at=request.due_at, occurrence_limit=0), expected)
        adapter.read_collection.assert_called_with(request)
