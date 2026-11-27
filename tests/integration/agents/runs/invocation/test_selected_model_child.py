"""Actual single-Move Run and strict-child ownership on every selected adapter."""

import os
import tempfile
import unittest
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.core import commands, model_child, terminalization
from branespace.app.services.agents.runs.core.authority_commands import grant_agent_run_authority
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.models.inference import (
    grant_model_inference_authority,
    invoke_prepared_model_inference_provider,
    prepare_model_inference_provider_invocation,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.common.transactions.phase import DeferredStorageSession
from branespace.kernel.domain.agents.memory_aware.memory_aware_primitives import (
    AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID,
    AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
    AGENT_RUN_MEMORY_AWARE_MODEL_INFERENCE_INTENT_SCHEMA_ID,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.runs.invocation import strict_model_child_fixture as leaf
from tests.integration.agents.runs.lifecycle.test_terminalization import (
    read_counter,
    write_counting_fixture_plugins,
)
from tests.integration.substrate.persistence import test_runtime_storage as runtime_fixture
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.plugins import lifecycle as run_fixture


class SelectedModelChildContract:
    def arrange(self):
        self.home = ensure_home(self.home)
        self.root, self.call_log = self.home / "plugins", self.home / "model-calls.log"
        leaf.write_leaf_model_provider(self.root, call_log_path=self.call_log, mode="success")
        leaf.write_agent_model_caller(self.root)
        for plugin in (leaf.MODEL_PROVIDER_PLUGIN_ID, leaf.AGENT_PROVIDER_PLUGIN_ID):
            values = dict(
                home=self.home,
                plugin_id=plugin,
                command_origin="local.cli",
                storage_provider=self.provider,
            )
            install_plugin(plugin_source_roots=(self.root,), **values)
            enable_plugin(**values)
            result = activate_plugin(plugin_source_roots=(self.root,), **values)
            self.assertTrue(result.activated, result.failure_code)
        self.change_grant()

    def change_grant(self, *, revoke=False):
        authority = leaf.model_authority_scope()
        with self.provider.session() as session:
            service = ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            )
            values = dict(
                caller_plugin_id=leaf.AGENT_PROVIDER_PLUGIN_ID,
                capability_name="model.infer",
                risk_class="high",
                authority_scope_schema_id=authority.schema_id,
                authority_scope_digest=authority.digest,
                actor_id="test-user",
            )
            if revoke:
                service.revoke(**values)
            else:
                service.grant(**values, authority_scope=authority.payload)

    def prepare(self):
        prepared = prepare_model_inference_provider_invocation(
            home=self.home,
            caller_plugin_id=leaf.AGENT_PROVIDER_PLUGIN_ID,
            command_origin="local.cli",
            payload=leaf.model_request("owned model fixture"),
            provider_id=leaf.MODEL_PROVIDER_ID,
            plugin_source_roots=(self.root,),
            storage_provider=self.provider,
        )
        self.assertEqual(prepared.preparation.preparation_state, "ready")
        self.assertIs(prepared._storage_provider, self.provider)
        return prepared

    def public_arguments(self, prepared):
        return dict(
            home=self.home,
            caller_plugin_id=leaf.AGENT_PROVIDER_PLUGIN_ID,
            command_origin="local.cli",
            payload=leaf.model_request("owned model fixture"),
            provider_id=leaf.MODEL_PROVIDER_ID,
            plugin_source_roots=(self.root,),
            storage_provider=self.provider,
            runtime_loading_result=prepared.runtime_loading_result,
        )

    def test_public_model_admission_owns_one_read_and_closes_before_dispatch(self):
        from branespace.app.services.models.inference import commands as inference

        prepared = self.prepare()
        phase_session = type(self.provider).phase_session
        invoke = inference._invoke_untyped_prepared_capability_provider
        cuts, active, entered = [], [], []

        @contextmanager
        def counted(provider, **kwargs):
            if kwargs.get("readonly", False):
                self.assertIs(provider, self.provider)
            self.assertEqual(active, [])
            cuts.append(kwargs.get("readonly", False))
            active.append(True)
            try:
                with phase_session(provider, **kwargs) as owner:
                    yield owner
            finally:
                active.clear()

        def dispatch(*args, **kwargs):
            self.assertEqual(active, [])
            entered.append(True)
            return invoke(*args, **kwargs)

        with (
            patch.object(type(self.provider), "phase_session", counted),
            patch.object(
                type(self.provider), "session", side_effect=AssertionError("helper session")
            ),
        ):
            prepared = prepare_model_inference_provider_invocation(
                **self.public_arguments(prepared)
            )
            self.assertEqual(prepared.preparation.preparation_state, "ready")
            self.assertEqual(cuts, [True])
        with (
            patch.object(type(self.provider), "phase_session", counted),
            patch.object(inference, "_invoke_untyped_prepared_capability_provider", dispatch),
        ):
            result = invoke_prepared_model_inference_provider(prepared)
        self.assertEqual(result.invocation_state, "succeeded", result.invocation_reason)
        self.assertEqual(cuts, [True, False, False])
        self.assertEqual(entered, [True])
        self.assertEqual(self.calls(), 1)

    def test_public_model_lost_claim_acknowledgement_never_dispatches_or_replays(self):
        prepared = self.prepare()
        original = DeferredStorageSession.admitted_transaction
        claims = []

        @contextmanager
        def lost(owner, **kwargs):
            with original(owner, **kwargs) as values:
                yield values
            claims.append(True)
            raise TransactionCommitOutcomeUnknownError("controlled claim acknowledgement loss")

        with patch.object(DeferredStorageSession, "admitted_transaction", lost):
            result = invoke_prepared_model_inference_provider(prepared)
        self.assertEqual(result.invocation_state, "unavailable")
        self.assertEqual(claims, [True])
        self.assertEqual(self.calls(), 0)
        self.assertEqual(len(self.events(prepared)), 1)

    def test_public_model_revocation_after_preparation_blocks_dispatch(self):
        prepared = self.prepare()
        self.change_grant(revoke=True)
        result = invoke_prepared_model_inference_provider(prepared)
        self.assertEqual(result.invocation_state, "admission_denied")
        self.assertEqual(self.calls(), 0)
        self.assertEqual(self.events(prepared), ())

    def test_public_model_invalid_syntax_never_acquires_storage(self):
        prepared = self.prepare()
        with (
            patch.object(type(self.provider), "phase_session", side_effect=AssertionError("phase")),
            patch.object(type(self.provider), "session", side_effect=AssertionError("session")),
        ):
            invalid = prepare_model_inference_provider_invocation(
                **(self.public_arguments(prepared) | {"payload": ["invalid object"]}),
            )
        self.assertEqual(invalid.preparation.preparation_state, "payload_invalid")
        self.assertEqual(self.calls(), 0)

    def test_public_model_read_cleanup_failure_withholds_preparation(self):
        prepared = self.prepare()
        original = type(self.provider).phase_session

        @contextmanager
        def lost(provider, **kwargs):
            with original(provider, **kwargs) as owner:
                yield owner
            raise TransactionCommitOutcomeUnknownError("controlled read cleanup failure")

        with patch.object(type(self.provider), "phase_session", lost):
            unavailable = prepare_model_inference_provider_invocation(
                **self.public_arguments(prepared)
            )
        self.assertEqual(unavailable.preparation.preparation_state, "unavailable")
        self.assertIsNone(unavailable.request_envelope)
        self.assertEqual(self.calls(), 0)

    def events(self, prepared):
        with (
            self.provider.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
        ):
            events = session.events.list_events_by_type(event_types=leaf.STRICT_CHILD_EVENT_TYPES)
        invocation = prepared.request_envelope.invocation_id
        return tuple(
            event
            for event in events
            if invocation
            in (
                event.payload.get("invocation_id"),
                event.payload.get("child_model_invocation_id"),
            )
        )

    def calls(self):
        return len(self.call_log.read_text().splitlines()) if self.call_log.exists() else 0

    def test_success_uses_one_claim_and_one_settlement(self):
        prepared = self.prepare()
        original = type(self.provider).phase_session
        cuts = []

        @contextmanager
        def counted(provider, **kwargs):
            self.assertIs(provider, self.provider)
            cuts.append(kwargs.get("readonly", False))
            with original(provider, **kwargs) as owner:
                yield owner

        with (
            patch.object(type(self.provider), "phase_session", counted),
            patch.object(
                type(self.provider), "session", side_effect=AssertionError("unowned acquisition")
            ),
        ):
            attempt = leaf.execute_child(prepared)
        self.assertEqual(attempt.attempt_state, "succeeded")
        self.assertEqual(cuts, [False, True, False])
        self.assertEqual(
            self.events(prepared),
            (
                attempt.intent_event,
                attempt.started_event,
                attempt.terminal_event,
                attempt.trace_event,
            ),
        )
        self.assertEqual(self.calls(), 1)

    def test_either_append_failure_rolls_back_its_entire_pair(self):
        for stage in ("intent", "started", "terminal", "trace"):
            with self.subTest(stage=stage):
                prepared, before = self.prepare(), self.calls()
                with leaf.strict_stage_failure(stage, RuntimeError("controlled rollback")):
                    attempt = leaf.execute_child(prepared)
                claimed = stage in {"terminal", "trace"}
                self.assertEqual(
                    attempt.attempt_state, "provenance_invalid" if claimed else "unavailable"
                )
                self.assertEqual(
                    self.events(prepared),
                    (attempt.intent_event, attempt.started_event) if claimed else (),
                )
                self.assertEqual(self.calls() - before, int(claimed))

    def test_lost_commit_acknowledgement_never_dispatches_or_replays(self):
        for stage in ("started", "trace"):
            with self.subTest(stage=stage):
                prepared, before = self.prepare(), self.calls()
                with leaf.strict_stage_failure(
                    stage,
                    TransactionCommitOutcomeUnknownError("controlled lost acknowledgement"),
                    persist_target=True,
                ):
                    attempt = leaf.execute_child(prepared)
                self.assertEqual(attempt.attempt_state, "outcome_unknown")
                self.assertEqual(len(self.events(prepared)), 2 if stage == "started" else 4)
                self.assertEqual(self.calls() - before, int(stage == "trace"))
                self.assertIsNone(attempt.provider_result.response_envelope)

    def test_revocation_committed_after_claim_blocks_dispatch(self):
        prepared = self.prepare()
        original = model_child.RunStorage.write

        @contextmanager
        def revoke_after_claim(owner, operation):
            with original(owner, operation) as phase:
                yield phase
            if operation == "single_model.claim":
                self.change_grant(revoke=True)

        with patch.object(model_child.RunStorage, "write", revoke_after_claim):
            attempt = leaf.execute_child(prepared)
        self.assertEqual(attempt.attempt_state, "authority_denied")
        self.assertEqual(self.events(prepared), (attempt.intent_event, attempt.started_event))
        self.assertEqual(self.calls(), 0)

    def test_memory_aware_child_preserves_its_closed_intent_schema(self):
        # The leaf contract accepts a caller-admitted parent. The complete Memory
        # coordinator tests separately prove selection and parent ownership.
        for invalid in (True, False):
            with self.subTest(missing_selection=invalid):
                prepared = self.prepare()

                def intent(invocation_id, invalid=invalid):
                    value = dict(leaf.intent_payload(invocation_id))
                    caller = value.pop("caller_plugin_id")
                    value.update(
                        schema_id=AGENT_RUN_MEMORY_AWARE_MODEL_INFERENCE_INTENT_SCHEMA_ID,
                        execution_profile=AGENT_RUN_MEMORY_AWARE_EXECUTION_PROFILE,
                        agent_authority_scope_schema_id=AGENT_RUN_MEMORY_AWARE_AUTHORITY_SCOPE_SCHEMA_ID,
                        initiator=AgentRunInitiator.for_plugin(caller).payload,
                        memory_selection_event_id=str(uuid4()),
                    )
                    for key in ("agent_run_invocation_id", "job_id", "run_id", "move_id"):
                        value[key] = str(uuid4())
                    if invalid:
                        del value["memory_selection_event_id"]
                    return value

                attempt = model_child.execute_strict_model_child(
                    prepared=prepared,
                    intent_actor_id=leaf.AGENT_PROVIDER_PLUGIN_ID,
                    intent_payload_factory=intent,
                )
                self.assertEqual(attempt.attempt_state, "unavailable" if invalid else "succeeded")
                self.assertEqual(len(self.events(prepared)), 0 if invalid else 4)
                self.assertEqual(self.calls(), 0 if invalid else 1)

    def arrange_run(self, *, behavior="success"):
        source = self.home / "run-plugins"
        self.agent_counter, self.model_counter = (
            self.home / "agent-count",
            self.home / "model-count",
        )
        write_counting_fixture_plugins(
            source,
            behavior=behavior,
            agent_counter=self.agent_counter,
            model_counter=self.model_counter,
        )
        for plugin in (
            run_fixture.MODEL_PLUGIN_ID,
            run_fixture.AGENT_PLUGIN_ID,
            run_fixture.CALLER_PLUGIN_ID,
        ):
            values = dict(
                home=self.home,
                plugin_id=plugin,
                command_origin="local.cli",
                storage_provider=self.provider,
            )
            install_plugin(plugin_source_roots=(source,), **values)
            enable_plugin(**values)
            self.assertTrue(activate_plugin(plugin_source_roots=(source,), **values).activated)
        authority = dict(
            home=self.home,
            plugin_source_roots=(source,),
            command_origin="local.cli",
            storage_provider=self.provider,
            model_id=run_fixture.MODEL_ID,
        )
        grant_model_inference_authority(
            **authority,
            caller_plugin_id=run_fixture.AGENT_PLUGIN_ID,
            provider_id=run_fixture.MODEL_PROVIDER_ID,
        )
        grant_agent_run_authority(
            **authority,
            caller_plugin_id=run_fixture.CALLER_PLUGIN_ID,
            agent_provider_id=run_fixture.AGENT_PROVIDER_ID,
            model_provider_id=run_fixture.MODEL_PROVIDER_ID,
        )
        return dict(
            **authority,
            caller_plugin_id=run_fixture.CALLER_PLUGIN_ID,
            agent_provider_id=run_fixture.AGENT_PROVIDER_ID,
            model_provider_id=run_fixture.MODEL_PROVIDER_ID,
            request_payload={"schema_version": 1, "goal": [{"type": "text", "text": "owned Run"}]},
        )

    def assert_run(self, result, expected_state):
        self.assertEqual(read_counter(self.agent_counter), 1)
        self.assertEqual(read_counter(self.model_counter), 1)
        facts = terminalization.read_agent_run_facts(
            app_home=self.home,
            storage_provider=self.provider,
            job_id=result.job_id,
        )
        self.assertEqual(facts.validation_state, expected_state, facts.errors)
        return facts

    def test_public_run_initialization_and_closure_each_own_one_writer(self):
        arguments = self.arrange_run()
        observed = []
        original_phase = type(self.provider).phase_session

        def wrapped(original, name):
            def invoke(**kwargs):
                cuts = []

                @contextmanager
                def phase(provider, **options):
                    cuts.append(options.get("readonly", False))
                    with original_phase(provider, **options) as owner:
                        yield owner

                with (
                    patch.object(type(self.provider), "phase_session", phase),
                    patch.object(
                        type(self.provider),
                        "session",
                        side_effect=AssertionError("unowned acquisition"),
                    ),
                ):
                    result = original(**kwargs)
                observed.append((name, cuts))
                return result

            return invoke

        with ExitStack() as patches:
            for name in (
                "initialize_agent_run_lifecycle",
                "write_success_terminal",
                "write_failure_terminal",
            ):
                patches.enter_context(
                    patch.object(commands, name, wrapped(getattr(commands, name), name))
                )
            result = commands.invoke_agent_run(**arguments)
        self.assertEqual(result.invocation_state, "succeeded", result.invocation_reason)
        self.assertEqual(
            observed,
            [
                ("initialize_agent_run_lifecycle", [False]),
                ("write_success_terminal", [False]),
            ],
        )
        self.assert_run(result, "completed")

    def test_public_run_terminal_validation_failure_rolls_back_before_failure_closure(self):
        arguments = self.arrange_run()
        original = terminalization._validate_terminal_receipt
        validated = []

        def fail_success(**kwargs):
            facts = original(**kwargs)
            validated.append(kwargs["expected_state"])
            if kwargs["expected_state"] == "completed":
                raise ValueError("controlled invalid terminal receipt")
            return facts

        with patch.object(terminalization, "_validate_terminal_receipt", fail_success):
            result = commands.invoke_agent_run(**arguments)
        self.assertEqual(result.invocation_state, "failed", result.invocation_reason)
        self.assertEqual(validated, ["completed", "failed"])
        facts = self.assert_run(result, "failed")
        self.assertIsNotNone(facts.failure_closure_event)

    def test_public_run_terminal_validator_cannot_register_an_extra_write(self):
        arguments = self.arrange_run()
        original = terminalization._validate_terminal_receipt
        matches = terminalization.agent_run_terminal_readback_matches
        mutated = []

        def validate(**kwargs):
            def mutate(*args, **options):
                if options["expected_state"] == "completed":
                    kwargs["session"].events.append_in_current_transaction(
                        scope=kwargs["scope"],
                        event_type="test.validator_write",
                        actor_id=None,
                        source="test",
                        payload={},
                    )
                    mutated.append(True)
                return matches(*args, **options)

            with patch.object(terminalization, "agent_run_terminal_readback_matches", mutate):
                return original(**kwargs)

        with patch.object(terminalization, "_validate_terminal_receipt", validate):
            result = commands.invoke_agent_run(**arguments)
        self.assertEqual(result.invocation_state, "failed", result.invocation_reason)
        self.assertEqual(mutated, [True])
        self.assert_run(result, "failed")
        with (
            self.provider.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
        ):
            self.assertEqual(
                session.events.list_events_by_type(event_types=("test.validator_write",)), ()
            )

    def test_public_run_lost_terminal_commit_acknowledgement_never_replays(self):
        arguments = self.arrange_run()
        original = DeferredStorageSession.admitted_transaction
        validate = terminalization._validate_terminal_receipt
        scopes = []

        def receipt(**kwargs):
            facts = validate(**kwargs)
            scopes.append(kwargs["scope"])
            return facts

        @contextmanager
        def lost(owner, **kwargs):
            with original(owner, **kwargs) as values:
                yield values
            if any(values[1] is scope for scope in scopes):
                raise TransactionCommitOutcomeUnknownError(
                    "controlled lost terminal acknowledgement"
                )

        with (
            patch.object(terminalization, "_validate_terminal_receipt", receipt),
            patch.object(DeferredStorageSession, "admitted_transaction", lost),
        ):
            result = commands.invoke_agent_run(**arguments)
        self.assertEqual(result.invocation_state, "outcome_unknown", result.invocation_reason)
        self.assertIsNone(result.response_envelope)
        self.assertEqual(len(scopes), 1)
        self.assert_run(result, "completed")

    def test_public_run_lost_terminal_cleanup_never_replays(self):
        arguments = self.arrange_run()
        original, scopes = type(self.provider).phase_session, []
        validate = terminalization._validate_terminal_receipt

        def receipt(**kwargs):
            facts = validate(**kwargs)
            scopes.append(kwargs["scope"])
            return facts

        @contextmanager
        def lost(provider, **kwargs):
            before = len(scopes)
            with original(provider, **kwargs) as owner:
                yield owner
            if len(scopes) != before:
                raise RuntimeError("controlled terminal lease cleanup failure")

        with (
            patch.object(terminalization, "_validate_terminal_receipt", receipt),
            patch.object(type(self.provider), "phase_session", lost),
        ):
            result = commands.invoke_agent_run(**arguments)
        self.assertEqual(result.invocation_state, "outcome_unknown", result.invocation_reason)
        self.assertIsNone(result.response_envelope)
        self.assertEqual(len(scopes), 1)
        self.assert_run(result, "completed")


class SQLiteSelectedModelChildTests(SelectedModelChildContract, unittest.TestCase):
    reopen = runtime_fixture.SQLiteRuntimeStorageTests.reopen

    def setUp(self):
        runtime_fixture.SQLiteRuntimeStorageTests.setUp(self)
        self.arrange()


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSelectedModelChildTests(SelectedModelChildContract, unittest.TestCase):
    reopen = runtime_fixture.PostgreSQLRuntimeStorageTests.reopen

    def setUp(self):
        runtime_fixture.PostgreSQLRuntimeStorageTests.setUp(self)
        self.arrange()


class _NativeSelectedModelChildFixture:
    def setUp(self):
        fixture = self.fixture_type()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        from tests.support.substrate.sqlserver import restore_fixture_runtime_artifact_acls

        self.addCleanup(restore_fixture_runtime_artifact_acls, self.home)
        provider = fixture.provider()
        with provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        self.provider = replace(provider, expected_history=history)
        self.arrange()


class MySQLSelectedModelChildTests(
    SelectedModelChildContract,
    _NativeSelectedModelChildFixture,
    MySQLRestoreFixture,
):
    fixture_type = MySQLRestoreFixture


class OracleSelectedModelChildTests(
    SelectedModelChildContract,
    _NativeSelectedModelChildFixture,
    OracleRestoreFixture,
):
    fixture_type = OracleRestoreFixture


class SQLServerSelectedModelChildTests(
    SelectedModelChildContract,
    _NativeSelectedModelChildFixture,
    SQLServerRestoreFixture,
):
    fixture_type = SQLServerRestoreFixture
