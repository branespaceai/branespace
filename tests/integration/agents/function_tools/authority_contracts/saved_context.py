"""Currentness checks for restored remote tool context and its readers."""

import sys
from contextlib import contextmanager
from unittest.mock import patch

from branespace.kernel.ports.substrate.transactions import TransactionScopeError


class SavedContextReaderChecks:
    def _self_restoring_acquisition(self, target):
        from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
            SelectedFunctionToolCurrentness,
        )
        from branespace.app.services.governance.connections.execution.tools import (
            RemoteFunctionToolExecutor,
        )
        from branespace.kernel.domain.governance.permissions import RiskClass
        from branespace.kernel.services.permissions.scoped_grants import (
            ScopedPermissionGrantService,
        )

        invoke, revoked, releases = RemoteFunctionToolExecutor.invoke, [], []
        code, previous = (
            SelectedFunctionToolCurrentness.observe_model_currentness.__code__,
            sys.getprofile(),
        )

        def install(executor, **values):
            result = invoke(executor, **values)
            from branespace.app.services.agents.runs.function_tools.execution.persistence import (
                RunStorage,
            )

            cls, name = {
                "provider": (type(self.provider), "function_tool_currentness_facts"),
                "phase": (type(self.provider), "phase_session"),
                "storage": (RunStorage, "currentness_facts"),
                "selected": (SelectedFunctionToolCurrentness, "_acquire_configuration_facts"),
            }[target]
            original = getattr(cls, name)

            def revoke():
                frame = sys._getframe().f_back
                while frame is not None and frame.f_code is not code:
                    frame = frame.f_back
                if (
                    frame is not None
                    and frame.f_locals.get("context_request") is not None
                    and not frame.f_locals.get("provider_entry")
                    and not revoked
                ):
                    setattr(cls, name, original)
                    authority = self.profile.remote_tools[0].authority_scope
                    with self.reopen().session() as writer:
                        ScopedPermissionGrantService(
                            grants=writer.scoped_permissions,
                            events=writer.events,
                            transactions=writer,
                        ).revoke(
                            caller_plugin_id=self.profile.agent.caller_activation.plugin_id,
                            capability_name="mcp.tool.invoke",
                            risk_class=RiskClass.CRITICAL,
                            authority_scope_schema_id=authority.schema_id,
                            authority_scope_digest=authority.digest,
                            actor_id="fixture.operator",
                        )
                    revoked.append(True)

            def read(receiver, *args, **kwargs):
                facts = original(receiver, *args, **kwargs)
                revoke()
                return facts

            @contextmanager
            def phase(receiver, *args, **kwargs):
                with original(receiver, *args, **kwargs) as value:
                    yield value
                revoke()

            setattr(cls, name, phase if target == "phase" else read)
            self.addCleanup(setattr, cls, name, original)
            return result

        def observe(frame, event, result):
            if (
                event == "return"
                and frame.f_code is code
                and revoked
                and frame.f_locals.get("context_request") is not None
                and not frame.f_locals.get("provider_entry")
            ):
                releases.append(result is not None)

        try:
            sys.setprofile(observe)
            with patch.object(RemoteFunctionToolExecutor, "invoke", install):
                result, seen = self.launch_remote()
        finally:
            sys.setprofile(previous)
        self.metadata_probe = {
            "revoked": revoked,
            "context_fact_release": releases,
            "state": result.state,
            "reason": result.reason_code,
        }
        self.assertEqual(revoked, [True])
        self.assertEqual(releases, [False])
        self.assertNotEqual(result.state, "succeeded")
        self.assertIsNone(result.response)
        self.assertEqual((len(seen), len(self.source.requests())), (1, 1))

    def test_self_restoring_provider_wrapper_cannot_authorize_after_its_revocation(self):
        self._self_restoring_acquisition("provider")

    def test_self_restoring_run_storage_reader_keeps_both_authority_observations(self):
        self._self_restoring_acquisition("storage")

    def test_self_restoring_provider_phase_keeps_both_authority_observations(self):
        self._self_restoring_acquisition("phase")

    def test_self_restoring_selected_acquisition_keeps_both_authority_observations(self):
        self._self_restoring_acquisition("selected")

    def _supplied_reader_refusal(self, target):
        from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
            SelectedFunctionToolCurrentness,
        )
        from branespace.app.services.governance.connections.execution.tools import (
            RemoteFunctionToolExecutor,
        )

        invoke, entered, restored = RemoteFunctionToolExecutor.invoke, [], []
        code = SelectedFunctionToolCurrentness.observe_model_currentness.__code__
        previous = sys.getprofile()

        def in_context(frame):
            while frame is not None and frame.f_code is not code:
                frame = frame.f_back
            return (
                frame is not None
                and frame.f_locals.get("context_request") is not None
                and not frame.f_locals.get("provider_entry")
            )

        def install(executor, **values):
            result = invoke(executor, **values)
            if target == "foreign":
                with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
                    foreign = reader.remote_client_selections
                    bound = foreign.get
                cls, name = type(foreign), "get"
                original = getattr(cls, name)

                def observe(frame, event, value):
                    if event == "call" and frame.f_code is code and in_context(frame):
                        setattr(cls, name, bound)
                    elif (
                        event == "call"
                        and frame.f_code is bound.__func__.__code__
                        and frame.f_locals.get("self") is foreign
                    ):
                        entered.append(True)

                sys.setprofile(observe)
                replacement = original
            else:
                cls, name = type(self.provider), "phase_session"
                original = getattr(cls, name)

                @contextmanager
                def replacement(receiver, *args, **kwargs):
                    if kwargs.get("readonly") is True and in_context(sys._getframe().f_back):
                        entered.append(True)
                        if target == "restoring":
                            setattr(cls, name, original)
                            restored.append(True)
                        raise TransactionScopeError("Fixture supplied read refusal.")
                    with original(receiver, *args, **kwargs) as phase:
                        yield phase

            setattr(cls, name, replacement)
            self.addCleanup(setattr, cls, name, original)
            return result

        try:
            with patch.object(RemoteFunctionToolExecutor, "invoke", install):
                result, seen = self.launch_remote()
        finally:
            sys.setprofile(previous)
        self.assertTrue(entered)
        self.assertEqual(restored, [True] if target == "restoring" else [])
        self.assertNotEqual(result.state, "succeeded")
        self.assertIsNone(result.response)
        self.assertEqual((len(seen), len(self.source.requests())), (1, 1))

    def test_foreign_catalog_reader_keeps_its_ordinary_retired_receiver_refusal(self):
        self._supplied_reader_refusal("foreign")

    def test_supplied_readonly_phase_refusal_cannot_be_bypassed_by_context_composition(self):
        self._supplied_reader_refusal("phase")

    def test_self_restoring_readonly_phase_refusal_cannot_opt_into_composition(self):
        self._supplied_reader_refusal("restoring")
