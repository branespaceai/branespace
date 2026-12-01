"""Conversation history and contextual-attachment acceptance phase."""

from __future__ import annotations

import base64
import hashlib
import os
import secrets
import stat
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from tools.web_shell.acceptance.agentic_ui import AgenticUi
from tools.web_shell.acceptance.onboarding_system_ui import ProductUi
from tools.web_shell.acceptance.phase_contracts import AcceptanceContext, phase_evidence
from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.runtime_harness.browser import safari_phase
from tools.web_shell.runtime_harness.runtime import installed_web_shell_workspace

_IMAGE_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
    validate=True,
)
_DRIFT_IMAGE_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR4nGP4/x8AAwAB//wl3FEAAAAASUVORK5CYII=",
    validate=True,
)


@dataclass(frozen=True, slots=True, repr=False)
class _AttachmentFixtures:
    image: Path
    unsupported: Path
    drift_image: Path
    drift_object_id: str


def _exercise_history_and_attachments(
    ui: AgenticUi,
    *,
    image: Path,
    unsupported: Path,
    drift_image: Path,
    corrupt_drift_object: Callable[[], None],
) -> dict[str, object]:
    """Exercise the conjunctive authority and exact current-material path."""

    ui.wait_ready()
    ui.wait_session()
    marker = f"BRANE-{secrets.token_hex(16)}"
    ui.set_goal(f"Reply with exactly this identifier and nothing else: {marker}")
    ui.wait_authority_required()
    if not ui.history_grant_conjunction_visible() or not ui.send_disabled():
        raise WebShellAcceptanceError("history-bearing turn ignored missing authority")
    ui.authorize()
    seed_count = ui.submit()
    ui.wait_latest_state({"completed"}, previous_turn_count=seed_count)
    if marker not in ui.latest_output():
        raise WebShellAcceptanceError("history seed response did not retain its identifier")

    ui.set_goal(
        "Return only the exact identifier from the immediately preceding completed exchange."
    )
    recall_count = ui.submit()
    ui.wait_latest_state({"completed"}, previous_turn_count=recall_count)
    if marker not in ui.latest_output():
        raise WebShellAcceptanceError("closed completed-turn history was not selected")

    ui.revoke_history()
    if not ui.history_revoke_separation_visible():
        raise WebShellAcceptanceError("history revocation changed leaf-model authority")
    ui.set_goal(
        "Use the selected current image and return only the identifier from prior "
        "completed conversation history."
    )
    if not ui.send_disabled():
        raise WebShellAcceptanceError("revoked history authority did not block submission")
    ui.import_attachment(image, display_name=image.name)
    ui.wait_authority_required()
    if (
        not ui.history_grant_conjunction_visible()
        or not ui.attachment_contract_visible(
            display_name=image.name,
            media_type="image/png",
            content_size_bytes=image.stat().st_size,
            destination="the local Ollama provider",
        )
        or not ui.send_disabled()
    ):
        raise WebShellAcceptanceError("contextual turn ignored missing exact authority")
    ui.authorize()
    if ui.send_disabled():
        raise WebShellAcceptanceError("authorized contextual turn remained unavailable")
    contextual_count = ui.submit()
    ui.wait_latest_state({"completed"}, previous_turn_count=contextual_count)
    if marker not in ui.latest_output() or image.name not in ui.turn_attachment_names():
        raise WebShellAcceptanceError("contextual history and attachment path was incomplete")

    ui.set_goal(
        "State the exact local filename attached to the previous turn. If that metadata "
        "is unavailable, answer UNAVAILABLE."
    )
    ui.wait_authority_active()
    reuse_count = ui.submit()
    ui.wait_latest_state({"completed"}, previous_turn_count=reuse_count)
    if image.name not in ui.latest_output():
        raise WebShellAcceptanceError("a completed input attachment was not reused")

    ui.set_transcript_artifact_context(display_name=image.name, include=False)
    ui.set_goal(
        "State the exact local filename from the excluded file. If that file is not in "
        "this request, answer UNAVAILABLE."
    )
    ui.wait_authority_required()
    ui.authorize()
    exclusion_count = ui.submit()
    ui.wait_latest_state({"completed"}, previous_turn_count=exclusion_count)
    if image.name in ui.latest_output():
        raise WebShellAcceptanceError("next-turn attachment exclusion was ignored")

    completed_output_count = ui.output_count()
    ui.import_attachment(unsupported, display_name=unsupported.name)
    ui.wait_authority_active()
    ui.set_goal("Attempt this exact unsupported current attachment without omitting it.")
    unsupported_count = ui.submit()
    if (
        ui.wait_latest_state({"failed"}, previous_turn_count=unsupported_count) != "failed"
        or ui.output_count() != completed_output_count
        or unsupported.name not in ui.turn_attachment_names()
    ):
        raise WebShellAcceptanceError("unsupported media silently fell back or succeeded")

    ui.resume_empty_queue(after="failed")
    ui.import_attachment(drift_image, display_name=drift_image.name)
    ui.wait_authority_active()
    ui.set_goal("Attempt this exact drifted current attachment without omitting it.")
    corrupt_drift_object()
    drift_count = ui.submit()
    if (
        ui.wait_latest_state({"failed"}, previous_turn_count=drift_count) != "failed"
        or ui.output_count() != completed_output_count
        or drift_image.name not in ui.turn_attachment_names()
    ):
        raise WebShellAcceptanceError("attachment digest drift silently fell back or succeeded")
    failed_projection = ui.transcript()
    ui.refresh()
    if ui.transcript() != failed_projection:
        raise WebShellAcceptanceError("attachment failure projection was not durable")

    return {
        "attachment_digest_drift_failed": True,
        "attachment_import_selected": True,
        "closed_completed_history_selected": True,
        "contextual_provider_completed": True,
        "persistent_context_authority_active": True,
        "history_and_attachment_conjunction_completed": True,
        "history_revoke_preserved_leaf_authority": True,
        "missing_contextual_authority_blocked": True,
        "per_turn_exclusion_available": True,
        "prior_attachment_reuse_count": 1,
        "silent_attachment_fallback_count": 0,
        "unsupported_media_failed": True,
    }


