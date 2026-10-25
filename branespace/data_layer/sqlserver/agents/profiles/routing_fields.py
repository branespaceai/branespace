"""Normalized router fields and exact historical destination references."""

from branespace.data_layer.sqlserver.agents.inputs.content import SQLServerManagedInputContentStore
from branespace.kernel.domain.agents.presets.captured import sequential_profile_snapshot
from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_FAMILY,
)
from branespace.kernel.domain.agents.presets.routing_presets import (
    ROUTING_PROFILE_CANDIDATE_FAMILIES,
    ROUTING_PROFILE_EVENT_PREFIX,
    ROUTING_PROFILE_EVENT_SOURCE,
    ROUTING_PROFILE_FAMILY,
    RoutingProfileCandidate,
    RoutingProfileDocument,
    RoutingProfileRecord,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.objects import ObjectStoreIntegrityError

_SCALARS = (
    "profile_id",
    "revision",
    "status",
    "created_at",
    "updated_at",
    "deleted_at",
    "display_name",
    "router_provider_id",
    "router_plugin_id",
    "router_manifest_digest",
    "router_runtime_artifact_revision",
    "router_settings_revision",
    "compaction_provider_id",
    "compaction_provider_plugin_id",
    "context_strategy",
    "recent_context_tokens",
    "preparation_timeout_seconds",
    "source_event_id",
)


class RoutingProfileFields:
    def __init__(self, connection, transactions=None):
        # Reuse this adapter's existing historical revision custody. No command
        # body, current-profile admission or effect operation is involved.
        self._models = SQLServerManagedInputContentStore(
            connection, transactions, content=None, presets=None, require_readable=None
        )

    def _root(self, profile_id):
        return self._models._row(
            "SELECT * FROM routing_profiles WHERE profile_id=%(1)s", (profile_id,)
        )

    def _candidates(self, profile_id):
        return self._models._rows(
            "SELECT * FROM routing_profile_candidates WHERE profile_id=%(1)s ORDER BY position "
            "OFFSET 0 ROWS FETCH NEXT 33 ROWS ONLY",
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
                "SELECT preset_id FROM captured_model_profile_revisions WHERE revision=%(1)s",
                (model_revision,),
            )
            if found is None:
                raise ObjectStoreIntegrityError("Routing model revision is unavailable.")
            profile = models.profile_reference(found["preset_id"], model_revision)
            family = AGENT_RUN_COMPOSITION_PRESET_FAMILY
        else:
            found = models._row(
                "SELECT * FROM captured_sequential_profile_revisions WHERE revision=%(1)s",
                (sequential_revision,),
            )
            if found is None:
                if not capture:
                    raise ObjectStoreIntegrityError("Routing Agent revision is unavailable.")
                event = models._profile_event(
                    candidate.preset_id,
                    sequential_revision,
                    source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                )
            else:
                event = models._events.get_event(found["source_event_id"])
            try:
                family = event.payload["family"]
                profile = sequential_profile_snapshot(
                    event, function_tools=family == SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY
                )
            except AttributeError, ValueError, KeyError, TypeError:
                raise ObjectStoreIntegrityError("Routing Agent revision is invalid.") from None
            expected = dict(
                revision=profile.revision, preset_id=profile.preset_id, source_event_id=event.id
            )
            if (
                family not in ROUTING_PROFILE_CANDIDATE_FAMILIES
                or profile.revision != sequential_revision
            ):
                raise ObjectStoreIntegrityError("Routing Agent family or revision is invalid.")
            if found is not None and found != expected:
                raise ObjectStoreIntegrityError("Routing Agent reference conflicts.")
            if found is None:
                models._execute(
                    "INSERT INTO captured_sequential_profile_revisions(revision,preset_id,source_event_id) "
                    "VALUES (%(1)s,%(2)s,%(3)s)",
                    (profile.revision, profile.preset_id, event.id),
                )
        if candidate is not None and (family, profile.preset_id, profile.revision) != (
            candidate.family,
            candidate.preset_id,
            candidate.preset_revision,
        ):
            raise ObjectStoreIntegrityError(
                "Routing destination differs from its captured profile."
            )
        return family, profile.preset_id, profile.revision

    def read(self, profile_id):
        root = self._root(profile_id)
        if root is None:
            return None
        rows = self._candidates(profile_id)
        if not 1 <= len(rows) <= 32 or [v["position"] for v in rows] != list(
            range(1, len(rows) + 1)
        ):
            raise ObjectStoreIntegrityError("Routing candidate order is invalid.")
        candidates = tuple(
            RoutingProfileCandidate(
                row["alias"],
                *self._destination(
                    model_revision=row["model_revision"],
                    sequential_revision=row["sequential_revision"],
                ),
                row["description"] or "",
            )
            for row in rows
        )
        fallback = self._models._row(
            "SELECT alias FROM routing_profile_fallbacks WHERE profile_id=%(1)s", (profile_id,)
        )
        document = RoutingProfileDocument(
            **{
                name: root[name]
                for name in RoutingProfileDocument.__dataclass_fields__
                if name not in {"candidates", "fallback_alias"}
            },
            candidates=candidates,
            fallback_alias=None if fallback is None else fallback["alias"],
        )
        record = RoutingProfileRecord(
            **{
                name: root[name]
                for name in RoutingProfileRecord.__dataclass_fields__
                if name != "document"
            },
            document=document,
        )
        event = self._models._events.get_event(root["source_event_id"])
        payload = {} if event is None else to_json_compatible(event.payload)
        if (
            event is None
            or event.source != ROUTING_PROFILE_EVENT_SOURCE
            or event.event_type
            not in {
                ROUTING_PROFILE_EVENT_PREFIX + kind for kind in ("created", "replaced", "deleted")
            }
            or set(payload)
            != {"family", "profile_id", "previous_revision", "command_origin", "record"}
            or payload["family"] != ROUTING_PROFILE_FAMILY
            or payload["profile_id"] != record.profile_id
            or payload["record"] != record.payload
        ):
            raise ObjectStoreIntegrityError(
                "Routing projection differs from its canonical witness."
            )
        return record

    def save(self, record, event_id):
        references = []
        for candidate in record.document.candidates:
            basic = candidate.family == AGENT_RUN_COMPOSITION_PRESET_FAMILY
            pair = (
                candidate.preset_revision if basic else None,
                None if basic else candidate.preset_revision,
            )
            self._destination(
                model_revision=pair[0],
                sequential_revision=pair[1],
                capture=True,
                candidate=candidate,
            )
            references.append(pair)
        models = self._models
        models._execute(
            "DELETE FROM routing_profile_fallbacks WHERE profile_id=%(1)s", (record.profile_id,)
        )
        models._execute(
            "DELETE FROM routing_profile_candidates WHERE profile_id=%(1)s", (record.profile_id,)
        )
        values = dict(record.payload)
        values.pop("document")
        values.update(record.document.payload, source_event_id=event_id)
        if self._root(record.profile_id) is None:
            models._execute(
                "INSERT INTO routing_profiles("
                + ",".join(_SCALARS)
                + ") VALUES ("
                + "%(1)s,%(2)s,%(3)s,%(4)s,%(5)s,%(6)s,%(7)s,%(8)s,%(9)s,%(10)s,%(11)s,%(12)s,"
                "%(13)s,%(14)s,%(15)s,%(16)s,%(17)s,%(18)s" + ")",
                tuple(values[name] for name in _SCALARS),
            )
        else:
            models._execute(
                "UPDATE routing_profiles SET "
                + "revision=%(1)s,status=%(2)s,created_at=%(3)s,updated_at=%(4)s,deleted_at=%("
                "5)s,display_name=%(6)s,router_provider_id=%(7)s,router_plugin_id=%(8)s,rout"
                "er_manifest_digest=%(9)s,router_runtime_artifact_revision=%(10)s,router_set"
                "tings_revision=%(11)s,compaction_provider_id=%(12)s,compaction_provider_plu"
                "gin_id=%(13)s,context_strategy=%(14)s,recent_context_tokens=%(15)s,preparat"
                "ion_timeout_seconds=%(16)s,source_event_id=%(17)s" + " WHERE profile_id=%(18)s",
                tuple(values[name] for name in _SCALARS[1:]) + (record.profile_id,),
            )
        for position, (candidate, pair) in enumerate(
            zip(record.document.candidates, references, strict=True), 1
        ):
            models._execute(
                "INSERT INTO routing_profile_candidates(profile_id,position,alias,model_revision,"
                "sequential_revision,description) "
                "VALUES (%(1)s,%(2)s,%(3)s,%(4)s,%(5)s,%(6)s)",
                (record.profile_id, position, candidate.alias, *pair, candidate.description),
            )
        if record.document.fallback_alias is not None:
            models._execute(
                "INSERT INTO routing_profile_fallbacks(profile_id,alias) VALUES (%(1)s,%(2)s)",
                (record.profile_id, record.document.fallback_alias),
            )
