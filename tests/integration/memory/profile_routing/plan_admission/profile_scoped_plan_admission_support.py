from __future__ import annotations

import asyncio
import tempfile
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from threading import Barrier, Thread
from typing import Any
from unittest.mock import patch
from uuid import UUID, uuid4

from branespace.app.services.agents.runs.memory_aware.bindings import (
    _prepare_agent_run_memory_aware_outer_prebinding,
)
from branespace.app.services.extensions.runtime import (
    MemoryActiveGenerationPinResolverReference,
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.memory.operation_authority.caller_evidence import (
    _MemoryProfileScopedCallerUnavailable,
)
from branespace.app.services.memory.operation_authority.caller_operations import (
    _begin_memory_observe_profile_caller_construction,
    _begin_memory_recall_profile_caller_construction,
)
from branespace.app.services.memory.operation_authority.caller_owners import (
    _MemoryRecallProfilePlanAdmissionLease,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _CertifiedUnpinnedMemoryObserveParticipant,
    _MemoryActiveGenerationPinState,
    _MemoryActiveGenerationPinUnavailable,
    _MemoryObservePrebindingPlan,
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingPlan,
    _MemoryRecallPrebindingSelection,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryLimitsProfile,
    MemoryPolicyProfile,
)
from branespace.app.services.memory.operation_coordination.active_generation import (
    binding_resolution as active_generation_binding_resolution,
)
from branespace.app.services.memory.operation_coordination.active_generation import (
    participant_materialization as active_generation_participant_materialization,
)
from branespace.app.services.memory.operation_coordination.active_generation import (
    plan_admission as active_generation_plan_admission,
)
from branespace.app.services.memory.operation_coordination.active_generation import (
    profile_participant_admission as active_generation_profile_participant_admission,
)
from branespace.app.services.memory.operation_coordination.active_generation.binding_resolution import (
    _resolve_profile_scoped_model_embedding_operation_binding,
)
from branespace.app.services.memory.operation_coordination.active_generation.participant_materialization import (
    _read_prepared_memory_profile_active_generation_pin_database,
)
from branespace.app.services.memory.operation_coordination.active_generation.plan_admission import (
    _admit_memory_observe_profile_plan,
    _admit_memory_recall_profile_plan,
)
from branespace.app.services.memory.operation_coordination.active_generation.profile_participant_admission import (
    _admit_memory_observe_profile_participant,
    _admit_memory_recall_profile_participant,
)
from branespace.app.services.memory.operation_coordination.plans import (
    currentness as memory_plan_currentness,
)
from branespace.app.services.memory.operation_coordination.plans import (
    preparation as memory_plan_preparation,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    MemoryOperationPlanError,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_CONTRACT_DIGEST,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference_composites import (
    MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE,
    ModelInferenceDownstreamProviderRequirementDescriptor,
)
from branespace.plugin_api.memory.corpus_v1 import MemoryCorpusUnavailable
from tests.support.memory.operations import operation_plans as plan_fixtures
from tests.support.memory.operations.operation_plan_dependencies import (
    MODEL_INFER_PROVIDER_ID,
    MODEL_PROVIDER_PLUGIN_ID,
    _build_dependency_fixture,
    _dependent_selections,
)
from tests.support.memory.profiles import profile_scoped_callers as profile_fixtures
from tests.support.memory.profiles.profile_plan_admission import (
    _BOUNDED_LIMITS_ID,
    _PERSISTENCE_ADMITTED_POLICY_ID,
    _profile_recall_selections,
)
from tests.support.memory.providers import plugin as pin_fixtures
from tests.support.plugins.lifecycle import install_enable_activate_plugin

__all__ = (
    "Any",
    "Barrier",
    "Callable",
    "MEMORY_OBSERVE_CAPABILITY_NAME",
    "MEMORY_RECALL_CAPABILITY_NAME",
    "MEMORY_RECALL_CONTRACT_DIGEST",
    "MODEL_INFERENCE_COMPOSITE_SINGLE_HOP_EXECUTION_PROFILE",
    "MODEL_INFER_CAPABILITY_NAME",
    "MODEL_INFER_PROVIDER_ID",
    "MODEL_PROVIDER_PLUGIN_ID",
    "MemoryActiveGenerationPinResolverReference",
    "MemoryLimitsProfile",
    "MemoryPolicyProfile",
    "MemoryCorpusUnavailable",
    "ModelInferenceDownstreamProviderRequirementDescriptor",
    "Path",
    "Thread",
    "UUID",
    "_BOUNDED_LIMITS_ID",
    "_CertifiedUnpinnedMemoryObserveParticipant",
    "_MemoryActiveGenerationPinState",
    "_MemoryActiveGenerationPinUnavailable",
    "_MemoryObservePrebindingPlan",
    "_MemoryObservePrebindingSelection",
    "_MemoryProfileScopedCallerUnavailable",
    "_MemoryRecallPrebindingPlan",
    "_MemoryRecallPrebindingSelection",
    "_MemoryRecallProfilePlanAdmissionLease",
    "_PERSISTENCE_ADMITTED_POLICY_ID",
    "_admit_memory_observe_profile_plan",
    "_admit_memory_observe_profile_participant",
    "_admit_memory_recall_profile_plan",
    "_admit_memory_recall_profile_participant",
    "_begin_memory_observe_profile_caller_construction",
    "_begin_memory_recall_profile_caller_construction",
    "_begin_profile_recall",
    "_build_dependency_fixture",
    "_dependent_selections",
    "_prepare_agent_run_memory_aware_outer_prebinding",
    "_profile_recall_selections",
    "_read_prepared_memory_profile_active_generation_pin_database",
    "_resolve_profile_scoped_model_embedding_operation_binding",
    "active_generation_binding_resolution",
    "active_generation_participant_materialization",
    "active_generation_plan_admission",
    "active_generation_profile_participant_admission",
    "asyncio",
    "install_enable_activate_plugin",
    "load_plugin_runtime_providers",
    "MemoryOperationPlanError",
    "memory_plan_currentness",
    "memory_plan_preparation",
    "mount_plugin_runtime",
    "patch",
    "pin_fixtures",
    "plan_fixtures",
    "profile_fixtures",
    "replace",
    "tempfile",
    "uuid4",
)


def _begin_profile_recall(
    fixture: profile_fixtures._Fixture,
    selections: tuple[_MemoryRecallPrebindingSelection, ...],
) -> _MemoryRecallProfilePlanAdmissionLease:
    claim = _begin_memory_recall_profile_caller_construction(
        outer_prebinding=fixture.outer_prebinding,
        selections=selections,
    )
    return claim._begin_plan_admission(selections=selections)
