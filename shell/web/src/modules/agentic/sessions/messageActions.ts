import { TEXT_FUNCTION_TOOLS } from "../../../contracts/functionTools/functionTools";
import type { AgentSessionTurn, AgentSessionView } from "../../../contracts/agents/agentic";
import type { RunRequestControls } from "../../../contracts/agents/runRequestControls";
import type { OpenFunctionToolProfileDetails } from "../../../contracts/functionTools/profileNavigation";
import { setMessageActionState, writeClipboardText } from "../artifacts/content/browserActions";
import { canReuseStoppedPrompt } from "../workspace/feedback";
interface MessageActionsOptions {
  readonly viewId: string;
  readonly sessionId: string;
  readonly getSession: () => AgentSessionView | undefined;
  readonly isDisposed: () => boolean;
  readonly getComposer: () => HTMLTextAreaElement | undefined;
  readonly isQueuePaused: () => boolean;
  readonly getRunControls?: () => RunRequestControls | undefined;
  readonly onOpenProfileDetails?: OpenFunctionToolProfileDetails;
  readonly onForkResponse?: (request: { sourceViewId: string; sourceSessionId: string; sourceTurnId: string; responseText: string }) => Promise<void>;
}
export class MessageActions {
  constructor(private readonly options: MessageActionsOptions) { }


  async handleMessageAction(button: HTMLButtonElement): Promise<void> {
    if (button.disabled || this.options.isDisposed()) return;
    const action = button.dataset.messageAction;
    const turnId = button.dataset.turnId;
    const role = button.dataset.messageRole;
    const turn = this.options.getSession()?.turns.find((item) => item.turnId === turnId);
    if (action === "reuse-prompt" && role === "assistant" && turn?.sessionId === this.options.sessionId &&
        canReuseStoppedPrompt(turn)) {
      const goal = this.options.getComposer();
      const status = button.parentElement?.querySelector('[role="status"]');
      const text = turn.submittedTextBlocks.join("\n\n");
      if (!goal || !status) return;
      if (goal.disabled || goal.readOnly || this.options.getSession()?.summary.archived) {
        status.textContent = "The composer is unavailable in this conversation.";
      } else if (goal.value && goal.value !== text) {
        status.textContent = "Finish or clear your current draft first.";
        goal.focus();
      } else {
        goal.value = text;
        goal.dispatchEvent(new Event("input", { bubbles: true }));
        goal.focus();
        status.textContent = "Prompt copied." + (turn.attachments.length ? " Select any files you want to include." : "") +
          (this.options.isQueuePaused() ? " Resume the queue when you’re ready to send." : " Review it and send when ready.");
      }
      return;
    }
    if (turn !== undefined && role === "assistant" && (action === "review-profile" || action === "setup-file-input")) {
      await this.openTurnProfile(button, turn, action);
      return;
    }
    if (
      turn === undefined ||
      (role !== "user" && role !== "assistant") ||
      (action !== "copy" && action !== "fork")
    ) {
      setMessageActionState(button, "error");
      return;
    }
    const blocks = role === "user" ? turn.submittedTextBlocks : turn.outputTextBlocks;
    const text = blocks.join("\n\n");
    if (text.length === 0) {
      setMessageActionState(button, "error");
      return;
    }

    button.disabled = true;
    button.dataset.state = "working";
    try {
      if (action === "copy") {
        await writeClipboardText(text);
      } else {
        if (role !== "assistant" || this.options.onForkResponse === undefined) {
          throw new TypeError("Starting a new conversation is unavailable.");
        }
        await this.options.onForkResponse({
          sourceViewId: this.options.viewId,
          sourceSessionId: this.options.sessionId,
          sourceTurnId: turn.turnId,
          responseText: text,
        });
      }
      setMessageActionState(button, "done");
    } catch {
      setMessageActionState(button, "error");
    } finally {
      button.disabled = false;
    }
  }

  private async openTurnProfile(button: HTMLButtonElement, turn: AgentSessionTurn, action: "review-profile" | "setup-file-input"): Promise<void> {
    const open = this.options.onOpenProfileDetails;
    const controls = this.options.getRunControls?.();
    const eligible = action === "setup-file-input"
      ? turn.state === "completed" && turn.executionProfile === TEXT_FUNCTION_TOOLS
      : turn.state === "failed" && (turn.reasonCode === "function_tool_initial_unavailable" ||
        turn.reasonCode === "function_tool_context_permission_required");
    if (turn.sessionId !== this.options.sessionId || !eligible || !open || !controls ||
        !Number.isSafeInteger(controls.computerAllowance) || controls.computerAllowance < 1 ||
        !Number.isSafeInteger(controls.delegationLifetimeSeconds) || controls.delegationLifetimeSeconds < 1) {
      setMessageActionState(button, "error");
      return;
    }
    button.disabled = true;
    button.dataset.state = "working";
    try {
      await open({
        ...(action === "setup-file-input" ? { mode: "file-input" as const } : {}),
        presetId: turn.selection.presetId,
        expectedRevision: turn.selection.presetRevision,
        computerAllowance: controls.computerAllowance,
        delegationLifetimeSeconds: controls.delegationLifetimeSeconds,
      });
      delete button.dataset.state;
    } catch {
      setMessageActionState(button, "error");
    } finally {
      button.disabled = false;
    }
  }
}
