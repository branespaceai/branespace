import { afterEach, describe, expect, test, vi } from "vitest";
import type { AgentSessionView, LocalArtifactImportOutcome } from "../../../../contracts/agents/agentic";
import { emptySession, completedSessionTurn, completedSubmission, sessionWithTurn } from "../../interactionFixtures/sessions.test.fixture";
import { buildWorkspace, type WorkspaceElements } from "../../workspace/view";
import { ArtifactCompositionController } from "./composition";
import { ShellAuthorityUnavailableError } from "../../../../bridge/governance/authority/stableShellAuthority";
import { ApiClientError } from "../../../../bridge/transport/apiClient";

const createObjectURL = vi.fn(() => "blob:composition-preview");
const revokeObjectURL = vi.fn();
afterEach(() => {
  vi.unstubAllGlobals();
  document.body.replaceChildren();
  createObjectURL.mockClear();
  revokeObjectURL.mockClear();
});

describe("Artifact composition import lifetime", () => {
  test.each([
    [new ShellAuthorityUnavailableError("reconnecting"), "This file import was not sent"],
    [new ApiClientError("private detail", "invalid_request"), "Nothing was sent"],
    [new ApiClientError("private detail", "network"), "response is uncertain"],
    [new TypeError("private response shape"), "response is uncertain"],
  ])("classifies an import rejection without retrying or losing the draft", async (error, expected) => {
    const setup = fixture();
    setup.elements.goal.value = "Preserve this unsent draft.";
    setup.importLocalArtifact.mockRejectedValueOnce(error);
    await setup.controller.importFiles([new File(["image"], "image.png", { type: "image/png" })]);
    expect(setup.elements.attachmentStatus.textContent).toContain(expected);
    expect(setup.elements.attachmentStatus.dataset.visible).toBe("true");
    expect(setup.elements.attachmentStatus.textContent).not.toContain("private");
    expect(setup.elements.goal.value).toBe("Preserve this unsent draft.");
    expect(setup.importLocalArtifact).toHaveBeenCalledOnce();
    expect(setup.controller.pendingCount).toBe(0);
    expect(setup.controller.importing).toBe(false);
    setup.controller.dispose();
  });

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
    expect(setup.elements.attachmentStatus.dataset.visible).toBe("false");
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
    expect(setup.elements.attachmentStatus.dataset.visible).toBe("false");
    expect(revokeObjectURL).toHaveBeenCalledOnce();
    setup.controller.dispose();
    expect(revokeObjectURL).toHaveBeenCalledTimes(2);
  });

  test("explicit file exclusion covers history outside the bounded selection without deleting stored files or the draft", async () => {
    const completed = completedSessionTurn(["Keep these files."], completedSubmission());
    const session = sessionWithTurn(emptySession(), { ...completed, attachments: Array.from({ length: 10 }, (_, index) => ({
      ...completedImport().artifact!, artifactId: `historical-${index}`, versionId: `version-${index}`,
      displayName: `history-${index}.png`, position: index + 1,
    })) });
    const canonical = JSON.stringify(session);
    const setup = fixture(session);
    setup.importLocalArtifact.mockResolvedValueOnce(completedImport());
    await setup.controller.importFiles([new File(["image"], "image.png", { type: "image/png" })]);
    setup.controller.syncDefaultArtifactContext(session);
    setup.elements.goal.value = "Continue with text only.";
    expect(setup.controller.submissionAttachments()).toHaveLength(8);
    expect(setup.controller.eligibleArtifactVersionIds(session).size).toBe(10);
    setup.onAttachmentCountChanged.mockClear();

    setup.controller.excludeFilesFromNextPrompt();

    expect(setup.controller.pendingCount).toBe(0);
    expect(setup.controller.submissionAttachments()).toEqual([]);
    expect(setup.controller.excludedVersionIds.size).toBe(10);
    expect(setup.elements.attachmentList.children).toHaveLength(0);
    expect(setup.elements.goal.value).toBe("Continue with text only.");
    expect(document.activeElement).toBe(setup.elements.goal);
    expect(JSON.stringify(session)).toBe(canonical);
    expect(setup.onAttachmentCountChanged).toHaveBeenCalledExactlyOnceWith(8);
    expect(setup.onProjectionChanged).toHaveBeenLastCalledWith(session);
    expect(revokeObjectURL).toHaveBeenCalledExactlyOnceWith("blob:composition-preview");
    setup.controller.syncDefaultArtifactContext(session);
    expect(setup.controller.submissionAttachments()).toEqual([]);
    expect(setup.importLocalArtifact).toHaveBeenCalledOnce();
    setup.controller.dispose();
    expect(revokeObjectURL).toHaveBeenCalledOnce();
  });

  test.each(["running", "authority", "uncertain", "active-turn", "disposed", "host-disposed", "unmounted", "importing"] as const)(
    "file exclusion cannot change the draft while %s", async blocked => {
      const setup = fixture(emptySession());
      setup.importLocalArtifact.mockResolvedValueOnce(completedImport());
      await setup.controller.importFiles([new File(["image"], "image.png", { type: "image/png" })]);
      setup.elements.goal.value = "Preserve my exact draft.";
      let importing: Promise<void> | undefined;
      if (blocked === "running") setup.state.running = true;
      if (blocked === "authority") setup.state.authorityChanging = true;
      if (blocked === "uncertain") setup.state.uncertain = true;
      if (blocked === "active-turn") setup.state.session = { ...emptySession(), summary: {
        ...emptySession().summary, activeTurnId: "active-turn", activeTurnState: "running",
      } };
      if (blocked === "disposed") setup.controller.dispose();
      if (blocked === "host-disposed") setup.state.disposed = true;
      if (blocked === "unmounted") setup.state.elements = undefined;
      if (blocked === "importing") importing = setup.controller.importFiles([
        new File(["second"], "second.png", { type: "image/png" }),
      ]);
      const prior = {
        attachments: setup.controller.submissionAttachments(), html: setup.elements.root.innerHTML,
        changes: setup.onChange.mock.calls.length, countChanges: setup.onAttachmentCountChanged.mock.calls.length,
        projections: setup.onProjectionChanged.mock.calls.length, revocations: revokeObjectURL.mock.calls.length,
      };

      setup.controller.excludeFilesFromNextPrompt();

      expect(setup.controller.submissionAttachments()).toEqual(prior.attachments);
      expect(setup.elements.root.innerHTML).toBe(prior.html);
      expect(setup.elements.goal.value).toBe("Preserve my exact draft.");
      expect(setup.controller.excludedVersionIds.size).toBe(0);
      expect(setup.onChange).toHaveBeenCalledTimes(prior.changes);
      expect(setup.onAttachmentCountChanged).toHaveBeenCalledTimes(prior.countChanges);
      expect(setup.onProjectionChanged).toHaveBeenCalledTimes(prior.projections);
      expect(revokeObjectURL).toHaveBeenCalledTimes(prior.revocations);
      setup.controller.dispose();
      if (importing) { setup.reply.resolve(completedImport()); await importing; }
    },
  );
});


