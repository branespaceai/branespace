export interface RoutingProfileDetailsRequest {
  readonly profileId: string;
  readonly expectedRevision: string;
  readonly repairPluginIds?: readonly string[];
}
export type OpenRoutingProfileDetails = (request: RoutingProfileDetailsRequest) => Promise<"closed" | "cancelled">;
export interface RoutingProfileNavigationRequest {
  readonly id: string;
  readonly target: RoutingProfileDetailsRequest;
}
