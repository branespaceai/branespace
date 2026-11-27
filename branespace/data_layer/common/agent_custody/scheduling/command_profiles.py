"""Exact historical command-profile facts for one detached schedule collection."""

from branespace.kernel.domain.agents.presets.captured import (
    model_profile_snapshot,
    routing_profile_snapshot,
    sequential_profile_snapshot,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
    SequentialAgentRunFunctionToolPresetDocument,
)
from branespace.kernel.domain.substrate.objects import ObjectStoreIntegrityError


class CommandProfiles:
    def __init__(self, reader, ordinary, tools, routers, binding_rows):
        model_revisions = {row["profile_revision"] for row in ordinary.values()}
        tool_revisions = {row["profile_revision"] for row in tools.values()}
        agent_revisions = {row["sequential_revision"] for row in ordinary.values()} - {None}
        router_revisions = {row["profile_revision"] for row in routers.values()}
        self.model_rows = self._rows(reader, "captured_model_profile_revisions", model_revisions)
        self.agent_rows = self._rows(
            reader, "captured_sequential_profile_revisions", tool_revisions | agent_revisions
        )
        self.router_rows = self._rows(
            reader, "captured_routing_profile_revisions", router_revisions
        )
        event_ids = {
            row["source_event_id"]
            for rows in (self.model_rows, self.agent_rows, self.router_rows)
            for row in rows.values()
        }
        event_ids.update(row["source_event_id"] for rows in binding_rows.values() for row in rows)
        self.events = reader.events(event_ids)
        self.models = {revision: self._model(row) for revision, row in self.model_rows.items()}
        self.agents = {
            revision: self._agent(row, function_tools=revision in tool_revisions)
            for revision, row in self.agent_rows.items()
        }
        self.routers = {revision: self._router(row) for revision, row in self.router_rows.items()}
        # Router commands can retain alternatives from several exact tool profiles.
        # A profile is shared by all definitions selecting the same revision.
        selected_router_revisions = {
            row["profile_revision"] for identity, row in routers.items() if binding_rows[identity]
        }
        required = {
            (candidate.preset_id, candidate.preset_revision)
            for revision, profile in self.routers.items()
            if revision in selected_router_revisions
            for candidate in profile.document.candidates
            if candidate.family == SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY
        }
        missing = {revision for _, revision in required} - set(self.agent_rows)
        rows = self._rows(reader, "captured_sequential_profile_revisions", missing)
        self.events.update(reader.events({row["source_event_id"] for row in rows.values()}))
        self.agent_rows.update(rows)
        self.agents.update(
            {revision: self._agent(row, function_tools=True) for revision, row in rows.items()}
        )
        for preset_id, revision in required:
            self.agent(preset_id, revision, function_tools=True)

    @staticmethod
    def _rows(reader, table, revisions):
        rows = {row["revision"]: row for row in reader.selected(table, "revision", revisions)}
        if set(rows) != set(revisions):
            raise ObjectStoreIntegrityError("Captured profile reference is unavailable.")
        return rows

    def _model(self, row):
        event = self.events.get(row["source_event_id"])
        try:
            profile = model_profile_snapshot(event)
        except ValueError, KeyError, TypeError:
            raise ObjectStoreIntegrityError("Captured profile fact is invalid.") from None
        expected = dict(
            revision=profile.revision,
            preset_id=profile.preset_id,
            source_event_id=event.id,
            **{
                name: getattr(profile.document, name)
                for name in profile.document.__dataclass_fields__
            },
        )
        if row != expected:
            raise ObjectStoreIntegrityError("Captured profile identity conflicts.")
        return profile

    def _agent(self, row, *, function_tools):
        event = self.events.get(row["source_event_id"])
        try:
            profile = sequential_profile_snapshot(event, function_tools=function_tools)
        except ValueError, KeyError, TypeError:
            raise ObjectStoreIntegrityError("Captured Agent snapshot is invalid.") from None
        if row != dict(
            preset_id=profile.preset_id, revision=profile.revision, source_event_id=event.id
        ):
            raise ObjectStoreIntegrityError("Captured Agent identity conflicts.")
        return profile

    def _router(self, row):
        event = self.events.get(row["source_event_id"])
        try:
            profile = routing_profile_snapshot(event)
        except ValueError, KeyError, TypeError:
            raise ObjectStoreIntegrityError("Captured router snapshot is invalid.") from None
        if row != dict(
            profile_id=profile.profile_id, revision=profile.revision, source_event_id=event.id
        ):
            raise ObjectStoreIntegrityError("Captured router identity conflicts.")
        return profile

    def agent(self, preset_id, revision, *, function_tools):
        profile = self.agents.get(revision)
        if profile is None or profile.preset_id != preset_id or profile.revision != revision:
            raise ObjectStoreIntegrityError("Captured Agent reference is unavailable.")
        # An ordinary Agent and a function-tool Agent are distinct admitted families.
        if (
            type(profile.document) is SequentialAgentRunFunctionToolPresetDocument
        ) != function_tools:
            raise ObjectStoreIntegrityError("Captured Agent family differs from the command.")
        return profile

    def choices(self, kind, revision, binding_ids):
        if not binding_ids:
            return {}, {}
        if kind == "function_tools":
            profiles = ((self.agents[revision], self.agent_rows[revision]["source_event_id"]),)
        else:
            profiles = tuple(
                (
                    self.agents[candidate.preset_revision],
                    self.agent_rows[candidate.preset_revision]["source_event_id"],
                )
                for candidate in self.routers[revision].document.candidates
                if candidate.family == SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY
            )
        choices = {binding_id: {} for binding_id in binding_ids}
        witnesses = {event_id: profile for profile, event_id in profiles}
        for profile, _ in profiles:
            for binding in profile.document.function_tool_bindings.bindings:
                binding_id = binding.payload["binding_id"]
                if binding_id in choices:
                    choices[binding_id].setdefault(binding.digest, binding)
        if any(not values for values in choices.values()):
            raise ObjectStoreIntegrityError("Read request has no captured destination binding.")
        return choices, witnesses

    def verify_binding(self, row, binding, witnesses):
        if (
            row["binding_digest"] != binding.digest
            or row["binding_id"] != binding.payload["binding_id"]
        ):
            raise ObjectStoreIntegrityError("Captured read binding is unavailable.")
        event_id = row["source_event_id"]
        if event_id not in witnesses:
            try:
                witnesses[event_id] = sequential_profile_snapshot(
                    self.events.get(event_id), function_tools=True
                )
            except ValueError, KeyError, TypeError:
                raise ObjectStoreIntegrityError("Captured binding witness is invalid.") from None
        items = witnesses[event_id].document.function_tool_bindings.bindings
        position = row["binding_position"]
        if (
            type(position) is not int
            or not 1 <= position <= len(items)
            or items[position - 1].digest != binding.digest
        ):
            raise ObjectStoreIntegrityError("Captured binding proof differs from selected tool.")
