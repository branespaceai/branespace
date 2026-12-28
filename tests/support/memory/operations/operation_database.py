from __future__ import annotations

from pathlib import Path

from branespace.app.services.memory.operation_authority.authority_commands import (
    grant_memory_observe_authority,
    grant_memory_recall_authority,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObserveParticipant,
    PreparedMemoryRecallParticipant,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.memory.operations import operation_plans as plan_fixtures


def _build_database_fixture(root: Path) -> plan_fixtures._Fixture:
    return plan_fixtures._build_fixture(root, with_provider_databases=True)


def _observe_participant(fixture: plan_fixtures._Fixture):
    return plan_fixtures._prepare_observe_participant(
        fixture,
        plan_fixtures._observe_selection(
            fixture,
            provider_number=1,
            ordinal=3,
        ),
    )


def _recall_participant(fixture: plan_fixtures._Fixture):
    return plan_fixtures._prepare_recall_participant(
        fixture,
        plan_fixtures._recall_selection(
            fixture,
            provider_number=1,
            ordinal=5,
        ),
    )


def _grant_exact_authority(fixture, participant) -> None:
    arguments = {
        "home": fixture.app_home,
        "storage_provider": fixture.runtime._publication_metadata.storage_provider,
        "caller_plugin_id": participant.binding.caller_plugin_id,
        "selection": participant.selection,
        "command_origin": LOCAL_CLI_COMMAND_ORIGIN,
        "plugin_source_roots": (fixture.source_root,),
    }
    if type(participant) is PreparedMemoryObserveParticipant:
        grant_memory_observe_authority(**arguments)
    elif type(participant) is PreparedMemoryRecallParticipant:
        grant_memory_recall_authority(**arguments)
    else:
        raise TypeError("unsupported Memory participant fixture")
