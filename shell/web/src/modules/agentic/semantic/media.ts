import type {
  AgenticViewOperations,
  AgentSessionTurn,
  AgentSessionView,
  ImportedLocalArtifact,
} from "../../../contracts/agents/agentic";
import {
  MAX_SPATIAL_MESSAGE_FILE_ITEMS,
  MAX_SPATIAL_MESSAGE_MEDIA_BYTES,
  MAX_SPATIAL_MESSAGE_MEDIA_ITEM_BYTES,
  MAX_SPATIAL_MESSAGE_MEDIA_ITEMS,
  type SpatialSemanticFilePreview,
  type SpatialSemanticMedia,
  type SpatialSemanticMediaQuery,
  type SpatialSemanticMessagePresentation,
  type SpatialSemanticNavigationTarget,
  type SpatialSemanticNeighborhood,
  type SpatialSemanticNeighborhoodFreshness,
  type SpatialSemanticNeighborhoodNode,
} from "../../../contracts/relevance/spatial";
import type { BoundedRequest } from "../lifecycle/requests";

const QUERY_DEADLINE_MS = 8_000;
const ARTIFACT_CONTENT_DEADLINE_MS = 60_000;
const SPATIAL_SAFE_RASTER_MEDIA_TYPES = new Set([
  "image/avif",
  "image/bmp",
  "image/gif",
  "image/jpeg",
  "image/png",
  "image/webp",
]);

interface SpatialMessagePresentationOptions {
  readonly sessionId: string;
  readonly readTurn?: AgenticViewOperations["getAgentSessionTurn"];
  readonly readContent?: AgenticViewOperations["getAgentSessionArtifactContent"];
  readonly getSession: () => AgentSessionView | undefined;
  readonly getNeighborhood: () => SpatialSemanticNeighborhood | null;
  readonly getFreshness: () => SpatialSemanticNeighborhoodFreshness;
  readonly request: (deadlineMs: number) => BoundedRequest;
}

/** Exact, bounded canonical reads; no ranking, decoding, cache, or provider authority. */
export class SpatialMessagePresentationReader {
  constructor(private readonly options: SpatialMessagePresentationOptions) { }

