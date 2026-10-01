from __future__ import annotations

import sqlite3
import tempfile
import threading
import unittest
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services import relevance as relevance_package
from branespace.app.services.governance.connection_context import RuntimeConnectionResolutionError
from branespace.app.services.relevance.maintenance import diagnostics as evidence_diagnostics
from branespace.app.services.relevance.maintenance.contracts import (
    RELEVANCE_HOST_PROJECTION_WORKER_REQUEST_SCHEMA_ID,
)
from branespace.app.services.relevance.maintenance.worker_protocol import (
    RelevanceHostProjectionWorkerRequest,
)
from branespace.app.services.relevance.query import diagnostics as query_diagnostics
from branespace.app.services.relevance.query import invocations as query_invocations
from branespace.app.services.relevance.query.invocations import RelevanceQueryInvocationState
from branespace.app.services.relevance.runtime.context import (
    RELEVANCE_HOST_PROJECTION_WORKER_OPERATION_BINDING_SCHEMA_ID,
    RelevanceHostProjectionWorkerOperationBindingContext,
    RelevanceQueryProviderContext,
    _seal_relevance_host_projection_worker_context,
    _valid_query_inputs,
)
from branespace.data_layer.sqlite.extensions.plugins.migrations import (
    PluginMigration,
    connect_plugin_database,
    plugin_database_path,
    run_plugin_migrations,
)
from branespace.data_layer.sqlite.relevance.projections.provider_database import (
    RelevanceProviderDatabaseMigration,
    RelevanceProviderDatabaseMode,
    RelevanceProviderDatabaseOperationBinding,
    SQLiteRelevanceProviderDatabaseController,
    seal_existing_relevance_provider_database,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionBaseGeneration,
)
from branespace.kernel.domain.relevance.query_v1 import (
    MAX_RELEVANCE_QUERY_TEXT_CHARACTERS,
    MAX_RELEVANCE_QUERY_TEXT_ITEMS,
)
from tests.unit.app.services.relevance._invocation_execution_fixture import local_execution_binding
from tests.unit.app.services.relevance.invocation_fixtures import (
    _SOURCE_MANIFEST_DIGEST,
    _SOURCE_PLUGIN_ID,
    _SOURCE_RUNTIME_REVISION,
    _invoke_ready,
    _request,
    _response_for,
    _sealed_route,
)


