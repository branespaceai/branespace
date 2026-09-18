import type { AgentSessionView } from "../../../contracts/agents/agentic";
import { setMessageActionState, writeClipboardText } from "../artifacts/browserActions";
interface MessageActionsOptions {
  readonly viewId: string;
  readonly sessionId: string;
  readonly getSession: () => AgentSessionView | undefined;
  readonly isDisposed: () => boolean;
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
}