def run(context: AcceptanceContext) -> Mapping[str, object]:
    with installed_web_shell_workspace(context) as workspace:
        workspace.prepare_ollama_agentic_profile()
        fixtures = _create_attachment_fixtures(workspace.root)
        with safari_phase(context) as browser, workspace.launch() as product:
            product_ui = ProductUi(browser)
            product_ui.open(product.launch)
            observations = _exercise_history_and_attachments(
                AgenticUi(browser),
                image=fixtures.image,
                unsupported=fixtures.unsupported,
                drift_image=fixtures.drift_image,
                corrupt_drift_object=lambda: _corrupt_disposable_object(
                    workspace.home,
                    object_id=fixtures.drift_object_id,
                    expected_size=len(_DRIFT_IMAGE_BYTES),
                ),
            )
            session_evidence = product_ui.finish_session()
        cleanup = workspace.require_quiescent()

    return phase_evidence(
        "history_and_attachments",
        {
            **observations,
            "fresh_product_process_count": 1,
            "orphan_child_count": cleanup.orphan_child_count,
            "orphan_listener_count": cleanup.orphan_listener_count,
        },
        webdriver_sessions=[session_evidence],
    )


def _create_attachment_fixtures(root: Path) -> _AttachmentFixtures:
    fixture_root = root / "attachment-fixtures"
    fixture_root.mkdir(mode=0o700)
    suffix = secrets.token_hex(16)
    image = fixture_root / f"current-{suffix}.png"
    unsupported = fixture_root / f"unsupported-{suffix}.txt"
    drift_image = fixture_root / f"drift-{suffix}.png"
    _write_private(image, _IMAGE_BYTES)
    _write_private(unsupported, secrets.token_bytes(64))
    _write_private(drift_image, _DRIFT_IMAGE_BYTES)
    return _AttachmentFixtures(
        image=image,
        unsupported=unsupported,
        drift_image=drift_image,
        drift_object_id=hashlib.sha256(_DRIFT_IMAGE_BYTES).hexdigest(),
    )


def _write_private(path: Path, value: bytes) -> None:
    descriptor = os.open(
        path,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
        0o600,
    )
    try:
        _write_all(descriptor, value)
        os.fsync(descriptor)
        metadata = os.fstat(descriptor)
        if (
            not stat.S_ISREG(metadata.st_mode)
            or metadata.st_nlink != 1
            or metadata.st_uid != os.getuid()
            or stat.S_IMODE(metadata.st_mode) != 0o600
        ):
            raise WebShellAcceptanceError("attachment fixture custody was invalid")
    finally:
        os.close(descriptor)


def _corrupt_disposable_object(
    home: Path,
    *,
    object_id: str,
    expected_size: int,
) -> None:
    if (
        len(object_id) != 64
        or any(character not in "0123456789abcdef" for character in object_id)
        or expected_size <= 0
    ):
        raise WebShellAcceptanceError("attachment drift fixture was invalid")
    target = home / "objects" / "sha256" / object_id[:2] / object_id
    descriptor = os.open(target, os.O_WRONLY | os.O_NOFOLLOW)
    try:
        metadata = os.fstat(descriptor)
        if (
            not stat.S_ISREG(metadata.st_mode)
            or metadata.st_nlink != 1
            or metadata.st_uid != os.getuid()
            or metadata.st_size != expected_size
        ):
            raise WebShellAcceptanceError("attachment drift object custody was invalid")
        os.ftruncate(descriptor, 0)
        _write_all(descriptor, b"\x00" * expected_size)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _write_all(descriptor: int, value: bytes) -> None:
    view = memoryview(value)
    while view:
        written = os.write(descriptor, view)
        if written <= 0:
            raise WebShellAcceptanceError("attachment fixture write failed")
        view = view[written:]


__all__ = ("run",)
