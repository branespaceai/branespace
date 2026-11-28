import type {
  AgentSessionTurn,
  AgentSessionView,
} from "../../../contracts/agents/agentic";
import {
  isFunctionToolSessionTurn,
  type FunctionToolReceipt,
  type FunctionToolReceiptOperations,
  type FunctionToolReceiptPage,
  type NativeToolActivity,
} from "../../../contracts/functionTools/functionToolReceipts";
import type { NativeToolSelection } from "../../../contracts/onboarding/onboarding";

export interface FunctionToolActivityElements {
  readonly root: HTMLElement;
  readonly summary: HTMLElement;
  readonly failedNativeTools?: readonly NativeToolSelection["capabilityName"][];
}

interface Entry extends FunctionToolActivityElements {
  turn: AgentSessionTurn;
  status: HTMLElement;
  list: HTMLOListElement;
  refresh: HTMLButtonElement;
  first: HTMLButtonElement;
  more: HTMLButtonElement;
  page?: FunctionToolReceiptPage;
  request?: AbortController;
  after: number;
  queued: boolean;
}

/** Bounded read-only projection. A lost response never repeats a tool action. */
export class FunctionToolReceiptControls {
  readonly #entries = new Map<string, Entry>();
  #active = false;
  #disposed = false;
  #inFlight = 0;

  constructor(readonly operations: FunctionToolReceiptOperations,
    private readonly onNativeFailureChange?: (turn: AgentSessionTurn, activity: FunctionToolActivityElements) => void) {}

  reconcile(view: AgentSessionView): void {
    const turns = view.turns.filter(isFunctionToolSessionTurn).slice(-100);
    const ids = new Set(turns.map((turn) => turn.turnId));
    for (const [id, entry] of this.#entries) {
      if (!ids.has(id)) {
        entry.request?.abort();
        this.#entries.delete(id);
      }
    }
    for (const turn of turns.reverse()) {
      let entry = this.#entries.get(turn.turnId);
      if (!entry) {
        entry = this.create(turn);
        this.#entries.set(turn.turnId, entry);
        this.queue(entry);
      } else if (turn.revision !== entry.turn.revision) {
        entry.turn = turn;
        this.queue(entry);
      }
    }
  }

  refresh(turnId?: string): void {
    for (const entry of this.#entries.values()) {
      if (running(entry.turn) && (turnId === undefined || entry.turn.turnId === turnId)) this.queue(entry);
    }
  }

  activityFor(turn: AgentSessionTurn): FunctionToolActivityElements | undefined {
    const entry = this.#entries.get(turn.turnId);
    return entry && { root: entry.root, summary: entry.summary, failedNativeTools: this.failedNativeTools(turn, entry.page) };
  }

  private failedNativeTools(turn: AgentSessionTurn, page?: FunctionToolReceiptPage): NativeToolSelection["capabilityName"][] {
    if (turn.state !== "failed" || turn.reasonCode !== "function_tool_run_failed" ||
      page?.state !== "failed" || page.runClassification !== "failed" || page.revision !== turn.revision ||
      page.nativeToolActivity.some(activity => activity.unresolved > 0)) return [];
    const tools: NativeToolSelection["capabilityName"][] = [];
    for (const activity of page.nativeToolActivity) {
      if (!activity.unsuccessful || activity.succeeded > 0) continue;
      if (activity.kind === "image_generation") tools.push("image.generate");
      if (activity.kind === "web_search") tools.push("web.search");
    }
    return tools;
  }

  setActive(active: boolean): void {
    this.#active = active;
    for (const entry of this.#entries.values()) {
      if (active && (!entry.page || running(entry.turn))) this.queue(entry);
    }
    this.drain();
  }

