"""Conjunctive model release checks using an actual prepared remote catalog."""

from __future__ import annotations

import os
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.tools.authority.admission import FunctionToolAdmissionError
from tests.integration.agents.function_tools.execution import test_oauth_remote_execution as remote
from tests.integration.agents.function_tools.storage import (
    test_currentness as worker,
)
from tests.integration.agents.function_tools.storage import (
    test_currentness_facts as facts_fixture,
)
from tests.support.extensions.mcp_gateway import reply, tool


class ModelReleaseCurrentnessTests(unittest.TestCase):
    def setUp(self):
        self.fixture = remote.OAuthRemoteToolExecutionTests()
        self.addCleanup(self.fixture.doCleanups)

        def catalog_reply(body, result):
            if "tools" in result:
                result = {"tools": [tool("echo"), *(tool(f"read_{i}") for i in range(1, 4))]}
            return reply(body, result)

        with patch.object(remote, "reply", catalog_reply):
            self.fixture.prepare()
        self.host = self.fixture.f.harness
        self.admission = self.host.admission
        self.sources = tuple(item.digest for item in self.host.bindings.bindings)
        self.assertEqual(len(self.sources), 4)

    def release(self, sources):
        with self.host.run_storage.write("fixture_model_release") as phase:
            self.admission.require_model_release(
                phase=phase,
                scope=phase.scope,
                source_binding_digests=sources,
            )

    def test_shared_checks_run_once_but_every_selected_leaf_is_validated(self):
        for sources in ((), self.sources[:1], self.sources):
            with (
                self.subTest(count=len(sources)),
                patch.object(
                    self.admission,
                    "_require_live_parents",
                    wraps=self.admission._require_live_parents,
                ) as parents,
                patch.object(
                    self.admission, "_require_model", wraps=self.admission._require_model
                ) as model,
                patch.object(
                    self.admission,
                    "_require_grant_facts",
                    wraps=self.admission._require_grant_facts,
                ) as grants,
                patch.object(
                    self.admission,
                    "_read_result_release_boundary",
                    wraps=self.admission._read_result_release_boundary,
                ) as boundary,
            ):
                self.release(sources)
                self.assertEqual(parents.call_count, 1)
                self.assertEqual(model.call_count, 1)
                self.assertEqual(grants.call_count, 2 + 2 * len(sources))
                if sources:
                    self.assertEqual(boundary.call_count, 1)
                    self.assertEqual(boundary.call_args.args[1], sources)
                else:
                    self.assertEqual(boundary.call_count, 0)
        self.assertEqual(self.host.requests(), [])

    def test_later_release_rechecks_selected_leaf_and_agent_use_revocation(self):
        for capability, authority in (
            ("mcp.tool.invoke", self.fixture.f.leaves[-1]),
            ("agent.run.tool_use", self.admission.agent_use_scopes[-1]),
        ):
            with self.subTest(capability=capability):
                self.release(self.sources)
                self.fixture.f.revoke(capability, authority)
                # An unused disabled source cannot block another retained result.
                self.release(self.sources[:1])
                with self.assertRaises(FunctionToolAdmissionError):
                    self.release(self.sources)
                with self.host.transactions.transaction() as scope:
                    self.fixture.f.grant(capability, authority, scope=scope)
                self.release(self.sources)

    def test_model_and_context_grants_are_fresh_even_without_result_sources(self):
        for authority in (self.admission.model_scope, self.admission.context_egress_scope):
            with self.subTest(scope=authority.schema_id):
                self.release(self.sources)
                self.fixture.f.revoke("model.infer", authority)
                for sources in ((), self.sources):
                    with self.assertRaises(FunctionToolAdmissionError):
                        self.release(sources)
                with self.host.transactions.transaction() as scope:
                    self.fixture.f.grant("model.infer", authority, scope=scope)
                self.release(self.sources)

    def test_malformed_sources_and_later_pinned_lineage_mismatch_fail_closed(self):
        for sources in (
            list(self.sources),
            (self.sources[0], self.sources[0]),
            ("sha256:" + "f" * 64,),
            (None,),
            self.sources + (self.sources[0],),
        ):
            with (
                self.subTest(sources_type=type(sources).__name__),
                self.assertRaises(FunctionToolAdmissionError),
            ):
                self.release(sources)
        self.release(self.sources)
        key = self.sources[-1]
        original = self.admission._remote_tools[key]
        self.admission._remote_tools[key] = replace(
            original, _readiness_revision=original._readiness_revision + 1
        )
        try:
            self.release(self.sources[:1])
            with self.assertRaises(FunctionToolAdmissionError):
                self.release(self.sources)
        finally:
            self.admission._remote_tools[key] = original
        self.release(self.sources)


