import type { AgentSessionActivity, AgentSessionLiveActivity, AgentSessionLiveActivityItem, AgentSessionView } from "../../../contracts/agents/agentic";
import type { ArtifactCompositionController } from "../artifacts/composition/composition";
import type { FunctionToolRunControls } from "../functionTools/functionToolControls";
import type { FunctionToolReceiptControls } from "../functionTools/functionToolReceipts";
import type { WorkspaceElements } from "../workspace/view";
import { renderAgentSession } from "./presentation";
import { isActiveSessionTurn, isTerminalSessionTurn } from "./snapshot";
const MAX_LIVE_ACTIVITY_ITEMS = 512;
const CONVERSATION_FOLLOW_THRESHOLD_PX = 96;
const CONVERSATION_FOLLOW_POSITION_EPSILON_PX = 1;

function newerContextItem(next: AgentSessionLiveActivityItem, previous?: AgentSessionLiveActivityItem): boolean {
  if (!previous) return true;
  if (previous.contextTerminal) return false;
  const revision = next.contextRevision ?? 0;
  const before = previous.contextRevision ?? 0;
  return revision > before || (revision === before && next.contextTerminal === true);
}


interface ActivityDisclosureState {
  readonly open: boolean;
  readonly active: boolean;
}
interface ActivityProjectionOptions {
  readonly sessionId: string;
  readonly getElements: () => WorkspaceElements | undefined;
  readonly getSession: () => AgentSessionView | undefined;
  readonly isDisposed: () => boolean;
  readonly canEditFileInput: () => boolean;
  readonly hasPendingApproval: () => boolean;
  readonly artifacts: ArtifactCompositionController;
  readonly functionToolRun: FunctionToolRunControls | undefined;
  readonly functionToolReceipts: FunctionToolReceiptControls | undefined;
  readonly onThumbnailsChanged: () => void;
}
/** Disposable live output, disclosure and follow-tail projection; never durable truth. */
export class SessionActivityProjection {
  readonly #liveActivityByTurn = new Map<string, AgentSessionLiveActivity>();
  readonly #activityCursorByTurn = new Map<string, number>();
  readonly #activityDisclosureByTurn = new Map<string, ActivityDisclosureState>();
  #autoFollowConversation = true;
  #conversationFollowFrame: number | undefined;
  #conversationFollowScrollTop: number | undefined;
  #activityRenderSequence = 0;
  #pendingActivityRender: number | undefined;
  #active = false;
  constructor(private readonly options: ActivityProjectionOptions) { }
  get activityCursors(): ReadonlyMap<string, number> { return this.#activityCursorByTurn; }
  /** The browser's disposable live projection for one turn, if any. */
  liveActivity(turnId: string): AgentSessionLiveActivity | undefined { return this.#liveActivityByTurn.get(turnId); }
  setActive(active: boolean): void {
    this.#active = active;
    if (!active) { this.cancelConversationFollow(); this.#conversationFollowScrollTop = undefined; }
  }
  follow(): void {
    this.#autoFollowConversation = true;
    const elements = this.options.getElements();
    if (elements) this.scheduleConversationFollow(elements);
  }
  onScroll(): void {
    const elements = this.options.getElements();
    if (!elements) return;
    if (readerIsNearBottom(elements.reader)) {
      this.#autoFollowConversation = true;
      this.#conversationFollowScrollTop = undefined;
      return;
    }
    if (this.#conversationFollowScrollTop !== undefined && Math.abs(elements.reader.scrollTop - this.#conversationFollowScrollTop) <= CONVERSATION_FOLLOW_POSITION_EPSILON_PX) {
      // A delayed programmatic scroll event still refers to our prior follow position.
      this.scheduleConversationFollow(elements);
      return;
    }
    this.#conversationFollowScrollTop = undefined;
    this.#autoFollowConversation = false;
    this.cancelConversationFollow();
  }
  acceptSnapshot(selected: AgentSessionView): void {
    const elements = this.options.getElements();
    if (!elements) return;
    if (elements.outputAnnouncer.dataset.turnId !== selected.summary.activeTurnId ||
      selected.summary.activeTurnState === "cancellation_requested") {
      elements.outputAnnouncer.textContent = "";
      delete elements.outputAnnouncer.dataset.turnId;
    }
    const retainedTurnIds = new Set(selected.turns.map((turn) => turn.turnId));
    for (const turnId of this.#activityCursorByTurn.keys()) {
      if (!retainedTurnIds.has(turnId)) this.#activityCursorByTurn.delete(turnId);
    }
    for (const turn of selected.turns) {
      const persisted = turn.contextCompaction;
      if (persisted) {
        const current = this.#liveActivityByTurn.get(turn.turnId) ?? { outputText: "", items: [] };
        const id = String(persisted.progress.operation_id);
        const item = liveActivityItem({
            sessionId: turn.sessionId, turnId: turn.turnId, sequence: 0,
            timestamp: persisted.timestamp, kind: "context_compaction", sourceClass: "core",
            payload: persisted.progress,
        });
        if (item && newerContextItem(item, current.items.find((entry) => entry.contextOperationId === id))) {
          this.#liveActivityByTurn.set(turn.turnId, {
            outputText: current.outputText,
            items: [...current.items.filter((entry) => entry.contextOperationId !== id), item],
          });
        }
      }
      if (!isTerminalSessionTurn(turn) && turn.state !== "cancellation_requested") {
        continue;
      }
      const activity = this.#liveActivityByTurn.get(turn.turnId);
      if (activity !== undefined && activity.outputText.length > 0) {
        // Live output is provisional. Once Core stops a turn, only its durable
        // output may remain visible. Safe status/reasoning/tool summaries can
        // stay in this browser projection for context until it is refreshed.
        this.#liveActivityByTurn.set(turn.turnId, {
          outputText: "",
          items: activity.items,
        });
      }
    }
  }
  dispose(): void {
    this.#pendingActivityRender = undefined;
    this.cancelConversationFollow();
    this.#conversationFollowScrollTop = undefined;
  }


  applySessionActivity(activity: AgentSessionActivity): void {
    const elements = this.options.getElements();
    const selected = this.options.getSession();
    const turn = selected?.turns.find((candidate) => candidate.turnId === activity.turnId);
    if (
      elements === undefined ||
      selected === undefined ||
      activity.sessionId !== this.options.sessionId ||
      turn === undefined ||
      activity.sequence <= (this.#activityCursorByTurn.get(activity.turnId) ?? 0)
    ) {
      return;
    }
    this.#activityCursorByTurn.set(activity.turnId, activity.sequence);
    if (
      (activity.kind === "output_text_delta" || activity.kind === "output_text_snapshot") &&
      (isTerminalSessionTurn(turn) || turn.state === "cancellation_requested")
    ) {
      return;
    }
    const current = this.#liveActivityByTurn.get(activity.turnId) ?? {
      outputText: "",
      items: [],
    };
    let outputText = current.outputText;
    let items = current.items;
    let newestOutputDelta: string | undefined;
    if (activity.kind === "output_text_snapshot") {
      outputText = activity.payload.text_blocks as readonly string[];
      newestOutputDelta = outputText.join("\n\n");
    } else if (activity.kind === "output_text_delta") {
      const delta = activity.payload.text;
      if (typeof delta === "string" && typeof outputText === "string") {
        outputText += delta;
        if (delta.length > 0) newestOutputDelta = delta;
      }
    } else {
      const item = liveActivityItem(activity);
      if (item !== undefined) {
        if (item.contextOperationId) {
          const previous = items.find((entry) => entry.contextOperationId === item.contextOperationId);
          if (!newerContextItem(item, previous)) return;
          items = items.filter((entry) => entry.contextOperationId !== item.contextOperationId);
        }
        items = [...items.slice(-(MAX_LIVE_ACTIVITY_ITEMS - 1)), item];
      }
    }
    this.#liveActivityByTurn.set(activity.turnId, { outputText, items });
    this.scheduleActivityRender();
    if (
      isActiveSessionTurn(turn) &&
      selected.summary.activeTurnId === turn.turnId
    ) {
      if (newestOutputDelta !== undefined) {
        elements.outputAnnouncer.dataset.turnId = turn.turnId;
        elements.outputAnnouncer.textContent = newestOutputDelta;
      }
      const sessionStatus = this.options.hasPendingApproval()
        ? "Waiting for approval." : items.at(-1)?.text ?? "Working…";
      if (elements.sessionStatus.hidden && elements.sessionStatus.textContent !== sessionStatus) {
        elements.sessionStatus.textContent = sessionStatus;
      }
    }
  }

  renderSessionProjection(
    elements: WorkspaceElements,
    view: AgentSessionView,
  ): void {
    // Canonical snapshots and explicit view changes supersede any queued live
    // render; the delayed callback must never restore an older projection.
    this.#pendingActivityRender = undefined;
    elements.root.dataset.emptyConversation = String(view.turns.length === 0);
    this.options.functionToolRun?.reconcile(view);
    this.options.functionToolReceipts?.reconcile(view);
    this.syncActivityDisclosureState(view);
    renderAgentSession(
      elements,
      view,
      this.#liveActivityByTurn,
      this.options.artifacts.includedArtifactVersionIds(),
      this.options.artifacts.excludedVersionIds,
      this.options.artifacts.eligibleArtifactVersionIds(view),
      this.#activityDisclosureByTurn,
      (turnId, open) => this.rememberActivityDisclosure(turnId, open),
      (turn) => this.options.functionToolReceipts?.activityFor(turn),
      this.options.canEditFileInput(),
    );
    this.syncApprovalLabel();
    this.options.onThumbnailsChanged();
    this.scheduleConversationFollow(elements);
  }

  syncApprovalLabel(): void {
    const label = this.options.getElements()?.history.querySelector(".agentic-session-turn-state--running .agentic-session-turn-state__value");
    if (label) label.textContent = this.options.hasPendingApproval() ? "Waiting for approval" : "Working…";
  }

  private scheduleActivityRender(): void {
    if (this.#pendingActivityRender !== undefined || this.options.isDisposed()) return;
    const sequence = ++this.#activityRenderSequence;
    this.#pendingActivityRender = sequence;
    // A single decoded stream chunk can carry hundreds of activity items. Keep
    // every accepted item and cursor, but paint its final projection only once.
    queueMicrotask(() => {
      if (this.#pendingActivityRender !== sequence || this.options.isDisposed()) return;
      this.#pendingActivityRender = undefined;
      const elements = this.options.getElements();
      const selected = this.options.getSession();
      if (elements && selected) this.renderSessionProjection(elements, selected);
    });
  }

  private scheduleConversationFollow(elements: WorkspaceElements): void {
    if (!this.#active || !this.#autoFollowConversation || this.options.isDisposed()) return;
    this.cancelConversationFollow();
    this.#conversationFollowFrame = window.requestAnimationFrame(() => {
      this.#conversationFollowFrame = undefined;
      if (
        this.#active &&
        this.#autoFollowConversation &&
        !this.options.isDisposed() &&
        this.options.getElements() === elements
      ) {
        elements.reader.scrollTop = elements.reader.scrollHeight;
        this.#conversationFollowScrollTop = elements.reader.scrollTop;
      }
    });
  }

  private cancelConversationFollow(): void {
    if (this.#conversationFollowFrame === undefined) return;
    window.cancelAnimationFrame(this.#conversationFollowFrame);
    this.#conversationFollowFrame = undefined;
  }

  private syncActivityDisclosureState(view: AgentSessionView): void {
    const retainedTurnIds = new Set(view.turns.map((turn) => turn.turnId));
    for (const turnId of this.#activityDisclosureByTurn.keys()) {
      if (!retainedTurnIds.has(turnId)) {
        this.#activityDisclosureByTurn.delete(turnId);
      }
    }
    for (const turn of view.turns) {
      const active = isActiveSessionTurn(turn);
      const current = this.#activityDisclosureByTurn.get(turn.turnId);
      if (current === undefined) {
        this.#activityDisclosureByTurn.set(turn.turnId, { open: active, active });
      } else if (current.active && !active) {
        // Collapse exactly once as durable terminal truth replaces the active
        // projection. A later manual reopen remains stable across rerenders.
        this.#activityDisclosureByTurn.set(turn.turnId, {
          open: false,
          active,
        });
      } else if (current.active !== active) {
        this.#activityDisclosureByTurn.set(turn.turnId, {
          open: current.open,
          active,
        });
      }
    }
  }

  private rememberActivityDisclosure(turnId: string, open: boolean): void {
    const current = this.#activityDisclosureByTurn.get(turnId);
    if (current === undefined || current.open === open) return;
    this.#activityDisclosureByTurn.set(turnId, { ...current, open });
  }
}


