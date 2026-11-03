"""Read the exact confidential-client reference between fresh refresh checks."""

from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.kernel.domain.substrate.secrets import SecretRef


def read_refresh_client_secret(*, registration, require_current):
    requirement = registration.payload["client_secret_requirement"]
    if requirement is None:
        return None

    def reference():
        # The coordinator checks the current source, connection revision/digest,
        # registration, selection, activated declaration, recipient and grant.
        # The prepared registration already admits this one named requirement;
        # any change to its declaration or connection invalidates that check.
        inputs = require_current()
        if inputs.registration != registration:
            raise RuntimeError("oauth_refresh_client_registration_changed")
        return SecretRef.parse(inputs.connection.secret_refs[requirement])

    ref = reference()
    # The snapshot is closed before vault I/O. No writer or permission result
    # spans it, and changed parents prevent release of the retrieved value.
    value = default_secret_vault_registry().read_secret(ref)
    if reference() != ref:
        raise RuntimeError("oauth_refresh_client_reference_changed")
    return value.reveal()
