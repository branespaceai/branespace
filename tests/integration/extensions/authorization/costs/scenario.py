"""Measure one disposable typed document.read call that refreshes its OAuth token.

Run from a frozen source checkout, using its source-manifest JSON and a fresh
output directory. Setup/verification/cleanup and the in-flight fixture inspection
remain outside product totals. Network/vault seams use the existing test fixture.
"""

import argparse
import hashlib
import json
import signal
import traceback
from contextlib import ExitStack, contextmanager
from functools import wraps
from pathlib import Path
from unittest.mock import patch

from .analysis import analyze
from .native_calls import NativeCallMeter


def _wrap(resources, meter, owner, method, label, omitted, *, required=False):
    if not hasattr(owner, method):
        if required:
            raise RuntimeError("A required scenario entry point is unavailable.")
        omitted.append(label)
        return
    original = getattr(owner, method)

    @wraps(original)
    def call(*args, **kwargs):
        name = label
        if label == "direct.write":
            operation = args[1] if len(args) > 1 else kwargs["operation"]
            if operation not in {"reserve", "mark_dispatch", "settle"}:
                raise AssertionError("Unexpected diagnostic operation.")
            name += "." + operation
        elif label == "refresh.transition":
            command = args[1] if len(args) > 1 else kwargs["command"]
            name += "." + type(command).__name__
        with meter.phase(name):
            return original(*args, **kwargs)

    resources.enter_context(patch.object(owner, method, call))


@contextmanager
def _instrumentation(meter, omitted):
    from branespace.app.services.governance.authorizations.lifecycle import refresh
    from branespace.app.services.governance.capabilities import invocations
    from branespace.app.services.governance.capabilities.invocations import oauth
    from branespace.data_layer.common.authorization_journal.phase.acquisition import (
        RefreshPhaseReader,
    )
    from branespace.data_layer.common.authorization_journal.resource.observation import (
        ResourcePhaseReader,
    )
    from branespace.data_layer.common.transactions.connections import ConnectionOwner
    from tests.integration.extensions.authorization.discovery.test_discovery_attempt import (
        OAuthDiscoveryScenario,
    )

    with ExitStack() as resources:
        for method in (
            "__init__",
            "reserve",
            "require_current",
            "inspect",
            "settle",
            "_authorization",
            "_writer_authorization",
            "_refresh_before_reservation",
            "write",
        ):
            _wrap(
                resources,
                meter,
                oauth._DirectInvocation,
                method,
                "direct." + method.lstrip("_"),
                omitted,
            )
        for method in (
            "_check_current",
            "_closed_facts",
            "_transition",
            "_reserve_current",
            "_record_vault",
            "run",
        ):
            _wrap(
                resources,
                meter,
                refresh._RefreshAttempt,
                method,
                "refresh." + method.lstrip("_"),
                omitted,
            )
        _wrap(
            resources,
            meter,
            refresh,
            "refresh_oauth_authorization",
            "refresh.entry",
            omitted,
            required=True,
        )
        for method, label in (
            ("prepare_capability_provider_invocation", "request.prepare"),
            ("invoke_prepared_capability_provider", "request.execute"),
        ):
            _wrap(resources, meter, invocations, method, label, omitted, required=True)
        for method in ("acquire", "confirm"):
            _wrap(resources, meter, ResourcePhaseReader, method, "resource." + method, omitted)
        _wrap(resources, meter, RefreshPhaseReader, "_ceremony", "ceremony.materialize", omitted)
        original_inspect = OAuthDiscoveryScenario.inspect

        @wraps(original_inspect)
        def inspect(*args, **kwargs):
            with meter.fixture("network.dispatch_assertion"):
                return original_inspect(*args, **kwargs)

        resources.enter_context(patch.object(OAuthDiscoveryScenario, "inspect", inspect))
        original_lease = ConnectionOwner.lease

        @contextmanager
        def lease(*args, **kwargs):
            with meter.lease(), original_lease(*args, **kwargs) as value:
                yield value

        resources.enter_context(patch.object(ConnectionOwner, "lease", lease))
        yield


def _verify_manifest(root, manifest):
    values = json.loads(manifest.read_text())
    if type(values) is not dict or not values:
        raise ValueError("A nonempty frozen-source manifest is required.")
    for relative, expected in values.items():
        path = Path(relative)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError("Frozen-source manifest path is invalid.")
        if hashlib.sha256((root / path).read_bytes()).hexdigest() != expected:
            raise ValueError("Frozen-source manifest does not match the loaded source tree.")
    return hashlib.sha256(manifest.read_bytes()).hexdigest()


