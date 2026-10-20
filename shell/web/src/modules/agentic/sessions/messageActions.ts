import type { AgentSessionTurn, AgentSessionView } from "../../../contracts/agents/agentic";
import type { RunRequestControls } from "../../../contracts/agents/runRequestControls";
import type { OpenFunctionToolProfileDetails } from "../../../contracts/functionTools/profileNavigation";
import { setMessageActionState, writeClipboardText } from "../artifacts/content/browserActions";
interface MessageActionsOptions {
  readonly viewId: string;
  readonly sessionId: string;
  readonly getSession: () => AgentSessionView | undefined;
  readonly isDisposed: () => boolean;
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
    if (turn !== undefined && role === "assistant" && action === "review-profile") {
      await this.reviewFailedProfile(button, turn);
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

  private async reviewFailedProfile(button: HTMLButtonElement, turn: AgentSessionTurn): Promise<void> {
    const open = this.options.onOpenProfileDetails;
    const controls = this.options.getRunControls?.();
    if (turn.sessionId !== this.options.sessionId || turn.state !== "failed" ||
        (turn.reasonCode !== "function_tool_initial_unavailable" &&
          turn.reasonCode !== "function_tool_context_permission_required") || !open || !controls ||
        !Number.isSafeInteger(controls.computerAllowance) || controls.computerAllowance < 1 ||
        !Number.isSafeInteger(controls.delegationLifetimeSeconds) || controls.delegationLifetimeSeconds < 1) {
      setMessageActionState(button, "error");
      return;
    }
    button.disabled = true;
    button.dataset.state = "working";
    try {
      await open({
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
