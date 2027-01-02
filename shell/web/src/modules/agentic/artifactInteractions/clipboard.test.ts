import { describe, expect, test, vi } from "vitest";
import type { AgenticViewOperations, LocalArtifactImportOutcome } from "../../../contracts/agents/agentic";
import { functionToolOperations, CONVERSATION_TOOL_PROFILE } from "../../../../test-support/functionToolConversation";
import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";
import { toolAuthority, toolSequentialCatalog } from "../interactionFixtures/profiles.test.fixture";
import { completedArtifactImport } from "../interactionFixtures/sessions.test.fixture";
import { deferred, mockObjectUrls, queryButton, waitFor } from "../interactionFixtures/browser.test.fixture";

// jsdom has no native clipboard/default paste action. Browser rehearsal covers
// actual clipboard insertion; these events exercise the mounted view boundary.
function paste(target: HTMLElement, files: File[] | null, text = ""): Event {
  const event = new Event("paste", { bubbles: true, cancelable: true });
  Object.defineProperty(event, "clipboardData", {
    value: files === null ? null : {
      files,
      getData: (format: string) => format === "text/plain" ? text : "",
    },
  });
  target.dispatchEvent(event);
  return event;
}

describe("Composer clipboard attachments", () => {
  const { renderAgentic, disposers } = createWorkspaceFixture();

  test("pastes an image through local import, previews it, and submits its exact durable selector", async () => {
    const urls = mockObjectUrls();
    disposers.push(urls.disposable);
    const file = new File(["clipboard image bytes"], "image.png", { type: "image/png" });
    const { host, operations } = await renderAgentic();
    const goal = host.querySelector<HTMLTextAreaElement>("textarea")!;
    goal.value = "Inspect this image.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));

    const event = paste(goal, [file], "https://example.invalid/copied-image.png");

    expect(event.defaultPrevented).toBe(true);
    await waitFor(() => host.querySelector(".agentic-attachment-item") !== null);
    expect(operations.importLocalArtifact).toHaveBeenCalledExactlyOnceWith({
      input: { content: file, displayName: "image.png", mediaType: "image/png" },
      signal: expect.any(AbortSignal),
    });
    expect(goal.value).toBe("Inspect this image.");
    expect(urls.create).toHaveBeenCalledExactlyOnceWith(file);
    expect(host.querySelector(".agentic-attachment-preview__image")?.getAttribute("src"))
      .toBe("blob:workspace-preview");
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();

    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")!.click();
    await waitFor(() => vi.mocked(operations.submitAgentSessionTurn!).mock.calls.length === 1);
    expect(operations.submitAgentSessionTurn).toHaveBeenCalledWith(expect.objectContaining({
      goalTextBlocks: ["Inspect this image."],
      attachments: [completedArtifactImport(file).artifact],
      attachmentEgressConfirmed: true,
    }));
    await waitFor(() => host.querySelector(".agentic-attachment-item") === null);
    expect(urls.revoke).toHaveBeenCalledExactlyOnceWith("blob:workspace-preview");
  });

  test("snapshots every pasted file before sequential imports and preserves bytes, names, and MIME types", async () => {
    const files = [
      new File(["%PDF-1.7"], "notes.pdf", { type: "application/pdf" }),
      new File([new Uint8Array([0, 255, 3])], "data.bin"),
    ];
    const firstImport = deferred<LocalArtifactImportOutcome>();
    const imported = completedArtifactImport(files[1]!);
    const second = { ...imported, artifact: {
      ...imported.artifact!, artifactId: "second-artifact", versionId: "second-version",
    } };
    const importLocalArtifact = vi.fn<AgenticViewOperations["importLocalArtifact"]>()
      .mockReturnValueOnce(firstImport.promise).mockResolvedValueOnce(second);
    const { host } = await renderAgentic({ importLocalArtifact });
    const clipboardFiles = [...files];

    expect(paste(host.querySelector("textarea")!, clipboardFiles).defaultPrevented).toBe(true);
    clipboardFiles.length = 0; // Clipboard data is only available during paste.
    firstImport.resolve(completedArtifactImport(files[0]!));

    await waitFor(() => host.querySelectorAll(".agentic-attachment-item").length === 2);
    expect(importLocalArtifact.mock.calls.map(([request]) => request.input)).toEqual([
      { content: files[0], displayName: "notes.pdf", mediaType: "application/pdf" },
      { content: files[1], displayName: "data.bin", mediaType: "application/octet-stream" },
    ]);
    expect(host.textContent).toContain("2 files were stored locally");
  });

  test.each(["active", "revoked"])("uses the %s focus result when a second file finishes importing", async state => {
    const finishImport = deferred<void>();
    const finishInspection = deferred<void>();
    let imports = 0;
    let returning = false;
    try {
      const { host, operations } = await renderAgentic({
        listSequentialCompositionPresets: async () => toolSequentialCatalog(),
        importLocalArtifact: vi.fn(async ({ input }) => {
          const outcome = completedArtifactImport(input.content);
          if (++imports === 1) return outcome;
          await finishImport.promise;
          return { ...outcome, artifact: { ...outcome.artifact!, artifactId: "second-artifact", versionId: "second-version" } };
        }),
        inspectModelOnlyRunAuthority: vi.fn(async ({ selection }) => {
          if (returning) await finishInspection.promise;
          return toolAuthority("inspect", selection.executionProfile, {
            leaf_model: "active", conversation_history: "active", memory_retention: "active",
            memory_embedding: returning && state === "revoked" ? "revoked" : "active",
            image_generation: "active", web_search: "active",
          });
        }),
      });
      const draft = host.querySelector("textarea")!;
      const send = queryButton(host, "Send")!;
      draft.value = "Keep the draft";
      draft.dispatchEvent(new Event("input", { bubbles: true }));
      paste(draft, [new File(["one"], "first.txt")]);
      await waitFor(() => host.querySelector(".agentic-attachment-item") !== null && !send.disabled);
      paste(draft, [new File(["two"], "second.txt")]);
      returning = true;
      window.dispatchEvent(new Event("blur"));
      window.dispatchEvent(new Event("focus"));
      expect(operations.inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(3);
      finishImport.resolve();
      await waitFor(() => host.querySelectorAll(".agentic-attachment-item").length === 2);
      expect(send.disabled).toBe(true);
      finishInspection.resolve();
      await waitFor(() => host.querySelector<HTMLElement>(".agentic-profile-loading")?.hidden === true);
      expect(send.disabled).toBe(state === "revoked");
      if (state === "revoked") expect(host.textContent).toContain("Memory embedding is revoked");
      expect(draft.value).toBe("Keep the draft");
      expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
    } finally {
      finishImport.resolve();
      finishInspection.resolve();
    }
  });

  test.each([null, []] as const)("leaves text-only or missing clipboard data to native paste (%#)", async (files) => {
    const { host, operations } = await renderAgentic();
    const goal = host.querySelector<HTMLTextAreaElement>("textarea")!;
    const event = paste(goal, files === null ? null : [], "Ordinary text /tmp/file.txt https://example.invalid/image.png");
    expect(event.defaultPrevented).toBe(false);
    expect(operations.importLocalArtifact).not.toHaveBeenCalled();
  });

  test("does not handle paste outside the composer or after the view is disposed", async () => {
    const { host, operations, controller } = await renderAgentic();
    const goal = host.querySelector<HTMLTextAreaElement>("textarea")!;
    const files = [new File(["data"], "notes.txt")];
    const elsewhere = document.createElement("textarea");
    host.append(elsewhere);
    expect(paste(elsewhere, files).defaultPrevented).toBe(false);
    await controller.dispose();
    expect(paste(goal, files).defaultPrevented).toBe(false);
    expect(operations.importLocalArtifact).not.toHaveBeenCalled();
  });

  test("does not start another import while the composer is locked", async () => {
    const pending = deferred<LocalArtifactImportOutcome>();
    const importLocalArtifact = vi.fn<AgenticViewOperations["importLocalArtifact"]>(() => pending.promise);
    const { host } = await renderAgentic({ importLocalArtifact });
    const goal = host.querySelector<HTMLTextAreaElement>("textarea")!;
    const file = new File(["first"], "first.txt");
    paste(goal, [file]);
    expect(goal.disabled).toBe(true);
    paste(goal, [new File(["second"], "second.txt")]);
    expect(importLocalArtifact).toHaveBeenCalledOnce();
    pending.resolve(completedArtifactImport(file));
    await waitFor(() => goal.disabled === false);
    expect(host.querySelectorAll(".agentic-attachment-item")).toHaveLength(1);
  });

  test.each(["count", "size", "combined size"])("rejects a pasted batch exceeding the existing %s limit before importing", async (limit) => {
    const { host, operations } = await renderAgentic();
    const files = Array.from({ length: limit === "count" ? 9 : limit === "size" ? 1 : 2 },
      (_, index) => new File(["x"], `file-${index}.txt`));
    if (limit !== "count") for (const file of files) {
      Object.defineProperty(file, "size", { value: limit === "size" ? 16 * 1024 * 1024 + 1 : 9 * 1024 * 1024 });
    }
    expect(paste(host.querySelector("textarea")!, files).defaultPrevented).toBe(true);
    expect(host.querySelector(".agentic-attachment-status")?.textContent)
      .toContain(limit === "count" ? "at most 8" : limit === "size" ? "exceeds" : "total at most 16 MiB");
    expect(operations.importLocalArtifact).not.toHaveBeenCalled();
  });

  test("explains text-only profile incompatibility without importing or losing the draft", async () => {
    const { host, operations } = await renderAgentic({
      functionTools: functionToolOperations(),
      sequentialCatalog: { defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId, presets: [] },
    });
    const goal = host.querySelector<HTMLTextAreaElement>("textarea")!;
    goal.value = "Keep this draft.";
    expect(goal.disabled).toBe(false);
    expect(paste(goal, [new File(["data"], "notes.txt")]).defaultPrevented).toBe(true);
    expect(host.textContent).toContain("Choose a contextual tool Profile to attach files.");
    expect(goal.value).toBe("Keep this draft.");
    expect(operations.importLocalArtifact).not.toHaveBeenCalled();
  });
});
