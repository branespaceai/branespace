from __future__ import annotations

# ruff: noqa: E501 -- semantic-profile lines are byte-exact protocol material.
from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
    CapabilityContractSchema,
    CapabilityContractSemanticProfile,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_primitives import (
    CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
    CAPABILITY_CONTRACT_SEMANTIC_MEDIA_TYPE,
)
from branespace.kernel.domain.capabilities.contract_schema import (
    normalize_capability_contract_schema,
)

MEMORY_STEWARD_PLUGIN_ID = "ai.branespace.core.memory"
SEMANTIC_PROFILE_MEDIA_TYPE = "text/markdown;charset=utf-8"
SCHEMA_LANGUAGE = "branespace.closed_json_schema.v1"

MATERIALIZE_SEMANTIC_PROFILE = """# memory.materialize.semantics.v1

- Scope: high-risk, synchronous, explicit persistent-local `local.cli` materialization only; generic capability CLI and HTTP invocation is forbidden.
- Binding: one operation binds both phases to one exact provider, plugin, active artifact, current provider/capability handler slot, sidecar, and `memory.materialize.v1` package; request data and provider output never select a provider or grant authority.
- Request admission: the host validates the closed request schema and exact `phase`; wrong request branch values or zero-or-one array cardinality fail before dispatch.
- Propose input: `phase=propose`, one content record, one brane scope, zero to eight ordered unique source anchors, and `canonical_evidence=[]`.
- Propose output: `declined` means one `not_applicable` or `unsupported_content` reason, no proposal, and no projection body; `proposed` means no reason, one exact v1 proposal, and no projection body.
- Proposal topology: the provider authors exactly one content-object intent, one `core.memory.item` brane intent, one content relation, one scope relation, and one ordered source relation per source; it returns no durable identity, route, grant, store, generation, database, path, transaction, receipt, or lifecycle claim.
- Semantic effects: `propose` and `continue` are side-effect-free, replay-safe, may repeat, and retain no context; only the host validates fidelity and graph invariants, writes the content object, and atomically commits canonical brane, relation, and event facts.
- Canonical residue: an object written before a losing or failed canonical transaction may remain local and unreferenced; it is not canonical Memory, is not projected by this operation, and is not claimed deleted.
- Continue admission: `continue` occurs only after strict canonical readback plus fresh command, persistence, provider, artifact, handler, sidecar, object-integrity, and exact project-grant gates.
- Continue input/output: `phase=continue` receives exactly one canonical-evidence record and no proposal or phase-one context; `projection_ready` returns no reason, no proposal, and exactly one canonical `memory.item.projection.v1` body derived only from that evidence.
- Continuation fidelity: the body preserves exact canonical item, object, and materialization identities, content, scope, and ordered sources and is byte-identical when replayed from the same evidence.
- Continuation authority: the call receives no route, grant, store, generation, database, writer, transaction, callback, or generic host service and performs no projection mutation.
- Response validation: wrong response phase, outcome, fields, values, or branch cardinality fails closed; because both calls are side-effect-free, an invalid response creates no provider or canonical effect.
- Retry and failure: callbacks have no at-most-once guarantee; decline creates no durable terminal fact; exact canonical materialization skips proposal; unknown or inconsistent canonical evidence blocks redispatch; failure after canonical commit leaves the item projection-pending and never reverses materialization.
- Disclosure: literal content is permitted only in the closed materialize requests/responses, the local content-addressed object store, and the separately authorized project path; facts, receipts, grants, status, diagnostics, errors, traces, and logs remain content-free.
- Exclusions: no retrieval, preview, reveal, suppression, purge, physical deletion, automatic recovery, background work, model call, agent loop, containment, or hard cancellation."""

