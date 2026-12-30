import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";
import { describe, test, vi, expect } from "vitest";
import { completedSessionTurn, completedSubmission, SESSION_ID, sessionWithTurn, emptySession } from "../interactionFixtures/sessions.test.fixture";
import type { AgentSessionTurn, AgenticViewOperations } from "../../../contracts/agents/agentic";
import { mockObjectUrls, waitFor, queryButton, waitForElement } from "../interactionFixtures/browser.test.fixture";
describe("Agentic workspace interaction boundary", () => {
  const { disposers, renderAgentic } = createWorkspaceFixture();


  test("shows durable raster thumbnails and opens an exact image in a downloadable dialog", async () => {
    const baseTurn = completedSessionTurn(
      ["Inspect these images."],
      completedSubmission(),
    );
    const input = {
      position: 1,
      artifactId: `brane_${"1".repeat(32)}`,
      versionId: `brane_${"2".repeat(32)}`,
      contentObjectId: "1".repeat(64),
      displayName: "reference.png",
      mediaType: "image/png",
      contentSizeBytes: 5,
    } as const;
    const output = {
      position: 1,
      sessionId: SESSION_ID,
      turnId: baseTurn.turnId,
      artifactId: `brane_${"3".repeat(32)}`,
      versionId: `brane_${"4".repeat(32)}`,
      contentObjectId: "2".repeat(64),
      displayName: "result.webp",
      mediaType: "image/webp",
      contentSizeBytes: 6,
    } as const;
    const turn: AgentSessionTurn = {
      ...baseTurn,
      attachments: [input],
      attachmentEgressConfirmed: true,
      outputArtifacts: [output],
    };
    const getContent = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionArtifactContent"]>
    >(async ({ artifact }) =>
      new Blob(
        [artifact.versionId === input.versionId ? "input" : "output"],
        { type: artifact.mediaType },
      ),
    );
    const objectUrls = mockObjectUrls();
    disposers.push(objectUrls.disposable);
    const linkClick = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => undefined);
    try {
      let current = sessionWithTurn(emptySession(), turn);
      const getSession = vi.fn(async () => current);
      const { host, controller } = await renderAgentic({
        durableSession: current,
        getAgentSession: getSession,
        getAgentSessionArtifactContent: getContent,
      });

      await waitFor(() => getContent.mock.calls.length === 2);
      expect(getContent).toHaveBeenCalledWith(
        expect.objectContaining({
          sessionId: SESSION_ID,
          turnId: turn.turnId,
          artifact: input,
        }),
      );
      expect(getContent).toHaveBeenCalledWith(
        expect.objectContaining({
          sessionId: SESSION_ID,
          turnId: turn.turnId,
          artifact: output,
        }),
      );
      expect(
        host.querySelectorAll<HTMLImageElement>(
          ".agentic-artifact-preview__image:not([hidden])",
        ),
      ).toHaveLength(2);

      const inputPreview = host.querySelector<HTMLButtonElement>(
        'button[aria-label="Preview file: reference.png"]',
      );
      inputPreview?.focus();
      inputPreview?.click();
      const dialog = document.querySelector<HTMLDivElement>(
        ".agentic-artifact-dialog",
      );
      await waitFor(() => dialog?.isConnected === true);
      expect(dialog?.querySelector(".br-dialog-window__title")?.textContent).toBe("reference.png");
      expect(
        dialog?.querySelector<HTMLImageElement>(".agentic-artifact-dialog__image")
          ?.alt,
      ).toBe("reference.png");
      expect(dialog?.textContent).toContain("image/png");
      expect(dialog?.querySelector("footer")).toBeNull();
      const header = dialog?.querySelector(".br-dialog-window__header");
      const info = queryButton(header!, "File information")!;
      const image = dialog?.querySelector<HTMLImageElement>(".agentic-artifact-dialog__image")!;
      Object.defineProperties(image, { naturalWidth: { value: 1024 }, naturalHeight: { value: 768 } });
      image.dispatchEvent(new Event("load"));
      info.focus();
      await new Promise((resolve) => window.setTimeout(resolve, 0));
      const infoTooltip = document.getElementById(info.getAttribute("aria-describedby") ?? "");
      expect(infoTooltip?.textContent).toContain("reference.png · image/png · 5 bytes · 1024 × 768 px");
      expect(infoTooltip?.closest(".agentic-artifact-dialog")).toBeNull();

      const download = queryButton(dialog!, "Download");
      expect(download?.closest(".br-dialog-window__header")).toBe(header);
      download?.focus();
      await new Promise((resolve) => window.setTimeout(resolve, 0));
      expect(
        document.getElementById(download?.getAttribute("aria-describedby") ?? "")
          ?.textContent,
      ).toBe("Download this exact file");
      download?.click();
      expect(linkClick).toHaveBeenCalledTimes(1);
      const reads = getSession.mock.calls.length;
      await controller.deactivate?.();
      await controller.activate?.();
      await waitFor(() => getSession.mock.calls.length > reads);
      await waitFor(() => host.querySelector(".agentic-session-status")?.hasAttribute("aria-busy") === false);
      expect(inputPreview?.isConnected).toBe(true);
      // Unchanged refreshes preserve the transcript. A changed projection still
      // replaces it, so closing the open dialog must find the new exact opener.
      current = { ...current, summary: { ...current.summary, revision: current.summary.revision + 1 } };
      await controller.deactivate?.();
      await controller.activate?.();
      await waitFor(() => {
        const candidate = host.querySelector<HTMLButtonElement>(
          'button[aria-label="Preview file: reference.png"]',
        );
        return candidate !== null && candidate !== inputPreview;
      });
      const replacementPreview = host.querySelector<HTMLButtonElement>(
        'button[aria-label="Preview file: reference.png"]',
      );
      expect(inputPreview?.isConnected).toBe(false);
      await waitFor(() => host.getAttribute("aria-hidden") === "true");
      queryButton(dialog!, "Close file preview")?.click();
      expect(dialog?.isConnected).toBe(false);
      expect(document.activeElement).toBe(replacementPreview);
      expect(getContent).toHaveBeenCalledTimes(2);
      await waitFor(() => !host.hasAttribute("aria-hidden"));
    } finally {
      linkClick.mockRestore();
    }
  });

  test("ignores a stale image decode failure after switching to a newer preview", async () => {
    const baseTurn = completedSessionTurn(
      ["Create two artifacts."],
      completedSubmission(),
    );
    const imageArtifact = {
      position: 1,
      sessionId: SESSION_ID,
      turnId: baseTurn.turnId,
      artifactId: `brane_${"d".repeat(32)}`,
      versionId: `brane_${"e".repeat(32)}`,
      contentObjectId: "7".repeat(64),
      displayName: "preview.png",
      mediaType: "image/png",
      contentSizeBytes: 5,
    } as const;
    const textArtifact = {
      position: 2,
      sessionId: SESSION_ID,
      turnId: baseTurn.turnId,
      artifactId: `brane_${"f".repeat(32)}`,
      versionId: `brane_${"0".repeat(32)}`,
      contentObjectId: "8".repeat(64),
      displayName: "preview.html",
      mediaType: "text/html",
      contentSizeBytes: 11,
    } as const;
    const objectUrls = mockObjectUrls();
    disposers.push(objectUrls.disposable);
    const { host } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), {
        ...baseTurn,
        outputArtifacts: [imageArtifact, textArtifact],
      }),
      getAgentSessionArtifactContent: vi.fn(async ({ artifact }) =>
        new Blob(
          [artifact.versionId === imageArtifact.versionId ? "image" : "<b>safe</b>"],
          { type: artifact.mediaType },
        ),
      ),
    });

    host.querySelector<HTMLButtonElement>(
      'button[aria-label="Preview file: preview.png"]',
    )?.click();
    const dialog = await waitForElement<HTMLDivElement>(
      host,
      ".agentic-artifact-dialog[data-expanded]",
    );
    const image = dialog.querySelector<HTMLImageElement>(
      ".agentic-artifact-dialog__image",
    );
    await waitFor(() => image?.hidden === false);
    const staleError = image?.onerror;

    host.querySelector<HTMLButtonElement>(
      'button[aria-label="Preview file: preview.html"]',
    )?.click();
    await waitFor(
      () =>
        dialog.querySelector<HTMLElement>(".agentic-artifact-dialog__text")
          ?.textContent === "<b>safe</b>",
    );
    staleError?.call(image!, new Event("error"));

    expect(
      dialog.querySelector<HTMLElement>(".agentic-artifact-dialog__text-frame")
        ?.hidden,
    ).toBe(false);
    expect(
      dialog.querySelector<HTMLElement>(".agentic-artifact-dialog__fallback")
        ?.hidden,
    ).toBe(true);

    // Let Kobalte restore the background before the test releases its document.
    await waitFor(() => host.getAttribute("aria-hidden") === "true");
    queryButton(dialog, "Close file preview")!.click();
    await waitFor(() => !host.hasAttribute("aria-hidden"));
  });
});
