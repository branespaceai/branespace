from __future__ import annotations

from branespace.app.services.governance.local_access.browser_bindings import (
    BrowserBindingAuthorityCoordinator,
    BrowserBindingProtocolError,
    InventoryProof,
    ManagementChallengeRequest,
    PairingChallengeRequest,
    PairingProof,
    RegistrationChallengeRequest,
    RegistrationProof,
    RenewalChallengeRequest,
    RenewalProof,
    RevocationProof,
)
from branespace.app.services.governance.local_access.browser_bindings.contracts import (
    INVENTORY_PROOF_SCHEMA,
    MANAGEMENT_CHALLENGE_REQUEST_SCHEMA,
    PAIRING_CHALLENGE_REQUEST_SCHEMA,
    PAIRING_PROOF_SCHEMA,
    REGISTRATION_CHALLENGE_REQUEST_SCHEMA,
    REGISTRATION_PROOF_SCHEMA,
    RENEWAL_CHALLENGE_REQUEST_SCHEMA,
    RENEWAL_PROOF_SCHEMA,
    REVOCATION_PROOF_SCHEMA,
    exact_payload,
)
from branespace.app.services.governance.local_access.shell_authority_handoff import (
    ShellAuthorityHandoffResult,
)
from branespace.app.services.governance.local_access.shell_session_reattachment import (
    InMemoryShellSessionReattachmentRegistry,
    ShellSessionReattachmentMaterial,
    ShellSessionReattachmentProof,
    ShellSessionReattachmentResult,
    ShellSessionReattachmentUnavailableError,
    ShellSessionReattachmentValidationError,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
    WebShellPresenterSession,
    WebShellPresenterUnavailableError,
    WebShellPresenterValidationError,
)
from branespace.surfaces.http.features.governance.local_access.contracts import (
    BrowserBindingHttpProjection,
    ShellAuthorityHandoffProjection,
    ShellSessionReattachmentMaterialProjection,
    ShellSessionReattachmentResultProjection,
    WebShellPresenterSessionProjection,
)


