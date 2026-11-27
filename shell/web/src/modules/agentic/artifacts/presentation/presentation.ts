import type { DialogController } from "@brane-uikit";
import type {
  AgenticViewOperations,
  ImportedLocalArtifact,
} from "../../../../contracts/agents/agentic";
import type { Disposable } from "../../../../composition/contracts";
import { setUiTooltip } from "../../../../host/ui/tooltipOverlay";
import type { WorkspaceElements } from "../../workspace/view";
import {
  artifactPreviewKind,
  attachmentTypeLabel,
  hasRecognizablePdfHeader,
  humanFileSize,
  readTextArtifactPreview,
  supportsSafeRasterPreview,
} from "../composition/attachments";
import {
  conversationArtifactPreviewSequence,
  renderArtifactTextSource,
  resetArtifactTextSource,
  type ConversationArtifactPreviewItem,
  type ConversationArtifactPreviewSource,
} from "./artifactPreview";
import { openLocalPdfPreview, type LocalPdfPreviewDocument } from "./pdfPreview";
import { ArtifactContentCache, type CachedArtifactContent } from "../content/content";
import {
  downloadArtifactContent,
  setMessageActionState,
  writeClipboardText,
} from "../content/browserActions";

export type ArtifactPresentationElements = Pick<
  WorkspaceElements,
  | "history"
  | "reader"
  | Extract<keyof WorkspaceElements, `artifactDialog${string}`>
>;

export interface ArtifactPresentationBindings {
  readonly elements: ArtifactPresentationElements;
  readonly sessionId: string;
  readonly getSession: () => (ConversationArtifactPreviewSource & {
    readonly hasMore: boolean;
  }) | undefined;
  readonly readContent: AgenticViewOperations["getAgentSessionArtifactContent"];
  readonly signal: AbortSignal;
}

/** Owns only view-local file previews and their browser resource lifetime. */
export class ArtifactPresentationController implements Disposable {
  readonly #lifecycle = new AbortController();
  readonly #content: ArtifactContentCache;
  #elements: ArtifactPresentationElements | undefined;
  #disposed = false;
  readonly #artifactPreviewFailures = new Set<string>();
  #artifactPreviewObserver: IntersectionObserver | undefined;
  #artifactDialogSequence = 0;
  #artifactDialogTrigger: HTMLElement | undefined;
  #artifactDialogFallbackFocus: (() => HTMLElement | undefined) | undefined;
  #artifactDialogTriggerIdentity:
    | {
        readonly turnId: string;
        readonly versionId: string;
        readonly accessibleLabel: string | null;
        readonly occurrence:
          | "input_thumbnail"
          | "output_thumbnail"
          | "output_preview_action";
      }
    | undefined;
  #artifactDialogContent: CachedArtifactContent | undefined;
  #artifactDialogCurrentIdentity:
    | {
        readonly turnId: string;
        readonly versionId: string;
      }
    | undefined;
  #artifactDialogTextPreview:
    | {
        readonly text: string;
        readonly truncated: boolean;
      }
    | undefined;
  #artifactPdfPreview: LocalPdfPreviewDocument | undefined;
  #artifactPdfAbort: AbortController | undefined;
  #artifactPdfPage = 1;
  #artifactPdfRenderSequence = 0;
  #artifactPdfScale: number | undefined;
  #artifactPdfRenderedScale = 1;
  #artifactPdfMaxScale = 4;
  #artifactPdfResize: ResizeObserver | undefined;
  #artifactPdfViewportWidth = 0;

