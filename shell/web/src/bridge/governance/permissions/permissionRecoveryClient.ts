import type { TrustedRouteClient } from "../../transport/trustedRouteClient";
import {
  type PermissionRecoveryResponse,
  parsePermissionRecoveryResponse,
} from "../../../contracts/governance/permissions/permissionRecovery";

const SYSTEM_GATE_RECOVERY_PATH = "/api/v1/permission-recovery/system-gate";

export interface PermissionRecoveryOperations {
  recoverPermissionGate(options?: {
    signal?: AbortSignal;
  }): Promise<PermissionRecoveryResponse>;
}

export function createPermissionRecoveryOperations(
  client: TrustedRouteClient,
): PermissionRecoveryOperations {
  return Object.freeze({
    async recoverPermissionGate(options: { signal?: AbortSignal } = {}) {
      const responseJson = await client.postWithoutBody(SYSTEM_GATE_RECOVERY_PATH, {
        signal: options.signal,
      });
      return parsePermissionRecoveryResponse(responseJson);
    },
  });
}