def run(output_dir, manifest, *, timeout_seconds=300):
    """Return raw evidence and derived totals; never contact a live OAuth provider."""
    root = Path(__file__).resolve().parents[5]
    output_dir, manifest = Path(output_dir), Path(manifest)
    output_dir.mkdir(parents=True, exist_ok=True)
    if any((output_dir / name).exists() for name in ("execution.json", "breakdown.json")):
        raise ValueError("Use a fresh measurement output directory.")
    manifest_digest = _verify_manifest(root, manifest)
    if not hasattr(signal, "SIGALRM") or not 1 <= timeout_seconds <= 600:
        raise ValueError("This bounded runner needs POSIX alarms and a 1–600 second budget.")
    from tests.integration.extensions.authorization.discovery.test_typed_source import (
        TypedOAuthSourceTests,
    )

    meter, omitted = NativeCallMeter(root=root), []
    harness = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in Path(__file__).parent.glob("*.py")
    }

    def save(*, complete=False, error=None):
        result = meter.direct_report()
        result.update(
            complete=complete,
            scenario="typed_document_read_with_oauth_refresh",
            source_manifest_sha256=manifest_digest,
            harness_sha256=harness,
            unavailable_phase_hooks=omitted,
            error_type=None if error is None else type(error).__name__,
        )
        if error is not None:
            result["error_sites"] = [
                f"{Path(frame.filename).name}:{frame.lineno}:{frame.name}"
                for frame in traceback.extract_tb(error.__traceback__)
            ]
        if not complete or error is not None or result["lifecycle"]["live"] != 0:
            result["valid"] = False
        (output_dir / "execution.json").write_text(
            json.dumps(result, indent=2, sort_keys=True) + "\n"
        )
        return result

    def timeout(*_arguments):
        raise TimeoutError("Disposable OAuth measurement exceeded its execution budget.")

    prior_handler = signal.signal(signal.SIGALRM, timeout)
    signal.alarm(timeout_seconds)
    error = None
    case = None
    try:
        with meter.enabled():
            try:
                with meter.measure("setup.class"):
                    TypedOAuthSourceTests.setUpClass()
                print("setup.class.complete", flush=True)
                case = TypedOAuthSourceTests("runTest")
                try:
                    with meter.measure("setup.refresh"):
                        case.setUp()
                        vault = case.prepare_resource_call(expires_in=90, allow_refresh=True)
                        before = case.inspect()
                    print("setup.refresh.complete", flush=True)
                    with (
                        meter.measure("action.refresh"),
                        _instrumentation(meter, omitted),
                        meter.phase("request.refresh"),
                        case.network(
                            (
                                dict(
                                    access_token="typed.synthetic.renewed",
                                    refresh_token="typed.synthetic.rotated",
                                    token_type="Bearer",
                                    expires_in=3600,
                                ),
                            )
                        ),
                    ):
                        invoked, socket, expected = case.invoke_resource(vault)
                    save()
                    print("action.refresh.complete", flush=True)
                    with meter.measure("verification.refresh"):
                        case.assertEqual(invoked.invocation_state, "succeeded")
                        case.assertEqual(dict(invoked.response_envelope.data), expected)
                        case.assertEqual(len(socket.sent), 1)
                        case.assertIn(b"Bearer typed.synthetic.renewed", socket.sent[0])
                        case.assertEqual(
                            [item.invocation_state for item in case.resource_traces()],
                            ["reserved", "dispatch_started", "succeeded"],
                        )
                        after = case.inspect()
                        case.assertEqual(after.binding, before.binding)
                        case.assertEqual(
                            after.pointer["bundle_revision"], before.pointer["bundle_revision"] + 1
                        )
                        case.assertEqual(len(case.sockets), 1)
                    print("verification.refresh.complete", flush=True)
                finally:
                    with meter.measure("cleanup.refresh"):
                        if case is not None and not case.doCleanups():
                            raise AssertionError("Fixture cleanup failed.")
            finally:
                with meter.measure("cleanup.class"):
                    TypedOAuthSourceTests.doClassCleanups()
                    if TypedOAuthSourceTests.tearDown_exceptions:
                        raise AssertionError("Class fixture cleanup failed.")
    except BaseException as caught:
        error = caught
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, prior_handler)
    result = save(complete=True, error=error)
    derived = None
    if result["valid"]:
        try:
            derived = analyze(result)
            if derived["totals"]["product"]["untraced_execution"]:
                raise AssertionError("OAuth product SQL could not be identified.")
        except BaseException as caught:
            result = save(complete=True, error=caught)
        else:
            (output_dir / "breakdown.json").write_text(
                json.dumps(derived, indent=2, sort_keys=True) + "\n"
            )
    return result, derived


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--timeout-seconds", type=int, default=300)
    args = parser.parse_args()
    result, derived = run(args.output_dir, args.manifest, timeout_seconds=args.timeout_seconds)
    print(
        json.dumps(
            {
                "valid": result["valid"],
                "error_type": result["error_type"],
                "observer_errors": result["observer_errors"],
                "lifecycle": result["lifecycle"],
                "totals": None if derived is None else derived["totals"],
                "unavailable_phase_hooks": result["unavailable_phase_hooks"],
            }
        ),
        flush=True,
    )
    return 0 if result["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
