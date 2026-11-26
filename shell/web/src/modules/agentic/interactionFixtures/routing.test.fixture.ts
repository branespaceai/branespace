import { vi } from "vitest";
import type { RoutingConversationOperations, RoutingSubmission } from "../../../contracts/routing/routingRuns";
import type { RoutingProfile, RoutingProfileReadiness, RoutingProfileReview } from "../../../contracts/routing/routingProfiles";
import { completedSessionTurn, completedSubmission, SESSION_ID } from "./sessions.test.fixture";

export const profile: RoutingProfile = {
  family: "profile.routing.preset.v1", profileId: "router-one", revision: "router-revision", status: "active",
  displayName: "Choose for me", routerProviderId: "router", routerPluginId: "router-plugin",
  routerManifestDigest: "manifest", routerRuntimeArtifactRevision: "artifact", routerSettingsRevision: null,
  candidates: [{ alias: "general", family: "agent.run.composition_preset.model_only.v1", presetId: "basic", presetRevision: "revision", description: "General tasks" }],
  fallbackAlias: null, createdAt: "2026-10-01T00:00:00Z", updatedAt: "2026-10-01T00:00:00Z", deletedAt: null,
};
export const review: RoutingProfileReview = { profile, reviewId: "review", expiresInSeconds: 60,
  requirements: [{ role: "routing_disclosure", callerPluginId: "conversations", capabilityName: "profile.route", riskClass: "high",
    authorityScopeSchemaId: "scope", authorityScopeDigest: "digest", grantStatus: "active", grantRevision: 1, destination: "router", dataEgressClass: "local" }],
  destinations: [{ ...profile.candidates[0]!, displayName: "General", state: "current", reason: null, permissionReviewPath: "profiles" }],
};
export function receipt(state: RoutingSubmission["state"]): RoutingSubmission {
  return { attemptId: "attempt", sessionId: SESSION_ID, routerProfileId: profile.profileId, routerProfileRevision: profile.revision,
    revision: 1, state, reasonCode: null, selectedTarget: state === "submitted" ? profile.candidates[0]! : null,
    routerInvocationId: "router-invocation", classifierInvocationId: null,
    submission: state === "submitted" ? { turn: completedSessionTurn(["Please help"], completedSubmission()), duplicate: false } : null };
}
export function routing() {
  return {
    profiles: {
      listProfiles: vi.fn(async () => ({ profiles: [profile], limit: 100, returnedCount: 1, nextAfterProfileId: null })),
      inspectProfile: vi.fn(), createProfile: vi.fn(), replaceProfile: vi.fn(), deleteProfile: vi.fn(), listChoices: vi.fn(),
      inspectReadiness: vi.fn(async (): Promise<RoutingProfileReadiness> => ({ state: "available", affectedDestinations: [] })),
      review: vi.fn(async () => review), authorize: vi.fn(),
    },
    submit: vi.fn<RoutingConversationOperations["submit"]>(async () => receipt("submitted")),
    recover: vi.fn<RoutingConversationOperations["recover"]>(async () => null),
    cancel: vi.fn<RoutingConversationOperations["cancel"]>(async () => receipt("cancelled")),
    inspectTurn: vi.fn<RoutingConversationOperations["inspectTurn"]>(async () => receipt("submitted")), acknowledgeUnknown: vi.fn(), clear: vi.fn(),
  } satisfies RoutingConversationOperations;
}
