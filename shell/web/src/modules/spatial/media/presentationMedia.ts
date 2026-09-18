import {
  MAX_SPATIAL_MESSAGE_MEDIA_BYTES,
  MAX_SPATIAL_MESSAGE_MEDIA_ITEMS,
  type AgenticSpatialSurfaceV3,
  type SpatialSemanticFilePreview,
} from "../../../contracts/relevance/spatial";
import { createSpatialMediaPreviews, revokeSpatialMediaUrl } from "./decoding";
import { validateResolvedSpatialMessagePresentation } from "./validation";
import type { SpatialMediaPreview, SpatialMediaTarget } from "./types";

const MAX_SPATIAL_MEDIA_ITEMS = 24;
const MAX_SPATIAL_MEDIA_BYTES = 48 * 1024 * 1024;

/** View-local custody for media of already-admitted, ordered exact targets.
 * The caller owns eligibility, ranking and freshness; the typed resolver keeps
 * canonical read authority. This owner holds only disposable previews/files.
 */
export class SpatialPresentationMedia {
  readonly #mediaDesiredByKey = new Map<string, SpatialMediaTarget>();
  readonly #filesByKey = new Map<string, readonly SpatialSemanticFilePreview[]>();
  readonly #mediaByKey = new Map<string, readonly SpatialMediaPreview[]>();
  readonly #mediaAdmissionByKey = new Map<
    string,
    { readonly items: number; readonly bytes: number }
  >();
  readonly #mediaResolvedKeys = new Set<string>();
  readonly #mediaQueuedKeys = new Set<string>();
  #mediaQueue: string[] = [];
  #mediaRequest:
    | {
        readonly key: string;
        readonly controller: AbortController;
      }
    | undefined;
  #mediaDecodePoisoned = false;
  #disposed = false;

  constructor(
    private readonly resolve: AgenticSpatialSurfaceV3["resolveMessagePresentation"],
    private readonly onChange: () => void,
  ) {}

