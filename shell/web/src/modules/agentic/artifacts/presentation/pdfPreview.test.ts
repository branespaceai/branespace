import { describe, expect, test, vi } from "vitest";

const pdfJsMocks = vi.hoisted(() => ({
  getDocument: vi.fn(),
  workerOptions: { workerSrc: "" },
}));

vi.mock("pdfjs-dist", () => ({
  AnnotationMode: { DISABLE: 0 },
  GlobalWorkerOptions: pdfJsMocks.workerOptions,
  getDocument: pdfJsMocks.getDocument,
}));
vi.mock("pdfjs-dist/build/pdf.worker.min.mjs?url", () => ({
  default: "/assets/pdf.worker.test.mjs",
}));

import { openLocalPdfPreview } from "./pdfPreview";

describe("local PDF artifact preview", () => {
  test("renders bounded inert canvas output from exact bytes and destroys its worker", async () => {
    const render = vi.fn(() => ({
      promise: Promise.resolve(),
      cancel: vi.fn(),
    }));
    const cleanup = vi.fn();
    const getPage = vi.fn(async () => ({
      getViewport: ({ scale }: { scale: number }) => ({
        width: 612 * scale,
        height: 792 * scale,
      }),
      render,
      cleanup,
    }));
    const pdfDocument = { numPages: 2, getPage };
    const destroy = vi.fn(async () => undefined);
    pdfJsMocks.getDocument.mockReturnValue({
      promise: Promise.resolve(pdfDocument),
      destroy,
      onPassword: undefined,
    });
    const content = new Blob(["%PDF-1.7\npreview"], {
      type: "application/pdf",
    });

    const preview = await openLocalPdfPreview(content);
    expect(preview.pageCount).toBe(2);
    expect(pdfJsMocks.workerOptions.workerSrc).toBe(
      "/assets/pdf.worker.test.mjs",
    );
    const options = pdfJsMocks.getDocument.mock.calls[0]?.[0];
    expect(options).toEqual(
      expect.objectContaining({
        data: expect.any(Uint8Array),
        disableAutoFetch: true,
        disableFontFace: true,
        disableRange: true,
        disableStream: true,
        enableHWA: false,
        enableXfa: false,
        isImageDecoderSupported: false,
        isOffscreenCanvasSupported: false,
        stopAtErrors: true,
        useSystemFonts: false,
        useWasm: false,
        useWorkerFetch: false,
      }),
    );
    expect(options).not.toHaveProperty("url");
    expect(options).not.toHaveProperty("docBaseUrl");
    expect(options).not.toHaveProperty("cMapUrl");
    expect(options).not.toHaveProperty("standardFontDataUrl");
    expect(options).not.toHaveProperty("wasmUrl");

    const canvas = document.createElement("canvas");
    const result = await preview.renderPage({
      pageNumber: 1,
      canvas,
      maxCssWidth: 800,
      maxCssHeight: 700,
      devicePixelRatio: 3,
    });
    expect(result.pageNumber).toBe(1);
    expect(result.pixelWidth * result.pixelHeight).toBeLessThanOrEqual(
      8 * 1024 * 1024,
    );
    expect(getPage).toHaveBeenCalledWith(1);
    expect(render).toHaveBeenCalledWith(
      expect.objectContaining({
        annotationMode: 0,
        background: "#ffffff",
        canvas,
        intent: "display",
      }),
    );
    expect(cleanup).toHaveBeenCalledTimes(1);

    const fitted = await preview.renderPage({ pageNumber: 1, canvas, maxCssWidth: 900 });
    expect(fitted.cssWidth).toBeCloseTo(900);
    expect(fitted.cssHeight).toBeGreaterThan(1_100);
    expect(fitted.scale).toBeCloseTo(900 / 612);
    const zoomed = await preview.renderPage({ pageNumber: 2, canvas, maxCssWidth: 900, scale: 4, devicePixelRatio: 2 });
    expect(zoomed.cssWidth).toBe(2448);
    expect(zoomed.scale).toBe(4);
    expect(zoomed.pixelWidth * zoomed.pixelHeight).toBeLessThanOrEqual(8 * 1024 * 1024);
    expect(Math.max(zoomed.pixelWidth, zoomed.pixelHeight)).toBeLessThanOrEqual(4096);
    await expect(preview.renderPage({ pageNumber: 1, canvas, maxCssWidth: 900, scale: Infinity })).rejects.toThrow("scale");

    await preview.destroy();
    await preview.destroy();
    expect(destroy).toHaveBeenCalledTimes(1);
  });

  test("rejects files outside the local preview size boundary before PDF.js parses them", async () => {
    const callsBefore = pdfJsMocks.getDocument.mock.calls.length;
    await expect(openLocalPdfPreview(new Blob([]))).rejects.toThrow(
      "outside the supported size bound",
    );
    expect(pdfJsMocks.getDocument).toHaveBeenCalledTimes(callsBefore);
  });

  test("only the latest queued resize or zoom starts rendering after cancellation", async () => {
    let finish!: () => void;
    const render = vi.fn(() => ({ promise: new Promise<void>(resolve => { finish = resolve; }), cancel: vi.fn(() => finish()) }));
    pdfJsMocks.getDocument.mockReturnValue({
      promise: Promise.resolve({ numPages: 1, getPage: async () => ({
        getViewport: ({ scale }: { scale: number }) => ({ width: 612 * scale, height: 792 * scale }),
        render, cleanup: vi.fn(),
      }) }),
      destroy: vi.fn(async () => undefined),
    });
    const preview = await openLocalPdfPreview(new Blob(["%PDF-1.7"]));
    const options = { pageNumber: 1, canvas: document.createElement("canvas"), maxCssWidth: 900 };
    const first = preview.renderPage(options).catch(error => error.name);
    await vi.waitFor(() => expect(render).toHaveBeenCalledTimes(1));
    const superseded = preview.renderPage({ ...options, scale: 2 }).catch(error => error.name);
    const latest = preview.renderPage({ ...options, scale: 3 });
    await vi.waitFor(() => expect(render).toHaveBeenCalledTimes(2));
    finish();
    expect(await first).toBe("AbortError");
    expect(await superseded).toBe("AbortError");
    expect((await latest).scale).toBe(3);
    await preview.destroy();
  });
});
