"""Package-excluded ADR-117/118 provider fixture, not a production API."""

from __future__ import annotations

import inspect
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, cast

from branespace.app.runtime.plugins.artifacts import (
    stage_plugin_runtime_artifacts,
)
from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import initialize_database
from branespace.kernel.domain.capabilities.contract_manifests import (
    capability_contract_digest,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractReferenceDirection,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
    DeclaredCapabilityContractReference,
)
from branespace.kernel.services.extensions.plugins.source_catalog import SourcePluginRecord
from tests.support.extensions.contract_sidecars import (
    base_manifest_data,
    install_and_activate,
    write_json,
)

CAPABILITY_NAME = "test.flow.public_text.transform"
CONTRACT_ID = "test.flow.public_text.transform.v1"
STEWARD_PLUGIN_ID = "ai.branespace.tests.flow.contract_steward"

BOMB_PROVIDER_ID = "test.flow.operator.bomb_10"
LINK_FILTER_PROVIDER_ID = "test.flow.operator.link_filter_20"
REDACTOR_PROVIDER_ID = "test.flow.operator.redactor_30"

BOMB_PROVIDER_PLUGIN_ID = "ai.branespace.tests.flow.provider_bomb"
LINK_FILTER_PROVIDER_PLUGIN_ID = "ai.branespace.tests.flow.provider_link_filter"
REDACTOR_PROVIDER_PLUGIN_ID = "ai.branespace.tests.flow.provider_redactor"

PRIVATE_TOKEN = "PRIVATE_TOKEN_MUST_NOT_LEAK"
PRIVATE_HTTP_URL = "https://private.example/should-not-leak"

# Host-pinned from the exact steward package below. A package edit is an
# explicit proof-vector change, never trusted merely because it self-hashes.
EXPECTED_CONTRACT_DIGEST = "sha256:4aaf0fad41a2e4e96d6b52522fc7d62ce45f8eb071bb913ff13d080df5f9d2aa"


@dataclass(frozen=True, slots=True)
class _ProviderSpec:
    directory_name: str
    provider_id: str
    plugin_id: str
    behavior: str


_PROVIDERS_IN_REGISTRATION_ORDER = (
    _ProviderSpec("10-bomb", BOMB_PROVIDER_ID, BOMB_PROVIDER_PLUGIN_ID, "bomb"),
    _ProviderSpec(
        "20-link-filter",
        LINK_FILTER_PROVIDER_ID,
        LINK_FILTER_PROVIDER_PLUGIN_ID,
        "link_filter",
    ),
    _ProviderSpec(
        "30-redactor",
        REDACTOR_PROVIDER_ID,
        REDACTOR_PROVIDER_PLUGIN_ID,
        "redactor",
    ),
)


