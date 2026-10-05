import type { TrustedRouteClient } from "../transport/trustedRouteClient";

export const RUNTIME_RESTART_UNAVAILABLE = "runtime.restart_unavailable";

/** Kept outside ordinary command facades: only a confirmed host UI uses this. */
export function createRuntimeRestartRequest(client: TrustedRouteClient, generationId: string | undefined) {
  return async (signal?: AbortSignal): Promise<void> => {
    if (!generationId) throw new Error("Managed restart is unavailable.");
    const response = await client.post("/api/v1/shell/runtime/restart", {
      body: { expected_generation_id: generationId, confirmed: true },
      signal, acceptedStatuses: [202], maxResponseBytes: 512,
      errorDetails: { 503: [RUNTIME_RESTART_UNAVAILABLE] },
    });
    if (typeof response !== "object" || response === null || Array.isArray(response) ||
      Object.keys(response).length !== 2 ||
      !("state" in response) || response.state !== "restarting" ||
      !("generation_id" in response) || response.generation_id !== generationId) {
      throw new Error("Restart response could not be verified.");
    }
  };
}
