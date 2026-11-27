import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";
import { pdfPreviewMocks } from "../interactionFixtures/pdfPreviewMock.test.fixture";
import { describe, test, vi, expect } from "vitest";
import { completedSessionTurn, completedSubmission, SESSION_ID, sessionWithTurn, emptySession } from "../interactionFixtures/sessions.test.fixture";
import type { ImportedLocalArtifact, AgentSessionTurn, AgenticViewOperations } from "../../../contracts/agents/agentic";
import { queryButton, waitFor, queryArtifactContextButton, waitForElement, mockObjectUrls } from "../interactionFixtures/browser.test.fixture";
import { PRESET_ID, SEQUENTIAL_PRESET_ID, SEQUENTIAL_PRESET_REVISION, MODEL_ID } from "../interactionFixtures/profiles.test.fixture";
import type { LocalPdfPreviewRenderOptions } from "../artifacts/presentation/pdfPreview";
describe("Agentic workspace interaction boundary", () => {
  const { disposers, renderAgentic } = createWorkspaceFixture();

  test("an acquired PDF opens through the current spatial turn action and returns focus to its trigger", async () => {
    const base = completedSessionTurn(["Show my files"], completedSubmission());
    const pdf = { position: 1, sessionId: SESSION_ID, turnId: base.turnId,
      artifactId: "pdf-artifact", versionId: "pdf-version", contentObjectId: "pdf-content",
      displayName: "report.pdf", mediaType: "application/pdf", contentSizeBytes: 8 };
    const note = { ...pdf, position: 2, artifactId: "note-artifact", versionId: "note-version",
      contentObjectId: "note-content", displayName: "note.txt", mediaType: "text/plain", contentSizeBytes: 4 };
    const turn = { ...base, acquiredArtifacts: [pdf, note] };
    const read = vi.fn<NonNullable<AgenticViewOperations["getAgentSessionArtifactContent"]>>(async ({ artifact }) =>
      new Blob([artifact.versionId === pdf.versionId ? "%PDF-1.7" : "Note"], { type: artifact.mediaType }));
    disposers.push(mockObjectUrls().disposable);
    const renderPage = vi.fn(async () => ({ cssWidth: 100, cssHeight: 120, pixelWidth: 100, pixelHeight: 120, scale: 1, maxScale: 4 }));
    pdfPreviewMocks.openLocalPdfPreview.mockResolvedValue({ pageCount: 1, renderPage, destroy: vi.fn(async () => {}) });
    const { host, getSpatialSurface } = await renderAgentic({ durableSession: sessionWithTurn(emptySession(), turn),
      getAgentSessionTurn: async () => turn, getAgentSessionArtifactContent: read });
    const trigger = document.createElement("button");
    host.append(trigger);
    trigger.focus();
    expect(read).not.toHaveBeenCalled();
    const surface = getSpatialSurface();
    expect(await surface.previewAcquiredFile!({ target: { sessionId: SESSION_ID, turnId: turn.turnId,
      messageBraneId: turn.outputMessageId! }, sourceRevision: turn.revision, trigger })).toBe(true);
    const dialog = document.querySelector<HTMLElement>(".agentic-artifact-dialog")!;
    await waitFor(() => renderPage.mock.calls.length > 0);
    expect(dialog.textContent).toContain("report.pdf");
    queryButton(dialog, "Next file")!.click();
    await waitFor(() => dialog.textContent?.includes("note.txt") === true);
    expect(read.mock.calls.map(([query]) => query.artifact.versionId)).toEqual(["pdf-version", "note-version"]);
    queryButton(dialog, "Close file preview")!.click();
    await waitFor(() => document.activeElement === trigger);
  });

  test("reopens, prints through trusted browser chrome, and explicitly reuses a durable generated PDF", async () => {
    const baseTurn = completedSessionTurn(
      ["Create a one-page PDF about John von Neumann."],
      completedSubmission(),
    );
    const artifact = {
      position: 1,
      sessionId: SESSION_ID,
      turnId: baseTurn.turnId,
      artifactId: `brane_${"6".repeat(32)}`,
      versionId: `brane_${"7".repeat(32)}`,
      contentObjectId: "b".repeat(64),
      displayName: "john-von-neumann.pdf",
      mediaType: "application/pdf",
      contentSizeBytes: 4,
    } as const;
    const artifactSelector: ImportedLocalArtifact = {
      artifactId: artifact.artifactId,
      versionId: artifact.versionId,
      contentObjectId: artifact.contentObjectId,
      displayName: artifact.displayName,
      mediaType: artifact.mediaType,
      contentSizeBytes: artifact.contentSizeBytes,
    };
    const turn: AgentSessionTurn = {
      ...baseTurn,
      outputArtifacts: [artifact],
    };
    const content = new Blob(["%PDF-1.7"], { type: "application/pdf" });
    const getContent = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionArtifactContent"]>
    >(async () => content);
    const replace = vi.fn();
    const close = vi.fn();
    const focus = vi.fn();
    const print = vi.fn();
    let loadListener: (() => void) | undefined;
    const previewWindow = {
      opener: window,
      close,
      focus,
      print,
      addEventListener: vi.fn((event: string, listener: () => void) => {
        if (event === "load") loadListener = listener;
      }),
      location: { replace },
    } as unknown as Window;
    const open = vi.spyOn(window, "open").mockReturnValue(previewWindow);
    const createObjectURL = vi
      .spyOn(URL, "createObjectURL")
      .mockReturnValue("blob:generated-pdf");
    const renderPdfPage = vi.fn(async (options: LocalPdfPreviewRenderOptions) => ({
      cssWidth: 612,
      cssHeight: 792,
      pixelWidth: 612,
      pixelHeight: 792,
      scale: options.scale ?? 1.5,
      maxScale: 4,
    }));
    const destroyPdf = vi.fn(async () => undefined);
    pdfPreviewMocks.openLocalPdfPreview.mockResolvedValue({
      pageCount: 2,
      renderPage: renderPdfPage,
      destroy: destroyPdf,
    });

    try {
      const { host, operations } = await renderAgentic({
        durableSession: sessionWithTurn(emptySession(), turn),
        getAgentSessionArtifactContent: getContent,
      });

      expect(host.textContent).toContain("Files created");
      expect(host.textContent).toContain("john-von-neumann.pdf");
      expect(host.textContent).toContain("application/pdf");

      queryButton(host, "Preview")?.click();
      await waitFor(() => getContent.mock.calls.length === 1);
      const dialog = document.querySelector<HTMLDivElement>(
        ".agentic-artifact-dialog",
      );
      await waitFor(() => dialog?.isConnected === true);
      expect(open).not.toHaveBeenCalled();
      expect(getContent).toHaveBeenCalledWith(
        expect.objectContaining({
          sessionId: SESSION_ID,
          turnId: turn.turnId,
          artifact,
        }),
      );
      expect(createObjectURL).toHaveBeenCalledWith(content);
      const pdf = dialog?.querySelector<HTMLElement>(
        ".agentic-artifact-dialog__pdf",
      );
      await waitFor(() => pdf?.hidden === false);
      expect(pdf?.hidden).toBe(false);
      expect(pdf?.tagName).toBe("SECTION");
      expect(pdf?.querySelector("iframe, object, embed")).toBeNull();
      expect(pdfPreviewMocks.openLocalPdfPreview).toHaveBeenCalledWith(
        content,
        expect.objectContaining({ signal: expect.any(AbortSignal) }),
      );
      expect(renderPdfPage).toHaveBeenCalledWith(
        expect.objectContaining({
          pageNumber: 1,
          canvas: expect.any(HTMLCanvasElement),
          signal: expect.any(AbortSignal),
        }),
      );
      expect(renderPdfPage.mock.calls[0]?.[0].maxCssHeight).toBeUndefined();
      expect(renderPdfPage.mock.calls[0]?.[0].scale).toBeUndefined();
      expect(dialog?.querySelector(".agentic-artifact-dialog__pdf-page")?.textContent)
        .toBe("Page 1 / 2");
      const previous = queryButton(dialog!, "Previous page");
      const next = queryButton(dialog!, "Next page");
      expect(previous?.disabled).toBe(true);
      expect(next?.disabled).toBe(false);
      next?.click();
      await waitFor(() => renderPdfPage.mock.calls.length === 2);
      expect(renderPdfPage.mock.calls[1]?.[0]).toEqual(
        expect.objectContaining({ pageNumber: 2 }),
      );
      expect(dialog?.querySelector(".agentic-artifact-dialog__pdf-page")?.textContent)
        .toBe("Page 2 / 2");
      const canvas = pdf?.querySelector<HTMLCanvasElement>(
        ".agentic-artifact-dialog__pdf-canvas",
      );
      expect(canvas?.getAttribute("role")).toBe("img");
      expect(canvas?.getAttribute("aria-label")).toBe(
        "Rendered PDF page 2 of 2 from john-von-neumann.pdf",
      );
      const zoomIn = queryButton(dialog!, "Zoom in");
      const zoomOut = queryButton(dialog!, "Zoom out");
      const fit = queryButton(dialog!, "Fit to width");
      expect(zoomIn?.dataset.uiTooltip).toBe("Zoom in");
      expect(fit?.getAttribute("aria-pressed")).toBe("true");
      expect(dialog?.querySelector('[aria-label="PDF zoom"]')?.textContent).toBe("150%");
      zoomIn?.click();
      await waitFor(() => renderPdfPage.mock.calls.length === 3 && !zoomOut?.disabled);
      expect(renderPdfPage.mock.calls[2]?.[0]).toMatchObject({ pageNumber: 2, scale: 2 });
      expect(fit?.getAttribute("aria-pressed")).toBe("false");
      expect(dialog?.querySelector('[aria-label="PDF zoom"]')?.textContent).toBe("200%");
      previous?.click();
      await waitFor(() => renderPdfPage.mock.calls.length === 4 && !zoomOut?.disabled);
      expect(renderPdfPage.mock.calls[3]?.[0]).toMatchObject({ pageNumber: 1, scale: 2 });
      zoomOut?.click();
      await waitFor(() => renderPdfPage.mock.calls.length === 5 && !fit?.disabled);
      expect(renderPdfPage.mock.calls[4]?.[0].scale).toBe(1.5);
      fit?.click();
      await waitFor(() => renderPdfPage.mock.calls.length === 6 && !fit?.disabled);
      expect(renderPdfPage.mock.calls[5]?.[0].scale).toBeUndefined();
      expect(fit?.getAttribute("aria-pressed")).toBe("true");
      expect(queryButton(dialog!, "Download")?.disabled).toBe(false);
      expect(replace).not.toHaveBeenCalled();
      expect(close).not.toHaveBeenCalled();

      queryButton(dialog!, "Close file preview")?.click();
      await waitFor(() => !dialog?.isConnected);
      expect(destroyPdf).toHaveBeenCalledTimes(1);
      queryButton(host, "Print…")?.click();
      await waitFor(() => getContent.mock.calls.length === 2);
      expect(open).toHaveBeenCalledTimes(1);
      expect(open).toHaveBeenCalledWith("", "_blank");
      expect(previewWindow.opener).toBeNull();
      expect(queryButton(host, "Print…")?.dataset.uiTooltip).toContain(
        "Printing occurs only after you confirm it",
      );
      expect(print).not.toHaveBeenCalled();
      loadListener?.();
      expect(focus).toHaveBeenCalledTimes(1);
      expect(print).toHaveBeenCalledTimes(1);

      expect(host.querySelector(".agentic-attachment-item")).toBeNull();
      const exclude = queryArtifactContextButton(
        host,
        "Don’t use in next prompt",
      );
      expect(exclude?.dataset.uiTooltip).toContain(
        "remains stored in this conversation",
      );
      expect(exclude?.textContent).toBe("");
      expect(exclude?.querySelector("svg")?.getAttribute("stroke")).toBe(
        "currentColor",
      );
      expect(exclude?.getAttribute("aria-pressed")).toBe("true");
      expect(
        vi.mocked(operations.inspectModelOnlyRunAuthority).mock.calls.at(-1)?.[0]
          .selection.executionProfile,
      ).toBe(
        "agent.run.sequential.conversation_contextual_tools_trusted_host.v5",
      );

      exclude?.focus();
      exclude?.click();
      await waitFor(
        () => queryArtifactContextButton(host, "Use in next prompt") !== null,
      );
      expect(host.querySelector(".agentic-attachment-item")).toBeNull();
      const attachmentStatus = host.querySelector<HTMLElement>(
        ".agentic-attachment-status",
      );
      expect(attachmentStatus?.dataset.visible).toBe("false");
      expect(attachmentStatus?.textContent).toBe(
        "File excluded from the next prompt.",
      );
      expect(document.activeElement).toBe(
        queryArtifactContextButton(host, "Use in next prompt"),
      );
      await waitFor(
        () =>
          vi.mocked(operations.inspectModelOnlyRunAuthority).mock.calls.at(-1)?.[0]
            .selection.executionProfile ===
          "agent.run.sequential.conversation_tools_trusted_host.v4",
      );
      queryArtifactContextButton(host, "Use in next prompt")?.click();
      await waitFor(
        () =>
          queryArtifactContextButton(host, "Don’t use in next prompt") !==
          null,
      );
      expect(host.querySelector(".agentic-attachment-item")).toBeNull();
      const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
      goal.value = "Make the background black and the text white.";
      goal.dispatchEvent(new Event("input", { bubbles: true }));
      await waitFor(() => queryButton(host, "Send")?.disabled === false);
      queryButton(host, "Send")?.click();
      await waitFor(
        () => vi.mocked(operations.submitAgentSessionTurn!).mock.calls.length === 1,
      );
      expect(operations.submitAgentSessionTurn).toHaveBeenCalledWith({
        sessionId: SESSION_ID,
        presetId: PRESET_ID,
        presetRevision: `rev_${"b".repeat(32)}`,
        sequentialPresetId: SEQUENTIAL_PRESET_ID,
        sequentialPresetRevision: SEQUENTIAL_PRESET_REVISION,
        modelId: MODEL_ID,
        goalTextBlocks: ["Make the background black and the text white."],
        attachments: [artifactSelector],
        attachmentEgressConfirmed: true,
        runControls: {
          computerAllowance: 16,
          delegationLifetimeSeconds: 1800,
          responseOperators: null,
        },
        signal: expect.any(AbortSignal),
      });
    } finally {
      open.mockRestore();
      createObjectURL.mockRestore();
    }
  });

  test("keeps exact download available when a claimed PDF fails its mismatch gate", async () => {
    const baseTurn = completedSessionTurn(
      ["Create a PDF."],
      completedSubmission(),
    );
    const artifact = {
      position: 1,
      sessionId: SESSION_ID,
      turnId: baseTurn.turnId,
      artifactId: `brane_${"b".repeat(32)}`,
      versionId: `brane_${"c".repeat(32)}`,
      contentObjectId: "6".repeat(64),
      displayName: "mismatched.pdf",
      mediaType: "application/pdf",
      contentSizeBytes: 20,
    } as const;
    const objectUrls = mockObjectUrls();
    disposers.push(objectUrls.disposable);
    const { host } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), {
        ...baseTurn,
        outputArtifacts: [artifact],
      }),
      getAgentSessionArtifactContent: vi.fn(async () =>
        new Blob(["<html>not PDF</html>"], { type: "application/pdf" }),
      ),
    });

    queryButton(host, "Preview")?.click();
    const dialog = await waitForElement<HTMLDivElement>(
      host,
      ".agentic-artifact-dialog[data-expanded]",
    );
    await waitFor(() =>
      dialog.textContent?.includes("does not contain a recognizable PDF"),
    );
    expect(pdfPreviewMocks.openLocalPdfPreview).not.toHaveBeenCalled();
    expect(queryButton(dialog, "Download")?.disabled).toBe(false);
    expect(dialog.querySelector("iframe, object, embed")).toBeNull();
  });

  test("offers exact download from the preview panel for an unsupported binary", async () => {
    const baseTurn = completedSessionTurn(
      ["Create a binary artifact."],
      completedSubmission(),
    );
    const artifact = {
      position: 1,
      sessionId: SESSION_ID,
      turnId: baseTurn.turnId,
      artifactId: `brane_${"9".repeat(32)}`,
      versionId: `brane_${"a".repeat(32)}`,
      contentObjectId: "5".repeat(64),
      displayName: "payload.bin",
      mediaType: "application/octet-stream",
      contentSizeBytes: 3,
    } as const;
    const content = new Blob([new Uint8Array([0, 1, 2])], {
      type: artifact.mediaType,
    });
    const objectUrls = mockObjectUrls();
    disposers.push(objectUrls.disposable);
    const linkClick = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => undefined);
    try {
      const { host } = await renderAgentic({
        durableSession: sessionWithTurn(emptySession(), {
          ...baseTurn,
          outputArtifacts: [artifact],
        }),
        getAgentSessionArtifactContent: vi.fn(async () => content),
      });

      queryButton(host, "Preview")?.click();
      const dialog = await waitForElement<HTMLDivElement>(
        host,
        ".agentic-artifact-dialog[data-expanded]",
      );
      await waitFor(() => queryButton(dialog, "Download")?.disabled === false);
      expect(dialog.textContent).toContain(
        "No inline preview is available for this format.",
      );
      expect(
        dialog.querySelector<HTMLElement>(".agentic-artifact-dialog__fallback")
          ?.hidden,
      ).toBe(false);
      expect(
        dialog.querySelector<HTMLIFrameElement>(".agentic-artifact-dialog__pdf")
          ?.hidden,
      ).toBe(true);
      expect(
        dialog.querySelector<HTMLElement>(".agentic-artifact-dialog__text-frame")
          ?.hidden,
      ).toBe(true);
      queryButton(dialog, "Download")?.click();
      expect(linkClick).toHaveBeenCalledTimes(1);
    } finally {
      linkClick.mockRestore();
    }
  });
});
