import type {
  AgenticViewOperations,
  ImportedLocalArtifact,
} from "../../../../contracts/agents/agentic";

const ARTIFACT_CONTENT_DEADLINE_MS = 60_000;
const MAX_ARTIFACT_PREVIEW_CACHE_ITEMS = 24;
const MAX_ARTIFACT_PREVIEW_CACHE_BYTES = 48 * 1024 * 1024;

export interface CachedArtifactContent {
  readonly artifact: ImportedLocalArtifact;
  readonly content: Blob;
  readonly url: string;
}

interface ArtifactContentCacheOptions {
  readonly sessionId: string;
  readonly readContent: AgenticViewOperations["getAgentSessionArtifactContent"];
  readonly signal: AbortSignal;
  readonly getPinnedEntry: () => CachedArtifactContent | undefined;
}

export class ArtifactContentCache {
  readonly #options: ArtifactContentCacheOptions;
  readonly #entries = new Map<string, CachedArtifactContent>();
  readonly #pending = new Map<string, Promise<CachedArtifactContent>>();
  readonly #requests = new Map<AbortController, number>();
  readonly #parentAbort = () => this.dispose();
  #disposed = false;

  constructor(options: ArtifactContentCacheOptions) {
    this.#options = options;
    if (options.signal.aborted) {
      this.dispose();
    } else {
      options.signal.addEventListener("abort", this.#parentAbort, { once: true });
    }
  }

  get(versionId: string): CachedArtifactContent | undefined {
    return this.#entries.get(versionId);
  }

  read(
    turnId: string,
    artifact: ImportedLocalArtifact,
    sessionId = this.#options.sessionId,
  ): Promise<CachedArtifactContent> {
    if (this.#disposed) {
      return Promise.reject(new DOMException("View closed.", "AbortError"));
    }
    const cached = this.#entries.get(artifact.versionId);
    if (cached !== undefined) {
      this.#entries.delete(artifact.versionId);
      this.#entries.set(artifact.versionId, cached);
      return Promise.resolve(cached);
    }
    const inFlight = this.#pending.get(artifact.versionId);
    if (inFlight !== undefined) return inFlight;
    const readContent = this.#options.readContent;
    if (typeof readContent !== "function") {
      return Promise.reject(
        new TypeError("Conversation artifact delivery is unavailable."),
      );
    }

    const controller = new AbortController();
    const timeout = window.setTimeout(
      () => controller.abort(),
      ARTIFACT_CONTENT_DEADLINE_MS,
    );
    this.#requests.set(controller, timeout);
    const pending = (async () => {
      const content = await readContent({
        sessionId,
        turnId,
        artifact,
        signal: controller.signal,
      });
      if (this.#disposed) throw new DOMException("View closed.", "AbortError");
      if (typeof URL.createObjectURL !== "function") {
        throw new TypeError("Browser image preview is unavailable.");
      }
      const entry = { artifact, content, url: URL.createObjectURL(content) };
      this.#entries.set(artifact.versionId, entry);
      this.prune(artifact.versionId);
      return entry;
    })().finally(() => {
      window.clearTimeout(timeout);
      this.#requests.delete(controller);
      this.#pending.delete(artifact.versionId);
    });
    this.#pending.set(artifact.versionId, pending);
    return pending;
  }

  dispose(): void {
    if (this.#disposed) return;
    this.#disposed = true;
    this.#options.signal.removeEventListener("abort", this.#parentAbort);
    for (const [controller, timeout] of this.#requests) {
      window.clearTimeout(timeout);
      controller.abort();
    }
    this.#requests.clear();
    this.#pending.clear();
    for (const entry of this.#entries.values()) revokeContentUrl(entry.url);
    this.#entries.clear();
  }

  private prune(protectedVersionId: string): void {
    const cacheSize = () =>
      Array.from(this.#entries.values()).reduce(
        (total, entry) => total + entry.content.size,
        0,
      );
    const pinned = this.#options.getPinnedEntry();
    while (
      this.#entries.size > MAX_ARTIFACT_PREVIEW_CACHE_ITEMS ||
      cacheSize() > MAX_ARTIFACT_PREVIEW_CACHE_BYTES
    ) {
      const candidate = Array.from(this.#entries.entries()).find(
        ([versionId, entry]) =>
          versionId !== protectedVersionId && entry !== pinned,
      );
      if (candidate === undefined) return;
      this.#entries.delete(candidate[0]);
      revokeContentUrl(candidate[1].url);
    }
  }
}

function revokeContentUrl(url: string): void {
  if (typeof URL.revokeObjectURL === "function") URL.revokeObjectURL(url);
}
