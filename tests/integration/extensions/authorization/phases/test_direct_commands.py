"""Fixed direct writes through the logical selected-storage operation port."""

import unittest
from dataclasses import replace
from uuid import uuid4

from branespace.kernel.ports.substrate.transactions import (
    TransactionScopeError,
)
from branespace.kernel.services.connections.oauth._authorization.direct_commands import (
    ReserveDirectResource,
)

from . import direct_environment_support as test_direct_environment


class ClosedDirectCommandTests(unittest.TestCase):
    setUp = test_direct_environment.DirectEnvironmentTests.setUp

    def command(self):
        return ReserveDirectResource(
            self.base,
            {name: value for name, value in self.reservation.items() if name != "oauth_fences"},
        )

    def test_foreign_environment_cannot_replace_sealed_request(self):
        for environment in (
            replace(self.environment, invocation_id=str(uuid4())),
            replace(self.environment, command_origin="local.http"),
        ):
            with (
                self.subTest(environment=environment),
                self.assertRaises(
                    (TransactionScopeError, ValueError),
                ),
            ):
                self.logical_owner.execute_command(self.command(), environment=environment)
        with self.fixture.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(
                session.direct_resource_invocations.get(self.read_request.invocation_id)
            )

    def test_resource_event_updates_three_projections_in_one_guarded_statement(self):
        from pathlib import Path

        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with meter.enabled(), meter.measure("reserve"):
            reserved = self.logical_owner.execute_command(
                self.command(), environment=self.environment
            )
        writes = [
            call
            for call in meter.calls
            if call["method"] == "execute"
            and not call["driver_internal"]
            and any(site.endswith(":persist_resource_event") for site in call["sites"])
        ]
        self.assertEqual(len(writes), 1)
        self.assertEqual(self.logical_owner.read_current(self.read_request).invocation, reserved)

    def _prompt_domains(self):
        provider = self.fixture.runtime._publication_metadata.storage_provider
        with provider.phase_session(readonly=True) as owner, owner.admitted_read() as (session, _):
            result = {
                kind: session.observe_prompt_reads(dependency=kind)
                for kind in ("history", "catalog", "authorization")
            }
        self.assertTrue(all(value is not None for value in result.values()))
        return result

    def _track_prompt_domains(self):
        provider = self.fixture.runtime._publication_metadata.storage_provider
        for kind in ("history", "catalog", "authorization"):
            self.addCleanup(provider.local_changes.track_prompt_dependency(kind))
        return self._prompt_domains()

    def test_generic_resource_journal_still_invalidates_all_domains(self):
        before = self._track_prompt_domains()
        with self.fixture.reopen().session() as session:
            result = session.direct_resource_invocations.reserve(
                base=self.base,
                reservation=self.reservation,
                require_current=lambda: None,
            )
        after = self._prompt_domains()
        self.assertTrue(all(after[kind] != before[kind] for kind in before))
        self.assertEqual(len(result.events), 1)