PROJECT_SEMANTIC_PROFILE = """# memory.project.semantics.v1

- Scope: high-risk, synchronous, local provider-private projection only for one preselected store and generation; generic capability CLI and HTTP invocation is forbidden.
- Binding: one operation binds both branches to one exact provider, plugin, active artifact, current provider/capability handler slot, sidecar, `memory.project.v1` package, semantic-caller requirement, fixed persistence observation, exact scoped grant, database identity, store, and generation; request data and provider output never select or grant.
- Request admission: the host validates the closed request schema and exact `operation`; wrong request branch values or zero-or-one array cardinality fail before dispatch.
- Readiness: `operation=readiness` has `deliveries=[]` and `acknowledgements=[]`, carries no item or content, and is advisory and mutation-free; `ready` requires exactly one read-mode `memory.project.provider_database.transaction.v1` call with `confirm_inventory` first and exactly once and sticky `known_read`; accepted `unavailable` requires facet state `unused` or `known_read`, while `in_flight`, `known_no_commit`, or `outcome_unknown` invalidates the response.
- Delivery admission: `operation=deliver` carries exactly one closed projection body only after fresh binding, persistence, provider, artifact, handler, sidecar, database, store/generation, and exact-grant gates; its response has exactly one acknowledgement that echoes the delivery key and payload digest.
- Delivery identity: the host derives one stable key from the exact operation, canonical materialization, semantic provider, project provider, artifacts, contracts, store, and generation; payload digest is excluded from the key and stored beside it as the conflict discriminator.
- Database authority: the only authorized provider side effect is bounded `SELECT`, `INSERT`, `UPDATE`, or `DELETE` against provider-owned `main` tables except the migration ledger through one write-mode facet call against the selected existing, migration-current private database.
- Facet isolation: the call is synchronous, same-thread, non-reentrant, and exposes no path, raw handle, transaction or savepoint control, DDL, migration, ledger access, attachment, extension, temporary database, schema write, backup, serialization, journal mutation, or other-plugin access.
- Facet bounds: busy timeout 250 ms; cooperative deadline 5 seconds; at most 8 statements, 4096 SQL bytes, 24 parameters, 131072 parameter bytes, 64 returned cells, 131072 returned bytes, 32 affected rows, 1048576 database-growth bytes, 5000 progress callbacks at 100 opcodes, and inert-result depth/items/bytes 8/128/131072.
- Delivery grammar: `confirm_inventory` is first and exactly once, then `observe_delivery`; absent key requires one or more projection/key mutations and an exact second observation before `committed`; same key and digest permits no mutation and yields `already_committed`; same key with another digest permits no mutation and yields `conflict`.
- Atomicity: every projection mutation and the delivery-key/digest record share one provider-private transaction; provider response cannot override sticky facet evidence.
- Authorization linearization: after callback return and before private commit, the host revalidates database, artifact, handler, binding, and persistence and performs the final exact scoped-grant read; a revocation committed before that point rolls back, and a later revocation is late for that admitted effect.
- Outcome proof: `committed` is accepted only after private commit plus exact existing-only readback; replay and conflict require their exact observations and zero mutation; commit or readback uncertainty yields no known successful outcome.
- Response validation: wrong response operation, outcome, store/generation echo, acknowledgement, branch cardinality, or facet-evidence agreement fails closed and produces no Core receipt; a provider commit may already exist.
- Receipt: only the host may append one metadata-only normalized `projected` receipt after sticky known commit or replay; a committed provider effect may precede its receipt, and the receipt proves neither searchability, coverage, isolation, hidden-copy absence, nor provider honesty.
- Retry and conflict: calls have no at-most-once guarantee; exact receipt skips dispatch; otherwise reconciliation retries only the same binding, stable delivery key, and payload digest, provider deduplication prevents a second effect, and a changed digest conflicts.
- Disclosure and failure: literal content crosses only in the admitted delivery and provider-side persistence is limited to the selected private database; readiness, receipts, grants, status, diagnostics, errors, traces, and logs remain content-free; denial, invalid output, conflict, or unknown outcome creates no successful receipt.
- Exclusions: no retrieval, preview, reveal, suppression, purge, physical deletion, runtime migration, rebuild, rollover, remote projection, egress, automatic recovery, background work, generic database API, hostile-plugin containment, or hard cancellation."""

MATERIALIZE_DIGESTS = {
    "semantic_profile": "sha256:e979f69f3316c97a063c67dc4bf99c59cd97ee3bf8bc3d29304307d3bd5d71f8",
    "request_schema": "sha256:9bcdb214a020e9c335cf8696de24cf4db5015eec43816ec6c67fc52f98db934d",
    "response_schema": "sha256:041cf523bd619140df195225afb9b41541bb4d0d6e1fd6346d06fb1aa5bd5731",
    "package": "sha256:30057f53ae2fc7c75e4676f57b2f066324dc78bedc07066ca62317292bad8a5d",
}

PROJECT_DIGESTS = {
    "semantic_profile": "sha256:21aebbeb88bd58f795a201c6aeb7e3f440901285727b4123329ffbce889b4cb3",
    "request_schema": "sha256:8e8c9120e5d8e0bfdb80c62dd7f502eb27e9a829974d0d1880c30c83e18e9582",
    "response_schema": "sha256:201443e1304fb2e44f989e43ad82afb137df18257695c50bb5f56ccee8ca0269",
    "package": "sha256:9ff56e599a681065f09d48269e7637a314024f6bbc262e7465e0ccefc2b2d51a",
}


