"""Personal execution retains selected history without taking borrowed closure ownership."""

import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.runtime.storage import selection
from branespace.app.server.application.local_storage import compose_agent_session_service
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStoreIdentity
from tests.unit.app.server.test_storage_lifecycle import _services


class PersonalStorageOwnershipTests(unittest.TestCase):
    def test_standalone_execution_retains_owner_but_root_composition_borrows_it(self):
        from branespace.app.services.agents.sessions.personal import storage

        close = Mock()
        services = _services(close=close)
        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
        history = CoreHistoryAdmission(identity, identity.history_id)
        session = Mock(admitted_history=history)
        session.read_snapshot.side_effect = lambda: nullcontext()
        session.require_observed_history.return_value = history
        services.conversations.session.side_effect = lambda **_: nullcontext(session)
        selected = selection.SelectedCoreStorage(
            Path("/synthetic/personal-storage"),
            SimpleNamespace(profile=selection.FULL_CORE_PROFILE),
            services.bootstrap,
            services,
            "fixture",
        )
        with patch.object(storage, "select_core_storage", return_value=selected):
            owned = storage.select_personal_execution_storage(selected.home)
        self.assertIs(owned.provider, services.conversations)
        self.assertIs(owned.statistics, services.statistics)
        self.assertEqual(owned.expected_history, history)
        borrowed = storage.personal_execution_storage_from_selection(selected)
        self.assertEqual(borrowed.expected_history, history)
        borrowed.close()
        close.assert_not_called()
        owned.close()
        close.assert_called_once_with()

    def test_session_service_closes_its_own_execution_and_fences_future_use(self):
        from branespace.app.services.agents.sessions.contracts.errors import AgentSessionUnavailable
        from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService

        execution = Mock()
        with patch(
            "branespace.app.services.agents.sessions.personal.storage.select_personal_execution_storage",
            return_value=execution,
        ):
            service = AgentSessionService(
                app_home=Path("/synthetic/session"), plugin_source_roots=()
            )
            self.assertIs(service._execution, execution)
            service.close()
            with self.assertRaises(AgentSessionUnavailable):
                _ = service._execution
        execution.close.assert_called_once_with()

    def test_service_and_pending_inputs_never_close_injected_execution(self):
        from branespace.app.services.agents.sessions.inputs.service import PendingInputs
        from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService

        provider = Mock()
        execution = SimpleNamespace(provider=provider, close=Mock())
        service = AgentSessionService(
            app_home=Path("/synthetic/session"),
            plugin_source_roots=(),
            storage_provider=provider,
            execution_storage=execution,
        )
        pending = PendingInputs(service.app_home, execution=execution)
        pending.close()
        service.close()
        execution.close.assert_not_called()
        provider.close.assert_not_called()

    def test_server_reuses_its_existing_publication_history_without_another_read(self):
        provider = Mock()
        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
        history = CoreHistoryAdmission(identity, identity.history_id)
        service = compose_agent_session_service(
            Path("/synthetic/session"),
            (),
            provider,
            full_personal=True,
            native_statistics=None,
            expected_history=history,
        )
        self.assertIs(service._execution.expected_history, history)
        provider.session.assert_not_called()
        service.close()
        provider.close.assert_not_called()
