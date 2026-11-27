import { afterEach, describe, expect, test, vi } from "vitest";
import type { AgenticViewOperations, ImportedLocalArtifact } from "../../../../contracts/agents/agentic";
import { mockObjectUrls } from "../../interactionFixtures/browser.test.fixture";
import { buildWorkspace } from "../../workspace/view";
import { ArtifactPresentationController } from "./presentation";

describe("artifact presentation from another conversation", () => {
  const disposables: { dispose(): void }[] = [];
  afterEach(() => {
    disposables.splice(0).forEach((item) => item.dispose());
    document.body.replaceChildren();
  });

  test.each(["connected", "detached", "hidden"])("presents a related artifact and restores focus when its trigger is %s", async state => {
    const scroll = vi.spyOn(window, "scrollTo").mockImplementation(() => {});
    disposables.push({ dispose: () => scroll.mockRestore() });
    const urls = mockObjectUrls();
    disposables.push(urls.disposable);
    const elements = buildWorkspace("preview-from-scene");
    document.body.append(elements.root);
    const abort = new AbortController();
    disposables.push({ dispose: () => abort.abort() });
    const content = new Blob(["png"], { type: "image/png" });
    const readContent = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionArtifactContent"]>
    >(async () => content);
    const controller = new ArtifactPresentationController({
      elements,
      sessionId: "session-current",
      getSession: () => undefined,
      readContent,
      signal: abort.signal,
    });
    const artifact: ImportedLocalArtifact = {
      artifactId: `brane_${"1".repeat(32)}`,
      versionId: `brane_${"2".repeat(32)}`,
      contentObjectId: "c".repeat(64),
      displayName: "ostrava-winter.png",
      mediaType: "image/png",
      contentSizeBytes: 3,
    };
    const trigger = document.createElement("button");
    const fallbackFocus = document.createElement("button");
    document.body.append(trigger, fallbackFocus);

    await controller.presentArtifact({
      sessionId: "session-related",
      turnId: "turn-related",
      artifact,
      trigger,
      fallbackFocus: () => fallbackFocus,
    });

    // The bytes come from the related conversation, not this view's.
    expect(readContent).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      sessionId: "session-related",
      turnId: "turn-related",
      artifact,
    }));
    expect(elements.artifactDialog.open).toBe(true);
    expect(elements.artifactDialogTitle.textContent).toBe("ostrava-winter.png");
    expect(elements.artifactDialogImage.src).toBe("blob:workspace-preview");
    expect(elements.artifactDialogImage.hidden).toBe(false);
    // A foreign artifact is not part of this conversation's file sequence.
    expect(elements.artifactDialogFileNavigation.hidden).toBe(true);
    if (state === "detached") trigger.remove();
    if (state === "hidden") trigger.hidden = true;
    elements.artifactDialog.close();
    await vi.waitFor(() => expect(document.activeElement).toBe(state === "connected" ? trigger : fallbackFocus));
    controller.dispose();
  });
});