class RelevanceInvocationDiagnosticTests(unittest.TestCase):
    def test_timing_snapshot_includes_active_nested_work_without_content(self):
        now = [0.0]
        timings = query_diagnostics._RelevanceQueryTimings(clock=lambda: now[0])
        timings.set_phase("provider_handler")
        database_done = timings.observe_database()
        now[0] = 2.0
        authority_done = timings.begin("query_authority")
        now[0] = 5.0
        fields = timings.fields()
        self.assertIn("active_phase=query_authority", fields)
        self.assertIn("query_authority_checks=1 query_authority_inclusive_seconds=3", fields)
        self.assertIn(
            "provider_database_transactions=1 provider_database_inclusive_seconds=5", fields
        )
        authority_done()
        now[0] = 7.0
        database_done()
        database_done()  # An observer finish is idempotent.
        timings.set_phase("private prompt must never appear")
        self.assertIsNone(timings.begin("private prompt must never appear"))
        fields = timings.fields()
        self.assertIn("active_phase=provider_handler", fields)
        self.assertIn("provider_database_inclusive_seconds=7", fields)
        self.assertNotIn("private", fields)
        with self.assertNoLogs(query_diagnostics._LOGGER):
            self.assertEqual(timings.invoke("query_authority", lambda: 42), 42)

    def test_timing_observation_failure_does_not_change_callback_or_failure_log(self):
        timings = query_diagnostics._RelevanceQueryTimings()
        with patch.object(timings, "begin", side_effect=RuntimeError("private observer")):
            self.assertEqual(timings.invoke("query_authority", lambda: "retained"), "retained")
            with self.assertRaisesRegex(ValueError, "actual failure"):
                timings.invoke(
                    "query_authority", lambda: (_ for _ in ()).throw(ValueError("actual failure"))
                )
        with (
            patch.object(timings, "fields", side_effect=RuntimeError("private observer")),
            self.assertLogs(query_diagnostics._LOGGER, level="WARNING") as captured,
        ):
            query_diagnostics.report_query_provider_failure(None, ValueError(), timings=timings)
        self.assertEqual(len(captured.records), 1)
        self.assertNotIn("private", captured.records[0].getMessage())

    def test_caller_deadline_reports_inflight_database_work_from_another_thread(self):
        entered, release, settled = threading.Event(), threading.Event(), threading.Event()
        request = _request("core_query", deadline_delta_ms=30)
        response = _response_for(request)

        def handler(_request, context):
            def work(database):
                database.fetch_one("SELECT 1")
                entered.set()
                if not release.wait(1):
                    raise AssertionError("fixture did not release provider")

            context.provider_database.with_transaction(work)
            settled.set()
            return response

        mounted, sealed = _sealed_route(handler=handler, authority_kind="core_query")
        with tempfile.TemporaryDirectory() as directory:
            binding = local_execution_binding(
                Path(directory).resolve(),
                provider_plugin_id=_SOURCE_PLUGIN_ID,
                plugin_version="1.2.3",
                manifest_digest=_SOURCE_MANIFEST_DIGEST,
                runtime_artifact_revision=_SOURCE_RUNTIME_REVISION,
                embed_calls=[],
            )
            try:
                with self.assertLogs(query_diagnostics._LOGGER, level="WARNING") as captured:
                    result = _invoke_ready(
                        mounted=mounted,
                        sealed=sealed,
                        request=request,
                        local_execution_binding=binding,
                    )
                self.assertTrue(entered.is_set())
                self.assertIs(result.state, RelevanceQueryInvocationState.DEADLINE_EXCEEDED)
                self.assertFalse(result.completion_proven)
                message = captured.records[0].getMessage()
                self.assertIn("active_phase=provider_database", message)
                self.assertIn("provider_database_transactions=1", message)
                self.assertRegex(message, r"query_authority_checks=[1-9][0-9]* ")
                seconds = float(message.split("provider_database_inclusive_seconds=")[1])
                self.assertGreater(seconds, 0)
            finally:
                release.set()
                self.assertTrue(settled.wait(1))

    def test_forged_core_filenames_and_copied_host_namespaces_are_not_host_evidence(self):
        for filename, namespace in (
            (
                evidence_diagnostics._CORE_PREFIX
                + "app/generated/private_canary\nforged_field=leaked.py",
                {},
            ),
            (query_diagnostics.__file__, dict(vars(query_diagnostics))),
        ):
            with self.subTest(filename=filename):
                exec(
                    compile(
                        "def fail():\n    raise ValueError('private response')\n",
                        filename,
                        "exec",
                    ),
                    namespace,
                )
                try:
                    namespace["fail"]()
                except ValueError as error:
                    with self.assertLogs(query_diagnostics._LOGGER, level="WARNING") as captured:
                        query_diagnostics.report_query_provider_failure(None, error)
                message = captured.records[0].getMessage()
                self.assertIn("host_sites=unavailable", message)
                self.assertNotIn("private", message)
                self.assertNotIn("forged_field", message)
                self.assertNotIn("\n", message)

    def test_real_host_package_frame_remains_available_without_exception_prose(self):
        try:
            relevance_package.__getattr__("private attribute")
        except AttributeError as error:
            with self.assertLogs(query_diagnostics._LOGGER, level="WARNING") as captured:
                query_diagnostics.report_query_provider_failure(None, error)
        message = captured.records[0].getMessage()
        self.assertIn("host_sites=app.services.relevance:", message)
        self.assertNotIn("private attribute", message)

    def test_provider_exception_keeps_only_exact_operation_and_closed_host_evidence(self):
        cause = sqlite3.OperationalError("private database and credential")
        cause.sqlite_errorcode = sqlite3.SQLITE_BUSY
        cause.sqlite_errorname = "private forged backend name"
        namespace = {
            "cause": cause,
            "private_error": type("private_account_type", (RuntimeError,), {}),
            "calls": [],
        }
        exec(
            compile(
                "def fail(_request, _context):\n"
                "    calls.append(True)\n"
                "    raise private_error('private response') from cause\n",
                "/private/plugin-secret/account.py",
                "exec",
            ),
            namespace,
        )
        mounted, sealed = _sealed_route(handler=namespace["fail"], authority_kind="external")
        request = _request("external")
        with self.assertLogs(query_diagnostics._LOGGER, level="WARNING") as captured:
            result = _invoke_ready(mounted=mounted, sealed=sealed, request=request)
        self.assertIs(result.state, RelevanceQueryInvocationState.PROVIDER_FAILED)
        self.assertFalse(result.completion_proven)
        self.assertEqual(namespace["calls"], [True])
        self.assertEqual(len(captured.records), 1)
        record = captured.records[0]
        message = record.getMessage()
        self.assertIn(f"operation={request.operation_id} stage=provider_scope", message)
        self.assertIn("exception_families=RuntimeError,Exception", message)
        self.assertIn("app.services.relevance.runtime.query_invocation:", message)
        self.assertIn("database_errors=SQLITE_BUSY:5", message)
        self.assertNotIn("private", message)
        self.assertNotIn(str(Path.cwd()), message)
        self.assertIsNone(record.exc_info)
        self.assertIsNone(record.stack_info)

    def test_provider_database_lookalike_and_logger_failure_cannot_change_outcome(self):
        calls = []
        error = RuntimeError("private error")
        error.sqlite_errorcode = sqlite3.SQLITE_BUSY
        error.sqlite_errorname = "SQLITE_BUSY"

        def handler(_request, _context):
            calls.append(True)
            raise error

        mounted, sealed = _sealed_route(handler=handler, authority_kind="external")
        request = _request("external")
        with self.assertLogs(query_diagnostics._LOGGER, level="WARNING") as captured:
            result = _invoke_ready(mounted=mounted, sealed=sealed, request=request)
        self.assertIs(result.state, RelevanceQueryInvocationState.PROVIDER_FAILED)
        self.assertIn("database_errors=unavailable", captured.records[0].getMessage())
        with patch.object(query_diagnostics._LOGGER, "warning", side_effect=OSError("sink failed")):
            result = _invoke_ready(mounted=mounted, sealed=sealed, request=request)
        self.assertIs(result.state, RelevanceQueryInvocationState.PROVIDER_FAILED)
        self.assertFalse(result.completion_proven)
        self.assertEqual(calls, [True, True])

    def test_diagnostic_arguments_cannot_expose_unvalidated_values(self):
        class PrivateValue:
            def __str__(self):
                raise AssertionError("private object must not be rendered")

        with self.assertLogs(query_diagnostics._LOGGER, level="WARNING") as captured:
            query_diagnostics.report_query_provider_failure("private operation", ValueError())
            query_diagnostics.report_query_deadline(
                PrivateValue(), stage="caller_wait", wait_seconds=PrivateValue()
            )
        for record in captured.records:
            self.assertIn("operation=unavailable", record.getMessage())
            self.assertNotIn("private", record.getMessage())
        self.assertIn("wait_budget_seconds=unavailable", captured.records[-1].getMessage())
        with patch.object(query_diagnostics._LOGGER, "warning") as warning:
            query_diagnostics.report_query_deadline("private operation", stage="private stage")
            warning.assert_not_called()
        with patch.object(query_diagnostics._LOGGER, "warning", side_effect=OSError("sink failed")):
            query_diagnostics.report_query_deadline("private operation", stage="caller_wait")


