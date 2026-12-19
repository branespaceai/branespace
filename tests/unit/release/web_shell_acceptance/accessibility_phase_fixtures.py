"""Disposable browser sessions and review inputs for Web Shell acceptance tests."""

from contextlib import contextmanager, nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch


def review_context(signature_sha256: str, *, lock: dict) -> SimpleNamespace:
    return SimpleNamespace(
        lock=lock,
        captures={
            "accessibility_review": SimpleNamespace(contents=b"review"),
            "accessibility_review_signature": SimpleNamespace(
                contents=b"signature", sha256=signature_sha256
            ),
        },
    )


@contextmanager
def ordinary_safari_session(session: dict[str, object], *, completed_scenarios: int):
    from tools.web_shell_acceptance_phases import accessibility as phase

    browser = SimpleNamespace(reduced_motion=False)
    peer = Mock(base_url="http://127.0.0.1:49159")
    peer.observation.return_value = SimpleNamespace(completed_scenario_count=completed_scenarios)
    workspace = Mock()
    workspace.prepare_ollama_agentic_profile.return_value = SimpleNamespace(
        model_id="locked-model", endpoint_kind="scripted_loopback"
    )
    workspace.launch.return_value = nullcontext(SimpleNamespace(launch=object()))
    workspace.require_quiescent.return_value = SimpleNamespace(
        orphan_child_count=0, orphan_listener_count=0
    )
    product = Mock()
    product.finish_session.return_value = session
    ui = Mock()
    with (
        patch.object(phase, "scripted_ollama", return_value=nullcontext(peer)) as peer_factory,
        patch.object(phase, "installed_web_shell_workspace", return_value=nullcontext(workspace)),
        patch.object(phase, "safari_phase", return_value=nullcontext(browser)),
        patch.object(phase, "ProductUi", return_value=product),
        patch.object(phase, "AgenticUi", return_value=ui),
    ):
        yield SimpleNamespace(browser=browser, ui=ui, peer=peer, peer_factory=peer_factory)


def webdriver_session(identifier: str, *, reduced_motion: bool) -> dict[str, object]:
    return {
        "session_id_sha256": identifier,
        "fresh_w3c_session": True,
        "origin_storage_preflight_empty": True,
        "origin_cache_storage_preflight_empty": True,
        "origin_storage_postcondition_empty": True,
        "origin_cache_storage_postcondition_empty": True,
        "reduced_motion": reduced_motion,
    }


def signed_review_sessions(*, ordinary: str, reduced: str) -> tuple[dict[str, object], ...]:
    tier = {"evidence_tier": "independent_signed_review"}
    return (
        webdriver_session(ordinary, reduced_motion=False) | tier,
        webdriver_session(reduced, reduced_motion=True) | tier,
    )