def memory_capability_contract_package_values() -> tuple[dict[str, Any], dict[str, Any]]:
    """Return the exact inert ADR-120 package values used by pre-acceptance tests."""

    return (
        {
            "contract_id": "memory.materialize.v1",
            "capability_name": "memory.materialize",
            "semantic_profile": {
                "profile_id": "memory.materialize.semantics.v1",
                "media_type": SEMANTIC_PROFILE_MEDIA_TYPE,
                "document": MATERIALIZE_SEMANTIC_PROFILE,
            },
            "request_schema": {
                "schema_id": "memory.materialize.request.v1",
                "schema_language": SCHEMA_LANGUAGE,
                "schema": _materialize_request_schema(),
            },
            "response_schema": {
                "schema_id": "memory.materialize.response.v1",
                "schema_language": SCHEMA_LANGUAGE,
                "schema": _materialize_response_schema(),
            },
        },
        {
            "contract_id": "memory.project.v1",
            "capability_name": "memory.project",
            "semantic_profile": {
                "profile_id": "memory.project.semantics.v1",
                "media_type": SEMANTIC_PROFILE_MEDIA_TYPE,
                "document": PROJECT_SEMANTIC_PROFILE,
            },
            "request_schema": {
                "schema_id": "memory.project.request.v1",
                "schema_language": SCHEMA_LANGUAGE,
                "schema": _project_request_schema(),
            },
            "response_schema": {
                "schema_id": "memory.project.response.v1",
                "schema_language": SCHEMA_LANGUAGE,
                "schema": _project_response_schema(),
            },
        },
    )


def _closed_object(properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": sorted(properties),
        "additionalProperties": False,
    }


def _array_schema(
    items: dict[str, Any],
    *,
    minimum: int = 0,
    maximum: int,
) -> dict[str, Any]:
    return {
        "type": "array",
        "items": items,
        "minItems": minimum,
        "maxItems": maximum,
    }


def _string_schema(
    *,
    constant: str | None = None,
    choices: tuple[str, ...] = (),
    minimum: int | None = None,
    maximum: int | None = None,
    unpadded: bool = False,
) -> dict[str, Any]:
    schema: dict[str, Any] = {"type": "string"}
    if constant is not None:
        schema["const"] = constant
    if choices:
        schema["enum"] = sorted(choices)
    if minimum is not None:
        schema["minLength"] = minimum
    if maximum is not None:
        schema["maxLength"] = maximum
    if unpadded:
        schema["unpadded"] = True
    return schema


def _integer_schema(
    *,
    constant: int | None = None,
    minimum: int | None = None,
    maximum: int | None = None,
) -> dict[str, Any]:
    schema: dict[str, Any] = {"type": "integer"}
    if constant is not None:
        schema["const"] = constant
    if minimum is not None:
        schema["minimum"] = minimum
    if maximum is not None:
        schema["maximum"] = maximum
    return schema


def _identifier_schema(*, maximum: int = 256) -> dict[str, Any]:
    return _string_schema(minimum=1, maximum=maximum, unpadded=True)


def _uuid_schema() -> dict[str, Any]:
    return _string_schema(minimum=36, maximum=36, unpadded=True)


def _object_id_schema() -> dict[str, Any]:
    return _string_schema(minimum=64, maximum=64, unpadded=True)


def _digest_schema() -> dict[str, Any]:
    return _string_schema(minimum=71, maximum=71, unpadded=True)


def _anchor_schema(*, scope: bool = False) -> dict[str, Any]:
    target_type = (
        _string_schema(constant="brane")
        if scope
        else _string_schema(choices=("brane", "event", "object"))
    )
    return _closed_object(
        {
            "target_type": target_type,
            "target_id": _identifier_schema(),
        }
    )


def _content_schema() -> dict[str, Any]:
    return _closed_object(
        {
            "schema_id": _string_schema(constant="memory.item.content.v1"),
            "text": _string_schema(minimum=1, maximum=8192),
            "utf8_bytes": _integer_schema(minimum=1, maximum=8192),
            "media_type": _string_schema(constant="text/plain;charset=utf-8"),
        }
    )


