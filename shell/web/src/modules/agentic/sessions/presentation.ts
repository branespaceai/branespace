import type { AgentSessionLiveActivity, AgentSessionTurn, AgentSessionView, DurableModelOnlyAgentRunCatalog, ModelOnlyAgentRunSubmission, ImportedLocalArtifact } from "../../../contracts/agents/agentic";
import { clearNode, element } from "../workspace/view";
import type { WorkspaceElements } from "../workspace/view";
import { renderSessionMessage, sessionRunFacts } from "./messages";
import { outcomeClass } from "../workspace/feedback";
import { boundedSpatialText } from "../semantic/projection/items";
import type { FunctionToolActivityElements } from "../functionTools/functionToolReceipts";


export interface AgentSessionActivityDisclosureState {
  readonly open: boolean;
}

export function renderSubmission(
  elements: WorkspaceElements,
  submission: ModelOnlyAgentRunSubmission,
): void {
  elements.resultSection.classList.remove("agentic-result-card--notice");
  elements.resultSection.hidden = false;
  clearNode(elements.result);
  clearNode(elements.resultFacts);
  elements.result.dataset.spatialReady = "true";
  if (submission.state === "outcome_unknown") {
    const warning = element(
      "div",
      "agentic-outcome agentic-outcome--unknown",
      "Command outcome is unknown. This view will not retry or submit another effect. Refresh durable runs and inspect Core before deciding what to do next.",
    );
    warning.setAttribute("role", "alert");
    elements.result.append(warning);
    if (submission.result !== null) {
      elements.result.append(element("p", "agentic-reason", submission.result.resultReason));
      renderResultFacts(elements.resultFacts, submission.result);
    }
    elements.result.focus();
    return;
  }
  const result = submission.result;
  const outcome = element(
    "div",
    `agentic-outcome agentic-outcome--${outcomeClass(result.resultState)}`,
  );
  outcome.append(
    element("strong", "", result.resultState),
    element("span", "", result.resultReason),
  );
  elements.result.append(outcome);
  if (result.output !== null && result.output.length > 0) {
    const output = element("div", "agentic-output");
    for (const block of result.output) {
      output.append(element("p", "", block));
    }
    elements.result.append(output);
  } else {
    elements.result.append(
      element("p", "agentic-reason", "No readable response was returned."),
    );
  }
  renderResultFacts(elements.resultFacts, result);
  elements.result.focus();
}

function renderResultFacts(
  target: HTMLElement,
  result: NonNullable<ModelOnlyAgentRunSubmission["result"]>,
): void {
  const facts: readonly [string, string | number | null][] = [
    ["Agent invocation", result.agentRunInvocationId],
    ["Job", result.jobId],
    ["Run", result.runId],
    ["Move", result.moveId],
    ["Child model invocation", result.childModelInvocationId],
    ["Outer trace event", result.traceEventId],
    ["Trace sequence", result.traceEventSequence],
  ];
  for (const [label, value] of facts) {
    if (value === null) continue;
    const row = element("div", "agentic-fact");
    row.append(element("dt", "", label), element("dd", "", String(value)));
    target.append(row);
  }
}

export function renderHistory(
  elements: WorkspaceElements,
  catalog: DurableModelOnlyAgentRunCatalog,
): void {
  clearNode(elements.history);
  elements.historyStatus.textContent = catalog.historyTruncated
    ? `Showing a bounded history window through event ${catalog.scannedThroughSequence}; the event scan was truncated.`
    : `Lifecycle evidence restored through event ${catalog.scannedThroughSequence}. Request and output content were not retained.`;
  if (catalog.runs.length === 0) {
    elements.history.append(
      element("p", "agentic-empty", "No durable model-only Agent Runs found."),
    );
    return;
  }
  for (const run of catalog.runs) {
    const card = element("article", "agentic-history-item");
    card.dataset.spatialId = run.jobId;
    card.dataset.spatialTitle = `Agent Run · ${run.inspectionState}`;
    card.dataset.spatialSummary = boundedSpatialText(run.inspectionReason);
    card.dataset.spatialType = "agent.run.lifecycle";
    card.dataset.spatialRole = "neutral";
    card.dataset.spatialCreatedAt = run.createdAt;
    const header = element("header", "agentic-history-item__header");
    const state = element(
      "span",
      `agentic-history-state agentic-history-state--${outcomeClass(run.inspectionState)}`,
      run.inspectionState,
    );
    const time = document.createElement("time");
    time.dateTime = run.createdAt;
    time.textContent = run.createdAt;
    header.append(state, time);
    card.append(
      header,
      element("code", "agentic-history-id", run.jobId),
      element("p", "agentic-history-reason", run.inspectionReason),
      element(
        "p",
        "agentic-history-lifecycle",
        `Job ${run.jobState ?? "unknown"} · Run ${run.runState ?? "unknown"} · Move ${run.moveState ?? "unknown"}`,
      ),
    );
    elements.history.append(card);
  }
}