describe("acquired file draft choices", () => {
  function acquiredSession(sizeBytes = 5) {
    const completed = completedSessionTurn(["Read this source."], completedSubmission());
    const artifact = { ...completedImport().artifact!, position: 2, sessionId: completed.sessionId,
      turnId: completed.turnId, contentSizeBytes: sizeBytes };
    return { session: sessionWithTurn(emptySession(), { ...completed, state: "outcome_unknown", acquiredArtifacts: [artifact] }), artifact };
  }
  function action(turnId: string, versionId: string, choice: "include" | "exclude") {
    const button = document.createElement("button");
    Object.assign(button.dataset, { turnId, artifactVersionId: versionId, artifactContextAction: choice });
    return button;
  }
  test("canonical refresh never selects acquired files; explicit reuse queues exact selectors and can be undone", () => {
    const { session, artifact } = acquiredSession();
    const setup = fixture(session);
    const original = JSON.stringify(session);
    setup.elements.goal.value = "Keep this unsent draft.";
    setup.controller.syncDefaultArtifactContext(session);
    setup.controller.syncDefaultArtifactContext({ ...session });
    expect(setup.controller.submissionAttachments()).toEqual([]);
    setup.controller.handleArtifactContextAction(action(artifact.turnId, artifact.versionId, "include"));
    expect(setup.controller.submissionAttachments()).toEqual([completedImport().artifact]);
    expect(setup.elements.attachmentList.children).toHaveLength(1);
    expect(setup.elements.attachmentStatus.dataset.visible).toBe("false");
    setup.controller.syncDefaultArtifactContext({ ...session });
    expect(setup.controller.submissionAttachments()).toHaveLength(1);
    setup.controller.handleArtifactContextAction(action(artifact.turnId, artifact.versionId, "exclude"));
    setup.controller.syncDefaultArtifactContext({ ...session });
    expect(setup.controller.submissionAttachments()).toEqual([]);
    expect(setup.elements.attachmentList.children).toHaveLength(0);
    expect(setup.elements.goal.value).toBe("Keep this unsent draft.");
    expect(JSON.stringify(session)).toBe(original);
    expect(setup.importLocalArtifact).not.toHaveBeenCalled();
    expect(createObjectURL).not.toHaveBeenCalled();
  });
  test.each(["count", "bytes"] as const)("explicit acquired reuse preserves existing context when its %s bound is full", limit => {
    const { session, artifact } = acquiredSession();
    const completed = completedSessionTurn(["Earlier files"], completedSubmission());
    const attachments = Array.from({ length: limit === "count" ? 8 : 1 }, (_, index) => ({
      ...artifact, position: index + 1, versionId: `prior-${index}`,
      contentSizeBytes: limit === "count" ? 5 : 16 * 1024 * 1024,
    }));
    const bounded = { ...session, turns: [{ ...completed, turnId: "prior", attachments }, ...session.turns] };
    const setup = fixture(bounded);
    setup.controller.syncDefaultArtifactContext(bounded);
    const prior = setup.controller.submissionAttachments();
    setup.controller.handleArtifactContextAction(action(artifact.turnId, artifact.versionId, "include"));
    expect(setup.controller.submissionAttachments()).toEqual(prior);
    expect(setup.controller.pendingCount).toBe(0);
    expect(setup.elements.attachmentStatus.textContent).toContain("bounded file context is full");
    expect(setup.elements.attachmentStatus.dataset.visible).toBe("true");
    expect(setup.importLocalArtifact).not.toHaveBeenCalled();
  });
  test("an exact acquired version remains explicitly selectable with paged history but never archived history", () => {
    const { session, artifact } = acquiredSession();
    const paged = { ...session, hasMore: true };
    const setup = fixture(paged);
    setup.controller.syncDefaultArtifactContext(paged);
    expect(setup.controller.submissionAttachments()).toEqual([]);
    setup.controller.handleArtifactContextAction(action(artifact.turnId, artifact.versionId, "include"));
    expect(setup.controller.submissionAttachments()).toHaveLength(1);
    expect(setup.elements.attachmentStatus.dataset.visible).toBe("true");
    expect(setup.elements.attachmentStatus.textContent).toContain("Conversation file context is incomplete");
    expect(setup.controller.eligibleArtifactVersionIds({ ...session, summary: { ...session.summary, archived: true } }).size).toBe(0);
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
  const state: { elements: WorkspaceElements | undefined; session: AgentSessionView | undefined;
    running: boolean; authorityChanging: boolean; uncertain: boolean; disposed: boolean } = {
    elements, session, running: false, authorityChanging: false, uncertain: false, disposed: false,
  };
  document.body.append(elements.root);
  const finish = vi.fn();
  const onChange = vi.fn();
  const onAttachmentCountChanged = vi.fn();
  const onProjectionChanged = vi.fn();
  const controller = new ArtifactCompositionController({
    operations: { importLocalArtifact }, getElements: () => state.elements,
    getSession: () => state.session, getSelectedProfile: () => undefined,
    isRunning: () => state.running, isAuthorityChanging: () => state.authorityChanging,
    isUncertain: () => state.uncertain, isDisposed: () => state.disposed,
    request: () => ({ signal: new AbortController().signal, abort: vi.fn(), finish }),
    onAttachmentCountChanged, onProjectionChanged, onChange,
  });
  return { controller, importLocalArtifact, reply, elements, state, finish, onChange, onAttachmentCountChanged, onProjectionChanged };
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
