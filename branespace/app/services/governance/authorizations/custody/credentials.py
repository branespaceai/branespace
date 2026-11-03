"""Complete immutable OS-vault credential bundles; material never becomes event evidence."""

import hmac
import json
import secrets

from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.credentials import (
    OAuthCredentialBundleMetadata,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    parse_protocol_json,
    record,
    value_digest,
)
from branespace.plugin_api.runtime.connection_authorization_v1 import _PrivateValue
from branespace.plugin_api.runtime.connection_authorization_v1.token import parse_token_response


class OAuthCredentialCustodyUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("oauth_credential_custody_unavailable")


class OAuthCredentialSecrets(_PrivateValue):
    __slots__ = ("metadata", "_observation")

    def __init__(self, *, metadata, observation):
        if type(metadata) is not OAuthCredentialBundleMetadata:
            raise OAuthCredentialCustodyUnavailable
        self.metadata, self._observation = metadata, None
        try:
            v = record(
                observation,
                {
                    "response_kind",
                    "access_token",
                    "refresh_token",
                    "token_type",
                    "scopes",
                    "expires_in",
                },
            )
            m = metadata.payload
            wire = {
                "access_token": v["access_token"],
                "token_type": v["token_type"],
                "expires_in": v["expires_in"],
                "scope": " ".join(v["scopes"]),
            }
            if v["refresh_token"] is not None:
                wire["refresh_token"] = v["refresh_token"]
            checked = parse_token_response(
                status=200, body=json.dumps(wire).encode(), requested_scopes=m["granted_scopes"]
            )
            if (
                checked != observation
                or list(v["scopes"]) != list(m["granted_scopes"])
                or (v["refresh_token"] is not None) != m["refresh_available"]
                or m["expires_at_epoch_ms"] != m["issued_at_epoch_ms"] + v["expires_in"] * 1000
            ):
                raise OAuthCredentialCustodyUnavailable
            self._observation = checked
        except Exception:
            raise OAuthCredentialCustodyUnavailable from None

    def encode(self):
        if self._observation is None:
            raise OAuthCredentialCustodyUnavailable
        return SecretValue(
            json.dumps(
                {
                    "schema_version": 1,
                    "candidate_metadata": to_json_compatible(self.metadata.payload),
                    "candidate_metadata_digest": self.metadata.digest,
                    "observation": to_json_compatible(self._observation),
                },
                sort_keys=True,
                separators=(",", ":"),
            )
        )

    @classmethod
    def decode(cls, secret, metadata):
        try:
            v = record(
                parse_protocol_json(secret.reveal().encode(), maximum_bytes=65536),
                {
                    "schema_version",
                    "candidate_metadata",
                    "candidate_metadata_digest",
                    "observation",
                },
            )
            if (
                type(v["schema_version"]) is not int
                or v["schema_version"] != 1
                or v["candidate_metadata"] != metadata.payload
                or v["candidate_metadata_digest"] != metadata.digest
            ):
                raise OAuthCredentialCustodyUnavailable
            return cls(metadata=metadata, observation=v["observation"])
        except Exception:
            raise OAuthCredentialCustodyUnavailable from None

    def take_access_token(self):
        if self._observation is None:
            raise OAuthCredentialCustodyUnavailable
        result = SecretValue(self._observation["access_token"])
        self.close()
        return result

    def take_refresh_token(self):
        if self._observation is None or self._observation["refresh_token"] is None:
            raise OAuthCredentialCustodyUnavailable
        result = SecretValue(self._observation["refresh_token"])
        self.close()
        return result

    def close(self):
        self._observation = None


class OAuthCredentialVault(_PrivateValue):
    __slots__ = ("_vault",)

    def __init__(self, vault=None):
        self._vault = default_secret_vault_registry() if vault is None else vault

    @staticmethod
    def _reference(connection_id, metadata):
        v = metadata.payload
        return SecretRef(
            "os",
            f"_oauth.{connection_id}.{v['authorization_id']}.{v['generation']}.credential.{v['bundle_revision']}",
        )

    def write_candidate(self, *, connection_id, material, require_current):
        try:
            if type(material) is not OAuthCredentialSecrets:
                raise OAuthCredentialCustodyUnavailable
            require_current()
            ref = self._reference(connection_id, material.metadata)
            if self._vault.has_secret(ref):
                raise OAuthCredentialCustodyUnavailable
            value = material.encode()
            require_current()
            self._vault.store_secret(ref, value)
            observed = self._vault.read_secret(ref)
            if not hmac.compare_digest(value.reveal().encode(), observed.reveal().encode()):
                raise OAuthCredentialCustodyUnavailable
            require_current()
            return value_digest(
                "connection.authorization.oauth.vault_observation.v1",
                {
                    "candidate_metadata_digest": material.metadata.digest,
                    "observed_status": "written",
                    "nonce": secrets.token_hex(32),
                },
            )
        except Exception:
            raise OAuthCredentialCustodyUnavailable from None

    def read_candidate(self, *, connection_id, metadata, require_current, require_before_read=None):
        try:
            (require_current if require_before_read is None else require_before_read)()
            result = OAuthCredentialSecrets.decode(
                self._vault.read_secret(self._reference(connection_id, metadata)), metadata
            )
            require_current()
            return result
        except Exception:
            raise OAuthCredentialCustodyUnavailable from None

    def prove_absence(self, *, connection_id, record, require_current):
        try:
            require_current()
            ref = SecretRef(
                "os",
                f"_oauth.{connection_id}.{record['authorization_id']}."
                f"{record['generation']}.credential.{record['bundle_revision']}",
            )
            if self._vault.has_secret(ref):
                raise OAuthCredentialCustodyUnavailable
            require_current()
            return value_digest(
                "connection.authorization.oauth.vault_absence.v1",
                {
                    "coordinate": {
                        k: record[k] for k in ("authorization_id", "generation", "bundle_revision")
                    },
                    "nonce": secrets.token_hex(32),
                },
            )
        except Exception:
            raise OAuthCredentialCustodyUnavailable from None

    def delete_inventory_coordinate(self, *, connection_id, record, require_current):
        """Delete only an inventoried coordinate, then independently prove local absence."""
        try:
            if record["bundle_kind"] not in ("pending", "credential"):
                raise OAuthCredentialCustodyUnavailable
            require_current()
            ref = SecretRef(
                "os",
                f"_oauth.{connection_id}.{record['authorization_id']}."
                f"{record['generation']}.{record['bundle_kind']}.{record['bundle_revision']}",
            )
            if self._vault.has_secret(ref):
                require_current()
                self._vault.delete_secret(ref)
            require_current()
            if self._vault.has_secret(ref):
                raise OAuthCredentialCustodyUnavailable
            require_current()
            return value_digest(
                "connection.authorization.oauth.vault_deletion.v1",
                {
                    "reservation": record,
                    "observed_status": "absent",
                    "nonce": secrets.token_hex(32),
                },
            )
        except Exception:
            raise OAuthCredentialCustodyUnavailable from None