def _canonical_evidence_schema() -> dict[str, Any]:
    return _closed_object(
        {
            "item_id": _identifier_schema(),
            "item_created_event_id": _identifier_schema(),
            "content_object_id": _object_id_schema(),
            "materialization_event_id": _identifier_schema(),
            "content_relation_id": _identifier_schema(),
            "scope_relation_id": _identifier_schema(),
            "source_relation_ids": _array_schema(
                _identifier_schema(),
                maximum=8,
            ),
            "request_digest": _digest_schema(),
            "proposal_digest": _digest_schema(),
            "binding_digest": _digest_schema(),
        }
    )


def _projection_body_schema() -> dict[str, Any]:
    return _closed_object(
        {
            "schema_id": _string_schema(constant="memory.item.projection.v1"),
            "item_id": _identifier_schema(),
            "content_object_id": _object_id_schema(),
            "materialization_event_id": _identifier_schema(),
            "content": _content_schema(),
            "scope": _anchor_schema(scope=True),
            "sources": _array_schema(_anchor_schema(), maximum=8),
        }
    )


def _proposal_schema() -> dict[str, Any]:
    return _closed_object(
        {
            "schema_version": _integer_schema(constant=1),
            "content_object_intent": _closed_object(
                {
                    "local_ref": _string_schema(constant="content"),
                    "role": _string_schema(constant="memory.literal_content"),
                    "content": _content_schema(),
                }
            ),
            "item_brane_intent": _closed_object(
                {
                    "local_ref": _string_schema(constant="item"),
                    "brane_type": _string_schema(constant="core.memory.item"),
                }
            ),
            "content_relation_intent": _closed_object(
                {
                    "local_ref": _string_schema(constant="item_content"),
                    "relation_type": _string_schema(constant="core.memory.item.has_content_object"),
                    "item_ref": _string_schema(constant="item"),
                    "content_ref": _string_schema(constant="content"),
                }
            ),
            "scope_relation_intent": _closed_object(
                {
                    "local_ref": _string_schema(constant="item_scope"),
                    "relation_type": _string_schema(constant="core.memory.item.in_scope"),
                    "item_ref": _string_schema(constant="item"),
                    "scope": _anchor_schema(scope=True),
                }
            ),
            "source_relation_intents": _array_schema(
                _closed_object(
                    {
                        "local_ref": _string_schema(
                            choices=tuple(f"item_source.{index}" for index in range(8))
                        ),
                        "relation_type": _string_schema(constant="core.memory.item.has_source"),
                        "item_ref": _string_schema(constant="item"),
                        "source": _anchor_schema(),
                    }
                ),
                maximum=8,
            ),
        }
    )


def _materialize_request_schema() -> dict[str, Any]:
    return _closed_object(
        {
            "schema_version": _integer_schema(constant=1),
            "phase": _string_schema(choices=("continue", "propose")),
            "operation_id": _uuid_schema(),
            "content": _content_schema(),
            "scope": _anchor_schema(scope=True),
            "sources": _array_schema(_anchor_schema(), maximum=8),
            "canonical_evidence": _array_schema(
                _canonical_evidence_schema(),
                maximum=1,
            ),
        }
    )


def _materialize_response_schema() -> dict[str, Any]:
    return _closed_object(
        {
            "schema_version": _integer_schema(constant=1),
            "phase": _string_schema(choices=("continue", "propose")),
            "outcome": _string_schema(choices=("declined", "projection_ready", "proposed")),
            "reasons": _array_schema(
                _string_schema(choices=("not_applicable", "unsupported_content")),
                maximum=1,
            ),
            "proposals": _array_schema(_proposal_schema(), maximum=1),
            "projection_bodies": _array_schema(
                _projection_body_schema(),
                maximum=1,
            ),
        }
    )


def _delivery_schema() -> dict[str, Any]:
    return _closed_object(
        {
            "delivery_key": _digest_schema(),
            "payload_digest": _digest_schema(),
            "item_id": _identifier_schema(),
            "content_object_id": _object_id_schema(),
            "materialization_event_id": _identifier_schema(),
            "projection_body": _projection_body_schema(),
        }
    )


def _project_request_schema() -> dict[str, Any]:
    return _closed_object(
        {
            "schema_version": _integer_schema(constant=1),
            "operation": _string_schema(choices=("deliver", "readiness")),
            "store_id": _identifier_schema(maximum=128),
            "generation_id": _identifier_schema(maximum=128),
            "deliveries": _array_schema(_delivery_schema(), maximum=1),
        }
    )


