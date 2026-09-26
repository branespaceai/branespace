import type { AgenticViewOperations, AgentSessionComputerOperationApproval, AgentSessionView } from "../../../contracts/agents/agentic";
import type { BoundedRequest } from "../lifecycle/requests";
import type { WorkspaceElements } from "../workspace/view";
import { commandError, mutationOutcomeMayBeUnknown } from "../workspace/feedback";
import { sessionStatusText } from "./snapshot";
const QUERY_DEADLINE_MS = 8_000;
const SESSION_COMMAND_DEADLINE_MS = 15_000;
const COMPUTER_OPERATION_POLL_MS = 500;
const COMPUTER_OPERATION_APPROVAL_TITLE = "Allow this computer operation?";
const COMPUTER_OPERATION_APPROVAL_COPY =
  "The agent is paused. This command can change files, install software, use network devices, or cause a physical-world effect. Review it carefully; approval applies once to this operation only.";


type ComputerOperationApprovalIssue =
  | "unavailable"
  | "outcome_unknown"
  | "query_error";
interface ComputerApprovalOptions {
  readonly operations: Pick<AgenticViewOperations, "getAgentSessionComputerOperationApproval" | "decideAgentSessionComputerOperation"> | undefined;
  readonly sessionId: string;
  readonly getElements: () => WorkspaceElements | undefined;
  readonly getSession: () => AgentSessionView | undefined;
  readonly isDisposed: () => boolean;
  readonly isActive: () => boolean;
  readonly request: (deadlineMs: number) => BoundedRequest;
  readonly onAttentionChange: (pending: boolean) => void;
}
/** Read-only approval discovery plus the existing exact, once-only decision path. */
export class ComputerApprovalController {
  #computerOperationPollTimer: number | undefined;
  #computerOperationRequest: BoundedRequest | undefined;
  #pendingComputerOperation: AgentSessionComputerOperationApproval | undefined;
  #computerOperationApprovalIssue: ComputerOperationApprovalIssue | undefined;
  #computerOperationApprovalAttentionPending = false;
  #computerOperationDecisionInFlight = false;
  constructor(private readonly options: ComputerApprovalOptions) { }
  get pending(): boolean { return this.#pendingComputerOperation !== undefined; }
  dispose(): void {
    this.setComputerOperationApprovalAttention(false);
    this.clearComputerOperationPoll();
    this.#computerOperationRequest?.abort();
    this.#computerOperationRequest = undefined;
  }


  syncComputerOperationApproval(view: AgentSessionView): void {
    const activeTurnId = view.summary.activeTurnId;
    // Function-tool Runs retain independently approved native computer operations.
    if (activeTurnId === null) {
      this.clearComputerOperationApproval();
      return;
    }
    this.scheduleComputerOperationPoll(0);
  }

  private scheduleComputerOperationPoll(delayMs: number): void {
    this.clearComputerOperationPoll();
    if (this.options.isDisposed() || this.#computerOperationDecisionInFlight) {
      return;
    }
    this.#computerOperationPollTimer = window.setTimeout(() => {
      this.#computerOperationPollTimer = undefined;
      void this.refreshComputerOperationApproval();
    }, delayMs);
  }

  private clearComputerOperationPoll(): void {
    if (this.#computerOperationPollTimer !== undefined) {
      window.clearTimeout(this.#computerOperationPollTimer);
      this.#computerOperationPollTimer = undefined;
    }
  }

  private async refreshComputerOperationApproval(): Promise<void> {
    const elements = this.options.getElements();
    const query = this.options.operations?.getAgentSessionComputerOperationApproval;
    const turnId = this.options.getSession()?.summary.activeTurnId;
    if (
      elements === undefined ||
      typeof query !== "function" ||
      turnId === null ||
      turnId === undefined ||
      this.options.isDisposed() ||
      this.#computerOperationDecisionInFlight ||
      this.#computerOperationRequest !== undefined
    ) {
      return;
    }
    const request = this.options.request(QUERY_DEADLINE_MS);
    this.#computerOperationRequest = request;
    try {
      const result = await query({
        sessionId: this.options.sessionId,
        turnId,
        signal: request.signal,
      });
      if (
        this.options.isDisposed() ||
        this.#computerOperationRequest !== request ||
        this.#computerOperationDecisionInFlight ||
        request.signal.aborted ||
        this.options.getSession()?.summary.activeTurnId !== turnId
      ) {
        return;
      }
      if (result.state === "pending") {
        const presentationChanged =
          this.#computerOperationApprovalIssue !== undefined ||
          !sameComputerOperationApprovalPresentation(
            this.#pendingComputerOperation,
            result.operation,
          );
        this.#computerOperationApprovalIssue = undefined;
        this.#pendingComputerOperation = result.operation;
        this.setComputerOperationApprovalAttention(true);
        renderComputerOperationApproval(
          elements,
          result.operation,
          presentationChanged,
          presentationChanged && this.options.isActive(),
        );
      } else if (result.state === "none") {
        this.#computerOperationApprovalIssue = undefined;
        this.#pendingComputerOperation = undefined;
        this.setComputerOperationApprovalAttention(false);
        if (!elements.operationApproval.hidden) {
          hideComputerOperationApproval(elements);
        }
      } else {
        const presentationChanged =
          this.#computerOperationApprovalIssue !== result.state;
        this.#computerOperationApprovalIssue = result.state;
        this.#pendingComputerOperation = undefined;
        this.setComputerOperationApprovalAttention(true);
        renderComputerOperationApprovalIssue(
          elements,
          result.state,
          presentationChanged,
          false,
        );
      }
    } catch (error) {
      if (
        !this.options.isDisposed() &&
        this.#computerOperationRequest === request &&
        !this.#computerOperationDecisionInFlight &&
        this.options.getSession()?.summary.activeTurnId === turnId
      ) {
        const presentationChanged =
          this.#computerOperationApprovalIssue !== "query_error";
        this.#computerOperationApprovalIssue = "query_error";
        this.#pendingComputerOperation = undefined;
        this.setComputerOperationApprovalAttention(true);
        renderComputerOperationApprovalIssue(
          elements,
          "query_error",
          presentationChanged,
          false,
        );
      }
    } finally {
      request.finish();
      if (this.#computerOperationRequest === request) {
        this.#computerOperationRequest = undefined;
      }
      if (
        !this.options.isDisposed() &&
        this.options.getSession()?.summary.activeTurnId === turnId
      ) {
        this.scheduleComputerOperationPoll(COMPUTER_OPERATION_POLL_MS);
      }
    }
  }

  async decideComputerOperation(
    decision: "approve" | "deny",
  ): Promise<void> {
    const elements = this.options.getElements();
    const command = this.options.operations?.decideAgentSessionComputerOperation;
    const operation = this.#pendingComputerOperation;
    const turnId = this.options.getSession()?.summary.activeTurnId;
    if (
      elements === undefined ||
      typeof command !== "function" ||
      operation === undefined ||
      turnId === null ||
      turnId === undefined ||
      this.#computerOperationDecisionInFlight ||
      this.options.isDisposed()
    ) {
      return;
    }
    this.#computerOperationDecisionInFlight = true;
    this.clearComputerOperationPoll();
    this.#computerOperationRequest?.abort();
    this.#computerOperationRequest = undefined;
    elements.approveOperation.disabled = true;
    elements.denyOperation.disabled = true;
    setComputerOperationApprovalStatus(
      elements,
      decision === "approve"
        ? "Approving this operation once…"
        : "Denying this operation…",
    );
    const request = this.options.request(SESSION_COMMAND_DEADLINE_MS);
    try {
      const result = await command({
        sessionId: this.options.sessionId,
        turnId,
        approvalId: operation.approvalId,
        decision,
        signal: request.signal,
      });
      if (this.options.isDisposed()) return;
      if (result.state === "outcome_unknown") {
        setComputerOperationApprovalStatus(
          elements,
          "The decision outcome is unknown. Branespace will not submit it again automatically.",
        );
        return;
      }
      this.#pendingComputerOperation = undefined;
      this.setComputerOperationApprovalAttention(false);
      hideComputerOperationApproval(elements);
      if (elements.sessionStatus.hidden) elements.sessionStatus.textContent =
        result.state === "approved"
          ? "Approved once. The agent is continuing…"
          : result.state === "denied"
            ? "Operation denied."
            : "The operation approval was already settled.";
    } catch (error) {
      if (!this.options.isDisposed()) {
        setComputerOperationApprovalStatus(
          elements,
          mutationOutcomeMayBeUnknown(error)
            ? "The decision response is uncertain. Branespace will not submit it again automatically."
            : commandError(error),
        );
      }
    } finally {
      request.finish();
      this.#computerOperationDecisionInFlight = false;
      if (!this.options.isDisposed() && this.options.getSession()?.summary.activeTurnId === turnId) {
        this.scheduleComputerOperationPoll(COMPUTER_OPERATION_POLL_MS);
      }
    }
  }

  private clearComputerOperationApproval(): void {
    this.clearComputerOperationPoll();
    this.#computerOperationRequest?.abort();
    this.#computerOperationRequest = undefined;
    this.#pendingComputerOperation = undefined;
    this.#computerOperationApprovalIssue = undefined;
    this.setComputerOperationApprovalAttention(false);
    const elements = this.options.getElements();
    if (elements !== undefined) {
      hideComputerOperationApproval(elements);
      elements.approveOperation.disabled = false;
      elements.denyOperation.disabled = false;
    }
  }

  private setComputerOperationApprovalAttention(pending: boolean): void {
    const elements = this.options.getElements(), summary = this.options.getSession()?.summary;
    if (elements && summary) {
      if (elements.sessionStatus.hidden) elements.sessionStatus.textContent = this.#pendingComputerOperation
        ? "Waiting for approval." : sessionStatusText(summary);
      elements.status.textContent = this.#pendingComputerOperation
        ? "Waiting for approval" : summary.activeTurnState === null ? "Ready" : "Working";
    }
    if (this.#computerOperationApprovalAttentionPending === pending) return;
    this.#computerOperationApprovalAttentionPending = pending;
    this.options.onAttentionChange(this.#computerOperationApprovalAttentionPending);
  }
}


export function renderComputerOperationApproval(
  elements: WorkspaceElements,
  operation: AgentSessionComputerOperationApproval,
  presentationChanged: boolean,
  focus: boolean,
): void {
  if (presentationChanged) {
    elements.operationApprovalHeading.textContent =
      COMPUTER_OPERATION_APPROVAL_TITLE;
    elements.operationApprovalCopy.textContent =
      COMPUTER_OPERATION_APPROVAL_COPY;
    elements.operationApprovalFacts.hidden = false;
    elements.operationApprovalActions.hidden = false;
    elements.operationApprovalCommand.textContent = [
      operation.executable,
      ...operation.arguments,
    ]
      .map((value) => JSON.stringify(value))
      .join(" ");
    elements.operationApprovalCwd.textContent = operation.cwd;
    elements.operationApprovalResource.textContent = operation.resourceReference;
    elements.operationApprovalFingerprint.textContent = operation.fingerprint;
    const expiry = new Date(operation.expiresAt);
    elements.operationApprovalExpiry.textContent = Number.isNaN(expiry.getTime())
      ? operation.expiresAt
      : expiry.toLocaleString();
    elements.operationApproval.dataset.approvalId = operation.approvalId;
  }
  setComputerOperationApprovalStatus(elements, "Waiting for your decision.");
  if (elements.approveOperation.disabled) elements.approveOperation.disabled = false;
  if (elements.denyOperation.disabled) elements.denyOperation.disabled = false;
  if (elements.operationApproval.hidden) elements.operationApproval.hidden = false;
  if (focus) {
    elements.operationApproval.focus({ preventScroll: true });
  }
}


export function renderComputerOperationApprovalIssue(
  elements: WorkspaceElements,
  issue: ComputerOperationApprovalIssue,
  presentationChanged: boolean,
  focus: boolean,
): void {
  if (presentationChanged) {
    const outcomeUnknown = issue === "outcome_unknown";
    elements.operationApprovalHeading.textContent = outcomeUnknown
      ? "Computer-operation approval state unknown"
      : "Computer-operation approval unavailable";
    elements.operationApprovalCopy.textContent = outcomeUnknown
      ? "Core cannot currently prove the approval state. Branespace will not submit or repeat a decision automatically while it checks again."
      : "Approval status is temporarily unavailable. Branespace is checking again. No decision was submitted.";
    elements.operationApprovalFacts.hidden = true;
    elements.operationApprovalActions.hidden = true;
    elements.approveOperation.disabled = true;
    elements.denyOperation.disabled = true;
    delete elements.operationApproval.dataset.approvalId;
  }
  setComputerOperationApprovalStatus(
    elements,
    "Keep this view open. The approval controls will appear here if Core can safely recover them.",
  );
  if (elements.operationApproval.hidden) elements.operationApproval.hidden = false;
  if (focus) {
    elements.operationApproval.focus({ preventScroll: true });
  }
}


export function setComputerOperationApprovalStatus(
  elements: WorkspaceElements,
  status: string,
): void {
  if (elements.operationApprovalStatus.textContent !== status) {
    elements.operationApprovalStatus.textContent = status;
  }
}


export function sameComputerOperationApprovalPresentation(
  current: AgentSessionComputerOperationApproval | undefined,
  next: AgentSessionComputerOperationApproval,
): boolean {
  return (
    current !== undefined &&
    current.approvalId === next.approvalId &&
    current.executable === next.executable &&
    current.cwd === next.cwd &&
    current.resourceReference === next.resourceReference &&
    current.principalClass === next.principalClass &&
    current.fingerprint === next.fingerprint &&
    current.expiresAt === next.expiresAt &&
    current.arguments.length === next.arguments.length &&
    current.arguments.every((argument, index) => argument === next.arguments[index])
  );
}


export function hideComputerOperationApproval(elements: WorkspaceElements): void {
  const approvalOwnsFocus = elements.operationApproval.contains(
    document.activeElement,
  );
  elements.operationApproval.hidden = true;
  delete elements.operationApproval.dataset.approvalId;
  if (
    approvalOwnsFocus &&
    !elements.reader.hidden &&
    !elements.reader.inert &&
    elements.root.getAttribute("aria-hidden") !== "true"
  ) {
    elements.history.focus({ preventScroll: true });
  }
}