class AppBrowserBindingEndpoint:
    """Translate closed HTTP payloads into one binding-authority coordinator."""

    def __init__(self, coordinator: BrowserBindingAuthorityCoordinator) -> None:
        if type(coordinator) is not BrowserBindingAuthorityCoordinator:
            raise TypeError("browser-binding coordinator is invalid.")
        self._coordinator = coordinator

    def accepts_origin(self, *, origin: str) -> bool:
        return self._coordinator.accepts_origin(origin=origin)

    def accepts_shell_host(self, *, shell_host: str) -> bool:
        return self._coordinator.accepts_shell_host(shell_host=shell_host)

    def create_registration_challenge(
        self, payload: dict[str, object]
    ) -> BrowserBindingHttpProjection:
        try:
            exact = exact_payload(
                payload,
                schema=REGISTRATION_CHALLENGE_REQUEST_SCHEMA,
                fields=frozenset(
                    {
                        "schema",
                        "version",
                        "binding_id",
                        "registration_request_id",
                        "launch_presenter_session_id",
                        "credential_schema",
                        "public_spki_base64url",
                    }
                ),
            )
            result = self._coordinator.create_registration_challenge(
                RegistrationChallengeRequest(
                    binding_id=exact["binding_id"],
                    registration_request_id=exact["registration_request_id"],
                    launch_presenter_session_id=exact["launch_presenter_session_id"],
                    credential_schema=exact["credential_schema"],
                    public_spki_base64url=exact["public_spki_base64url"],
                )
            )
            return BrowserBindingHttpProjection(
                status_code=201 if result.created else 200,
                payload=result.to_payload(),
            )
        except BrowserBindingProtocolError as error:
            return _binding_error(error)
        except TypeError, ValueError:
            return _binding_error(BrowserBindingProtocolError("invalid_request"))

    def complete_registration(self, payload: dict[str, object]) -> BrowserBindingHttpProjection:
        try:
            exact = exact_payload(
                payload,
                schema=REGISTRATION_PROOF_SCHEMA,
                fields=frozenset(
                    {
                        "schema",
                        "version",
                        "challenge_id",
                        "binding_id",
                        "launch_presenter_session_id",
                        "ecdsa_signature_base64url",
                        "launch_presenter_mac",
                    }
                ),
            )
            result = self._coordinator.complete_registration(
                RegistrationProof(
                    challenge_id=exact["challenge_id"],
                    binding_id=exact["binding_id"],
                    launch_presenter_session_id=exact["launch_presenter_session_id"],
                    ecdsa_signature_base64url=exact["ecdsa_signature_base64url"],
                    launch_presenter_mac=exact["launch_presenter_mac"],
                )
            )
            return BrowserBindingHttpProjection(
                status_code=201 if result.created else 200,
                payload=result.to_payload(),
            )
        except BrowserBindingProtocolError as error:
            return _binding_error(error)
        except TypeError, ValueError:
            return _binding_error(BrowserBindingProtocolError("invalid_request"))

    def create_renewal_challenge(
        self, *, binding_id: str, payload: dict[str, object]
    ) -> BrowserBindingHttpProjection:
        try:
            exact = exact_payload(
                payload,
                schema=RENEWAL_CHALLENGE_REQUEST_SCHEMA,
                fields=frozenset(
                    {
                        "schema",
                        "version",
                        "binding_id",
                        "page_instance_id",
                        "renewal_request_id",
                    }
                ),
            )
            if exact["binding_id"] != binding_id:
                raise BrowserBindingProtocolError("invalid_request")
            result = self._coordinator.create_renewal_challenge(
                RenewalChallengeRequest(
                    binding_id=exact["binding_id"],
                    page_instance_id=exact["page_instance_id"],
                    renewal_request_id=exact["renewal_request_id"],
                )
            )
            return BrowserBindingHttpProjection(
                status_code=201 if result.created else 200,
                payload=result.to_payload(),
            )
        except BrowserBindingProtocolError as error:
            return _binding_error(error)
        except TypeError, ValueError:
            return _binding_error(BrowserBindingProtocolError("invalid_request"))

    def complete_renewal(
        self, *, binding_id: str, payload: dict[str, object]
    ) -> BrowserBindingHttpProjection:
        try:
            exact = exact_payload(
                payload,
                schema=RENEWAL_PROOF_SCHEMA,
                fields=frozenset(
                    {
                        "schema",
                        "version",
                        "challenge_id",
                        "binding_id",
                        "ecdsa_signature_base64url",
                    }
                ),
            )
            if exact["binding_id"] != binding_id:
                raise BrowserBindingProtocolError("invalid_request")
            result = self._coordinator.complete_renewal(
                RenewalProof(
                    challenge_id=exact["challenge_id"],
                    binding_id=exact["binding_id"],
                    ecdsa_signature_base64url=exact["ecdsa_signature_base64url"],
                )
            )
            return BrowserBindingHttpProjection(
                status_code=201 if result.created else 200,
                payload=result.to_payload(),
            )
        except BrowserBindingProtocolError as error:
            return _binding_error(error)
        except TypeError, ValueError:
            return _binding_error(BrowserBindingProtocolError("invalid_request"))

    def create_pairing_challenge(
        self, *, binding_id: str, payload: dict[str, object]
    ) -> BrowserBindingHttpProjection:
        try:
            exact = exact_payload(
                payload,
                schema=PAIRING_CHALLENGE_REQUEST_SCHEMA,
                fields=frozenset(
                    {
                        "schema",
                        "version",
                        "binding_id",
                        "page_instance_id",
                        "pairing_request_id",
                        "target_browser",
                    }
                ),
            )
            if exact["binding_id"] != binding_id:
                raise BrowserBindingProtocolError("invalid_request")
            result = self._coordinator.create_pairing_challenge(
                PairingChallengeRequest(
                    binding_id=exact["binding_id"],
                    page_instance_id=exact["page_instance_id"],
                    pairing_request_id=exact["pairing_request_id"],
                    target_browser=exact["target_browser"],
                )
            )
            return BrowserBindingHttpProjection(
                status_code=201 if result.created else 200,
                payload=result.to_payload(),
            )
        except BrowserBindingProtocolError as error:
            return _binding_error(error)
        except TypeError, ValueError:
            return _binding_error(BrowserBindingProtocolError("invalid_request"))

    def complete_pairing(
        self, *, binding_id: str, payload: dict[str, object]
    ) -> BrowserBindingHttpProjection:
        try:
            exact = exact_payload(
                payload,
                schema=PAIRING_PROOF_SCHEMA,
                fields=frozenset(
                    {
                        "schema",
                        "version",
                        "challenge_id",
                        "binding_id",
                        "ecdsa_signature_base64url",
                    }
                ),
            )
            if exact["binding_id"] != binding_id:
                raise BrowserBindingProtocolError("invalid_request")
            result = self._coordinator.complete_pairing(
                PairingProof(
                    challenge_id=exact["challenge_id"],
                    binding_id=exact["binding_id"],
                    ecdsa_signature_base64url=exact["ecdsa_signature_base64url"],
                )
            )
            return BrowserBindingHttpProjection(
                status_code=201 if result.created else 200,
                payload=result.to_payload(),
            )
        except BrowserBindingProtocolError as error:
            return _binding_error(error)
        except TypeError, ValueError:
            return _binding_error(BrowserBindingProtocolError("invalid_request"))

    def create_management_challenge(
        self, *, binding_id: str, payload: dict[str, object]
    ) -> BrowserBindingHttpProjection:
        try:
            exact = exact_payload(
                payload,
                schema=MANAGEMENT_CHALLENGE_REQUEST_SCHEMA,
                fields=frozenset(
                    {
                        "schema",
                        "version",
                        "binding_id",
                        "page_instance_id",
                        "management_request_id",
                        "operation",
                        "target_binding_id",
                        "reason_code",
                    }
                ),
            )
            if exact["binding_id"] != binding_id:
                raise BrowserBindingProtocolError("invalid_request")
            result = self._coordinator.create_management_challenge(
                ManagementChallengeRequest(
                    binding_id=exact["binding_id"],
                    page_instance_id=exact["page_instance_id"],
                    management_request_id=exact["management_request_id"],
                    operation=exact["operation"],
                    target_binding_id=exact["target_binding_id"],
                    reason_code=exact["reason_code"],
                )
            )
            return BrowserBindingHttpProjection(
                status_code=201 if result.created else 200,
                payload=result.to_payload(),
            )
        except BrowserBindingProtocolError as error:
            return _binding_error(error)
        except TypeError, ValueError:
            return _binding_error(BrowserBindingProtocolError("invalid_request"))

    def complete_inventory(
        self, *, binding_id: str, payload: dict[str, object]
    ) -> BrowserBindingHttpProjection:
        return self._complete_management_proof(
            binding_id=binding_id,
            payload=payload,
            schema=INVENTORY_PROOF_SCHEMA,
            operation="inventory",
        )

    def complete_revocation(
        self, *, binding_id: str, payload: dict[str, object]
    ) -> BrowserBindingHttpProjection:
        return self._complete_management_proof(
            binding_id=binding_id,
            payload=payload,
            schema=REVOCATION_PROOF_SCHEMA,
            operation="revocation",
        )

    def _complete_management_proof(
        self,
        *,
        binding_id: str,
        payload: dict[str, object],
        schema: str,
        operation: str,
    ) -> BrowserBindingHttpProjection:
        try:
            exact = exact_payload(
                payload,
                schema=schema,
                fields=frozenset(
                    {
                        "schema",
                        "version",
                        "challenge_id",
                        "binding_id",
                        "ecdsa_signature_base64url",
                    }
                ),
            )
            if exact["binding_id"] != binding_id:
                raise BrowserBindingProtocolError("invalid_request")
            proof_type = InventoryProof if operation == "inventory" else RevocationProof
            proof = proof_type(
                challenge_id=exact["challenge_id"],
                binding_id=exact["binding_id"],
                ecdsa_signature_base64url=exact["ecdsa_signature_base64url"],
            )
            result = (
                self._coordinator.complete_inventory(proof)
                if type(proof) is InventoryProof
                else self._coordinator.complete_revocation(proof)
            )
            return BrowserBindingHttpProjection(
                status_code=(201 if type(proof) is RevocationProof and result.created else 200),
                payload=result.to_payload(),
            )
        except BrowserBindingProtocolError as error:
            return _binding_error(error)
        except TypeError, ValueError:
            return _binding_error(BrowserBindingProtocolError("invalid_request"))

    def __repr__(self) -> str:
        return "<AppBrowserBindingEndpoint material=redacted>"