def _project_response_schema() -> dict[str, Any]:
    return _closed_object(
        {
            "schema_version": _integer_schema(constant=1),
            "operation": _string_schema(choices=("deliver", "readiness")),
            "outcome": _string_schema(
                choices=(
                    "already_committed",
                    "committed",
                    "conflict",
                    "ready",
                    "unavailable",
                )
            ),
            "store_id": _identifier_schema(maximum=128),
            "generation_id": _identifier_schema(maximum=128),
            "acknowledgements": _array_schema(
                _closed_object(
                    {
                        "delivery_key": _digest_schema(),
                        "payload_digest": _digest_schema(),
                    }
                ),
                maximum=1,
            ),
        }
    )


def valid_package_value(
    *,
    request_schema: dict[str, object] | None = None,
    response_schema: dict[str, object] | None = None,
) -> dict[str, object]:
    return {
        "contract_id": "fixture.run.v1",
        "capability_name": "fixture.run",
        "semantic_profile": {
            "profile_id": "fixture.run.semantics.v1",
            "media_type": "text/markdown;charset=utf-8",
            "document": "Perform one fixture operation under host policy.",
        },
        "request_schema": {
            "schema_id": "fixture.run.request.v1",
            "schema_language": CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
            "schema": request_schema
            or {
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            },
        },
        "response_schema": {
            "schema_id": "fixture.run.response.v1",
            "schema_language": CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
            "schema": response_schema
            or {
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            },
        },
    }


def valid_reference() -> dict[str, str]:
    return {
        "steward_plugin_id": "ai.branespace.fixture.contracts",
        "contract_id": "fixture.run.v1",
        "contract_digest": "sha256:" + "a" * 64,
    }


def valid_manifest_data() -> dict[str, object]:
    return {
        "id": "fixture.run",
        "name": "Fixture Run",
        "version": "0.1.0",
        "type": "provider",
        "entrypoints": {"python": "fixture_run:register"},
        "capabilities": {
            "provides": [{"name": "fixture.run", "risk_class": "high"}],
            "requires": ["fixture.run"],
        },
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {"type": "object"},
    }


def semantic_profile(document: str) -> CapabilityContractSemanticProfile:
    return CapabilityContractSemanticProfile(
        profile_id="fixture.run.semantics.v1",
        media_type=CAPABILITY_CONTRACT_SEMANTIC_MEDIA_TYPE,
        document=document,
    )


def contract_schema(schema: Mapping[str, Any]) -> CapabilityContractSchema:
    return CapabilityContractSchema(
        schema_id="fixture.run.request.v1",
        schema_language=CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
        schema=schema,
    )