export function readerIsNearBottom(reader: HTMLElement): boolean {
  return (
    reader.scrollHeight - reader.scrollTop - reader.clientHeight <=
    CONVERSATION_FOLLOW_THRESHOLD_PX
  );
}


export function liveActivityItem(
  activity: AgentSessionActivity,
): AgentSessionLiveActivityItem | undefined {
  if (activity.kind === "output_text_delta" || activity.kind === "output_text_snapshot") return undefined;
  const toolName = activity.kind.startsWith("tool_")
    ? normalizedActivityText(activity.payload.tool_name)
    : undefined;
  const candidate =
    (activity.kind === "context_compaction" ? compactionMessage(activity.payload) : undefined) ??
    activity.payload.message ??
    activity.payload.summary ??
    activity.payload.text;
  const normalized = normalizedActivityText(candidate);
  if (
    normalized === undefined ||
    (activity.kind.startsWith("tool_") && toolName === undefined)
  ) {
    return undefined;
  }
  return {
    kind: activity.kind,
    ...(activity.kind === "context_compaction" ? {
      contextOperationId: String(activity.payload.operation_id),
      contextRevision: Number(activity.payload.revision ?? (activity.payload.phase === "measuring" ? 1 : activity.payload.phase === "compacting" ? 2 : 3)),
      contextTerminal: !["measuring", "compacting", "selecting"].includes(String(activity.payload.phase)),
    } : {}),
    sourceClass: activity.sourceClass,
    text: truncateActivityMessage(normalized),
    toolName: toolName ?? null,
    timestamp: activity.timestamp,
  };
}

