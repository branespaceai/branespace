from __future__ import annotations

import unittest

from pydantic import ValidationError

from branespace.surfaces.http.features.governance.secrets.schemas import (
    ConnectionOnboardRequest,
    DefaultConnectionCredentialConfigureRequest,
    SecretDeleteRequest,
    SecretStoreRequest,
    SecretUpdateRequest,
)
from tests.support.connections.fixtures import (
    OPENAI_CONNECTION_TYPE_ID,
)


class HttpSecretContractSchemaTests(unittest.TestCase):
    def test_secret_store_request_schema_allows_only_secret_value_field(self) -> None:
        accepted = SecretStoreRequest(
            secret_ref="os:openai.personal",
            secret_value="raw-secret-sentinel",
        )
        accepted_update = SecretUpdateRequest(
            secret_ref="os:openai.personal",
            secret_value="raw-secret-sentinel",
        )
        accepted_delete = SecretDeleteRequest(secret_ref="os:openai.personal")
        accepted_onboard = ConnectionOnboardRequest(
            connection_type_id=OPENAI_CONNECTION_TYPE_ID,
            display_name="OpenAI",
            settings={},
            secret_values={"api_key": "raw-secret-sentinel"},
            explicit_secret_refs={},
        )
        accepted_default_credential = DefaultConnectionCredentialConfigureRequest(
            connection_type_id=OPENAI_CONNECTION_TYPE_ID,
            requirement_name="api_key",
            secret_value="raw-secret-sentinel",
        )

        self.assertEqual(accepted.secret_value, "raw-secret-sentinel")
        self.assertEqual(accepted_update.secret_ref, "os:openai.personal")
        self.assertEqual(accepted_delete.secret_ref, "os:openai.personal")
        self.assertFalse(accepted_onboard.set_default)
        self.assertEqual(accepted_default_credential.requirement_name, "api_key")
        with self.assertRaises(ValidationError):
            SecretStoreRequest(
                secret_ref="os:openai.personal",
                secret_value="raw-secret-sentinel",
                secret_values={"api_key": "raw-secret-sentinel"},
            )
        with self.assertRaises(ValidationError):
            DefaultConnectionCredentialConfigureRequest(
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                requirement_name="api_key",
                secret_value="raw-secret-sentinel",
                secret_ref="os:must-not-be-accepted",
            )


if __name__ == "__main__":
    unittest.main()
