"""Bind the trusted setup choice to the current Standard profile's Computer."""

from dataclasses import asdict

from branespace.app.runtime.computer.host import ComputerHostFactsUnavailable
from branespace.app.runtime.computer.platforms import (
    UnsupportedComputerHostPlatform,
    resolve_local_computer_platform,
)
from branespace.app.runtime.computer.windows_host import resolve_local_windows_computer_host_facts
from branespace.app.services.computer_executions.approvals import shell_selection
from branespace.app.services.onboarding.commands import ONBOARDING_ACTOR_ID
from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetStatus,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunCompositionPresetDocumentV5,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.surfaces.http.features.onboarding.contracts import OnboardingSelectionChanged


def _ordinary_windows():
    try:
        if resolve_local_computer_platform().platform_family != "windows":
            return False
        resolve_local_windows_computer_host_facts()
    except UnsupportedComputerHostPlatform, ComputerHostFactsUnavailable:
        return False
    return True


def _current_computer(storage, profile):
    if not _ordinary_windows():
        return None
    storage.require_full_apply()
    with storage.provider.session(readonly=True) as session, session.read_snapshot():
        presets = session.sequential_presets
        if profile is None:
            default = presets.get_default()
            if default is None:
                return None
            preset_id, revision = default.preset_id, default.preset_revision
        else:
            preset_id, revision = profile["preset_id"], profile["preset_revision"]
        record = presets.get(preset_id)
        if (
            record is None
            or record.status is not AgentRunCompositionPresetStatus.ACTIVE
            or record.revision != revision
            or not isinstance(record.document, SequentialAgentRunCompositionPresetDocumentV5)
        ):
            return None
        return record.document.computer_selection_id


def _review(*, home, storage, mounted_runtime, profile):
    selection = _current_computer(storage, profile)
    if selection is None or mounted_runtime is None:
        return True, None
    result = shell_selection.inspect_shell_selection(
        home=home,
        storage_provider=storage.provider,
        mounted_runtime=mounted_runtime,
        computer_selection_id=selection,
    )
    # A resolved non-Windows resource needs no PowerShell selection.
    return (True, asdict(result)) if result is not None else (False, None)


def inspect_windows_shell(*, home, storage, mounted_runtime, profile=None):
    _, view = _review(home=home, storage=storage, mounted_runtime=mounted_runtime, profile=profile)
    return view


def profile_shell_review(*, home, storage, mounted_runtime, profile):
    # A missing Windows role, profile or resource must not be read as a POSIX result.
    if resolve_local_computer_platform().platform_family != "windows":
        return False, None
    return _review(
        home=home,
        storage=storage,
        mounted_runtime=mounted_runtime,
        profile=profile,
    )


def save_windows_shell(
    *, home, storage, mounted_runtime, choice, review_token, expected_revision, profile=None
):
    selection = _current_computer(storage, profile)
    if selection is None or mounted_runtime is None:
        raise OnboardingSelectionChanged
    try:
        result = shell_selection.save_shell_selection(
            home=home,
            storage_provider=storage.provider,
            mounted_runtime=mounted_runtime,
            computer_selection_id=selection,
            choice=choice,
            review_token=review_token,
            expected_revision=expected_revision,
            actor_id=ONBOARDING_ACTOR_ID,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        )
    except shell_selection.ShellSelectionConflict, shell_selection.ShellSelectionUnavailable:
        raise OnboardingSelectionChanged from None
    if result is None:
        raise OnboardingSelectionChanged
    return asdict(result)
