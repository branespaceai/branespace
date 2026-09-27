import {
  SPATIAL_RELEVANCE_RECORD_NEIGHBORHOOD_SCHEMA_ID,
  type SpatialRelevanceSourceDiagnostic,
} from "../../../contracts/relevance/spatial";
import type { SpatialViewProjection } from "./projection";

type NoticeKind = "permission" | "indexing" | "index_attention" | "incomplete" | "unavailable" | "not_included";

/** Only current source observations may explain the conversation's coverage. */
export function semanticSourceNotice(
  projection: SpatialViewProjection,
  sourceName?: (pluginId: string) => string | undefined,
  showGenericNotice?: (identity: string) => boolean,
): { message: string; permissions: boolean; indexing: boolean } {
  const current = projection.domainRecordNeighborhood;
  const isCurrent = current?.schemaId === SPATIAL_RELEVANCE_RECORD_NEIGHBORHOOD_SCHEMA_ID &&
    (projection.domainRecordFreshness === "current" || projection.domainRecordFreshness === "unavailable") &&
    projection.domainRecordRelevanceState === current.federationState;
  // Chrome may preserve an already announced generic failure during retry.
  // Stale diagnostics never establish a new cause or revive a specific action.
  const retainedRefresh = showGenericNotice !== undefined &&
    current?.schemaId === SPATIAL_RELEVANCE_RECORD_NEIGHBORHOOD_SCHEMA_ID &&
    projection.domainRecordFreshness === "refreshing" &&
    projection.domainRecordRelevanceState === current.federationState;
  const observations = isCurrent || retainedRefresh ? current.sourceDiagnostics ?? [] : [];
  if ((isCurrent || retainedRefresh) && current.federationState === "partial" && observations.length === 0) {
    const visible = showGenericNotice?.("canonical-records") ?? true;
    return { message: visible ? "Some related records could not be checked." : "", permissions: false, indexing: visible };
  }
  const groups = new Map<NoticeKind, string[]>();
  for (const observation of observations) {
    const kind = noticeKind(observation);
    if (retainedRefresh && kind !== "unavailable") continue;
    if (kind === "unavailable" && showGenericNotice?.(`source:${observation.sourcePluginId}`) === false) continue;
    const sources = groups.get(kind) ?? [];
    if (!sources.includes(observation.sourcePluginId)) sources.push(observation.sourcePluginId);
    groups.set(kind, sources);
  }
  const messages: string[] = [];
  for (const [kind, sources] of groups) {
    const label = sourceLabels(sources, sourceName);
    const plural = sources.length > 1;
    switch (kind) {
      case "permission": messages.push(`Permission to search ${label} could not be confirmed.`); break;
      case "indexing": messages.push(`${label} ${plural ? "are" : "is"} still being indexed.`); break;
      case "index_attention": messages.push(`Indexing needs attention for ${label}.`); break;
      case "incomplete": messages.push(`Some related items from ${label} may be missing.`); break;
      case "unavailable": messages.push(`Related items from ${label} could not be checked.`); break;
      case "not_included": messages.push(`${label} ${plural ? "are" : "is"} not included in related items.`); break;
    }
  }
  return {
    message: messages.join(" "),
    permissions: groups.has("permission"),
    indexing: [...groups.keys()].some(kind => kind !== "permission"),
  };
}

function noticeKind(observation: SpatialRelevanceSourceDiagnostic): NoticeKind {
  if (observation.state === "not_participating") return "not_included";
  if (observation.state === "incomplete") {
    if (observation.providerState === "indexing") return "indexing";
    if (observation.providerState === "unavailable") return "unavailable";
    return "incomplete";
  }
  // A code is evidence only for its defined meaning; never infer permission
  // from a substring or turn every failed source into an authorization prompt.
  switch (observation.failureCode) {
    case "relevance.scoped_grant_unavailable":
    case "relevance.invocation.grant_no_longer_current":
    case "relevance.readiness.grant_no_longer_current": return "permission";
    case "relevance.indexing_pending": return "indexing";
    case "relevance.indexing_needs_attention":
    case "relevance.ranking_unavailable": return "index_attention";
    default: return "unavailable";
  }
}

function sourceLabels(ids: readonly string[], sourceName?: (id: string) => string | undefined): string {
  const names = ids.flatMap(id => {
    const name = sourceName?.(id)?.trim();
    return name && name !== id ? [name] : [];
  }).slice(0, 3);
  const remaining = ids.length - names.length;
  if (remaining > 0) names.push(`${remaining} ${names.length > 0 ? "other " : ""}${remaining === 1 ? "source" : "sources"}`);
  return names.length <= 2 ? names.join(" and ") : `${names.slice(0, -1).join(", ")} and ${names.at(-1)}`;
}
