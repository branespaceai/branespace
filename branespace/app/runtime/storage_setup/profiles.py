"""Compose exact admitted providers into the native storage setup workflow."""

import hashlib
import importlib.util
import json
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.storage.packages import admitted_package_manifest
from branespace.app.runtime.storage.providers import StorageProviderEligibility
from branespace.app.runtime.storage.selection import (
    BUNDLED_MYSQL_PROVIDER,
    BUNDLED_ORACLE_PROVIDER,
    BUNDLED_POSTGRESQL_PROVIDER,
    BUNDLED_SQLITE_PROVIDER,
    BUNDLED_SQLSERVER_PROVIDER,
    FULL_CORE_PROFILE,
    MANAGED_MODEL_PROFILE,
    _selected_provider,
    admitted_provider,
    initialize_selected_core_under_maintenance,
    owned_storage_services,
    select_core_storage,
)
from branespace.bootstrap.storage.binding import CoreStorageBinding
from branespace.bootstrap.storage.credential_claims import BootCredentialClaim, reference_for
from branespace.bootstrap.storage.credential_intents import CoreSetupIntent, CredentialCustody
from branespace.bootstrap.storage.packages import list_package_pins, read_package_pin
from branespace.data_layer.postgresql.runtime.setup import SETUP_FIELDS, setup_fields
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.plugin_api.infrastructure.core_storage_v1 import StorageSetupNativeIndexFact
from branespace.plugin_api.infrastructure.setup_fields_v1 import StorageSetupField


def _prepare(profile, destination):
    if profile.fields is None:
        raise CoreStorageUnavailable("This provider does not declare native setup inputs.")
    if profile.provider.destination_kind == "local-path":
        if destination is not None:
            raise CoreStorageUnavailable("Local storage does not accept destination coordinates.")
    else:
        if type(destination) is not dict or set(destination) != {
            item.key for item in profile.fields
        }:
            raise CoreStorageUnavailable("Storage setup destination is invalid.")
        for field in profile.fields:
            if field.when and destination.get(field.when[0]) != field.when[1]:
                if (
                    type(destination[field.key]) is not type(field.default)
                    or destination[field.key] != field.default
                ):
                    raise CoreStorageUnavailable("Inactive storage setup input must be empty.")
            else:
                field.require_value(destination[field.key])
    intent_id = str(uuid4())
    custody_ids = (
        {} if destination is None else {role: str(uuid4()) for role in ("runtime", "operator")}
    )
    refs = {role: reference_for(intent_id, key, role) for role, key in custody_ids.items()}
    target = (
        None
        if destination is None
        else profile.encode_destination(
            {**destination, **{role + "_secret_ref": str(ref) for role, ref in refs.items()}}
        )
    )
    provider = profile.provider
    binding = CoreStorageBinding(
        provider_id=provider.provider_id,
        profile=provider.profile,
        contract_id=provider.contract_id,
        artifact_digest=provider.artifact_digest,
        initial_artifact_digest=provider.artifact_digest,
        destination=provider.destination,
        destination_digest=None if target is None else hashlib.sha256(target).hexdigest(),
        store_id=str(uuid4()),
        history_id=str(uuid4()),
        initialization_id=intent_id,
    )
    intent = CoreSetupIntent(
        binding,
        target,
        tuple(
            CredentialCustody(
                BootCredentialClaim(
                    intent_id, custody_ids[role], role, binding.identity.bootstrap_digest, ref
                )
            )
            for role, ref in refs.items()
        ),
    )
    profile.validate(intent)
    return intent


