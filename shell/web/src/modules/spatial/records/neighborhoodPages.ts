import {
  SPATIAL_LOCAL_LEXICAL_RECORD_V2_PROVIDER_ID,
  SPATIAL_RELEVANCE_RECORD_NEIGHBORHOOD_SCHEMA_ID,
  type SpatialSemanticFocus,
  type SpatialSemanticItem,
  type SpatialSemanticNeighborhood,
  type SpatialSemanticRecordNeighborhood,
  type SpatialSemanticRecordNeighborhoodV2,
  type SpatialSemanticRecordNode
} from "../../../contracts/relevance/spatial";
import { compareOpaqueSpatialIds } from "../scene/geometry/spatialIdentityOrder";

export function domainRecordTargetIdentity(
  recordTypeId: string,
  recordId: string,
  revision: number,
): string {
  return `domain-record:${recordTypeId}:${recordId}:${revision}`;
}

export function domainRecordProjectionIdentity(
  projection: SpatialSemanticRecordNeighborhood | null,
): string {
  if (projection === null) return "";
  if (
    projection.schemaId === SPATIAL_RELEVANCE_RECORD_NEIGHBORHOOD_SCHEMA_ID
  ) {
    return projection.projectionIdentity;
  }
  return `${projection.conversationWatermark}:${projection.domainRecordCorpusWatermark}`;
}

export function domainRecordPresentationAnchor(
  focus: SpatialSemanticFocus,
  neighborhood: SpatialSemanticNeighborhood | null,
  items: readonly SpatialSemanticItem[],
): string | undefined {
  // Prefer the canonical conversation anchor so an independently completed
  // message ranking cannot change this record query's identity.
  const exactItem = [...items].reverse().find((item) =>
    item.braneId !== undefined &&
    item.target?.sessionId === focus.sessionId &&
    (focus.turnId === undefined || item.target.turnId === focus.turnId)
  );
  if (exactItem !== undefined) return exactItem.braneId;
  const eligibleFocusNodes = (neighborhood?.nodes ?? [])
    .filter((node) =>
      node.isFocus &&
      node.sessionId === focus.sessionId
    )
    .sort((left, right) =>
      right.sourceEventSequence - left.sourceEventSequence ||
      compareOpaqueSpatialIds(left.braneId, right.braneId)
    );
  const exactFocusNode = focus.turnId === undefined
    ? undefined
    : eligibleFocusNodes.find((node) => node.turnId === focus.turnId);
  if (exactFocusNode !== undefined) return exactFocusNode.braneId;
  if (eligibleFocusNodes[0] !== undefined) return eligibleFocusNodes[0].braneId;

  return undefined;
}

export function discardDomainRecordContinuation(
  projection: SpatialSemanticRecordNeighborhoodV2,
): SpatialSemanticRecordNeighborhoodV2 {
  return projection.nextCursor === null
    ? projection
    : { ...projection, nextCursor: null };
}

export function mergeDomainRecordNeighborhoodPages(
  current: SpatialSemanticRecordNeighborhoodV2,
  incoming: SpatialSemanticRecordNeighborhoodV2,
): SpatialSemanticRecordNeighborhoodV2 {
  if (
    current.nextCursor === null ||
    current.state !== "ready" ||
    incoming.state !== "ready" ||
    incoming.focusSessionId !== current.focusSessionId ||
    incoming.focusTurnId !== current.focusTurnId ||
    incoming.conversationWatermark !== current.conversationWatermark ||
    incoming.domainRecordCorpusWatermark !==
      current.domainRecordCorpusWatermark ||
    incoming.providerId !== SPATIAL_LOCAL_LEXICAL_RECORD_V2_PROVIDER_ID ||
    incoming.providerId !== current.providerId ||
    incoming.providerPluginId !== current.providerPluginId ||
    incoming.providerCapabilityName !== current.providerCapabilityName ||
    incoming.candidateSnapshotTruncated !==
      current.candidateSnapshotTruncated ||
    current.edges.length === 0 ||
    incoming.edges.length === 0 ||
    incoming.edges[0]?.rank !== current.edges.at(-1)!.rank + 1 ||
    current.edges.length + incoming.edges.length > 256 ||
    (incoming.nextCursor !== null &&
      incoming.nextCursor === current.nextCursor)
  ) {
    throw new TypeError("Semantic record continuation page is inconsistent.");
  }

  const records = [...current.records];
  const recordKeys = new Set(current.records.map(domainRecordNodeKey));
  for (const record of incoming.records) {
    const key = domainRecordNodeKey(record);
    if (recordKeys.has(key)) {
      throw new TypeError("Semantic record continuation target is duplicated.");
    }
    recordKeys.add(key);
    records.push(record);
  }

  const edgeTargets = new Set(current.edges.map(domainRecordEdgeTargetKey));
  for (const edge of incoming.edges) {
    const key = domainRecordEdgeTargetKey(edge);
    if (edgeTargets.has(key)) {
      throw new TypeError("Semantic record continuation edge is duplicated.");
    }
    edgeTargets.add(key);
  }

  return {
    ...current,
    nextCursor: incoming.nextCursor,
    records,
    edges: [...current.edges, ...incoming.edges],
  };
}

export function domainRecordNodeKey(node: SpatialSemanticRecordNode): string {
  return `${node.recordTypeId}\0${node.recordId}\0${node.revision}`;
}

export function domainRecordEdgeTargetKey(
  edge: SpatialSemanticRecordNeighborhood["edges"][number],
): string {
  return `${edge.targetRecordTypeId}\0${edge.targetRecordId}\0${edge.targetRevision}`;
}
