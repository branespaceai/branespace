"""Canonical configuration lookup, not destination runtime or effect authority."""

from contextlib import closing
from dataclasses import dataclass

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.agents.composition_presets.store import (
    SQLiteAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.agents.sequential_presets.store import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_EXECUTION_PROFILE,
    AGENT_RUN_COMPOSITION_PRESET_FAMILY,
)
from branespace.kernel.domain.agents.presets.routing_presets import RoutingProfileCandidate
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunFunctionToolPresetDocument,
    sequential_preset_execution_profile,
)

from .errors import RoutingProfileConflict


@dataclass(frozen=True, slots=True)
class CanonicalRoutingCandidate:
    alias: str
    family: str
    record: object
    execution_profile: str


def resolve_routing_candidates(home, candidates, *, connection=None):
    if connection is None:
        with (
            closing(connect_readonly_database(database_path(resolve_home(home)))) as database,
            sqlite_read_snapshot(database),
        ):
            return resolve_routing_candidates(home, candidates, connection=database)
    result = []
    for candidate in candidates:
        if type(candidate) is not RoutingProfileCandidate:
            raise ValueError("Routing candidate must be exact saved configuration.")
        basic = candidate.family == AGENT_RUN_COMPOSITION_PRESET_FAMILY
        store = (
            SQLiteAgentRunCompositionPresetStore(connection)
            if basic
            else SQLiteSequentialAgentRunCompositionPresetStore(connection)
        )
        record = store.get(candidate.preset_id)
        if (
            record is None
            or record.status.value != "active"
            or record.revision != candidate.preset_revision
            or not basic
            and type(record.document) is not SequentialAgentRunFunctionToolPresetDocument
        ):
            raise RoutingProfileConflict("routing_destination_changed")
        result.append(
            CanonicalRoutingCandidate(
                candidate.alias,
                candidate.family,
                record,
                AGENT_RUN_COMPOSITION_PRESET_EXECUTION_PROFILE
                if basic
                else sequential_preset_execution_profile(record.document),
            )
        )
    return tuple(result)