@dataclass(frozen=True)
class PersonalSetupProfile:
    home: Path
    provider: StorageProviderEligibility
    label: str
    fields: tuple[StorageSetupField, ...] | None

    @property
    def id(self):
        return self.provider.profile

    @property
    def engine(self):
        return self.provider.engine

    def prepare(self, destination):
        return _prepare(self, destination)

    def encode_destination(self, coordinates):
        return (
            json.dumps(coordinates, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
        ).encode()

    def _services(self, intent, vault=None):
        return _selected_provider(intent.binding, self.home).compose(
            self.home, intent.binding, vault, destination_bytes=intent.destination
        )

    def validate(self, intent):
        with owned_storage_services(self._services(intent)):
            pass

    def probe(self, intent, vault):
        with owned_storage_services(self._services(intent, vault)) as services:
            result = services.probe_initialization()
            if result is not None:
                if type(result) is not StorageSetupNativeIndexFact:
                    raise CoreStorageUnavailable("Storage setup native-index fact is invalid.")
                result.__post_init__()
        return result

    def initialize(self, home, custody, intent, vault):
        initialize_selected_core_under_maintenance(
            home,
            custody=custody,
            expected_binding=intent.binding,
            destination=intent.destination,
            vault=vault,
        )
        return self.select(home, vault)

    def select(self, home, vault):
        return select_core_storage(home, vault=vault)

    def maintain(self, home, custody, vault):
        from branespace.app.runtime.storage.maintenance import (
            maintain_selected_core_under_maintenance,
        )

        return maintain_selected_core_under_maintenance(home, custody=custody, vault=vault)

    def description(self):
        return {
            "id": self.id,
            "provider_id": self.provider.provider_id,
            "artifact_digest": self.provider.artifact_digest,
            "label": self.label,
            "engine": self.engine,
            "destination_kind": self.provider.destination_kind,
            "fields": [] if self.fields is None else [field.to_payload() for field in self.fields],
            "available": self.fields is not None,
            "unavailable_reason": None,
            "is_default": self.id == FULL_CORE_PROFILE
            and self.provider.provider_id == BUNDLED_SQLITE_PROVIDER,
        }


class ManagedSetupProfile(PersonalSetupProfile):
    """The managed profile retains its distinct service and maintenance composition."""

    def _services(self, intent, vault=None):
        from branespace.app.runtime.storage.managed import compose_managed_setup

        return compose_managed_setup(self.home, intent.binding, intent.destination, vault)

    def initialize(self, home, custody, intent, vault):
        from branespace.app.runtime.storage.managed import initialize_managed_core_under_maintenance

        return initialize_managed_core_under_maintenance(
            home,
            custody=custody,
            expected_binding=intent.binding,
            vault=vault,
            destination=intent.destination,
            provider_id=intent.binding.provider_id,
        )

    def select(self, home, vault):
        from branespace.app.runtime.storage.managed import select_managed_core_storage

        return select_managed_core_storage(home, vault=vault)

    def maintain(self, home, custody, vault):
        from branespace.app.runtime.storage.managed_maintenance import (
            maintain_managed_core_under_maintenance,
        )

        with maintain_managed_core_under_maintenance(home, custody=custody, vault=vault):
            pass


def setup_profile(home, profile_id, provider_id):
    if profile_id not in (FULL_CORE_PROFILE, MANAGED_MODEL_PROFILE):
        raise CoreStorageUnavailable("Requested setup profile is not admitted.")
    if provider_id == BUNDLED_SQLITE_PROVIDER:
        if profile_id != FULL_CORE_PROFILE:
            raise CoreStorageUnavailable("Bundled SQLite does not provide this managed profile.")
        # Match the selected binding's cache key. Admission reads the entire Core package.
        return PersonalSetupProfile(
            home, admitted_provider(engine="sqlite"), "Personal Core · local SQLite", ()
        )
    if provider_id == BUNDLED_POSTGRESQL_PROVIDER:
        if profile_id == MANAGED_MODEL_PROFILE:
            return ManagedSetupProfile(
                home,
                admitted_provider(profile_id),
                "Managed model service · PostgreSQL",
                SETUP_FIELDS,
            )
        return PersonalSetupProfile(
            home,
            admitted_provider(engine="postgresql"),
            "Personal Core · PostgreSQL",
            setup_fields(personal=True),
        )
    if provider_id == BUNDLED_ORACLE_PROVIDER:
        from branespace.data_layer.oracle.database.destination import setup_fields as oracle_fields

        profile_type = (
            ManagedSetupProfile if profile_id == MANAGED_MODEL_PROFILE else PersonalSetupProfile
        )
        label = (
            "Managed model service · Oracle"
            if profile_id == MANAGED_MODEL_PROFILE
            else "Personal Core · Oracle"
        )
        return profile_type(
            home,
            admitted_provider(profile_id, engine="oracle"),
            label,
            oracle_fields(personal=profile_id == FULL_CORE_PROFILE),
        )
    if provider_id in (BUNDLED_MYSQL_PROVIDER, BUNDLED_SQLSERVER_PROVIDER):
        if provider_id == BUNDLED_MYSQL_PROVIDER:
            from branespace.data_layer.mysql.database.destination import setup_fields as fields

            engine, name = "mysql", "MySQL"
        else:
            from branespace.data_layer.sqlserver.database.destination import setup_fields as fields

            engine, name = "sqlserver", "SQL Server"
        managed = profile_id == MANAGED_MODEL_PROFILE
        profile_type = ManagedSetupProfile if managed else PersonalSetupProfile
        label = ("Managed model service" if managed else "Personal Core") + " · " + name
        return profile_type(
            home, admitted_provider(profile_id, engine=engine), label, fields(personal=not managed)
        )
    manifest = admitted_package_manifest(home, provider_id)
    pin = read_package_pin(home, provider_id)
    if manifest.profile != profile_id:
        raise CoreStorageUnavailable("Requested profile differs from the admitted package.")
    profile_type = (
        ManagedSetupProfile if profile_id == MANAGED_MODEL_PROFILE else PersonalSetupProfile
    )
    return profile_type(
        home,
        manifest.descriptor(pin.artifact_digest),
        manifest.setup_label or provider_id,
        manifest.setup_fields,
    )


def setup_catalog(home):
    choices = [setup_profile(home, FULL_CORE_PROFILE, BUNDLED_SQLITE_PROVIDER).description()]
    if importlib.util.find_spec("psycopg") is not None:
        for profile_id in (FULL_CORE_PROFILE, MANAGED_MODEL_PROFILE):
            choices.append(
                setup_profile(home, profile_id, BUNDLED_POSTGRESQL_PROVIDER).description()
            )
    if importlib.util.find_spec("oracledb") is not None:
        for profile_id in (FULL_CORE_PROFILE, MANAGED_MODEL_PROFILE):
            choices.append(setup_profile(home, profile_id, BUNDLED_ORACLE_PROVIDER).description())
    if importlib.util.find_spec("pymysql") is not None:
        for profile_id in (FULL_CORE_PROFILE, MANAGED_MODEL_PROFILE):
            choices.append(setup_profile(home, profile_id, BUNDLED_MYSQL_PROVIDER).description())
    sqlserver_reason = _sqlserver_unavailable_reason()
    for profile_id in (FULL_CORE_PROFILE, MANAGED_MODEL_PROFILE):
        description = setup_profile(home, profile_id, BUNDLED_SQLSERVER_PROVIDER).description()
        description["available"] = sqlserver_reason is None
        description["unavailable_reason"] = sqlserver_reason
        choices.append(description)
    for pin in list_package_pins(home):
        try:
            description = setup_profile(home, pin.profile, pin.provider_id).description()
        except CoreStorageUnavailable:
            description = {
                "id": pin.profile,
                "provider_id": pin.provider_id,
                "artifact_digest": pin.artifact_digest,
                "engine": pin.engine,
                "destination_kind": pin.destination_kind,
                "label": pin.provider_id,
                "fields": [],
                "available": False,
                "unavailable_reason": None,
                "is_default": False,
            }
        choices.append(description)
    return choices


def _sqlserver_unavailable_reason():
    if importlib.util.find_spec("pyodbc") is None:
        return "Requires the SQL Server Python driver (pyodbc) on the computer running Core."
    try:
        from branespace.data_layer.sqlserver.database.connection import native_driver_available

        if native_driver_available():
            return None
    except ImportError, OSError:
        return (
            "Requires a working pyodbc installation and Microsoft ODBC Driver 18 for SQL Server "
            "on the computer running Core."
        )
    return "Requires Microsoft ODBC Driver 18 for SQL Server on the computer running Core."


def binding_profile(home, binding):
    return setup_profile(home, binding.profile, binding.provider_id)


def binding_view(home, binding):
    engines = {
        BUNDLED_SQLITE_PROVIDER: "sqlite",
        BUNDLED_POSTGRESQL_PROVIDER: "postgresql",
        BUNDLED_ORACLE_PROVIDER: "oracle",
        BUNDLED_MYSQL_PROVIDER: "mysql",
        BUNDLED_SQLSERVER_PROVIDER: "sqlserver",
    }
    engine = engines.get(binding.provider_id)
    if engine is None:
        engine = read_package_pin(home, binding.provider_id).engine
    return {
        "profile": binding.profile,
        "engine": engine,
        "provider_id": binding.provider_id,
        "artifact_digest": binding.artifact_digest,
    }


def intent_view(home, intent):
    # The host constructs these coordinates from declared public input plus its
    # two credential references. Recovery disclosure needs no provider import.
    destination = None if intent.destination is None else json.loads(intent.destination)
    if destination is not None:
        for key in ("schema", "runtime_secret_ref", "operator_secret_ref"):
            destination.pop(key, None)
    return {
        "intent_id": intent.intent_id,
        "revision": intent.revision,
        **binding_view(home, intent.binding),
        "state": intent.state,
        "credentials": {item.claim.role: item.state for item in intent.credentials},
        "destination": destination,
    }
