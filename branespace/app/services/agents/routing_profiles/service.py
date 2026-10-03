"""Transport-neutral routing configuration; never invokes a router or target."""

from contextlib import closing
from datetime import UTC, datetime

from branespace.app.services.agents.routing.inspection import (
    inspect_router_binding,
    list_router_bindings,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.transactions import (
    runtime_currentness_transaction,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.agents.composition_presets.store import (
    SQLiteAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.agents.routing_presets.store import SQLiteRoutingProfileStore
from branespace.data_layer.sqlite.agents.sequential_presets.store import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_FAMILY,
    new_preset_id,
    validate_preset_revision,
)
from branespace.kernel.domain.agents.presets.routing_presets import (
    RoutingProfileCandidate,
    RoutingProfileDocument,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyReservationState,
)
from branespace.kernel.services.composition_presets.routing import RoutingProfileCommands
from branespace.kernel.services.composition_presets.routing import (
    RoutingProfileConflict as DomainConflict,
)

from .candidates import resolve_routing_candidates
from .commands import RoutingCommand
from .errors import RoutingProfileConflict, RoutingProfileNotFound, RoutingProfileOutcomeUnknown


class RoutingProfiles:
    def __init__(self, *, home, plugin_source_roots=(), mounted_runtime=None):
        self.home = resolve_home(home)
        self.roots = tuple(plugin_source_roots)
        self.mounted = mounted_runtime
        self.database = database_path(self.home)

    def binding(self, provider_id):
        return inspect_router_binding(self.home, provider_id, self.roots, self.mounted)

    def get(self, profile_id, *, connection=None):
        if connection is None:
            with (
                closing(connect_readonly_database(self.database)) as database,
                sqlite_read_snapshot(database),
            ):
                return self.get(profile_id, connection=database)
        record = SQLiteRoutingProfileStore(connection).get(profile_id)
        if record is None:
            raise RoutingProfileNotFound("routing_profile_not_found")
        return record

    def list(self, *, limit=50, after_profile_id=None):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Invalid routing Profile page size.")
        with (
            closing(connect_readonly_database(self.database)) as database,
            sqlite_read_snapshot(database),
        ):
            rows = SQLiteRoutingProfileStore(database).list_records(
                limit=limit + 1, after_profile_id=after_profile_id
            )
        return rows[:limit], None if len(rows) <= limit else rows[limit - 1].profile_id

    def choices(self):
        bindings = list_router_bindings(self.home, self.roots, self.mounted)
        destinations = []
        with (
            closing(connect_readonly_database(self.database)) as database,
            sqlite_read_snapshot(database),
        ):
            for family, store in (
                (
                    AGENT_RUN_COMPOSITION_PRESET_FAMILY,
                    SQLiteAgentRunCompositionPresetStore(database),
                ),
                (
                    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
                    SQLiteSequentialAgentRunCompositionPresetStore(database),
                ),
            ):
                after = None
                while True:
                    kwargs = (
                        {}
                        if family == AGENT_RUN_COMPOSITION_PRESET_FAMILY
                        else {"function_tools_only": True}
                    )
                    page = store.list_records(
                        limit=100, after_preset_id=after, include_deleted=False, **kwargs
                    )
                    destinations.extend((family, item) for item in page)
                    if len(page) < 100:
                        break
                    after = page[-1].preset_id
        return bindings, tuple(destinations)

    def mutate(
        self,
        *,
        operation,
        idempotency_key,
        command_origin,
        profile_id=None,
        expected_revision=None,
        display_name=None,
        router_provider_id=None,
        candidates=None,
        fallback_alias=None,
    ):
        if operation not in {"create", "replace", "delete"}:
            raise ValueError("Invalid routing command.")
        if operation != "create":
            validate_preset_revision(expected_revision)
        payload = {"profile_id": profile_id, "expected_revision": expected_revision}
        if operation != "delete":
            candidates = tuple(
                item if type(item) is RoutingProfileCandidate else RoutingProfileCandidate(**item)
                for item in candidates
            )
            payload.update(
                display_name=display_name,
                router_provider_id=router_provider_id,
                candidates=[
                    {name: getattr(item, name) for name in item.__dataclass_fields__}
                    for item in candidates
                ],
                fallback_alias=fallback_alias,
            )
        command = RoutingCommand(operation, command_origin, idempotency_key, payload)
        with closing(connect_readonly_database(self.database)) as database:
            duplicate = command.completed(database)
            if duplicate is not None:
                return SQLiteRoutingProfileStore(database).record_at_event(
                    duplicate.trace_event_id
                ), False
        binding = None if operation == "delete" else self.binding(router_provider_id)
        document = (
            None
            if binding is None
            else RoutingProfileDocument(
                display_name,
                binding.provider_id,
                binding.plugin_id,
                binding.manifest_digest,
                binding.runtime_artifact_revision,
                binding.settings_revision,
                candidates,
                fallback_alias,
            )
        )
        profile_id = new_preset_id() if operation == "create" else profile_id
        with closing(connect_existing_database(self.database)) as database:
            transactions = SQLiteUnitOfWork(database)
            store = SQLiteRoutingProfileStore(database)
            with runtime_currentness_transaction(transactions) as transaction_scope:
                reservation = command.reserve(database)
                if reservation.state is CommandIdempotencyReservationState.DUPLICATE_COMPLETED:
                    result = store.record_at_event(reservation.record.trace_event_id), False
                else:
                    if binding is not None:
                        binding.require_current(database)
                        resolve_routing_candidates(self.home, candidates, connection=database)
                    try:
                        mutation = RoutingProfileCommands(
                            profiles=store,
                            events=SQLiteEventStore(database),
                            transactions=transactions,
                        ).mutate_in_current_transaction(
                            scope=transaction_scope,
                            operation=operation,
                            profile_id=profile_id,
                            document=document,
                            expected_revision=expected_revision,
                            timestamp=datetime.now(UTC)
                            .isoformat(timespec="milliseconds")
                            .replace("+00:00", "Z"),
                            command_origin=command_origin,
                            actor_id="local.node.operator",
                        )
                    except DomainConflict:
                        raise RoutingProfileConflict("routing_profile_revision_changed") from None
                    if binding is not None:
                        binding.require_current(database)
                    event_id, sequence = store.event_for_revision(
                        profile_id, mutation.record.revision
                    )
                    command.complete(database, reservation, event_id, sequence)
                    result = mutation.record, mutation.changed
        try:
            with closing(connect_readonly_database(self.database)) as database:
                receipt = command.completed(database)
                if (
                    receipt is None
                    or SQLiteRoutingProfileStore(database).record_at_event(receipt.trace_event_id)
                    != result[0]
                ):
                    raise ValueError
        except Exception:
            raise RoutingProfileOutcomeUnknown("routing_profile_command_unconfirmed") from None
        return result