def _binding_error(error: BrowserBindingProtocolError) -> BrowserBindingHttpProjection:
    return BrowserBindingHttpProjection(
        status_code=error.status_code,
        payload=error.to_payload(),
    )


class AppShellAuthorityHandoffCommand:
    def __init__(self, *, command: object) -> None:
        self._command = command

    def redeem(self, *, handoff_code: str) -> ShellAuthorityHandoffProjection:
        result = self._command.redeem(handoff_code=handoff_code)
        if not isinstance(result, ShellAuthorityHandoffResult):
            raise TypeError("shell authority handoff command returned an invalid result.")
        return shell_authority_handoff_projection_from_result(result)


class AppWebShellPresenterBootstrapCommand:
    """Redeem only the exact host-owned presenter bootstrap boundary."""

    __slots__ = (
        "_actor_id",
        "_host_generation_id",
        "_registry",
        "_shell_origin",
    )

    def __init__(
        self,
        *,
        registry: InMemoryWebShellPresenterRegistry,
        shell_origin: str,
        actor_id: str,
        host_generation_id: str,
    ) -> None:
        if type(registry) is not InMemoryWebShellPresenterRegistry:
            raise TypeError("Web Shell presenter registry is invalid.")
        self._registry = registry
        self._shell_origin = shell_origin
        self._actor_id = actor_id
        self._host_generation_id = host_generation_id

    def accepts_shell_origin(self, *, shell_origin: str) -> bool:
        return type(shell_origin) is str and shell_origin == self._shell_origin

    def redeem(
        self,
        *,
        authority_scope: str,
        shell_origin: str,
        bootstrap_payload: dict[str, object],
    ) -> WebShellPresenterSessionProjection | None:
        try:
            bootstrap = WebShellPresenterBootstrap.from_payload(bootstrap_payload)
            session = self._registry.redeem(
                bootstrap=bootstrap,
                shell_origin=shell_origin,
                actor_id=self._actor_id,
                authority_scope=authority_scope,
                host_generation_id=self._host_generation_id,
            )
        except WebShellPresenterUnavailableError, WebShellPresenterValidationError:
            return None
        if type(session) is not WebShellPresenterSession:
            raise TypeError("Web Shell presenter session is unavailable.")
        return web_shell_presenter_session_projection_from_result(session)

    def __repr__(self) -> str:
        return "<App Web Shell presenter bootstrap command material=redacted>"


