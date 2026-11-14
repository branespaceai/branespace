import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import type { AgenticViewOperations, ImportedLocalArtifact } from "../../../../contracts/agents/agentic";
import { buildWorkspace } from "../../workspace/view";
import type { ConversationArtifactPreviewSource } from "./artifactPreview";
import type { LocalPdfPreviewDocument } from "./pdfPreview";
import { ArtifactPresentationController } from "./presentation";

const pdf = vi.hoisted(() => ({ openLocalPdfPreview: vi.fn() }));
vi.mock("./pdfPreview", () => pdf);

const disposers: Array<() => void> = [];
const createObjectURL = vi.fn<typeof URL.createObjectURL>();
const revokeObjectURL = vi.fn<typeof URL.revokeObjectURL>();

describe("view-local artifact presentation ownership", () => {
  beforeEach(() => {
    const BrowserURL = URL;
    let nextUrl = 0;
    createObjectURL.mockReset().mockImplementation(() => `blob:preview-${++nextUrl}`);
    revokeObjectURL.mockReset();
    vi.stubGlobal("URL", class extends BrowserURL {
      static createObjectURL = createObjectURL;
      static revokeObjectURL = revokeObjectURL;
    });
  });

  afterEach(() => {
    for (const dispose of disposers.splice(0).reverse()) dispose();
    pdf.openLocalPdfPreview.mockReset();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    document.body.replaceChildren();
  });

  test("destroys a PDF that finishes opening after its view was disposed", async () => {
    const pending = deferred<LocalPdfPreviewDocument>();
    pdf.openLocalPdfPreview.mockReturnValue(pending.promise);
    const file = artifact("document.pdf", "application/pdf");
    const read = vi.fn<NonNullable<AgenticViewOperations["getAgentSessionArtifactContent"]>>(
      async () => new Blob(["%PDF-1.7\n"], { type: file.mediaType }),
    );
    const { owner, trigger } = fixture([file], read);
    const opening = owner.openPreview(trigger(file));
    await vi.waitFor(() => expect(pdf.openLocalPdfPreview).toHaveBeenCalledOnce());
    const signal = pdf.openLocalPdfPreview.mock.calls[0]?.[1].signal as AbortSignal;

    owner.dispose();
    expect(signal.aborted).toBe(true);
    expect(revokeObjectURL).toHaveBeenCalledExactlyOnceWith("blob:preview-1");
    const document = { pageCount: 1, renderPage: vi.fn(), destroy: vi.fn(async () => {}) };
    pending.resolve(document);
    await opening;

    expect(document.destroy).toHaveBeenCalledOnce();
    expect(document.renderPage).not.toHaveBeenCalled();
    owner.dispose();
    expect(revokeObjectURL).toHaveBeenCalledOnce();
  });

  test("fences a late PDF paint when another exact file owns the dialog", async () => {
    const painting = deferred<Awaited<ReturnType<LocalPdfPreviewDocument["renderPage"]>>>();
    const document = {
      pageCount: 2,
      renderPage: vi.fn(() => painting.promise),
      destroy: vi.fn(async () => {}),
    };
    pdf.openLocalPdfPreview.mockResolvedValue(document);
    const first = artifact("first.pdf", "application/pdf");
    const second = artifact("second.txt", "text/plain");
    const read = vi.fn<NonNullable<AgenticViewOperations["getAgentSessionArtifactContent"]>>(
      async ({ artifact: file }) => new Blob(
        [file.versionId === first.versionId ? "%PDF-1.7\n" : "The current file."],
        { type: file.mediaType },
      ),
    );
    const { owner, elements, trigger } = fixture([first, second], read);
    const opening = owner.openPreview(trigger(first));
    await vi.waitFor(() => expect(document.renderPage).toHaveBeenCalledOnce());

    await owner.openPreview(trigger(second));
    expect(document.destroy).toHaveBeenCalledOnce();
    painting.resolve({ pageNumber: 1, cssWidth: 10, cssHeight: 10, pixelWidth: 10, pixelHeight: 10, scale: 1, maxScale: 4 });
    await opening;

    expect(elements.artifactDialogTitle.textContent).toBe("second.txt");
    expect(elements.artifactDialogText.textContent).toBe("The current file.");
    expect(elements.artifactDialogPdf.hidden).toBe(true);
    expect(elements.artifactDialogStatus.hidden).toBe(true);
    expect(elements.artifactDialogBody.hasAttribute("aria-busy")).toBe(false);
  });

  test("refits resized previews, preserves manual zoom, and resets after closing", async () => {
    let resized!: () => void;
    const disconnect = vi.fn();
    vi.stubGlobal("ResizeObserver", class {
      constructor(callback: () => void) { resized = callback; }
      observe = vi.fn();
      disconnect = disconnect;
    });
    const renderPage = vi.fn<LocalPdfPreviewDocument["renderPage"]>(async options => ({
      pageNumber: options.pageNumber, cssWidth: 600, cssHeight: 800,
      pixelWidth: 600, pixelHeight: 800, scale: options.scale ?? options.maxCssWidth / 600, maxScale: 4,
    }));
    pdf.openLocalPdfPreview.mockImplementation(async () => ({ pageCount: 1, renderPage, destroy: vi.fn(async () => {}) }));
    const file = artifact("document.pdf", "application/pdf");
    const { owner, elements, trigger } = fixture([file], async () => new Blob(["%PDF-1.7\n"]));
    let width = 624;
    Object.defineProperty(elements.artifactDialogPdfViewport, "clientWidth", { get: () => width });
    await owner.openPreview(trigger(file));
    expect(elements.artifactDialogPdfZoom.textContent).toBe("100%");
    width = 824;
    resized();
    await vi.waitFor(() => expect(elements.artifactDialogPdfZoom.textContent).toBe("133%"));
    resized();
    expect(renderPage).toHaveBeenCalledTimes(2);
    elements.artifactDialogPdfZoomIn.click();
    await vi.waitFor(() => expect(elements.artifactDialogPdfZoom.textContent).toBe("150%"));
    width = 424;
    resized();
    expect(renderPage).toHaveBeenCalledTimes(3);
    expect(elements.artifactDialogPdfZoom.textContent).toBe("150%");
    elements.artifactDialog.events.dispatchEvent(new Event("close"));
    expect(disconnect).toHaveBeenCalledOnce();
    await owner.openPreview(trigger(file));
    expect(renderPage.mock.calls.at(-1)?.[0].scale).toBeUndefined();
    expect(elements.artifactDialogPdfFit.getAttribute("aria-pressed")).toBe("true");
    expect(elements.artifactDialogPdfZoom.textContent).toBe("67%");
  });

  test("restores the exact replacement trigger after transcript rerender", async () => {
    const file = artifact("picture.png", "image/png");
    const read = vi.fn<NonNullable<AgenticViewOperations["getAgentSessionArtifactContent"]>>(
      async () => new Blob(["image"], { type: file.mediaType }),
    );
    const { owner, elements, trigger } = fixture([file], read);
    const original = trigger(file);
    await owner.openPreview(original);
    const replacement = original.cloneNode(true) as HTMLButtonElement;
    original.replaceWith(replacement);
    owner.refreshThumbnails();

    elements.artifactDialog.element!.querySelector<HTMLButtonElement>('button[aria-label="Close file preview"]')!.click();

    expect(document.activeElement).toBe(replacement);
    expect(elements.artifactDialog.open).toBe(false);
    expect(read).toHaveBeenCalledOnce();
    expect(replacement.querySelector("img")?.src).toBe("blob:preview-1");
  });

  test("aborting the view revokes previews and retires dialog listeners", async () => {
    const file = artifact("picture.png", "image/png");
    const read = vi.fn<NonNullable<AgenticViewOperations["getAgentSessionArtifactContent"]>>(
      async () => new Blob(["image"], { type: file.mediaType }),
    );
    const { owner, elements, trigger, lifecycle } = fixture([file], read);
    await owner.openPreview(trigger(file));

    lifecycle.abort();
    elements.artifactDialogDownload.click();
    owner.refreshThumbnails();
    owner.dispose();

    expect(createObjectURL).toHaveBeenCalledOnce();
    expect(revokeObjectURL).toHaveBeenCalledExactlyOnceWith("blob:preview-1");
    expect(read).toHaveBeenCalledOnce();
  });
});

