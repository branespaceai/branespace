import type {
  AgentRunAuthorityGrantKind,
  AgentSessionLiveActivity,
  AgentSessionView,
  ModelOnlyRunAuthority,
} from "../../../../contracts/agents/agentic";
import type {
  FunctionToolGrantReview,
  FunctionToolGrantRole,
} from "../../../../contracts/functionTools/functionToolGrants";
import type { FunctionToolProfile } from "../../../../contracts/functionTools/functionTools";
import type {
  SpatialProviderBody,
  SpatialProviderRole,
  SpatialToolActivityFact,
  SpatialTurnFact,
} from "../../../../contracts/relevance/spatial";

const MAX_TURN_FACTS = 64;
const MAX_TOOL_ACTIVITY_FACTS = 32;
const MAX_PROVIDER_BODIES = 8;

/**
 * Reduces the rendered session to the canonical turn facts the spatial scene
 * may present. Live tool activity is the browser's own disposable projection
 * and is passed as observations only: kind, tool name and time.
 */
export function spatialTurnFacts(
  view: AgentSessionView | undefined,
  liveActivity: (turnId: string) => AgentSessionLiveActivity | undefined,
  awaitingApproval: boolean,
): readonly SpatialTurnFact[] {
  if (view === undefined) return [];
  return view.turns.slice(-MAX_TURN_FACTS).map((turn) => {
    const active =
      turn.state === "queued" ||
      turn.state === "running" ||
      turn.state === "cancellation_requested";
    const toolActivity: SpatialToolActivityFact[] = [];
    for (const item of liveActivity(turn.turnId)?.items ?? []) {
      const kind = toolActivityKind(item.kind);
      if (kind === undefined) continue;
      toolActivity.push({ kind, toolName: item.toolName, timestamp: item.timestamp });
    }
    return {
      turnId: turn.turnId,
      state: turn.state,
      submittedMessageBraneId: turn.submittedMessageId,
      outputMessageBraneId: turn.outputMessageId,
      modelProviderId: turn.selection.modelProviderId,
      modelProviderPluginId: turn.selection.modelProviderPluginId,
      modelId: turn.selection.modelId,
      createdAt: turn.createdAt,
      startedAt: turn.startedAt,
      terminalAt: turn.terminalAt,
      attachmentCount: turn.attachments.length,
      outputArtifactCount: turn.outputArtifacts.length,
      acquiredArtifactCount: turn.acquiredArtifacts?.length ?? 0,
      providerFailureCode: turn.providerFailureCode,
      toolActivity: toolActivity.slice(-MAX_TOOL_ACTIVITY_FACTS),
      awaitingApproval: active && awaitingApproval,
    };
  });
}

function toolActivityKind(kind: string): SpatialToolActivityFact["kind"] | undefined {
  switch (kind) {
    case "tool_started":
      return "started";
    case "tool_progress":
      return "progress";
    case "tool_completed":
      return "completed";
    case "tool_failed":
      return "failed";
    default:
      return undefined;
  }
}

/**
 * Every provider the current Profile binds, with the data-egress class and
 * grant state Core reported for it. Sequential profiles report them through
 * the run authority inspection; Tool Profiles through the grant review the
 * composer already holds, joined with the saved profile's provider identity.
 * A grant without provider facts contributes nothing rather than a guess.
 */
export function spatialProviderBodies(
  authority: ModelOnlyRunAuthority | undefined,
  toolProfile?: FunctionToolProfile,
  grantReview?: FunctionToolGrantReview,
): readonly SpatialProviderBody[] {
  const bodies: SpatialProviderBody[] = [];
  const seen = new Set<string>();
  const push = (body: SpatialProviderBody): void => {
    const key = `${body.role}\0${body.providerId}\0${body.modelId}`;
    if (seen.has(key) || bodies.length >= MAX_PROVIDER_BODIES) return;
    seen.add(key);
    bodies.push(body);
  };
  if (authority !== undefined) {
    const leaf = authority.requiredGrants.find((grant) => grant.kind === "leaf_model");
    push({
      role: "leaf_model",
      providerId: authority.modelProviderId,
      providerPluginId: authority.modelProviderPluginId,
      modelId: authority.modelId,
      providerClass: authority.providerClass,
      dataEgressClass: authority.dataEgressClass,
      connectionTypeId: authority.connectionTypeId ?? null,
      grantState: leaf?.state ?? authority.state,
    });
    for (const grant of authority.requiredGrants) {
      if (!("providerId" in grant)) continue;
      const role = grantRole(grant.kind);
      if (role === undefined || role === "leaf_model") continue;
      push({
        role,
        providerId: grant.providerId,
        providerPluginId: grant.providerPluginId,
        modelId: grant.modelId,
        providerClass: grant.providerClass,
        dataEgressClass: grant.dataEgressClass,
        connectionTypeId: grant.connectionTypeId ?? null,
        grantState: grant.state,
      });
    }
  }
  // The review is only evidence for the exact saved profile it examined.
  if (
    toolProfile !== undefined &&
    grantReview !== undefined &&
    grantReview.presetId === toolProfile.presetId &&
    grantReview.presetRevision === toolProfile.revision
  ) {
    for (const requirement of grantReview.requirements) {
      const identity = toolProviderIdentity(toolProfile, requirement.role);
      if (identity === undefined) continue;
      push({
        ...identity,
        providerClass: null,
        dataEgressClass: requirement.dataEgressClass,
        connectionTypeId: null,
        grantState: requirement.grantStatus === "historical" ? "missing" : requirement.grantStatus,
      });
    }
  }
  return bodies;
}

function grantRole(kind: AgentRunAuthorityGrantKind): SpatialProviderRole | undefined {
  switch (kind) {
    case "leaf_model":
      return "leaf_model";
    case "memory_embedding":
      return "memory_embedding";
    case "image_generation":
      return "image_generation";
    case "web_search":
      return "web_search";
    default:
      return undefined;
  }
}

type SpatialProviderIdentity = Pick<
  SpatialProviderBody,
  "role" | "providerId" | "providerPluginId" | "modelId"
>;

/**
 * The saved profile names the provider behind each model-facing review role.
 * Memory providers carry no model identity on the profile and tool bindings
 * are destinations rather than providers, so those roles contribute no body.
 */
function toolProviderIdentity(
  profile: FunctionToolProfile,
  role: FunctionToolGrantRole,
): SpatialProviderIdentity | undefined {
  switch (role) {
    case "model_tools":
      return {
        role: "leaf_model",
        providerId: profile.modelProviderId,
        providerPluginId: profile.modelProviderPluginId,
        modelId: profile.modelId,
      };
    case "native_web_search":
      return optionalIdentity(
        "web_search",
        profile.webSearchProviderId,
        profile.webSearchProviderPluginId,
        profile.webSearchModelId,
      );
    case "native_image_generation":
      return optionalIdentity(
        "image_generation",
        profile.imageGenerationProviderId,
        profile.imageGenerationProviderPluginId,
        profile.imageGenerationModelId,
      );
    default:
      return undefined;
  }
}

function optionalIdentity(
  role: SpatialProviderRole,
  providerId: string | null,
  providerPluginId: string | null,
  modelId: string | null,
): SpatialProviderIdentity | undefined {
  return providerId === null || providerPluginId === null || modelId === null
    ? undefined
    : { role, providerId, providerPluginId, modelId };
}
