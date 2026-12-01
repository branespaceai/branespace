import type { AgenticViewOperations, AgentSessionComputerOperationApproval, AgentSessionView } from "../../../contracts/agents/agentic";
import { ApiClientError } from "../../../bridge/transport/apiClient";
import type { BoundedRequest } from "../lifecycle/requests";
import type { WorkspaceElements } from "../workspace/view";
import { approvalDeadline, commandError, mutationOutcomeMayBeUnknown } from "../workspace/feedback";
import { setUiTooltip } from "../../../host/ui/tooltipOverlay";
import { sessionStatusText } from "./snapshot";
const QUERY_DEADLINE_MS = 8_000;
const SESSION_COMMAND_DEADLINE_MS = 15_000;
const COMPUTER_OPERATION_POLL_MS = 500;
const COMPUTER_OPERATION_FAILURE_POLL_MAX_MS = 5_000;
const COMPUTER_OPERATION_APPROVAL_TITLE = "Allow this computer operation?";
const COMPUTER_OPERATION_APPROVAL_COPY =
  "Can change files and access networks or devices; approval applies once to this exact command.";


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
  #computerOperationPollDelay = COMPUTER_OPERATION_POLL_MS;
  #checkApproval: HTMLButtonElement | undefined;
  #approvalTurnId: string | null = null;
  #discoveryStarted = false;
  #computerOperationRequest: BoundedRequest | undefined;
  #pendingComputerOperation: AgentSessionComputerOperationApproval | undefined;
  #computerOperationApprovalIssue: ComputerOperationApprovalIssue | undefined;
  #computerOperationApprovalAttentionPending = false;
  #computerOperationDecisionInFlight = false;
  constructor(private readonly options: ComputerApprovalOptions) { }
  get pending(): boolean { return this.#pendingComputerOperation !== undefined && !this.#computerOperationDecisionInFlight; }
  dispose(): void {
    this.setComputerOperationApprovalAttention(false);
    this.clearComputerOperationPoll();
    this.#checkApproval?.remove();
    this.#checkApproval = undefined;
    this.#computerOperationRequest?.abort();
    this.#computerOperationRequest = undefined;
  }


  syncComputerOperationApproval(view: AgentSessionView): void {
    const activeTurnId = view.summary.activeTurnId;
    if (activeTurnId !== this.#approvalTurnId) {
      this.clearComputerOperationApproval();
      this.#approvalTurnId = activeTurnId;
      this.#discoveryStarted = false;
    }
    // Function-tool Runs retain independently approved native computer operations.
    if (activeTurnId === null) {
      this.clearComputerOperationApproval();
      return;
    }
    const turn = view.turns.find(item => item.turnId === activeTurnId);
    // Standard sequential turns can reach an operation review before their
    // terminal publication links the Run. Core resolves that exact active turn.
    const standardTurnReview = turn?.state === "running" && (
      turn.executionProfile === "agent.run.sequential.conversation_tools_trusted_host.v4" ||
      turn.executionProfile === "agent.run.sequential.conversation_contextual_tools_trusted_host.v5"
    );
    if (!this.#discoveryStarted && turn?.runId === null && !standardTurnReview) return;
    this.#discoveryStarted = true;
    // A session snapshot is not proof that approval-read availability changed.
    // Keep the existing request or delay instead of amplifying stream updates.
    if (this.#computerOperationPollTimer === undefined && this.#computerOperationRequest === undefined) {
      this.scheduleComputerOperationPoll(0);
    }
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
      if (result.state === "pending" || result.state === "none") {
        this.#computerOperationPollDelay = COMPUTER_OPERATION_POLL_MS;
      }
      if (result.state === "pending") {
        this.hideApprovalRecovery();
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
        this.hideApprovalRecovery();
        this.#computerOperationApprovalIssue = undefined;
        this.#pendingComputerOperation = undefined;
        this.setComputerOperationApprovalAttention(false);
        if (!elements.operationApproval.hidden) {
          hideComputerOperationApproval(elements);
        }
      } else {
        this.reportApprovalReadIssue(elements, result.state, turnId);
      }
    } catch (error) {
      if (
        !this.options.isDisposed() &&
        this.#computerOperationRequest === request &&
        !this.#computerOperationDecisionInFlight &&
        this.options.getSession()?.summary.activeTurnId === turnId
      ) {
        this.reportApprovalReadIssue(elements, "query_error", turnId);
      }
    } finally {
      request.finish();
      if (this.#computerOperationRequest === request) {
        this.#computerOperationRequest = undefined;
        if (!this.options.isDisposed() && this.options.getSession()?.summary.activeTurnId === turnId) {
          this.scheduleComputerOperationPoll(this.#computerOperationPollDelay);
        }
      }
    }
  }

  private hideApprovalRecovery(): void {
    if (this.#checkApproval && !this.#checkApproval.hidden) this.#checkApproval.hidden = true;
  }

  private reportApprovalReadIssue(
    elements: WorkspaceElements,
    issue: ComputerOperationApprovalIssue,
    turnId: string,
  ): void {
    if (this.options.getSession()?.summary.activeTurnId !== turnId) return;
    this.#computerOperationPollDelay = Math.min(
      this.#computerOperationPollDelay * 2, COMPUTER_OPERATION_FAILURE_POLL_MAX_MS,
    );
    // A failed read cannot downgrade known uncertainty to "no decision".
    if (this.#computerOperationApprovalIssue === "outcome_unknown") issue = "outcome_unknown";
    const changed = this.#computerOperationApprovalIssue !== issue || Boolean(elements.operationApproval.hidden);
    this.#computerOperationApprovalIssue = issue;
    this.#pendingComputerOperation = undefined;
    if (issue === "outcome_unknown" || !elements.operationApproval.hidden) {
      // An existing approval must lose its actionable controls immediately.
      // Its recovery panel remains visible, but no current decision is offered.
      this.setComputerOperationApprovalAttention(false);
      renderComputerOperationApprovalIssue(elements, issue, changed, false);
      this.showApprovalRecovery(elements);
    }
    // Discovery runs during every active turn. An unavailable read, however
    // long it lasts, does not prove that a computer operation needs consent.
    // Keep checking without manufacturing approval attention or claiming none.
  }

  private showApprovalRecovery(elements: WorkspaceElements): void {
    if (!this.#checkApproval) {
      const check = document.createElement("button");
      check.type = "button";
      check.className = "br-button";
      check.dataset.variant = "secondary";
      check.textContent = "Check approval";
      check.addEventListener("click", () => {
        if (check.disabled || this.options.isDisposed() || this.#computerOperationDecisionInFlight) return;
        this.clearComputerOperationPoll();
        this.#computerOperationRequest?.abort();
        this.#computerOperationRequest = undefined;
        check.disabled = true;
        check.setAttribute("aria-busy", "true");
        void this.refreshComputerOperationApproval().finally(() => {
          check.disabled = false;
          check.removeAttribute("aria-busy");
        });
      });
      this.#checkApproval = check;
      elements.operationApprovalActions.append(check);
    }
    if (this.#checkApproval.hidden) this.#checkApproval.hidden = false;
    if (elements.operationApprovalActions.hidden) elements.operationApprovalActions.hidden = false;
    if (!elements.allowOperationForRequest.hidden) elements.allowOperationForRequest.hidden = true;
    if (!elements.approveOperation.hidden) elements.approveOperation.hidden = true;
    if (!elements.denyOperation.hidden) elements.denyOperation.hidden = true;
  }

  async decideComputerOperation(
    decision: "approve" | "deny",
    rememberForRequest = false,
  ): Promise<void> {
    const elements = this.options.getElements();
    const command = this.options.operations?.decideAgentSessionComputerOperation;
    const operation = this.#pendingComputerOperation;
    const turnId = this.options.getSession()?.summary.activeTurnId;
    if (
      elements === undefined ||
      typeof command !== "function" ||
      operation === undefined ||
      (rememberForRequest && (decision !== "approve" || !operation.canRememberForRequest)) ||
      turnId === null ||
      turnId === undefined ||
      this.#computerOperationDecisionInFlight ||
      this.options.isDisposed()
    ) {
      return;
    }
    this.#computerOperationDecisionInFlight = true;
    this.setComputerOperationApprovalAttention(false);
    this.clearComputerOperationPoll();
    this.#computerOperationRequest?.abort();
    this.#computerOperationRequest = undefined;
    elements.allowOperationForRequest.disabled = true;
    elements.approveOperation.disabled = true;
    elements.denyOperation.disabled = true;
    setComputerOperationApprovalStatus(
      elements,
      decision === "approve"
        ? (rememberForRequest ? "Allowing access for this request…" : "Approving this operation once…")
        : "Denying this operation…",
    );
    const request = this.options.request(SESSION_COMMAND_DEADLINE_MS);
    try {
      const result = await command({
        sessionId: this.options.sessionId,
        turnId,
        approvalId: operation.approvalId,
        decision,
        ...(rememberForRequest ? (operation.folderForRequest ? { allowFolderForRequest: true } : { rememberForRequest: true }) : {}),
        signal: request.signal,
      });
      if (this.options.isDisposed() || this.options.getSession()?.summary.activeTurnId !== turnId) return;
      if (result.state === "outcome_unknown") {
        this.reportApprovalReadIssue(elements, "outcome_unknown", turnId);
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
          ? (rememberForRequest ? "Access allowed for this request." : "Approved once. The agent is continuing…")
          : result.state === "denied"
            ? "Operation denied."
            : "The operation approval was already settled.";
    } catch (error) {
      if (!this.options.isDisposed() && this.options.getSession()?.summary.activeTurnId === turnId) {
        const uncertain = mutationOutcomeMayBeUnknown(error);
        if (uncertain) this.reportApprovalReadIssue(elements, "outcome_unknown", turnId);
        setComputerOperationApprovalStatus(
          elements,
          uncertain
            ? "The decision response is uncertain. Branespace will not submit it again automatically."
            : error instanceof ApiClientError && error.kind === "invalid_request"
            ? "Your decision could not be sent. Try again, or reopen the Shell from Core."
            : commandError(error),
        );
      }
    } finally {
      request.finish();
      this.#computerOperationDecisionInFlight = false;
      if (!this.options.isDisposed() && this.options.getSession()?.summary.activeTurnId != null) {
        this.scheduleComputerOperationPoll(COMPUTER_OPERATION_POLL_MS);
      }
    }
  }

  private clearComputerOperationApproval(): void {
    this.clearComputerOperationPoll();
    this.#computerOperationPollDelay = COMPUTER_OPERATION_POLL_MS;
    this.hideApprovalRecovery();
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
      if (elements.sessionStatus.hidden) elements.sessionStatus.textContent = this.pending
        ? "Waiting for approval." : sessionStatusText(summary);
      elements.status.textContent = this.pending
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
      operation.folderForRequest ? "Allow access to this folder?" : COMPUTER_OPERATION_APPROVAL_TITLE;
    elements.operationApprovalCopy.textContent = operation.folderForRequest
      ? "Allow once to list this folder, or allow listing and local file reads inside it until this prompt finishes. Edits and sending a file to the model each require separate approval."
      : operation.canRememberForRequest
      ? "This command can change files or access networks and devices. Allow it once, or allow repeats with the same arguments and working directory until this prompt finishes."
      : COMPUTER_OPERATION_APPROVAL_COPY;
    elements.operationApprovalCopy.append(approvalDeadline(operation.expiresAt));
    elements.operationApprovalFacts.hidden = false;
    elements.operationApprovalActions.hidden = false;
    elements.allowOperationForRequest.hidden = !operation.canRememberForRequest;
    elements.allowOperationForRequest.textContent = operation.folderForRequest ? "Allow all for this request" : "Allow for this request";
    setUiTooltip(elements.allowOperationForRequest, operation.folderForRequest
      ? "Allow listing and local reads inside this folder until this prompt finishes"
      : "Allow this exact command here until the prompt finishes");
    elements.approveOperation.hidden = false;
    elements.denyOperation.hidden = false;
    const command = [
      operation.executable,
      ...operation.arguments,
    ]
      .map((value) => JSON.stringify(value))
      .join(" ");
    elements.operationApprovalCommand.textContent = operation.folderForRequest || command;
    const detail = elements.operationApprovalCommandDetail;
    detail.textContent = operation.folderForRequest ? command : "";
    detail.closest<HTMLElement>(".agentic-operation-approval__fact")!.hidden = !operation.folderForRequest;
    const commandLabel = elements.operationApprovalCommand.closest("dd")?.previousElementSibling;
    if (commandLabel) commandLabel.textContent = operation.folderForRequest ? "Folder" : "Command";
    elements.operationApprovalCwd.textContent = operation.cwd;
    elements.operationApprovalResource.textContent = operation.resourceReference;
    elements.operationApprovalFingerprint.textContent = operation.fingerprint;
    const expiry = new Date(operation.expiresAt);
    elements.operationApprovalExpiry.textContent = Number.isNaN(expiry.getTime())
      ? operation.expiresAt
      : expiry.toLocaleString();
    elements.operationApproval.dataset.approvalId = operation.approvalId;
    setComputerOperationApprovalStatus(elements, "");
  }
  if (elements.allowOperationForRequest.disabled !== !operation.canRememberForRequest) {
    elements.allowOperationForRequest.disabled = !operation.canRememberForRequest;
  }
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
      : "The last computer-operation approval could not be refreshed. Approval and denial stay disabled until its current status is available.";
    elements.operationApprovalFacts.hidden = true;
    elements.operationApprovalActions.hidden = true;
    elements.allowOperationForRequest.disabled = true;
    elements.approveOperation.disabled = true;
    elements.denyOperation.disabled = true;
    delete elements.operationApproval.dataset.approvalId;
  }
  setComputerOperationApprovalStatus(
    elements,
    "Check approval refreshes its status without submitting a decision." +
      (!elements.cancelTurn.hidden && !elements.cancelTurn.disabled
        ? " If this remains unavailable, use Stop in the composer to request cancellation. Stopping does not undo effects that may already have occurred."
        : " Branespace continues checking in the background."),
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
    current.canRememberForRequest === next.canRememberForRequest &&
    current.folderForRequest === next.folderForRequest &&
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
