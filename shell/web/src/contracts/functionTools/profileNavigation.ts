/** Disposable navigation intent; it supplies no permission or invocation authority. */
export interface FunctionToolProfileDetailsRequest {
  readonly presetId: string;
  readonly expectedRevision: string;
  readonly computerAllowance: number;
  readonly delegationLifetimeSeconds: number;
  readonly mode?: "tools" | "file-input";
  readonly catalogTarget?: { readonly sourceId: string; readonly connectionId: string };
}

/** Closing this exact review lets its origin reread permissions; no grant is implied. */
export type OpenFunctionToolProfileDetails = (
  request: FunctionToolProfileDetailsRequest,
) => Promise<"closed" | "cancelled">;

export interface FunctionToolProfileDetailsNavigationRequest {
  readonly id: number;
  readonly target: FunctionToolProfileDetailsRequest;
}

export type FunctionToolProfileReviewLimits = Pick<
  FunctionToolProfileDetailsRequest,
  "computerAllowance" | "delegationLifetimeSeconds"
>;
