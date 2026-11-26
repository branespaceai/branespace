/** Current owner facts only; inspecting never updates settings or permissions. */
export type UpdateSetupOwnerKind = "plugin_settings" | "connection" | "basic_profile" | "agent_profile" | "routing_profile" | "semantic_indexing" | "conversation_relevance";
export type UpdateSetupState = "ready" | "settings_review" | "connection_review" | "profile_review" | "permissions" | "unavailable";
export interface UpdateSetupTarget {
  readonly kind: UpdateSetupOwnerKind;
  readonly pluginId: string | null;
  readonly connectionId: string | null;
  readonly connectionTypeId: string | null;
  readonly profileId: string | null;
  readonly profileRevision: string | null;
  readonly family: string | null;
  readonly sourcePluginId: string | null;
  readonly focusSessionId: string | null;
  readonly focusTurnId: string | null;
}
export interface UpdateSetupItem {
  readonly ownerKind: UpdateSetupOwnerKind;
  readonly ownerId: string;
  readonly displayName: string;
  readonly state: UpdateSetupState;
  readonly reasonCodes: readonly string[];
  readonly dependencyPluginIds: readonly string[];
  readonly target: UpdateSetupTarget;
}
export interface UpdateSetupSnapshot {
  readonly complete: boolean;
  readonly checkedOwnerCount: number;
  readonly items: readonly UpdateSetupItem[];
}
export interface UpdateSetupContext {
  readonly updatedPluginIds?: readonly string[];
  readonly affectedProfileIds?: readonly string[];
  readonly computerAllowance?: number;
  readonly delegationLifetimeSeconds?: number;
  readonly focus?: { readonly sessionId: string; readonly turnId?: string };
}
export interface UpdatePermissionRequirement {
  readonly key: string;
  readonly label: string;
  readonly capabilityName: string;
  readonly callerPluginId: string;
  readonly recipient: string;
  readonly dataEgressClass: string | null;
  readonly riskClass: string;
  readonly effectClass: string | null;
  readonly disclosures: readonly string[];
  readonly authorityScopeDigest: string;
  readonly grantStatus: "missing" | "active" | "revoked";
}
export interface ReviewedRoutingDestination {
  readonly family: string;
  readonly profileId: string;
  readonly profileRevision: string;
}
export interface RenewedDestination {
  readonly profileId: string;
  readonly previousRevision: string;
  readonly revision: string;
}
export interface UpdatePermissionEntry {
  readonly ownerKey: string;
  readonly ownerKind: UpdateSetupOwnerKind;
  readonly displayName: string;
  readonly state: "eligible" | "ready" | "needs_attention";
  readonly reasonCode: string | null;
  readonly target: UpdateSetupTarget;
  readonly requirements: readonly UpdatePermissionRequirement[];
  readonly routingDestinations?: readonly ReviewedRoutingDestination[];
}
export interface UpdatePermissionReview {
  readonly reviewId: string;
  readonly expiresInSeconds: number;
  readonly entries: readonly UpdatePermissionEntry[];
  readonly setupComplete?: boolean;
}
export interface UpdatePermissionOperations {
  review(options: UpdateSetupContext & { readonly signal?: AbortSignal }): Promise<UpdatePermissionReview>;
  authorize(options: { readonly reviewId: string; readonly ownerKey: string; readonly idempotencyKey: string;
    readonly renewedDestinations?: readonly RenewedDestination[]; readonly signal?: AbortSignal }): Promise<{
    readonly ownerKey: string;
    readonly state: "authorized" | "already_active";
  }>;
}
/** A lost command response is never permission to repeat the command. */
export class UpdatePermissionAuthorizationError extends Error {
  constructor(readonly disposition: "rejected" | "unknown") {
    super(disposition === "rejected" ? "The permission review changed or expired." : "The permission result could not be confirmed.");
    this.name = "UpdatePermissionAuthorizationError";
  }
}
export interface UpdateSetupOperations {
  inspectUpdateSetup(options?: UpdateSetupContext & { readonly signal?: AbortSignal }): Promise<UpdateSetupSnapshot>;
  readonly permissions?: UpdatePermissionOperations;
}
