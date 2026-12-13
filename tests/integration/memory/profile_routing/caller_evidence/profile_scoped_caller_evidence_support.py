from __future__ import annotations

import ast
import asyncio
import copy
import json
import pickle
import tempfile
from dataclasses import replace
from pathlib import Path
from threading import Barrier, Thread
from unittest.mock import patch

import branespace.app.services.memory.operation_authority.caller_operations as caller_operations
import branespace.app.services.memory.operation_authority.caller_owners as caller_owners
from branespace.app.services.agents.runs.memory_aware.bindings import (
    _AgentRunMemoryAwareOuterPrebinding,
)
from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    MountedPluginRuntime,
    mount_plugin_runtime,
)
from branespace.app.services.memory.operation_authority.caller_evidence import (
    _MemoryProfileScopedCallerUnavailable,
)
from branespace.app.services.memory.operation_authority.caller_operations import (
    _begin_memory_observe_profile_caller_construction,
    _begin_memory_recall_profile_caller_construction,
    _finalize_memory_profile_scoped_callers,
    _finalize_memory_recall_profile_caller,
)
from branespace.app.services.memory.operation_authority.caller_owners import (
    _FinalizedMemoryObserveCallerSeal,
    _FinalizedMemoryRecallCallerSeal,
    _MemoryObserveProfileCallerConstructionClaim,
    _MemoryObserveProfilePlanAdmissionLease,
    _MemoryRecallProfileCallerConstructionClaim,
    _MemoryRecallProfilePlanAdmissionLease,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryRecallPrebindingSelection,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObservePlan,
    PreparedMemoryRecallPlan,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_authority import (
    AgentRunMemoryAwareAuthorityScope,
)
from branespace.kernel.domain.agents.memory_aware.memory_aware_bindings import (
    AgentRunMemoryAwareBinding,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
)
from tests.support.memory.operations.operation_plans import (
    _write_json,
)
from tests.support.memory.profiles.profile_scoped_callers import (
    _AGENT_PLUGIN_ID,
    _AGENT_PROVIDER_ID,
    _admit_observe,
    _admit_recall,
    _begin_observe,
    _begin_recall,
    _build_fixture,
    _new_outer_prebinding,
    _observe_begin_arguments,
    _outer_binding,
    _recall_begin_arguments,
    _total_memory_provider_calls,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

_OTHER_REQUIREMENT_DIGEST = "sha256:" + ("d" * 64)
_UNAVAILABLE = "Memory profile-scoped caller unavailable."

PROFILE_SCOPED_CALLER_SOURCE_PATHS = tuple(
    PROJECT_ROOT / "branespace" / "app" / "services" / "memory" / "operation_authority" / filename
    for filename in (
        "caller_evidence.py",
        "caller_operations.py",
        "caller_owners.py",
    )
)


__all__ = (
    "ActivatedPluginManifestDigest",
    "AgentRunMemoryAwareAuthorityScope",
    "AgentRunMemoryAwareBinding",
    "Barrier",
    "MEMORY_OBSERVE_CAPABILITY_NAME",
    "MEMORY_RECALL_CAPABILITY_NAME",
    "MODEL_INFER_CAPABILITY_NAME",
    "MemoryProfileScopedCallerEvidenceSupport",
    "MountedPluginRuntime",
    "PROFILE_SCOPED_CALLER_SOURCE_PATHS",
    "Path",
    "PreparedMemoryObservePlan",
    "PreparedMemoryRecallPlan",
    "Thread",
    "_AGENT_PLUGIN_ID",
    "_AGENT_PROVIDER_ID",
    "_AgentRunMemoryAwareOuterPrebinding",
    "_FinalizedMemoryObserveCallerSeal",
    "_FinalizedMemoryRecallCallerSeal",
    "_MemoryObserveProfileCallerConstructionClaim",
    "_MemoryObserveProfilePlanAdmissionLease",
    "_MemoryProfileScopedCallerUnavailable",
    "_MemoryRecallPrebindingSelection",
    "_MemoryRecallProfileCallerConstructionClaim",
    "_MemoryRecallProfilePlanAdmissionLease",
    "_OTHER_REQUIREMENT_DIGEST",
    "_UNAVAILABLE",
    "_admit_observe",
    "_admit_recall",
    "_begin_memory_observe_profile_caller_construction",
    "_begin_memory_recall_profile_caller_construction",
    "_begin_observe",
    "_begin_recall",
    "_finalize_memory_profile_scoped_callers",
    "_finalize_memory_recall_profile_caller",
    "_new_outer_prebinding",
    "_observe_begin_arguments",
    "_outer_binding",
    "_recall_begin_arguments",
    "_total_memory_provider_calls",
    "_write_json",
    "ast",
    "copy",
    "json",
    "mount_plugin_runtime",
    "patch",
    "pickle",
    "caller_operations",
    "caller_owners",
    "replace",
)


class MemoryProfileScopedCallerEvidenceSupport:
    @classmethod
    def setUpClass(cls) -> None:
        cls._temporary_directory = tempfile.TemporaryDirectory()
        cls.fixture = _build_fixture(Path(cls._temporary_directory.name))

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            asyncio.run(cls.fixture.mounted_runtime.stop())
        finally:
            cls._temporary_directory.cleanup()
