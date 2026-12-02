"""Native same-user completion of one exact plugin's record preparation.

This runs outside Core. An installed service first seals idle intake using its
existing preparation protocol, then its OS manager settles shutdown. Only the
selected adapter prepares tables, under the existing exclusive storage gate.
"""

import hashlib
import sys
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.desktop import management
from branespace.app.runtime.desktop.files import (
    DesktopServiceError,
    json_bytes,
    locked,
    registration_locked,
)
from branespace.app.runtime.desktop.runner import UPDATE_REVIEW_PENDING, read_state, record
from branespace.app.runtime.desktop.selection import load, paths_for
from branespace.app.runtime.storage.selection import (
    close_selected_storage,
    report_storage_cleanup_failure,
    select_core_storage,
    selected_core_binding,
)
from branespace.app.services.extensions.management.lifecycle.commands import activate_plugin
from branespace.app.services.extensions.management.lifecycle.dtos import (
    PluginLifecycleExpectedIdentity,
)
from branespace.app.services.extensions.management.lifecycle.record_preparation import (
    inspect_record_schema_preparation,
    prepare_record_schema_under_maintenance,
)
from branespace.bootstrap.storage.runtime import (
    personal_storage_maintenance,
    personal_storage_runtime,
)
from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable
from branespace.kernel.services.extensions.plugins.activation import (
    ACTIVATION_RECORD_SCHEMA_REQUIRED,
)

from .handoff import InstanceUpdateGroup
from .registration_update import require_no_registration_update


def complete_record_activation(*, home, plugin_source_roots, result, actor_id=None):
    """Finish the caller's explicit native activation; never retry another failure."""
    if result.failure_code != ACTIVATION_RECORD_SCHEMA_REQUIRED or result.activated:
        raise RecordSchemaUnavailable("Record preparation requires an exact activation attempt.")
    roots = tuple(Path(root).resolve(strict=True) for root in plugin_source_roots)
    try:
        paths = paths_for(home)
        require_no_registration_update(paths)
        selection = management.login_selection(paths)
    except FileNotFoundError:
        selection = None
    except DesktopServiceError as error:
        if str(error) != "desktop_user_required":
            raise RecordSchemaUnavailable("Installed service preparation is unavailable.") from None
        selection = None
    with (
        personal_storage_runtime(home, require_existing=True),
        select_core_storage(home) as selected,
    ):
        binding = selected.binding
        request = inspect_record_schema_preparation(
            home=home, plugin_id=result.plugin_id, plugin_source_roots=roots, selected=selected
        )
        if request is None or (
            request.plugin_version,
            request.manifest_digest,
            request.runtime_artifact_revision,
        ) != (result.version, result.manifest_digest, result.runtime_artifact_revision):
            raise RecordSchemaUnavailable("The plugin changed after the activation attempt.")
    if selection is None:
        with personal_storage_maintenance(home, require_existing=True) as custody:
            outcome, _ = _complete(home, roots, request, binding, custody, actor_id)
            # Standalone activation has no durable native-operation journal.
            # Its acknowledged result survives cleanup failure, which is reported
            # separately; this does not assert clean custody settlement.
            return outcome
    return _complete_registered(home, roots, request, binding, actor_id, paths, selection)


