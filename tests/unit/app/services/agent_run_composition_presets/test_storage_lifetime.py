"""Preset ownership and acknowledgement boundaries without remote storage."""

from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from branespace.app.runtime.storage import selection
from branespace.app.services.agents.composition_presets.storage import preset_write_storage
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
