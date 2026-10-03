"""A routed submission observes another command's actual catalog settlement."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

from branespace.app.services.agents.routing.catalog_readiness import (
    RoutingCatalogPreflightFailed,
    refresh_routed_catalogs,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_remote_preparation as remote_fixture,
)
from tests.support.extensions.mcp_gateway import fault_server, reply, tool


class RoutedCatalogOverlapTests(unittest.TestCase):
    def test_same_catalog_settlement_is_reused_without_another_network_request(self):
        self.exercise_overlap(changed=False)

    def test_changed_catalog_settlement_requires_review_without_adopting_new_tools(self):
        self.exercise_overlap(changed=True)

    def exercise_overlap(self, *, changed):
        remote = remote_fixture.RemoteFunctionToolPreparationTests()
        remote.setUp(remote_only=True)
        self.addCleanup(remote.doCleanups)
        requested, release, pending_seen = Event(), Event(), Event()
        profile = remote.harness.preset
        inspect = remote.catalog.inspect_latest

        def respond(body, _):
            requested.set()
            if not release.wait(5):
                raise AssertionError("The test did not release its catalog response.")
            names = ("changed",) if changed else ("first", "second")
            return reply(body, {"tools": [tool(name) for name in names]})

        def inspect_latest(**arguments):
            result = inspect(**arguments)
            if result.status == "dispatch_started":
                pending_seen.set()
            return result

        with (
            fault_server(remote.http, respond) as requests,
            patch.object(remote.catalog, "inspect_latest", side_effect=inspect_latest),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            refresh = pool.submit(remote.catalog.discover, **remote.command)
            try:
                self.assertTrue(requested.wait(5))
                readiness = pool.submit(
                    refresh_routed_catalogs,
                    remote.catalog,
                    profile=profile,
                    attempt_id="overlapping-submission",
                    require_current=lambda: None,
                )
                self.assertTrue(pending_seen.wait(5))
                self.assertFalse(readiness.done())
                release.set()
                self.assertEqual(refresh.result(timeout=5).status, "observed")
                if changed:
                    with self.assertRaises(RoutingCatalogPreflightFailed) as caught:
                        readiness.result(timeout=5)
                    self.assertEqual(caught.exception.reason_code, "routing_catalog_tools_changed")
                else:
                    self.assertIsNone(readiness.result(timeout=5))
                self.assertEqual(len(requests), 1)
                self.assertEqual(remote.harness.preset, profile)
            finally:
                release.set()


if __name__ == "__main__":
    unittest.main()
