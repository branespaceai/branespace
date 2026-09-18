"""Sealed custody for the fixed client-setup provider. Admission stays with its owner."""

from branespace.app.runtime.oauth_client_setup_http import (
    OAuthClientMetadataTransport,
    OAuthClientRegistrationTransport,
)
from branespace.app.runtime.oauth_discovery_http import OAuthMetadataDiscoveryTransport
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.client_setup import (
    OAuthClientSetupResponse,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    bounded_value,
    value_digest,
)
from branespace.plugin_api.runtime.connection_authorization_v1._private import _PrivateValue
from branespace.plugin_api.runtime.connection_authorization_v1.client_setup import (
    OAuthClientSetupHttpResponse,
    encode_client_registration,
    parse_client_setup_result,
)


class ClientSetupEffect(_PrivateValue):
    def __init__(self, *, request, parameters, resolver, require_current, mark_dispatch):
        self.request, self._parameters = request, bounded_value(parameters)
        self._current, self._mark = require_current, mark_dispatch
        self._attempted = self._dispatched = self._observed = self._accepted = False
        self._result = self._commitment = None
        self._open = True
        kind = (
            OAuthClientRegistrationTransport
            if parameters["role"] == "registration"
            else OAuthClientMetadataTransport
        )
        if parameters["role"] in ("protected_resource", "authorization_server"):
            self._transport = OAuthMetadataDiscoveryTransport(
                request=request,
                metadata_role=parameters["role"],
                identifier=parameters["endpoint"]
                if parameters["role"] == "protected_resource"
                else parameters["metadata"].get(
                    "selected_issuer", parameters["metadata"]["authorization_servers"][0]
                ),
                endpoint=parameters["endpoint"],
                resolver=resolver,
                require_authorized_dispatch=self._require_dispatch,
            )
        else:
            self._transport = kind(
                request=request,
                source_uri=parameters["source_uri"],
                resolver=resolver,
                require_authorized_dispatch=self._require_dispatch,
            )

    def require_operation(self, request):
        if not self._open or request != self.request:
            raise ValueError("client_setup_effect_unavailable")
        self._current()

    @property
    def parameters(self):
        self.require_operation(self.request)
        return self._parameters

    def _require_dispatch(self, request, uri):
        self.require_operation(request)
        if not self._dispatched or (
            self.parameters["role"] in ("registration", "client_metadata")
            and uri != self.parameters["source_uri"]
        ):
            raise ValueError("client_setup_effect_unavailable")

    def exchange(self, request, body):
        self.require_operation(request)
        expected = (
            encode_client_registration(
                self.parameters["callback_uri"],
                self.parameters["metadata"]["scopes"],
                self.parameters["metadata"].get("supports_refresh", True),
            )
            if self.parameters["role"] == "registration"
            else None
        )
        if self._attempted or body != expected:
            raise ValueError("client_setup_effect_unavailable")
        self._attempted = True
        self._mark()
        self._dispatched = True
        response = (
            self._transport.post_once(body) if expected is not None else self._transport.get_once()
        )
        status, received = response[:2]
        discovery = response[2] if len(response) == 3 else None
        self.require_operation(request)
        self._result = parse_client_setup_result(
            **self.parameters, status=status, body=received, discovery=discovery
        )
        self._observed = True
        return OAuthClientSetupHttpResponse(
            request, status=status, body=received, discovery=discovery
        )

    def accept(self, request, result):
        self.require_operation(request)
        if self._accepted or not self._observed or result != self._result:
            raise ValueError("client_setup_result_mismatch")
        self._accepted = True
        self._commitment = value_digest(
            "connection.authorization.oauth.client_setup.result.v1",
            {
                "request_digest": request.digest,
                "public_result": result,
            },
        )
        return self._commitment

    def finish(self, response):
        self.require_operation(self.request)
        value = OAuthClientSetupResponse(response).payload
        if (
            not self._accepted
            or value["operation_id"] != self.request.payload["operation_id"]
            or value["outcome"] != "succeeded"
            or value["private_result_commitment_digest"] != self._commitment
        ):
            raise ValueError("client_setup_result_mismatch")
        return self._result

    def close(self):
        self._open = False
        self._result = self._commitment = None
