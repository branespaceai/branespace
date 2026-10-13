"""Independently authenticate captain-provided node identity candidates."""

import asyncio
import json
import time
from contextlib import suppress
from dataclasses import dataclass, field
from uuid import UUID, uuid4

import httpx2

from branespace.app.runtime.managed.client import DeploymentDescriptor, _nonfinite, _object
from branespace.app.runtime.managed.issuer_transport import BoundedHttpsTransport
from branespace.app.services.governance.identity.settlement import await_owned
from branespace.kernel.ports.governance.managed_access import MANAGED_EXECUTION_CONTRACT

from .node_credentials import (
    NodeCredentialError,
    NodeCredentialTarget,
    PreparedNodeCredential,
    node_bearer_for_target,
)

_PROOF_SEAL = object()
_PROOF_TIMEOUT_SECONDS = 10.0


@dataclass(frozen=True, slots=True)
class VerifiedNodeEnrollment:
    """Trusted transport evidence, never constructed from a supplied receipt."""

    target: NodeCredentialTarget
    credential_id: str
    node_id: str
    node_revision: int
    service_generation: int
    challenge: str
    _seal: object = field(repr=False, compare=False)


def require_node_enrollment_proof(proof, *, prepared, node_id, node_revision):
    if (
        type(proof) is not VerifiedNodeEnrollment
        or proof._seal is not _PROOF_SEAL
        or proof.target != prepared.registration.target
        or proof.credential_id != prepared.registration.credential_id
        or proof.node_id != node_id
        or proof.node_revision != node_revision
    ):
        raise NodeCredentialError("An independently authenticated exact node proof is required.")
    return proof


async def verify_node_enrollment(*, vault, prepared, node_id, node_revision, ca_file=None):
    """No identity/captain receipt is trusted before proving its new-work bearer.

    This read-only challenge enrolls nothing, grants no authority and never
    accepts a supplied principal, issuer, service origin or namespace change.
    """
    try:
        if (
            type(prepared) is not PreparedNodeCredential
            or prepared.registration.target.purpose != "new_work"
            or type(node_id) is not str
            or str(UUID(node_id)) != node_id
            or type(node_revision) is not int
            or node_revision < 1
        ):
            raise ValueError
        target = prepared.registration.target
        challenge = str(uuid4())
        deadline = time.monotonic() + _PROOF_TIMEOUT_SECONDS
        async with asyncio.timeout(_PROOF_TIMEOUT_SECONDS):
            candidate = DeploymentDescriptor.model_validate(
                await _exchange(
                    "GET",
                    target.service_origin + "/api/managed/v1/deployment",
                    ca_file=ca_file,
                    deadline=deadline,
                )
            )
            authority = target.authority_scope
            if (candidate.store_id, candidate.history_id) != (
                authority.store_id,
                authority.history_id,
            ) or MANAGED_EXECUTION_CONTRACT not in candidate.supported_contracts:
                raise ValueError
            bearer = node_bearer_for_target(vault=vault, prepared=prepared, target=target)
            value = await _exchange(
                "POST",
                target.service_origin + "/api/managed/v1/execution/node/proof",
                ca_file=ca_file,
                deadline=deadline,
                headers={
                    "Authorization": bearer.reveal(),
                    "Branespace-Store": authority.store_id,
                    "Branespace-History": authority.history_id,
                    "Branespace-Contract": MANAGED_EXECUTION_CONTRACT,
                },
                body={"node_id": node_id, "node_revision": node_revision, "challenge": challenge},
            )
        expected = {
            "schema_version": 1,
            "service_origin": target.service_origin,
            **authority.payload(),
            "node_id": node_id,
            "node_revision": node_revision,
            "credential_id": prepared.registration.credential_id,
            "purpose": "new_work",
            "challenge": challenge,
        }
        if (
            set(value) != {*expected, "service_generation"}
            or any(value[name] != item for name, item in expected.items())
            or type(value["schema_version"]) is not int
            or type(value["node_revision"]) is not int
            or type(value["service_generation"]) is not int
            or value["service_generation"] < 1
        ):
            raise ValueError
        return VerifiedNodeEnrollment(
            target,
            prepared.registration.credential_id,
            node_id,
            node_revision,
            value["service_generation"],
            challenge,
            _PROOF_SEAL,
        )
    except Exception:
        raise NodeCredentialError("Live node enrollment proof is unavailable or differs.") from None


async def _exchange(method, url, *, ca_file, deadline, headers=None, body=None):
    expected = httpx2.URL(url)

    def validate_endpoint(candidate):
        if httpx2.URL(candidate) != expected:
            raise ValueError

    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    transport = BoundedHttpsTransport(
        validate_endpoint=validate_endpoint,
        ca_file=ca_file,
        timeout_seconds=remaining,
    )

    def exchange():
        try:
            with httpx2.Client(
                transport=transport,
                follow_redirects=False,
                trust_env=False,
                headers={"Accept": "application/json", "Accept-Encoding": "identity"},
            ) as client:
                return client.request(
                    method, url, headers=headers, **({"json": body} if body is not None else {})
                )
        except Exception:
            # Do not leave request-bearing worker exceptions for asyncio to log.
            return None

    task = asyncio.create_task(asyncio.to_thread(exchange))
    try:
        response = await asyncio.wait_for(asyncio.shield(task), timeout=remaining)
    except (asyncio.CancelledError, TimeoutError) as interrupted:
        # Seal before yielding: cleanup must not queue behind an undispatched
        # request in a saturated executor and allow it to start after cancel.
        transport.seal()
        if not transport.started:
            task.cancel()
        with suppress(asyncio.CancelledError):
            await await_owned(task)
        # This POST is a read-only credential challenge. Cancellation neither
        # enrolls nor activates a node and makes no claim about remote effects.
        raise interrupted
    if response is None:
        raise ValueError
    return _response(response)


def _response(response):
    if (
        response.status_code != 200
        or response.headers.get("content-encoding", "identity") != "identity"
        or response.headers.get("content-type", "").split(";", 1)[0] != "application/json"
    ):
        raise ValueError
    content = response.content
    if len(content) > 16_384:
        raise ValueError
    value = json.loads(content, object_pairs_hook=_object, parse_constant=_nonfinite)
    if type(value) is not dict:
        raise ValueError
    return value
