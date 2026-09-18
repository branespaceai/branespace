import {
  MAX_SPATIAL_MESSAGE_MEDIA_ITEM_BYTES,
  type SpatialSemanticMedia,
} from "../../../contracts/relevance/spatial";
import type { SpatialMediaPreview, SpatialMediaPreviewBatch } from "./types";

const MAX_SPATIAL_MEDIA_EDGE_PX = 8_192;
const MAX_SPATIAL_MEDIA_PIXELS = 33_554_432;
const MAX_SPATIAL_THUMBNAIL_EDGE_PX = 512;
const MAX_SPATIAL_MEDIA_DECODE_CONCURRENCY = 2;
const SPATIAL_MEDIA_DECODE_DEADLINE_MS = 5_000;

class SpatialMediaDecodePoisonedError extends Error {
  constructor() {
    super("A browser-native spatial image decode did not settle.");
    this.name = "SpatialMediaDecodePoisonedError";
  }
}

export async function createSpatialMediaPreviews(
  media: readonly SpatialSemanticMedia[],
  signal: AbortSignal,
): Promise<SpatialMediaPreviewBatch> {
  const results = new Array<SpatialMediaPreview | undefined>(media.length);
  let nextIndex = 0;
  let decodePoisoned = false;
  const worker = async (): Promise<void> => {
    while (!signal.aborted && !decodePoisoned) {
      const index = nextIndex;
      nextIndex += 1;
      const item = media[index];
      if (item === undefined) return;
      try {
        results[index] = await createSpatialMediaPreview(item, signal);
      } catch (error) {
        if (error instanceof SpatialMediaDecodePoisonedError) {
          decodePoisoned = true;
          return;
        }
        throw error;
      }
    }
  };
  await Promise.all(
    Array.from(
      { length: Math.min(MAX_SPATIAL_MEDIA_DECODE_CONCURRENCY, media.length) },
      () => worker(),
    ),
  );
  return {
    previews: results.filter(
      (item): item is SpatialMediaPreview => item !== undefined,
    ),
    decodePoisoned,
  };
}

async function createSpatialMediaPreview(
  media: SpatialSemanticMedia,
  signal: AbortSignal,
): Promise<SpatialMediaPreview | undefined> {
  let ownedUrl: string | undefined;
  try {
    if (signal.aborted) return undefined;
    ownedUrl = URL.createObjectURL(media.content);
    let image = await decodeSpatialMediaImage(ownedUrl, signal);
    const sourceWidth = image.naturalWidth;
    const sourceHeight = image.naturalHeight;
    if (
      sourceWidth <= 0 ||
      sourceHeight <= 0 ||
      sourceWidth > MAX_SPATIAL_MEDIA_EDGE_PX ||
      sourceHeight > MAX_SPATIAL_MEDIA_EDGE_PX ||
      sourceWidth * sourceHeight > MAX_SPATIAL_MEDIA_PIXELS
    ) {
      return undefined;
    }
    const thumbnail = await downscaleSpatialMediaImage(image, signal);
    if (
      thumbnail === undefined ||
      thumbnail.size <= 0 ||
      thumbnail.size > MAX_SPATIAL_MESSAGE_MEDIA_ITEM_BYTES ||
      signal.aborted
    ) {
      return undefined;
    }
    revokeSpatialMediaUrl(ownedUrl);
    ownedUrl = URL.createObjectURL(thumbnail);
    image = await decodeSpatialMediaImage(ownedUrl, signal);
    if (
      image.naturalWidth <= 0 ||
      image.naturalHeight <= 0 ||
      image.naturalWidth > MAX_SPATIAL_THUMBNAIL_EDGE_PX ||
      image.naturalHeight > MAX_SPATIAL_THUMBNAIL_EDGE_PX
    ) {
      return undefined;
    }
    if (signal.aborted) return undefined;
    const preview = {
      versionId: media.versionId,
      displayName: media.displayName,
      mediaType: media.mediaType,
      contentSizeBytes: media.contentSizeBytes,
      url: ownedUrl,
      image,
    } satisfies SpatialMediaPreview;
    ownedUrl = undefined;
    return preview;
  } catch (error) {
    if (error instanceof SpatialMediaDecodePoisonedError) throw error;
    return undefined;
  } finally {
    if (ownedUrl !== undefined) revokeSpatialMediaUrl(ownedUrl);
  }
}

