"""Protocol identity for canonical external-credential custody intentions."""

from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    value_digest,
)

CUSTODY_SCHEMA_ID = "connection.authorization.oauth.custody.v1"


def custody_intent_digest(record, successor):
    return value_digest(CUSTODY_SCHEMA_ID, {"reservation": record, "successor": successor})