class RelevanceProviderContextTests(unittest.TestCase):
    def test_cross_route_seed_handoff_is_exact_closed_immutable_and_seed_only(self) -> None:
        base = _base_generation()
        handoff = _base_handoff(base)
        fields = dict(
            operation_kind="seed",
            base_generation=base,
            base_generation_digest=base.digest,
            from_revision=0,
            through_revision=1,
        )
        self.assertIsNone(_worker_binding().base_generation_handoff)
        with self.assertRaises(ValueError):
            replace(_worker_binding(), **fields)
        binding = replace(_worker_binding(), **fields, base_generation_handoff=handoff)
        handoff["privacy_scope_digest"] = _digest("c")
        self.assertEqual(binding.base_generation_handoff, _base_handoff(base))
        with self.assertRaises(TypeError):
            binding.base_generation_handoff["privacy_scope_digest"] = _digest("d")
        for invalid in (
            {**_base_handoff(base), "extra": _digest("a")},
            {
                name: value
                for name, value in _base_handoff(base).items()
                if name != "tenant_scope_digest"
            },
            {**_base_handoff(base), "base_generation_digest": _digest("f")},
            {**_base_handoff(base), "privacy_scope_digest": True},
            {**_base_handoff(base), "privacy_scope_digest": "sha256:" + "G" * 64},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                replace(_worker_binding(), **fields, base_generation_handoff=invalid)
        with self.assertRaises(ValueError):
            replace(binding, operation_kind="finalize", from_revision=1)
        # Later work retains lineage metadata, without an old-scope read handoff.
        later = replace(
            binding, operation_kind="finalize", from_revision=1, base_generation_handoff=None
        )
        self.assertEqual(later.base_generation, base)

    def test_worker_request_handoff_is_seed_only_and_null_preserves_ordinary_shape(self) -> None:
        base = _base_generation()
        payload = {
            "schema_id": RELEVANCE_HOST_PROJECTION_WORKER_REQUEST_SCHEMA_ID,
            "schema_version": 1,
            "phase": "execute",
            "operation_kind": "seed",
            "base_generation": base.payload,
            "base_generation_digest": base.digest,
        }
        ordinary = RelevanceHostProjectionWorkerRequest(payload)
        explicit_none = RelevanceHostProjectionWorkerRequest(
            {**payload, "base_generation_handoff": None}
        )
        self.assertNotIn("base_generation_handoff", explicit_none.payload)
        self.assertEqual(explicit_none.digest, ordinary.digest)
        for phase in ("execute", "recover_receipt", "abandon_generation"):
            with self.subTest(phase=phase):
                request = RelevanceHostProjectionWorkerRequest(
                    {**payload, "phase": phase, "base_generation_handoff": _base_handoff(base)}
                )
                self.assertEqual(request.payload["base_generation_handoff"], _base_handoff(base))
        for changes in (
            {"operation_kind": "apply"},
            {"operation_kind": "finalize"},
            {"base_generation": None},
            {"base_generation_digest": _digest("a")},
            {"base_generation_handoff": {**_base_handoff(base), "extra": _digest("b")}},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                RelevanceHostProjectionWorkerRequest(
                    {**payload, "base_generation_handoff": _base_handoff(base), **changes}
                )

    def test_private_query_input_membrane_enforces_every_contract_bound(self) -> None:
        accepted = ("a",) * MAX_RELEVANCE_QUERY_TEXT_ITEMS
        self.assertTrue(_valid_query_inputs(accepted))
        self.assertTrue(_valid_query_inputs(("a" * MAX_RELEVANCE_QUERY_TEXT_CHARACTERS,)))
        rejected = (
            (),
            ("a",) * (MAX_RELEVANCE_QUERY_TEXT_ITEMS + 1),
            ("a" * (MAX_RELEVANCE_QUERY_TEXT_CHARACTERS + 1),),
            (
                "a" * MAX_RELEVANCE_QUERY_TEXT_CHARACTERS,
                "b" * MAX_RELEVANCE_QUERY_TEXT_CHARACTERS,
                "c",
            ),
            ("\ud800",),
            (object(),),
        )
        for value in rejected:
            with self.subTest(value_type=type(value[0]).__name__ if value else "empty"):
                self.assertFalse(_valid_query_inputs(value))

    def test_recovery_worker_context_exposes_no_embedding_authority(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        home = Path(temporary.name).resolve()
        migration = PluginMigration(
            migration_path="migrations/001_relevance.sql",
            sql="CREATE TABLE recovery_proofs (digest TEXT PRIMARY KEY);",
        )
        connection = connect_plugin_database(
            plugin_database_path(home, plugin_id="ai.branespace.relevance.fixture")
        )
        try:
            run_plugin_migrations(
                connection,
                plugin_id="ai.branespace.relevance.fixture",
                plugin_version="1.0.0",
                manifest_digest=_digest("1"),
                migrations=(migration,),
            )
        finally:
            connection.close()
        database = SQLiteRelevanceProviderDatabaseController(
            binding=seal_existing_relevance_provider_database(
                app_home=home,
                binding=RelevanceProviderDatabaseOperationBinding(
                    provider_id="ai.branespace.relevance.fixture.query",
                    provider_plugin_id="ai.branespace.relevance.fixture",
                    plugin_version="1.0.0",
                    activated_manifest_digest=_digest("1"),
                    runtime_artifact_revision=_digest("2"),
                    provider_runtime_artifact_digest=_digest("3"),
                    operation_binding_digest=_digest("4"),
                    mode=RelevanceProviderDatabaseMode.MAINTENANCE,
                    migrations=(
                        RelevanceProviderDatabaseMigration(
                            migration_path=migration.migration_path,
                            checksum=migration.checksum,
                        ),
                    ),
                ),
            )
        )
        base = _base_generation()
        binding = replace(
            _worker_binding(),
            operation_kind="seed",
            base_generation=base,
            base_generation_digest=base.digest,
            from_revision=0,
            through_revision=1,
            base_generation_handoff=_base_handoff(base),
        )
        context = _seal_relevance_host_projection_worker_context(
            operation_binding_context=binding,
            provider_database=database,
            vector_space=None,
            embed_documents=None,
        )
        try:
            self.assertEqual(context.base_generation_handoff, _base_handoff(base))
            self.assertEqual(
                context.operation_binding_context.base_generation_handoff,
                context.base_generation_handoff,
            )
            with self.assertRaises(RuntimeConnectionResolutionError):
                context.embed_documents(text_inputs=("must not reach a model",))
            with self.assertRaises(RuntimeConnectionResolutionError):
                _ = context.vector_space
            context.provider_database.with_transaction(
                lambda private: private.execute(
                    "INSERT INTO recovery_proofs (digest) VALUES (?)",
                    (_digest("5"),),
                )
            )
        finally:
            context._revoke()
        with self.assertRaises(RuntimeConnectionResolutionError):
            _ = context.base_generation_handoff


class RelevanceQueryCompletionCustodyTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.embed_calls: list[tuple[str, ...]] = []
        self.binding = local_execution_binding(
            Path(temporary.name).resolve(),
            provider_plugin_id=_SOURCE_PLUGIN_ID,
            plugin_version="1.2.3",
            manifest_digest=_SOURCE_MANIFEST_DIGEST,
            runtime_artifact_revision=_SOURCE_RUNTIME_REVISION,
            embed_calls=self.embed_calls,
        )
        self.request = _request("core_query")
        self.response = _response_for(self.request)

    def invoke(self, handler, **kwargs):
        mounted, sealed = _sealed_route(handler=handler, authority_kind="core_query")
        return _invoke_ready(
            mounted=mounted,
            sealed=sealed,
            request=self.request,
            local_execution_binding=self.binding,
            **kwargs,
        )

    def test_completed_local_query_is_proven_only_after_its_context_is_revoked(self) -> None:
        retained: list[RelevanceQueryProviderContext] = []
        revoked_at_validation: list[bool] = []

        def handler(_envelope, context):
            retained.append(context)
            self.assertFalse(hasattr(context, "completion_proven"))
            self.assertFalse(hasattr(context, "prove_completion"))
            context.embed_query()
            return self.response

        def revalidate_response(*_args):
            with self.assertRaises(RuntimeConnectionResolutionError):
                retained[0].embed_query()
            revoked_at_validation.append(True)
            return True

        result = self.invoke(handler, revalidate_response=revalidate_response)
        self.assertIs(result.state, RelevanceQueryInvocationState.RESPONSE_ACCEPTED)
        self.assertIs(result.completion_proven, True)
        self.assertEqual(revoked_at_validation, [True])
        self.assertEqual(len(self.embed_calls), 1)
        with self.assertRaises(RuntimeConnectionResolutionError):
            retained[0].embed_query()
        with self.assertRaises(FrozenInstanceError):
            result.completion_proven = False
        self.assertIs(result.completion_proven, True)
        self.assertEqual(len(self.embed_calls), 1)

    def test_typed_local_unavailability_without_model_calls_still_proves_completion(self) -> None:
        self.response = _response_for(
            self.request, state="unavailable", coverage="partial", freshness="indeterminate"
        )
        result = self.invoke(lambda _envelope, _context: self.response)
        self.assertIs(result.state, RelevanceQueryInvocationState.RESPONSE_ACCEPTED)
        self.assertEqual(result.response.payload["state"], "unavailable")
        self.assertIs(result.completion_proven, True)
        self.assertEqual(self.embed_calls, [])

    def test_postreturn_deadlines_reject_output_but_preserve_local_completion(self):
        for stage in ("typed_response", "response_validation", "final_grant"):
            for use_model in (False, True):
                with self.subTest(stage=stage, use_model=use_model):
                    self.assert_deadline_completion(stage, use_model)

    def assert_deadline_completion(self, stage, use_model):
        typed_response = query_invocations._typed_response
        now = [self.request.payload["deadline_unix_ms"] - 1000]
        calls, retained, validated = [], [], []
        self.embed_calls.clear()

        def handler(_envelope, context):
            calls.append("returned")
            retained.append(context)
            if use_model:
                context.embed_query()
            return self.response

        def response(*args, **kwargs):
            value = typed_response(*args, **kwargs)
            if stage == "typed_response":
                now[0] = self.request.payload["deadline_unix_ms"]
            return value

        def validate(*_args):
            validated.append(True)
            if stage == "response_validation":
                now[0] = self.request.payload["deadline_unix_ms"]
            return True

        def grant(*_args):
            if validated and stage == "final_grant":
                now[0] = self.request.payload["deadline_unix_ms"]
            return True

        with patch.object(query_invocations, "_typed_response", side_effect=response):
            result = self.invoke(
                handler,
                revalidate_response=validate,
                revalidate_grant=grant,
                now_unix_ms=lambda: now[0],
            )
        self.assertIs(result.state, RelevanceQueryInvocationState.DEADLINE_EXCEEDED)
        self.assertIsNone(result.response)
        self.assertTrue(result.completion_proven)
        self.assertEqual(calls, ["returned"])
        self.assertEqual(len(self.embed_calls), int(use_model))
        with self.assertRaises(RuntimeConnectionResolutionError):
            retained[0].embed_query()

    def test_postreturn_deadline_does_not_confirm_a_caught_uncertain_child(self):
        now = [self.request.payload["deadline_unix_ms"] - 1000]

        def embed(*_args):
            raise RuntimeError("synthetic unconfirmed model outcome")

        def handler(_envelope, context):
            with self.assertRaises(RuntimeConnectionResolutionError):
                context.embed_query()
            return self.response

        def validate(*_args):
            now[0] = self.request.payload["deadline_unix_ms"]
            return True

        self.binding = replace(self.binding, embed_query=embed)
        result = self.invoke(handler, revalidate_response=validate, now_unix_ms=lambda: now[0])
        self.assertIs(result.state, RelevanceQueryInvocationState.DEADLINE_EXCEEDED)
        self.assertIsNone(result.response)
        self.assertFalse(result.completion_proven)

    def test_external_response_deadline_cannot_gain_local_completion_proof(self):
        request = _request("external")
        response = _response_for(request)
        now = [request.payload["deadline_unix_ms"] - 1000]
        mounted, sealed = _sealed_route(
            handler=lambda _envelope, _context: response, authority_kind="external"
        )

        def validate(*_args):
            now[0] = request.payload["deadline_unix_ms"]
            return True

        result = _invoke_ready(
            mounted=mounted,
            sealed=sealed,
            request=request,
            revalidate_response=validate,
            now_unix_ms=lambda: now[0],
        )
        self.assertIs(result.state, RelevanceQueryInvocationState.DEADLINE_EXCEEDED)
        self.assertIsNone(result.response)
        self.assertFalse(result.completion_proven)

    def test_caught_embedding_failure_cannot_be_hidden_by_a_typed_response_or_later_success(self):
        original_embed = self.binding.embed_query
        for later_success in (False, True):
            for response_state in ("ready", "unavailable"):
                with self.subTest(later_success=later_success, response_state=response_state):
                    attempts: list[bool] = []
                    self.embed_calls.clear()
                    self.response = _response_for(
                        self.request,
                        state=response_state,
                        coverage="complete" if response_state == "ready" else "partial",
                        freshness="current" if response_state == "ready" else "indeterminate",
                    )

                    def embed(*args, attempts=attempts):
                        attempts.append(True)
                        if len(attempts) == 1:
                            raise RuntimeError("deterministic embedding callback failure")
                        return original_embed(*args)

                    def handler(_envelope, context, later_success=later_success):
                        with self.assertRaises(RuntimeConnectionResolutionError):
                            context.embed_query()
                        if later_success:
                            context.embed_query()
                        return self.response

                    self.binding = replace(self.binding, embed_query=embed)
                    result = self.invoke(handler)
                    self.assertIs(result.state, RelevanceQueryInvocationState.RESPONSE_ACCEPTED)
                    self.assertIs(result.completion_proven, False)
                    self.assertEqual(len(attempts), 2 if later_success else 1)
                    self.assertEqual(len(self.embed_calls), int(later_success))

    def test_caught_embedding_base_exception_cannot_create_completion_proof(self):
        attempts: list[bool] = []

        def embed(*_args):
            attempts.append(True)
            raise SystemExit("deterministic callback interruption")

        def handler(_envelope, context):
            with self.assertRaises(SystemExit):
                context.embed_query()
            return self.response

        self.binding = replace(self.binding, embed_query=embed)
        result = self.invoke(handler)
        self.assertIs(result.state, RelevanceQueryInvocationState.RESPONSE_ACCEPTED)
        self.assertIs(result.completion_proven, False)
        self.assertEqual(attempts, [True])

    def test_revocation_failure_cannot_create_completion_proof(self):
        databases: list[SQLiteRelevanceProviderDatabaseController] = []

        def handler(_envelope, context):
            databases.append(context.provider_database)
            return self.response

        try:
            with (
                patch.object(
                    SQLiteRelevanceProviderDatabaseController,
                    "interrupt_and_revoke",
                    side_effect=RuntimeError("deterministic revocation failure"),
                ),
                self.assertLogs(query_diagnostics._LOGGER, level="WARNING") as captured,
            ):
                result = self.invoke(handler)
            self.assertIs(result.state, RelevanceQueryInvocationState.PROVIDER_FAILED)
            self.assertIs(result.completion_proven, False)
            self.assertIn("stage=provider_scope", captured.records[0].getMessage())
            self.assertNotIn("deterministic revocation failure", captured.records[0].getMessage())
        finally:
            for database in databases:
                database.interrupt_and_revoke()

    def test_child_thread_cannot_dispatch_a_model_or_create_its_own_completion_proof(self):
        failures: list[BaseException] = []
        retained: list[RelevanceQueryProviderContext] = []

        def handler(_envelope, context):
            retained.append(context)

            def child():
                try:
                    context.embed_query()
                except BaseException as error:
                    failures.append(error)

            worker = threading.Thread(target=child)
            worker.start()
            worker.join(timeout=1)
            self.assertFalse(worker.is_alive())
            self.assertEqual(self.embed_calls, [])
            context.embed_query()
            return self.response

        result = self.invoke(handler)
        self.assertEqual(len(failures), 1)
        self.assertIs(type(failures[0]), RuntimeConnectionResolutionError)
        self.assertIs(result.completion_proven, True)
        self.assertEqual(len(self.embed_calls), 1)
        with self.assertRaises(RuntimeConnectionResolutionError):
            retained[0].embed_query()
        self.assertIs(result.completion_proven, True)
        self.assertEqual(len(self.embed_calls), 1)


def _digest(character: str) -> str:
    return "sha256:" + character * 64


def _base_generation() -> RelevanceHostProjectionBaseGeneration:
    return RelevanceHostProjectionBaseGeneration(
        job_id="00000000-0000-4000-8000-000000000160",
        generation=1,
        maintenance_route_digest=_digest("b"),
        projection_space_digest=_digest("c"),
        target_generation_digest=_digest("d"),
        ranking_descriptor_digest=_digest("e"),
        checkpoint_digest=_digest("f"),
        indexed_through_revision=1,
        provider_receipt_digest=_digest("0"),
    )


def _base_handoff(base) -> dict[str, str]:
    return {
        "base_generation_digest": base.digest,
        "authority_binding_digest": _digest("1"),
        "privacy_scope_digest": _digest("2"),
        "tenant_scope_digest": _digest("3"),
        "provider_runtime_artifact_digest": _digest("4"),
    }


def _worker_binding() -> RelevanceHostProjectionWorkerOperationBindingContext:
    return RelevanceHostProjectionWorkerOperationBindingContext(
        schema_id=RELEVANCE_HOST_PROJECTION_WORKER_OPERATION_BINDING_SCHEMA_ID,
        schema_version=1,
        operation_id="00000000-0000-4000-8000-000000000161",
        operation_digest=_digest("1"),
        job_id="00000000-0000-4000-8000-000000000162",
        operation_kind="finalize",
        operation_route_digest=_digest("2"),
        maintenance_route_digest=_digest("3"),
        maintenance_authority_scope_digest=_digest("4"),
        source_authority_id="kernel.domain_records/core_local",
        authority_binding_digest=_digest("8"),
        privacy_scope_digest=_digest("9"),
        tenant_scope_digest=_digest("a"),
        target_authority_id="crm.records/local",
        source_corpus_id="kernel.domain_records",
        source_plugin_id="crm.records",
        provider_id="ai.branespace.relevance.fixture.query",
        provider_plugin_id="ai.branespace.relevance.fixture",
        provider_runtime_artifact_digest=_digest("5"),
        worker_facet_id="relevance.projection.host_local.worker.v1",
        target_generation_digest=_digest("6"),
        base_generation=None,
        base_generation_digest=None,
        target_corpus_revision=1,
        from_revision=1,
        through_revision=1,
        batch_digest=None,
    )


if __name__ == "__main__":
    unittest.main()
