"""Retain entered native setup work independently of a browser request lifetime."""

import copy
import threading
from pathlib import Path
from uuid import UUID

from branespace.bootstrap.adapters.secrets.boot_credentials import default_boot_credential_vault
from branespace.bootstrap.home.paths import ensure_home
from branespace.bootstrap.storage.credential_intents import read_setup_custody
from branespace.bootstrap.storage.credential_resolver import BootCredentialResolver
from branespace.bootstrap.storage.files import read_bindings
from branespace.bootstrap.storage.runtime import (
    personal_storage_maintenance,
    personal_storage_runtime,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.infrastructure.core_storage import StorageSetupProbeFailure

from .connection_test import ConnectionTestCredentials
from .credentials import SetupMutation, SetupOperationFailure
from .profiles import binding_profile, binding_view, intent_view, setup_catalog, setup_profile


def _probe_failure_code(failure):
    code = getattr(failure, "code", None) if type(failure) is StorageSetupProbeFailure else None
    return (
        code
        if type(code) is str and code in StorageSetupProbeFailure.CODES
        else "target_unavailable"
    )


class StorageSetupOwner:
    def __init__(self, home: Path, *, generation_id: str, owned_vault=None, fallback_vault=None):
        if str(UUID(generation_id)) != generation_id:
            raise ValueError("Setup generation is invalid.")
        self.home = ensure_home(home)
        self.generation_id = generation_id
        self._owned = owned_vault
        self._fallback = fallback_vault
        self._lock = threading.RLock()
        self._thread = None
        self._closed = False
        self._continue_target = None
        self._operation = {"state": "idle", "error_code": None}
        self._state = "recovery_required"
        self._record = None
        self._recovery = None

    def _owned_vault(self):
        if self._owned is None:
            self._owned = default_boot_credential_vault()
        return self._owned

    def _vault(self, preparing=None):
        return BootCredentialResolver(
            self.home,
            self._fallback,
            owned=self._owned,
            preparing_intent_id=preparing,
        )

    def _catalog(self):
        return setup_catalog(self.home)

    def _snapshot(self):
        active = None if self._record is None else self._record.active
        return {
            "schema": "branespace.storage_setup.snapshot.v1",
            "generation_id": self.generation_id,
            "state": self._state,
            "profiles": self._catalog(),
            "intent": None if active is None else intent_view(self.home, active),
            "retained_intents": []
            if self._record is None
            else [
                intent_view(self.home, item)
                for item in self._record.intents
                if item.state == "abandoned"
            ],
            "recovery": copy.copy(self._recovery),
            "operation": copy.deepcopy(self._operation),
        }

    def _changed(self, record):
        with self._lock:
            self._record = record
            self._state = "setup"

    def _refresh(self):
        record = read_setup_custody(self.home)
        staged, current = read_bindings(self.home)
        recovery = None
        state = "setup" if record.active is not None else "blank"
        if current is not None:
            recovery = {
                **binding_view(self.home, current),
                "binding_digest": current.admitted_revision.binding_digest,
            }
            with self._lock:
                self._recovery = recovery
                self._record = record
            profile = binding_profile(self.home, current)
            with profile.select(self.home, self._vault()):
                pass
            if record.active is not None and record.active.binding != current.initial_binding:
                raise SetupOperationFailure("setup_recovery_required")
            state = (
                "personal_ready" if profile.id == "personal-core.v1" else "managed_storage_ready"
            )
        elif staged is not None:
            if record.active is None or record.active.binding != staged:
                state = "recovery_required"
        elif any((self.home / "data").iterdir()):
            state = "recovery_required"
        with self._lock:
            self._record, self._recovery, self._state = record, recovery, state

    def inspect(self):
        with self._lock:
            if self._operation["state"] == "running":
                return self._snapshot()
            try:
                with personal_storage_runtime(self.home):
                    self._refresh()
            except Exception:
                self._state = "recovery_required"
            return self._snapshot()

    def dispatch(self, operation: str, payload: dict):
        with self._lock:
            if self._closed or self._operation["state"] == "running":
                self._clear_payload(payload)
                result = self._snapshot()
                if not self._closed:
                    return result
                result["operation"] = {"state": "unavailable", "error_code": "setup_conflict"}
                return result
            if operation not in {
                "prepare",
                "create",
                "reconcile",
                "cleanup",
                "abandon",
                "maintain",
                "test-connection",
            }:
                self._clear_payload(payload)
                result = self._snapshot()
                result["operation"] = {"state": "unavailable", "error_code": "setup_conflict"}
                return result
            test_metadata = {}
            if operation == "test-connection":
                try:
                    test_id = payload["test_id"]
                    if type(test_id) is not str or str(UUID(test_id)) != test_id:
                        raise ValueError
                except KeyError, TypeError, ValueError:
                    self._clear_payload(payload)
                    result = self._snapshot()
                    result["operation"] = {"state": "unavailable", "error_code": "setup_conflict"}
                    return result
                test_metadata = {"connection_test_id": test_id}
            self._operation = {"state": "running", "error_code": None, **test_metadata}
            self._thread = threading.Thread(
                target=self._run,
                args=(operation, payload),
                name="branespace-storage-setup",
                daemon=False,
            )
            try:
                self._thread.start()
            except RuntimeError:
                if self._thread.ident is None:
                    self._clear_payload(payload)
                    self._thread = None
                    self._operation = {
                        "state": "unavailable",
                        "error_code": "setup_busy",
                        **test_metadata,
                    }
            return self._snapshot()

    def _run(self, operation, payload):
        test_metadata = (
            {"connection_test_id": payload["test_id"]} if operation == "test-connection" else {}
        )
        outcome = {"state": "completed", "error_code": None}
        try:
            with personal_storage_maintenance(self.home) as custody:
                mutation = SetupMutation(
                    self.home,
                    custody,
                    read_setup_custody(self.home),
                    changed=self._changed,
                )
                native_index = self._perform(operation, payload, mutation)
                self._refresh()
            # A read observation is released only after all setup custody exits.
            if native_index is not None:
                outcome["native_index"] = native_index.to_payload()
        except SetupOperationFailure as failure:
            outcome = {
                "state": "outcome_unknown" if failure.unknown else "unavailable",
                "error_code": failure.code,
            }
        except Exception:
            outcome = {"state": "unavailable", "error_code": "setup_recovery_required"}
        finally:
            # No exception details or raw input survive as operation evidence.
            self._clear_payload(payload)
            with self._lock:
                self._operation = {**outcome, **test_metadata}

    @staticmethod
    def _clear_payload(payload):
        if type(payload) is dict:
            passwords = payload.pop("passwords", None)
            if type(passwords) is dict:
                passwords.clear()
            payload.clear()

    def _target(self, payload, record):
        try:
            intent = record.find(payload["intent_id"])
            if (
                type(payload["expected_revision"]) is not int
                or intent.revision != payload["expected_revision"]
            ):
                raise ValueError
            return intent
        except KeyError, TypeError, ValueError, CoreStorageUnavailable:
            raise SetupOperationFailure("setup_conflict") from None

    def _probe(self, profile, intent, *, payload=None):
        credentials = None
        try:
            if payload is not None:
                credentials = ConnectionTestCredentials(self.home, intent, payload["passwords"])
            return profile.probe(intent, credentials or self._vault(intent.intent_id))
        except StorageSetupProbeFailure as failure:
            raise SetupOperationFailure(_probe_failure_code(failure)) from None
        except Exception:
            raise SetupOperationFailure("target_unavailable") from None
        finally:
            if credentials is not None:
                credentials.clear()

    def _perform(self, operation, payload, mutation):
        if operation in {"prepare", "test-connection"}:
            testing = operation == "test-connection"
            expected = {"profile", "provider_id", "artifact_digest", "destination"}
            if testing:
                expected |= {"test_id", "passwords"}
            if set(payload) != expected or (testing and payload["destination"] is None):
                raise SetupOperationFailure("setup_conflict")
            if (payload["profile"], payload["provider_id"], payload["artifact_digest"]) not in {
                (item["id"], item["provider_id"], item["artifact_digest"])
                for item in self._catalog()
                if item["available"]
            }:
                raise SetupOperationFailure("target_unavailable")
            if any(read_bindings(self.home)) or any((self.home / "data").iterdir()):
                raise SetupOperationFailure("setup_recovery_required")
            if mutation.record.active is not None:
                raise SetupOperationFailure("setup_conflict")
            profile = setup_profile(self.home, payload["profile"], payload["provider_id"])
            if testing:
                # The transient intent is never appended, adopted or published.
                try:
                    intent = profile.prepare(payload["destination"])
                except Exception:
                    raise SetupOperationFailure("target_unavailable") from None
                return self._probe(profile, intent, payload=payload)
            intent = profile.prepare(payload["destination"])
            try:
                mutation.append(intent)
            except CoreStorageUnavailable:
                raise SetupOperationFailure("setup_capacity") from None
            return
        if operation == "maintain":
            _, current = read_bindings(self.home)
            if (
                set(payload) != {"expected_binding_digest"}
                or current is None
                or (current.admitted_revision.binding_digest != payload["expected_binding_digest"])
            ):
                raise SetupOperationFailure("setup_conflict")
            try:
                binding_profile(self.home, current).maintain(
                    self.home, mutation.custody, self._vault()
                )
            except Exception:
                raise SetupOperationFailure("storage_outcome_unknown", unknown=True) from None
            return
        expected = {"intent_id", "expected_revision"} | (
            {"passwords"} if operation == "create" else set()
        )
        if set(payload) != expected:
            raise SetupOperationFailure("setup_conflict")
        intent = self._target(payload, mutation.record)
        if operation == "abandon":
            mutation.require_unadopted(intent)
            if intent.state != "abandoned":
                mutation.save(intent.advance(state="abandoned"))
            return
        if operation == "cleanup":
            mutation.require_unadopted(intent)
            needs_vault = any(
                item.state not in {"unentered", "deleted"} for item in intent.credentials
            )
            mutation.cleanup(intent, self._owned_vault() if needs_vault else None)
            return
        if intent.state == "abandoned":
            raise SetupOperationFailure("setup_conflict")
        profile = binding_profile(self.home, intent.binding)
        native_index = None
        if operation == "reconcile":
            if intent.state in {"planned", "writing", "credentials_verified"}:
                mutation.reconcile_credentials(
                    intent, self._owned_vault() if intent.credentials else None
                )
                return
            if intent.state == "published":
                with profile.select(self.home, self._vault()):
                    pass
                return
        elif intent.state in {"storage_entered", "published"}:
            raise SetupOperationFailure("setup_conflict")
        else:
            # Preflight before writing fresh credentials. A partially written
            # attempt must resolve the existing claims under normal vault custody.
            if intent.credentials and all(item.state == "unentered" for item in intent.credentials):
                self._probe(profile, intent, payload=payload)
            intent = mutation.write_credentials(
                intent,
                payload["passwords"],
                self._owned_vault() if intent.credentials else None,
            )
            # Probe the exact owned credentials, even when the transient check passed.
            native_index = self._probe(profile, intent)
            intent = mutation.save(intent.advance(state="storage_entered"))
        try:
            with profile.initialize(self.home, mutation.custody, intent, self._vault()):
                pass
            mutation.save(intent.advance(state="published"))
        except Exception:
            raise SetupOperationFailure("storage_outcome_unknown", unknown=True) from None
        return native_index

    def request_continue(self, payload):
        with self._lock:
            if self._continue_target is not None:
                if payload == self._continue_target:
                    return self._continue_response()
                raise SetupOperationFailure("setup_conflict")
            if self._closed or self._operation["state"] == "running":
                raise SetupOperationFailure("setup_busy")
            with personal_storage_runtime(self.home):
                self._refresh()
                if self._state != "personal_ready":
                    raise SetupOperationFailure("setup_conflict")
                if set(payload) == {"intent_id", "expected_revision"}:
                    if self._target(payload, self._record).state != "published":
                        raise SetupOperationFailure("setup_conflict")
                elif set(payload) == {"expected_binding_digest"}:
                    if self._recovery["binding_digest"] != payload["expected_binding_digest"]:
                        raise SetupOperationFailure("setup_conflict")
                else:
                    raise SetupOperationFailure("setup_conflict")
                self._closed = True
                self._continue_target = copy.copy(payload)
            return self._continue_response()

    def _continue_response(self):
        return {
            "schema": "branespace.storage_setup.continue.v1",
            "generation_id": self.generation_id,
            "state": "personal_handoff_requested",
        }

    def close(self):
        with self._lock:
            self._closed = True
            self._continue_target = None
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join()
