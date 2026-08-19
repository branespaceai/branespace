import { afterEach, describe, expect, test, vi } from "vitest";

import type {
  Disposable,
  FrontendModuleContext,
  FrontendViewContext,
} from "../../composition/contracts";
import type {
  AgenticHostOperations,
  AgenticProviderCatalog,
  AgenticRuntimeOperations,
  AgenticViewOperations,
  DurableModelOnlyAgentRunCatalog,
  ModelOnlyAgentRunSubmission,
  ModelOptionCatalog,
} from "../../contracts/agentic";
import {
  AGENTIC_FRONTEND_MODULE_ID,
  AGENTIC_WORKSPACE_CONTRIBUTION_ID,
} from "./descriptor";
import { createAgenticModule } from "./module";

const AGENT_PROVIDER = "ai.branespace.agent.default";
const MODEL_PROVIDER = "ai.branespace.model.default";
const MODEL_ID = "local-model:latest";
const disposers: Disposable[] = [];

describe("Agentic workspace interaction boundary", () => {
  afterEach(async () => {
    for (const disposable of disposers.splice(0).reverse()) {
      await disposable.dispose();
    }
    document.body.replaceChildren();
  });

  test("submits one exact model-only intent and renders transient output with durable identifiers", async () => {
    const submitModelOnlyRun = vi
      .fn<AgenticViewOperations["submitModelOnlyRun"]>()
      .mockResolvedValue(completedSubmission());
    const { host } = await renderAgentic(submitModelOnlyRun);

    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    await waitFor(() => queryButton(host, "Run in Core")?.disabled === false);
    goal.value = "Inspect this bounded task.";
    queryButton(host, "Run in Core")?.click();

    await waitFor(() => submitModelOnlyRun.mock.calls.length === 1);
    expect(submitModelOnlyRun).toHaveBeenCalledWith({
      intent: {
        agentProviderId: AGENT_PROVIDER,
        modelProviderId: MODEL_PROVIDER,
        modelId: MODEL_ID,
        goal: "Inspect this bounded task.",
      },
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => host.textContent?.includes("real model output"));
    expect(host.textContent).toContain("agent-invocation-1");
    expect(host.textContent).toContain("job-1");
    expect(host.textContent).toContain(
      "Goal and model output are not retained by this profile",
    );
  });

  test("locks the view after an uncertain outcome and never submits twice", async () => {
    const submitModelOnlyRun = vi
      .fn<AgenticViewOperations["submitModelOnlyRun"]>()
      .mockResolvedValue({
        state: "outcome_unknown",
        attemptId: "attempt-unknown",
        result: null,
      });
    const { host } = await renderAgentic(submitModelOnlyRun);

    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    await waitFor(() => queryButton(host, "Run in Core")?.disabled === false);
    goal.value = "Do not retry this effect.";
    queryButton(host, "Run in Core")?.click();

    await waitFor(() => host.textContent?.includes("Command outcome is unknown"));
    const locked = queryButton(host, "Submission locked after uncertainty");
    expect(locked?.disabled).toBe(true);
    expect(goal.disabled).toBe(true);
    host.querySelector("form")?.dispatchEvent(
      new SubmitEvent("submit", { bubbles: true, cancelable: true }),
    );
    await Promise.resolve();
    expect(submitModelOnlyRun).toHaveBeenCalledTimes(1);
  });
});

async function renderAgentic(
  submitModelOnlyRun: AgenticViewOperations["submitModelOnlyRun"],
) {
  const listModelOptions = vi
    .fn<AgenticViewOperations["listModelOptions"]>()
    .mockResolvedValue(modelOptions());
  const listDurableModelOnlyRuns = vi
    .fn<AgenticViewOperations["listDurableModelOnlyRuns"]>()
    .mockResolvedValue(emptyHistory());
  const operations: AgenticViewOperations = {
    listModelOptions,
    submitModelOnlyRun,
    listDurableModelOnlyRuns,
  };
  const commands: AgenticHostOperations = {
    bindAgenticView: vi.fn(() => operations),
  };
  const runtime: AgenticRuntimeOperations = {
    listProviders: vi.fn(async () => providerCatalog()),
  };
  const module = createAgenticModule({ runtime, commands });
  const moduleRuntime = await module.activate(moduleContext());
  disposers.push(moduleRuntime);
  const controller = await moduleRuntime.createView(
    AGENTIC_WORKSPACE_CONTRIBUTION_ID,
    viewContext(),
  );
  disposers.push(controller);
  const host = document.createElement("div");
  document.body.append(host);
  const mounted = await controller.mount(host, viewContext());
  if (mounted !== undefined) {
    disposers.push(mounted);
  }
  await waitFor(() => host.textContent?.includes("1 agent provider"));
  return { host, operations };
}

function moduleContext(): FrontendModuleContext {
  const disposable = () => ({ dispose() {} });
  return {
    moduleId: AGENTIC_FRONTEND_MODULE_ID,
    abortSignal: new AbortController().signal,
    extensions: { contribute: disposable },
    presentations: { register: disposable, decorate: disposable },
    uiCommands: { register: disposable },
  };
}

function viewContext(): FrontendViewContext {
  return {
    view: {
      id: "2aaaaaaa-0000-0000-8000-000000000002",
      moduleId: AGENTIC_FRONTEND_MODULE_ID,
      contributionId: AGENTIC_WORKSPACE_CONTRIBUTION_ID,
      hostId: "ai.branespace.shell.native",
      title: "Agentic",
      state: {},
      createdAt: 1,
    },
    abortSignal: new AbortController().signal,
    extensions: { createOutlet: () => ({ dispose() {} }) },
    setTitle() {},
  };
}

function providerCatalog(): AgenticProviderCatalog {
  return {
    runtimeStarted: true,
    lifecycleError: null,
    activationError: null,
    agentProviders: [
      {
        providerId: AGENT_PROVIDER,
        providerPluginId: "ai.branespace.agent",
        capabilityName: "agent.run",
        riskClass: "high",
      },
    ],
    modelProviders: [
      {
        providerId: MODEL_PROVIDER,
        providerPluginId: "ai.branespace.model",
        capabilityName: "model.infer",
        riskClass: "high",
      },
    ],
  };
}

function modelOptions(): ModelOptionCatalog {
  return {
    state: "ready",
    reason: null,
    requestedProviderId: MODEL_PROVIDER,
    providerId: MODEL_PROVIDER,
    providerPluginId: "ai.branespace.model",
    capabilityName: "model.infer",
    providerClass: "local_process",
    dataEgressClass: "local_only",
    connectionTypeId: null,
    providerArtifactDigest: null,
    options: [{ modelId: MODEL_ID, availability: "available" }],
  };
}

function emptyHistory(): DurableModelOnlyAgentRunCatalog {
  return {
    runs: [],
    scannedThroughSequence: 0,
    historyTruncated: false,
  };
}

function completedSubmission(): ModelOnlyAgentRunSubmission {
  return {
    state: "received",
    attemptId: "attempt-1",
    result: {
      resultState: "completed",
      resultReason: "agent run completed.",
      invocationState: "succeeded",
      invocationReason: "agent run completed.",
      agentRunInvocationId: "agent-invocation-1",
      jobId: "job-1",
      runId: "run-1",
      moveId: "move-1",
      childModelInvocationId: "model-invocation-1",
      traceEventId: "trace-event-1",
      traceEventSequence: 42,
      output: ["real model output"],
    },
  };
}

function queryButton(root: ParentNode, label: string) {
  return Array.from(root.querySelectorAll("button")).find(
    (button) => button.textContent?.trim() === label,
  );
}

async function waitForElement<T extends Element>(
  root: ParentNode,
  selector: string,
): Promise<T> {
  await waitFor(() => root.querySelector(selector) !== null);
  const value = root.querySelector<T>(selector);
  if (value === null) {
    throw new Error(`Missing ${selector}.`);
  }
  return value;
}

async function waitFor(assertion: () => boolean | undefined): Promise<void> {
  for (let attempt = 0; attempt < 100; attempt += 1) {
    if (assertion()) {
      return;
    }
    await new Promise((resolve) => window.setTimeout(resolve, 2));
  }
  throw new Error("Timed out waiting for Agentic workspace state.");
}
