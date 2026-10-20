import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";
import { describe, test, vi, expect } from "vitest";
import { deferred, waitForElement, waitFor, mockObjectUrls, queryButton, waitForAbort, queryArtifactContextButton } from "../interactionFixtures/browser.test.fixture";
import type { LocalArtifactImportOutcome, AgenticViewOperations, AgentSessionTurn, AgentSessionView, ImportedLocalArtifact } from "../../../contracts/agents/agentic";
import { completedArtifactImport, completedSubmission, SESSION_ID, completedSessionTurn, sessionWithTurn, emptySession } from "../interactionFixtures/sessions.test.fixture";
import { PRESET_ID, SEQUENTIAL_PRESET_ID, SEQUENTIAL_PRESET_REVISION, MODEL_ID, authority } from "../interactionFixtures/profiles.test.fixture";
describe("Agentic workspace interaction boundary", () => {
  const { disposers, renderAgentic } = createWorkspaceFixture();


  test("shows the shared loading indicator for a pending local artifact import and hides it when settled", async () => {
    const importedFile = new File(["local image bytes"], "workspace.png", {
      type: "image/png",
    });
    const pendingImport = deferred<LocalArtifactImportOutcome>();
    const importLocalArtifact = vi.fn<
      AgenticViewOperations["importLocalArtifact"]
    >(() => pendingImport.promise);
    const { host } = await renderAgentic({ importLocalArtifact });
    const indicator = host.querySelector<HTMLElement>(
      ".agentic-attachment-loading",
    );
    expect(indicator?.hidden).toBe(true);

    const attachments = await waitForElement<HTMLInputElement>(
      host,
      'input[type="file"]',
    );
    Object.defineProperty(attachments, "files", {
      configurable: true,
      value: [importedFile],
    });
    attachments.dispatchEvent(new Event("change", { bubbles: true }));

    await waitFor(() => importLocalArtifact.mock.calls.length === 1);
    expect(indicator?.hidden).toBe(false);
    expect(indicator?.getAttribute("role")).toBe("status");
    expect(indicator?.classList.contains("ui-loading-indicator--circular")).toBe(
      true,
    );
    expect(indicator?.textContent).toContain("Importing workspace.png");
    expect(
      indicator
        ?.querySelector(".ui-loading-indicator__graphic")
        ?.getAttribute("aria-hidden"),
    ).toBe("true");

    pendingImport.resolve(completedArtifactImport(importedFile));
    await waitFor(() => indicator?.hidden === true);
    expect(host.textContent).toContain("1 file was stored locally");
  });

  test("imports selected files and submits exact durable selectors under persistent context authority", async () => {
    const submitModelOnlyRun = vi
      .fn<AgenticViewOperations["submitModelOnlyRun"]>()
      .mockResolvedValue(completedSubmission());
    const importedFile = new File(["local image bytes"], "workspace.png", {
      type: "image/png",
    });
    const objectUrls = mockObjectUrls();
    disposers.push(objectUrls.disposable);
    const importLocalArtifact = vi
      .fn<AgenticViewOperations["importLocalArtifact"]>()
      .mockResolvedValue(completedArtifactImport(importedFile));
    const { host, operations } = await renderAgentic({
      importLocalArtifact,
      submitModelOnlyRun,
    });

    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Inspect the selected image.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);

    const attachments = await waitForElement<HTMLInputElement>(
      host,
      'input[type="file"]',
    );
    Object.defineProperty(attachments, "files", {
      configurable: true,
      value: [importedFile],
    });
    attachments.dispatchEvent(new Event("change", { bubbles: true }));

    await waitFor(() => importLocalArtifact.mock.calls.length === 1);
    expect(importLocalArtifact).toHaveBeenCalledWith({
      input: {
        content: importedFile,
        displayName: "workspace.png",
        mediaType: "image/png",
      },
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => host.textContent?.includes("1 file was stored locally"));
    expect(host.textContent).toContain("workspace.png");
    expect(objectUrls.create).toHaveBeenCalledWith(importedFile);
    const preview = host.querySelector<HTMLImageElement>(
      ".agentic-attachment-preview__image",
    );
    expect(preview?.getAttribute("src")).toBe("blob:workspace-preview");
    expect(
      preview?.closest<HTMLElement>(".agentic-attachment-item")?.dataset
        .uiTooltip,
    )
      .toContain("image/png");
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    expect(host.querySelector(".agentic-attachment-consent__input")).toBeNull();
    queryButton(host, "Send")?.click();

    await waitFor(() => submitModelOnlyRun.mock.calls.length === 1);
    expect(operations.submitAgentSessionTurn).toHaveBeenCalledWith({
      sessionId: SESSION_ID,
      presetId: PRESET_ID,
      presetRevision: `rev_${"b".repeat(32)}`,
      sequentialPresetId: SEQUENTIAL_PRESET_ID,
      sequentialPresetRevision: SEQUENTIAL_PRESET_REVISION,
      modelId: MODEL_ID,
      goalTextBlocks: ["Inspect the selected image."],
      attachments: [completedArtifactImport(importedFile).artifact],
      attachmentEgressConfirmed: true,
      runControls: { computerAllowance: 16, delegationLifetimeSeconds: 1800, responseOperators: null },
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => host.querySelector(".agentic-attachment-item") === null);
    expect(objectUrls.revoke).toHaveBeenCalledWith("blob:workspace-preview");
    expect(host.textContent).toContain("workspace.png");
    expect(
      host.querySelector<HTMLElement>(".agentic-turn-attachment")?.dataset
        .uiTooltip,
    ).toBeUndefined();
  });

  test.each(["completed", "failed", "cancelled", "outcome_unknown"] as const)(
    "defers next-message authorization after an attached submission until the turn is %s",
    async (terminalState) => {
      const file = new File(["bounded example"], "example.txt", { type: "text/plain" });
      const imported = completedArtifactImport(file).artifact;
      if (imported === null) throw new TypeError("Expected imported artifact.");
      const completed: AgentSessionTurn = {
        ...completedSessionTurn(["Inspect this example."], completedSubmission()),
        attachments: [{ ...imported, position: 1 }],
        attachmentEgressConfirmed: true,
      };
      const running: AgentSessionTurn = {
        ...completed,
        state: "running",
        revision: 2,
        outputMessageId: null,
        outputTextBlocks: [],
        reasonCode: "dispatch_started",
        terminalAt: null,
      };
      const inspectModelOnlyRunAuthority = vi.fn<
        AgenticViewOperations["inspectModelOnlyRunAuthority"]
      >(async ({ selection }) => authority(
        "inspect",
        selection.executionProfile === "agent.run.sequential.conversation_contextual_tools_trusted_host.v5"
          ? "active" : "missing",
        selection.modelId,
        selection.executionProfile,
      ));
      const submitAgentSessionTurn = vi.fn<
        NonNullable<AgenticViewOperations["submitAgentSessionTurn"]>
      >(async () => ({ turn: running, duplicate: false }));
      let emitSnapshot: ((snapshot: AgentSessionView) => void) | undefined;
      const { host, operations } = await renderAgentic({
        inspectModelOnlyRunAuthority,
        submitAgentSessionTurn,
        streamAgentSession: async ({ onSnapshot, signal }) => {
          emitSnapshot = onSnapshot;
          await waitForAbort(signal);
        },
      });
      const attachments = await waitForElement<HTMLInputElement>(host, 'input[type="file"]');
      Object.defineProperty(attachments, "files", { configurable: true, value: [file] });
      attachments.dispatchEvent(new Event("change", { bubbles: true }));
      const goal = await waitForElement<HTMLTextAreaElement>(host, ".agentic-field--goal textarea");
      goal.value = "Inspect this example.";
      goal.dispatchEvent(new Event("input", { bubbles: true }));
      await waitFor(() => queryButton(host, "Send")?.disabled === false);
      expect(inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(2);

      queryButton(host, "Send")?.click();
      await waitFor(() => host.querySelector(".agentic-attachment-item") === null);
      await waitFor(() => host.textContent?.includes("Working…"));
      const prompt = await waitForElement<HTMLDetailsElement>(host, ".agentic-run-details");
      expect(prompt.hidden).toBe(true);
      expect(inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(2);
      expect(queryButton(host, "Send")?.disabled).toBe(true);

      const terminal: AgentSessionTurn = terminalState === "completed" ? completed : {
        ...completed,
        state: terminalState,
        outputMessageId: null,
        outputTextBlocks: [],
        reasonCode: "bound_model_failed",
      };
      emitSnapshot?.(sessionWithTurn(emptySession(), terminal));
      await waitFor(() => inspectModelOnlyRunAuthority.mock.calls.length === 3);
      await waitFor(() => host.querySelector<HTMLElement>(".agentic-profile-loading")?.hidden === true);
      expect(inspectModelOnlyRunAuthority.mock.calls[2]?.[0].selection.executionProfile)
        .toBe(terminalState === "completed"
          ? "agent.run.sequential.conversation_contextual_tools_trusted_host.v5"
          : "agent.run.sequential.conversation_tools_trusted_host.v4");
      expect(prompt.hidden).toBe(terminalState === "completed");
      expect(queryButton(host, "Authorize this profile")?.hidden).toBe(terminalState === "completed");
      goal.value = "Start a separate next message.";
      goal.dispatchEvent(new Event("input", { bubbles: true }));
      expect(queryButton(host, "Send")?.disabled).toBe(terminalState !== "completed");
      expect(operations.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
      expect(submitAgentSessionTurn).toHaveBeenCalledTimes(1);
    },
  );

  test("reuses completed input attachments from transcript controls and resets a next-turn exclusion", async () => {
    const importedFile = new File(["local image bytes"], "workspace.png", {
      type: "image/png",
    });
    const imported = completedArtifactImport(importedFile).artifact;
    if (imported === null) throw new TypeError("Expected imported artifact.");
    const priorTurn: AgentSessionTurn = {
      ...completedSessionTurn(["Inspect this image."], completedSubmission()),
      attachments: [{ ...imported, position: 1 }],
      attachmentEgressConfirmed: true,
      outputArtifacts: [
        {
          ...imported,
          position: 1,
          sessionId: SESSION_ID,
          turnId: "4aaaaaaa-0000-4000-8000-000000000004",
        },
      ],
    };
    const submitAgentSessionTurn = vi
      .fn<NonNullable<AgenticViewOperations["submitAgentSessionTurn"]>>()
      .mockImplementation(async (submission) => {
        const callNumber = submitAgentSessionTurn.mock.calls.length;
        return {
          turn: {
            ...completedSessionTurn(
              submission.goalTextBlocks,
              completedSubmission(),
            ),
            turnId: `${callNumber}aaaaaaa-0000-4000-8000-000000000004`,
            submittedMessageId: `${callNumber}aaaaaaa-0000-4000-8000-000000000005`,
            outputMessageId: `${callNumber}aaaaaaa-0000-4000-8000-000000000006`,
            attachments: (submission.attachments ?? []).map(
              (attachment, index) => ({
                ...attachment,
                position: index + 1,
              }),
            ),
            attachmentEgressConfirmed:
              submission.attachmentEgressConfirmed ?? false,
          },
          duplicate: false,
        };
      });
    const { host } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), priorTurn),
      submitAgentSessionTurn,
    });

    expect(host.querySelector(".agentic-attachment-item")).toBeNull();
    expect(
      host.querySelector<HTMLElement>(".agentic-attachment-status")?.dataset
        .visible,
    ).toBe("false");
    expect(host.querySelector(".agentic-turn-attachment")?.textContent).toContain(
      "workspace.png",
    );
    await waitFor(
      () =>
        queryArtifactContextButton(host, "Don’t use in next prompt") !==
        undefined,
    );
    queryArtifactContextButton(host, "Don’t use in next prompt")?.click();
    await waitFor(
      () => queryArtifactContextButton(host, "Use in next prompt") !== undefined,
    );

    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Describe it without resending the file.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();
    await waitFor(() => submitAgentSessionTurn.mock.calls.length === 1);
    expect(submitAgentSessionTurn.mock.calls[0]?.[0]).toEqual(
      expect.objectContaining({
        attachments: [],
        attachmentEgressConfirmed: false,
      }),
    );

    await waitFor(
      () =>
        queryArtifactContextButton(host, "Don’t use in next prompt") !==
        undefined,
    );
    expect(host.querySelector(".agentic-attachment-item")).toBeNull();
    goal.value = "Now revise the original image.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();
    await waitFor(() => submitAgentSessionTurn.mock.calls.length === 2);
    expect(submitAgentSessionTurn.mock.calls[1]?.[0]).toEqual(
      expect.objectContaining({
        attachments: [imported],
        attachmentEgressConfirmed: true,
      }),
    );
    await waitFor(
      () => host.querySelectorAll(".agentic-turn-attachment").length === 1,
    );
  });

  test("toggles context from a failed first appearance when a later completed turn makes the exact version eligible", async () => {
    const imported = completedArtifactImport(
      new File(["retry bytes"], "retry.txt", { type: "text/plain" }),
    ).artifact;
    if (imported === null) throw new TypeError("Expected imported artifact.");
    const first: AgentSessionTurn = {
      ...completedSessionTurn(["Try this file."], completedSubmission()),
      turnId: "7aaaaaaa-0000-4000-8000-000000000007",
      submittedMessageId: "7aaaaaaa-0000-4000-8000-000000000008",
      state: "failed",
      attachments: [{ ...imported, position: 1 }],
      attachmentEgressConfirmed: true,
      outputMessageId: null,
      outputTextBlocks: [],
      reasonCode: "bound_model_failed",
      reason: "The first attempt failed.",
    };
    const completed: AgentSessionTurn = {
      ...completedSessionTurn(
        ["Try the same exact version again."],
        completedSubmission(),
      ),
      turnId: "8aaaaaaa-0000-4000-8000-000000000008",
      submittedMessageId: "8aaaaaaa-0000-4000-8000-000000000009",
      outputMessageId: "8aaaaaaa-0000-4000-8000-000000000010",
      attachments: [{ ...imported, position: 1 }],
      attachmentEgressConfirmed: true,
    };
    const latest = sessionWithTurn(emptySession(), completed);
    const durableSession: AgentSessionView = {
      ...latest,
      summary: { ...latest.summary, turnCount: 2 },
      turns: [first, completed],
    };
    const { host, operations } = await renderAgentic({ durableSession });

    const userMessages = host.querySelectorAll(
      ".agentic-session-message--user",
    );
    expect(
      userMessages[0]?.querySelectorAll(".agentic-turn-attachment"),
    ).toHaveLength(1);
    expect(
      userMessages[1]?.querySelectorAll(".agentic-turn-attachment"),
    ).toHaveLength(0);
    await waitFor(
      () =>
        queryArtifactContextButton(host, "Don’t use in next prompt") !==
        undefined,
    );
    queryArtifactContextButton(host, "Don’t use in next prompt")?.click();
    await waitFor(
      () =>
        queryArtifactContextButton(host, "Use in next prompt") !== undefined,
    );
    expect(host.querySelectorAll(".agentic-turn-attachment")).toHaveLength(1);
    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Continue without the retry file.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();
    await waitFor(
      () => vi.mocked(operations.submitAgentSessionTurn!).mock.calls.length === 1,
    );
    expect(operations.submitAgentSessionTurn).toHaveBeenCalledWith(
      expect.objectContaining({
        attachments: [],
        attachmentEgressConfirmed: false,
      }),
    );
  });

  test("deduplicates exact completed versions and admits only the newest bounded file context", async () => {
    const baseTurn = completedSessionTurn(
      ["Create several files."],
      completedSubmission(),
    );
    const artifacts = Array.from({ length: 10 }, (_, offset) => {
      const index = offset + 1;
      return {
        position: index,
        sessionId: SESSION_ID,
        turnId: baseTurn.turnId,
        artifactId: `brane_${String(index).padStart(32, "0")}`,
        versionId: `brane_${String(index + 10).padStart(32, "0")}`,
        contentObjectId: String(index % 10).repeat(64),
        displayName: `file-${index}.bin`,
        mediaType: "application/octet-stream",
        contentSizeBytes: 2 * 1024 * 1024,
      } as const;
    });
    const turn: AgentSessionTurn = {
      ...baseTurn,
      attachments: [{ ...artifacts[0]!, position: 1 }],
      outputArtifacts: artifacts,
    };
    const { host, operations } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), turn),
    });

    expect(host.querySelector(".agentic-attachment-item")).toBeNull();
    expect(host.textContent).not.toContain("bounded next-turn context omitted");
    expect(
      queryArtifactContextButton(host, "Use in next prompt", "file-1.bin"),
    ).toBeUndefined();
    queryArtifactContextButton(
      host,
      "Don’t use in next prompt",
      "file-10.bin",
    )?.click();
    await waitFor(
      () =>
        queryArtifactContextButton(
          host,
          "Use in next prompt",
          "file-10.bin",
        ) !== undefined,
    );
    expect(
      host.querySelector<HTMLElement>(".agentic-attachment-status")?.dataset
        .visible,
    ).toBe("false");
    expect(host.textContent).not.toContain("bounded next-turn context omitted");
    expect(
      queryArtifactContextButton(host, "Use in next prompt", "file-1.bin"),
    ).toBeUndefined();
    queryArtifactContextButton(
      host,
      "Use in next prompt",
      "file-10.bin",
    )?.click();
    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Use the bounded files.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();
    await waitFor(
      () => vi.mocked(operations.submitAgentSessionTurn!).mock.calls.length === 1,
    );
    expect(
      vi.mocked(operations.submitAgentSessionTurn!).mock.calls[0]?.[0].attachments?.map(
        (artifact) => artifact.versionId,
      ),
    ).toEqual(artifacts.slice(2).map((artifact) => artifact.versionId));
  });

  test("keeps arbitrary pending files selectable and gives them priority over completed context bounds", async () => {
    const baseTurn = completedSessionTurn(
      ["Create bounded context."],
      completedSubmission(),
    );
    const completedArtifacts = Array.from({ length: 8 }, (_, offset) => {
      const index = offset + 1;
      return {
        position: index,
        sessionId: SESSION_ID,
        turnId: baseTurn.turnId,
        artifactId: `brane_${String(index + 30).padStart(32, "0")}`,
        versionId: `brane_${String(index + 40).padStart(32, "0")}`,
        contentObjectId: String((index + 1) % 10).repeat(64),
        displayName: `completed-${index}.bin`,
        mediaType: "application/octet-stream",
        contentSizeBytes: 2 * 1024 * 1024,
      } as const;
    });
    const pendingArtifacts: readonly ImportedLocalArtifact[] = [
      {
        artifactId: `brane_${"a".repeat(32)}`,
        versionId: `brane_${"b".repeat(32)}`,
        contentObjectId: "d".repeat(64),
        displayName: "pending-a.bin",
        mediaType: "application/octet-stream",
        contentSizeBytes: 2 * 1024 * 1024,
      },
      {
        artifactId: `brane_${"c".repeat(32)}`,
        versionId: `brane_${"d".repeat(32)}`,
        contentObjectId: "e".repeat(64),
        displayName: "pending-b.bin",
        mediaType: "application/octet-stream",
        contentSizeBytes: 2 * 1024 * 1024,
      },
    ];
    const importLocalArtifact = vi.fn<
      AgenticViewOperations["importLocalArtifact"]
    >(async ({ input }) => {
      const artifact = pendingArtifacts.find(
        (candidate) => candidate.displayName === input.displayName,
      );
      if (artifact === undefined) throw new TypeError("Unexpected test file.");
      return {
        resultState: "completed",
        resultReason: "stored",
        artifactId: artifact.artifactId,
        artifact,
      };
    });
    const { host, operations } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), {
        ...baseTurn,
        outputArtifacts: completedArtifacts,
      }),
      importLocalArtifact,
    });
    const input = await waitForElement<HTMLInputElement>(
      host,
      'input[type="file"]',
    );
    expect(input.hasAttribute("accept")).toBe(false);
    Object.defineProperty(input, "files", {
      configurable: true,
      value: [
        new File(["a"], "pending-a.bin", {
          type: "application/octet-stream",
        }),
        new File(["b"], "pending-b.bin", {
          type: "application/octet-stream",
        }),
      ],
    });
    input.dispatchEvent(new Event("change", { bubbles: true }));
    await waitFor(() => importLocalArtifact.mock.calls.length === 2);

    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Use pending files first.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();
    await waitFor(
      () => vi.mocked(operations.submitAgentSessionTurn!).mock.calls.length === 1,
    );
    expect(
      vi.mocked(operations.submitAgentSessionTurn!).mock.calls[0]?.[0].attachments?.map(
        (artifact) => artifact.versionId,
      ),
    ).toEqual([
      ...pendingArtifacts.map((artifact) => artifact.versionId),
      ...completedArtifacts.slice(2).map((artifact) => artifact.versionId),
    ]);
  });

  // This full DOM boundary fixture exceeds five seconds on the hosted runner.
  test("fails closed for automatic artifact context when a 2,001-turn session exceeds bounded pagination", async () => {
    const summary = {
      ...emptySession().summary,
      turnCount: 2_001,
    };
    const template = completedSessionTurn([], completedSubmission());
    const oldArtifact = {
      position: 1,
      sessionId: SESSION_ID,
      turnId: "turn-1",
      artifactId: `brane_${"8".repeat(32)}`,
      versionId: `brane_${"9".repeat(32)}`,
      contentObjectId: "c".repeat(64),
      displayName: "old-prefix-file.pdf",
      mediaType: "application/pdf",
      contentSizeBytes: 1,
    } as const;
    const getAgentSession = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSession"]>
    >(async ({ afterSequence }) => {
      const start = afterSequence ?? 0;
      const turns = Array.from({ length: 100 }, (_, offset) => {
        const sequence = start + offset + 1;
        return {
          ...template,
          turnId: `turn-${sequence}`,
          submittedMessageId: `submitted-${sequence}`,
          outputMessageId: `output-${sequence}`,
          submittedTextBlocks: [],
          outputTextBlocks: [],
          outputArtifacts: sequence === 1 ? [oldArtifact] : [],
          acceptedEventSequence: sequence,
          latestEventSequence: sequence,
        } satisfies AgentSessionTurn;
      });
      return {
        summary,
        turns,
        hasMore: true,
        nextCursor: start + 100,
      };
    });
    const pendingFile = new File(["pending"], "pending-only.png", {
      type: "image/png",
    });
    const pendingArtifact = completedArtifactImport(pendingFile).artifact;
    if (pendingArtifact === null) {
      throw new TypeError("Expected pending artifact.");
    }
    const importLocalArtifact = vi.fn<
      AgenticViewOperations["importLocalArtifact"]
    >(async () => ({
      resultState: "completed",
      resultReason: "stored",
      artifactId: pendingArtifact.artifactId,
      artifact: pendingArtifact,
    }));
    const { host, operations } = await renderAgentic({
      durableSession: { summary, turns: [], hasMore: true, nextCursor: null },
      getAgentSession,
      importLocalArtifact,
    });

    await waitFor(() => getAgentSession.mock.calls.length === 20);
    expect(host.textContent).toContain(
      "bounded session read could not prove the newest eligible versions",
    );
    expect(host.textContent).toContain(
      "no prior conversation files will be sent",
    );
    expect(
      queryArtifactContextButton(
        host,
        "Don’t use in next prompt",
        oldArtifact.displayName,
      ),
    ).toBeUndefined();
    expect(
      queryArtifactContextButton(
        host,
        "Use in next prompt",
        oldArtifact.displayName,
      ),
    ).toBeUndefined();

    const input = await waitForElement<HTMLInputElement>(
      host,
      'input[type="file"]',
    );
    Object.defineProperty(input, "files", {
      configurable: true,
      value: [pendingFile],
    });
    input.dispatchEvent(new Event("change", { bubbles: true }));
    await waitFor(() => importLocalArtifact.mock.calls.length === 1);

    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Continue without unproved prior files.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();
    await waitFor(
      () => vi.mocked(operations.submitAgentSessionTurn!).mock.calls.length === 1,
    );
    expect(operations.submitAgentSessionTurn).toHaveBeenCalledWith(
      expect.objectContaining({
        attachments: [pendingArtifact],
        attachmentEgressConfirmed: true,
      }),
    );
  }, 15_000);

  test("never selects completed artifacts from an archived session", async () => {
    const imported = completedArtifactImport(
      new File(["archived"], "archived.png", { type: "image/png" }),
    ).artifact;
    if (imported === null) throw new TypeError("Expected imported artifact.");
    const turn: AgentSessionTurn = {
      ...completedSessionTurn(["Archived input."], completedSubmission()),
      attachments: [{ ...imported, position: 1 }],
      attachmentEgressConfirmed: true,
    };
    const view = sessionWithTurn(emptySession(), turn);
    const archivedView: AgentSessionView = {
      ...view,
      summary: { ...view.summary, archived: true },
    };
    const { host, operations } = await renderAgentic({
      durableSession: archivedView,
    });

    expect(
      host.querySelector("button[data-artifact-context-action]"),
    ).toBeNull();
    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Do not reuse archived material.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();
    await waitFor(
      () => vi.mocked(operations.submitAgentSessionTurn!).mock.calls.length === 1,
    );
    expect(operations.submitAgentSessionTurn).toHaveBeenCalledWith(
      expect.objectContaining({
        attachments: [],
        attachmentEgressConfirmed: false,
      }),
    );
  });
});
