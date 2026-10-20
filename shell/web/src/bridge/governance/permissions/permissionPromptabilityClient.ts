import type { TrustedRouteClient } from "../../transport/trustedRouteClient";
import {
  type PermissionPromptabilityResponse,
  parsePermissionPromptabilityResponse,
} from "../../../contracts/governance/permissions/permissionPromptability";

export interface PermissionPromptabilityOperations {
  fetchPermissionPromptability(options?: {
    signal?: AbortSignal;
  }): Promise<PermissionPromptabilityResponse>;
}

export function createPermissionPromptabilityOperations(
  client: TrustedRouteClient,
): PermissionPromptabilityOperations {
  return Object.freeze({
    async fetchPermissionPromptability(
      options: { signal?: AbortSignal } = {},
    ) {
      const responseJson = await client.get(
        "/api/v1/permission-promptability/system-gate",
        { signal: options.signal },
      );
      return parsePermissionPromptabilityResponse(responseJson);
    },
  });
}