class RealOperatorBindingFixture:
    """Real steward/provider discovery and mounted-runtime evidence for ADR-124."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.app_home = ensure_home(self.root / ".branespace")
        initialize_database(self.app_home)
        self.plugin_root = self.root / "plugins"
        self.plugin_root.mkdir(parents=True)
        self.source_roots = (self.plugin_root,)

        steward_data = _steward_manifest_data()
        declared_digest = _declared_contract_digest(steward_data)
        if declared_digest != EXPECTED_CONTRACT_DIGEST:
            raise AssertionError("test contract package digest does not match pinned vector")
        self.contract_digest = declared_digest
        self._install_plugin(
            directory_name="00-contract-steward",
            manifest_data=steward_data,
            runtime_source="def register(context):\n    return None\n",
        )

        artifact_revisions: dict[str, str] = {}
        for spec in _PROVIDERS_IN_REGISTRATION_ORDER:
            artifact_revisions[spec.provider_id] = self._install_provider(
                spec=spec,
                contract_digest=declared_digest,
            )
        self.artifact_revisions: Mapping[str, str] = MappingProxyType(artifact_revisions)

        discovery = discover_source_plugins((self.plugin_root,))
        if discovery.errors or discovery.conflicts:
            raise AssertionError("test provider discovery did not remain closed")
        self.discovery_records: tuple[SourcePluginRecord, ...] = discovery.records
        self.runtime_snapshot = load_plugin_runtime_providers(
            home=self.app_home,
            plugin_source_roots=self.source_roots,
        )
        self.activated_manifest_digests: Mapping[str, str] = MappingProxyType(
            self._validate_and_snapshot_evidence()
        )
        self.mounted_runtime = mount_plugin_runtime(
            home=self.app_home,
            loading_result=self.runtime_snapshot,
            source_roots=self.source_roots,
        )

    @property
    def call_counts(self) -> Mapping[str, int]:
        """Return a fresh snapshot of mounted provider handler call counts."""

        return MappingProxyType(
            {
                spec.provider_id: self.provider_call_count(spec.provider_id)
                for spec in _PROVIDERS_IN_REGISTRATION_ORDER
            }
        )

    def provider_call_count(self, provider_id: str) -> int:
        spec = _exact_provider_spec(provider_id)
        handler_reference = _exact_one(
            item
            for item in self.runtime_snapshot.provider_handlers
            if (
                item.provider_id,
                item.provider_plugin_id,
                item.capability_name,
            )
            == (spec.provider_id, spec.plugin_id, CAPABILITY_NAME)
        )
        handler = inspect.unwrap(object.__getattribute__(handler_reference, "handler"))
        namespace = getattr(handler, "__globals__", None)
        count = None if not isinstance(namespace, dict) else namespace.get("CALL_COUNT")
        if type(count) is not int or count < 0:
            raise AssertionError("test provider call counter is unavailable")
        return count

    def provider_plugin_id(self, provider_id: str) -> str:
        return _exact_provider_spec(provider_id).plugin_id

    def provider_source_record(self, provider_id: str) -> SourcePluginRecord:
        plugin_id = self.provider_plugin_id(provider_id)
        return _exact_one(
            record for record in self.discovery_records if record.manifest.id == plugin_id
        )

    def _validate_and_snapshot_evidence(self) -> dict[str, str]:
        records_by_id = {record.manifest.id: record for record in self.discovery_records}
        expected_plugin_ids = {
            STEWARD_PLUGIN_ID,
            *(spec.plugin_id for spec in _PROVIDERS_IN_REGISTRATION_ORDER),
        }
        if set(records_by_id) != expected_plugin_ids:
            raise AssertionError("test provider catalog contains an unexpected plugin")

        catalog = DeclaredCapabilityContractCatalog.from_source_records(self.discovery_records)
        packages = catalog.packages()
        if (
            not catalog.structurally_valid()
            or not catalog.all_references_resolved()
            or catalog.package_count() != 1
            or catalog.reference_count() != len(_PROVIDERS_IN_REGISTRATION_ORDER)
            or len(packages) != 1
            or (
                packages[0].declared_steward_plugin_id,
                packages[0].contract_id,
                packages[0].capability_name,
                packages[0].contract_digest,
            )
            != (
                STEWARD_PLUGIN_ID,
                CONTRACT_ID,
                CAPABILITY_NAME,
                EXPECTED_CONTRACT_DIGEST,
            )
        ):
            raise AssertionError("test provider contract catalog is not exact")

        if any(
            item.state.value.startswith("failed") for item in self.runtime_snapshot.plugin_results
        ):
            raise AssertionError("test provider runtime did not load")

        activated_digests: dict[str, str] = {}
        for spec in _PROVIDERS_IN_REGISTRATION_ORDER:
            _require_exact_provider_reference(catalog.references(), spec=spec)
            source_record = records_by_id[spec.plugin_id]
            activation = _exact_one(
                item
                for item in self.runtime_snapshot.activated_manifest_digests
                if item.plugin_id == spec.plugin_id
            )
            sidecar = _exact_one(
                item
                for item in self.runtime_snapshot.provider_contract_sidecars
                if item.provider_id == spec.provider_id
            )
            descriptor = _exact_one(
                item
                for item in self.runtime_snapshot.active_capabilities.descriptors_for(
                    CAPABILITY_NAME
                )
                if item.provider_id == spec.provider_id
            )
            handler = _exact_one(
                item
                for item in self.runtime_snapshot.provider_handlers
                if item.provider_id == spec.provider_id
            )
            if (
                descriptor.provider_plugin_id != spec.plugin_id
                or descriptor.risk_class is not RiskClass.HIGH
                or activation.runtime_artifact_revision != self.artifact_revisions[spec.provider_id]
                or manifest_contract_digest(source_record.manifest) != activation.manifest_digest
                or sidecar.provider_plugin_id != spec.plugin_id
                or sidecar.capability_name != CAPABILITY_NAME
                or sidecar.activated_manifest_digest != activation.manifest_digest
                or sidecar.runtime_artifact_revision != activation.runtime_artifact_revision
                or sidecar.steward_plugin_id != STEWARD_PLUGIN_ID
                or sidecar.contract_id != CONTRACT_ID
                or sidecar.contract_digest != EXPECTED_CONTRACT_DIGEST
                or handler.provider_plugin_id != spec.plugin_id
                or handler.capability_name != CAPABILITY_NAME
                or handler.accepts_context is not False
            ):
                raise AssertionError("test provider runtime evidence is not exact")
            activated_digests[spec.provider_id] = activation.manifest_digest

        if not self.runtime_snapshot.active_capabilities.sealed:
            raise AssertionError("test provider registry is not sealed")
        if self.call_counts != {
            BOMB_PROVIDER_ID: 0,
            LINK_FILTER_PROVIDER_ID: 0,
            REDACTOR_PROVIDER_ID: 0,
        }:
            raise AssertionError("test provider handlers ran during fixture preparation")
        return activated_digests

    def _install_plugin(
        self,
        *,
        directory_name: str,
        manifest_data: dict[str, Any],
        runtime_source: str | None = None,
    ) -> str | None:
        plugin_dir = self.plugin_root / directory_name
        if runtime_source is not None:
            runtime_path = plugin_dir / "runtime.py"
            runtime_path.parent.mkdir(parents=True)
            runtime_path.write_text(runtime_source, encoding="utf-8")
        manifest_path = plugin_dir / "plugin.json"
        write_json(manifest_path, manifest_data)
        runtime_revision = None
        if runtime_source is not None:
            runtime_revision = stage_plugin_runtime_artifacts(
                app_home=self.app_home,
                plugin_id=cast("str", manifest_data["id"]),
                source_root=plugin_dir,
                artifact_paths=("runtime.py",),
            ).runtime_artifact_revision
        install_and_activate(
            app_home=self.app_home,
            source_root=self.plugin_root,
            manifest_path=manifest_path,
            manifest=PluginManifest.from_mapping(manifest_data),
            runtime_artifact_revision=runtime_revision,
        )
        return runtime_revision

    def _install_provider(self, *, spec: _ProviderSpec, contract_digest: str) -> str:
        revision = self._install_plugin(
            directory_name=spec.directory_name,
            manifest_data=_provider_manifest_data(spec, contract_digest),
            runtime_source=_provider_runtime_source(spec, contract_digest),
        )
        if revision is None:
            raise AssertionError("test provider runtime was not staged")
        return revision


def _steward_manifest_data() -> dict[str, Any]:
    blocks_schema = {
        "type": "array",
        "items": {"type": "string", "minLength": 1},
        "minItems": 1,
        "maxItems": 64,
    }
    closed_subject_schema = {
        "type": "object",
        "properties": {"blocks": blocks_schema},
        "required": ["blocks"],
        "additionalProperties": False,
    }
    data = base_manifest_data(
        plugin_id=STEWARD_PLUGIN_ID,
        plugin_type="feature",
        entrypoints={"python": "runtime:register"},
        capabilities={
            "contracts": [
                {
                    "contract_id": CONTRACT_ID,
                    "capability_name": CAPABILITY_NAME,
                    "semantic_profile": {
                        "profile_id": "test.flow.public_text.transform.semantics.v1",
                        "media_type": "text/markdown;charset=utf-8",
                        "document": (
                            "Transform one immutable public-text candidate into a new "
                            "candidate. Do not publish, mutate the input, or bypass the "
                            "host's final disclosure gate."
                        ),
                    },
                    "request_schema": {
                        "schema_id": "test.flow.public_text.transform.request.v1",
                        "schema_language": "branespace.closed_json_schema.v1",
                        "schema": closed_subject_schema,
                    },
                    "response_schema": {
                        "schema_id": "test.flow.public_text.transform.response.v1",
                        "schema_language": "branespace.closed_json_schema.v1",
                        "schema": closed_subject_schema,
                    },
                }
            ],
            "provides": [],
            "requires": [],
        },
    )
    data["runtime_artifacts"] = ["runtime.py"]
    return data


def _contract_reference(contract_digest: str) -> dict[str, str]:
    return {
        "steward_plugin_id": STEWARD_PLUGIN_ID,
        "contract_id": CONTRACT_ID,
        "contract_digest": contract_digest,
    }


def _provider_manifest_data(
    spec: _ProviderSpec,
    contract_digest: str,
) -> dict[str, Any]:
    data = base_manifest_data(
        plugin_id=spec.plugin_id,
        plugin_type="provider",
        entrypoints={"python": "runtime:register"},
        capabilities={
            "provides": [
                {
                    "name": CAPABILITY_NAME,
                    "risk_class": RiskClass.HIGH.value,
                    "contract_references": [_contract_reference(contract_digest)],
                }
            ],
            "requires": [],
        },
    )
    data["runtime_artifacts"] = ["runtime.py"]
    return data


def _provider_runtime_source(spec: _ProviderSpec, contract_digest: str) -> str:
    if spec.behavior == "redactor":
        handler_body = f"""
    blocks = tuple(request.payload["blocks"])
    return {{"blocks": [block.replace({PRIVATE_TOKEN!r}, "[redacted]") for block in blocks]}}
