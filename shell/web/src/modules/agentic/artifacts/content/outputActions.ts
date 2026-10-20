import type { AgenticViewOperations, AgentSessionView } from "../../../../contracts/agents/agentic";
import type { BoundedRequest } from "../../lifecycle/requests";
import type { WorkspaceElements } from "../../workspace/view";
import { commandError, renderNotice } from "../../workspace/feedback";
import { downloadArtifactContent, printArtifactContent, setMessageActionState } from "./browserActions";
const SESSION_COMMAND_DEADLINE_MS = 15_000;
interface OutputArtifactActionsOptions {
  readonly operations: Pick<AgenticViewOperations, "getAgentSessionArtifactContent"> | undefined;
  readonly sessionId: string;
  readonly getElements: () => WorkspaceElements | undefined;
  readonly getSession: () => AgentSessionView | undefined;
  readonly isDisposed: () => boolean;
  readonly request: (deadlineMs: number) => BoundedRequest;
  readonly openPreview: (button: HTMLButtonElement) => Promise<void> | undefined;
}
/** Browser export actions reread only the exact output artifact selected by the user. */
export class OutputArtifactActions {
  constructor(private readonly options: OutputArtifactActionsOptions) { }


  async handleOutputArtifactAction(
    button: HTMLButtonElement,
  ): Promise<void> {
    if (button.disabled || this.options.isDisposed()) return;
    const action = button.dataset.outputArtifactAction;
    const turnId = button.dataset.turnId;
    const versionId = button.dataset.artifactVersionId;
    const turn = this.options.getSession()?.turns.find((item) => item.turnId === turnId);
    const artifact = [...(turn?.outputArtifacts ?? []), ...(turn?.acquiredArtifacts ?? [])].find(
      (item) => item.versionId === versionId,
    );
    if (
      artifact === undefined ||
      (action !== "preview" &&
        action !== "download" &&
        action !== "print")
    ) {
      setMessageActionState(button, "error");
      return;
    }
    if (action === "preview") {
      await this.options.openPreview(button);
      return;
    }
    const readContent = this.options.operations?.getAgentSessionArtifactContent;
    if (typeof readContent !== "function") {
      setMessageActionState(button, "error");
      return;
    }

    let previewWindow: Window | null = null;
    if (action === "print") {
      previewWindow = window.open("", "_blank");
      if (previewWindow === null) {
        setMessageActionState(button, "error");
        if (this.options.getElements() !== undefined) {
          renderNotice(
            this.options.getElements()!.result,
            "The browser blocked the file preview window.",
            "error",
          );
        }
        return;
      }
      try {
        previewWindow.opener = null;
      } catch {
        previewWindow.close();
        setMessageActionState(button, "error");
        return;
      }
    }

    button.disabled = true;
    button.dataset.state = "working";
    const request = this.options.request(SESSION_COMMAND_DEADLINE_MS);
    try {
      const content = await readContent({
        sessionId: this.options.sessionId,
        turnId: artifact.turnId,
        artifact,
        signal: request.signal,
      });
      if (action === "print") {
        printArtifactContent(content, previewWindow!);
      } else {
        downloadArtifactContent(content, artifact.displayName);
      }
      setMessageActionState(button, "done");
    } catch (error) {
      previewWindow?.close();
      setMessageActionState(button, "error");
      if (this.options.getElements() !== undefined) {
        renderNotice(this.options.getElements()!.result, commandError(error), "error");
      }
    } finally {
      request.finish();
      button.disabled = false;
    }
  }
}
