"""A routed submission observes another command's actual catalog settlement."""

import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from threading import Event
from unittest.mock import Mock, patch

from branespace.app.services.agents.routing import catalog_readiness
from branespace.app.services.agents.routing.catalog_readiness import (
    RoutingCatalogPreflightFailed,
    refresh_routed_catalogs,
)
from branespace.app.services.governance.connections.catalog.outcomes import (
    RemoteCatalogDiscoveryBusy,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_remote_preparation as remote_fixture,
)
from tests.support.extensions.mcp_gateway import fault_server, reply, tool


def slow_refresh_clock(wait_started):
    clock = Mock(wraps=time)
    clock.monotonic_ns.side_effect = lambda: (
        time.monotonic_ns() + (14_000_000_000 if wait_started.is_set() else 0)
    )
    return clock


class RoutedCatalogOverlapTests(unittest.TestCase):
    def test_changed_selected_plugin_stops_before_reading_or_refreshing_an_mcp_catalog(self):
        remote = remote_fixture.RemoteFunctionToolPreparationTests()
        self.addCleanup(remote.doCleanups)
        remote.setUp()
        profile = remote.harness.preset
        saved = profile.document.function_tool_bindings
        tool, *others = saved.bindings
        self.assertEqual(tool.payload["source_class"], "typed_capability")
        self.assertTrue(any(item.payload["source_class"] == "remote_mcp" for item in others))
        for field in ("runtime_artifact_revision", "steward_activated_manifest_digest"):
            with self.subTest(field=field):
                old = replace(tool, payload={**tool.payload, field: "sha256:" + "f" * 64})
                document = replace(
                    profile.document, function_tool_bindings=replace(saved, bindings=(old, *others))
                )
                with (
                    patch.object(catalog_readiness, "selected_binding_observations") as read,
                    patch.object(remote.catalog, "discover_command") as discover,
                    self.assertRaises(RoutingCatalogPreflightFailed) as failure,
                ):
                    refresh_routed_catalogs(
                        remote.catalog,
                        profile=replace(profile, document=document),
                        attempt_id="stale-plugin",
                        deadline_ns=time.monotonic_ns() + 10**10,
                        require_current=lambda: None,
                    )
                self.assertEqual(
                    (failure.exception.state, failure.exception.reason_code),
                    ("failed", "routing_catalog_tools_changed"),
                )
                read.assert_not_called()
                discover.assert_not_called()

    def test_expired_catalog_review_uses_the_routing_read_and_waits_for_cleanup(self):
        from branespace.data_layer.common.transactions.connections import StorageVisitCounter

        remote = remote_fixture.RemoteFunctionToolPreparationTests()
        remote.setUp(remote_only=True)
        self.addCleanup(remote.doCleanups)
        catalog, provider = remote.catalog, remote.catalog._provider
        bindings = tuple(remote.harness.preset.document.function_tool_bindings.bindings)
        reviews = catalog._authority._requirements

        @contextmanager
        def stage():
            history = catalog._mounted.loading_result._publication_metadata.history
            with (
                provider.phase_session(readonly=True, expected_history=history) as owner,
                owner.admitted_read() as (session, _),
            ):
                yield session
            if fail_cleanup:
                raise RuntimeError("unconfirmed routing read")

        with patch.object(catalog_readiness, "_fresh", return_value=False):
            fail_cleanup = True
            before = dict(reviews)
            with self.assertRaisesRegex(RuntimeError, "unconfirmed routing read"):
                catalog_readiness._catalog_stage(catalog, bindings, stage, review_provider=provider)
            self.assertEqual(reviews, before)
            fail_cleanup = False
            counter = StorageVisitCounter()
            with counter.capture():
                grouped, pending, (key, review) = catalog_readiness._catalog_stage(
                    catalog, bindings, stage, review_provider=provider
                )
            self.assertFalse(pending)
            self.assertIn(key, grouped)
            self.assertEqual(review.grant_status, "active")
            self.assertIn(review.authority_requirement_id, reviews)
            self.assertEqual(counter.snapshot()["visits"], 1)

    def test_ready_catalog_joins_parent_stage_and_rechecks_next_use(self):
        from branespace.app.services.governance.connections import disable_connection
        from branespace.data_layer.common.transactions.connections import StorageVisitCounter

        remote = remote_fixture.RemoteFunctionToolPreparationTests()
        remote.setUp(remote_only=True)
        self.addCleanup(remote.doCleanups)
        provider = remote.catalog._provider
        stages = []

        @contextmanager
        def read_stage():
            with (
                provider.phase_session(readonly=True) as owner,
                owner.admitted_read() as (session, _history),
            ):
                stages.append(session)
                yield session

        def independent_read():
            raise AssertionError("Warm metadata repeated the parent's read")

        counter = StorageVisitCounter()
        with (
            counter.capture(),
            patch("socket.getaddrinfo", side_effect=AssertionError("Warm readiness made DNS")),
        ):
            refresh_routed_catalogs(
                remote.catalog,
                profile=remote.harness.preset,
                attempt_id="ready-stage",
                deadline_ns=time.monotonic_ns() + 30_000_000_000,
                require_current=independent_read,
                read_stage=read_stage,
            )
        self.assertEqual(counter.snapshot()["visits"], 1)
        self.assertEqual(len(stages), 1)
        disable_connection(
            home=remote.harness.home,
            connection_id=remote.connection.connection_id,
            command_origin="local.cli",
            storage_provider=provider,
        )
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("Changed binding made DNS")),
            self.assertRaises(RoutingCatalogPreflightFailed),
        ):
            refresh_routed_catalogs(
                remote.catalog,
                profile=remote.harness.preset,
                attempt_id="changed-stage",
                deadline_ns=time.monotonic_ns() + 30_000_000_000,
                require_current=independent_read,
                read_stage=read_stage,
            )
        self.assertEqual(len(stages), 2)

    def test_ready_catalog_cannot_escape_failed_stage_cleanup(self):
        remote = remote_fixture.RemoteFunctionToolPreparationTests()
        remote.setUp(remote_only=True)
        self.addCleanup(remote.doCleanups)

        @contextmanager
        def read_stage():
            with (
                remote.catalog._provider.phase_session(readonly=True) as owner,
                owner.admitted_read() as (session, _history),
            ):
                yield session
            raise ValueError("Simulated unconfirmed read cleanup")

        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("Failed cleanup made DNS")),
            self.assertRaises(RoutingCatalogPreflightFailed) as caught,
        ):
            refresh_routed_catalogs(
                remote.catalog,
                profile=remote.harness.preset,
                attempt_id="failed-cleanup",
                deadline_ns=time.monotonic_ns() + 30_000_000_000,
                require_current=lambda: None,
                read_stage=read_stage,
            )
        self.assertEqual(caught.exception.reason_code, "routing_catalog_unavailable")

    def test_refresh_preparation_is_joined_before_a_catalog_operation_exists(self):
        self.exercise_preparation_overlap()

    def test_staged_route_can_join_a_fourteen_second_refresh_before_reservation(self):
        self.exercise_preparation_overlap(staged=True)

    def test_refresh_preparation_join_rechecks_changed_saved_tools(self):
        self.exercise_preparation_overlap(changed=True)

    def test_refresh_preparation_join_preserves_original_cancellation(self):
        self.exercise_preparation_overlap(cancel=True)

    def exercise_preparation_overlap(self, *, changed=False, cancel=False, staged=False):
        remote = remote_fixture.RemoteFunctionToolPreparationTests()
        remote.setUp(remote_only=True)
        self.addCleanup(remote.doCleanups)
        preparing, release, busy_seen = Event(), Event(), Event()
        profile = remote.harness.preset
        selected = profile.document.function_tool_bindings.bindings
        (initial,) = catalog_readiness.selected_binding_observations(remote.catalog, selected)
        cancelled = Event()
        stage_entered = Event()
        wait = RemoteCatalogDiscoveryBusy.wait_for_owner

        def prepare_credentials(*_):
            preparing.set()
            if not release.wait(5):
                raise AssertionError("The test did not release credential preparation.")
            return False

        def wait_for_owner(owner, timeout):
            if not busy_seen.is_set():
                busy_seen.set()
                return False
            return wait(owner, timeout)

        def fresh(observations):
            return all(
                item.readiness_revision != initial.readiness_revision for item in observations
            )

        def current():
            if cancelled.is_set():
                raise RoutingCatalogPreflightFailed("cancelled")

        @contextmanager
        def read_stage():
            stage_entered.set()
            current()
            with (
                remote.catalog._provider.phase_session(readonly=True) as owner,
                owner.admitted_read() as (session, _),
            ):
                yield session

        with (
            patch(
                "branespace.app.services.governance.connections.catalog.discovery."
                "prepare_catalog_credentials",
                side_effect=prepare_credentials,
            ),
            patch.object(RemoteCatalogDiscoveryBusy, "wait_for_owner", wait_for_owner),
            patch.object(catalog_readiness, "time", slow_refresh_clock(busy_seen)),
            patch.object(catalog_readiness, "_fresh", side_effect=fresh),
            fault_server(
                remote.http,
                lambda body, _: reply(
                    body,
                    {
                        "tools": [
                            tool(name)
                            for name in (("changed",) if changed else ("first", "second"))
                        ]
                    },
                ),
            ) as requests,
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            refresh = pool.submit(remote.catalog.discover, **remote.command)
            try:
                self.assertTrue(preparing.wait(5))
                readiness = pool.submit(
                    refresh_routed_catalogs,
                    remote.catalog,
                    profile=profile,
                    attempt_id="overlapping-credential-preparation",
                    require_current=current,
                    deadline_ns=time.monotonic_ns() + 30_000_000_000,
                    read_stage=read_stage if staged else None,
                )
                self.assertTrue(busy_seen.wait(5))
                self.assertFalse(readiness.done())
                self.assertEqual(stage_entered.is_set(), staged)
                if cancel:
                    cancelled.set()
                    with self.assertRaises(RoutingCatalogPreflightFailed) as caught:
                        readiness.result(timeout=5)
                    self.assertEqual(caught.exception.reason_code, "routing_catalog_cancelled")
                    self.assertFalse(refresh.done())
                release.set()
                self.assertEqual(refresh.result(timeout=5).status, "observed")
                if changed:
                    with self.assertRaises(RoutingCatalogPreflightFailed) as caught:
                        readiness.result(timeout=5)
                    self.assertEqual(caught.exception.reason_code, "routing_catalog_tools_changed")
                elif not cancel:
                    self.assertIsNone(readiness.result(timeout=5))
                self.assertEqual(len(requests), 1)
                self.assertEqual(remote.harness.preset, profile)
            finally:
                release.set()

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
            patch.object(catalog_readiness, "time", slow_refresh_clock(pending_seen)),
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
                    deadline_ns=time.monotonic_ns() + 30_000_000_000,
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
