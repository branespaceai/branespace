"""Private catalog derivations borrowed under prompt-local database proof.

Callers still enter current public-source custody and read their direct binding,
grant and consent rows. No provider DTO or permission decision is retained here.
"""

from dataclasses import dataclass, fields

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.kernel.domain.tools.remote.client_selections import remote_client_selection_id
from branespace.kernel.ports.tools.catalog_operations import CatalogBindingRows


@dataclass(frozen=True, slots=True)
class SavedCatalogFacts:
    lineage: tuple
    selection: object
    source: object
    bindings: object


def saved_catalog_facts(
    owner,
    *,
    revision,
    snapshot_id,
    readiness_revision,
    selected_definitions,
    generation,
    storage,
    observations,
):
    """Retain complete canonical acquisition, never its recipient/permission result."""
    from .saved_observations import _original_source_pipeline, public_materializers_original

    if (
        observations is None
        or storage is None
        or not _original_source_pipeline(owner)
        or not public_materializers_original()
    ):
        return None
    store = storage.catalog_operations
    lineage_reader = getattr(store, "saved_observation_lineage", None)
    binding_reader = getattr(store, "saved_binding_guard", None)
    authorization_reader = getattr(store, "require_saved_observation_authorization", None)
    guard_available = getattr(store, "can_read_saved_binding_guard", None)
    readers = (lineage_reader, binding_reader, authorization_reader, guard_available)
    if not all(
        getattr(reader, "__self__", None) is store and getattr(reader, "__func__", None) is not None
        for reader in readers
    ):
        return None
    # A proof may span compatible facts in different native session shapes.
    # Eligibility belongs to this session and cannot be inherited from a hit.
    if guard_available() is not True:
        return None
    reader_key = type(store), *(reader.__func__ for reader in readers)

    def read():
        lineage = lineage_reader(
            revision,
            readiness_revision=readiness_revision,
            selected_definitions=selected_definitions,
        )
        if lineage is NotImplemented:
            return None
        original, _, _ = lineage
        record = original.record.payload
        source_id = record["authority_scope"]["remote_source_id"]
        acquire = getattr(type(store), "acquire_saved_binding_inputs", None)
        if acquire is not None:
            acquire(store, source_id, record["connection_id"])
        saved = storage.remote_client_selections.get(
            remote_client_selection_id(
                source_id=source_id,
                connection_id=record["connection_id"],
            )
        )
        source = None
        try:
            require_correlation_id(source_id)
        except ValueError:
            pass
        else:
            source = storage.remote_sources.get(source_id)
            if (
                source is None
                or source.state != "active"
                or source.connection_id != record["connection_id"]
                or source.binding.digest
                != record["authority_scope"]["remote_source_binding_digest"]
            ):
                raise ValueError("remote_catalog_source_unavailable")
        bindings = binding_reader(original)
        if bindings is NotImplemented:
            return None
        if type(bindings) is not CatalogBindingRows:
            raise ValueError("Catalog binding rows are unavailable.")
        return SavedCatalogFacts(lineage, saved, source, bindings)

    # This acquisition contains only canonical storage facts. Temporary
    # discovery owners and mounted DTO identities are not dependencies; runtime
    # materialization and current authority remain with each caller below.
    def key(witness):
        return "catalog.facts", revision, snapshot_id, witness, selected_definitions, reader_key

    from branespace.app.services.agents.tools.preparation.observations import (
        PreparationObservations,
    )

    if readiness_revision is not None and type(observations) is PreparationObservations:
        # Profile preparation asked for the latest witness and pinned the
        # revision it received. That very witness also satisfies its exact
        # revision selector as long as the catalog dependency is unchanged.
        latest = observations.retained_in_session(storage, key(None), dependency="catalog")
        if type(latest) is SavedCatalogFacts and latest.lineage[1] == readiness_revision:
            return latest
    return observations.read_in_session(
        storage,
        key(readiness_revision),
        read,
        dependency="catalog",
        skip_result=None,
        allow_snapshot_result=True,
    )


def checked_selection(
    owner, read, *, expected, generation, storage, observations, published_inputs
):
    from .client_options import (
        _SELECTION_MATERIALIZERS,
        _SELECTION_READERS,
    )

    def check():
        _, selections, current, _ = read()
        # Preserve the original conflict classification outside _capture's
        # unavailable-error boundary, after its native/source cleanup completes.
        return current is generation and sum(item == expected for item in selections) == 1

    if (
        observations is None
        or published_inputs is None
        or not all(
            getattr(getattr(owner, name), "__func__", None) is original
            for name, original in _SELECTION_MATERIALIZERS
        )
        or not all(
            owner._materialize_inputs.__globals__.get(name) is original
            for name, original in _SELECTION_READERS
        )
    ):
        return check()
    # The sealed selection can be reachable from a callback. Its actual values,
    # not object identity or an unchecked digest property, form the private key.
    key = ("catalog.selection", id(owner), id(generation), _selection_value(expected))
    return observations.read_in_session(
        storage, key, check, dependency="catalog", allow_snapshot_result=True
    )


