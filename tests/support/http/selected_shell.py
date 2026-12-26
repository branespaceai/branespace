"""Normal ephemeral registration and renewal shared by selected-store and installed HTTP checks."""

import hmac
import secrets
import tempfile
from pathlib import Path
from uuid import uuid4

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.governance.local_access.browser_bindings import (
    BrowserBindingAuthorityCoordinator,
    BrowserBindingAuthorityGate,
    contracts,
    decode_canonical_base64url,
    encode_canonical_base64url,
)
from branespace.app.services.governance.local_access.http_command_authority import (
    LocalHttpCommandAuthorityVerifier,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.governance.http_command_authority import BINDING_CREDENTIAL_SCHEMA


class SelectedShellAuthority:
    def __init__(self, home, store, conversations, *, origin, installation_id):
        from branespace.app.runtime.inspection.status import local_status_service
        from branespace.app.server.features.governance.local_access.composition import (
            AppBrowserBindingEndpoint,
        )
        from branespace.surfaces.http.application.asgi import create_asgi_app
        from branespace.surfaces.http.application.services import HttpServices

        self.token = secrets.token_urlsafe(32)
        self.generation = str(uuid4())
        self.scope = f"app_home:{home}"
        self.gate = BrowserBindingAuthorityGate(
            store=store, installation_id=installation_id, shell_origin=origin
        )
        handoff = secrets.token_urlsafe(32)
        self.registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=self.generation,
            shell_origin=origin,
            actor_id="local.node.operator",
            authority_scope=self.scope,
            handoff_code=handoff,
            binding_authority_validator=self.gate.allows,
        )
        self.presenter = self.registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=handoff),
            shell_origin=origin,
            actor_id="local.node.operator",
            authority_scope=self.scope,
            host_generation_id=self.generation,
        )
        self.coordinator = BrowserBindingAuthorityCoordinator(
            installation_id=installation_id,
            shell_origin=origin,
            authority_scope=self.scope,
            authority_token=self.token,
            host_generation_id=self.generation,
            supervisor_lifetime_id=str(uuid4()),
            store=store,
            presenter_registry=self.registry,
            authority_gate=self.gate,
        )
        self.app = create_asgi_app(
            services=HttpServices(
                status_service=local_status_service(home, storage_provider=conversations),
                local_http_command_authority_verifier=LocalHttpCommandAuthorityVerifier(
                    expected_token=self.token,
                    authority_scope=self.scope,
                ),
                browser_binding_endpoint=AppBrowserBindingEndpoint(self.coordinator),
            )
        )


class OrdinaryBrowserRequests:
    def initialize_shell(self, *, selected=True):
        self.home = ensure_home(Path(self.enterContext(tempfile.TemporaryDirectory())) / "home")
        if selected:
            initialize_selected_core(self.home)
            selected = self.enterContext(select_core_storage(self.home))
            self.storage = selected.conversation_storage()
            self.store_factory = selected.browser_binding_storage
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.public = encode_canonical_base64url(
            self.key.public_key().public_bytes(
                serialization.Encoding.DER,
                serialization.PublicFormat.SubjectPublicKeyInfo,
            )
        )
        self.binding_id = str(uuid4())
        self.page = str(uuid4())

    def register(self, owner):
        challenge = owner.post(
            "/registration-challenges",
            contracts.REGISTRATION_CHALLENGE_REQUEST_SCHEMA,
            binding_id=self.binding_id,
            registration_request_id=str(uuid4()),
            launch_presenter_session_id=owner.presenter.presenter_session_id,
            credential_schema=BINDING_CREDENTIAL_SCHEMA,
            public_spki_base64url=self.public,
        )
        self.assertEqual(challenge.status_code, 201, challenge.text)
        value = challenge.json()
        signing_input = decode_canonical_base64url(value["signing_input_base64url"])
        key = decode_canonical_base64url(owner.presenter.presenter_session_key)
        proof = owner.post(
            "/registrations",
            contracts.REGISTRATION_PROOF_SCHEMA,
            challenge_id=value["challenge_id"],
            binding_id=self.binding_id,
            launch_presenter_session_id=owner.presenter.presenter_session_id,
            ecdsa_signature_base64url=sign(self.key, signing_input),
            launch_presenter_mac="hmac-sha256:" + hmac.digest(key, signing_input, "sha256").hex(),
        )
        self.assertEqual(proof.status_code, 201, proof.text)
        self.assertEqual(proof.headers["cache-control"], "no-store")

    def renewal_response(self, owner):
        challenge = owner.post(
            f"/{self.binding_id}/renewal-challenges",
            contracts.RENEWAL_CHALLENGE_REQUEST_SCHEMA,
            authenticated=False,
            binding_id=self.binding_id,
            page_instance_id=self.page,
            renewal_request_id=str(uuid4()),
        )
        self.assertEqual(challenge.status_code, 201, challenge.text)
        value = challenge.json()
        return owner.post(
            f"/{self.binding_id}/renewals",
            contracts.RENEWAL_PROOF_SCHEMA,
            authenticated=False,
            challenge_id=value["challenge_id"],
            binding_id=self.binding_id,
            ecdsa_signature_base64url=sign(
                self.key, decode_canonical_base64url(value["signing_input_base64url"])
            ),
        )


def sign(private_key: ec.EllipticCurvePrivateKey, signing_input: bytes) -> str:
    signature = private_key.sign(signing_input, ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(signature)
    return encode_canonical_base64url(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
