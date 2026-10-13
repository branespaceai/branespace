"""One durable setup mutation under retained native home exclusion."""

import json

from branespace.bootstrap.storage.credential_claims import BootCredentialOwnershipError
from branespace.bootstrap.storage.credential_intents import publish_setup_custody
from branespace.bootstrap.storage.destination import read_destination
from branespace.bootstrap.storage.files import read_bindings
from branespace.kernel.domain.substrate.secrets import SecretValue
from branespace.kernel.ports.substrate.secrets import (
    SecretBackendPreconditionUnavailable,
    SecretNotFound,
)


class SetupOperationFailure(RuntimeError):
    def __init__(self, code, *, unknown=False):
        super().__init__(code)
        self.code = code
        self.unknown = unknown


class SetupMutation:
    def __init__(self, home, custody, record, *, changed=lambda record: None):
        self.home, self.custody, self.record = home, custody, record
        self._changed = changed

    def save(self, intent):
        after = self.record.replace(intent)
        publish_setup_custody(self.home, custody=self.custody, before=self.record, after=after)
        self.record = after
        self._changed(after)
        return intent

    def append(self, intent):
        after = self.record.append(intent)
        publish_setup_custody(self.home, custody=self.custody, before=self.record, after=after)
        self.record = after
        self._changed(after)

    def require_unadopted(self, intent):
        if intent.state in {"storage_entered", "published"}:
            raise SetupOperationFailure("setup_conflict")
        references = {str(item.claim.secret_ref) for item in intent.credentials}
        for binding in read_bindings(self.home):
            if binding is None:
                continue
            if binding.initialization_id == intent.intent_id:
                raise SetupOperationFailure("setup_conflict")
            if binding.destination_digest is not None:
                target = json.loads(read_destination(self.home, binding.destination_digest))
                if references.intersection(
                    {target.get("runtime_secret_ref"), target.get("operator_secret_ref")}
                ):
                    raise SetupOperationFailure("setup_conflict")

    def write_credentials(self, intent, passwords, vault):
        required = {item.claim.role for item in intent.credentials if item.state == "unentered"}
        if type(passwords) is not dict or set(passwords) != required:
            raise SetupOperationFailure("setup_conflict")
        values = {}
        try:
            for role, value in passwords.items():
                if type(value) is not str or not 0 < len(value.encode("utf-8")) <= 4096:
                    raise ValueError
                values[role] = SecretValue(value)
        except ValueError, UnicodeError:
            values.clear()
            raise SetupOperationFailure("setup_conflict") from None
        try:
            if any(item.state not in {"unentered", "verified"} for item in intent.credentials):
                raise SetupOperationFailure("credential_outcome_unknown", unknown=True)
            for item in intent.credentials:
                if item.state == "verified":
                    continue
                intent = self.save(
                    intent.advance(
                        state="writing", role=item.claim.role, credential_state="write_entered"
                    )
                )
                failure = None
                try:
                    vault.create_owned(item.claim, values.pop(item.claim.role))
                    vault.read_owned(item.claim)
                except BootCredentialOwnershipError:
                    failure = SetupOperationFailure("credential_ownership_conflict")
                except SecretBackendPreconditionUnavailable:
                    failure = SetupOperationFailure("credential_unavailable")
                except Exception:
                    failure = SetupOperationFailure("credential_outcome_unknown", unknown=True)
                if failure is not None:
                    raise failure
                intent = self.save(
                    intent.advance(role=item.claim.role, credential_state="verified")
                )
            if intent.state != "credentials_verified":
                intent = self.save(intent.advance(state="credentials_verified"))
            return intent
        finally:
            values.clear()
            passwords.clear()

    def reconcile_credentials(self, intent, vault):
        for item in intent.credentials:
            if item.state not in {"write_entered", "verified"}:
                continue
            failure = None
            try:
                vault.read_owned(item.claim)
            except BootCredentialOwnershipError:
                failure = SetupOperationFailure("credential_ownership_conflict")
            except SecretNotFound:
                failure = SetupOperationFailure("credential_outcome_unknown", unknown=True)
            except Exception:
                failure = SetupOperationFailure("credential_unavailable")
            if failure is not None:
                raise failure
            if item.state == "write_entered":
                intent = self.save(
                    intent.advance(role=item.claim.role, credential_state="verified")
                )
        if intent.state in {"planned", "writing"} and all(
            item.state == "verified" for item in intent.credentials
        ):
            intent = self.save(intent.advance(state="credentials_verified"))
        return intent

    def cleanup(self, intent, vault):
        self.require_unadopted(intent)
        if intent.state != "abandoned":
            intent = self.save(intent.advance(state="abandoned"))
        # A missing write-entered item remains unresolved. A delete-entered item
        # cannot create a future item: the successful write was already read back.
        for item in intent.credentials:
            if item.state in {"unentered", "deleted"}:
                continue
            try:
                vault.read_owned(item.claim)
            except SecretNotFound:
                if item.state == "delete_entered":
                    intent = self.save(
                        intent.advance(role=item.claim.role, credential_state="deleted")
                    )
                    continue
                raise SetupOperationFailure("credential_outcome_unknown", unknown=True) from None
            except BootCredentialOwnershipError:
                raise SetupOperationFailure("credential_ownership_conflict") from None
            if item.state == "write_entered":
                intent = self.save(
                    intent.advance(role=item.claim.role, credential_state="verified")
                )
            if item.state != "delete_entered":
                intent = self.save(
                    intent.advance(role=item.claim.role, credential_state="delete_entered")
                )
            failure = None
            try:
                vault.delete_owned(item.claim)
            except BootCredentialOwnershipError:
                failure = SetupOperationFailure("credential_ownership_conflict")
            except Exception:
                failure = SetupOperationFailure("credential_outcome_unknown", unknown=True)
            if failure is not None:
                raise failure
            intent = self.save(intent.advance(role=item.claim.role, credential_state="deleted"))
        return intent
