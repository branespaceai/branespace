import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";
import { pdfPreviewMocks } from "../interactionFixtures/pdfPreviewMock.test.fixture";
import { describe, test, vi, expect } from "vitest";
import { completedSessionTurn, completedSubmission, SESSION_ID, sessionWithTurn, emptySession } from "../interactionFixtures/sessions.test.fixture";
import { mockObjectUrls, queryButton, waitFor, waitForElement, restoreProperty, deferred } from "../interactionFixtures/browser.test.fixture";
import type { AgenticViewOperations } from "../../../contracts/agents/agentic";
describe("Agentic workspace interaction boundary", () => {
  const { disposers, renderAgentic } = createWorkspaceFixture();


  test("renders active generated formats only as inert source text", async () => {
    const baseTurn = completedSessionTurn(
      ["Create an HTML artifact."],
      completedSubmission(),
    );
    const artifact = {
      position: 1,
      sessionId: SESSION_ID,
      turnId: baseTurn.turnId,
      artifactId: `brane_${"7".repeat(32)}`,
      versionId: `brane_${"8".repeat(32)}`,
      contentObjectId: "4".repeat(64),
      displayName: "interactive.html",
      mediaType: "text/html",
      contentSizeBytes: 32,
    } as const;
    const source = "<script>window.hacked = true</script>\n<img src=x onerror=alert(1)>";
    const objectUrls = mockObjectUrls();
    disposers.push(objectUrls.disposable);
    const getContent = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionArtifactContent"]>
    >(async () => new Blob([source], { type: "text/html" }));
    const { host } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), {
        ...baseTurn,
        outputArtifacts: [artifact],
      }),
      getAgentSessionArtifactContent: getContent,
    });

    const card = host.querySelector<HTMLElement>(".agentic-output-artifact");
    expect(card?.querySelector(".agentic-artifact-preview")?.textContent).toBe(
      "HTML",
    );
    expect(queryButton(card!, "Download")).toBeDefined();
    queryButton(card!, "Preview")?.click();
    await waitFor(() => getContent.mock.calls.length === 1);
    const dialog = document.querySelector<HTMLDivElement>(
      ".agentic-artifact-dialog",
    );
    await waitFor(
      () =>
        dialog?.querySelector<HTMLElement>(
          ".agentic-artifact-dialog__text",
        )?.textContent === source,
    );
    expect(dialog?.querySelector("script")).toBeNull();
    expect(
      dialog?.querySelector("img:not(.agentic-artifact-dialog__image)"),
    ).toBeNull();
    expect(
      dialog?.querySelector<HTMLImageElement>(".agentic-artifact-dialog__image")
        ?.hidden,
    ).toBe(true);
    expect(
      dialog?.querySelector<HTMLElement>(".agentic-artifact-dialog__text-frame")
        ?.hidden,
    ).toBe(false);
    const textViewport = dialog?.querySelector<HTMLElement>(
      ".agentic-artifact-dialog__text-viewport",
    );
    expect(textViewport?.tabIndex).toBe(0);
    expect(textViewport?.getAttribute("aria-label")).toContain("Scroll");
  });

  test("highlights and copies source while browsing unique conversation files", async () => {
    const baseTurn = completedSessionTurn(
      ["Create a small source bundle."],
      completedSubmission(),
    );
    const sourceArtifact = {
      position: 1,
      sessionId: SESSION_ID,
      turnId: baseTurn.turnId,
      artifactId: `brane_${"1".repeat(32)}`,
      versionId: `brane_${"2".repeat(32)}`,
      contentObjectId: "1".repeat(64),
      displayName: "HELLO.CPP",
      mediaType: "text/x-c",
      contentSizeBytes: 31,
    } as const;
    const notesArtifact = {
      position: 2,
      sessionId: SESSION_ID,
      turnId: baseTurn.turnId,
      artifactId: `brane_${"3".repeat(32)}`,
      versionId: `brane_${"4".repeat(32)}`,
      contentObjectId: "2".repeat(64),
      displayName: "README.TXT",
      mediaType: "text/plain",
      contentSizeBytes: 18,
    } as const;
    const pdfArtifact = {
      position: 3,
      sessionId: SESSION_ID,
      turnId: baseTurn.turnId,
      artifactId: `brane_${"5".repeat(32)}`,
      versionId: `brane_${"6".repeat(32)}`,
      contentObjectId: "3".repeat(64),
      displayName: "manual.pdf",
      mediaType: "application/pdf",
      contentSizeBytes: 8,
    } as const;
    const source = "#include <iostream>\nint main() { return 0; }";
    const notes = "Build with BCC 5.02";
    const getContent = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionArtifactContent"]>
    >(async ({ artifact }) => {
      if (artifact.versionId === sourceArtifact.versionId) {
        return new Blob([source], { type: artifact.mediaType });
      }
      if (artifact.versionId === notesArtifact.versionId) {
        return new Blob([notes], { type: artifact.mediaType });
      }
      return new Blob(["%PDF-1.7"], { type: artifact.mediaType });
    });
    const renderPdfPage = vi.fn(async () => ({
      cssWidth: 612,
      cssHeight: 792,
      pixelWidth: 612,
      pixelHeight: 792,
    }));
    pdfPreviewMocks.openLocalPdfPreview.mockResolvedValue({
      pageCount: 2,
      renderPage: renderPdfPage,
      destroy: vi.fn(async () => undefined),
    });
    const clipboardWrite = vi.fn(async (_text: string) => undefined);
    const clipboardDescriptor = Object.getOwnPropertyDescriptor(
      navigator,
      "clipboard",
    );
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: clipboardWrite },
    });
    const objectUrls = mockObjectUrls();
    disposers.push(objectUrls.disposable);

    try {
      const { host } = await renderAgentic({
        durableSession: sessionWithTurn(emptySession(), {
          ...baseTurn,
          outputArtifacts: [sourceArtifact, notesArtifact, pdfArtifact],
        }),
        getAgentSessionArtifactContent: getContent,
      });

      const opener = host.querySelector<HTMLButtonElement>(
        'button[aria-label="Preview file: HELLO.CPP"]',
      );
      opener?.focus();
      opener?.click();
      const dialog = await waitForElement<HTMLDivElement>(
        host,
        ".agentic-artifact-dialog[data-expanded]",
      );
      await waitFor(
        () =>
          dialog.querySelector<HTMLElement>(
            ".agentic-artifact-dialog__text",
          )?.textContent === source,
      );
      const sourceCode = dialog.querySelector<HTMLElement>(
        ".agentic-artifact-dialog__text",
      );
      expect(sourceCode?.classList.contains("hljs")).toBe(true);
      expect(sourceCode?.classList.contains("language-cpp")).toBe(true);
      expect(sourceCode?.querySelector(".hljs-keyword")).not.toBeNull();
      expect(dialog.textContent).toContain("C++");
      expect(
        dialog.querySelector(".agentic-artifact-dialog__file-position")
          ?.textContent,
      ).toBe("File 1 / 3");
      const previousFile = dialog.querySelector<HTMLButtonElement>(
        'button[aria-label="Previous file"]',
      );
      const nextFile = dialog.querySelector<HTMLButtonElement>(
        'button[aria-label="Next file"]',
      );
      expect(previousFile?.disabled).toBe(true);
      expect(nextFile?.disabled).toBe(false);

      const copy = dialog.querySelector<HTMLButtonElement>(
        'button[aria-label="Copy text preview from HELLO.CPP"]',
      );
      const textFrame = sourceCode?.closest(
        ".agentic-artifact-dialog__text-frame",
      );
      const textViewport = sourceCode?.closest(
        ".agentic-artifact-dialog__text-viewport",
      );
      expect(copy?.hidden).toBe(false);
      expect(textViewport?.parentElement).toBe(textFrame);
      expect(sourceCode?.parentElement).toBe(textViewport);
      expect(copy?.closest(".br-dialog-window__header")).not.toBeNull();
      expect(
        copy?.closest(".agentic-artifact-dialog__text-viewport"),
      ).toBeNull();
      expect(copy?.classList.contains("br-icon-button")).toBe(true);
      expect(copy?.dataset.uiTooltip).toBe(
        "Copy text preview from HELLO.CPP",
      );
      expect(copy?.querySelector("svg")?.getAttribute("aria-hidden")).toBe(
        "true",
      );
      copy?.click();
      await waitFor(() => copy?.dataset.state === "done");
      expect(clipboardWrite).toHaveBeenCalledWith(source);
      expect(
        dialog.querySelector(".agentic-artifact-dialog__copy-status")
          ?.textContent,
      ).toBe("Copied the file preview text.");

      nextFile?.focus();
      nextFile?.click();
      await waitFor(() => dialog.querySelector(".br-dialog-window__title")?.textContent === "README.TXT");
      await waitFor(
        () =>
          dialog.querySelector<HTMLElement>(
            ".agentic-artifact-dialog__text",
          )?.textContent === notes,
      );
      expect(
        dialog
          .querySelector(".agentic-artifact-dialog__text")
          ?.classList.contains("hljs"),
      ).toBe(false);
      expect(
        dialog.querySelector(".agentic-artifact-dialog__file-position")
          ?.textContent,
      ).toBe("File 2 / 3");

      nextFile?.focus();
      nextFile?.click();
      await waitFor(() => dialog.querySelector(".br-dialog-window__title")?.textContent === "manual.pdf");
      await waitFor(
        () =>
          dialog.querySelector<HTMLElement>(".agentic-artifact-dialog__pdf")
            ?.hidden === false,
      );
      expect(
        dialog.querySelector<HTMLButtonElement>(
          ".agentic-artifact-dialog__copy",
        )?.hidden,
      ).toBe(true);
      expect(
        dialog.querySelector(".agentic-artifact-dialog__file-position")
          ?.textContent,
      ).toBe("File 3 / 3");
      expect(nextFile?.disabled).toBe(true);
      expect(previousFile?.disabled).toBe(false);
      expect(document.activeElement).toBe(previousFile);
      expect(
        dialog.querySelector<HTMLButtonElement>(
          ".agentic-artifact-dialog__pdf-navigation",
        )?.getAttribute("aria-label"),
      ).not.toBe("Previous file");
      expect(renderPdfPage).toHaveBeenCalledWith(
        expect.objectContaining({ pageNumber: 1 }),
      );

      queryButton(dialog, "Close file preview")?.click();
      await waitFor(() => document.activeElement === opener);
    } finally {
      restoreProperty(navigator, "clipboard", clipboardDescriptor);
    }
  });

  test("does not apply stale clipboard feedback after file navigation", async () => {
    const baseTurn = completedSessionTurn(
      ["Create text and binary files."],
      completedSubmission(),
    );
    const textArtifact = {
      position: 1,
      sessionId: SESSION_ID,
      turnId: baseTurn.turnId,
      artifactId: `brane_${"7".repeat(32)}`,
      versionId: `brane_${"8".repeat(32)}`,
      contentObjectId: "4".repeat(64),
      displayName: "notes.md",
      mediaType: "text/markdown",
      contentSizeBytes: 7,
    } as const;
    const binaryArtifact = {
      position: 2,
      sessionId: SESSION_ID,
      turnId: baseTurn.turnId,
      artifactId: `brane_${"9".repeat(32)}`,
      versionId: `brane_${"a".repeat(32)}`,
      contentObjectId: "5".repeat(64),
      displayName: "payload.bin",
      mediaType: "application/octet-stream",
      contentSizeBytes: 3,
    } as const;
    const clipboard = deferred<void>();
    const clipboardDescriptor = Object.getOwnPropertyDescriptor(
      navigator,
      "clipboard",
    );
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: vi.fn(() => clipboard.promise) },
    });
    const objectUrls = mockObjectUrls();
    disposers.push(objectUrls.disposable);

    try {
      const { host } = await renderAgentic({
        durableSession: sessionWithTurn(emptySession(), {
          ...baseTurn,
          outputArtifacts: [textArtifact, binaryArtifact],
        }),
        getAgentSessionArtifactContent: vi.fn(async ({ artifact }) =>
          artifact.versionId === textArtifact.versionId
            ? new Blob(["# Notes"], { type: artifact.mediaType })
            : new Blob([new Uint8Array([0, 1, 2])], {
                type: artifact.mediaType,
              }),
        ),
      });
      host.querySelector<HTMLButtonElement>(
        'button[aria-label="Preview file: notes.md"]',
      )?.click();
      const dialog = await waitForElement<HTMLDivElement>(
        host,
        ".agentic-artifact-dialog[data-expanded]",
      );
      const copy = await waitForElement<HTMLButtonElement>(
        dialog,
        'button[aria-label="Copy text preview from notes.md"]',
      );
      copy.click();
      await waitFor(() => copy.dataset.state === "working");
      dialog
        .querySelector<HTMLButtonElement>('button[aria-label="Next file"]')
        ?.click();
      await waitFor(() => dialog.querySelector(".br-dialog-window__title")?.textContent === "payload.bin");
      clipboard.resolve();
      await clipboard.promise;
      await new Promise((resolve) => window.setTimeout(resolve, 0));

      expect(copy.hidden).toBe(true);
      expect(copy.dataset.state).toBeUndefined();
      expect(
        dialog.querySelector(".agentic-artifact-dialog__copy-status")
          ?.textContent,
      ).toBe("");
      expect(dialog.textContent).toContain(
        "No inline preview is available for this format.",
      );
    } finally {
      restoreProperty(navigator, "clipboard", clipboardDescriptor);
    }
  });

  test("keeps legacy text copying inside the modal and restores focus", async () => {
    const baseTurn = completedSessionTurn(
      ["Create a text file."],
      completedSubmission(),
    );
    const artifact = {
      position: 1,
      sessionId: SESSION_ID,
      turnId: baseTurn.turnId,
      artifactId: `brane_${"b".repeat(32)}`,
      versionId: `brane_${"c".repeat(32)}`,
      contentObjectId: "6".repeat(64),
      displayName: "legacy.txt",
      mediaType: "text/plain",
      contentSizeBytes: 6,
    } as const;
    const clipboardDescriptor = Object.getOwnPropertyDescriptor(
      navigator,
      "clipboard",
    );
    const execCommandDescriptor = Object.getOwnPropertyDescriptor(
      document,
      "execCommand",
    );
    Reflect.deleteProperty(navigator, "clipboard");
    let dialog: HTMLDivElement | undefined;
    const execCommand = vi.fn(() => {
      const field = dialog?.querySelector<HTMLTextAreaElement>("textarea");
      return field?.value === "legacy";
    });
    Object.defineProperty(document, "execCommand", {
      configurable: true,
      value: execCommand,
    });
    const objectUrls = mockObjectUrls();
    disposers.push(objectUrls.disposable);

    try {
      const rendered = await renderAgentic({
        durableSession: sessionWithTurn(emptySession(), {
          ...baseTurn,
          outputArtifacts: [artifact],
        }),
        getAgentSessionArtifactContent: vi.fn(async () =>
          new Blob(["legacy"], { type: artifact.mediaType }),
        ),
      });
      rendered.host.querySelector<HTMLButtonElement>(
        'button[aria-label="Preview file: legacy.txt"]',
      )?.click();
      dialog = await waitForElement<HTMLDivElement>(
        document.body,
        ".agentic-artifact-dialog[data-expanded]",
      );
      const copy = await waitForElement<HTMLButtonElement>(
        dialog,
        'button[aria-label="Copy text preview from legacy.txt"]',
      );
      await waitFor(() => copy.disabled === false);
      copy.focus();
      copy.click();
      await waitFor(() => copy.dataset.state === "done");

      expect(execCommand).toHaveBeenCalledWith("copy");
      expect(document.activeElement).toBe(copy);
      expect(dialog.querySelector("textarea")).toBeNull();
    } finally {
      restoreProperty(navigator, "clipboard", clipboardDescriptor);
      restoreProperty(document, "execCommand", execCommandDescriptor);
    }
  });

  test("copies only the honestly labeled bounded text when a preview is truncated", async () => {
    const baseTurn = completedSessionTurn(
      ["Create a long log."],
      completedSubmission(),
    );
    const artifact = {
      position: 1,
      sessionId: SESSION_ID,
      turnId: baseTurn.turnId,
      artifactId: `brane_${"d".repeat(32)}`,
      versionId: `brane_${"e".repeat(32)}`,
      contentObjectId: "7".repeat(64),
      displayName: "long.log",
      mediaType: "text/plain",
      contentSizeBytes: 40_000,
    } as const;
    const lines = Array.from({ length: 4_002 }, (_, index) => `line ${index + 1}`);
    const source = lines.join("\n");
    const visiblePreview = lines.slice(0, 4_000).join("\n");
    const clipboardWrite = vi.fn(async (_text: string) => undefined);
    const clipboardDescriptor = Object.getOwnPropertyDescriptor(
      navigator,
      "clipboard",
    );
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: clipboardWrite },
    });
    const objectUrls = mockObjectUrls();
    disposers.push(objectUrls.disposable);

    try {
      const { host } = await renderAgentic({
        durableSession: sessionWithTurn(emptySession(), {
          ...baseTurn,
          outputArtifacts: [artifact],
        }),
        getAgentSessionArtifactContent: vi.fn(async () =>
          new Blob([source], { type: artifact.mediaType }),
        ),
      });
      host.querySelector<HTMLButtonElement>(
        'button[aria-label="Preview file: long.log"]',
      )?.click();
      const dialog = await waitForElement<HTMLDivElement>(
        host,
        ".agentic-artifact-dialog[data-expanded]",
      );
      const copy = await waitForElement<HTMLButtonElement>(
        dialog,
        'button[aria-label="Copy visible preview text from long.log"]',
      );
      await waitFor(() => copy.disabled === false);
      expect(copy.dataset.uiTooltip).toContain(
        "the full file is not loaded in this preview",
      );
      expect(
        dialog.querySelector(".agentic-artifact-dialog__text")?.textContent,
      ).toBe(visiblePreview);
      copy.click();
      await waitFor(() => copy.dataset.state === "done");

      expect(clipboardWrite).toHaveBeenCalledWith(visiblePreview);
      expect(
        dialog.querySelector(".agentic-artifact-dialog__copy-status")
          ?.textContent,
      ).toContain("visible preview text");
    } finally {
      restoreProperty(navigator, "clipboard", clipboardDescriptor);
    }
  });
});
