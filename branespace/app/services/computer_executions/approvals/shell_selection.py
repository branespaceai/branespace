"""Explicit local selection of a mounted shell for per-operation conversation proposals."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace

from branespace.app.services.computer_executions.direct.queries import (
    durable_quarantined_computer_resource_lock_ids,
)
from branespace.app.services.extensions.runtime.computer.computer_mount_state import (
    MountedComputerResourcesUnavailable,
)
from branespace.app.services.extensions.runtime.mounted.scopes import (
    PluginRuntimeOperationScopeUnavailable,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    sequential_computer_binding_digest,
    sequential_computer_binding_from_direct,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID,
)
from branespace.kernel.domain.computer.resources.execution_bindings import ComputerExecutionBinding
from branespace.kernel.domain.computer.resources.resource_selections import (
    COMPUTER_SHELL_SELECTION_KEY,
    COMPUTER_SHELL_SELECTION_SCOPE,
    ComputerSelectionId,
    derive_computer_selection_id,
    parse_computer_selection_id,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.settings import SETTING_EVENT_SOURCE, SETTING_EVENT_TYPE

REVIEW_REQUIRED_REASON = "computer_shell_review_required"
REVIEW_REQUIRED_MESSAGE = (
    "Review Windows PowerShell in System → Settings → Onboarding Wizard before starting this Agent."
)
_PROFILE = "shell.windows.powershell.desktop.v1"
_DIALECT = "shell.powershell.desktop.v1"
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
_PREDICATE = {
    "schema_id": "computer.execute.predicate.run_delegated.v1",
    "schema_version": 1,
    "predicate_ordinal": 1,
    "approval_requirement": "per_operation",
}


class ShellSelectionUnavailable(RuntimeError):
    """The selected resource or its protected preference cannot be inspected."""


class ShellSelectionConflict(RuntimeError):
    """The displayed resource or selection revision changed."""


class ShellReviewRequired(ShellSelectionUnavailable):
    """This resource has no current explicit shell selection for conversation proposals."""


def requires_individual_command_review(contract_id, predicate):
    """ADR-146's selected advertised Windows shell requires a new decision on every use."""
    return (
        contract_id == COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID
        and predicate["predicate_kind"] == "advertised_shell"
        and predicate["shell_profile_id"] == _PROFILE
        and predicate["dialect_id"] == _DIALECT
        and predicate["approval_requirement"] == "per_operation"
    )


@dataclass(frozen=True, slots=True)
class ShellSelectionView:
    state: str
    computer_selection_id: str
    selection_revision: int
    review_token: str
    shell_profile_id: str | None
    dialect_id: str | None
    executable: str | None
    executable_revision: str | None


@dataclass(frozen=True, slots=True)
class ConversationComputerPlan:
    review: ShellSelectionView | None
    direct_binding: ComputerExecutionBinding | None = None

    @property
    def predicate(self) -> dict[str, object]:
        if self.review is None:
            return dict(_PREDICATE, predicate_kind="exact_executable", executable="/usr/bin/env")
        return dict(
            _PREDICATE,
            predicate_kind="advertised_shell",
            executable=self.review.executable,
            shell_profile_id=self.review.shell_profile_id,
            dialect_id=self.review.dialect_id,
            executable_revision=self.review.executable_revision,
            arbitrary_shell_script=True,
        )

    def require_current(self, session, *, prepared_plan=None):
        if self.review is None:
            return
        if _stored(session, self.review.computer_selection_id) != (
            self.review.selection_revision,
            "powershell",
            self.review.review_token,
        ):
            raise ShellReviewRequired(REVIEW_REQUIRED_REASON)
        if prepared_plan is not None:
            binding = sequential_computer_binding_from_direct(
                self.direct_binding,
                policy_digest=prepared_plan["policy_digest"],
                limits_digest=prepared_plan["limits_digest"],
            )
            expected_digest = sequential_computer_binding_digest(binding)
            if prepared_plan["computer_binding_digest"] != expected_digest or tuple(
                prepared_plan["computer_predicates"]
            ) != (self.predicate,):
                raise ShellReviewRequired(REVIEW_REQUIRED_REASON)


def _coordinate(selection_id):
    return dict(
        scope_type=COMPUTER_SHELL_SELECTION_SCOPE,
        scope_id=selection_id,
        key=COMPUTER_SHELL_SELECTION_KEY,
    )


def _stored(session, selection_id):
    setting = session.settings_registry.get(**_coordinate(selection_id))
    if setting is None:
        return 0, None, None
    value = setting.value
    if isinstance(value, Mapping) and set(value) == {"revision", "choice", "review_digest"}:
        revision, choice, token = value["revision"], value["choice"], value["review_digest"]
        if (
            type(revision) is int
            and 1 <= revision < 2**53
            and choice in ("powershell", "disabled")
            and type(token) is str
            and _DIGEST.fullmatch(token)
        ):
            return revision, choice, token
    raise ShellSelectionUnavailable("Invalid saved Computer shell selection.")