  async resolve(
    query: SpatialSemanticMediaQuery,
  ): Promise<SpatialSemanticMessagePresentation> {
    const byteBudget = boundedSpatialMediaByteBudget(query.maxContentBytes);
    const itemBudget = boundedSpatialMediaItemBudget(query.maxItems);
    validateSpatialMediaTarget(query.target);
    if (
      query.sourceWatermark !== undefined &&
      (!Number.isSafeInteger(query.sourceWatermark) ||
        query.sourceWatermark < 0)
    ) {
      throw new TypeError("Spatial media watermark is invalid.");
    }
    if (
      query.sourceRevision !== undefined &&
      (!Number.isSafeInteger(query.sourceRevision) ||
        query.sourceRevision <= 0)
    ) {
      throw new TypeError("Spatial media source revision is invalid.");
    }
    throwIfAborted(query.signal);

    const target = query.target;
    const currentTarget = target.sessionId === this.options.sessionId;
    if (
      (currentTarget && query.sourceWatermark !== undefined) ||
      (!currentTarget && query.sourceRevision !== undefined)
    ) {
      throw new TypeError("Spatial media freshness fence is invalid.");
    }
    let turn: AgentSessionTurn | undefined;
    let relatedProjection: SpatialSemanticNeighborhood | undefined;
    let relatedNode: SpatialSemanticNeighborhoodNode | undefined;
    if (currentTarget) {
      if (query.sourceRevision === undefined) {
        return emptySpatialMessagePresentation();
      }
      const projectedTurn = this.currentMediaTurn(target, query.sourceRevision);
      if (projectedTurn === undefined) return emptySpatialMessagePresentation();
      if (
        projectedTurn.submittedMessageId === target.messageBraneId &&
        !this.sessionProjectionProvesFirstAppearance(projectedTurn)
      ) {
        return emptySpatialMessagePresentation();
      }
      const projectedArtifacts = messageArtifactsForTarget(
        projectedTurn,
        target,
        undefined,
      );
      if (projectedArtifacts === undefined) {
        return emptySpatialMessagePresentation();
      }
      const firstAppearance = this.firstAppearanceArtifacts(
        projectedTurn,
        projectedArtifacts,
      );
      if (firstAppearance.length === 0) {
        return emptySpatialMessagePresentation();
      }
      const readTurn = this.options.readTurn;
      if (typeof readTurn !== "function") {
        throw new TypeError("Exact conversation message delivery is unavailable.");
      }
      turn = await this.withSpatialMediaRequest(
        QUERY_DEADLINE_MS,
        query.signal,
        (signal) =>
          readTurn({
            sessionId: target.sessionId,
            turnId: target.turnId,
            signal,
          }),
      );
      if (
        turn.revision !== query.sourceRevision ||
        !this.currentMediaEvidenceIsCurrent(target, query.sourceRevision)
      ) {
        return emptySpatialMessagePresentation();
      }
    } else {
      const evidence = this.relatedMediaEvidence(
        target,
        query.sourceWatermark,
      );
      if (evidence === undefined) return emptySpatialMessagePresentation();
      relatedProjection = evidence.projection;
      relatedNode = evidence.node;
      if (relatedNode.role === "user") {
        // Exact cross-session turn reads retain inherited context selectors
        // but do not prove which earlier message introduced them. Never
        // decorate a later related user message with uncertain-origin media.
        return emptySpatialMessagePresentation();
      }
      const readTurn = this.options.readTurn;
      if (typeof readTurn !== "function") {
        throw new TypeError("Exact conversation message delivery is unavailable.");
      }
      turn = await this.withSpatialMediaRequest(
        QUERY_DEADLINE_MS,
        query.signal,
        (signal) =>
          readTurn({
            sessionId: target.sessionId,
            turnId: target.turnId,
            signal,
          }),
      );
      if (
        !this.relatedMediaEvidenceIsCurrent(
          target,
          query.sourceWatermark,
          relatedProjection,
          relatedNode,
        ) ||
        turn.state !== "completed"
      ) {
        return emptySpatialMessagePresentation();
      }
    }

    if (
      turn === undefined ||
      turn.sessionId !== target.sessionId ||
      turn.turnId !== target.turnId
    ) {
      return emptySpatialMessagePresentation();
    }
    const role = relatedNode?.role;
    let artifacts = messageArtifactsForTarget(turn, target, role);
    if (artifacts === undefined) return emptySpatialMessagePresentation();
    if (currentTarget) {
      artifacts = this.firstAppearanceArtifacts(turn, artifacts);
    }
    const candidates = boundedSpatialMediaCandidates(
      artifacts,
      byteBudget,
      itemBudget,
    );
    const files = boundedSpatialFilePreviews(artifacts, candidates);
    if (candidates.length === 0) return { files, media: [] };

    const media: SpatialSemanticMedia[] = [];
    for (const artifact of candidates) {
      throwIfAborted(query.signal);
      if (
        !this.currentMediaEvidenceIsCurrent(target, query.sourceRevision) ||
        (relatedProjection !== undefined &&
          relatedNode !== undefined &&
          !this.relatedMediaEvidenceIsCurrent(
            target,
            query.sourceWatermark,
            relatedProjection,
            relatedNode,
          ))
      ) {
        return emptySpatialMessagePresentation();
      }
      const content = await this.readExactSpatialMediaContent(
        target.sessionId,
        target.turnId,
        artifact,
        query.signal,
      );
      if (
        content.size !== artifact.contentSizeBytes ||
        content.type !== artifact.mediaType
      ) {
        throw new TypeError(
          "Spatial media content does not match its exact durable selector.",
        );
      }
      if (
        !this.currentMediaEvidenceIsCurrent(target, query.sourceRevision) ||
        (relatedProjection !== undefined &&
          relatedNode !== undefined &&
          !this.relatedMediaEvidenceIsCurrent(
            target,
            query.sourceWatermark,
            relatedProjection,
            relatedNode,
          ))
      ) {
        return emptySpatialMessagePresentation();
      }
      media.push({
        versionId: artifact.versionId,
        displayName: artifact.displayName,
        mediaType: artifact.mediaType,
        contentSizeBytes: artifact.contentSizeBytes,
        content,
      });
    }
    return { files, media };
  }

  private currentMediaTurn(
    target: SpatialSemanticNavigationTarget,
    sourceRevision: number,
  ): AgentSessionTurn | undefined {
    const selected = this.options.getSession();
    if (selected?.summary.sessionId !== target.sessionId) return undefined;
    return selected.turns.find(
      (candidate) =>
        candidate.turnId === target.turnId &&
        candidate.revision === sourceRevision &&
        (candidate.submittedMessageId === target.messageBraneId ||
          candidate.outputMessageId === target.messageBraneId),
    );
  }

  private currentMediaEvidenceIsCurrent(
    target: SpatialSemanticNavigationTarget,
    sourceRevision: number | undefined,
  ): boolean {
    return (
      target.sessionId !== this.options.sessionId ||
      (sourceRevision !== undefined &&
        this.currentMediaTurn(target, sourceRevision) !== undefined)
    );
  }