export function renderNoAgentSession(
  elements: WorkspaceElements,
  message = "Start a conversation.",
): void {
  elements.resultSection.classList.remove("agentic-result-card--notice");
  elements.resultSection.hidden = true;
  clearNode(elements.result);
  clearNode(elements.resultFacts);
  clearNode(elements.history);
  delete elements.result.dataset.spatialReady;
  elements.cancelTurn.hidden = true;
  elements.result.append(element("p", "agentic-empty", message));
  elements.historyStatus.textContent =
    "No messages yet.";
}

export function renderAgentSession(
  elements: WorkspaceElements,
  view: AgentSessionView,
  liveActivityByTurn: ReadonlyMap<string, AgentSessionLiveActivity> = new Map(),
  includedArtifactVersionIds: ReadonlySet<string> = new Set(),
  excludedArtifactVersionIds: ReadonlySet<string> = new Set(),
  eligibleArtifactVersionIds: ReadonlySet<string> = new Set(),
  activityDisclosureByTurn: ReadonlyMap<
    string,
    AgentSessionActivityDisclosureState
  > = new Map(),
  onActivityDisclosureToggle?: (turnId: string, open: boolean) => void,
  toolActivityForTurn?: (turn: AgentSessionTurn) => FunctionToolActivityElements | undefined,
  canEditFileInput = false,
): void {
  const focusedActivityTurnId = focusedActivitySummaryTurnId(elements.history);
  const focusedToolControl =
    document.activeElement instanceof HTMLElement &&
      elements.history.contains(document.activeElement) &&
      document.activeElement.closest(".agentic-tool-receipts")
      ? document.activeElement
      : undefined;
  elements.resultSection.classList.remove("agentic-result-card--notice");
  elements.resultSection.hidden = true;
  clearNode(elements.result);
  clearNode(elements.resultFacts);
  clearNode(elements.history);
  const latest = view.turns.at(-1);
  if (latest === undefined) {
    delete elements.result.dataset.spatialReady;
    elements.result.append(
      element(
        "p",
        "agentic-empty",
        "Start a conversation.",
      ),
    );
  } else {
    elements.result.dataset.spatialReady = "true";
    const active =
      latest.state === "queued" ||
      latest.state === "running" ||
      latest.state === "cancellation_requested";
    const outcome = element(
      "div",
      `agentic-outcome agentic-outcome--${outcomeClass(latest.state)}`,
    );
    outcome.append(
      element("strong", "", latest.state),
      element(
        "span",
        "",
        active
          ? latest.state === "queued"
            ? "Queued"
            : latest.state === "cancellation_requested"
              ? "Stopping when safe…"
              : "Working…"
          : latest.reason,
      ),
    );
    elements.result.append(outcome);
    for (const [label, value] of sessionRunFacts(latest)) {
      if (value === null) continue;
      const row = element("div", "agentic-fact");
      row.append(element("dt", "", label), element("dd", "", value));
      elements.resultFacts.append(row);
    }
  }

  const historyStatus = view.hasMore
    ? `Showing ${view.turns.length} exchanges; more history is available.`
    : `${view.turns.length} ${view.turns.length === 1 ? "exchange" : "exchanges"}`;
  if (elements.historyStatus.textContent !== historyStatus) {
    elements.historyStatus.textContent = historyStatus;
  }
  if (view.turns.length === 0) {
    elements.history.append(
      element("p", "agentic-empty", "No messages in this session yet."),
    );
    return;
  }
  const earlierTurnArtifactVersionIds = new Set<string>();
  for (const turn of view.turns) {
    const presentationTurn = turnAtFirstTurnArtifactVersionAppearances(
      turn,
      earlierTurnArtifactVersionIds,
    );
    elements.history.append(
      renderSessionMessage(
        presentationTurn,
        "user",
        undefined,
        includedArtifactVersionIds,
        excludedArtifactVersionIds,
        eligibleArtifactVersionIds,
      ),
    );
    elements.history.append(
      renderSessionMessage(
        presentationTurn,
        "assistant",
        liveActivityByTurn.get(turn.turnId),
        includedArtifactVersionIds,
        excludedArtifactVersionIds,
        eligibleArtifactVersionIds,
        activityDisclosureByTurn.get(turn.turnId),
        onActivityDisclosureToggle,
        toolActivityForTurn?.(turn),
        canEditFileInput,
      ),
    );
  }
  restoreActivitySummaryFocus(elements.history, focusedActivityTurnId);
  if (focusedToolControl?.isConnected) {
    focusedToolControl.focus({ preventScroll: true });
  }
}

