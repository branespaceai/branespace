"""Real mounted native candidates and one-use HTTP compatibility checks.

Only provider I/O is a deterministic local fixture. Lifecycle, exact runtime,
contracts, command admission, canonical receipts and option readback are real.
"""

from __future__ import annotations

import asyncio
import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from threading import Event
from time import monotonic
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.onboarding.composition import AppOnboardingReader
from branespace.app.server.features.operational_status.composition import AppOperationalEndpoint
from branespace.app.services.agents.runs.sequential.callbacks.native.preparation import (
    NativeToolCompatibilityReviewRequired,
    prepare_sequential_native_tool,
)
from branespace.app.services.agents.tools.native.check_scope import (
    native_tool_check_route,
    native_tool_check_scope,
)
from branespace.app.services.agents.tools.native.provider_options import (
    resolve_agent_tool_provider_option,
    select_agent_tool_provider_route,
)
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    disable_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.governance.connections.lifecycle.commands import (
    create_connection,
    set_global_default_connection,
)
from branespace.app.services.governance.connections.lifecycle.queries import (
    resolve_global_default_connection,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.scoped_permissions import (
    scoped_authority_scope_digest,
)
from tests.integration.onboarding.test_http_onboarding import _app
from tests.integration.substrate.status import test_selected_notifications as native
from tests.support.extensions.native_tool_provider import (
    CATALOG,
    CONNECTION,
    MODEL,
    PLUGIN,
    PRIVATE_OUTPUT,
    NativeToolProviderFixture,
)

API = "/api/v1/onboarding/native-tool-options"
HEADERS = {"Authorization": "Bearer test"}


class NativeToolCompatibilityHttpTests(NativeToolProviderFixture, unittest.TestCase):
    def close(self):
        self.release.touch()
        if self.client is not None:
            self.client.close()
            self.client = None
        if self.reader is not None:
            self.reader.close()
            self.reader = None
        if self.mounted is not None:
            asyncio.run(self.mounted.stop())
            self.mounted = None

    def restart(self):
        self.close()
        runtime = load_plugin_runtime_providers(
            home=self.home, plugin_source_roots=(self.root,), storage_provider=self.provider
        )
        self.assertEqual(
            {item.plugin_id: item.state for item in runtime.plugin_results}[PLUGIN], "loaded"
        )
        self.mounted = mount_plugin_runtime(
            home=self.home, source_roots=(self.root,), loading_result=runtime
        )
        self.reader = AppOnboardingReader(
            app_home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=self.mounted,
            storage_context=self.onboarding_context(),
        )
        self.client = TestClient(_app(self.reader))

    def candidates(self):
        response = self.client.post(API + "/query", headers=HEADERS, json={})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        return response.json()["options"]

    def request(self, *, capability="web.search", operation_id=None, model_id=None):
        option = next(
            item
            for item in self.candidates()
            if item["capability_name"] == capability
            and (model_id is None or item["model_id"] == model_id)
        )
        return {
            key: option[key]
            for key in ("capability_name", "provider_id", "provider_plugin_id", "model_id")
        } | {
            "operation_id": operation_id or str(uuid4()),
            "expected_scope_digest": option["check_scope_digest"],
            "allow_billable_check": True,
        }

    def check(self, request):
        response = self.client.post(API + "/check", headers=HEADERS, json=request)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn(PRIVATE_OUTPUT, response.text)
        return response.json()["state"]

    def test_tool_suggestions_are_account_scoped_and_only_a_check_confirms_support(self):
        other = "another-account-model"
        self.configure(models=(MODEL, other))
        headers = HEADERS | {"Accept": "application/json; profile=tool-model-evidence"}

        def options():
            response = self.client.post(API + "/query", headers=headers, json={})
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()["options"]

        initial = options()
        self.assertTrue(all(item["catalog_provider_id"] == CATALOG for item in initial))
        self.assertTrue(all(item["compatibility"] == "unverified" for item in initial))
        self.assertEqual(
            {item["evidence"] for item in initial if item["model_id"] == MODEL}, {"suggested"}
        )
        self.assertEqual(
            {item["evidence"] for item in initial if item["model_id"] == other}, {"account"}
        )
        self.assertFalse(self.paid_calls())
        self.assertEqual(self.check(self.request(model_id=MODEL)), "supported")
        refreshed = options()
        first = next(item for item in refreshed if item["capability_name"] == "web.search")
        self.assertEqual(
            (first["model_id"], first["compatibility"], first["evidence"]),
            (MODEL, "supported", "checked"),
        )
        image_options = [item for item in refreshed if item["capability_name"] == "image.generate"]
        self.assertTrue(all(item["compatibility"] == "unverified" for item in image_options))
        self.assertEqual(len(self.paid_calls()), 1)
        self.assertTrue(all("evidence" not in item for item in self.candidates()))

    def test_catalog_change_rejects_continuation_instead_of_skipping_model(self):
        self.pagination_fixture()
        first = self.client.post(API + "/query", headers=HEADERS, json={}).json()
        # Removing an earlier model would shift the later provider onto page one.
        self.configure(models=tuple(f"model-{index:03}" for index in range(255)))
        stale = self.client.post(
            API + "/query", headers=HEADERS, json={"cursor": first["next_cursor"]}
        )
        self.assertEqual(stale.status_code, 503)
        refreshed = self.client.post(API + "/query", headers=HEADERS, json={})
        self.assertEqual(refreshed.status_code, 200, refreshed.text)
        self.assertNotEqual(refreshed.json()["catalog_digest"], first["catalog_digest"])
        self.assertIsNone(refreshed.json()["next_cursor"])
        self.assertEqual(self.paid_calls(), [])

    def test_invalid_catalog_cursor_never_reaches_provider(self):
        for cursor in ("bad", "sha256:" + "a" * 64 + ":1", "sha256:" + "a" * 64 + ":2147483648"):
            response = self.client.post(API + "/query", headers=HEADERS, json={"cursor": cursor})
            self.assertEqual(response.status_code, 422, response.text)
        self.assertFalse(self.catalog_calls.exists())
        self.assertEqual(self.paid_calls(), [])

    def test_connectionless_legacy_options_remain_visible_without_catalog_io(self):
        from branespace.app.services.extensions.runtime.facets.agent_tool_facets import (
            AgentToolProviderOption,
        )

        def legacy_route(**arguments):
            route = select_agent_tool_provider_route(**arguments)
            return replace(
                route,
                authority=replace(route.authority, connection_type_id=None),
                resolver=replace(route.resolver, catalog_provider_id=None),
            )

        module = "branespace.app.services.agents.tools.native.discovery."
        with (
            patch(module + "select_agent_tool_provider_route", side_effect=legacy_route),
            patch(
                module + "read_agent_tool_candidates",
                return_value=(AgentToolProviderOption(MODEL, "available"),),
            ),
            patch(module + "account_models", side_effect=AssertionError("No legacy catalog")),
        ):
            response = self.client.post(API + "/query", headers=HEADERS, json={})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIsNone(response.json()["next_cursor"])
        self.assertEqual(len(response.json()["options"]), 2)
        self.assertTrue(
            all(item["compatibility"] == "supported" for item in response.json()["options"])
        )
        self.assertTrue(
            all(item["check_scope_digest"] is None for item in response.json()["options"])
        )
        self.assertFalse(self.catalog_calls.exists())
        self.assertEqual(self.paid_calls(), [])

    def resolve(self, capability="web.search"):
        return resolve_agent_tool_provider_option(
            home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=self.mounted,
            capability_name=capability,
            provider_id=PLUGIN + "." + capability.replace(".", "_"),
            provider_plugin_id=PLUGIN,
            model_id=MODEL,
        )

    def prepare_native(self, capability="web.search", **overrides):
        return prepare_sequential_native_tool(
            **{
                "home": self.home,
                "plugin_source_roots": (self.root,),
                "mounted_runtime": self.mounted,
                "capability_name": capability,
                "provider_id": PLUGIN + "." + capability.replace(".", "_"),
                "provider_plugin_id": PLUGIN,
                "model_id": MODEL,
            }
            | overrides
        )

    def activate_new_release(self):
        source = self.root / PLUGIN / "runtime.py"
        source.write_text(source.read_text() + "\n# New prepared release.\n")
        manifest_path = self.root / PLUGIN / "plugin.json"
        manifest = json.loads(manifest_path.read_text())
        manifest_path.write_text(json.dumps(dict(manifest, version="0.1.1")))
        for command in (disable_plugin, install_plugin, enable_plugin, activate_plugin):
            result = command(
                home=self.home,
                storage_provider=self.provider,
                plugin_id=PLUGIN,
                plugin_source_roots=(self.root,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
        self.assertTrue(result.activated, result)

    def test_saved_native_selection_requires_review_after_upgrade_without_automatic_probe(self):
        capabilities = ("web.search", "image.generate")
        for capability in capabilities:
            self.assertEqual(self.check(self.request(capability=capability)), "supported")
            self.assertIsNotNone(self.prepare_native(capability))
        self.activate_new_release()
        self.restart()
        for capability in capabilities:
            with self.subTest(capability=capability):
                option_count = len(self.option_calls.read_text().splitlines())
                catalog_count = len(self.catalog_calls.read_text().splitlines())
                paid_count = len(self.paid_calls())
                with self.assertRaises(NativeToolCompatibilityReviewRequired):
                    self.prepare_native(capability)
                self.assertEqual(len(self.option_calls.read_text().splitlines()), option_count + 1)
                self.assertEqual(len(self.catalog_calls.read_text().splitlines()), catalog_count)
                self.assertEqual(len(self.paid_calls()), paid_count)
                self.assertIsNone(self.resolve(capability))
                self.assertEqual(self.check(self.request(capability=capability)), "supported")
                self.assertIsNotNone(self.prepare_native(capability))
                self.assertEqual(len(self.paid_calls()), paid_count + 1)

    def test_exact_saved_model_review_reads_only_current_local_evidence(self):
        request = self.request()
        selected = {
            key: request[key]
            for key in ("capability_name", "provider_id", "provider_plugin_id", "model_id")
        }

        def review():
            calls_before = self.catalog_calls.read_bytes(), self.paid_calls()
            response = self.client.post(
                API + "/query", headers=HEADERS, json={"selections": [selected]}
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual((self.catalog_calls.read_bytes(), self.paid_calls()), calls_before)
            self.assertIsNone(response.json()["next_cursor"])
            (option,) = response.json()["options"]
            self.assertEqual({key: option[key] for key in selected}, selected)
            return option

        before = review()
        self.assertEqual(before["compatibility"], "unverified")
        self.assertEqual(before["check_scope_digest"], request["expected_scope_digest"])
        self.assertEqual(self.check(request), "supported")
        self.assertEqual(review()["compatibility"], "supported")
        self.activate_new_release()
        self.restart()
        after = review()
        self.assertEqual(after["compatibility"], "unverified")
        self.assertNotEqual(before["check_scope_digest"], after["check_scope_digest"])
        duplicate = self.client.post(
            API + "/query", headers=HEADERS, json={"selections": [selected, selected]}
        )
        self.assertEqual(duplicate.status_code, 422)

    @contextmanager
    def receipt_transaction_fault(self, *, operation="reserve", after_commit=False):
        """Interrupt one receipt transition around the real native transaction."""
        provider_type = type(self.provider)
        original_session = provider_type.session

        @contextmanager
        def faulty_session(provider, **arguments):
            with original_session(provider, **arguments) as session:
                if arguments.get("readonly"):
                    yield session
                    return
                original_transaction = session.transaction
                original_operation = getattr(session.native_tool_checks, operation)
                attempted = False

                def write(*args, **kwargs):
                    nonlocal attempted
                    result = original_operation(*args, **kwargs)
                    attempted = True
                    if not after_commit:
                        raise RuntimeError("synthetic interruption before commit")
                    return result

                @contextmanager
                def transaction():
                    with original_transaction() as scope:
                        yield scope
                    if attempted:
                        raise RuntimeError("synthetic lost commit acknowledgement")

                with (
                    patch.object(session.native_tool_checks, operation, side_effect=write),
                    patch.object(session, "transaction", transaction),
                ):
                    yield session

        with patch.object(provider_type, "session", faulty_session):
            yield

    def test_failed_reservation_transaction_leaves_no_partial_receipt_or_effect(self):
        request = self.request()
        with self.receipt_transaction_fault():
            self.assertEqual(self.check(request), "outcome_unknown")
        self.assertEqual(self.paid_calls(), [])
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.native_tool_checks.get(request["operation_id"]))
            self.assertIsNone(session.branes.get_brane(request["operation_id"]))

    def test_foreign_runtime_history_cannot_disclose_a_completed_check_or_discover(self):
        request = self.request()
        self.assertEqual(self.check(request), "supported")
        runtime = self.mounted.loading_result
        publication = runtime._publication_metadata
        foreign_history = replace(
            publication.history,
            identity=replace(publication.history.identity, store_id=str(uuid4())),
        )
        foreign_runtime = replace(
            runtime, _publication_metadata=replace(publication, history=foreign_history)
        )
        before = self.catalog_calls.read_text()
        with patch.object(self.mounted, "loading_result_for_host", return_value=foreign_runtime):
            self.assertEqual(self.check(request), "unavailable")
            response = self.client.post(API + "/query", headers=HEADERS, json={})
            self.assertEqual(response.status_code, 503)
        self.assertEqual(self.catalog_calls.read_text(), before)
        self.assertEqual(len(self.paid_calls()), 1)

    def test_concurrent_duplicate_and_restart_pending_never_repeat_paid_handler(self):
        request = self.request()
        self.configure("blocked")
        self.release.unlink(missing_ok=True)
        with ThreadPoolExecutor(2) as pool:
            future = pool.submit(self.check, request)
            try:
                deadline = monotonic() + 3
                while not self.paid_calls() and monotonic() < deadline:
                    Event().wait(0.01)
                self.assertEqual(len(self.paid_calls()), 1)
                self.assertEqual(self.check(request), "outcome_unknown")
            finally:
                self.release.touch()
            self.assertEqual(future.result(timeout=3), "supported")
        self.assertEqual(len(self.paid_calls()), 1)
        pending = self.request()
        runtime = self.mounted.loading_result
        route = select_agent_tool_provider_route(
            app_home=self.home,
            source_roots=(self.root,),
            runtime=runtime,
            capability_name="web.search",
            provider_id=pending["provider_id"],
            provider_plugin_id=PLUGIN,
        )
        scope = native_tool_check_scope(
            native_tool_check_route(
                storage_provider=self.provider,
                app_home=self.home,
                plugin_source_roots=(self.root,),
                resolved=route,
            ),
            MODEL,
        )
        self.assertEqual(scoped_authority_scope_digest(scope), pending["expected_scope_digest"])
        with self.provider.session() as session, session.transaction() as transaction_scope:
            consumed, _ = session.native_tool_checks.reserve(
                pending["operation_id"], scope, transaction_scope=transaction_scope
            )
        self.assertTrue(consumed)
        self.restart()
        self.assertEqual(self.check(pending), "outcome_unknown")
        self.assertEqual(len(self.paid_calls()), 1)

    def operational_status(self):
        return AppOperationalEndpoint(
            app_home=self.home,
            storage_provider=self.provider,
            mounted_runtime=self.mounted,
        )

    @contextmanager
    def previous_check_reporting(self, *, grouped=False, caller=None, missing_receipt=False):
        """Emit the historical host keys through the real invocation reporter."""
        from branespace.app.services.agents.tools.native import compatibility_checks
        from branespace.app.services.operational_failures.fallback import _capture_invocation

        membrane = compatibility_checks._invoke_provider_handler_membrane

        def earlier_membrane(**arguments):
            envelope = arguments["request_envelope"]
            with self.provider.session(readonly=True) as session, session.read_snapshot():
                history = session.history.require_current(session.admitted_history)
                digest = session.native_tool_checks.get(envelope.invocation_id)["scope_digest"]
            if caller:
                envelope = replace(envelope, caller_plugin_id=caller)
            if missing_receipt:
                envelope = replace(envelope, invocation_id=str(uuid4()))
            arguments["_operational_result_reporter"] = _capture_invocation(
                self.home,
                envelope,
                arguments["bound_connection_type_id"],
                storage_provider=self.provider,
                expected_history=history,
                operation_scope_digest=digest if grouped else None,
                resolvable_diagnostics=frozenset({"resource_unavailable"}),
                invalid_response_is_unknown=grouped,
            )
            return membrane(**arguments)

        with patch.object(
            compatibility_checks, "_invoke_provider_handler_membrane", earlier_membrane
        ):
            yield

    def test_startup_preserves_real_calls_unmatched_receipts_and_unknown_effects(self):
        endpoint = self.operational_status()
        self.configure("resource_unavailable")
        # The same provider, model and tool can also occur in a Run. Even a matching
        # check UUID cannot substitute for exact operator provenance.
        for params in ({"caller": "fixture.agent"}, {"missing_receipt": True}, {}):
            with self.previous_check_reporting(**params):
                self.assertEqual(
                    self.check(self.request(capability="image.generate")), "not_confirmed"
                )
        self.configure("timeout")
        for _ in range(2):
            self.assertEqual(
                self.check(self.request(capability="image.generate")), "outcome_unknown"
            )
        self.assertEqual(endpoint.status()["unresolved_count"], 5)
        self.configure()
        self.assertEqual(self.check(self.request(capability="image.generate")), "supported")
        after = self.operational_status().status()["failures"]
        self.assertEqual(len(after), 4)
        self.assertEqual(sum(r["title"] == "Operation unavailable" for r in after), 2)
        self.assertEqual(sum(r["status"] == "outcome_unknown" for r in after), 2)
        self.assertEqual(len(self.paid_calls()), 6)

    def test_lost_acknowledgement_preserves_the_receipt_and_never_repeats_the_check(self):
        self.configure("resource_unavailable")
        endpoint = self.operational_status()
        request = self.request()
        with self.receipt_transaction_fault(operation="settle", after_commit=True):
            self.assertEqual(self.check(request), "outcome_unknown")
        self.assertEqual(self.check(request), "not_confirmed")
        self.assertEqual(endpoint.status()["unresolved_count"], 0)
        self.assertEqual(self.operational_status().status()["unresolved_count"], 0)
        self.assertEqual(len(self.paid_calls()), 1)

    def test_unsettled_rejection_remains_visible_without_a_terminal_receipt(self):
        self.configure("resource_unavailable")
        endpoint = self.operational_status()
        request = self.request()
        with self.receipt_transaction_fault(operation="settle"):
            self.assertEqual(self.check(request), "outcome_unknown")
        self.assertEqual(endpoint.status()["unresolved_count"], 1)
        self.assertEqual(self.operational_status().status()["unresolved_count"], 1)
        self.assertEqual(self.check(request), "outcome_unknown")
        self.assertEqual(len(self.paid_calls()), 1)

    def test_startup_clearance_cannot_supersede_a_newer_observation(self):
        from branespace.kernel.domain.substrate.operational_failures import FailureEvidence
        from branespace.kernel.services.status.operational import OperationalFailureService

        self.configure("resource_unavailable")
        with self.previous_check_reporting(grouped=True):
            self.assertEqual(self.check(self.request()), "not_confirmed")
        resolve = OperationalFailureService.resolve_failure

        def interleave(service, **arguments):
            current = service.get_failure(arguments["failure_id"])
            evidence = (FailureEvidence("object", f"capability-invocation:{uuid4()}"),)
            later = replace(current.observation, evidence=evidence)
            service.observe_failure(later, scope=arguments["scope"])
            return resolve(service, **arguments)

        with patch.object(OperationalFailureService, "resolve_failure", interleave):
            current = self.operational_status()
        [row] = current.status()["failures"]
        self.assertEqual(row["revision"], 2)
        self.assertEqual(self.operational_status().status()["unresolved_count"], 1)
        self.assertEqual(len(self.paid_calls()), 1)

    def test_status_withholds_path_like_model_names_and_provider_output(self):
        model = "/private/example/model"
        self.configure("timeout", models=(model,))
        self.assertEqual(
            self.check(self.request(capability="image.generate", model_id=model)), "outcome_unknown"
        )
        endpoint = self.operational_status()
        [row] = endpoint.status()["failures"]
        self.assertEqual(row["title"], "Image generation compatibility check")
        self.assertEqual(row["scope_label"], "Selected model")
        public = json.dumps([row, endpoint.history(failure_id=row["id"])])
        for private in (model, PRIVATE_OUTPUT, self.connection_id):
            self.assertNotIn(private, public)

    def test_removed_account_model_cannot_be_checked_or_bound(self):
        request = self.request()
        self.configure(models=())
        self.assertEqual(self.candidates(), [])
        self.assertEqual(self.check(request), "unavailable")
        self.assertIsNone(self.resolve())
        self.assertEqual(self.paid_calls(), [])

    def test_captured_foreign_default_is_rejected_for_catalog_and_paid_handler(self):
        foreign = create_connection(
            storage_provider=self.provider,
            home=self.home,
            plugin_source_roots=(self.root,),
            connection_type_id=CONNECTION,
            display_name="Other account",
            settings={"account": "foreign"},
            secret_refs={},
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        defaults = []
        for connection_id in (foreign.connection_id, self.connection_id):
            set_global_default_connection(
                storage_provider=self.provider,
                home=self.home,
                connection_type_id=CONNECTION,
                connection_id=connection_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            defaults.append(
                resolve_global_default_connection(
                    storage_provider=self.provider,
                    home=self.home,
                    plugin_source_roots=(self.root,),
                    connection_type_id=CONNECTION,
                )
            )
        foreign_default, expected_default = defaults
        request = self.request()
        # The operation guards read canonical A. Simulate a context resolver
        # retaining B after a default A -> B -> A race; it must reject actual B.
        target = (
            "branespace.app.services.governance.connection_context.queries."
            "resolve_global_default_connection_in_session"
        )
        with patch(target, return_value=foreign_default):
            response = self.client.post(API + "/query", headers=HEADERS, json={})
            self.assertEqual(response.status_code, 503)
            self.assertEqual(self.check(request), "unavailable")
        with patch(target, side_effect=[expected_default, foreign_default]):
            self.assertEqual(self.check(request), "outcome_unknown")
        self.assertEqual(self.paid_calls(), [])
        self.assertIsNone(self.resolve())


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLNativeToolCompatibilityHttpTests(NativeToolCompatibilityHttpTests):
    initialize = native.SelectedInboxContract.initialize

    def initialize_storage(self):
        home = ensure_home(self.directory / "home")
        native.PostgreSQLInboxTests.setUp(self)
        self.home = home

    def onboarding_context(self):
        from branespace.app.services.onboarding.storage import OnboardingStorage

        # Explicit R&D composition; normal startup eligibility is unchanged.
        return OnboardingStorage(self.provider, _full_apply_allowed=True)
