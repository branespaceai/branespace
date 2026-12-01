"""Installed release worker for two server-owned denials of normal fresh renewal requests."""

import errno
import hashlib
import http.client
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from collections import Counter
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.web_shell.release_custody import verify_web_shell_release

LOOPBACK = "127.0.0.1"


def require(condition, label):
    if not condition:
        raise RuntimeError(label)


def new_listener(stack):
    listener = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
    listener.bind((LOOPBACK, 0))
    return listener


@contextmanager
def serve(asgi, core, proxy):
    import uvicorn

    server = uvicorn.Server(
        uvicorn.Config(
            asgi,
            access_log=False,
            log_config=None,
            log_level="critical",
            lifespan="off",
            timeout_graceful_shutdown=3,
            ws="none",
        )
    )
    core_thread = threading.Thread(target=server.run, kwargs={"sockets": [core]})
    proxy_thread = threading.Thread(target=proxy.serve_forever, kwargs={"poll_interval": 0.05})
    core_thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and time.monotonic() < deadline and core_thread.is_alive():
            time.sleep(0.01)
        require(server.started, "owned HTTP process failed to start")
        proxy_thread.start()
        try:
            yield
        finally:
            proxy.shutdown()
            proxy_thread.join(timeout=3)
            require(not proxy_thread.is_alive(), "Shell thread did not settle")
    finally:
        server.should_exit = True
        core_thread.join(timeout=6)
        require(not core_thread.is_alive(), "ASGI thread did not settle")


class Reply:
    """Keep accidental failure text free of fixture material."""

    def __init__(self, resp):
        require(len(resp.getheaders()) <= 32, "response headers")
        self.headers = {key.lower(): value for key, value in resp.getheaders()}
        require(len(self.headers) == len(resp.getheaders()), "duplicate response headers")
        self.status_code = resp.status
        self.text = "private fixture response"
        data = resp.read(16385)
        require(len(data) <= 16384, "response size")
        self.body = json.loads(data)

    def json(self):
        return self.body


