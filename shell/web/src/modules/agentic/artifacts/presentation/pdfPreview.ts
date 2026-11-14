import type {
  PDFDocumentLoadingTask,
  PDFDocumentProxy,
  PDFPageProxy,
  RenderTask,
} from "pdfjs-dist";

const MAX_PDF_BYTES = 16 * 1024 * 1024;
const MAX_PDF_PAGES = 2_000;
const MAX_IMAGE_PIXELS = 8 * 1024 * 1024;
const MAX_CANVAS_AREA_BYTES = MAX_IMAGE_PIXELS * 4;
const MAX_CANVAS_PIXELS = 8 * 1024 * 1024;
const MAX_CANVAS_EDGE_PIXELS = 4_096;
const MAX_CSS_EDGE_PIXELS = 4_096;
const MAX_DEVICE_PIXEL_RATIO = 2;

type PdfJs = typeof import("pdfjs-dist");

export interface LocalPdfPreviewRenderOptions {
  readonly pageNumber: number;
  readonly canvas: HTMLCanvasElement;
  readonly maxCssWidth: number;
  readonly maxCssHeight?: number;
  /** Explicit page scale; omitted means fit the available width/height. */
  readonly scale?: number;
  readonly devicePixelRatio?: number;
  readonly signal?: AbortSignal;
}

export interface LocalPdfPreviewRenderResult {
  readonly pageNumber: number;
  readonly cssWidth: number;
  readonly cssHeight: number;
  readonly pixelWidth: number;
  readonly pixelHeight: number;
  readonly scale: number;
  readonly maxScale: number;
}

export interface LocalPdfPreviewDocument {
  readonly pageCount: number;
  renderPage(
    options: LocalPdfPreviewRenderOptions,
  ): Promise<LocalPdfPreviewRenderResult>;
  destroy(): Promise<void>;
}

export interface OpenLocalPdfPreviewOptions {
  readonly signal?: AbortSignal;
}

interface ActiveRender {
  readonly controller: AbortController;
  readonly completion: Promise<void>;
}

let pdfJsPromise: Promise<PdfJs> | undefined;

/**
 * Open one exact, already-local PDF without giving PDF.js a URL or fetch path.
 * The returned document owns its worker and must be destroyed by the caller.
 */
export async function openLocalPdfPreview(
  content: Blob,
  options: OpenLocalPdfPreviewOptions = {},
): Promise<LocalPdfPreviewDocument> {
  if (content.size <= 0 || content.size > MAX_PDF_BYTES) {
    throw new TypeError("PDF preview content is outside the supported size bound.");
  }
  throwIfAborted(options.signal);

  const [pdfJs, buffer] = await Promise.all([
    waitForAbort(loadPdfJs(), options.signal),
    waitForAbort(content.arrayBuffer(), options.signal),
  ]);
  throwIfAborted(options.signal);

  // PDF.js transfers this fresh buffer into its private worker. It receives no
  // URL, base URL, credentials, or external resource roots.
  const loadingTask = pdfJs.getDocument({
    data: new Uint8Array(buffer),
    disableAutoFetch: true,
    disableFontFace: true,
    disableRange: true,
    disableStream: true,
    enableHWA: false,
    enableXfa: false,
    fontExtraProperties: false,
    isImageDecoderSupported: false,
    isOffscreenCanvasSupported: false,
    maxImageSize: MAX_IMAGE_PIXELS,
    canvasMaxAreaInBytes: MAX_CANVAS_AREA_BYTES,
    pdfBug: false,
    stopAtErrors: true,
    useSystemFonts: false,
    useWasm: false,
    useWorkerFetch: false,
  });
  loadingTask.onPassword = (updatePassword: (value: Error) => void) => {
    updatePassword(new Error("Password-protected PDFs are not previewed."));
  };

  const abortLoading = () => {
    void loadingTask.destroy().catch(() => undefined);
  };
  options.signal?.addEventListener("abort", abortLoading, { once: true });
  try {
    const document = await waitForAbort(loadingTask.promise, options.signal);
    throwIfAborted(options.signal);
    if (
      !Number.isSafeInteger(document.numPages) ||
      document.numPages < 1 ||
      document.numPages > MAX_PDF_PAGES
    ) {
      throw new TypeError("PDF preview page count is outside the supported bound.");
    }
    return new PdfPreviewDocument(pdfJs, loadingTask, document);
  } catch (error) {
    await loadingTask.destroy().catch(() => undefined);
    if (options.signal?.aborted === true) throw abortReason(options.signal);
    throw error;
  } finally {
    options.signal?.removeEventListener("abort", abortLoading);
  }
}