class AppShellSessionReattachmentCommand:
    """Expose only registration and one-use proof rotation to the HTTP surface."""

    __slots__ = ("_registry", "_shell_origin")

    def __init__(
        self,
        *,
        registry: InMemoryShellSessionReattachmentRegistry,
        shell_origin: str,
    ) -> None:
        if type(registry) is not InMemoryShellSessionReattachmentRegistry:
            raise TypeError("Shell reattachment registry is invalid.")
        self._registry = registry
        self._shell_origin = shell_origin

    def accepts_shell_origin(self, *, shell_origin: str) -> bool:
        return type(shell_origin) is str and shell_origin == self._shell_origin

    def register(
        self,
        *,
        authority_scope: str,
        shell_origin: str,
        presenter_session_id: str,
    ) -> ShellSessionReattachmentMaterialProjection | None:
        try:
            material = self._registry.register(
                presenter_session_id=presenter_session_id,
                shell_origin=shell_origin,
                authority_scope=authority_scope,
            )
        except (
            ShellSessionReattachmentUnavailableError,
            ShellSessionReattachmentValidationError,
        ):
            return None
        return shell_session_reattachment_material_projection(material)

    def reattach(
        self,
        *,
        shell_origin: str,
        proof_payload: dict[str, object],
    ) -> ShellSessionReattachmentResultProjection | None:
        try:
            proof = ShellSessionReattachmentProof.from_payload(proof_payload)
            result = self._registry.reattach(proof=proof, shell_origin=shell_origin)
        except (
            ShellSessionReattachmentUnavailableError,
            ShellSessionReattachmentValidationError,
        ):
            return None
        return shell_session_reattachment_result_projection(result)

    def __repr__(self) -> str:
        return "<App trusted Shell reattachment command material=redacted>"


def shell_authority_handoff_projection_from_result(
    result: ShellAuthorityHandoffResult,
) -> ShellAuthorityHandoffProjection:
    return ShellAuthorityHandoffProjection(
        result_state=result.result_state,
        result_reason=result.result_reason,
        authorization_scheme=result.authorization_scheme,
        authority_token=result.authority_token,
    )


def web_shell_presenter_session_projection_from_result(
    result: WebShellPresenterSession,
) -> WebShellPresenterSessionProjection:
    return WebShellPresenterSessionProjection(
        schema_id=result.schema_id,
        schema_version=result.schema_version,
        presenter_session_id=result.presenter_session_id,
        presenter_session_key=result.presenter_session_key,
        shell_origin=result.shell_origin,
        actor_id=result.actor_id,
        authority_scope=result.authority_scope,
        issued_at=result.issued_at,
        expires_at=result.expires_at,
    )


def shell_session_reattachment_material_projection(
    result: ShellSessionReattachmentMaterial,
) -> ShellSessionReattachmentMaterialProjection:
    return ShellSessionReattachmentMaterialProjection(
        schema_id=result.schema_id,
        schema_version=result.schema_version,
        reattachment_id=result.reattachment_id,
        reattachment_key=result.reattachment_key,
        shell_origin=result.shell_origin,
        issued_at=result.issued_at,
        expires_at=result.expires_at,
    )


def shell_session_reattachment_result_projection(
    result: ShellSessionReattachmentResult,
) -> ShellSessionReattachmentResultProjection:
    return ShellSessionReattachmentResultProjection(
        schema_id=result.schema_id,
        schema_version=result.schema_version,
        authorization_scheme=result.authorization_scheme,
        authority_token=result.authority_token,
        presenter_session=web_shell_presenter_session_projection_from_result(
            result.presenter_session
        ),
        reattachment=shell_session_reattachment_material_projection(result.reattachment),
    )