function fixture(
  files: readonly ImportedLocalArtifact[],
  readContent: NonNullable<AgenticViewOperations["getAgentSessionArtifactContent"]>,
) {
  const elements = buildWorkspace("artifact-owner-test");
  document.body.append(elements.root);
  disposers.push(() => elements.authorityDialog.dispose(), () => elements.artifactDialog.dispose());
  const view: ConversationArtifactPreviewSource & { readonly hasMore: boolean } = {
    hasMore: false,
    turns: [{
      turnId: "turn",
      acceptedEventSequence: 1,
      attachments: [],
      outputArtifacts: files.map((file, position) => ({ ...file, position })),
    }],
  };
  const lifecycle = new AbortController();
  const owner = new ArtifactPresentationController({
    elements,
    sessionId: "session",
    getSession: () => view,
    readContent,
    signal: lifecycle.signal,
  });
  disposers.push(() => owner.dispose());
  return {
    owner, elements, lifecycle,
    trigger(file: ImportedLocalArtifact) {
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.turnId = "turn";
      button.dataset.artifactVersionId = file.versionId;
      button.dataset.artifactPreviewAction = "open";
      button.dataset.artifactPreviewKind = "image";
      button.setAttribute("aria-label", `Preview ${file.displayName}`);
      const image = document.createElement("img");
      image.className = "agentic-artifact-preview__image";
      const fallback = document.createElement("span");
      fallback.className = "agentic-artifact-preview__file-type";
      button.append(image, fallback);
      elements.history.append(button);
      return button;
    },
  };
}

function artifact(displayName: string, mediaType: string): ImportedLocalArtifact {
  return { artifactId: displayName, versionId: displayName, contentObjectId: displayName,
    contentSizeBytes: 10, displayName, mediaType };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((accept) => { resolve = accept; });
  return { promise, resolve };
}
