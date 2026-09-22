import { afterEach, describe, expect, test, vi } from "vitest";
import type { AgentSessionView, LocalArtifactImportOutcome } from "../../../contracts/agents/agentic";
import { emptySession } from "../interactionFixtures/sessions.test.fixture";
import { buildWorkspace, type WorkspaceElements } from "../workspace/view";
import { ArtifactCompositionController } from "./composition";

const createObjectURL = vi.fn(() => "blob:composition-preview");
const revokeObjectURL = vi.fn();
afterEach(() => {
  vi.unstubAllGlobals();
  document.body.replaceChildren();
  createObjectURL.mockClear();
  revokeObjectURL.mockClear();
});

describe("Artifact composition import lifetime", () => {
  test.each(["dispose", "unmount", "replace"] as const)("a late import after %s cannot allocate previews or publish composer changes", async (close) => {
    const setup = fixture();
    const importing = setup.controller.importFiles([new File(["image"], "image.png", { type: "image/png" })]);
    if (close === "dispose") setup.controller.dispose();
    else setup.state.elements = close === "unmount" ? undefined : buildWorkspace("replacement");
    const previousHTML = setup.elements.root.innerHTML;
    const previousChanges = setup.onChange.mock.calls.length;
    setup.reply.resolve(completedImport());
    await importing;
    expect(setup.importLocalArtifact).toHaveBeenCalledOnce();
    expect(setup.finish).toHaveBeenCalledOnce();
    expect(createObjectURL).not.toHaveBeenCalled();
    expect(revokeObjectURL).not.toHaveBeenCalled();
    expect(setup.controller.pendingCount).toBe(0);
    expect(setup.controller.importing).toBe(false);
    expect(setup.elements.root.innerHTML).toBe(previousHTML);
    expect(setup.onChange).toHaveBeenCalledTimes(previousChanges);
    expect(setup.onAttachmentCountChanged).not.toHaveBeenCalled();
  });

  test("a late rejected import after disposal does not publish an error or retry", async () => {
    const setup = fixture();
    const importing = setup.controller.importFiles([new File(["image"], "image.png", { type: "image/png" })]);
    setup.controller.dispose();
    const previousHTML = setup.elements.root.innerHTML;
    const previousChanges = setup.onChange.mock.calls.length;
    setup.reply.reject(new DOMException("Closed", "AbortError"));
    await importing;
    expect(setup.importLocalArtifact).toHaveBeenCalledOnce();
    expect(setup.finish).toHaveBeenCalledOnce();
    expect(createObjectURL).not.toHaveBeenCalled();
    expect(setup.elements.root.innerHTML).toBe(previousHTML);
    expect(setup.onChange).toHaveBeenCalledTimes(previousChanges);
    expect(setup.onAttachmentCountChanged).not.toHaveBeenCalled();
  });

  test("a current import publishes its preview and disposes it exactly once", async () => {
    const setup = fixture();
    const importing = setup.controller.importFiles([new File(["image"], "image.png", { type: "image/png" })]);
    setup.reply.resolve(completedImport());
    await importing;
    expect(setup.controller.pendingCount).toBe(1);
    expect(createObjectURL).toHaveBeenCalledOnce();
    expect(setup.elements.attachmentStatus.textContent).toContain("stored locally");
    expect(setup.onAttachmentCountChanged).toHaveBeenCalledExactlyOnceWith(0);
    setup.controller.dispose();
    setup.controller.dispose();
    expect(revokeObjectURL).toHaveBeenCalledExactlyOnceWith("blob:composition-preview");
  });

  test("removing an unsent file in a selected conversation refreshes its chips", async () => {
    const setup = fixture(emptySession());
    const first = completedImport();
    const second: LocalArtifactImportOutcome = {
      ...first, artifactId: "second-artifact", artifact: {
        ...first.artifact!, artifactId: "second-artifact", versionId: "second-version",
        displayName: "second.png",
      },
    };
    setup.importLocalArtifact.mockResolvedValueOnce(first).mockResolvedValueOnce(second);
    await setup.controller.importFiles([
      new File(["image"], "image.png", { type: "image/png" }),
      new File(["image"], "second.png", { type: "image/png" }),
    ]);
    expect(setup.elements.attachmentList.children).toHaveLength(2);

    setup.controller.removeAttachment("second-artifact");

    expect(setup.controller.submissionAttachments().map((item) => item.artifactId)).toEqual(["artifact"]);
    expect(setup.elements.attachmentList.children).toHaveLength(1);
    expect(setup.elements.attachmentList.textContent).toContain("image.png");
    expect(setup.elements.attachmentList.textContent).not.toContain("second.png");
    expect(setup.elements.attachmentStatus.textContent).toContain("remains in local Branespace storage");
    expect(revokeObjectURL).toHaveBeenCalledOnce();
    setup.controller.dispose();
    expect(revokeObjectURL).toHaveBeenCalledTimes(2);
  });
});

function fixture(session?: AgentSessionView) {
  class PreviewURL extends URL {
    static createObjectURL = createObjectURL;
    static revokeObjectURL = revokeObjectURL;
  }
  vi.stubGlobal("URL", PreviewURL);
  const reply = deferred<LocalArtifactImportOutcome>();
  const importLocalArtifact = vi.fn(() => reply.promise);
  const elements = buildWorkspace("import-lifetime");
  const state: { elements: WorkspaceElements | undefined } = { elements };
  document.body.append(elements.root);
  const finish = vi.fn();
  const onChange = vi.fn();
  const onAttachmentCountChanged = vi.fn();
  const controller = new ArtifactCompositionController({
    operations: { importLocalArtifact }, getElements: () => state.elements,
    getSession: () => session, getSelectedProfile: () => undefined,
    isRunning: () => false, isAuthorityChanging: () => false,
    isUncertain: () => false, isDisposed: () => false,
    request: () => ({ signal: new AbortController().signal, abort: vi.fn(), finish }),
    onAttachmentCountChanged, onProjectionChanged: vi.fn(), onChange,
  });
  return { controller, importLocalArtifact, reply, elements, state, finish, onChange, onAttachmentCountChanged };
}

function completedImport(): LocalArtifactImportOutcome {
  return {
    resultState: "completed", resultReason: "Stored locally", artifactId: "artifact", artifact: {
      artifactId: "artifact", versionId: "version", contentObjectId: "object",
      contentSizeBytes: 5, displayName: "image.png", mediaType: "image/png",
    }
  };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((accept, fail) => { resolve = accept; reject = fail; });
  return { promise, resolve, reject };
}
