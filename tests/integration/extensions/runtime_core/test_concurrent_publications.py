"""An observing thread can release its SQL visit while another is validating a publication."""

from concurrent.futures import ThreadPoolExecutor
from unittest import TestCase

from branespace.app.services.extensions.runtime.mounted.observations import (
    observe_runtime_publications,
)
from tests.integration.extensions.runtime_core import test_published_currentness as fixture


class ConcurrentPublicationTests(TestCase):
    def test_older_observation_checks_a_concurrent_revocation_before_release(self):
        fixture.PublishedCurrentnessTests.setUpClass()
        case = fixture.PublishedCurrentnessTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        publication = case.publication()

        def revoke():
            case.disable(fixture._SELECTED)
            with self.assertRaises(ValueError):
                case.require_publication(publication)

        with (
            ThreadPoolExecutor(1) as workers,
            self.assertRaises(ValueError),
            observe_runtime_publications((publication,)) as observation,
        ):
            case.require_publication(publication, observation)
            workers.submit(revoke).result(timeout=3)
            case.require_publication(publication, observation)
