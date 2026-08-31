from __future__ import annotations

import ast
import importlib
import unittest
from dataclasses import fields
from pathlib import Path
from tempfile import TemporaryDirectory

from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)
from tools.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

PACKAGE_ROOT = PROJECT_ROOT / "branespace"


def resolved_import_references(
    path: Path,
    *,
    package_root: Path = PACKAGE_ROOT,
) -> tuple[tuple[str, int], ...]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    current_package = (
        package_root.name,
        *path.relative_to(package_root).parent.parts,
    )
    references = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            references.extend((alias.name, node.lineno) for alias in node.names)
            continue
        if not isinstance(node, ast.ImportFrom):
            continue
        if node.level:
            keep_count = len(current_package) - (node.level - 1)
            if keep_count <= 0:
                continue
            module_parts = [*current_package[:keep_count]]
            if node.module is not None:
                module_parts.extend(node.module.split("."))
            module_name = ".".join(module_parts)
        else:
            module_name = node.module
        if module_name is None:
            continue
        references.append((module_name, node.lineno))
        references.extend(
            (f"{module_name}.{alias.name}", node.lineno)
            for alias in node.names
            if alias.name != "*"
        )
    return tuple(references)


class CapabilityContractArchitectureTests(unittest.TestCase):
    def test_contract_schema_digest_and_catalog_modules_are_runtime_inert(self) -> None:
        paths = (
            PACKAGE_ROOT / "kernel" / "domain" / "capabilities" / "contract_declarations.py",
            PACKAGE_ROOT / "kernel" / "domain" / "capabilities" / "contract_encoding.py",
            PACKAGE_ROOT / "kernel" / "domain" / "capabilities" / "contract_instances.py",
            PACKAGE_ROOT / "kernel" / "domain" / "capabilities" / "contract_manifests.py",
            PACKAGE_ROOT / "kernel" / "domain" / "capabilities" / "contract_primitives.py",
            PACKAGE_ROOT / "kernel" / "domain" / "capabilities" / "contract_schema.py",
            PACKAGE_ROOT / "kernel" / "domain" / "capabilities" / "contract_validation.py",
            PACKAGE_ROOT
            / "kernel"
            / "domain"
            / "computer"
            / "executions"
            / "execution_fact_primitives.py",
            PACKAGE_ROOT
            / "kernel"
            / "domain"
            / "computer"
            / "executions"
            / "execution_intent_facts.py",
            PACKAGE_ROOT
            / "kernel"
            / "domain"
            / "computer"
            / "executions"
            / "execution_terminal_facts.py",
            PACKAGE_ROOT
            / "kernel"
            / "domain"
            / "computer"
            / "executions"
            / "execution_operations.py",
            PACKAGE_ROOT / "kernel" / "domain" / "computer" / "executions" / "execution_results.py",
            PACKAGE_ROOT
            / "kernel"
            / "domain"
            / "computer"
            / "executions"
            / "supervised_challenges.py",
            PACKAGE_ROOT / "kernel" / "domain" / "computer" / "executions" / "supervision_plans.py",
            PACKAGE_ROOT
            / "kernel"
            / "domain"
            / "computer"
            / "executions"
            / "supervision_primitives.py",
            PACKAGE_ROOT / "kernel" / "domain" / "computer" / "resources" / "execution_bindings.py",
            PACKAGE_ROOT
            / "kernel"
            / "domain"
            / "computer"
            / "resources"
            / "execution_limits_policies.py",
            PACKAGE_ROOT
            / "kernel"
            / "domain"
            / "computer"
            / "resources"
            / "resource_declarations.py",
            PACKAGE_ROOT
            / "kernel"
            / "domain"
            / "computer"
            / "resources"
            / "resource_descriptors.py",
            PACKAGE_ROOT
            / "kernel"
            / "domain"
            / "computer"
            / "resources"
            / "resource_primitives.py",
            PACKAGE_ROOT / "kernel" / "domain" / "computer" / "resources" / "resource_sealing.py",
            PACKAGE_ROOT / "kernel" / "domain" / "computer" / "resources" / "computer_resources.py",
            PACKAGE_ROOT / "kernel" / "domain" / "models" / "model_embedding.py",
            PACKAGE_ROOT / "kernel" / "domain" / "memory" / "memory_operations.py",
            PACKAGE_ROOT / "kernel" / "domain" / "tools" / "image_generation.py",
            PACKAGE_ROOT / "kernel" / "domain" / "tools" / "image_generation_v2.py",
            PACKAGE_ROOT / "kernel" / "domain" / "tools" / "web_search.py",
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "capability_contract_catalog.py",
        )
        forbidden_import_prefixes = (
            "branespace.app",
            "branespace.bootstrap",
            "branespace.data_layer",
            "branespace.kernel.services.capabilities.registry",
            "branespace.kernel.services.permissions",
            "branespace.kernel.services.settings",
            "branespace.kernel.services.secrets",
            "branespace.surfaces",
            "importlib",
            "runpy",
            "sqlite3",
            "subprocess",
        )
        forbidden_symbols = (
            "ActiveCapabilityRegistry",
            "PermissionBroker",
            "SecretVault",
            "SettingService",
            "register_provider",
        )
        forbidden_builtin_calls = {"__import__", "compile", "eval", "exec"}
        offenders = []

        for path in paths:
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source)
            imported_names = []
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported_names.extend(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module is not None:
                    imported_names.append(node.module)
            for imported_name in imported_names:
                if any(
                    imported_name == prefix or imported_name.startswith(prefix + ".")
                    for prefix in forbidden_import_prefixes
                ):
                    offenders.append(f"{path.name} imports {imported_name}")
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id in forbidden_builtin_calls
                ):
                    offenders.append(f"{path.name} calls {node.func.id}")
            for symbol in forbidden_symbols:
                if symbol in source:
                    offenders.append(f"{path.name} references {symbol}")

        self.assertEqual(offenders, [])

        leaf_specs = (
            (
                "branespace.plugin_api.contracts.models.infer_v1",
                (
                    "MODEL_INFER_CAPABILITY_NAME",
                    "MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID",
                    "MODEL_INFER_CONTRACT_ID",
                    "MODEL_INFER_CONTRACT_DIGEST",
                    "MODEL_INFER_REQUEST_SCHEMA_ID",
                    "MODEL_INFER_RESPONSE_SCHEMA_ID",
                    "ModelInferenceContractValidationError",
                    "ModelInferenceRequest",
                    "ModelInferenceResponse",
                    "selected_model_id",
                ),
                (
                    (
                        "branespace.kernel.domain.models.model_inference",
                        (
                            "MODEL_INFER_CAPABILITY_NAME",
                            "MODEL_INFER_CONTRACT_DIGEST",
                            "MODEL_INFER_CONTRACT_ID",
                            "MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID",
                            "MODEL_INFER_REQUEST_SCHEMA_ID",
                            "MODEL_INFER_RESPONSE_SCHEMA_ID",
                            "ModelInferenceContractValidationError",
                            "ModelInferenceRequest",
                            "ModelInferenceResponse",
                            "selected_model_id",
                        ),
                    ),
                ),
            ),
            (
                "branespace.plugin_api.contracts.models.infer_contextual_v1",
                (
                    "MODEL_INFER_CAPABILITY_NAME",
                    "MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID",
                    "MODEL_INFER_CONTEXTUAL_CONTRACT_ID",
                    "MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST",
                    "MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID",
                    "MODEL_INFER_RESPONSE_SCHEMA_ID",
                    "ContextualModelInferenceContractValidationError",
                    "ContextualModelInferenceRequest",
                    "ModelInferenceResponse",
                    "MAX_CONTEXTUAL_ARTIFACTS",
                    "MAX_CONTEXTUAL_ARTIFACT_BYTES",
                    "MAX_CONTEXTUAL_ARTIFACT_AGGREGATE_BYTES",
                ),
                (
                    (
                        "branespace.kernel.domain.models.model_inference_contextual",
                        (
                            "MAX_CONTEXTUAL_ARTIFACT_AGGREGATE_BYTES",
                            "MAX_CONTEXTUAL_ARTIFACT_BYTES",
                            "MAX_CONTEXTUAL_ARTIFACTS",
                            "MODEL_INFER_CAPABILITY_NAME",
                            "MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST",
                            "MODEL_INFER_CONTEXTUAL_CONTRACT_ID",
                            "MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID",
                            "MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID",
                            "MODEL_INFER_RESPONSE_SCHEMA_ID",
                            "ContextualModelInferenceContractValidationError",
                            "ContextualModelInferenceRequest",
                            "ModelInferenceResponse",
                        ),
                    ),
                ),
            ),
            (
                "branespace.plugin_api.contracts.models.embed_v1",
                (
                    "MODEL_EMBED_CAPABILITY_NAME",
                    "MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID",
                    "MODEL_EMBED_CONTRACT_ID",
                    "MODEL_EMBED_CONTRACT_DIGEST",
                    "ModelEmbeddingContractValidationError",
                    "ModelEmbeddingRequest",
                    "ModelEmbeddingResponse",
                    "ModelEmbeddingVectorSpace",
                    "validate_model_embed_response_for_vector_space",
                ),
                (
                    (
                        "branespace.kernel.domain.models.model_embedding",
                        (
                            "MODEL_EMBED_CAPABILITY_NAME",
                            "MODEL_EMBED_CONTRACT_DIGEST",
                            "MODEL_EMBED_CONTRACT_ID",
                            "MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID",
                            "ModelEmbeddingContractValidationError",
                            "ModelEmbeddingRequest",
                            "ModelEmbeddingResponse",
                            "ModelEmbeddingVectorSpace",
                            "validate_model_embed_response_for_vector_space",
                        ),
                    ),
                ),
            ),
            (
                "branespace.plugin_api.contracts.computer.trusted_host_v1",
                (
                    "COMPUTER_EXECUTE_CAPABILITY_NAME",
                    "COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID",
                    "COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID",
                    "COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST",
                    "COMPUTER_EXECUTE_REQUIRED_RISK_CLASS",
                    "COMPUTER_EXECUTE_MAX_STREAM_BYTES",
                    "COMPUTER_EXECUTE_RESPONSE_SCHEMA_VERSION",
                    "ComputerExecutionRequest",
                    "ComputerExecutionResponse",
                    "COMPUTER_EXECUTION_LIMITS_SCHEMA_ID",
                    "COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID",
                    "ComputerExecutionLimits",
                    "ComputerResourceAffordances",
                    "ComputerResourceDescriptorDeclaration",
                    "ComputerResourceShellProfile",
                ),
                (
                    (
                        "branespace.kernel.domain.computer.resources.computer_resources",
                        (
                            "COMPUTER_EXECUTE_CAPABILITY_NAME",
                            "COMPUTER_EXECUTE_CONTRACT_STEWARD_PLUGIN_ID",
                            "COMPUTER_EXECUTE_MAX_STREAM_BYTES",
                            "COMPUTER_EXECUTE_REQUIRED_RISK_CLASS",
                            "COMPUTER_EXECUTE_RESPONSE_SCHEMA_VERSION",
                            "COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_DIGEST",
                            "COMPUTER_EXECUTE_TRUSTED_HOST_POSIX_ARGV_CONTRACT_ID",
                            "ComputerExecutionRequest",
                            "ComputerExecutionResponse",
                        ),
                    ),
                    (
                        "branespace.kernel.domain.computer.resources.execution_limits_policies",
                        ("ComputerExecutionLimits",),
                    ),
                    (
                        "branespace.kernel.domain.computer.resources.resource_declarations",
                        (
                            "ComputerResourceAffordances",
                            "ComputerResourceDescriptorDeclaration",
                            "ComputerResourceShellProfile",
                        ),
                    ),
                    (
                        "branespace.kernel.domain.computer.resources.resource_primitives",
                        (
                            "COMPUTER_EXECUTION_LIMITS_SCHEMA_ID",
                            "COMPUTER_RESOURCE_DECLARATION_SCHEMA_ID",
                        ),
                    ),
                ),
            ),
            (
                "branespace.plugin_api.runtime.computer.execution_v1",
                ("ComputerExecutionProviderContext",),
                (
                    (
                        "branespace.kernel.domain.computer.resources.computer_execution_provider_context",
                        ("ComputerExecutionProviderContext",),
                    ),
                ),
            ),
            (
                "branespace.plugin_api.runtime.provider_failure_v1",
                (
                    "CapabilityProviderFailure",
                    "CapabilityProviderFailureCode",
                ),
                (
                    (
                        "branespace.kernel.domain.capabilities.provider_failures",
                        (
                            "CapabilityProviderFailure",
                            "CapabilityProviderFailureCode",
                        ),
                    ),
                ),
            ),
            (
                "branespace.plugin_api.contracts.tools.image_generate_v1",
                (
                    "IMAGE_GENERATE_AUTHORITY_SCOPE_SCHEMA_ID",
                    "IMAGE_GENERATE_CAPABILITY_NAME",
                    "IMAGE_GENERATE_CONTRACT_DIGEST",
                    "IMAGE_GENERATE_CONTRACT_ID",
                    "IMAGE_GENERATE_CONTRACT_STEWARD_PLUGIN_ID",
                    "IMAGE_GENERATE_MAX_BASE64_CHARACTERS",
                    "IMAGE_GENERATE_MAX_CONTENT_BYTES",
                    "IMAGE_GENERATE_MEDIA_TYPES",
                    "IMAGE_GENERATE_REQUEST_SCHEMA_ID",
                    "IMAGE_GENERATE_REQUIRED_RISK_CLASS",
                    "IMAGE_GENERATE_RESPONSE_SCHEMA_ID",
                    "IMAGE_GENERATE_SEMANTIC_PROFILE_ID",
                    "ImageGenerationContractValidationError",
                    "ImageGenerationRequest",
                    "ImageGenerationResponse",
                    "validate_image_generate_request_payload",
                    "validate_image_generate_response_for_request",
                    "validate_image_generate_response_payload",
                ),
                (
                    (
                        "branespace.kernel.domain.tools.image_generation",
                        (
                            "IMAGE_GENERATE_AUTHORITY_SCOPE_SCHEMA_ID",
                            "IMAGE_GENERATE_CAPABILITY_NAME",
                            "IMAGE_GENERATE_CONTRACT_DIGEST",
                            "IMAGE_GENERATE_CONTRACT_ID",
                            "IMAGE_GENERATE_CONTRACT_STEWARD_PLUGIN_ID",
                            "IMAGE_GENERATE_MAX_BASE64_CHARACTERS",
                            "IMAGE_GENERATE_MAX_CONTENT_BYTES",
                            "IMAGE_GENERATE_MEDIA_TYPES",
                            "IMAGE_GENERATE_REQUEST_SCHEMA_ID",
                            "IMAGE_GENERATE_REQUIRED_RISK_CLASS",
                            "IMAGE_GENERATE_RESPONSE_SCHEMA_ID",
                            "IMAGE_GENERATE_SEMANTIC_PROFILE_ID",
                            "ImageGenerationContractValidationError",
                            "ImageGenerationRequest",
                            "ImageGenerationResponse",
                            "validate_image_generate_request_payload",
                            "validate_image_generate_response_for_request",
                            "validate_image_generate_response_payload",
                        ),
                    ),
                ),
            ),
            (
                "branespace.plugin_api.contracts.tools.image_generate_v2",
                (
                    "IMAGE_GENERATE_AUTHORITY_SCOPE_SCHEMA_ID",
                    "IMAGE_GENERATE_CAPABILITY_NAME",
                    "IMAGE_GENERATE_CONTRACT_DIGEST",
                    "IMAGE_GENERATE_CONTRACT_ID",
                    "IMAGE_GENERATE_CONTRACT_STEWARD_PLUGIN_ID",
                    "IMAGE_GENERATE_MAX_BASE64_CHUNK_CHARACTERS",
                    "IMAGE_GENERATE_MAX_CONTENT_BYTES",
                    "IMAGE_GENERATE_MAX_CONTENT_CHUNK_BYTES",
                    "IMAGE_GENERATE_MAX_CONTENT_CHUNKS",
                    "IMAGE_GENERATE_MEDIA_TYPES",
                    "IMAGE_GENERATE_REQUEST_SCHEMA_ID",
                    "IMAGE_GENERATE_REQUIRED_RISK_CLASS",
                    "IMAGE_GENERATE_RESPONSE_SCHEMA_ID",
                    "IMAGE_GENERATE_SEMANTIC_PROFILE_ID",
                    "ImageGenerationContractValidationError",
                    "ImageGenerationRequest",
                    "ImageGenerationResponse",
                    "validate_image_generate_request_payload",
                    "validate_image_generate_response_for_request",
                    "validate_image_generate_response_payload",
                ),
                (
                    (
                        "branespace.kernel.domain.tools.image_generation_v2",
                        (
                            "IMAGE_GENERATE_AUTHORITY_SCOPE_SCHEMA_ID",
                            "IMAGE_GENERATE_CAPABILITY_NAME",
                            "IMAGE_GENERATE_CONTRACT_DIGEST",
                            "IMAGE_GENERATE_CONTRACT_ID",
                            "IMAGE_GENERATE_CONTRACT_STEWARD_PLUGIN_ID",
                            "IMAGE_GENERATE_MAX_BASE64_CHUNK_CHARACTERS",
                            "IMAGE_GENERATE_MAX_CONTENT_BYTES",
                            "IMAGE_GENERATE_MAX_CONTENT_CHUNK_BYTES",
                            "IMAGE_GENERATE_MAX_CONTENT_CHUNKS",
                            "IMAGE_GENERATE_MEDIA_TYPES",
                            "IMAGE_GENERATE_REQUEST_SCHEMA_ID",
                            "IMAGE_GENERATE_REQUIRED_RISK_CLASS",
                            "IMAGE_GENERATE_RESPONSE_SCHEMA_ID",
                            "IMAGE_GENERATE_SEMANTIC_PROFILE_ID",
                            "ImageGenerationContractValidationError",
                            "ImageGenerationRequest",
                            "ImageGenerationResponse",
                            "validate_image_generate_request_payload",
                            "validate_image_generate_response_for_request",
                            "validate_image_generate_response_payload",
                        ),
                    ),
                ),
            ),
            (
                "branespace.plugin_api.contracts.tools.web_search_v1",
                (
                    "WEB_SEARCH_AUTHORITY_SCOPE_SCHEMA_ID",
                    "WEB_SEARCH_CAPABILITY_NAME",
                    "WEB_SEARCH_CONTRACT_DIGEST",
                    "WEB_SEARCH_CONTRACT_ID",
                    "WEB_SEARCH_CONTRACT_STEWARD_PLUGIN_ID",
                    "WEB_SEARCH_MAX_ANSWER_CHARACTERS",
                    "WEB_SEARCH_MAX_ANSWER_UTF8_BYTES",
                    "WEB_SEARCH_MAX_SOURCE_TITLE_CHARACTERS",
                    "WEB_SEARCH_MAX_SOURCE_TITLE_UTF8_BYTES",
                    "WEB_SEARCH_MAX_SOURCE_URL_BYTES",
                    "WEB_SEARCH_MAX_SOURCES",
                    "WEB_SEARCH_REQUEST_SCHEMA_ID",
                    "WEB_SEARCH_REQUIRED_RISK_CLASS",
                    "WEB_SEARCH_RESPONSE_SCHEMA_ID",
                    "WEB_SEARCH_SEMANTIC_PROFILE_ID",
                    "WebSearchContractValidationError",
                    "WebSearchRequest",
                    "WebSearchResponse",
                    "normalize_web_search_source_url",
                    "validate_web_search_request_payload",
                    "validate_web_search_response_for_request",
                    "validate_web_search_response_payload",
                ),
                (
                    (
                        "branespace.kernel.domain.tools.web_search",
                        (
                            "WEB_SEARCH_AUTHORITY_SCOPE_SCHEMA_ID",
                            "WEB_SEARCH_CAPABILITY_NAME",
                            "WEB_SEARCH_CONTRACT_DIGEST",
                            "WEB_SEARCH_CONTRACT_ID",
                            "WEB_SEARCH_CONTRACT_STEWARD_PLUGIN_ID",
                            "WEB_SEARCH_MAX_ANSWER_CHARACTERS",
                            "WEB_SEARCH_MAX_ANSWER_UTF8_BYTES",
                            "WEB_SEARCH_MAX_SOURCE_TITLE_CHARACTERS",
                            "WEB_SEARCH_MAX_SOURCE_TITLE_UTF8_BYTES",
                            "WEB_SEARCH_MAX_SOURCE_URL_BYTES",
                            "WEB_SEARCH_MAX_SOURCES",
                            "WEB_SEARCH_REQUEST_SCHEMA_ID",
                            "WEB_SEARCH_REQUIRED_RISK_CLASS",
                            "WEB_SEARCH_RESPONSE_SCHEMA_ID",
                            "WEB_SEARCH_SEMANTIC_PROFILE_ID",
                            "WebSearchContractValidationError",
                            "WebSearchRequest",
                            "WebSearchResponse",
                            "normalize_web_search_source_url",
                            "validate_web_search_request_payload",
                            "validate_web_search_response_for_request",
                            "validate_web_search_response_payload",
                        ),
                    ),
                ),
            ),
            (
                "branespace.plugin_api.contracts.spatial.semantic_neighborhood_rank_v2",
                (
                    "MAX_SPATIAL_V2_CANDIDATE_ITEMS",
                    "MAX_SPATIAL_V2_CANDIDATE_SESSIONS",
                    "MAX_SPATIAL_V2_CANDIDATE_TEXT_BYTES",
                    "MAX_SPATIAL_V2_CONTENT_OBJECT_BYTES",
                    "MAX_SPATIAL_V2_FOCUS_BATCH_ITEMS",
                    "MAX_SPATIAL_V2_FOCUS_BATCH_TEXT_BYTES",
                    "MAX_SPATIAL_V2_PROVIDER_SNAPSHOT_ID_BYTES",
                    "MAX_SPATIAL_V2_RESULTS",
                    "MAX_SPATIAL_V2_SNAPSHOT_GENERATION",
                    "SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CALLER_PLUGIN_ID",
                    "SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME",
                    "SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST",
                    "SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_ID",
                    "SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_STEWARD_PLUGIN_ID",
                    "SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID",
                    "SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_FOCUS_BATCH_DIGEST_PROTOCOL",
                    "SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID",
                    "SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_RESPONSE_SCHEMA_ID",
                    "SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_SCHEMA_VERSION",
                    "SpatialSemanticNeighborhoodRankV2ContractValidationError",
                    "SpatialSemanticNeighborhoodRankV2Request",
                    "SpatialSemanticNeighborhoodRankV2Response",
                    "spatial_semantic_neighborhood_focus_batch_digest",
                    "validate_rank_v2_request_payload",
                    "validate_rank_v2_response_for_request",
                    "validate_rank_v2_response_payload",
                ),
                (
                    (
                        "branespace.kernel.domain.spatial.semantic_neighborhood_rank_v2",
                        (
                            "MAX_SPATIAL_V2_CANDIDATE_ITEMS",
                            "MAX_SPATIAL_V2_CANDIDATE_SESSIONS",
                            "MAX_SPATIAL_V2_CANDIDATE_TEXT_BYTES",
                            "MAX_SPATIAL_V2_CONTENT_OBJECT_BYTES",
                            "MAX_SPATIAL_V2_FOCUS_BATCH_ITEMS",
                            "MAX_SPATIAL_V2_FOCUS_BATCH_TEXT_BYTES",
                            "MAX_SPATIAL_V2_PROVIDER_SNAPSHOT_ID_BYTES",
                            "MAX_SPATIAL_V2_RESULTS",
                            "MAX_SPATIAL_V2_SNAPSHOT_GENERATION",
                            "SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CALLER_PLUGIN_ID",
                            "SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME",
                            "SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST",
                            "SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_ID",
                            "SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_STEWARD_PLUGIN_ID",
                            "SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID",
                            "SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_FOCUS_BATCH_DIGEST_PROTOCOL",
                            "SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID",
                            "SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_RESPONSE_SCHEMA_ID",
                            "SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_SCHEMA_VERSION",
                            "SpatialSemanticNeighborhoodRankV2ContractValidationError",
                            "SpatialSemanticNeighborhoodRankV2Request",
                            "SpatialSemanticNeighborhoodRankV2Response",
                            "spatial_semantic_neighborhood_focus_batch_digest",
                            "validate_rank_v2_request_payload",
                            "validate_rank_v2_response_for_request",
                            "validate_rank_v2_response_payload",
                        ),
                    ),
                ),
            ),
            (
                "branespace.plugin_api.contracts.spatial.semantic_record_neighborhood_rank_v2",
                (
                    "MAX_SPATIAL_RECORD_V2_CANDIDATE_ITEMS",
                    "MAX_SPATIAL_RECORD_V2_CANDIDATE_TEXT_BYTES",
                    "MAX_SPATIAL_RECORD_V2_FOCUS_BATCH_ITEMS",
                    "MAX_SPATIAL_RECORD_V2_FOCUS_BATCH_TEXT_BYTES",
                    "MAX_SPATIAL_RECORD_V2_FOCUS_TEXT_BYTES",
                    "MAX_SPATIAL_RECORD_V2_PROVIDER_SNAPSHOT_ID_BYTES",
                    "MAX_SPATIAL_RECORD_V2_RESULTS",
                    "MAX_SPATIAL_RECORD_V2_SNAPSHOT_GENERATION",
                    "MAX_SPATIAL_RECORD_V2_TEXT_BYTES",
                    "SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CALLER_PLUGIN_ID",
                    "SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME",
                    "SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST",
                    "SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_ID",
                    "SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_STEWARD_PLUGIN_ID",
                    "SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID",
                    "SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_FOCUS_BATCH_DIGEST_PROTOCOL",
                    "SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID",
                    "SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_RESPONSE_SCHEMA_ID",
                    "SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_SCHEMA_VERSION",
                    "SpatialSemanticRecordNeighborhoodRankV2ContractValidationError",
                    "SpatialSemanticRecordNeighborhoodRankV2Request",
                    "SpatialSemanticRecordNeighborhoodRankV2Response",
                    "spatial_semantic_record_neighborhood_focus_batch_digest",
                    "validate_semantic_record_rank_v2_request_payload",
                    "validate_semantic_record_rank_v2_response_for_request",
                    "validate_semantic_record_rank_v2_response_payload",
                ),
                (
                    (
                        "branespace.kernel.domain.spatial.semantic_record_neighborhood_rank_v2",
                        (
                            "MAX_SPATIAL_RECORD_V2_CANDIDATE_ITEMS",
                            "MAX_SPATIAL_RECORD_V2_CANDIDATE_TEXT_BYTES",
                            "MAX_SPATIAL_RECORD_V2_FOCUS_BATCH_ITEMS",
                            "MAX_SPATIAL_RECORD_V2_FOCUS_BATCH_TEXT_BYTES",
                            "MAX_SPATIAL_RECORD_V2_FOCUS_TEXT_BYTES",
                            "MAX_SPATIAL_RECORD_V2_PROVIDER_SNAPSHOT_ID_BYTES",
                            "MAX_SPATIAL_RECORD_V2_RESULTS",
                            "MAX_SPATIAL_RECORD_V2_SNAPSHOT_GENERATION",
                            "MAX_SPATIAL_RECORD_V2_TEXT_BYTES",
                            "SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CALLER_PLUGIN_ID",
                            "SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME",
                            "SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST",
                            "SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_ID",
                            "SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_STEWARD_PLUGIN_ID",
                            "SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID",
                            "SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_FOCUS_BATCH_DIGEST_PROTOCOL",
                            "SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID",
                            "SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_RESPONSE_SCHEMA_ID",
                            "SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_SCHEMA_VERSION",
                            "SpatialSemanticRecordNeighborhoodRankV2ContractValidationError",
                            "SpatialSemanticRecordNeighborhoodRankV2Request",
                            "SpatialSemanticRecordNeighborhoodRankV2Response",
                            "spatial_semantic_record_neighborhood_focus_batch_digest",
                            "validate_semantic_record_rank_v2_request_payload",
                            "validate_semantic_record_rank_v2_response_for_request",
                            "validate_semantic_record_rank_v2_response_payload",
                        ),
                    ),
                ),
            ),
            (
                "branespace.plugin_api.contracts.domain_records.external_authority_v1",
                (
                    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME",
                    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID",
                    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_ID",
                    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_DIGEST",
                    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUEST_SCHEMA_ID",
                    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_RESPONSE_SCHEMA_ID",
                    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_SCOPE_SCHEMA_ID",
                    "DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS",
                    "DomainRecordExternalAuthorityContractValidationError",
                    "DomainRecordExternalAuthorityRequest",
                    "DomainRecordExternalAuthorityResponse",
                    "validate_domain_record_external_authority_request_payload",
                    "validate_domain_record_external_authority_response_for_request",
                ),
                (
                    (
                        "branespace.kernel.domain.domain_records.external_authority",
                        (
                            "DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME",
                            "DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_DIGEST",
                            "DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_ID",
                            "DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID",
                            "DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUEST_SCHEMA_ID",
                            "DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS",
                            "DOMAIN_RECORD_EXTERNAL_AUTHORITY_RESPONSE_SCHEMA_ID",
                            "DOMAIN_RECORD_EXTERNAL_AUTHORITY_SCOPE_SCHEMA_ID",
                            "DomainRecordExternalAuthorityContractValidationError",
                            "DomainRecordExternalAuthorityRequest",
                            "DomainRecordExternalAuthorityResponse",
                            "validate_domain_record_external_authority_request_payload",
                            "validate_domain_record_external_authority_response_for_request",
                        ),
                    ),
                ),
            ),
            (
                "branespace.plugin_api.runtime.domain_records.external_authority_v1",
                ("DomainRecordExternalAuthorityProviderContext",),
                (
                    (
                        "branespace.kernel.domain.domain_records."
                        "external_authority_provider_context",
                        ("DomainRecordExternalAuthorityProviderContext",),
                    ),
                ),
            ),
        )
        identity_count = 0
        for leaf_name, expected_exports, expected_owner_imports in leaf_specs:
            with self.subTest(leaf=leaf_name):
                leaf_module = importlib.import_module(leaf_name)
                self.assertEqual(leaf_module.__all__, expected_exports)

                leaf_path = PROJECT_ROOT.joinpath(*leaf_name.split("."))
                if leaf_path.is_dir():
                    leaf_path /= "__init__.py"
                else:
                    leaf_path = leaf_path.with_suffix(".py")
                tree = ast.parse(leaf_path.read_text(encoding="utf-8"))
                owner_imports = []
                aliases = []
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            owner_imports.append((node.lineno, alias.name, ()))
                            aliases.append(alias.asname)
                    elif isinstance(node, ast.ImportFrom) and node.module is not None:
                        owner_imports.append(
                            (
                                node.lineno,
                                node.module,
                                tuple(alias.name for alias in node.names),
                            )
                        )
                        aliases.extend(alias.asname for alias in node.names)
                owner_imports.sort()
                self.assertEqual(
                    tuple(
                        (module_name, imported_names)
                        for _, module_name, imported_names in owner_imports
                    ),
                    expected_owner_imports,
                )
                self.assertEqual(tuple(alias for alias in aliases if alias is not None), ())

                owner_names = tuple(
                    name for _, imported_names in expected_owner_imports for name in imported_names
                )
                self.assertEqual(frozenset(owner_names), frozenset(expected_exports))
                for owner_name, imported_names in expected_owner_imports:
                    owner_module = importlib.import_module(owner_name)
                    for exported_name in imported_names:
                        self.assertIs(
                            getattr(leaf_module, exported_name),
                            getattr(owner_module, exported_name),
                        )
                        identity_count += 1

        self.assertEqual(identity_count, 175)

        intermediate_packages = (
            "branespace.plugin_api",
            "branespace.plugin_api.contracts",
            "branespace.plugin_api.contracts.computer",
            "branespace.plugin_api.contracts.domain_records",
            "branespace.plugin_api.contracts.models",
            "branespace.plugin_api.contracts.spatial",
            "branespace.plugin_api.contracts.tools",
            "branespace.plugin_api.runtime",
            "branespace.plugin_api.runtime.computer",
            "branespace.plugin_api.runtime.domain_records",
        )
        self.assertEqual(len(intermediate_packages), 10)
        for package_name in intermediate_packages:
            with self.subTest(intermediate_package=package_name):
                self.assertEqual(importlib.import_module(package_name).__all__, ())

        with TemporaryDirectory() as directory:
            synthetic_package_root = Path(directory) / "branespace"
            synthetic_path = synthetic_package_root / "app" / "services" / "fixture.py"
            synthetic_path.parent.mkdir(parents=True)
            synthetic_path.write_text(
                "from ... import plugin_api\n",
                encoding="utf-8",
            )
            synthetic_references = resolved_import_references(
                synthetic_path,
                package_root=synthetic_package_root,
            )
        self.assertIn(("branespace.plugin_api", 1), synthetic_references)

        plugin_api_root = PACKAGE_ROOT / "plugin_api"
        reverse_imports = []
        for path in sorted(PACKAGE_ROOT.rglob("*.py")):
            if plugin_api_root in path.parents:
                continue
            for imported_name, line_number in resolved_import_references(path):
                if imported_name == "branespace.plugin_api" or imported_name.startswith(
                    "branespace.plugin_api."
                ):
                    reverse_imports.append(
                        f"{path.relative_to(PACKAGE_ROOT)} imports "
                        f"{imported_name} on line {line_number}"
                    )
        self.assertEqual(reverse_imports, [])

    def test_active_provider_descriptor_remains_exactly_four_fields(self) -> None:
        self.assertEqual(
            tuple(field.name for field in fields(ActiveCapabilityProviderDescriptor)),
            (
                "provider_id",
                "provider_plugin_id",
                "capability_name",
                "risk_class",
            ),
        )

    def test_core_models_steward_contains_no_runtime_source(self) -> None:
        plugin_dir = PROJECT_ROOT / "plugins" / "core.models"
        files = tuple(
            sorted(
                str(path.relative_to(plugin_dir))
                for path in plugin_dir.rglob("*")
                if path.is_file() and "__pycache__" not in path.parts
            )
        )

        self.assertEqual(files, ("plugin.json",))

    def test_core_memory_steward_contains_no_runtime_source(self) -> None:
        plugin_dir = PROJECT_ROOT / "plugins" / "core.memory"
        files = tuple(
            sorted(
                str(path.relative_to(plugin_dir))
                for path in plugin_dir.rglob("*")
                if path.is_file() and "__pycache__" not in path.parts
            )
        )

        self.assertEqual(files, ("plugin.json",))

    def test_core_computer_resources_steward_contains_no_runtime_source(self) -> None:
        plugin_dir = PROJECT_ROOT / "plugins" / "core.computer_resources"
        files = tuple(
            sorted(
                str(path.relative_to(plugin_dir))
                for path in plugin_dir.rglob("*")
                if path.is_file() and "__pycache__" not in path.parts
            )
        )

        self.assertEqual(files, ("plugin.json",))


if __name__ == "__main__":
    unittest.main()