class _RuntimeHandoffContract(worker.SelectedWorkerFixture):
    def check_runtime_handoff(self, *, revoke, change_namespace=False):
        from branespace.app.runtime.agent_worker.session import (
            AgentRunSequentialWorkerUnavailableError,
        )
        from branespace.app.services.agents.runs.sequential.execution.currentness import computer
        from branespace.app.services.extensions.management.lifecycle.commands import (
            activate_plugin,
            enable_plugin,
            install_plugin,
        )
        from branespace.app.services.extensions.runtime.mounted.observations import (
            _RuntimeNamespaceObservation,
        )
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )
        from tests.support.extensions.runtime_loading import write_manifest

        self.arrange()
        invoke, seen = self.bound.invoke_in_move, []
        catalog = self.outer._computer._catalog
        prepare, consume = catalog.inspect_bound_resource, _RuntimeNamespaceObservation.consume
        load, reloads = computer.load_plugin_runtime_providers, []

        def reload_runtime(**values):
            self.assertIsNone(self.storage._phase)
            self.assertFalse(self.storage._observing)
            result = load(**values)
            reloads.append(result)
            return result

        def consume_runtime(observation, **values):
            self.assertIsNone(self.storage._phase)
            self.assertFalse(self.storage._observing)
            meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
            with meter.enabled(), meter.measure("runtime"):
                try:
                    return consume(observation, **values)
                finally:
                    self.assertTrue(meter.report()["valid"])
                    self.assertEqual(meter.report()["calls"], [])
                    seen.append("runtime")

        def prepare_resource(owner, **values):
            self.assertIs(owner, catalog)
            self.assertEqual(seen, ["runtime"])
            self.assertIsNone(self.storage._phase)
            self.assertFalse(self.storage._observing)
            result = prepare(**values)
            seen.append("prepare")
            if revoke:
                self.revoke_model()
            return result

        def probe(**values):
            if change_namespace:
                plugin_id = "fixture.unrelated.publication"
                write_manifest(
                    self.root / plugin_id / "plugin.json", plugin_id=plugin_id, entrypoint=None
                )
                arguments = dict(
                    home=self.home,
                    plugin_id=plugin_id,
                    command_origin="local.cli",
                    storage_provider=self.provider,
                )
                install_plugin(plugin_source_roots=(self.root,), **arguments)
                enable_plugin(**arguments)
                result = activate_plugin(plugin_source_roots=(self.root,), **arguments)
                self.assertTrue(result.activated)
            with self.storage.read("fixture_runtime_handoff") as phase:
                moves = tuple(phase.session.runtime.list_moves_for_run(self.claim.run.id))
                parents = self.moves._parents(phase)
            with (
                patch.object(_RuntimeNamespaceObservation, "consume", consume_runtime),
                patch.object(type(catalog), "inspect_bound_resource", prepare_resource),
                patch.object(computer, "load_plugin_runtime_providers", reload_runtime),
            ):

                def require():
                    self.outer.require_closed_model_currentness(
                        admission=self.admission,
                        moves=moves,
                        parents=parents,
                        model_policy=self.prepared.model_policy,
                        model_round_ordinal=self.moves._calls,
                        sources=(),
                    )

                if revoke:
                    with self.assertRaises(FunctionToolAdmissionError):
                        require()
                    seen.append("denied")
                    raise FunctionToolAdmissionError("fixture callback revoked model authority")
                require()
            return invoke(**values)

        with patch.object(self.bound, "invoke_in_move", probe):
            if revoke:
                with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
                    self.execute()
            else:
                self.execute()
        self.assertEqual(
            seen, ["runtime", "prepare", "denied"] if revoke else ["runtime", "prepare"]
        )
        self.assertEqual(len(self.requests()), 0 if revoke else 1)
        self.assertEqual(len(reloads), int(change_namespace))

    def test_runtime_facts_are_consumed_before_the_actual_computer_callback(self):
        self.check_runtime_handoff(revoke=False)

    def test_computer_callback_revocation_still_blocks_the_model(self):
        self.check_runtime_handoff(revoke=True)

    def test_unrelated_plugin_activation_reloads_namespace_outside_storage(self):
        self.check_runtime_handoff(revoke=False, change_namespace=True)

    def test_resolver_revocation_blocks_model_after_unrelated_plugin_activation(self):
        self.check_runtime_handoff(revoke=True, change_namespace=True)


class SQLiteRuntimeHandoffTests(_RuntimeHandoffContract, unittest.TestCase):
    setUp = worker.SQLiteWorkerCurrentnessTests.setUp
    reopen = worker.SQLiteWorkerCurrentnessTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLRuntimeHandoffTests(_RuntimeHandoffContract, unittest.TestCase):
    setUp = worker.PostgreSQLWorkerCurrentnessTests.setUp
    reopen = worker.PostgreSQLWorkerCurrentnessTests.reopen


class MySQLRuntimeHandoffTests(
    facts_fixture._NativeFactsFixture,
    _RuntimeHandoffContract,
    facts_fixture.MySQLRestoreFixture,
):
    fixture_type = facts_fixture.MySQLRestoreFixture


class OracleRuntimeHandoffTests(
    facts_fixture._NativeFactsFixture,
    _RuntimeHandoffContract,
    facts_fixture.OracleRestoreFixture,
):
    fixture_type = facts_fixture.OracleRestoreFixture


class SQLServerRuntimeHandoffTests(
    facts_fixture._NativeFactsFixture,
    _RuntimeHandoffContract,
    facts_fixture.SQLServerRestoreFixture,
):
    fixture_type = facts_fixture.SQLServerRestoreFixture