def _complete_registered(home, roots, request, binding, actor_id, paths, selection):
    try:
        with registration_locked(paths.directory.parent), locked(paths.directory / "operator.lock"):
            require_no_registration_update(paths)
            if load(paths) != selection:
                raise DesktopServiceError("registration_changed")
            if read_state(paths)["reason"] == UPDATE_REVIEW_PENDING:
                raise DesktopServiceError("update_review_required")
            selection.verify_release()
            if (
                tuple(root.resolve(strict=True) for root in selection.spec.plugin_source_roots)
                != roots
            ):
                raise RecordSchemaUnavailable(
                    "Activation must use the installed service's plugin sources."
                )
            manager = management.manager(paths)
            manager.require_definition(selection)
            running = management._runner_active(paths)
            origin = management._origin(paths)
            if running and origin is None:
                raise RecordSchemaUnavailable("The installed service is not ready for preparation.")
            if not running and origin is not None:
                raise DesktopServiceError("foreground_runtime_active")
            if running:
                _prepare_running(home, selection, binding, request)
            # Ordinary graceful service shutdown after the verified ready hold.
            # Do not use stop_update: no application bytes are being replaced.
            try:
                if running:
                    management._stop(paths)
                with (
                    # Also exclude automatic login startup of a stopped service
                    # before it has acquired the selected storage's runtime gate.
                    locked(paths.directory / "runner.lock"),
                    personal_storage_maintenance(home, require_existing=True) as custody,
                ):
                    if load(paths) != selection:
                        raise DesktopServiceError("registration_changed")
                    outcome, cleanup_confirmed = _complete(
                        home, roots, request, binding, custody, actor_id
                    )
                    if not cleanup_confirmed:
                        state = read_state(paths)
                        record(
                            paths,
                            "needs_attention",
                            attempts=state["attempts"],
                            reason="plugin_preparation_failed",
                        )
                        return outcome
                    if not outcome.activated:
                        raise RecordSchemaUnavailable("The prepared plugin could not be activated.")
                if load(paths) != selection:
                    raise DesktopServiceError("registration_changed")
                if running:
                    management._start(paths, manager)
                return outcome
            except BaseException:
                # No second stop, preparation replay or automatic restart after
                # an uncertain mutation. The public caller receives the failure.
                state = read_state(paths)
                record(
                    paths,
                    "needs_attention",
                    attempts=state["attempts"],
                    reason="plugin_preparation_failed",
                )
                raise
    except DesktopServiceError:
        raise RecordSchemaUnavailable("Installed service preparation needs attention.") from None


def _prepare_running(home, selection, binding, request):
    digest = hashlib.sha256(
        json_bytes(
            {
                "purpose": "plugin_record_preparation",
                "registration": selection.payload(),
                "storage": asdict(binding),
                "plugin_id": request.plugin_id,
                "manifest_digest": request.manifest_digest,
                "runtime_artifact_revision": request.runtime_artifact_revision,
            }
        )
    ).hexdigest()
    group = InstanceUpdateGroup((home,), update_id=str(uuid4()), selection_digest=digest)
    if group.prepare() != "ready":
        raise RecordSchemaUnavailable("Active or unavailable work postpones plugin activation.")
    if group.inspect() != "ready":
        group.cancel()
        raise RecordSchemaUnavailable("The service could not confirm idle preparation.")


def _complete(home, roots, request, binding, custody, actor_id):
    if selected_core_binding(home) != binding:
        raise RecordSchemaUnavailable("The selected database changed before plugin preparation.")
    prepare_record_schema_under_maintenance(
        home=home,
        plugin_id=request.plugin_id,
        plugin_source_roots=roots,
        custody=custody,
        expected_request=request,
    )
    selected = select_core_storage(home)
    acknowledged = False
    cleanup_confirmed = False
    try:
        outcome = activate_plugin(
            home=home,
            plugin_id=request.plugin_id,
            plugin_source_roots=roots,
            command_origin="local.cli",
            actor_id=actor_id,
            expected_identity=PluginLifecycleExpectedIdentity(
                source_version=request.plugin_version,
                source_manifest_digest=request.manifest_digest,
                lifecycle_version=request.plugin_version,
                lifecycle_state="enabled",
            ),
            storage_provider=selected.conversation_storage(),
        )
        acknowledged = True
    finally:
        if acknowledged:
            try:
                selected.close()
                cleanup_confirmed = True
            except BaseException:
                report_storage_cleanup_failure()
        else:
            close_selected_storage(selected, error=sys.exception())
    return outcome, cleanup_confirmed