  private firstAppearanceArtifacts(
    turn: AgentSessionTurn,
    artifacts: readonly ImportedLocalArtifact[],
  ): readonly ImportedLocalArtifact[] {
    const earlierVersionIds = new Set<string>();
    for (const candidate of this.options.getSession()?.turns ?? []) {
      if (
        candidate.turnId === turn.turnId ||
        candidate.acceptedEventSequence >= turn.acceptedEventSequence
      ) {
        continue;
      }
      for (const artifact of [
        ...candidate.attachments,
        ...candidate.outputArtifacts,
      ]) {
        earlierVersionIds.add(artifact.versionId);
      }
    }
    return artifacts.filter(
      (artifact) => !earlierVersionIds.has(artifact.versionId),
    );
  }

  private sessionProjectionProvesFirstAppearance(
    turn: AgentSessionTurn,
  ): boolean {
    const selected = this.options.getSession();
    return (
      selected !== undefined &&
      selected.summary.sessionId === turn.sessionId &&
      !selected.hasMore &&
      selected.turns.length === selected.summary.turnCount &&
      selected.turns.some(
        (candidate) =>
          candidate.turnId === turn.turnId &&
          candidate.revision === turn.revision,
      )
    );
  }

  private relatedMediaEvidence(
    target: SpatialSemanticNavigationTarget,
    sourceWatermark: number | undefined,
  ):
    | {
      readonly projection: SpatialSemanticNeighborhood;
      readonly node: SpatialSemanticNeighborhoodNode;
    }
    | undefined {
    const projection = this.options.getNeighborhood();
    if (
      sourceWatermark === undefined ||
      projection === null ||
      this.options.getFreshness() !== "current" ||
      projection.sourceWatermark !== sourceWatermark ||
      projection.focusSessionId !== this.options.sessionId
    ) {
      return undefined;
    }
    const matches = projection.nodes.filter(
      (node) =>
        !node.isFocus &&
        node.sessionId === target.sessionId &&
        node.turnId === target.turnId &&
        node.braneId === target.messageBraneId,
    );
    if (matches.length !== 1) return undefined;
    return { projection, node: matches[0]! };
  }

  private relatedMediaEvidenceIsCurrent(
    target: SpatialSemanticNavigationTarget,
    sourceWatermark: number | undefined,
    projection: SpatialSemanticNeighborhood,
    node: SpatialSemanticNeighborhoodNode,
  ): boolean {
    const current = this.relatedMediaEvidence(target, sourceWatermark);
    return current?.projection === projection && current.node === node;
  }

  private async readExactSpatialMediaContent(
    sessionId: string,
    turnId: string,
    artifact: ImportedLocalArtifact,
    signal: AbortSignal | undefined,
  ): Promise<Blob> {
    const readContent = this.options.readContent;
    if (typeof readContent !== "function") {
      throw new TypeError("Conversation artifact delivery is unavailable.");
    }
    return this.withSpatialMediaRequest(
      ARTIFACT_CONTENT_DEADLINE_MS,
      signal,
      (requestSignal) =>
        readContent({
          sessionId,
          turnId,
          artifact,
          signal: requestSignal,
        }),
    );
  }

  private async withSpatialMediaRequest<T>(
    deadlineMs: number,
    signal: AbortSignal | undefined,
    operation: (requestSignal: AbortSignal) => Promise<T>,
  ): Promise<T> {
    throwIfAborted(signal);
    const request = this.options.request(deadlineMs);
    const abort = () => request.abort();
    signal?.addEventListener("abort", abort, { once: true });
    try {
      const value = await operation(request.signal);
      throwIfAborted(request.signal);
      throwIfAborted(signal);
      return value;
    } finally {
      signal?.removeEventListener("abort", abort);
      request.finish();
    }
  }

}

function boundedSpatialMediaByteBudget(requested: number): number {
  if (!Number.isSafeInteger(requested) || requested < 0) {
    throw new TypeError("Spatial media byte budget is invalid.");
  }
  return Math.min(requested, MAX_SPATIAL_MESSAGE_MEDIA_BYTES);
}

function boundedSpatialMediaItemBudget(requested: number | undefined): number {
  if (requested === undefined) return MAX_SPATIAL_MESSAGE_MEDIA_ITEMS;
  if (!Number.isSafeInteger(requested) || requested < 0) {
    throw new TypeError("Spatial media item budget is invalid.");
  }
  return Math.min(requested, MAX_SPATIAL_MESSAGE_MEDIA_ITEMS);
}

