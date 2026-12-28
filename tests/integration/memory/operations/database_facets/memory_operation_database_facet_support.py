from __future__ import annotations

import asyncio
import tempfile
import unittest
from contextlib import contextmanager, nullcontext
from pathlib import Path
from uuid import uuid4

from branespace.app.services.extensions.runtime import mount_plugin_runtime
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _VolatileMemoryActiveGenerationPin,
)
from branespace.app.services.memory.operation_contracts.observations import (
    _seal_memory_observe_envelope,
)
from branespace.app.services.memory.operation_databases.database_facets import (
    _MEMORY_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON,
    _MemoryOperationDatabaseFacetUnavailable,
    _open_memory_operation_database_facet,
    _prepare_memory_observe_database_facet,
)
from branespace.app.services.memory.provider_databases.corpus_binding import (
    observe_corpus_binding,
    recall_corpus_binding,
)
from branespace.kernel.domain.memory.memory_operations import (
    MemoryProviderDatabaseMode,
)
from branespace.kernel.ports.memory.corpus import MemoryCorpusOwner
from tests.support.memory.operations import operation_plans as plan_fixtures
from tests.support.memory.operations.operation_database import (
    _build_database_fixture,
    _grant_exact_authority,
    _observe_participant,
)


def _mount(fixture: plan_fixtures._Fixture):
    return mount_plugin_runtime(
        home=fixture.app_home,
        loading_result=fixture.runtime,
        source_roots=(fixture.source_root,),
    )


@contextmanager
def _database_fixture(root=None):
    """Mount on demand so participant preparation can run on either side of mounting."""
    with tempfile.TemporaryDirectory() if root is None else nullcontext(root) as tmpdir:
        fixture = _build_database_fixture(Path(tmpdir))
        mounted = None

        def mount():
            nonlocal mounted
            if mounted is None:
                mounted = _mount(fixture)
            return mounted

        try:
            yield fixture, mount
        finally:
            if mounted is None:
                fixture.runtime.close()
            else:
                asyncio.run(mounted.stop())


@contextmanager
def _observe_facet():
    with _database_fixture() as (fixture, mount):
        yield fixture, _prepare_observe_facet(fixture, mount(), _observe_participant(fixture))


def _prepare_observe_facet(fixture, mounted, participant):
    _grant_exact_authority(fixture, participant)
    return _prepare_memory_observe_database_facet(
        home=fixture.app_home,
        plugin_source_roots=(fixture.source_root,),
        mounted_runtime=mounted,
        participant=participant,
    )


def _open_selected_facet(prepared, *, use_current_generation=False):
    participant = prepared._participant
    causal_id = str(uuid4())
    pin = None
    if use_current_generation:
        provider = prepared._mounted_runtime.loading_result._publication_metadata.storage_provider
        owner = MemoryCorpusOwner(
            participant.provider.provider_plugin_id,
            participant.selection.memory_scope.memory_scope_id,
        )
        with provider.session(readonly=True) as session, session.read_snapshot():
            generation = session.memory_corpus.snapshot(owner=owner).generation
        if generation is None:
            raise AssertionError("The synthetic Observe must commit a generation before Recall")
        pin = _VolatileMemoryActiveGenerationPin(generation.generation_pin)
    try:
        if prepared._provider_database.binding.mode is MemoryProviderDatabaseMode.READ:
            binding = recall_corpus_binding(participant, causal_id, pin)
        else:
            envelope = _seal_memory_observe_envelope(
                text_inputs=("Synthetic observation",), causal_exclusion_id=causal_id
            )
            binding = observe_corpus_binding(participant, envelope, pin)
        return _open_memory_operation_database_facet(prepared, corpus_binding=binding)
    finally:
        if pin is not None:
            pin._revoke()


def _caller_manifest_path(fixture: plan_fixtures._Fixture) -> Path:
    return fixture.source_root / "memory_plan_caller" / "plugin.json"


def _assert_bridge_unavailable(test_case: unittest.TestCase, callback) -> None:
    with test_case.assertRaises(_MemoryOperationDatabaseFacetUnavailable) as raised:
        callback()
    test_case.assertEqual(
        str(raised.exception),
        _MEMORY_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON,
    )