function turnAtFirstTurnArtifactVersionAppearances(
  turn: AgentSessionTurn,
  earlierTurnVersionIds: Set<string>,
): AgentSessionTurn {
  // Accepted turns retain inherited context selectors, but their projection does
  // not distinguish those from newly selected files. Keep that durable context
  // untouched and suppress an exact immutable version only on later turns. An
  // input and output in its originating turn remain distinct provenance roles.
  const attachments = versionsAbsentFromEarlierTurns(
    turn.attachments,
    earlierTurnVersionIds,
  );
  const outputArtifacts = versionsAbsentFromEarlierTurns(
    turn.outputArtifacts,
    earlierTurnVersionIds,
  );
  const acquiredArtifacts = versionsAbsentFromEarlierTurns(turn.acquiredArtifacts ?? [], earlierTurnVersionIds);
  for (const artifact of [...turn.attachments, ...turn.outputArtifacts, ...(turn.acquiredArtifacts ?? [])]) {
    earlierTurnVersionIds.add(artifact.versionId);
  }
  return {
    ...turn,
    attachments,
    outputArtifacts,
    acquiredArtifacts,
  };
}

function versionsAbsentFromEarlierTurns<T extends ImportedLocalArtifact>(
  artifacts: readonly T[],
  earlierTurnVersionIds: ReadonlySet<string>,
): readonly T[] {
  const sourceVersionIds = new Set<string>();
  return artifacts.filter((artifact) => {
    if (
      earlierTurnVersionIds.has(artifact.versionId) ||
      sourceVersionIds.has(artifact.versionId)
    ) {
      return false;
    }
    sourceVersionIds.add(artifact.versionId);
    return true;
  });
}

function focusedActivitySummaryTurnId(history: HTMLElement): string | undefined {
  const focused = history.ownerDocument.activeElement;
  if (
    !(focused instanceof HTMLElement) ||
    !history.contains(focused) ||
    !focused.matches("summary.agentic-live-activity__summary")
  ) {
    return undefined;
  }
  return focused.closest<HTMLDetailsElement>("details.agentic-live-activity")
    ?.dataset.turnId;
}

function restoreActivitySummaryFocus(
  history: HTMLElement,
  turnId: string | undefined,
): void {
  if (turnId === undefined) return;
  for (const region of history.querySelectorAll<HTMLDetailsElement>(
    "details.agentic-live-activity[data-turn-id]",
  )) {
    if (region.dataset.turnId !== turnId) continue;
    region
      .querySelector<HTMLElement>("summary.agentic-live-activity__summary")
      ?.focus({ preventScroll: true });
    return;
  }
}