"""
    elif spec.behavior == "link_filter":
        handler_body = f"""
    blocks = tuple(request.payload["blocks"])
    if any({PRIVATE_TOKEN!r} in block for block in blocks):
        raise RuntimeError("profile order invalid")
    return {{"blocks": [re.sub(r"https?://[^\\s]+", "[link removed]", block) for block in blocks]}}
"""
    elif spec.behavior == "bomb":
        handler_body = """
    raise RuntimeError("unselected operator executed")
"""
    else:
        raise AssertionError("unknown test operator behavior")
    return f"""from __future__ import annotations

import re

CALL_COUNT = 0


def handle(request):
    global CALL_COUNT
    CALL_COUNT += 1
    if set(request.payload) != {{"blocks"}}:
        raise ValueError("invalid subject")
{handler_body}


def register(context):
    context.provide_capability(
        provider_id={spec.provider_id!r},
        capability_name={CAPABILITY_NAME!r},
        risk_class={RiskClass.HIGH.value!r},
        handler=handle,
    )
    context.declare_provider_contract(
        provider_id={spec.provider_id!r},
        steward_plugin_id={STEWARD_PLUGIN_ID!r},
        contract_id={CONTRACT_ID!r},
        contract_digest={contract_digest!r},
    )
"""


def _declared_contract_digest(steward_data: dict[str, Any]) -> str:
    manifest = PluginManifest.from_source_mapping(steward_data)
    return capability_contract_digest(
        steward_plugin_id=STEWARD_PLUGIN_ID,
        package=manifest.capabilities.contracts[0],
    )


def _require_exact_provider_reference(
    references: tuple[DeclaredCapabilityContractReference, ...],
    *,
    spec: _ProviderSpec,
) -> None:
    reference = _exact_one(
        item
        for item in references
        if (
            item.declaring_plugin_id,
            item.direction,
        )
        == (spec.plugin_id, CapabilityContractReferenceDirection.PROVIDES)
    )
    if (
        reference.capability_name != CAPABILITY_NAME
        or reference.declared_steward_plugin_id != STEWARD_PLUGIN_ID
        or reference.contract_id != CONTRACT_ID
        or reference.declared_contract_digest != EXPECTED_CONTRACT_DIGEST
        or reference.available_contract_digest != EXPECTED_CONTRACT_DIGEST
        or not reference.reference_resolved
        or reference.failure_codes
    ):
        raise AssertionError("test provider contract reference is not exact")


def _exact_provider_spec(provider_id: str) -> _ProviderSpec:
    return _exact_one(
        spec for spec in _PROVIDERS_IN_REGISTRATION_ORDER if spec.provider_id == provider_id
    )


def _exact_one[T](values: Iterable[T]) -> T:
    snapshot = tuple(values)
    if len(snapshot) != 1:
        raise AssertionError("test fixture expected exactly one matching value")
    return snapshot[0]