function compactionMessage(payload: Readonly<Record<string, unknown>>): string {
  switch (payload.phase) {
    case "measuring": return "Checking context size…";
    case "compacting": return "Context compaction…";
    case "selecting": return "Selecting recent context…";
    case "completed": {
      const before = payload.input_tokens, after = payload.prepared_tokens;
      if (typeof before === "number" && typeof after === "number") {
        if (before > after) {
          return `Context compacted: ${before.toLocaleString()} → ${after.toLocaleString()} ${payload.count_kind === "estimated" ? "estimated " : ""}tokens.`;
        }
        if (before === after) return "Context is ready (no compaction needed).";
      }
      return "Context is ready.";
    }
    case "cancelled": return "Context compaction cancelled.";
    case "interrupted": return "Context compaction was interrupted. Review the turn before continuing.";
    case "outcome_unknown": return "The compaction outcome could not be confirmed. It will not be repeated automatically.";
    case "failed": {
      if (payload.reason === "storage_busy") {
        return "Context preparation stopped while waiting for database access.";
      }
      if (payload.reason === "context_progress_unavailable") {
        return "Core couldn’t record progress while preparing this turn’s context.";
      }
      if (payload.reason === "context_budget_unavailable") {
        return "Core couldn’t verify that this request fits the selected model’s input limit.";
      }
      if (payload.reason === "protected_context_exceeds_budget") {
        return "The current request, instructions and response reserve exceed the model’s context budget. Choose a larger-context model or review the compaction settings.";
      }
      if (payload.reason === "summary_did_not_reduce_context") {
        return "The summary did not reduce the context enough. Review the compaction settings before continuing.";
      }
      return "Context compaction could not finish. Check the profile’s compaction settings and model access.";
    }
    default: return "Context compaction could not finish. Check the profile’s compaction settings and model access.";
  }
}


export function normalizedActivityText(value: unknown): string | undefined {
  if (typeof value !== "string") return undefined;
  const normalized = value.replace(/\s+/g, " ").trim();
  return normalized.length === 0 ? undefined : normalized;
}


export function truncateActivityMessage(value: string): string {
  return value.length <= 280 ? value : `${value.slice(0, 277)}…`;
}
