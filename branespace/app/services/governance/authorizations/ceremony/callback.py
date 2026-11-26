"""Resume an existing consented attempt from canonical facts and OS-vault state."""

import time
from contextlib import contextmanager

from branespace.app.runtime.oauth.writer_owner import OAuthWriterOwner
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.governance.authorizations.ceremony.discovery import (
    OAuthDiscoveryOutcomeUnknown,
    OAuthDiscoveryUnavailable,
    _DiscoveryAttempt,
)
from branespace.app.services.governance.authorizations.custody.pending import (
    OAuthPrivateVault,
    callback_state_digest,
)
from branespace.app.services.governance.connections.lifecycle.storage import connection_storage


def _inspection_only(*_):
    raise OAuthDiscoveryUnavailable


@contextmanager
def open_oauth_callback(
    *,
    home,
    plugin_source_roots,
    mounted_runtime,
    core_port,
    query,
    callback_uri,
    storage_provider,
):
    """Invalid input cannot cancel an attempt; consumed state never initiates a second exchange."""
    if type(mounted_runtime) is not MountedPluginRuntime:
        raise OAuthDiscoveryUnavailable
    attempt = validated = None
    with mounted_runtime.open_operation_scope() as runtime_scope:
        try:
            provider = connection_storage(storage_provider)
            state_digest = callback_state_digest(query)

            def locate():
                with provider.session(readonly=True) as storage, storage.read_snapshot():
                    store = storage.authorization_ceremony_store(
                        require_parents_current=_inspection_only,
                        require_presenter_decision=_inspection_only,
                        require_coordinator_start=_inspection_only,
                    )
                    snapshot, pending = store.find_pending_callback(state_digest)
                    approval = next(
                        a
                        for a in snapshot.approvals
                        if a.payload["approval_id"] == pending.payload["approval_id"]
                    )
                    source = saved_source(
                        storage.registration_selection_store(
                            require_choice_current=_inspection_only
                        ),
                        approval,
                    )
                    return snapshot, pending, approval, source

            snapshot, pending, approval, source = runtime_scope._run_while_active(locate)
            attempt = resume_saved_attempt(
                home=home,
                plugin_source_roots=plugin_source_roots,
                mounted_runtime=mounted_runtime,
                core_port=core_port,
                runtime_scope=runtime_scope,
                snapshot=snapshot,
                pending=pending,
                approval=approval,
                source=source,
                wait_seconds=5,
                storage_provider=provider,
            )
            validated = attempt.accept_callback(query=query, callback_uri=callback_uri)
            if validated.admission.payload["response_kind"] == "error":
                attempt._reason = "authorization_failed"
                attempt._keep_pending = False
            yield attempt, validated
        except OAuthDiscoveryOutcomeUnknown:
            raise
        except Exception:
            raise OAuthDiscoveryUnavailable from None
        finally:
            if validated is not None:
                validated.close()
            if attempt is not None:
                attempt.close()


def saved_source(selections, approval):
    selection = selections.get_selection(approval.payload["parents"]["registration_selection_id"])
    return saved_source_record(selection, approval)


def saved_source_record(selection, approval):
    if (
        selection is None
        or selection.payload["selection_id"]
        != approval.payload["parents"]["registration_selection_id"]
        or selection.digest != approval.payload["parents"]["registration_selection_digest"]
    ):
        raise OAuthDiscoveryUnavailable
    if selection.payload["consumer_class"] == "typed_capability":
        return {
            "consumer_class": "typed_capability",
            "source_id": selection.payload["consumer_binding"]["provider_id"],
            "source_revision": None,
        }
    source = selection.payload["consumer_binding"]["remote_source_binding"]
    if source["origin_class"] not in ("custom_brane", "plugin_facet"):
        raise OAuthDiscoveryUnavailable
    return {**source, "consumer_class": "remote_mcp"}


def resume_saved_attempt(
    *,
    home,
    plugin_source_roots,
    mounted_runtime,
    core_port,
    runtime_scope,
    snapshot,
    pending,
    approval,
    source,
    wait_seconds=0,
    storage_provider,
):
    attempt = _DiscoveryAttempt(
        home,
        plugin_source_roots,
        mounted_runtime,
        core_port,
        source["source_id"],
        source["source_revision"],
        storage_provider=storage_provider,
    )
    attempt._runtime_scope = runtime_scope
    attempt._connection_id = approval.payload["parents"]["connection_id"]
    attempt._consumer_class = source["consumer_class"]
    attempt._operation = next(
        o.record
        for o in snapshot.operations
        if o.record.payload["operation_id"] == pending.payload["operation_id"]
    )
    attempt._saved_approval, attempt._pending = approval, pending
    attempt._pending_monotonic_end = (
        time.monotonic()
        + max(0, pending.payload["deadline_epoch_ms"] - time.time_ns() // 1_000_000) / 1000
    )
    attempt._keep_pending = attempt._reserved = attempt._entered = True
    attempt._vault = OAuthPrivateVault()
    attempt._owner = OAuthWriterOwner(
        home=attempt._home,
        authorization_id=snapshot.authorization_id,
        wait_seconds=wait_seconds,
    )
    try:
        attempt._load_runtime()
    except BaseException:
        attempt.close()
        raise
    return attempt
