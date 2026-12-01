"""Preset ownership and acknowledgement boundaries without remote storage."""

from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from branespace.app.runtime.storage import selection
from branespace.app.server.features.model_embedding_target_presets.composition import (
    AppModelEmbeddingTargetPresetEndpoint,
)
from branespace.app.services.agents.composition_presets.storage import preset_write_storage
from branespace.app.services.agents.sequential_presets import storage as sequential
from branespace.app.services.models.embedding_presets import storage as embedding
from branespace.app.services.onboarding import queries as onboarding_queries
from branespace.app.services.onboarding import storage as onboarding
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError


class FalseyProvider:
    def __bool__(self):
        return False


class Transactions:
    def __init__(self):
        self.scope = object()
        self.failure = None
        self.entries = 0

    @contextmanager
    def transaction(self):
        self.entries += 1
        yield self.scope
        if self.failure is not None:
            raise self.failure


class PresetStorageLifetimeTests(TestCase):
    def setUp(self):
        self.provider = FalseyProvider()
        self.close = Mock()
        self.selected = selection.SelectedCoreStorage(
            home=Path("/unused"),
            binding=SimpleNamespace(profile=selection.FULL_CORE_PROFILE),
            bootstrap=object(),
            _services=SimpleNamespace(conversations=self.provider, close=self.close),
            engine="fixture",
        )
        self.select = self.enterContext(
            patch.object(selection, "select_core_storage", return_value=self.selected)
        )

    def test_normal_callback_return_does_not_acknowledge_a_transaction(self):
        self.close.side_effect = CoreStorageUnavailable("private closure detail")
        with (
            self.assertRaises(CoreStorageUnavailable),
            preset_write_storage(Path("/unused")) as storage,
        ):
            self.assertIs(storage.provider, self.provider)
        self.close.assert_called_once()

    def test_actual_transaction_exit_acknowledges_and_preserves_success(self):
        self.close.side_effect = CoreStorageUnavailable("private closure detail")
        manager = Transactions()
        with patch.object(selection, "report_storage_cleanup_failure") as report:
            with preset_write_storage(Path("/unused")) as storage:
                receipt = storage.transactions(manager)
                with receipt.transaction() as scope:
                    self.assertIs(scope, manager.scope)
                    self.assertFalse(storage.acknowledged)
                self.assertTrue(storage.acknowledged)
            report.assert_called_once_with()
        self.close.assert_called_once()
        self.assertEqual(manager.entries, 1)

    def test_later_failed_transaction_cannot_inherit_previous_acknowledgement(self):
        self.close.side_effect = CoreStorageUnavailable("private closure detail")
        manager = Transactions()
        with (
            self.assertRaises(CoreStorageUnavailable),
            preset_write_storage(Path("/unused")) as storage,
        ):
            receipt = storage.transactions(manager)
            with receipt.transaction():
                pass
            manager.failure = TransactionOutcomeUnknownError("private commit detail")
            with self.assertRaises(TransactionOutcomeUnknownError), receipt.transaction():
                pass
            self.assertFalse(storage.acknowledged)
        self.assertEqual(manager.entries, 2)

    def test_unknown_outcome_preserves_primary_error_and_never_replays(self):
        self.close.side_effect = CoreStorageUnavailable("private closure detail")
        failure = TransactionOutcomeUnknownError("private commit detail")
        manager = Transactions()
        manager.failure = failure
        with (
            self.assertRaises(TransactionOutcomeUnknownError) as caught,
            preset_write_storage(Path("/unused")) as storage,
            storage.transactions(manager).transaction(),
        ):
            pass
        self.assertIs(caught.exception, failure)
        self.assertEqual(manager.entries, 1)
        self.assertEqual(failure.__notes__, ["Selected storage cleanup could not be confirmed."])
        self.close.assert_called_once()

    def test_falsey_injected_provider_is_borrowed_without_selection_or_close(self):
        with preset_write_storage(Path("/unused"), self.provider) as storage:
            self.assertIs(storage.provider, self.provider)
        self.select.assert_not_called()
        self.close.assert_not_called()

    def test_profile_contexts_retain_standalone_owner_and_preserve_eligibility(self):
        for module, factory, flag in (
            (
                sequential,
                sequential.select_sequential_profile_storage,
                "_legacy_local_reads_allowed",
            ),
            (onboarding, onboarding.select_onboarding_storage, "_full_apply_allowed"),
        ):
            with self.subTest(module=module.__name__):
                self.close.reset_mock()
                with patch.object(module, "select_core_storage", return_value=self.selected):
                    with factory(Path("/unused")) as context:
                        self.assertIs(context.provider, self.provider)
                        self.assertTrue(getattr(context, flag))
                        self.close.assert_not_called()
                    self.close.assert_called_once()
                    self.close.reset_mock()
                    with factory(Path("/unused"), self.provider) as borrowed:
                        self.assertFalse(getattr(borrowed, flag))
                    self.close.assert_not_called()

    def test_owned_context_primary_error_survives_close_failure(self):
        failure = ValueError("private operation detail")
        self.close.side_effect = CoreStorageUnavailable("private closure detail")
        with (
            patch.object(onboarding, "select_core_storage", return_value=self.selected),
            self.assertRaises(ValueError) as caught,
            onboarding.select_onboarding_storage(Path("/unused")),
        ):
            raise failure
        self.assertIs(caught.exception, failure)
        self.close.assert_called_once()

    def test_onboarding_read_materializes_before_closing_owner(self):
        result = object()
        observation = object()

        def acquire(provider):
            self.close.assert_not_called()
            self.assertIs(provider, self.provider)
            return observation

        def project(**kwargs):
            self.close.assert_called_once()
            self.assertIs(kwargs["observation"], observation)
            return result

        with (
            patch.object(onboarding_queries, "acquire_onboarding_observation", side_effect=acquire),
            patch.object(onboarding_queries, "project_onboarding_observation", side_effect=project),
        ):
            actual = onboarding_queries.inspect_onboarding(
                home=Path("/unused"), plugin_source_roots=()
            )
        self.assertIs(actual, result)
        self.close.assert_called_once()

    def test_retained_endpoint_owns_only_its_standalone_selection(self):
        target = "branespace.app.server.features.model_embedding_target_presets.composition.select_core_storage"
        with (
            patch(target, return_value=self.selected),
            AppModelEmbeddingTargetPresetEndpoint(
                app_home=Path("/unused"), plugin_source_roots=(), runtime_snapshot=object()
            ) as endpoint,
        ):
            self.assertIs(endpoint._storage_provider, self.provider)
            self.close.assert_not_called()
        self.close.assert_called_once()
        self.close.reset_mock()
        with AppModelEmbeddingTargetPresetEndpoint(
            app_home=Path("/unused"),
            plugin_source_roots=(),
            runtime_snapshot=object(),
            storage_provider=self.provider,
        ):
            pass
        self.close.assert_not_called()

    def test_embedding_session_exit_unknown_is_not_reclassified_by_owner_cleanup(self):
        manager = Transactions()
        failure = TransactionOutcomeUnknownError("private session outcome")
        session = SimpleNamespace(
            embedding_presets=object(), events=object(), transaction=manager.transaction
        )

        @contextmanager
        def open_session():
            yield session
            raise failure

        self.selected._services.conversations = SimpleNamespace(session=open_session)
        self.close.side_effect = CoreStorageUnavailable("private closure detail")
        with (
            self.assertRaises(TransactionOutcomeUnknownError) as caught,
            embedding.embedding_preset_composition(Path("/unused")),
        ):
            pass
        self.assertIs(caught.exception, failure)
        self.close.assert_called_once()