def measure(work, original):
    import selected_shell as fixture

    from branespace.app.runtime.web_shell.release_custody import materialize_verified_web_shell
    from branespace.app.services.governance.local_access.browser_bindings import (
        challenge_messages as crypto,
    )

    observations = []
    with ExitStack() as stack:
        core = new_listener(stack)
        shell = new_listener(stack)
        core_addr, shell_addr = core.getsockname(), shell.getsockname()
        origin = "http://" + LOOPBACK + ":" + str(shell_addr[1])
        allowed = {core_addr, shell_addr}

        def fixed_loopback(event, args):
            if event == "socket.connect" and args[0].family in (socket.AF_INET, socket.AF_INET6):
                require(args[1] in allowed, "connection outside owned listeners")
            elif event == "socket.bind" and args[0].family in (socket.AF_INET, socket.AF_INET6):
                raise RuntimeError("unapproved additional listener")

        sys.addaudithook(fixed_loopback)
        contents = stack.enter_context(materialize_verified_web_shell(original, parent=work))
        sys.path.insert(0, str(contents.root))
        from _web_shell_http import create_server_from_listener

        proxy = create_server_from_listener(
            artifact_root=contents.root,
            listener=shell,
            core_origin="http://" + LOOPBACK + ":" + str(core_addr[1]),
        )
        stack.callback(proxy.server_close)

        class Client(fixture.OrdinaryBrowserRequests, unittest.TestCase):
            pass

        workflow = Client()
        stack.callback(workflow.doCleanups)
        workflow.initialize_shell()
        installation = str(uuid4())
        owner = fixture.SelectedShellAuthority(
            workflow.home,
            workflow.store_factory(),
            workflow.storage,
            origin=origin,
            installation_id=installation,
        )
        stack.callback(owner.registry.close)
        stack.callback(owner.coordinator.close)
        seen = Counter()
        base = "/api/v2/shell/browser-bindings"
        routes = {
            "/registration-challenges",
            "/registrations",
            f"/{workflow.binding_id}/renewal-challenges",
            f"/{workflow.binding_id}/renewals",
        }

        async def observed_app(scope, receive, send):
            require(scope["type"] == "http" and scope["method"] == "POST", "unexpected method")
            require(scope["path"] in {base + route for route in routes}, "unexpected operation")
            seen[scope["path"].rsplit("/", 1)[-1]] += 1
            await owner.app(scope, receive, send)

        def post(path, schema, *, authenticated=True, **payload):
            require(path in routes, "client operation")
            conn = http.client.HTTPConnection(*shell_addr, timeout=6)
            try:
                headers = {
                    "Origin": origin,
                    "Content-Type": "application/json",
                    "Connection": "close",
                }
                if authenticated:
                    headers["Authorization"] = "Bearer " + owner.token
                conn.request(
                    "POST",
                    base + path,
                    headers=headers,
                    body=json.dumps({"schema": schema, "version": 2, **payload}).encode("utf-8"),
                )
                return Reply(conn.getresponse())
            finally:
                conn.close()

        owner.post = post
        pending = []
        valid = 0
        coordinator = owner.coordinator
        kind = type(coordinator)
        challenge_method = kind.create_renewal_challenge
        verifier = crypto.verify_p256_p1363_signature
        sign = fixture.sign

        def ordinary_signature(private_key, message):
            nonlocal valid
            signature = sign(private_key, message)
            verifier(
                public_spki_base64url=workflow.public,
                signing_input=message,
                signature_base64url=signature,
            )
            valid += 1
            return signature

        def issued(subject, request):
            require(subject is coordinator, "different coordinator")
            result = challenge_method(subject, request)
            require(result.created and result.challenge_id not in pending, "challenge not fresh")
            pending.append(result.challenge_id)
            if len(pending) == 2:
                with subject._lock:
                    subject._consume_challenge(result.challenge_id, operation="renewal")
            return result

        def decline_valid_signature(**kwargs):
            verifier(**kwargs)
            raise crypto.BrowserBindingProofInvalidError("isolated verification denial")

        with serve(observed_app, core, proxy):
            workflow.register(owner)
            before = workflow.store_factory().list_for_installation(installation)
            require(len(before) == 1 and before[0].active, "registration readback")
            with (
                patch.object(kind, "create_renewal_challenge", issued),
                patch.object(fixture, "sign", ordinary_signature),
                patch.object(
                    crypto, "verify_p256_p1363_signature", side_effect=decline_valid_signature
                ) as checked,
                patch.object(
                    type(owner.registry),
                    "issue_binding_session",
                    autospec=True,
                    side_effect=type(owner.registry).issue_binding_session,
                ) as issue,
            ):
                for status, code, message in (
                    (401, "proof_invalid", "The browser-binding proof is invalid."),
                    (
                        409,
                        "challenge_consumed",
                        "The browser-binding challenge was already consumed.",
                    ),
                ):
                    reply = workflow.renewal_response(owner)
                    require(reply.status_code == status, "unexpected refusal status")
                    require(
                        reply.headers.get("cache-control") == "no-store", "unexpected cache policy"
                    )
                    require(
                        reply.headers.get("content-type") == "application/json",
                        "unexpected response type",
                    )
                    expected = {
                        "schema": "shell.browser_binding.error.v2",
                        "version": 2,
                        "code": code,
                        "message": message,
                        "retryable": False,
                    }
                    require(
                        json.dumps(reply.json(), sort_keys=True)
                        == json.dumps(expected, sort_keys=True),
                        "unexpected public error envelope",
                    )
                    require(coordinator._challenges[pending[-1]].consumed, "one-use state")
                    observations.append(
                        {
                            "status": status,
                            "code": code,
                            "no_store": True,
                            "exact_error_envelope": True,
                        }
                    )
                require(
                    checked.call_count == 1 and issue.call_count == 0, "server verification/issue"
                )
        require(
            seen
            == {
                "registration-challenges": 1,
                "registrations": 1,
                "renewal-challenges": 2,
                "renewals": 2,
            },
            "request counts",
        )
        require(valid == len(pending) == 2, "unique valid requests")
        with coordinator._lock:
            require(all(coordinator._challenges[key].consumed for key in pending), "consumed cases")
        owner.coordinator.close()
        owner.registry.close()
        reopened = fixture.select_core_storage(workflow.home).browser_binding_storage()
        unchanged = reopened.list_for_installation(installation) == before
        require(unchanged, "cold SQLite state")
    for address in (core_addr, shell_addr):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as closed:
            closed.settimeout(1)
            require(closed.connect_ex(address) == errno.ECONNREFUSED, "listener not closed")
    return {
        "schema": "branespace.installed_browser_renewal_check.v1",
        "fixture_sha256": {
            path.name: "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
            for path in (Path(__file__), Path(fixture.__file__))
        },
        "core_wheel_sha256": original.core_wheel.sha256,
        "shell_archive_sha256": original.shell_archive.sha256,
        "compatibility_record_sha256": original.compatibility_record.sha256,
        "compatibility_lock_sha256": original.compatibility_lock.sha256,
        "integration_contract_sha256": original.integration_contract.sha256,
        "source_commit": json.loads(original.compatibility_record.contents)["core"][
            "source_commit"
        ],
        "ordinary_registration_count": 1,
        "valid_unique_renewal_signatures": valid,
        "renewal_requests_received": seen["renewals"],
        "server_signature_checks": checked.call_count,
        "consumed_fresh_challenges": len(pending),
        "new_authority_grants": issue.call_count,
        "cold_sqlite_binding_inventory_unchanged": unchanged,
        "owned_threads_settled": 2,
        "owned_listeners_closed": 2,
        "wire_responses": observations,
    }


def main():
    if len(sys.argv) != 7:
        raise ValueError("the five selected release files and compatibility digest are required")
    record, lock, archive, wheel, contract = map(Path, sys.argv[1:6])
    inputs = dict(
        compatibility_record_path=record,
        expected_compatibility_record_sha256=sys.argv[6],
        compatibility_lock_path=lock,
        shell_archive_path=archive,
        core_wheel_path=wheel,
        integration_contract_path=contract,
    )
    os.umask(0o077)
    original = verify_web_shell_release(**inputs)
    # The standalone interpreter imports Core from its installed wheel. Only
    # the release-selected test fixture is added after Core has been captured.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    with tempfile.TemporaryDirectory(prefix="brane-http-") as directory:
        result = measure(Path(directory).resolve(), original)
        require(verify_web_shell_release(**inputs) == original, "release inputs changed")
    print(json.dumps(result, sort_keys=True, separators=(",", ":"), ensure_ascii=True))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.exit("installed browser renewal check failed")