  constructor(private readonly bindings: ArtifactPresentationBindings) {
    this.#elements = bindings.elements;
    this.#content = new ArtifactContentCache({
      sessionId: bindings.sessionId,
      readContent: bindings.readContent,
      signal: this.#lifecycle.signal,
      getPinnedEntry: () => this.#artifactDialogContent,
    });
    bindings.signal.addEventListener("abort", () => this.dispose(), {
      once: true,
      signal: this.#lifecycle.signal,
    });
    if (bindings.signal.aborted) {
      this.dispose();
      return;
    }
    this.bindDialog(bindings.elements);
  }

  refreshSession(): void {
    if (this.#elements?.artifactDialog.open) {
      this.updateArtifactDialogFileNavigation();
    }
  }

  dispose(): void {
    if (this.#disposed) return;
    this.#disposed = true;
    this.#artifactPreviewObserver?.disconnect();
    this.#artifactPreviewObserver = undefined;
    this.#artifactDialogSequence += 1;
    this.releaseArtifactPdfPreview();
    this.#lifecycle.abort();
    this.#content.dispose();
    this.#artifactPreviewFailures.clear();
    this.#artifactDialogContent = undefined;
    this.#artifactDialogCurrentIdentity = undefined;
    this.#artifactDialogTrigger = undefined;
    this.#artifactDialogFallbackFocus = undefined;
    this.#artifactDialogTriggerIdentity = undefined;
    this.#elements = undefined;
  }

  private bindDialog(elements: ArtifactPresentationElements): void {
    elements.artifactDialog.events.addEventListener(
      "close",
      () => {
        this.#artifactDialogSequence += 1;
        this.#artifactDialogContent = undefined;
        this.#artifactDialogCurrentIdentity = undefined;
        this.resetArtifactDialogRenderers();
        this.restoreArtifactDialogFocus();
      },
      { signal: this.#lifecycle.signal },
    );
    elements.artifactDialogDownload.addEventListener(
      "click",
      () => {
        const cached = this.#artifactDialogContent;
        if (cached !== undefined) {
          downloadArtifactContent(cached.content, cached.artifact.displayName);
        }
      },
      { signal: this.#lifecycle.signal },
    );
    elements.artifactDialogCopy.addEventListener(
      "click",
      () => void this.copyArtifactDialogText(),
      { signal: this.#lifecycle.signal },
    );
    elements.artifactDialogFilePrevious.addEventListener(
      "click",
      () => void this.navigateArtifactPreview(-1),
      { signal: this.#lifecycle.signal },
    );
    elements.artifactDialogFileNext.addEventListener(
      "click",
      () => void this.navigateArtifactPreview(1),
      { signal: this.#lifecycle.signal },
    );
    elements.artifactDialogPdfPrevious.addEventListener(
      "click",
      () => void this.changeArtifactPdfPage(-1),
      { signal: this.#lifecycle.signal },
    );
    elements.artifactDialogPdfNext.addEventListener(
      "click",
      () => void this.changeArtifactPdfPage(1),
      { signal: this.#lifecycle.signal },
    );
    elements.artifactDialogPdfZoomOut.addEventListener("click", () => this.zoomArtifactPdf(-1), { signal: this.#lifecycle.signal });
    elements.artifactDialogPdfZoomIn.addEventListener("click", () => this.zoomArtifactPdf(1), { signal: this.#lifecycle.signal });
    elements.artifactDialogPdfFit.addEventListener("click", () => {
      this.#artifactPdfScale = undefined;
      void this.renderArtifactPdfPage(this.#artifactDialogSequence);
    }, { signal: this.#lifecycle.signal });
  }

  refreshThumbnails(): void {
    const elements = this.#elements;
    if (elements === undefined || this.#disposed) return;
    this.#artifactPreviewObserver?.disconnect();
    this.#artifactPreviewObserver = undefined;
    const previews = Array.from(
      elements.history.querySelectorAll<HTMLButtonElement>(
        'button[data-artifact-preview-kind="image"]',
      ),
    );
    const pending: HTMLButtonElement[] = [];
    for (const preview of previews) {
      const versionId = preview.dataset.artifactVersionId;
      if (versionId === undefined) continue;
      const cached = this.#content.get(versionId);
      if (cached !== undefined) {
        hydrateArtifactPreview(preview, cached.url);
      } else if (this.#artifactPreviewFailures.has(versionId)) {
        markArtifactPreviewUnavailable(preview);
      } else {
        pending.push(preview);
      }
    }
    if (pending.length === 0) return;
    if (typeof IntersectionObserver !== "function") {
      for (const preview of pending) void this.loadArtifactPreview(preview);
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (!entry.isIntersecting) continue;
          const preview = entry.target;
          if (!(preview instanceof HTMLButtonElement)) continue;
          observer.unobserve(preview);
          void this.loadArtifactPreview(preview);
        }
      },
      { root: elements.reader, rootMargin: "240px 0px" },
    );
    this.#artifactPreviewObserver = observer;
    for (const preview of pending) observer.observe(preview);
  }

  private async loadArtifactPreview(
    preview: HTMLButtonElement,
    allowRetry = false,
  ): Promise<CachedArtifactContent | undefined> {
    const turnId = preview.dataset.turnId;
    const versionId = preview.dataset.artifactVersionId;
    const artifact = this.findTurnArtifact(turnId, versionId);
    if (
      turnId === undefined ||
      versionId === undefined ||
      artifact === undefined ||
      !supportsSafeRasterPreview(artifact.mediaType)
    ) {
      markArtifactPreviewUnavailable(preview);
      return undefined;
    }
    if (allowRetry) this.#artifactPreviewFailures.delete(versionId);
    if (this.#artifactPreviewFailures.has(versionId)) {
      markArtifactPreviewUnavailable(preview);
      return undefined;
    }
    try {
      const cached = await this.#content.read(turnId, artifact);
      this.hydrateConnectedArtifactPreviews(versionId, cached.url);
      return cached;
    } catch {
      if (!this.#disposed) {
        this.#artifactPreviewFailures.add(versionId);
        this.markConnectedArtifactPreviewsUnavailable(versionId);
      }
      return undefined;
    }
  }

  private findTurnArtifact(
    turnId: string | undefined,
    versionId: string | undefined,
  ): ImportedLocalArtifact | undefined {
    if (turnId === undefined || versionId === undefined) return undefined;
    const turn = this.bindings.getSession()?.turns.find(
      (candidate) => candidate.turnId === turnId,
    );
    return [...(turn?.attachments ?? []), ...(turn?.outputArtifacts ?? []), ...(turn?.acquiredArtifacts ?? [])].find(
      (artifact) => artifact.versionId === versionId,
    );
  }

  private hydrateConnectedArtifactPreviews(versionId: string, url: string): void {
    const history = this.#elements?.history;
    if (history === undefined) return;
    for (const preview of history.querySelectorAll<HTMLButtonElement>(
      'button[data-artifact-preview-kind="image"]',
    )) {
      if (preview.dataset.artifactVersionId === versionId) {
        hydrateArtifactPreview(preview, url);
      }
    }
  }

  private markConnectedArtifactPreviewsUnavailable(versionId: string): void {
    const history = this.#elements?.history;
    if (history === undefined) return;
    for (const preview of history.querySelectorAll<HTMLButtonElement>(
      'button[data-artifact-preview-kind="image"]',
    )) {
      if (preview.dataset.artifactVersionId === versionId) {
        markArtifactPreviewUnavailable(preview);
      }
    }
  }

  async openPreview(trigger: HTMLButtonElement): Promise<void> {
    const turnId = trigger.dataset.turnId;
    const versionId = trigger.dataset.artifactVersionId;
    const artifact = this.findTurnArtifact(turnId, versionId);
    if (
      this.#elements === undefined ||
      turnId === undefined ||
      versionId === undefined ||
      artifact === undefined
    ) {
      setMessageActionState(trigger, "error");
      return;
    }
    this.#artifactDialogTrigger = trigger;
    this.#artifactDialogFallbackFocus = undefined;
    this.#artifactDialogTriggerIdentity = {
      turnId,
      versionId,
      accessibleLabel: trigger.getAttribute("aria-label"),
      occurrence: artifactPreviewTriggerOccurrence(trigger),
    };
    await this.presentArtifactPreview({ turnId, artifact });
  }

  /**
   * Presents one artifact its caller already resolved, from this or another
   * conversation, in the same dialog. Focus returns to the trigger on close.
   */
  async presentArtifact(item: {
    readonly sessionId: string;
    readonly turnId: string;
    readonly artifact: ImportedLocalArtifact;
    readonly trigger?: HTMLElement;
    readonly fallbackFocus?: () => HTMLElement | undefined;
  }): Promise<void> {
    if (this.#elements === undefined || this.#disposed) return;
    this.#artifactDialogTrigger = item.trigger;
    this.#artifactDialogFallbackFocus = item.fallbackFocus;
    this.#artifactDialogTriggerIdentity = undefined;
    await this.presentArtifactPreview({
      turnId: item.turnId,
      artifact: item.artifact,
      sessionId: item.sessionId,
    });
  }

  private async navigateArtifactPreview(offset: -1 | 1): Promise<void> {
    if (this.#disposed) return;
    const sequence = conversationArtifactPreviewSequence(this.bindings.getSession());
    const identity = this.#artifactDialogCurrentIdentity;
    if (identity === undefined) return;
    const currentIndex = sequence.findIndex(
      (item) =>
        item.turnId === identity.turnId &&
        item.artifact.versionId === identity.versionId,
    );
    const item = sequence[currentIndex + offset];
    if (item === undefined) return;
    await this.presentArtifactPreview(item);
  }

  private async presentArtifactPreview(
    item: ConversationArtifactPreviewItem,
  ): Promise<void> {
    const elements = this.#elements;
    if (elements === undefined || this.#disposed) return;
    const { turnId, artifact } = item;
    const versionId = artifact.versionId;
    const previewKind = artifactPreviewKind(artifact);
    const sequence = ++this.#artifactDialogSequence;
    this.#artifactDialogCurrentIdentity = { turnId, versionId };
    this.#artifactDialogContent = undefined;
    this.resetArtifactDialogRenderers();
    this.updateArtifactDialogFileNavigation();
    elements.artifactDialogBody.dataset.previewKind = previewKind;
    elements.artifactDialogBody.setAttribute("aria-busy", "true");
    elements.artifactDialogTitle.textContent = artifact.displayName;
    this.setArtifactDialogInformation(
      `${artifact.mediaType} · ${humanFileSize(artifact.contentSizeBytes)}`);
    elements.artifactDialogFallbackType.textContent =
      attachmentTypeLabel(artifact);
    elements.artifactDialogStatus.textContent =
      previewKind === "download"
        ? "Loading the exact file for download…"
        : "Loading file preview…";
    elements.artifactDialogStatus.hidden = false;
    elements.artifactDialogImage.alt = artifact.displayName;
    elements.artifactDialogDownload.disabled = true;
    openDialog(elements.artifactDialog);
    try {
      if (previewKind === "image") {
        this.#artifactPreviewFailures.delete(versionId);
      }
      const cached = await this.#content.read(turnId, artifact, item.sessionId);
      if (sequence !== this.#artifactDialogSequence || this.#disposed) return;
      this.#artifactDialogContent = cached;
      elements.artifactDialogDownload.disabled = false;
      if (previewKind === "image") {
        this.hydrateConnectedArtifactPreviews(versionId, cached.url);
        elements.artifactDialogImage.onload = () => {
          const image = elements.artifactDialogImage;
          if (sequence !== this.#artifactDialogSequence || this.#disposed ||
              !elements.artifactDialog.open || image.src !== cached.url) return;
          if (image.naturalWidth > 0 && image.naturalHeight > 0) {
            this.setArtifactDialogInformation(`${artifact.mediaType} · ${humanFileSize(artifact.contentSizeBytes)} · ${image.naturalWidth} × ${image.naturalHeight} px`);
          }
        };
        elements.artifactDialogImage.onerror = () => {
          if (
            sequence !== this.#artifactDialogSequence ||
            !elements.artifactDialog.open ||
            elements.artifactDialogBody.dataset.previewKind !== "image" ||
            elements.artifactDialogImage.src !== cached.url
          ) {
            return;
          }
          this.showArtifactDialogFallback(
            "This file could not be decoded as an image. Download the exact file instead.",
          );
        };
        elements.artifactDialogImage.src = cached.url;
        elements.artifactDialogImage.hidden = false;
        elements.artifactDialogStatus.hidden = true;
      } else if (previewKind === "pdf") {
        if (!(await hasRecognizablePdfHeader(cached.content))) {
          if (sequence === this.#artifactDialogSequence && !this.#disposed) {
            this.showArtifactDialogFallback(
              "This file does not contain a recognizable PDF document. Download the exact file instead.",
            );
          }
          return;
        }
        if (sequence !== this.#artifactDialogSequence || this.#disposed) {
          return;
        }
        elements.artifactDialogStatus.textContent =
          "Preparing a local PDF preview…";
        const controller = new AbortController();
        this.#artifactPdfAbort = controller;
        const preview = await openLocalPdfPreview(cached.content, {
          signal: controller.signal,
        });
        if (
          sequence !== this.#artifactDialogSequence ||
          this.#disposed ||
          controller.signal.aborted
        ) {
          await preview.destroy();
          return;
        }
        this.#artifactPdfPreview = preview;
        this.#artifactPdfPage = 1;
        elements.artifactDialogPdf.hidden = false;
        elements.artifactDialogPdfControls.hidden = false;
        await this.renderArtifactPdfPage(sequence);
        if (sequence === this.#artifactDialogSequence && this.#artifactPdfPreview === preview && typeof ResizeObserver !== "undefined") {
          this.#artifactPdfResize = new ResizeObserver(() => {
            const width = elements.artifactDialogPdfViewport.clientWidth;
            if (width > 0 && width !== this.#artifactPdfViewportWidth && this.#artifactPdfScale === undefined) {
              void this.renderArtifactPdfPage(sequence);
            }
          });
          this.#artifactPdfResize.observe(elements.artifactDialogPdfViewport);
        }
      } else if (previewKind === "text") {
        elements.artifactDialogStatus.textContent = "Preparing text preview…";
        const preview = await readTextArtifactPreview(cached.content);
        if (sequence !== this.#artifactDialogSequence || this.#disposed) {
          return;
        }
        const sourceLanguage = renderArtifactTextSource(
          elements.artifactDialogText,
          preview.text,
          artifact,
        );
        this.#artifactDialogTextPreview = preview;
        if (sourceLanguage !== undefined) {
          elements.artifactDialogTextFrame.dataset.syntaxHighlighted = "true";
          elements.artifactDialogTextFrame.dataset.syntaxLanguage =
            sourceLanguage.id;
          this.setArtifactDialogInformation(`${elements.artifactDialog.description} · ${sourceLanguage.label}`);
        }
        elements.artifactDialogTextFrame.hidden = false;
        this.prepareArtifactDialogCopy(artifact, preview);
        if (preview.truncated) {
          elements.artifactDialogStatus.textContent =
            "Preview truncated for responsiveness. Download the exact file to see all content.";
        } else if (preview.text.length === 0) {
          elements.artifactDialogStatus.textContent = "This text file is empty.";
        } else {
          elements.artifactDialogStatus.hidden = true;
        }
      } else {
        this.showArtifactDialogFallback(
          "No inline preview is available for this format. Use Download to save the exact file.",
        );
      }
    } catch {
      if (sequence === this.#artifactDialogSequence && !this.#disposed) {
        if (previewKind === "image") {
          this.#artifactPreviewFailures.add(versionId);
          this.markConnectedArtifactPreviewsUnavailable(versionId);
        }
        if (this.#artifactDialogContent === undefined) {
          elements.artifactDialogDownload.disabled = true;
          this.showArtifactDialogFallback(
            "This file could not be loaded. Try again, or use the direct Download action.",
          );
        } else if (previewKind === "pdf") {
          this.showArtifactDialogFallback(
            "This PDF could not be rendered locally. Download the exact file instead.",
          );
        } else {
          this.showArtifactDialogFallback(
            "This file cannot be shown safely as text. Download the exact file instead.",
          );
        }
      }
    } finally {
      if (sequence === this.#artifactDialogSequence && !this.#disposed) {
        elements.artifactDialogBody.removeAttribute("aria-busy");
      }
    }
  }

  private setArtifactDialogInformation(description: string): void {
    const elements = this.#elements;
    if (elements === undefined) return;
    elements.artifactDialog.setDescription(description);
    setUiTooltip(elements.artifactDialogInfo, `${elements.artifactDialogTitle.textContent} · ${description}`);
  }

  private updateArtifactDialogFileNavigation(): void {
    const elements = this.#elements;
    if (elements === undefined) return;
    const sequence = conversationArtifactPreviewSequence(this.bindings.getSession());
    const identity = this.#artifactDialogCurrentIdentity;
    const currentIndex =
      identity === undefined
        ? -1
        : sequence.findIndex(
            (item) =>
              item.turnId === identity.turnId &&
              item.artifact.versionId === identity.versionId,
          );
    elements.artifactDialogFileNavigation.hidden =
      currentIndex < 0 || sequence.length <= 1;
    elements.artifactDialogFilePosition.textContent =
      currentIndex < 0
        ? "File"
        : this.bindings.getSession()?.hasMore === true
          ? `Loaded file ${currentIndex + 1} / ${sequence.length}`
          : `File ${currentIndex + 1} / ${sequence.length}`;
    elements.artifactDialogFilePrevious.disabled = currentIndex <= 0;
    elements.artifactDialogFileNext.disabled =
      currentIndex < 0 || currentIndex >= sequence.length - 1;
    const focused = elements.artifactDialog.body.ownerDocument.activeElement;
    if (
      focused === elements.artifactDialogFilePrevious &&
      elements.artifactDialogFilePrevious.disabled &&
      !elements.artifactDialogFileNext.disabled
    ) {
      elements.artifactDialogFileNext.focus({ preventScroll: true });
    } else if (
      focused === elements.artifactDialogFileNext &&
      elements.artifactDialogFileNext.disabled &&
      !elements.artifactDialogFilePrevious.disabled
    ) {
      elements.artifactDialogFilePrevious.focus({ preventScroll: true });
    }
  }

  private prepareArtifactDialogCopy(
    artifact: ImportedLocalArtifact,
    preview: { readonly text: string; readonly truncated: boolean },
  ): void {
    const elements = this.#elements;
    if (elements === undefined) return;
    const label = preview.truncated
      ? `Copy visible preview text from ${artifact.displayName}`
      : `Copy text preview from ${artifact.displayName}`;
    elements.artifactDialogCopy.hidden = false;
    elements.artifactDialogCopy.disabled = preview.text.length === 0;
    elements.artifactDialogCopy.setAttribute("aria-label", label);
    setUiTooltip(
      elements.artifactDialogCopy,
      preview.truncated
        ? `${label}; the full file is not loaded in this preview`
        : label,
    );
  }

  private async copyArtifactDialogText(): Promise<void> {
    const elements = this.#elements;
    const preview = this.#artifactDialogTextPreview;
    if (
      elements === undefined ||
      preview === undefined ||
      preview.text.length === 0 ||
      elements.artifactDialogCopy.disabled ||
      this.#disposed
    ) {
      return;
    }
    const sequence = this.#artifactDialogSequence;
    elements.artifactDialogCopy.disabled = true;
    elements.artifactDialogCopy.dataset.state = "working";
    elements.artifactDialogCopyStatus.textContent = "";
    try {
      await writeClipboardText(preview.text, elements.artifactDialog.body);
      if (sequence !== this.#artifactDialogSequence || this.#disposed) return;
      setMessageActionState(elements.artifactDialogCopy, "done");
      elements.artifactDialogCopyStatus.textContent = preview.truncated
        ? "Copied the visible preview text. Download the file for its remaining content."
        : "Copied the file preview text.";
    } catch {
      if (sequence !== this.#artifactDialogSequence || this.#disposed) return;
      setMessageActionState(elements.artifactDialogCopy, "error");
      elements.artifactDialogCopyStatus.textContent =
        "The file preview text could not be copied.";
    } finally {
      if (sequence === this.#artifactDialogSequence && !this.#disposed) {
        elements.artifactDialogCopy.disabled = false;
      }
    }
  }

  private async changeArtifactPdfPage(offset: -1 | 1): Promise<void> {
    const preview = this.#artifactPdfPreview;
    if (preview === undefined) return;
    const nextPage = Math.min(
      preview.pageCount,
      Math.max(1, this.#artifactPdfPage + offset),
    );
    if (nextPage === this.#artifactPdfPage) return;
    this.#artifactPdfPage = nextPage;
    if (this.#elements !== undefined) this.#elements.artifactDialogPdfViewport.scrollTop = 0;
    await this.renderArtifactPdfPage(this.#artifactDialogSequence);
  }

  private zoomArtifactPdf(direction: -1 | 1): void {
    if (this.#artifactPdfPreview === undefined) return;
    const steps = [0.25, 0.5, 0.75, 1, 1.25, 1.5, 2, 2.5, 3, this.#artifactPdfMaxScale];
    const current = this.#artifactPdfRenderedScale;
    this.#artifactPdfScale = direction > 0
      ? steps.find(value => value > current + 0.001) ?? this.#artifactPdfMaxScale
      : steps.reverse().find(value => value < current - 0.001) ?? Math.min(0.25, current);
    void this.renderArtifactPdfPage(this.#artifactDialogSequence);
  }

  private async renderArtifactPdfPage(dialogSequence: number): Promise<void> {
    const elements = this.#elements;
    const preview = this.#artifactPdfPreview;
    const controller = this.#artifactPdfAbort;
    if (
      elements === undefined ||
      preview === undefined ||
      controller === undefined
    ) {
      return;
    }
    const pageNumber = this.#artifactPdfPage;
    const renderSequence = ++this.#artifactPdfRenderSequence;
    elements.artifactDialogPdfPrevious.disabled = true;
    elements.artifactDialogPdfNext.disabled = true;
    elements.artifactDialogPdfZoomOut.disabled = true;
    elements.artifactDialogPdfZoomIn.disabled = true;
    elements.artifactDialogPdfFit.disabled = true;
    elements.artifactDialogStatus.hidden = false;
    elements.artifactDialogStatus.textContent =
      `Rendering PDF page ${pageNumber} of ${preview.pageCount}…`;
    elements.artifactDialogBody.setAttribute("aria-busy", "true");
    try {
      const viewportWidth = elements.artifactDialogPdfViewport.clientWidth;
      this.#artifactPdfViewportWidth = viewportWidth;
      const previousScale = this.#artifactPdfRenderedScale;
      const result = await preview.renderPage({
        pageNumber,
        canvas: elements.artifactDialogPdfCanvas,
        maxCssWidth: Math.max(1, viewportWidth > 0 ? viewportWidth - 24 : 960),
        scale: this.#artifactPdfScale,
        devicePixelRatio: window.devicePixelRatio,
        signal: controller.signal,
      });
      if (
        dialogSequence !== this.#artifactDialogSequence ||
        renderSequence !== this.#artifactPdfRenderSequence ||
        controller.signal.aborted ||
        this.#artifactPdfPreview !== preview ||
        this.#disposed
      ) {
        return;
      }
      elements.artifactDialogPdfPage.textContent =
        `Page ${pageNumber} / ${preview.pageCount}`;
      const displayName = this.#artifactDialogContent?.artifact.displayName;
      elements.artifactDialogPdfCanvas.setAttribute(
        "aria-label",
        `Rendered PDF page ${pageNumber} of ${preview.pageCount}${displayName === undefined ? "" : ` from ${displayName}`}`,
      );
      elements.artifactDialogPdfPrevious.disabled = pageNumber <= 1;
      elements.artifactDialogPdfNext.disabled = pageNumber >= preview.pageCount;
      this.#artifactPdfRenderedScale = result.scale;
      this.#artifactPdfMaxScale = result.maxScale;
      elements.artifactDialogPdfZoom.textContent = `${Math.round(result.scale * 100)}%`;
      elements.artifactDialogPdfZoomOut.disabled = result.scale <= 0.25;
      elements.artifactDialogPdfZoomIn.disabled = result.scale >= result.maxScale - 0.001;
      elements.artifactDialogPdfFit.disabled = false;
      elements.artifactDialogPdfFit.setAttribute("aria-pressed", String(this.#artifactPdfScale === undefined));
      elements.artifactDialogPdfViewport.scrollTop *= result.scale / previousScale;
      elements.artifactDialogPdfViewport.scrollLeft *= result.scale / previousScale;
      elements.artifactDialogStatus.hidden = true;
    } catch {
      if (
        dialogSequence !== this.#artifactDialogSequence ||
        renderSequence !== this.#artifactPdfRenderSequence ||
        controller.signal.aborted ||
        this.#disposed
      ) {
        return;
      }
      this.showArtifactDialogFallback(
        "This PDF could not be rendered locally. Download the exact file instead.",
      );
    } finally {
      if (
        dialogSequence === this.#artifactDialogSequence &&
        renderSequence === this.#artifactPdfRenderSequence &&
        !this.#disposed
      ) {
        elements.artifactDialogBody.removeAttribute("aria-busy");
      }
    }
  }

  private releaseArtifactPdfPreview(): void {
    this.#artifactPdfResize?.disconnect();
    this.#artifactPdfResize = undefined;
    this.#artifactPdfAbort?.abort();
    this.#artifactPdfAbort = undefined;
    this.#artifactPdfRenderSequence += 1;
    this.#artifactPdfPage = 1;
    this.#artifactPdfScale = undefined;
    this.#artifactPdfRenderedScale = 1;
    this.#artifactPdfMaxScale = 4;
    this.#artifactPdfViewportWidth = 0;
    const preview = this.#artifactPdfPreview;
    this.#artifactPdfPreview = undefined;
    if (preview !== undefined) {
      void preview.destroy().catch(() => undefined);
    }
  }

  private resetArtifactDialogRenderers(): void {
    this.releaseArtifactPdfPreview();
    const elements = this.#elements;
    if (elements === undefined) return;
    this.#artifactDialogTextPreview = undefined;
    elements.artifactDialogBody.removeAttribute("aria-busy");
    elements.artifactDialogBody.removeAttribute("data-preview-kind");
    elements.artifactDialogImage.hidden = true;
    elements.artifactDialogImage.onerror = null;
    elements.artifactDialogImage.onload = null;
    elements.artifactDialogImage.removeAttribute("src");
    elements.artifactDialogImage.alt = "";
    elements.artifactDialogPdf.hidden = true;
    elements.artifactDialogPdfControls.hidden = true;
    elements.artifactDialogPdfCanvas.width = 0;
    elements.artifactDialogPdfCanvas.height = 0;
    elements.artifactDialogPdfCanvas.removeAttribute("style");
    elements.artifactDialogPdfCanvas.setAttribute(
      "aria-label",
      "Rendered PDF page",
    );
    elements.artifactDialogPdfPage.textContent = "Page 1 / 1";
    elements.artifactDialogPdfPrevious.disabled = true;
    elements.artifactDialogPdfNext.disabled = true;
    elements.artifactDialogPdfZoomOut.disabled = true;
    elements.artifactDialogPdfZoomIn.disabled = true;
    elements.artifactDialogPdfFit.disabled = true;
    elements.artifactDialogPdfFit.setAttribute("aria-pressed", "true");
    elements.artifactDialogPdfZoom.textContent = "";
    elements.artifactDialogTextFrame.hidden = true;
    delete elements.artifactDialogTextFrame.dataset.syntaxHighlighted;
    delete elements.artifactDialogTextFrame.dataset.syntaxLanguage;
    resetArtifactTextSource(elements.artifactDialogText);
    elements.artifactDialogCopy.hidden = true;
    elements.artifactDialogCopy.disabled = true;
    delete elements.artifactDialogCopy.dataset.state;
    elements.artifactDialogCopy.setAttribute(
      "aria-label",
      "Copy preview text",
    );
    setUiTooltip(elements.artifactDialogCopy, "Copy preview text");
    elements.artifactDialogCopyStatus.textContent = "";
    elements.artifactDialogFallback.hidden = true;
    elements.artifactDialogStatus.hidden = false;
  }

  private showArtifactDialogFallback(message: string): void {
    const elements = this.#elements;
    if (elements === undefined) return;
    elements.artifactDialogBody.removeAttribute("aria-busy");
    elements.artifactDialogImage.hidden = true;
    elements.artifactDialogImage.onerror = null;
    elements.artifactDialogImage.onload = null;
    elements.artifactDialogImage.removeAttribute("src");
    elements.artifactDialogPdf.hidden = true;
    elements.artifactDialogPdfControls.hidden = true;
    this.releaseArtifactPdfPreview();
    elements.artifactDialogPdfPrevious.disabled = true;
    elements.artifactDialogPdfNext.disabled = true;
    elements.artifactDialogTextFrame.hidden = true;
    this.#artifactDialogTextPreview = undefined;
    delete elements.artifactDialogTextFrame.dataset.syntaxHighlighted;
    delete elements.artifactDialogTextFrame.dataset.syntaxLanguage;
    resetArtifactTextSource(elements.artifactDialogText);
    elements.artifactDialogCopy.hidden = true;
    elements.artifactDialogCopy.disabled = true;
    delete elements.artifactDialogCopy.dataset.state;
    elements.artifactDialogCopyStatus.textContent = "";
    elements.artifactDialogFallback.hidden = false;
    elements.artifactDialogStatus.textContent = message;
    elements.artifactDialogStatus.hidden = false;
  }

  private restoreArtifactDialogFocus(): void {
    const trigger = this.#artifactDialogTrigger;
    const fallback = this.#artifactDialogFallbackFocus;
    const identity = this.#artifactDialogTriggerIdentity;
    this.#artifactDialogTrigger = undefined;
    this.#artifactDialogFallbackFocus = undefined;
    this.#artifactDialogTriggerIdentity = undefined;
    if (trigger?.isConnected && !trigger.closest("[hidden], [inert], :disabled")) {
      trigger.focus({ preventScroll: true });
      return;
    }
    if (identity === undefined) {
      const control = fallback?.();
      if (control?.isConnected && !control.closest("[hidden], [inert], :disabled")) control.focus({ preventScroll: true });
      return;
    }
    const replacement = Array.from(
      this.#elements?.history.querySelectorAll<HTMLButtonElement>(
        'button[data-artifact-preview-action="open"], button[data-output-artifact-action="preview"]',
      ) ?? [],
    ).find(
      (button) =>
        button.dataset.turnId === identity.turnId &&
        button.dataset.artifactVersionId === identity.versionId &&
        button.getAttribute("aria-label") === identity.accessibleLabel &&
        artifactPreviewTriggerOccurrence(button) === identity.occurrence,
    );
    replacement?.focus({ preventScroll: true });
  }

}

function hydrateArtifactPreview(preview: HTMLButtonElement, url: string): void {
  const image = preview.querySelector<HTMLImageElement>(
    ".agentic-artifact-preview__image",
  );
  const fallback = preview.querySelector<HTMLElement>(
    ".agentic-artifact-preview__file-type",
  );
  if (image === null || fallback === null) return;
  image.src = url;
  image.hidden = false;
  fallback.hidden = true;
  preview.dataset.previewState = "ready";
}

function markArtifactPreviewUnavailable(preview: HTMLButtonElement): void {
  const image = preview.querySelector<HTMLImageElement>(
    ".agentic-artifact-preview__image",
  );
  const fallback = preview.querySelector<HTMLElement>(
    ".agentic-artifact-preview__file-type",
  );
  image?.removeAttribute("src");
  if (image !== null) image.hidden = true;
  if (fallback !== null) fallback.hidden = false;
  preview.dataset.previewState = "unavailable";
}

function openDialog(dialog: DialogController): void {
  dialog.show();
}

function artifactPreviewTriggerOccurrence(
  trigger: HTMLButtonElement,
): "input_thumbnail" | "output_thumbnail" | "output_preview_action" {
  if (trigger.dataset.outputArtifactAction === "preview") {
    return "output_preview_action";
  }
  return trigger.closest(".agentic-turn-attachment") === null
    ? "output_thumbnail"
    : "input_thumbnail";
}
