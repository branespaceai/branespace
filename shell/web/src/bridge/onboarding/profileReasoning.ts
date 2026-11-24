import { reasoningLevels, type ProfileReasoningOperations, type ProfileReasoningScope, type ReasoningEffort } from "../../contracts/onboarding/onboarding";
import type { TrustedRouteClient } from "../transport/trustedRouteClient";

function route(scope: ProfileReasoningScope): string {
  if (!["model-only", "sequential", "function-tools", "routing"].includes(scope.family) ||
      !/^preset_[a-f0-9]{32}$/.test(scope.profileId) || !/^rev_[a-f0-9]{32}$/.test(scope.revision)) {
    throw new TypeError("Invalid saved profile.");
  }
  return "/api/v1/agent-run-composition-presets/" + scope.profileId + "/reasoning-effort/" + scope.family;
}

function preference(value: unknown): ReasoningEffort | null {
  if (!value || typeof value !== "object" || !("effort" in value) || Object.keys(value).length !== 1) {
    throw new TypeError("Invalid reasoning preference.");
  }
  const effort = value.effort;
  if (effort === null) return null;
  const level = reasoningLevels.find(item => item === effort);
  if (!level) throw new TypeError("Invalid reasoning effort.");
  return level;
}

export function profileReasoningOperations(client: TrustedRouteClient): ProfileReasoningOperations {
  return {
    async read(scope, signal) {
      return preference(await client.get(route(scope) + "?revision=" + scope.revision, { signal, maxResponseBytes: 1024 }));
    },
    async save(scope, expected, effort, signal) {
      return preference(await client.put(route(scope), { signal, maxResponseBytes: 1024,
        body: { expected_revision: scope.revision, expected_effort: expected, effort } }));
    },
  };
}