  private create(turn: AgentSessionTurn): Entry {
    const root = document.createElement("section");
    root.className = "agentic-tool-receipts";
    root.dataset.turnId = turn.turnId;
    root.setAttribute("aria-label", "Tool activity");
    const summary = document.createElement("span");
    summary.className = "agentic-tool-receipts__summary";
    summary.textContent = "Tools · loading";
    const heading = document.createElement("h4");
    heading.className = "agentic-session-activity__heading";
    heading.textContent = "Tool activity";
    const status = document.createElement("p");
    status.setAttribute("role", "status");
    const list = document.createElement("ol");
    const actions = document.createElement("div");
    actions.className = "agentic-tool-receipts__actions";
    const refresh = button("Refresh tool activity");
    const first = button("First tool activity page");
    const more = button("More tool activity");
    first.hidden = more.hidden = true;
    const entry: Entry = {
      turn,
      root,
      summary,
      status,
      list,
      refresh,
      first,
      more,
      after: 0,
      queued: false,
    };
    refresh.addEventListener("click", () => this.queue(entry));
    first.addEventListener("click", () => {
      entry.after = 0;
      this.queue(entry);
    });
    more.addEventListener("click", () => {
      if (entry.page?.nextAfterSequence != null) {
        entry.after = entry.page.nextAfterSequence;
        this.queue(entry);
      }
    });
    actions.append(refresh, first, more);
    root.append(heading, status, list, actions);
    return entry;
  }

