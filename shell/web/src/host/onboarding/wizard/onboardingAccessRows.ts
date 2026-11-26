import type {
  RelevanceAuthorizationRoute,
  RelevanceMaintenanceAuthorizationRoute,
} from "../../../contracts/relevance/relevanceAuthorizations";

export type OnboardingAccessRow = { kind: "profile"; key: "profile"; allowed: boolean }
  | { kind: "query"; key: string; allowed: boolean; route: RelevanceAuthorizationRoute }
  | { kind: "embedding"; key: string; allowed: boolean; route: RelevanceMaintenanceAuthorizationRoute; sources: readonly string[] }
  | { kind: "index"; key: string; allowed: boolean; route: RelevanceMaintenanceAuthorizationRoute; prerequisite?: string };

function embeddingKey(route: RelevanceMaintenanceAuthorizationRoute) {
  const permission = route.embeddingPermission;
  if (permission) {
    return ["embedding", permission.callerPluginId, permission.authorityScopeDigest, permission.bindingDigest].join("/");
  }
  // A prepared indexing scope includes the verified embedding binding even
  // when the model was allowed in another session.
  if (route.state !== "unavailable" && route.embeddingBindingDigest && route.embeddingRecipientId) {
    return ["binding", route.embeddingRecipientId, route.embeddingBindingDigest].join("/");
  }
}

export function onboardingAccessRows(
  profileReady: boolean, queries: readonly RelevanceAuthorizationRoute[], indexing: readonly RelevanceMaintenanceAuthorizationRoute[],
): OnboardingAccessRow[] {
  const decisions: OnboardingAccessRow[] = [{ kind: "profile", key: "profile", allowed: profileReady }];
  for (const route of queries) {
    if (route.state === "not_declared" || route.state === "not_participating") continue;
    decisions.push({ kind: "query", key: `query/${route.sourcePluginId}`, allowed: route.state === "authorized", route });
  }
  const models = new Map<string, RelevanceMaintenanceAuthorizationRoute[]>();
  for (const route of indexing) {
    const key = embeddingKey(route);
    if (key) {
      const group = models.get(key);
      if (group) group.push(route);
      else models.set(key, [route]);
    }
  }
  for (const [key, group] of models) {
    const route = group[0]!;
    decisions.push({ kind: "embedding", key, route, allowed: !route.embeddingPermission, sources: group.map(item => item.sourcePluginId) });
  }
  for (const route of indexing) {
    decisions.push({ kind: "index", key: `index/${route.sourcePluginId}`, allowed: route.state === "authorized",
      route, prerequisite: route.embeddingPermission ? embeddingKey(route) : undefined });
  }
  return decisions;
}