  sync(targets: readonly SpatialMediaTarget[]): void {
    if (this.#disposed) return;
    const desired = new Map(
      targets.map((target) => [spatialMediaTargetKey(target), target]),
    );
    for (const key of this.#mediaDesiredByKey.keys()) {
      if (desired.has(key)) continue;
      if (this.#mediaRequest?.key === key) {
        this.#mediaRequest.controller.abort();
      }
      this.releaseMessageMedia(key);
      this.#mediaResolvedKeys.delete(key);
      this.#mediaQueuedKeys.delete(key);
    }
    this.#mediaQueue = this.#mediaQueue.filter((key) => desired.has(key));
    this.#mediaDesiredByKey.clear();
    for (const [key, target] of desired) {
      this.#mediaDesiredByKey.set(key, target);
      if (
        this.#mediaResolvedKeys.has(key) ||
        this.#mediaQueuedKeys.has(key) ||
        this.#mediaRequest?.key === key
      ) {
        continue;
      }
      this.#mediaQueuedKeys.add(key);
      this.#mediaQueue.push(key);
    }
    this.pumpMessageMedia();
  }

  private pumpMessageMedia(): void {
    if (this.#disposed || this.#mediaRequest !== undefined) return;
    while (this.#mediaQueue.length > 0) {
      const queued = this.#mediaQueue[0]!;
      if (
        this.#mediaDesiredByKey.has(queued) &&
        !this.#mediaResolvedKeys.has(queued)
      ) {
        break;
      }
      this.#mediaQueue.shift();
      this.#mediaQueuedKeys.delete(queued);
    }
    const nextQueuedKey = this.#mediaQueue[0];
    if (nextQueuedKey === undefined) return;
    let admittedItemCount = Array.from(this.#mediaAdmissionByKey.values()).reduce(
      (total, admission) => total + admission.items,
      0,
    );
    let admittedBytes = Array.from(this.#mediaAdmissionByKey.values()).reduce(
      (total, admission) => total + admission.bytes,
      0,
    );
    let remainingItems = MAX_SPATIAL_MEDIA_ITEMS - admittedItemCount;
    let remainingBytes = MAX_SPATIAL_MEDIA_BYTES - admittedBytes;
    if (remainingItems <= 0 || remainingBytes <= 0) {
      const desiredPriority = [...this.#mediaDesiredByKey.keys()];
      const nextPriority = desiredPriority.indexOf(nextQueuedKey);
      const evictedKey = [...desiredPriority].reverse().find(
        (candidate) => {
          const admission = this.#mediaAdmissionByKey.get(candidate);
          return (
            desiredPriority.indexOf(candidate) > nextPriority &&
            admission !== undefined &&
            (admission.items > 0 || admission.bytes > 0)
          );
        },
      );
      if (evictedKey === undefined) {
        // The queued target ranks below every admitted thumbnail. Still read
        // its bounded content-free descriptors; a full media budget must not
        // hide ordinary file metadata from a source card.
        remainingItems = 0;
        remainingBytes = 0;
      } else {
        const evicted = this.#mediaAdmissionByKey.get(evictedKey)!;
        // Preserve the evicted target's resolved descriptor projection while
        // freeing only its lower-priority thumbnail custody.
        this.releaseMessageMediaContent(evictedKey);
        admittedItemCount -= evicted.items;
        admittedBytes -= evicted.bytes;
        remainingItems = MAX_SPATIAL_MEDIA_ITEMS - admittedItemCount;
        remainingBytes = MAX_SPATIAL_MEDIA_BYTES - admittedBytes;
        this.onChange();
      }
    }
    const mediaCapacityAvailable = !this.#mediaDecodePoisoned &&
      remainingItems > 0 && remainingBytes > 0;
    const requestItemLimit = mediaCapacityAvailable
      ? Math.min(remainingItems, MAX_SPATIAL_MESSAGE_MEDIA_ITEMS)
      : 0;
    const requestByteLimit = mediaCapacityAvailable
      ? Math.min(remainingBytes, MAX_SPATIAL_MESSAGE_MEDIA_BYTES)
      : 0;

    let key: string | undefined;
    let mediaTarget: SpatialMediaTarget | undefined;
    while (this.#mediaQueue.length > 0 && mediaTarget === undefined) {
      const candidate = this.#mediaQueue.shift();
      if (candidate === undefined) break;
      this.#mediaQueuedKeys.delete(candidate);
      const desired = this.#mediaDesiredByKey.get(candidate);
      if (desired === undefined || this.#mediaResolvedKeys.has(candidate)) {
        continue;
      }
      key = candidate;
      mediaTarget = desired;
    }
    if (key === undefined || mediaTarget === undefined) return;

    const controller = new AbortController();
    this.#mediaRequest = { key, controller };
    void this.resolve({
      target: mediaTarget.target,
      ...(mediaTarget.sourceRevision === undefined
        ? {}
        : { sourceRevision: mediaTarget.sourceRevision }),
      ...(mediaTarget.sourceWatermark === undefined
        ? {}
        : { sourceWatermark: mediaTarget.sourceWatermark }),
      maxContentBytes: requestByteLimit,
      maxItems: requestItemLimit,
      signal: controller.signal,
    }).then(async (presentation) => {
      const current = this.#mediaDesiredByKey.get(key);
      if (
        this.#disposed ||
        controller.signal.aborted ||
        current === undefined ||
        spatialMediaTargetKey(current) !== key
      ) {
        return;
      }
      const exact = validateResolvedSpatialMessagePresentation(
        presentation,
        requestItemLimit,
        requestByteLimit,
      );
      this.releaseMessageMedia(key);
      this.#filesByKey.set(key, exact.files);
      this.#mediaAdmissionByKey.set(key, {
        items: exact.media.length,
        bytes: exact.media.reduce(
          (total, item) => total + item.contentSizeBytes,
          0,
        ),
      });
      const previewBatch = await createSpatialMediaPreviews(
        exact.media,
        controller.signal,
      );
      if (previewBatch.decodePoisoned) this.#mediaDecodePoisoned = true;
      const previews = previewBatch.previews;
      if (
        this.#disposed ||
        controller.signal.aborted ||
        !this.#mediaDesiredByKey.has(key)
      ) {
        for (const preview of previews) revokeSpatialMediaUrl(preview.url);
        this.releaseMessageMedia(key);
        return;
      }
      this.#mediaByKey.set(key, previews);
      this.#mediaResolvedKeys.add(key);
      this.onChange();
    }).catch(() => {
      if (!controller.signal.aborted && this.#mediaDesiredByKey.has(key)) {
        // One bounded attempt per exact live projection. A failed thumbnail is
        // a presentation fallback, never a reason to retry content reads.
        if (!this.#filesByKey.has(key)) this.#filesByKey.set(key, []);
        if (!this.#mediaByKey.has(key)) this.#mediaByKey.set(key, []);
        this.#mediaResolvedKeys.add(key);
      } else {
        this.releaseMessageMedia(key);
      }
    }).finally(() => {
      if (this.#mediaRequest?.key === key) this.#mediaRequest = undefined;
      this.pumpMessageMedia();
    });
  }

  previewsFor(target: SpatialMediaTarget): readonly SpatialMediaPreview[] {
    return this.#mediaByKey.get(spatialMediaTargetKey(target)) ?? [];
  }

  filesFor(target: SpatialMediaTarget): readonly SpatialSemanticFilePreview[] {
    return this.#filesByKey.get(spatialMediaTargetKey(target)) ?? [];
  }

  dispose(): void {
    if (this.#disposed) return;
    this.#disposed = true;
    this.#mediaRequest?.controller.abort();
    this.#mediaRequest = undefined;
    this.#mediaQueue = [];
    this.#mediaQueuedKeys.clear();
    this.#mediaDesiredByKey.clear();
    this.releaseAllMessageMedia();
    this.#mediaResolvedKeys.clear();
  }

  private releaseMessageMedia(key: string): void {
    this.#filesByKey.delete(key);
    this.releaseMessageMediaContent(key);
  }

  private releaseMessageMediaContent(key: string): void {
    const previews = this.#mediaByKey.get(key);
    this.#mediaAdmissionByKey.delete(key);
    if (previews === undefined) return;
    this.#mediaByKey.delete(key);
    for (const preview of previews) revokeSpatialMediaUrl(preview.url);
  }

  private releaseAllMessageMedia(): void {
    for (const key of new Set([
      ...this.#filesByKey.keys(),
      ...this.#mediaByKey.keys(),
      ...this.#mediaAdmissionByKey.keys(),
    ])) {
      this.releaseMessageMedia(key);
    }
  }
}

function spatialMediaTargetKey(value: SpatialMediaTarget): string {
  const { target } = value;
  return [
    value.sourceWatermark === undefined
      ? `revision:${value.sourceRevision ?? "missing"}`
      : `watermark:${value.sourceWatermark}`,
    target.sessionId,
    target.turnId,
    target.messageBraneId,
  ].join("\0");
}