function emptySpatialMessagePresentation(): SpatialSemanticMessagePresentation {
  return { files: [], media: [] };
}

function boundedSpatialFilePreviews(
  artifacts: readonly ImportedLocalArtifact[],
  prioritized: readonly ImportedLocalArtifact[] = [],
): readonly SpatialSemanticFilePreview[] {
  const seenVersionIds = new Set<string>();
  const files: SpatialSemanticFilePreview[] = [];
  // Preserve every already-admitted raster identity before filling the
  // descriptor cap in canonical artifact order. Otherwise a valid seventh
  // image behind six ordinary files would invalidate the combined response or
  // regress the thumbnail that the prior media-only seam could display.
  for (const artifact of [...prioritized, ...artifacts]) {
    if (seenVersionIds.has(artifact.versionId)) continue;
    seenVersionIds.add(artifact.versionId);
    files.push({
      versionId: artifact.versionId,
      displayName: artifact.displayName,
      mediaType: artifact.mediaType,
    });
    if (files.length === MAX_SPATIAL_MESSAGE_FILE_ITEMS) break;
  }
  return files;
}

function validateSpatialMediaTarget(
  target: SpatialSemanticNavigationTarget,
): void {
  if (
    target === null ||
    typeof target !== "object" ||
    !validSpatialMediaIdentity(target.sessionId) ||
    !validSpatialMediaIdentity(target.turnId) ||
    !validSpatialMediaIdentity(target.messageBraneId)
  ) {
    throw new TypeError("Spatial media target is invalid.");
  }
}

function validSpatialMediaIdentity(value: unknown): value is string {
  return (
    typeof value === "string" &&
    value.length > 0 &&
    value.length <= 255 &&
    !value.includes("\0")
  );
}

function supportsSpatialSafeRasterMedia(mediaType: string): boolean {
  return (
    mediaType === mediaType.trim() &&
    mediaType === mediaType.toLocaleLowerCase() &&
    !mediaType.includes(";") &&
    SPATIAL_SAFE_RASTER_MEDIA_TYPES.has(mediaType)
  );
}

function throwIfAborted(signal: AbortSignal | undefined): void {
  if (signal?.aborted !== true) return;
  if (signal.reason !== undefined) throw signal.reason;
  throw new DOMException("Spatial media read was aborted.", "AbortError");
}

function messageArtifactsForTarget(
  turn: AgentSessionTurn,
  target: SpatialSemanticNavigationTarget,
  requiredRole: SpatialSemanticNeighborhoodNode["role"] | undefined,
): readonly ImportedLocalArtifact[] | undefined {
  const userMatches = turn.submittedMessageId === target.messageBraneId;
  const assistantMatches = turn.outputMessageId === target.messageBraneId;
  if (requiredRole === "user") {
    return userMatches ? turn.attachments : undefined;
  }
  if (requiredRole === "assistant") {
    return assistantMatches
      ? turn.outputArtifacts.filter(
        (artifact) =>
          artifact.sessionId === target.sessionId &&
          artifact.turnId === target.turnId,
      )
      : undefined;
  }
  if (requiredRole === "neutral" || userMatches === assistantMatches) {
    return undefined;
  }
  return userMatches
    ? turn.attachments
    : turn.outputArtifacts.filter(
      (artifact) =>
        artifact.sessionId === target.sessionId &&
        artifact.turnId === target.turnId,
    );
}

function boundedSpatialMediaCandidates(
  artifacts: readonly ImportedLocalArtifact[],
  maxContentBytes: number,
  maxItems: number,
): readonly ImportedLocalArtifact[] {
  const candidates: ImportedLocalArtifact[] = [];
  const seenVersionIds = new Set<string>();
  let acceptedBytes = 0;
  for (const artifact of artifacts) {
    if (candidates.length >= maxItems) break;
    if (
      seenVersionIds.has(artifact.versionId) ||
      !supportsSpatialSafeRasterMedia(artifact.mediaType) ||
      !Number.isSafeInteger(artifact.contentSizeBytes) ||
      artifact.contentSizeBytes <= 0 ||
      artifact.contentSizeBytes > MAX_SPATIAL_MESSAGE_MEDIA_ITEM_BYTES ||
      acceptedBytes + artifact.contentSizeBytes > maxContentBytes
    ) {
      continue;
    }
    seenVersionIds.add(artifact.versionId);
    candidates.push(artifact);
    acceptedBytes += artifact.contentSizeBytes;
  }
  return candidates;
}