  private queue(entry: Entry): void {
    if (this.#disposed) return;
    // A preparing turn cannot have tool activity before its Run exists.
    // Canonical session updates start discovery; uncertain recovery stays live.
    if (!entry.page && entry.turn.runId === null &&
      (entry.turn.state === "queued" || entry.turn.state === "running")) {
      entry.queued = false;
      entry.root.hidden = entry.summary.hidden = true;
      return;
    }
    entry.queued = true;
    this.drain();
  }

  private drain(): void {
    if (!this.#active || this.#disposed) return;
    for (const entry of this.#entries.values()) {
      if (this.#inFlight >= 2) break;
      if (entry.queued && !entry.request) void this.read(entry);
    }
  }

  private async read(entry: Entry): Promise<void> {
    entry.queued = false;
    const request = new AbortController();
    const after = entry.after;
    entry.request = request;
    this.#inFlight += 1;
    this.busy(entry, true);
    const deadline = setTimeout(() => request.abort(), 15_000);
    try {
      const page = await this.operations.getTurnReceipts({
        sessionId: entry.turn.sessionId,
        turnId: entry.turn.turnId,
        afterSequence: after,
        pageLimit: 32,
        signal: request.signal,
      });
      if (!this.current(entry, request) || after !== entry.after) return;
      if (request.signal.aborted) throw new Error("Tool receipt read expired");
      const turn = entry.turn;
      if (
        page.sessionId !== turn.sessionId ||
        page.turnId !== turn.turnId ||
        page.executionProfile !== turn.executionProfile ||
        page.revision < turn.revision ||
        (page.revision === turn.revision && page.state !== turn.state) ||
        (turn.jobId !== null && page.jobId !== turn.jobId) ||
        (turn.runId !== null && page.runId !== turn.runId) ||
        (turn.agentRunInvocationId !== null &&
          page.invocationId !== turn.agentRunInvocationId) ||
        (entry.page !== undefined &&
          (page.revision < entry.page.revision ||
            page.knownAttemptCount < entry.page.knownAttemptCount ||
            page.knownUnsuccessfulCount < entry.page.knownUnsuccessfulCount ||
            entry.page.nativeToolActivity.some((previous) => {
              const current = page.nativeToolActivity.find(
                (item) => item.kind === previous.kind,
              );
              return (
                (current?.succeeded ?? 0) < previous.succeeded ||
                (current?.unsuccessful ?? 0) < previous.unsuccessful
              );
            })))
      )
        throw new Error("Stale tool receipts");
      const oldFailures = this.failedNativeTools(turn, entry.page);
      entry.page = page;
      this.render(entry);
      const failedNativeTools = this.failedNativeTools(turn, page);
      if (oldFailures.join() !== failedNativeTools.join()) {
        this.onNativeFailureChange?.(turn, { root: entry.root, summary: entry.summary, failedNativeTools });
      }
    } catch {
      if (this.current(entry, request)) {
        entry.root.hidden = false;
        entry.summary.hidden = false;
        entry.summary.dataset.attention = "true";
        entry.summary.textContent = "Tools · refresh needed";
        entry.status.textContent = entry.page
          ? "Tool activity could not be refreshed. The entries below are the last verified tool activity."
          : "Tool activity could not be read. Refresh to check its durable status.";
        entry.more.hidden = true;
      }
    } finally {
      clearTimeout(deadline);
      this.#inFlight -= 1;
      if (this.current(entry, request)) {
        entry.request = undefined;
        this.busy(entry, false);
      }
      this.drain();
    }
  }

  private current(entry: Entry, request: AbortController): boolean {
    return (
      !this.#disposed &&
      this.#entries.get(entry.turn.turnId) === entry &&
      entry.request === request
    );
  }

  private busy(entry: Entry, busy: boolean): void {
    entry.refresh.disabled = entry.first.disabled = entry.more.disabled = busy;
    entry.root.setAttribute("aria-busy", String(busy));
  }

  private render(entry: Entry): void {
    const page = entry.page!;
    const uncertain =
      page.state === "outcome_unknown" ||
      page.runClassification === "outcome_unknown";
    const unavailable =
      page.runClassification === "unavailable" ||
      page.runClassification === "structural_invalid";
    const native = page.nativeToolActivity;
    const succeeded =
      page.knownAttemptCount - page.knownUnsuccessfulCount +
      native.reduce((sum, item) => sum + item.succeeded, 0);
    const unsuccessful =
      page.knownUnsuccessfulCount +
      native.reduce((sum, item) => sum + item.unsuccessful, 0);
    const unresolved = native.reduce((sum, item) => sum + item.unresolved, 0);
    const soleNativeKind = page.knownAttemptCount === 0 && native.length === 1 ? native[0]?.kind : undefined;
    const label = soleNativeKind ? NATIVE_LABELS[soleNativeKind] : "Tools";
    const approvalsExpired = unsuccessful > 0 && !uncertain &&
      page.items.filter(item => localApprovalRefusal(item) === "approval_expired").length === unsuccessful;
    const counts = activityCounts({ succeeded, unsuccessful, unresolved }, soleNativeKind, uncertain, approvalsExpired);
    const onlyReceipt = uncertain && page.knownAttemptCount === 1 && native.length === 0
      ? page.items[0] : undefined;
    entry.root.hidden =
      !uncertain && !unavailable && page.state === "completed" &&
      succeeded + unsuccessful + unresolved === 0 &&
      !entry.root.contains(document.activeElement);
    entry.summary.hidden = entry.root.hidden;
    entry.summary.dataset.attention = String(unavailable || unsuccessful > 0 || unresolved > 0 || (uncertain && !counts));
    if (unavailable) {
      entry.summary.textContent = "Tools · inspection unavailable";
      entry.status.textContent = "Core could not verify this Run’s current state. Its last verified tool activity is shown below.";
    } else {
      entry.summary.textContent = onlyReceipt ? receiptLabel(onlyReceipt)
        : counts ? `${label} · ${counts}` : uncertain ? "Tools · outcome uncertain" : "Tools";
      if (uncertain) {
        entry.status.textContent = succeeded + unsuccessful > 0
          ? "These are the tool results Branespace could confirm."
          : "No tool result has been confirmed for this turn.";
      } else {
        entry.status.textContent = page.completedWithToolLimitations
          ? "The response completed with tool limitations. Review the unsuccessful attempts below."
          : counts ? `${counts}.` : "No tool activity has been recorded yet.";
      }
    }
    entry.list.replaceChildren(
      ...native.map(item => nativeActivityRow(item, uncertain)), ...page.items.map(receiptRow),
    );
    entry.first.hidden = entry.after === 0;
    entry.more.hidden = page.nextAfterSequence === null;
  }

  dispose(): void {
    this.#disposed = true;
    for (const entry of this.#entries.values()) {
      entry.request?.abort();
      entry.root.remove();
      entry.summary.remove();
    }
    this.#entries.clear();
  }
}

const NATIVE_LABELS = {
  web_search: "Web search",
  image_generation: "Image generation",
  computer_execution: "Computer actions",
  computer_artifact_acquisition: "File access",
} as const;

function activityCounts(counts: Omit<NativeToolActivity, "kind">, kind: NativeToolActivity["kind"] | undefined,
  uncertain: boolean, approvalsExpired = false): string {
  const failureLabel = approvalsExpired
    ? (counts.unsuccessful === 1 ? "approval expired" : "approvals expired")
    : "unsuccessful";
  return [
    counts.succeeded ? `${counts.succeeded} ${kind === "computer_execution" ? "completed" : "succeeded"}` : "",
    counts.unsuccessful ? `${counts.unsuccessful} ${failureLabel}` : "",
    counts.unresolved ? `${counts.unresolved} ${uncertain ? "unconfirmed" : "awaiting confirmation"}` : "",
  ].filter(Boolean).join(" · ");
}

function nativeActivityRow(activity: NativeToolActivity, uncertain: boolean): HTMLLIElement {
  const row = document.createElement("li");
  const heading = document.createElement("strong");
  heading.textContent = `${NATIVE_LABELS[activity.kind]} · ${activityCounts(activity, activity.kind, uncertain)}`;
  row.append(heading);
  return row;
}

function receiptLabel(receipt: FunctionToolReceipt): string {
  return `${receipt.displayName} · ${receipt.settlement === "succeeded" ? "succeeded" : "unsuccessful"}`;
}

function localApprovalRefusal(receipt: FunctionToolReceipt) {
  if (receipt.settlement === "failed" && receipt.effectCertainty === "no_effect" &&
      (receipt.stage === "proposal" || receipt.stage === "authorization") &&
      (receipt.reasonCode === "approval_expired" || receipt.reasonCode === "approval_denied")) {
    return receipt.reasonCode;
  }
}

function receiptRow(receipt: FunctionToolReceipt): HTMLLIElement {
  const row = document.createElement("li");
  row.dataset.settlement = receipt.settlement;
  const heading = document.createElement("strong");
  heading.textContent = receiptLabel(receipt);
  const details = document.createElement("p");
  const next = document.createElement("p");
  const refusal = localApprovalRefusal(receipt);
  if (refusal === "approval_expired") {
    details.textContent = "The approval expired before this tool ran.";
    next.textContent = "To try again, send a new prompt and approve the tool in this conversation.";
  } else if (refusal === "approval_denied") {
    details.textContent = "You declined this tool request. The tool did not run.";
  } else if (receipt.reasonCode === "local_storage_busy_before_dispatch" && receipt.stage === "dispatch" &&
      receipt.settlement === "failed" && receipt.effectCertainty === "no_effect") {
    details.textContent = "Local storage was busy before Core could send the approved request. This tool call did not run.";
    next.textContent = "Review any completed steps before submitting a new request.";
  } else {
    details.textContent = `${receipt.effectCertainty === "no_effect" ? "No effect" : "Effect confirmed"} · ${receipt.stage}${receipt.reasonCode ? ` · ${receipt.reasonCode}` : ""}`;
    next.textContent = NEXT_ACTION[receipt.nextAction];
  }
  next.hidden = !next.textContent;
  const time = document.createElement("time");
  time.dateTime = receipt.settledAt ?? receipt.rejectedAt!;
  time.textContent = new Date(time.dateTime).toLocaleString();
  row.append(heading, details, next, time);
  return row;
}

const NEXT_ACTION = {
  none: "",
  inspect_run: "Inspect the Run before taking further action.",
  revise_request: "Revise the request if you choose to start another attempt.",
  review_tool_settings:
    "Review the tool and Connection in System → Profiles and Connections.",
  review_authorization:
    "Review permissions and the operation’s approval status.",
} as const;

function button(text: string): HTMLButtonElement {
  const result = document.createElement("button");
  result.type = "button";
  result.className = "br-button agentic-secondary-action";
  result.textContent = text;
  return result;
}
function running(turn: AgentSessionTurn): boolean {
  return ["queued", "running", "cancellation_requested"].includes(turn.state);
}