def _view(session, descriptor, binding):
    if descriptor.platform_family != "windows":
        return None
    if descriptor.contract_id != COMPUTER_EXECUTE_TRUSTED_HOST_WINDOWS_CREATE_PROCESS_CONTRACT_ID:
        raise ShellSelectionUnavailable("The selected Computer contract is unavailable.")
    selection_id = derive_computer_selection_id(
        provider_plugin_id=binding.provider_plugin_id,
        provider_id=binding.provider_id,
        provider_resource_id=binding.provider_resource_id,
    ).value
    if (
        binding.resource_reference != descriptor.resource_reference
        or binding.resource_descriptor_digest != descriptor.descriptor_digest
    ):
        raise ShellSelectionUnavailable("The selected Computer binding changed.")
    profiles = tuple(
        p
        for p in descriptor.shell_profiles
        if p.shell_profile_id == _PROFILE
        and p.dialect_id == _DIALECT
        and _DIGEST.fullmatch(p.executable_revision)
    )
    shell = profiles[0] if len(profiles) == 1 else None
    # The descriptor digest covers the complete advertised paths, revisions, dialects,
    # and platform. Reference and generation rotate across ordinary Core restarts.
    facts = {
        "domain": "computer.shell.selection.review.v1",
        "selection": selection_id,
        "descriptor": descriptor.descriptor_digest,
        "manifest": binding.activated_manifest_digest,
        "artifact": binding.runtime_artifact_revision,
        "principal": binding.principal_digest,
        "physical_resource": binding.physical_resource_lock_id,
        "profile": _PROFILE,
    }
    token = "sha256:" + hashlib.sha256(canonical_json_bytes(facts)).hexdigest()
    revision, choice, previous = _stored(session, selection_id)
    if choice == "disabled":
        state = "disabled"
    elif shell is None:
        state = "unavailable"
    elif choice is None:
        state = "not_selected"
    else:
        state = "selected" if previous == token else "stale"
    return ShellSelectionView(
        state,
        selection_id,
        revision,
        token,
        shell.shell_profile_id if shell else None,
        shell.dialect_id if shell else None,
        shell.executable if shell else None,
        shell.executable_revision if shell else None,
    )


def conversation_computer_plan(session, descriptor, binding):
    """Use only the current resource and user selection. This issues no approval."""
    if descriptor.platform_family in ("linux", "macos"):
        return ConversationComputerPlan(None)
    view = _view(session, descriptor, binding)
    if view is None or view.state != "selected":
        raise ShellReviewRequired(REVIEW_REQUIRED_REASON)
    return ConversationComputerPlan(view, binding)


def read_conversation_computer_plan(*, storage_provider, expected_history, descriptor, binding):
    if descriptor.platform_family in ("linux", "macos"):
        return conversation_computer_plan(None, descriptor, binding)
    with storage_provider.session(readonly=True) as session, session.read_snapshot():
        session.history.require_current(expected_history)
        return conversation_computer_plan(session, descriptor, binding)


def _selection_id(value):
    return value if type(value) is ComputerSelectionId else parse_computer_selection_id(value)


def _selected_view(home, provider, mounted, selection_id, session):
    publication = None if mounted is None else mounted.loading_result._publication_metadata
    if publication is None or publication.home != resolve_home(home):
        raise ShellSelectionUnavailable("The selected Computer workspace is unavailable.")
    session.history.require_current(publication.history)
    quarantine = durable_quarantined_computer_resource_lock_ids(
        home=home,
        storage_provider=provider,
        storage_session=session,
    )
    catalog = mounted.computer_resources
    current = catalog.resolve_current_resource_reference_for_selection(
        selection_id=selection_id, durable_quarantined_physical_resource_lock_ids=quarantine
    )
    actual, descriptor, binding = catalog.inspect_ready_selection(
        resource_reference=current, durable_quarantined_physical_resource_lock_ids=quarantine
    )
    if actual != selection_id:
        raise ShellSelectionUnavailable("The selected Computer changed.")
    return _view(session, descriptor, binding)


def inspect_shell_selection(
    *, home, storage_provider, mounted_runtime, computer_selection_id
) -> ShellSelectionView | None:
    """Read the exact selected resource and its saved review in the selected history."""
    selection_id = _selection_id(computer_selection_id)
    try:
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            return _selected_view(home, storage_provider, mounted_runtime, selection_id, session)
    except MountedComputerResourcesUnavailable, PluginRuntimeOperationScopeUnavailable:
        raise ShellSelectionUnavailable("The selected Computer is unavailable.") from None


def save_shell_selection(
    *,
    home,
    storage_provider,
    mounted_runtime,
    computer_selection_id,
    choice,
    review_token,
    expected_revision,
    actor_id,
    command_origin,
):
    if (
        command_origin != LOCAL_HTTP_COMMAND_ORIGIN
        or actor_id != "local.node.operator"
        or choice not in ("powershell", "disabled")
        or type(expected_revision) is not int
        or not 0 <= expected_revision < 2**53 - 1
        or type(review_token) is not str
        or not _DIGEST.fullmatch(review_token)
    ):
        raise ShellSelectionUnavailable("The reviewed local Computer selection is invalid.")
    selection_id = _selection_id(computer_selection_id)
    try:
        with storage_provider.session(readonly=False) as session, session.transaction() as scope:
            session.require_participants(scope)
            view = _selected_view(home, storage_provider, mounted_runtime, selection_id, session)
            if view is None or view.review_token != review_token:
                raise ShellSelectionConflict("The reviewed Computer changed.")
            if choice == "powershell" and view.shell_profile_id is None:
                raise ShellSelectionUnavailable("The reviewed shell is unavailable.")
            state = "selected" if choice == "powershell" else "disabled"
            if view.selection_revision != expected_revision:
                raise ShellSelectionConflict("The reviewed Computer preference changed.")
            if view.state == state:
                return view
            value = dict(revision=expected_revision + 1, choice=choice, review_digest=review_token)
            coordinate = _coordinate(selection_id.value)
            session.settings_registry.set_value(**coordinate, value=value)
            session.events.append(
                event_type=SETTING_EVENT_TYPE,
                source=SETTING_EVENT_SOURCE,
                actor_id=actor_id,
                payload=dict(coordinate, value=value),
            )
            return replace(view, state=state, selection_revision=expected_revision + 1)
    except MountedComputerResourcesUnavailable, PluginRuntimeOperationScopeUnavailable:
        raise ShellSelectionUnavailable("The selected Computer is unavailable.") from None
