"""Private catalog derivations borrowed under prompt-local database proof.

Callers still enter current public-source custody and read their direct binding,
grant and consent rows. No provider DTO or permission decision is retained here.
"""

from dataclasses import fields

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes


def checked_selection(owner, read, *, expected, generation, storage, observations, published_inputs):
    from .client_options import (
        _SELECTION_MATERIALIZERS,
        _SELECTION_READERS,
    )

    def check():
        _, selections, current, _ = read()
        # Preserve the original conflict classification outside _capture's
        # unavailable-error boundary, after its native/source cleanup completes.
        return current is generation and sum(item == expected for item in selections) == 1

    if observations is None or published_inputs is None or not all(
        getattr(getattr(owner, name), "__func__", None) is original
        for name, original in _SELECTION_MATERIALIZERS
    ) or not all(owner._materialize_inputs.__globals__.get(name) is original
                 for name, original in _SELECTION_READERS):
        return check()
    # The sealed selection can be reachable from a callback. Its actual values,
    # not object identity or an unchecked digest property, form the private key.
    key = ("catalog.selection", id(owner), id(generation), _selection_value(expected))
    return observations.read_in_session(storage, key, check)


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
    return PreparationObservations(provider=owner._provider, history=publication.history,
                                   require_local=require_local)


def saved_preparation(owner, *, saved, record, snapshot_id, generation, storage, inputs, namespace,
                      observations):
    """Private selection/participant derivation, including user-defined sources.

    The caller rereads connection, source, consent, readiness and grant records
    after this step. Credential/permission derivation is deliberately outside it.
    """
    from .saved_observations import _original_source_pipeline, public_materializers_original

    if (observations is None or storage is None or inputs is None or namespace is None
            or not _original_source_pipeline(owner) or not public_materializers_original()):
        return None
    materialized = False

    def read():
        nonlocal materialized
        materialized = True
        options = owner._authority._options
        _, choices, current, _ = options._capture(
            snapshot_id, record["authority_scope"]["remote_source_id"], record["connection_id"],
            _storage_session=storage, _source_inputs=inputs,
        )
        selected = next(item for item in choices if item.option_id == saved.payload["option_id"])
        if (current is not generation or options._require_selection_record(selected, saved) != saved
                or selected.connection_revision != record["connection_revision"]):
            raise ValueError("remote_client_selection_stale")
        participants = owner._authority._prepare_catalog_participants(
            selected, current, _source_inputs=inputs, _namespace_observation=namespace,
        )
        return selected, current, participants

    result = observations.read_in_session(storage, (
        "catalog.preparation", id(owner), id(generation), snapshot_id,
        record["authority_scope"]["remote_source_id"], record["connection_id"], saved.payload["option_id"],
    ), read)
    if not materialized:
        current = namespace.consume(home=owner._authority._home, roots=owner._authority._roots,
            mounted=owner._mounted, selected=(result[2][0].owner.plugin_id,), strict=True)
        if current is not generation:
            raise ValueError("remote_client_selection_stale")
    return result


def catalog_participants(owner, selection, generation, *, storage, scope, observations):
    """Keep direct OAuth/recipient/grant authority outside private derivation."""
    from branespace.app.services.agents.tools.authority.binding_observation import (
        _original_dispatch,
    )
    from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
        _borrow_observed_runtime_sources,
    )

    from .authority import _TRANSFER_DISPATCH as authority_methods
    from .authority import RemoteCatalogAuthority
    from .client_options import _TRANSFER_DISPATCH as option_methods
    from .client_options import RemoteToolClientOptionsCatalog
    from .saved_observations import public_materializers_original

    if (observations is None or storage is None or generation._publication_metadata is None
            or not public_materializers_original()
            or not _original_dispatch(owner, RemoteCatalogAuthority, authority_methods)
            or not _original_dispatch(owner._options, RemoteToolClientOptionsCatalog, option_methods)):
        return None
    with _borrow_observed_runtime_sources(home=owner._home, plugin_source_roots=owner._roots,
            mounted_runtime=owner._mounted, runtime=generation) as runtime:
        changes = storage.preparation_changes.read(cursor=runtime.cursor, runtime_only=True, scope=scope)
        with runtime.namespace_observation(changes) as namespace:
            materialized = False

            def read():
                nonlocal materialized
                materialized = True
                return owner._prepare_catalog_participants(selection, generation,
                    _source_inputs=runtime.source_inputs, _namespace_observation=namespace)

            result = observations.read_in_session(storage,
                ("catalog.participants", id(owner), id(generation), _selection_value(selection)), read)
            if not materialized:
                current = namespace.consume(home=owner._home, roots=owner._roots,
                    mounted=owner._mounted, selected=(result[0].owner.plugin_id,), strict=True)
                if current is not generation:
                    raise ValueError("remote_client_selection_stale")
            return result