class PdfPreviewDocument implements LocalPdfPreviewDocument {
  readonly pageCount: number;
  readonly #pdfJs: PdfJs;
  readonly #loadingTask: PDFDocumentLoadingTask;
  readonly #document: PDFDocumentProxy;
  #activeRender: ActiveRender | undefined;
  #renderSequence = 0;
  #destroyed = false;
  #destroyPromise: Promise<void> | undefined;

  constructor(
    pdfJs: PdfJs,
    loadingTask: PDFDocumentLoadingTask,
    document: PDFDocumentProxy,
  ) {
    this.#pdfJs = pdfJs;
    this.#loadingTask = loadingTask;
    this.#document = document;
    this.pageCount = document.numPages;
  }

  async renderPage(
    options: LocalPdfPreviewRenderOptions,
  ): Promise<LocalPdfPreviewRenderResult> {
    this.requireOpen();
    throwIfAborted(options.signal);
    validateRenderOptions(options, this.pageCount);
    const sequence = ++this.#renderSequence;
    await this.cancelActiveRender();
    if (sequence !== this.#renderSequence) throw abortError();
    this.requireOpen();
    throwIfAborted(options.signal);

    const controller = new AbortController();
    const abortRender = () => controller.abort(abortReason(options.signal));
    options.signal?.addEventListener("abort", abortRender, { once: true });
    const operation = this.renderPageOnce(options, controller.signal);
    const active: ActiveRender = {
      controller,
      completion: operation.then(
        () => undefined,
        () => undefined,
      ),
    };
    this.#activeRender = active;
    try {
      return await operation;
    } finally {
      options.signal?.removeEventListener("abort", abortRender);
      if (this.#activeRender === active) this.#activeRender = undefined;
    }
  }

  destroy(): Promise<void> {
    if (this.#destroyPromise !== undefined) return this.#destroyPromise;
    this.#destroyed = true;
    this.#renderSequence += 1;
    this.#destroyPromise = (async () => {
      await this.cancelActiveRender();
      await this.#loadingTask.destroy();
    })();
    return this.#destroyPromise;
  }

  private async renderPageOnce(
    options: LocalPdfPreviewRenderOptions,
    signal: AbortSignal,
  ): Promise<LocalPdfPreviewRenderResult> {
    let page: PDFPageProxy | undefined;
    let renderTask: RenderTask | undefined;
    const cancelTask = () => renderTask?.cancel(0);
    signal.addEventListener("abort", cancelTask, { once: true });
    try {
      page = await waitForAbort(this.#document.getPage(options.pageNumber), signal);
      throwIfAborted(signal);

      const baseViewport = page.getViewport({ scale: 1 });
      const geometry = boundedRenderGeometry(
        baseViewport.width,
        baseViewport.height,
        options,
      );
      const viewport = page.getViewport({ scale: geometry.renderScale });
      options.canvas.width = geometry.pixelWidth;
      options.canvas.height = geometry.pixelHeight;
      options.canvas.style.width = `${geometry.cssWidth}px`;
      options.canvas.style.height = `${geometry.cssHeight}px`;

      renderTask = page.render({
        annotationMode: this.#pdfJs.AnnotationMode.DISABLE,
        background: "#ffffff",
        canvas: options.canvas,
        intent: "display",
        viewport,
      });
      if (signal.aborted) renderTask.cancel(0);
      await waitForAbort(renderTask.promise, signal);
      throwIfAborted(signal);
      return {
        pageNumber: options.pageNumber,
        cssWidth: geometry.cssWidth,
        cssHeight: geometry.cssHeight,
        pixelWidth: geometry.pixelWidth,
        pixelHeight: geometry.pixelHeight,
        scale: geometry.cssScale,
        maxScale: geometry.maxScale,
      };
    } catch (error) {
      if (signal.aborted) throw abortReason(signal);
      throw error;
    } finally {
      signal.removeEventListener("abort", cancelTask);
      page?.cleanup();
    }
  }

  private async cancelActiveRender(): Promise<void> {
    const active = this.#activeRender;
    if (active === undefined) return;
    active.controller.abort(abortError());
    await active.completion;
    if (this.#activeRender === active) this.#activeRender = undefined;
  }

  private requireOpen(): void {
    if (this.#destroyed) {
      throw new DOMException("PDF preview document is closed.", "InvalidStateError");
    }
  }
}

interface RenderGeometry {
  readonly cssWidth: number;
  readonly cssHeight: number;
  readonly pixelWidth: number;
  readonly pixelHeight: number;
  readonly renderScale: number;
  readonly cssScale: number;
  readonly maxScale: number;
}

function boundedRenderGeometry(
  pageWidth: number,
  pageHeight: number,
  options: LocalPdfPreviewRenderOptions,
): RenderGeometry {
  if (
    !Number.isFinite(pageWidth) ||
    !Number.isFinite(pageHeight) ||
    pageWidth <= 0 ||
    pageHeight <= 0
  ) {
    throw new TypeError("PDF preview page geometry is invalid.");
  }
  const maxCssWidth = Math.min(options.maxCssWidth, MAX_CSS_EDGE_PIXELS);
  const maxCssHeight = Math.min(
    options.maxCssHeight ?? MAX_CSS_EDGE_PIXELS,
    MAX_CSS_EDGE_PIXELS,
  );
  const maxScale = Math.min(4, MAX_CSS_EDGE_PIXELS / pageWidth, MAX_CSS_EDGE_PIXELS / pageHeight);
  const cssScale = Math.min(maxScale, options.scale ?? Math.min(
    maxCssWidth / pageWidth, maxCssHeight / pageHeight,
  ));
  const cssWidth = Math.max(1, pageWidth * cssScale);
  const cssHeight = Math.max(1, pageHeight * cssScale);
  const requestedPixelRatio = Math.min(
    Math.max(options.devicePixelRatio ?? globalThis.devicePixelRatio ?? 1, 1),
    MAX_DEVICE_PIXEL_RATIO,
  );
  const requestedPixelWidth = cssWidth * requestedPixelRatio;
  const requestedPixelHeight = cssHeight * requestedPixelRatio;
  const pixelReduction = Math.min(
    1,
    MAX_CANVAS_EDGE_PIXELS / requestedPixelWidth,
    MAX_CANVAS_EDGE_PIXELS / requestedPixelHeight,
    Math.sqrt(
      MAX_CANVAS_PIXELS / (requestedPixelWidth * requestedPixelHeight),
    ),
  );
  const renderPixelRatio = requestedPixelRatio * pixelReduction;
  const pixelWidth = Math.max(1, Math.floor(cssWidth * renderPixelRatio));
  const pixelHeight = Math.max(1, Math.floor(cssHeight * renderPixelRatio));
  const fittedPixelRatio = Math.min(
    pixelWidth / cssWidth,
    pixelHeight / cssHeight,
  );
  return {
    cssWidth,
    cssHeight,
    pixelWidth,
    pixelHeight,
    renderScale: cssScale * fittedPixelRatio,
    cssScale,
    maxScale,
  };
}

function validateRenderOptions(
  options: LocalPdfPreviewRenderOptions,
  pageCount: number,
): void {
  if (
    !Number.isSafeInteger(options.pageNumber) ||
    options.pageNumber < 1 ||
    options.pageNumber > pageCount
  ) {
    throw new RangeError("PDF preview page number is outside the document.");
  }
  if (!Number.isFinite(options.maxCssWidth) || options.maxCssWidth <= 0) {
    throw new TypeError("PDF preview width must be a positive finite number.");
  }
  if (options.scale !== undefined && (!Number.isFinite(options.scale) || options.scale <= 0 || options.scale > 4)) {
    throw new TypeError("PDF preview scale must be positive and at most four.");
  }
  if (
    options.maxCssHeight !== undefined &&
    (!Number.isFinite(options.maxCssHeight) || options.maxCssHeight <= 0)
  ) {
    throw new TypeError("PDF preview height must be a positive finite number.");
  }
  if (
    options.devicePixelRatio !== undefined &&
    (!Number.isFinite(options.devicePixelRatio) || options.devicePixelRatio <= 0)
  ) {
    throw new TypeError("PDF preview pixel ratio must be a positive finite number.");
  }
}

async function loadPdfJs(): Promise<PdfJs> {
  pdfJsPromise ??= Promise.all([
    import("pdfjs-dist"),
    import("pdfjs-dist/build/pdf.worker.min.mjs?url"),
  ]).then(([pdfJs, worker]) => {
    pdfJs.GlobalWorkerOptions.workerSrc = worker.default;
    return pdfJs;
  }).catch((error: unknown) => {
    pdfJsPromise = undefined;
    throw error;
  });
  return pdfJsPromise;
}

function waitForAbort<T>(
  promise: Promise<T>,
  signal: AbortSignal | undefined,
): Promise<T> {
  if (signal === undefined) return promise;
  if (signal.aborted) return Promise.reject(abortReason(signal));
  return new Promise<T>((resolve, reject) => {
    const abort = () => reject(abortReason(signal));
    signal.addEventListener("abort", abort, { once: true });
    promise.then(
      (value) => {
        signal.removeEventListener("abort", abort);
        resolve(value);
      },
      (error: unknown) => {
        signal.removeEventListener("abort", abort);
        reject(error);
      },
    );
  });
}

function throwIfAborted(signal: AbortSignal | undefined): void {
  if (signal?.aborted === true) throw abortReason(signal);
}

function abortReason(signal: AbortSignal | undefined): unknown {
  return signal?.reason ?? abortError();
}

function abortError(): DOMException {
  return new DOMException("PDF preview was cancelled.", "AbortError");
}
