from __future__ import annotations

import asyncio
import tempfile
import unittest
from contextlib import contextmanager, nullcontext
from pathlib import Path
from uuid import uuid4

from branespace.app.services.extensions.runtime import mount_plugin_runtime
from branespace.app.services.memory.operation_authority.authority_commands import (
    revoke_memory_observe_authority,
)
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
    _prepare_memory_recall_database_facet,
    _PreparedMemoryOperationDatabaseFacet,
)
from branespace.app.services.memory.provider_databases.corpus_binding import (
    observe_corpus_binding,
    recall_corpus_binding,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_PROVIDER_DATABASE_FACET_ID,
    MemoryProviderDatabaseMode,
)
from branespace.kernel.ports.memory.corpus import MemoryCorpusOwner
from tests.support.memory.operations import operation_plans as plan_fixtures
from tests.support.memory.operations.operation_database import (
    _build_database_fixture,
    _grant_exact_authority,
    _migration_path_from_source_root,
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


def _prepare_recall_facet(fixture, mounted, participant):
    _grant_exact_authority(fixture, participant)
    return _prepare_memory_recall_database_facet(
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


def _revoke_exact_observe_authority(fixture, participant) -> None:
    revoke_memory_observe_authority(
        storage_provider=fixture.runtime._publication_metadata.storage_provider,
        home=fixture.app_home,
        caller_plugin_id=participant.binding.caller_plugin_id,
        selection=participant.selection,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        plugin_source_roots=(fixture.source_root,),
    )


def _migration_path(fixture, *, provider_number: int) -> Path:
    return _migration_path_from_source_root(
        fixture.source_root,
        provider_number=provider_number,
    )


def _caller_manifest_path(fixture: plan_fixtures._Fixture) -> Path:
    return fixture.source_root / "memory_plan_caller" / "plugin.json"


def _assert_exact_link(
    test_case: unittest.TestCase,
    prepared: _PreparedMemoryOperationDatabaseFacet,
    mode: MemoryProviderDatabaseMode,
) -> None:
    participant = prepared._participant
    database_binding = prepared._provider_database.binding
    test_case.assertEqual(database_binding.facet_id, MEMORY_PROVIDER_DATABASE_FACET_ID)
    test_case.assertEqual(database_binding.provider_id, participant.binding.provider_id)
    test_case.assertEqual(
        database_binding.provider_plugin_id,
        participant.binding.provider_plugin_id,
    )
    test_case.assertEqual(database_binding.capability_name, participant.binding.capability_name)
    test_case.assertEqual(
        database_binding.contract_steward_plugin_id,
        participant.provider_contract.steward_plugin_id,
    )
    test_case.assertEqual(
        database_binding.contract_id,
        participant.provider_contract.contract_id,
    )
    test_case.assertEqual(
        database_binding.contract_digest,
        participant.provider_contract.contract_digest,
    )
    test_case.assertEqual(
        database_binding.activated_manifest_digest,
        participant.provider_activation.manifest_digest,
    )
    test_case.assertEqual(
        database_binding.runtime_artifact_revision,
        participant.provider_activation.runtime_artifact_revision,
    )
    test_case.assertEqual(
        database_binding.operation_binding_digest,
        participant.binding.digest,
    )
    test_case.assertIs(database_binding.mode, mode)


def _assert_bridge_unavailable(test_case: unittest.TestCase, callback) -> None:
    with test_case.assertRaises(_MemoryOperationDatabaseFacetUnavailable) as raised:
        callback()
    test_case.assertEqual(
        str(raised.exception),
        _MEMORY_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON,
    )