async function decodeSpatialMediaImage(
  url: string,
  signal: AbortSignal,
): Promise<HTMLImageElement> {
  const image = document.createElement("img");
  image.decoding = "async";
  let cancelFallback: (() => void) | undefined;
  let decode: Promise<void>;
  let nativeDecodePending = false;
  if (typeof image.decode === "function") {
    image.src = url;
    nativeDecodePending = true;
    decode = image.decode();
    void decode.then(
      () => (nativeDecodePending = false),
      () => (nativeDecodePending = false),
    );
  } else {
    decode = new Promise<void>((resolve, reject) => {
      const cleanup = () => {
        image.removeEventListener("load", onLoad);
        image.removeEventListener("error", onError);
      };
      const onLoad = () => {
        cleanup();
        resolve();
      };
      const onError = () => {
        cleanup();
        reject(new TypeError("Spatial thumbnail image is invalid."));
      };
      cancelFallback = () => {
        cleanup();
        reject(new DOMException("Spatial image decode cancelled.", "AbortError"));
      };
      image.addEventListener("load", onLoad, { once: true });
      image.addEventListener("error", onError, { once: true });
    });
    image.src = url;
  }
  try {
    await promiseWithAbort(decode, signal);
  } catch (error) {
    image.removeAttribute("src");
    cancelFallback?.();
    // Native `HTMLImageElement.decode()` has no cancellation API and may
    // remain pending after its source is cleared. Observe a later rejection
    // without awaiting it so the deadline/abort fence can release the owned
    // object URL immediately.
    void decode.catch(() => {});
    if (nativeDecodePending) throw new SpatialMediaDecodePoisonedError();
    throw error;
  }
  return image;
}

async function downscaleSpatialMediaImage(
  image: HTMLImageElement,
  signal: AbortSignal,
): Promise<Blob | undefined> {
  if (signal.aborted) return undefined;
  const scale = Math.min(
    1,
    MAX_SPATIAL_THUMBNAIL_EDGE_PX / image.naturalWidth,
    MAX_SPATIAL_THUMBNAIL_EDGE_PX / image.naturalHeight,
  );
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));
  canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));
  let context: CanvasRenderingContext2D | null = null;
  try {
    context = canvas.getContext("2d");
  } catch {
    return undefined;
  }
  if (context === null) return undefined;
  context.drawImage(image, 0, 0, canvas.width, canvas.height);
  const thumbnail = await new Promise<Blob | undefined>((resolve, reject) => {
    try {
      canvas.toBlob(
        (blob) => resolve(blob ?? undefined),
        "image/webp",
        0.82,
      );
    } catch (error) {
      reject(error);
    }
  });
  return signal.aborted ? undefined : thumbnail;
}

async function promiseWithAbort<T>(
  promise: Promise<T>,
  signal: AbortSignal,
): Promise<T> {
  if (signal.aborted) throw new DOMException("Aborted", "AbortError");
  return new Promise<T>((resolve, reject) => {
    let settled = false;
    let deadline = 0;
    const finish = (operation: () => void) => {
      if (settled) return;
      settled = true;
      window.clearTimeout(deadline);
      signal.removeEventListener("abort", onAbort);
      operation();
    };
    const onAbort = () =>
      finish(() => reject(new DOMException("Aborted", "AbortError")));
    deadline = window.setTimeout(
      () =>
        finish(() =>
          reject(
            new DOMException(
              "Spatial media decode timed out.",
              "TimeoutError",
            ),
          ),
        ),
      SPATIAL_MEDIA_DECODE_DEADLINE_MS,
    );
    signal.addEventListener("abort", onAbort, { once: true });
    void promise.then(
      (value) => finish(() => resolve(value)),
      (error: unknown) => finish(() => reject(error)),
    );
  });
}

export function revokeSpatialMediaUrl(url: string): void {
  try {
    URL.revokeObjectURL(url);
  } catch {
    // A disposable thumbnail URL may already have been released by teardown.
  }
}

