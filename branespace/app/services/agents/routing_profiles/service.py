"""Transport-neutral routing configuration; never invokes a router or target."""

from contextlib import contextmanager
from datetime import UTC, datetime

from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate
from branespace.app.services.agents.routing.inspection import (
    inspect_router_binding,
    list_router_bindings,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_FAMILY,
    new_preset_id,
    validate_preset_revision,
)
from branespace.kernel.domain.agents.presets.routing_presets import (
    ROUTING_PROFILE_CANDIDATE_FAMILIES,
    RoutingProfileCandidate,
    RoutingProfileDocument,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    sequential_preset_family,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyReservationState,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.composition_presets.routing import RoutingProfileCommands
from branespace.kernel.services.composition_presets.routing import (
    RoutingProfileConflict as DomainConflict,
)

from .candidates import resolve_routing_candidates
from .commands import RoutingCommand
from .errors import RoutingProfileConflict, RoutingProfileNotFound, RoutingProfileOutcomeUnknown


class RoutingProfiles:
    def __init__(
        self,
        *,
        home,
        storage_provider: ConversationStorageProvider,
        plugin_source_roots=(),
        mounted_runtime=None,
    ):
        if storage_provider is None:
            raise TypeError("Routing profiles require a storage provider.")
        self.home = resolve_home(home)
        self.storage_provider = storage_provider
        self.roots = tuple(plugin_source_roots)
        self.mounted = mounted_runtime

    def binding(self, provider_id, *, storage_session=None):
        return inspect_router_binding(
            self.home,
            provider_id,
            self.roots,
            self.mounted,
            storage_provider=self.storage_provider,
            storage_session=storage_session,
        )

    @contextmanager
    def read(self):
        with self.storage_provider.session(readonly=True) as session, session.read_snapshot():
            session.require_coherent_read()
            yield session

    @contextmanager
    def transaction(self):
        committed = False
        try:
            # Revalidation may enter the runtime callback gate. Take it before
            # the writer so a retained callback can finish its own database work.
            with plugin_runtime_callback_gate(), self.storage_provider.session() as session:
                with session.transaction() as scope:
                    session.require_participants(scope)
                    yield session, scope
                committed = True
        except TransactionOutcomeUnknownError:
            raise RoutingProfileOutcomeUnknown("routing_profile_command_unconfirmed") from None
        except Exception:
            if committed:
                raise RoutingProfileOutcomeUnknown("routing_profile_command_unconfirmed") from None
            raise

    def get(self, profile_id, *, session=None):
        if session is None:
            with self.read() as selected:
                return self.get(profile_id, session=selected)
        session.require_coherent_read()
        record = session.routing_profiles.get(profile_id)
        if record is None:
            raise RoutingProfileNotFound("routing_profile_not_found")
        return record

    def list(self, *, limit=50, after_profile_id=None):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Invalid routing Profile page size.")
        with self.read() as session:
            rows = session.routing_profiles.list_records(
                limit=limit + 1, after_profile_id=after_profile_id
            )
        return rows[:limit], None if len(rows) <= limit else rows[limit - 1].profile_id

    def choices(self):
        bindings = list_router_bindings(
            self.home, self.roots, self.mounted, storage_provider=self.storage_provider
        )
        destinations = []
        with self.read() as session:
            for basic, store in (
                (True, session.presets),
                (False, session.agent_profile_presets),
            ):
                after = None
                while True:
                    page = store.list_records(
                        limit=100, after_preset_id=after, include_deleted=False
                    )
                    for item in page:
                        family = (
                            AGENT_RUN_COMPOSITION_PRESET_FAMILY
                            if basic
                            else sequential_preset_family(item.document)
                        )
                        if family in ROUTING_PROFILE_CANDIDATE_FAMILIES:
                            destinations.append((family, item))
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
        compaction_provider_id=None,
        compaction_provider_plugin_id=None,
        context_strategy="compact",
        recent_context_tokens=20_000,
        preparation_timeout_seconds=300,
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
                compaction_provider_id=compaction_provider_id,
                compaction_provider_plugin_id=compaction_provider_plugin_id,
                context_strategy=context_strategy,
                recent_context_tokens=recent_context_tokens,
                preparation_timeout_seconds=preparation_timeout_seconds,
            )
        command = RoutingCommand(operation, command_origin, idempotency_key, payload)
        with self.read() as session:
            duplicate = command.completed(session.idempotency)
            if duplicate is not None:
                return session.routing_profiles.record_at_event(duplicate.trace_event_id), False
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
                compaction_provider_id,
                compaction_provider_plugin_id,
                context_strategy,
                recent_context_tokens,
                preparation_timeout_seconds,
            )
        )
        profile_id = new_preset_id() if operation == "create" else profile_id
        with self.transaction() as (session, transaction_scope):
            store = session.routing_profiles
            reservation = command.reserve(session.idempotency)
            if reservation.state is CommandIdempotencyReservationState.DUPLICATE_COMPLETED:
                result = store.record_at_event(reservation.record.trace_event_id), False
            else:
                if binding is not None:
                    binding.require_current(session, scope=transaction_scope)
                    resolve_routing_candidates(candidates, session=session)
                try:
                    mutation = RoutingProfileCommands(
                        profiles=store,
                        events=session.events,
                        transactions=session.transactions,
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
                    binding.require_current(session, scope=transaction_scope)
                event_id, sequence = store.event_for_revision(profile_id, mutation.record.revision)
                command.complete(session.idempotency, reservation, event_id, sequence)
                result = mutation.record, mutation.changed
        try:
            with self.read() as session:
                receipt = command.completed(session.idempotency)
                if (
                    receipt is None
                    or session.routing_profiles.record_at_event(receipt.trace_event_id) != result[0]
                ):
                    raise ValueError
        except Exception:
            raise RoutingProfileOutcomeUnknown("routing_profile_command_unconfirmed") from None
        return result