def package_value(
    index: int,
    *,
    document: str = "Fixture semantics.",
    request_schema: Mapping[str, Any] | None = None,
    response_schema: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    suffix = f"variant_{index}"
    return {
        "contract_id": f"fixture.run.{suffix}.v1",
        "capability_name": "fixture.run",
        "semantic_profile": {
            "profile_id": f"fixture.run.semantics.{suffix}.v1",
            "media_type": CAPABILITY_CONTRACT_SEMANTIC_MEDIA_TYPE,
            "document": document,
        },
        "request_schema": {
            "schema_id": f"fixture.run.request.{suffix}.v1",
            "schema_language": CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
            "schema": request_schema or {"type": "null"},
        },
        "response_schema": {
            "schema_id": f"fixture.run.response.{suffix}.v1",
            "schema_language": CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
            "schema": response_schema or {"type": "null"},
        },
    }


def reference_value(seed: int, index: int) -> dict[str, Any]:
    return {
        "steward_plugin_id": "ai.branespace.fixture.contracts",
        "contract_id": f"fixture.contract_{seed}_{index}.v1",
        "contract_digest": "sha256:" + f"{seed * 32 + index:064x}"[-64:],
    }


def reference_values(*, seed: int, count: int) -> list[dict[str, Any]]:
    return [reference_value(seed, index) for index in range(count)]


def provided_value(index: int, *, reference_count: int) -> dict[str, Any]:
    return {
        "name": f"fixture.provider_{index}",
        "risk_class": "high",
        "contract_references": reference_values(seed=index, count=reference_count),
    }


def requirement_value(index: int, *, reference_count: int) -> dict[str, Any]:
    return {
        "name": f"fixture.requirement_{index}",
        "accepts": reference_values(seed=100 + index, count=reference_count),
    }


def compatibility_capabilities(
    *,
    provided_declarations: int,
    provided_references: int,
    requirement_reference_counts: tuple[int, ...],
) -> dict[str, Any]:
    requirements = [
        requirement_value(index, reference_count=count)
        for index, count in enumerate(requirement_reference_counts)
    ]
    return {
        "provides": [
            provided_value(index, reference_count=provided_references)
            for index in range(provided_declarations)
        ],
        "requires": [item["name"] for item in requirements],
        "contract_requirements": requirements,
    }


def string_schema_with_exact_canonical_bytes(size: int) -> dict[str, Any]:
    base = {"type": "string", "const": ""}
    base_size = canonical_schema_size(base)
    if size < base_size:
        raise AssertionError("requested schema size is smaller than the fixture base")
    schema = {"type": "string", "const": "x" * (size - base_size)}
    if canonical_schema_size(schema) != size:
        raise AssertionError("schema fixture did not reach the requested canonical size")
    return schema


def canonical_schema_size(schema: Mapping[str, Any]) -> int:
    return len(canonical_json_bytes(normalize_capability_contract_schema(schema)))


def aggregate_package_values(*, extra_schema_byte: bool) -> list[dict[str, Any]]:
    packages = []
    for index in range(4):
        request_size = 8_193 if extra_schema_byte and index == 0 else 8_192
        packages.append(
            package_value(
                index,
                document="x" * 32_768,
                request_schema=string_schema_with_exact_canonical_bytes(request_size),
                response_schema=string_schema_with_exact_canonical_bytes(8_192),
            )
        )
    return packages


def package_aggregate_size(packages: list[dict[str, Any]]) -> int:
    return sum(
        len(package["semantic_profile"]["document"].encode("utf-8"))
        + canonical_schema_size(package["request_schema"]["schema"])
        + canonical_schema_size(package["response_schema"]["schema"])
        for package in packages
    )


def nested_array_schema(*, depth: int, leaf_type: str = "string") -> dict[str, Any]:
    if depth < 1:
        raise AssertionError("schema depth must be positive")
    schema: dict[str, Any] = {"type": leaf_type}
    for _ in range(depth - 1):
        schema = {"type": "array", "items": schema}
    return schema


def leaf_properties(count: int, *, prefix: str) -> dict[str, Any]:
    return {f"{prefix}_{index}": {"type": "null"} for index in range(count)}


def schema_with_nodes(nodes: int) -> dict[str, Any]:
    if nodes not in (512, 513):
        raise AssertionError("this exact fixture supports only 512 or 513 nodes")
    final_leaf_count = 123 if nodes == 512 else 124
    properties = {
        "branch_0": object_schema_from_properties(leaf_properties(128, prefix="a")),
        "branch_1": object_schema_from_properties(leaf_properties(128, prefix="b")),
        "branch_2": object_schema_from_properties(leaf_properties(128, prefix="c")),
        "branch_3": object_schema_from_properties(leaf_properties(final_leaf_count, prefix="d")),
    }
    return object_schema_from_properties(properties)


def child_schemas(schema: Mapping[str, Any]) -> tuple[Mapping[str, Any], ...]:
    return tuple(schema["properties"].values())


def count_schema_nodes(schema: Mapping[str, Any]) -> int:
    schema_type = schema["type"]
    if schema_type == "object":
        return 1 + sum(count_schema_nodes(item) for item in schema["properties"].values())
    if schema_type == "array":
        return 1 + count_schema_nodes(schema["items"])
    return 1


def object_schema(*, property_count: int, required_count: int = 0) -> dict[str, Any]:
    properties = leaf_properties(property_count, prefix="property")
    required = list(properties)[:required_count]
    if required_count > property_count:
        required.extend(f"missing_{index}" for index in range(required_count - property_count))
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


def object_schema_from_properties(properties: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": dict(properties),
        "required": [],
        "additionalProperties": False,
    }


def object_schema_with_property_name(name: str) -> dict[str, Any]:
    return object_schema_from_properties({name: {"type": "null"}})


def instance_budget(
    *,
    max_nodes: int = 100,
    max_depth: int = 16,
    max_string_utf8_bytes: int = 1_024,
    max_array_items: int = 100,
    max_integer_bits: int = 128,
) -> CapabilityContractInstanceValidationBudget:
    return CapabilityContractInstanceValidationBudget(
        max_nodes=max_nodes,
        max_depth=max_depth,
        max_string_utf8_bytes=max_string_utf8_bytes,
        max_array_items=max_array_items,
        max_integer_bits=max_integer_bits,
    )
