"""Normalized router fields and exact historical destination references."""

from branespace.data_layer.common.agent_custody.routing_profiles.fields import (
    SCALARS as _SCALARS,
)
from branespace.data_layer.common.agent_custody.routing_profiles.fields import (
    agent_reference,
    capture_destinations,
    destination_identity,
    read_candidates,
    witnessed_record,
)
from branespace.data_layer.sqlite.agents.pending_inputs.content import (
    SQLiteManagedInputContentStore,
)
from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_FAMILY,
)
from branespace.kernel.domain.substrate.objects import ObjectStoreIntegrityError


class RoutingProfileFields:
    def __init__(self, connection, transactions=None):
        # Reuse this adapter's existing historical revision custody. No command
        # body, current-profile admission or effect operation is involved.
        self._models = SQLiteManagedInputContentStore(
            connection, transactions, content=None, presets=None, require_readable=None
        )

    def _root(self, profile_id):
        return self._models._row("SELECT * FROM routing_profiles WHERE profile_id=?", (profile_id,))

    def _candidates(self, profile_id):
        return self._models._rows(
            "SELECT * FROM routing_profile_candidates WHERE profile_id=? ORDER BY position LIMIT 33",
            (profile_id,),
        )

    def _destination(self, *, model_revision, sequential_revision, capture=False, candidate=None):
        if (model_revision is None) == (sequential_revision is None):
            raise ObjectStoreIntegrityError("Routing destination reference is invalid.")
        models = self._models
        if model_revision is not None:
            if capture:
                models.capture_profile(candidate.preset_id, model_revision, historical=True)
            found = models._row(
                "SELECT preset_id FROM captured_model_profile_revisions WHERE revision=?",
                (model_revision,),
            )
            if found is None:
                raise ObjectStoreIntegrityError("Routing model revision is unavailable.")
            profile = models.profile_reference(found["preset_id"], model_revision)
            family = AGENT_RUN_COMPOSITION_PRESET_FAMILY
        else:
            found = models._row(
                "SELECT * FROM captured_sequential_profile_revisions WHERE revision=?",
                (sequential_revision,),
            )
            family, profile, event = agent_reference(
                models, found, sequential_revision, capture=capture, candidate=candidate
            )
            if found is None:
                models._execute(
                    "INSERT INTO captured_sequential_profile_revisions(revision,preset_id,source_event_id) "
                    "VALUES (?,?,?)",
                    (profile.revision, profile.preset_id, event.id),
                )
        return destination_identity(family, profile, candidate)

    def read(self, profile_id):
        root = self._root(profile_id)
        if root is None:
            return None
        rows = self._candidates(profile_id)
        candidates = read_candidates(self, rows)
        fallback = self._models._row(
            "SELECT alias FROM routing_profile_fallbacks WHERE profile_id=?", (profile_id,)
        )
        return witnessed_record(self, root, candidates, fallback)

    def save(self, record, event_id):
        references = capture_destinations(self, record)
        models = self._models
        models._execute(
            "DELETE FROM routing_profile_fallbacks WHERE profile_id=?", (record.profile_id,)
        )
        models._execute(
            "DELETE FROM routing_profile_candidates WHERE profile_id=?", (record.profile_id,)
        )
        values = dict(record.payload)
        values.pop("document")
        values.update(record.document.payload, source_event_id=event_id)
        if self._root(record.profile_id) is None:
            models._execute(
                "INSERT INTO routing_profiles("
                + ",".join(_SCALARS)
                + ") VALUES ("
                + "?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?"
                + ")",
                tuple(values[name] for name in _SCALARS),
            )
        else:
            models._execute(
                "UPDATE routing_profiles SET "
                + "revision=?,status=?,created_at=?,updated_at=?,deleted_at=?,display_name=?,r"
                "outer_provider_id=?,router_plugin_id=?,router_manifest_digest=?,router_runt"
                "ime_artifact_revision=?,router_settings_revision=?,compaction_provider_id=?"
                ",compaction_provider_plugin_id=?,context_strategy=?,recent_context_tokens=?"
                ",preparation_timeout_seconds=?,source_event_id=?" + " WHERE profile_id=?",
                tuple(values[name] for name in _SCALARS[1:]) + (record.profile_id,),
            )
        for position, (candidate, pair) in enumerate(
            zip(record.document.candidates, references, strict=True), 1
        ):
            models._execute(
                "INSERT INTO routing_profile_candidates(profile_id,position,alias,model_revision,"
                "sequential_revision,description) "
                "VALUES (?,?,?,?,?,?)",
                (record.profile_id, position, candidate.alias, *pair, candidate.description),
            )
        if record.document.fallback_alias is not None:
            models._execute(
                "INSERT INTO routing_profile_fallbacks(profile_id,alias) VALUES (?,?)",
                (record.profile_id, record.document.fallback_alias),
            )
