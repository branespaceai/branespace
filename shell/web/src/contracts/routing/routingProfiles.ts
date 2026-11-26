export const ROUTING_PROFILE_FAMILY = "profile.routing.preset.v1";
export type RoutingTargetFamily =
  | "agent.run.composition_preset.model_only.v1"
  | "agent.run.composition_preset.sequential_trusted_host.v5"
  | "agent.run.composition_preset.sequential_function_tools_trusted_host.v1";

export interface RoutingCandidate {
  readonly alias: string;
  readonly family: RoutingTargetFamily;
  readonly presetId: string;
  readonly presetRevision: string;
  readonly description: string;
}

export interface RoutingProfile {
  readonly compactionProviderId?: string | null;
  readonly compactionProviderPluginId?: string | null;
  readonly contextStrategy?: "compact" | "recent";
  readonly recentContextTokens?: number;
  readonly preparationTimeoutSeconds?: number;

  readonly family: typeof ROUTING_PROFILE_FAMILY;
  readonly profileId: string;
  readonly revision: string;
  readonly status: "active" | "deleted";
  readonly displayName: string;
  readonly routerProviderId: string;
  readonly routerPluginId: string;
  readonly routerManifestDigest: string;
  readonly routerRuntimeArtifactRevision: string;
  readonly routerSettingsRevision: string | null;
  readonly candidates: readonly RoutingCandidate[];
  readonly fallbackAlias: string | null;
  readonly createdAt: string;
  readonly updatedAt: string;
  readonly deletedAt: string | null;
}

export interface RoutingProfilePage {
  readonly profiles: readonly RoutingProfile[];
  readonly limit: number;
  readonly returnedCount: number;
  readonly nextAfterProfileId: string | null;
}

export interface RoutingProfileWrite {
  readonly compactionProviderId?: string | null;
  readonly compactionProviderPluginId?: string | null;
  readonly contextStrategy?: "compact" | "recent";
  readonly recentContextTokens?: number;
  readonly preparationTimeoutSeconds?: number;

  readonly displayName: string;
  readonly routerProviderId: string;
  readonly candidates: readonly RoutingCandidate[];
  readonly fallbackAlias: string | null;
  readonly signal?: AbortSignal;
}

export interface RoutingProfileMutation {
  readonly profile: RoutingProfile;
  readonly changed: boolean;
}

export interface RoutingClassifier {
  readonly providerId: string;
  readonly providerPluginId: string;
  readonly modelId: string;
  readonly dataEgressClass: string;
}
export interface RoutingChoices {
  readonly compactionProviders?: readonly { readonly providerId: string; readonly providerPluginId: string }[];
  readonly routers: readonly {
    readonly routerProviderId: string;
    readonly routerPluginId: string;
    readonly displayName: string;
    readonly routerManifestDigest: string;
    readonly routerRuntimeArtifactRevision: string;
    readonly routerSettingsRevision: string | null;
    readonly classifier: RoutingClassifier | null;
  }[];
  readonly destinations: readonly {
    readonly family: RoutingTargetFamily;
    readonly presetId: string;
    readonly presetRevision: string;
    readonly displayName: string;
    readonly modelId: string;
  }[];
}
export interface RoutingProfileReview {
  readonly profile: RoutingProfile;
  readonly reviewId: string;
  readonly expiresInSeconds: number;
  readonly requirements: readonly {
    readonly profileId?: string;
    readonly profileDisplayName?: string;
    readonly role: "routing_disclosure" | "classifier_model" | "context_compaction" | "compaction_summary";
    readonly callerPluginId: string;
    readonly capabilityName: string;
    readonly riskClass: "high";
    readonly authorityScopeSchemaId: string;
    readonly authorityScopeDigest: string;
    readonly grantStatus: "missing" | "active" | "revoked";
    readonly grantRevision: number | null;
    readonly destination: string;
    readonly dataEgressClass: string;
  }[];
  /** Exact configuration currentness only; destination grants remain independent. */
  readonly destinations: readonly {
    readonly alias: string;
    readonly family: RoutingTargetFamily;
    readonly presetId: string;
    readonly presetRevision: string;
    readonly displayName: string;
    readonly state: "current" | "unavailable";
    readonly reason: string | null;
    readonly permissionReviewPath: string;
  }[];
}
export interface RoutingProfileAuthorization {
  readonly profileId: string;
  readonly revision: string;
  readonly authorized: true;
  readonly duplicate: boolean;
}

export type RoutingProfileAvailability = "available" | "needs_permission" | "configuration_changed" | "destination_tools_changed" | "unavailable" | "not_checked";

export interface RoutingProfileReadiness {
  readonly state: RoutingProfileAvailability;
  readonly affectedDestinations: readonly string[];
  readonly repairPluginIds?: readonly string[];
}

type Request = { readonly signal?: AbortSignal };
export interface RoutingProfileOperations {
  listProfiles(options?: Request & { readonly limit?: number; readonly afterProfileId?: string }): Promise<RoutingProfilePage>;
  inspectProfile(options: Request & { readonly profileId: string }): Promise<RoutingProfile>;
  inspectAvailability?(options: Request & { readonly profileId: string; readonly expectedRevision: string }): Promise<RoutingProfileAvailability>;
  inspectReadiness?(options: Request & { readonly profileId: string; readonly expectedRevision: string }): Promise<RoutingProfileReadiness>;
  createProfile(options: RoutingProfileWrite): Promise<RoutingProfileMutation>;
  replaceProfile(options: RoutingProfileWrite & { readonly profileId: string; readonly expectedRevision: string }): Promise<RoutingProfileMutation>;
  deleteProfile(options: Request & { readonly profileId: string; readonly expectedRevision: string }): Promise<RoutingProfileMutation>;
  listChoices(options?: Request): Promise<RoutingChoices>;
  review(options: Request & { readonly profileId: string; readonly expectedRevision: string }): Promise<RoutingProfileReview>;
  authorize(options: Request & { readonly profileId: string; readonly expectedRevision: string; readonly reviewId: string }): Promise<RoutingProfileAuthorization>;
}

export class RoutingProfileReviewError extends Error {
  constructor(readonly reason: "router_changed" | "profile_changed") {
    super(reason === "router_changed"
      ? "The router’s settings or plugin changed. Edit this routing profile and save the current choices, then review its permissions."
      : "This routing profile changed. Reload its saved version before reviewing permissions.");
    this.name = "RoutingProfileReviewError";
  }
}

export class RoutingProfileMutationError extends Error {
  constructor(readonly state: "refused" | "conflict" | "outcome_unknown") {
    super(state === "outcome_unknown" ? "The routing profile change could not be confirmed. Refresh its saved state before continuing." : "The routing profile change was refused. Refresh its saved state before continuing.");
    this.name = "RoutingProfileMutationError";
  }
}
