from __future__ import annotations

import unittest
from pathlib import Path

from branespace.app.services.extensions.runtime import mount_plugin_runtime
from branespace.app.services.memory.operation_authority.authority_commands import (
    revoke_memory_observe_authority,
)
from branespace.app.services.memory.operation_databases.database_facets import (
    _MEMORY_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON,
    _MemoryOperationDatabaseFacetUnavailable,
    _prepare_memory_observe_database_facet,
    _prepare_memory_recall_database_facet,
    _PreparedMemoryOperationDatabaseFacet,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_PROVIDER_DATABASE_FACET_ID,
    MemoryProviderDatabaseMode,
)
from tests.support.memory.operations import operation_plans as plan_fixtures
from tests.support.memory.operations.operation_database import (
    _grant_exact_authority,
    _migration_path_from_source_root,
)


def _mount(fixture: plan_fixtures._Fixture):
    return mount_plugin_runtime(
        home=fixture.app_home,
        loading_result=fixture.runtime,
        source_roots=(fixture.source_root,),
    )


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