def _selection_value(selection):
    value = {field.name: getattr(selection, field.name) for field in fields(selection)}
    for name in ("source_binding", "client_binding", "endpoint_projection"):
        value[name] = value[name].payload
    return canonical_json_bytes(value)


def catalog_observations(owner, *, generation, require_local):
    from branespace.app.services.agents.tools.preparation.observations import (
        PreparationObservations,
    )

    publication = generation._publication_metadata
    if publication is None:
        return None
    return PreparationObservations(
        provider=owner._provider, history=publication.history, require_local=require_local
    )


def saved_preparation(
    owner, *, saved, record, snapshot_id, generation, storage, inputs, namespace, observations
):
    """Private selection/participant derivation, including user-defined sources.

    The caller rereads connection, source, consent, readiness and grant records
    after this step. Credential/permission derivation is deliberately outside it.
    """
    from .saved_observations import _original_source_pipeline, public_materializers_original

    if (
        observations is None
        or storage is None
        or inputs is None
        or namespace is None
        or not _original_source_pipeline(owner)
        or not public_materializers_original()
    ):
        return None
    materialized = False

    def read():
        nonlocal materialized
        materialized = True
        options = owner._authority._options
        _, choices, current, _ = options._capture(
            snapshot_id,
            record["authority_scope"]["remote_source_id"],
            record["connection_id"],
            _storage_session=storage,
            _source_inputs=inputs,
        )
        selected = next(item for item in choices if item.option_id == saved.payload["option_id"])
        if (
            current is not generation
            or options._require_selection_record(selected, saved) != saved
            or selected.connection_revision != record["connection_revision"]
        ):
            raise ValueError("remote_client_selection_stale")
        participants = owner._authority._prepare_catalog_participants(
            selected,
            current,
            _source_inputs=inputs,
            _namespace_observation=namespace,
        )
        return selected, current, participants

    result = observations.read_in_session(
        storage,
        (
            "catalog.preparation",
            id(owner),
            id(generation),
            snapshot_id,
            record["authority_scope"]["remote_source_id"],
            record["connection_id"],
            saved.payload["option_id"],
        ),
        read,
        dependency="catalog",
        allow_snapshot_result=True,
    )
    if not materialized:
        current = namespace.consume(
            home=owner._authority._home,
            roots=owner._authority._roots,
            mounted=owner._mounted,
            selected=(result[2][0].owner.plugin_id,),
            strict=True,
        )
        if current is not generation:
            raise ValueError("remote_client_selection_stale")
    return result


def catalog_participants(owner, selection, generation, *, storage, scope, observations):
    """Keep direct OAuth/recipient/grant authority outside private derivation."""
    from branespace.app.services.agents.tools.authority.binding_observation import (
        _original_dispatch,
    )

    from .authority import _TRANSFER_DISPATCH as authority_methods
    from .authority import RemoteCatalogAuthority
    from .client_options import _TRANSFER_DISPATCH as option_methods
    from .client_options import RemoteToolClientOptionsCatalog
    from .runtime_observation import _catalog_prompt_namespace
    from .saved_observations import public_materializers_original

    if (
        observations is None
        or storage is None
        or generation._publication_metadata is None
        or not public_materializers_original()
        or not _original_dispatch(owner, RemoteCatalogAuthority, authority_methods)
        or not _original_dispatch(owner._options, RemoteToolClientOptionsCatalog, option_methods)
    ):
        return None
    with _catalog_prompt_namespace(owner, generation, storage, scope) as (inputs, namespace):
        materialized = False

        def read():
            nonlocal materialized
            materialized = True
            return owner._prepare_catalog_participants(
                selection, generation, _source_inputs=inputs, _namespace_observation=namespace
            )

        result = observations.read_in_session(
            storage,
            ("catalog.participants", id(owner), id(generation), _selection_value(selection)),
            read,
            dependency="catalog",
            allow_snapshot_result=True,
        )
        if not materialized:
            current = namespace.consume(
                home=owner._home,
                roots=owner._roots,
                mounted=owner._mounted,
                selected=(result[0].owner.plugin_id,),
                strict=True,
            )
            if current is not generation:
                raise ValueError("remote_client_selection_stale")
        return result
