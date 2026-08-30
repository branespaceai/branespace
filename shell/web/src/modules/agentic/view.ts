import { setUiTooltip } from "../../host/tooltipOverlay";

export interface WorkspaceElements {
  readonly root: HTMLElement;
  readonly reader: HTMLElement;
  readonly composer: HTMLElement;
  readonly spatialOutlet: HTMLElement;
  readonly status: HTMLElement;
  readonly sessionLoading: HTMLElement;
  readonly sessionStatus: HTMLElement;
  readonly profileLoading: HTMLElement;
  readonly profileMessage: HTMLElement;
  readonly profile: HTMLSelectElement;
  readonly modelMessage: HTMLElement;
  readonly model: HTMLSelectElement;
  readonly profileName: HTMLElement;
  readonly modelSummary: HTMLElement;
  readonly egress: HTMLElement;
  readonly technicalDetails: HTMLDetailsElement;
  readonly technicalFacts: HTMLElement;
  readonly runDetails: HTMLDetailsElement;
  readonly runDetailsSummary: HTMLElement;
  readonly runDetailsBody: HTMLElement;
  readonly manageAuthority: HTMLButtonElement;
  readonly authorityDialog: HTMLDialogElement;
  readonly authorityDialogContent: HTMLElement;
  readonly authorityGrantManagement: HTMLElement;
  readonly authorityGrantList: HTMLElement;
  readonly closeAuthorityDialog: HTMLButtonElement;
  readonly artifactDialog: HTMLDialogElement;
  readonly artifactDialogTitle: HTMLElement;
  readonly artifactDialogMeta: HTMLElement;
  readonly artifactDialogStatus: HTMLElement;
  readonly artifactDialogBody: HTMLElement;
  readonly artifactDialogImage: HTMLImageElement;
  readonly artifactDialogPdf: HTMLElement;
  readonly artifactDialogPdfViewport: HTMLElement;
  readonly artifactDialogPdfCanvas: HTMLCanvasElement;
  readonly artifactDialogPdfPrevious: HTMLButtonElement;
  readonly artifactDialogPdfPage: HTMLElement;
  readonly artifactDialogPdfNext: HTMLButtonElement;
  readonly artifactDialogTextFrame: HTMLElement;
  readonly artifactDialogText: HTMLElement;
  readonly artifactDialogFallback: HTMLElement;
  readonly artifactDialogFallbackType: HTMLElement;
  readonly artifactDialogFileNavigation: HTMLElement;
  readonly artifactDialogFilePrevious: HTMLButtonElement;
  readonly artifactDialogFilePosition: HTMLElement;
  readonly artifactDialogFileNext: HTMLButtonElement;
  readonly artifactDialogCopy: HTMLButtonElement;
  readonly artifactDialogCopyStatus: HTMLElement;
  readonly artifactDialogDownload: HTMLButtonElement;
  readonly closeArtifactDialog: HTMLButtonElement;
  readonly authorityHeading: HTMLElement;
  readonly authorityStatus: HTMLElement;
  readonly authorityGuidance: HTMLElement;
  readonly authorize: HTMLButtonElement;
  readonly revoke: HTMLButtonElement;
  readonly attachments: HTMLInputElement;
  readonly attachmentLoading: HTMLElement;
  readonly attachmentStatus: HTMLElement;
  readonly attachmentList: HTMLElement;
  readonly goal: HTMLTextAreaElement;
  readonly run: HTMLButtonElement;
  readonly result: HTMLElement;
  readonly resultSection: HTMLElement;
  readonly resultFacts: HTMLElement;
  readonly cancelTurn: HTMLButtonElement;
  readonly operationApprovalDock: HTMLElement;
  readonly operationApproval: HTMLElement;
  readonly operationApprovalHeading: HTMLElement;
  readonly operationApprovalCopy: HTMLElement;
  readonly operationApprovalFacts: HTMLElement;
  readonly operationApprovalCommand: HTMLElement;
  readonly operationApprovalCwd: HTMLElement;
  readonly operationApprovalResource: HTMLElement;
  readonly operationApprovalFingerprint: HTMLElement;
  readonly operationApprovalExpiry: HTMLElement;
  readonly operationApprovalStatus: HTMLElement;
  readonly operationApprovalActions: HTMLElement;
  readonly approveOperation: HTMLButtonElement;
  readonly denyOperation: HTMLButtonElement;
  readonly history: HTMLElement;
  readonly historyStatus: HTMLElement;
  readonly outputAnnouncer: HTMLElement;
  readonly refreshHistory: HTMLButtonElement;
  readonly form: HTMLFormElement;
}

export function buildWorkspace(viewId: string): WorkspaceElements {
  const suffix = viewId.replace(/[^a-zA-Z0-9_-]/g, "-");
  const root = element("section", "agentic-workspace");
  root.setAttribute("aria-labelledby", `agentic-title-${suffix}`);
  const skip = element("a", "agentic-skip", "Skip to conversation");
  skip.setAttribute("href", `#agentic-conversation-${suffix}`);
  root.append(skip);

  const header = element("header", "agentic-header");
  const heading = element("div", "agentic-header__copy");
  const title = element("h2", "agentic-title", "Agentic Workspace");
  title.id = `agentic-title-${suffix}`;
  heading.append(title);
  const status = element("span", "agentic-status", "Starting");
  status.setAttribute("role", "status");
  header.append(heading, status);

  const layout = element("div", "agentic-layout");
  const reader = element("main", "agentic-reader");
  reader.setAttribute("aria-label", "Agentic conversation");
  const sessionBar = element("section", "agentic-session-bar");
  const sessionBarCopy = element("div", "agentic-session-bar__copy");
  const sessionLoading = loadingIndicator(
    "Loading conversation…",
    "agentic-session-loading",
  );
  const sessionStatus = element(
    "p",
    "agentic-session-status",
    "",
  );
  sessionStatus.setAttribute("role", "status");
  sessionStatus.hidden = true;
  const cancelTurn = button("Stop", "agentic-secondary-action");
  setUiTooltip(cancelTurn, "Stop the running turn");
  cancelTurn.hidden = true;
  sessionBarCopy.append(sessionLoading, sessionStatus);
  sessionBar.append(sessionBarCopy, cancelTurn);
  const operationApproval = element(
    "section",
    "agentic-card agentic-operation-approval",
  );
  operationApproval.hidden = true;
  operationApproval.tabIndex = -1;
  operationApproval.setAttribute("role", "alertdialog");
  operationApproval.setAttribute("aria-live", "assertive");
  operationApproval.setAttribute("aria-atomic", "true");
  const operationApprovalHeading = element(
    "h3",
    "",
    "Allow this computer operation?",
  );
  operationApprovalHeading.id = `agentic-operation-approval-title-${suffix}`;
  const operationApprovalCopy = element(
    "p",
    "agentic-operation-approval__copy",
    "The agent is paused. This command can change files, install software, use network devices, or cause a physical-world effect. Review it carefully; approval applies once to this operation only.",
  );
  operationApprovalCopy.id = `agentic-operation-approval-copy-${suffix}`;
  operationApproval.setAttribute("aria-labelledby", operationApprovalHeading.id);
  operationApproval.setAttribute("aria-describedby", operationApprovalCopy.id);
  operationApproval.append(
    element("p", "agentic-operation-approval__eyebrow", "Approval needed"),
    operationApprovalHeading,
    operationApprovalCopy,
  );
  const operationApprovalFacts = element(
    "dl",
    "agentic-operation-approval__facts",
  );
  operationApprovalFacts.tabIndex = 0;
  operationApprovalFacts.setAttribute(
    "aria-label",
    "Exact computer operation details",
  );
  const operationApprovalCommand = operationFact(
    operationApprovalFacts,
    "Command",
    true,
  );
  const operationApprovalCwd = operationFact(
    operationApprovalFacts,
    "Working directory",
  );
  const operationApprovalResource = operationFact(
    operationApprovalFacts,
    "Computer resource",
  );
  const operationApprovalFingerprint = operationFact(
    operationApprovalFacts,
    "Approval fingerprint",
  );
  const operationApprovalExpiry = operationFact(
    operationApprovalFacts,
    "Expires",
  );
  const operationApprovalStatus = element(
    "p",
    "agentic-operation-approval__status",
    "Waiting for your decision.",
  );
  operationApprovalStatus.setAttribute("role", "status");
  const operationApprovalActions = element(
    "div",
    "agentic-operation-approval__actions",
  );
  const approveOperation = button(
    "Approve once",
    "ui-action ui-action--primary agentic-operation-approval__approve",
  );
  const denyOperation = button(
    "Deny",
    "ui-action agentic-operation-approval__deny",
  );
  setUiTooltip(approveOperation, "Approve this exact computer operation once");
  setUiTooltip(denyOperation, "Deny this computer operation");
  operationApprovalActions.append(approveOperation, denyOperation);
  operationApproval.append(
    operationApprovalFacts,
    operationApprovalStatus,
    operationApprovalActions,
  );
  const operationApprovalDock = element(
    "div",
    "agentic-operation-approval-dock",
  );
  operationApprovalDock.append(operationApproval);
  const resultSection = element("section", "agentic-card agentic-result-card");
  resultSection.hidden = true;
  const result = element(
    "div",
    "agentic-result",
    "",
  );
  result.id = `agentic-result-${suffix}`;
  result.tabIndex = -1;
  result.setAttribute("aria-live", "polite");
  const resultFacts = element("dl", "agentic-facts");
  resultSection.append(result, resultFacts);

  const historySection = element("section", "agentic-card agentic-history-card");
  const historyHeading = element("div", "agentic-section-heading");
  const historyCopy = element("div");
  historyCopy.append(element("h3", "", "Conversation"));
  const refreshHistory = button("Refresh", "agentic-secondary-action");
  setUiTooltip(refreshHistory, "Refresh this conversation from Core");
  historyHeading.append(historyCopy, refreshHistory);
  const historyStatus = element(
    "p",
    "agentic-history-status",
    "Loading…",
  );
  historyStatus.setAttribute("role", "status");
  const outputAnnouncer = element(
    "p",
    "agentic-visually-hidden agentic-live-output-announcer",
  );
  outputAnnouncer.setAttribute("role", "status");
  outputAnnouncer.setAttribute("aria-live", "polite");
  outputAnnouncer.setAttribute("aria-atomic", "true");
  const history = element("div", "agentic-history");
  history.id = `agentic-conversation-${suffix}`;
  history.tabIndex = -1;
  historySection.append(
    historyHeading,
    historyStatus,
    outputAnnouncer,
    history,
  );
  reader.append(sessionBar, historySection, resultSection);

  const composer = element("aside", "agentic-composer");
  composer.setAttribute("aria-label", "Compose a message");
  const form = document.createElement("form");
  form.className = "agentic-form";
  form.append(
    element("p", "agentic-form__eyebrow", "Composition"),
    element("h3", "agentic-form__title", "Send a message"),
  );
  const profileMessage = element(
    "p",
    "agentic-provider-message",
    "",
  );
  profileMessage.setAttribute("role", "status");
  profileMessage.hidden = true;
  const profileLoading = loadingIndicator(
    "Loading profiles…",
    "agentic-profile-loading",
  );
  const profile = document.createElement("select");
  const profileField = labeledControl(
    `run-profile-${suffix}`,
    "Active profile",
    profile,
    "agentic-field--profile",
  );

  const modelMessage = element(
    "p",
    "agentic-model-message",
    "Choose a run profile to load its model choices.",
  );
  modelMessage.setAttribute("role", "status");
  modelMessage.hidden = true;
  const model = document.createElement("select");
  const modelField = labeledControl(
    `run-model-${suffix}`,
    "Model",
    model,
    "agentic-field--model",
  );
  form.append(profileLoading, profileMessage, modelMessage);

  const profileSummary = element(
    "section",
    "agentic-profile-summary agentic-profile-metadata",
  );
  profileSummary.hidden = true;
  const profileName = element(
    "strong",
    "agentic-profile-name",
    "No run profile selected",
  );
  const modelSummary = element(
    "p",
    "agentic-model-summary",
    "Model will come from the saved profile.",
  );
  const egress = element("p", "agentic-egress", "Data use: unavailable");
  const technicalDetails = document.createElement("details");
  technicalDetails.className = "agentic-technical-details";
  technicalDetails.append(element("summary", "", "Technical details"));
  const technicalFacts = element("dl", "agentic-technical-facts");
  technicalDetails.append(technicalFacts);
  profileSummary.append(profileName, modelSummary, egress, technicalDetails);

  const authorityCard = element("section", "agentic-authority-card");
  const authorityHeading = element("h4", "", "Model authorization");
  authorityCard.append(authorityHeading);
  const authorityStatus = element(
    "p",
    "agentic-authority-status",
    "Select an available run profile to review authorization.",
  );
  authorityStatus.setAttribute("role", "status");
  const authorityActions = element("div", "agentic-authority-actions");
  const authorize = button("Authorize this profile", "agentic-secondary-action");
  const revoke = button(
    "Revoke conversation-context access",
    "agentic-secondary-action agentic-history-authority-revoke",
  );
  setUiTooltip(authorize, "Authorize this exact model profile");
  setUiTooltip(revoke, "Revoke conversation-context access for this profile");
  authorize.hidden = true;
  revoke.hidden = true;
  authorityActions.append(authorize, revoke);
  authorityCard.append(authorityStatus, authorityActions);
  const runDetails = document.createElement("details");
  runDetails.className = "agentic-run-details";
  runDetails.hidden = true;
  const runDetailsSummary = element(
    "summary",
    "agentic-run-details__summary",
    "Authorization required",
  );
  runDetails.append(runDetailsSummary);
  const runDetailsBody = element("div", "agentic-run-details__body");
  const authorityGuidance = element(
    "p",
    "agentic-guidance",
    "Core requires an explicit decision for this exact profile before the run can start.",
  );
  runDetailsBody.append(authorityCard, authorityGuidance);
  runDetails.append(runDetailsBody);
  form.append(profileSummary, runDetails);

  const authorityDialog = document.createElement("dialog");
  authorityDialog.className = "agentic-authority-dialog";
  authorityDialog.id = `agentic-authority-dialog-${suffix}`;
  const authorityDialogTitle = element(
    "h3",
    "agentic-authority-dialog__title",
    "Model data access",
  );
  authorityDialogTitle.id = `agentic-authority-dialog-title-${suffix}`;
  authorityDialog.setAttribute("aria-labelledby", authorityDialogTitle.id);
  const closeAuthorityDialog = button(
    "Close model data access",
    "agentic-authority-dialog__close",
  );
  closeAuthorityDialog.setAttribute("aria-label", "Close model data access");
  setUiTooltip(closeAuthorityDialog, "Close model data access");
  const authorityDialogHeader = element(
    "header",
    "agentic-authority-dialog__header",
  );
  authorityDialogHeader.append(authorityDialogTitle, closeAuthorityDialog);
  const authorityDialogContent = element(
    "div",
    "agentic-authority-dialog__content",
  );
  const authorityGrantManagement = element(
    "section",
    "agentic-authority-grant-management",
  );
  authorityGrantManagement.hidden = true;
  authorityGrantManagement.append(
    element("h4", "", "Exact profile grants"),
    element(
      "p",
      "agentic-authority-grant-management__copy",
      "Each grant is independent. Revoking one leaves the other grants active.",
    ),
  );
  const authorityGrantList = element(
    "div",
    "agentic-authority-grant-list",
  );
  authorityGrantList.setAttribute("role", "list");
  authorityGrantManagement.append(authorityGrantList);
  authorityDialogContent.append(authorityGrantManagement);
  authorityDialog.append(authorityDialogHeader, authorityDialogContent);

  const manageAuthority = button(
    "Manage model data access",
    "agentic-authority-management-action",
  );
  manageAuthority.hidden = true;
  setUiTooltip(manageAuthority, "Manage model data access");
  manageAuthority.setAttribute("aria-haspopup", "dialog");
  manageAuthority.setAttribute("aria-controls", authorityDialog.id);
  manageAuthority.replaceChildren(
    authorityShieldIcon(),
    element("span", "agentic-visually-hidden", "Manage model data access"),
  );

  const artifactDialog = document.createElement("dialog");
  artifactDialog.className = "agentic-artifact-dialog";
  artifactDialog.id = `agentic-artifact-dialog-${suffix}`;
  const artifactDialogTitle = element(
    "h3",
    "agentic-artifact-dialog__title",
    "File preview",
  );
  artifactDialogTitle.id = `agentic-artifact-dialog-title-${suffix}`;
  const artifactDialogMeta = element(
    "p",
    "agentic-artifact-dialog__meta",
    "",
  );
  artifactDialogMeta.id = `agentic-artifact-dialog-meta-${suffix}`;
  artifactDialog.setAttribute("aria-labelledby", artifactDialogTitle.id);
  artifactDialog.setAttribute("aria-describedby", artifactDialogMeta.id);
  const closeArtifactDialog = button(
    "Close",
    "agentic-artifact-dialog__close",
  );
  closeArtifactDialog.setAttribute("aria-label", "Close file preview");
  setUiTooltip(closeArtifactDialog, "Close file preview");
  const artifactDialogHeader = element(
    "header",
    "agentic-artifact-dialog__header",
  );
  artifactDialogHeader.append(artifactDialogTitle, closeArtifactDialog);
  const artifactDialogStatus = element(
    "p",
    "agentic-artifact-dialog__status",
    "Loading file preview…",
  );
  artifactDialogStatus.setAttribute("role", "status");
  artifactDialogStatus.setAttribute("aria-live", "polite");
  const artifactDialogImage = document.createElement("img");
  artifactDialogImage.className = "agentic-artifact-dialog__image";
  artifactDialogImage.hidden = true;
  const artifactDialogPdf = element("section", "agentic-artifact-dialog__pdf");
  artifactDialogPdf.className = "agentic-artifact-dialog__pdf";
  artifactDialogPdf.hidden = true;
  artifactDialogPdf.setAttribute("aria-label", "PDF preview");
  const artifactDialogPdfViewport = element(
    "div",
    "agentic-artifact-dialog__pdf-viewport",
  );
  artifactDialogPdfViewport.tabIndex = 0;
  artifactDialogPdfViewport.setAttribute(
    "aria-label",
    "PDF page preview. Scroll to inspect the rendered page.",
  );
  const artifactDialogPdfCanvas = document.createElement("canvas");
  artifactDialogPdfCanvas.className = "agentic-artifact-dialog__pdf-canvas";
  artifactDialogPdfCanvas.setAttribute("role", "img");
  artifactDialogPdfCanvas.setAttribute("aria-label", "Rendered PDF page");
  artifactDialogPdfViewport.append(artifactDialogPdfCanvas);
  const artifactDialogPdfPrevious = button(
    "Previous",
    "ui-action agentic-artifact-dialog__pdf-navigation",
  );
  const artifactDialogPdfNext = button(
    "Next",
    "ui-action agentic-artifact-dialog__pdf-navigation",
  );
  const artifactDialogPdfPage = element(
    "output",
    "agentic-artifact-dialog__pdf-page",
    "Page 1 / 1",
  );
  artifactDialogPdfPage.setAttribute("aria-live", "polite");
  setUiTooltip(artifactDialogPdfPrevious, "Show the previous PDF page");
  setUiTooltip(artifactDialogPdfNext, "Show the next PDF page");
  const artifactDialogPdfControls = element(
    "nav",
    "agentic-artifact-dialog__pdf-controls",
  );
  artifactDialogPdfControls.setAttribute("aria-label", "PDF page navigation");
  artifactDialogPdfControls.append(
    artifactDialogPdfPrevious,
    artifactDialogPdfPage,
    artifactDialogPdfNext,
  );
  artifactDialogPdf.append(
    artifactDialogPdfViewport,
    artifactDialogPdfControls,
  );
  const artifactDialogTextFrame = element(
    "div",
    "agentic-artifact-dialog__text-frame",
  );
  artifactDialogTextFrame.hidden = true;
  const artifactDialogTextViewport = element(
    "pre",
    "agentic-artifact-dialog__text-viewport",
  );
  artifactDialogTextViewport.tabIndex = 0;
  artifactDialogTextViewport.setAttribute(
    "aria-label",
    "File contents. Scroll to inspect the text preview.",
  );
  const artifactDialogText = document.createElement("code");
  artifactDialogText.className = "agentic-artifact-dialog__text";
  const artifactDialogCopy = button(
    "",
    "ui-action agentic-artifact-dialog__copy",
  );
  artifactDialogCopy.hidden = true;
  artifactDialogCopy.setAttribute("aria-label", "Copy preview text");
  setUiTooltip(artifactDialogCopy, "Copy preview text");
  artifactDialogCopy.append(
    copyIcon(),
    element("span", "agentic-visually-hidden", "Copy preview text"),
  );
  artifactDialogTextViewport.append(artifactDialogText);
  artifactDialogTextFrame.append(
    artifactDialogTextViewport,
    artifactDialogCopy,
  );
  const artifactDialogFallback = element(
    "div",
    "agentic-artifact-dialog__fallback",
  );
  artifactDialogFallback.hidden = true;
  const artifactDialogFallbackType = element(
    "span",
    "agentic-artifact-dialog__fallback-type",
    "FILE",
  );
  artifactDialogFallbackType.setAttribute("aria-hidden", "true");
  artifactDialogFallback.append(artifactDialogFallbackType);
  const artifactDialogBody = element("div", "agentic-artifact-dialog__body");
  artifactDialogBody.append(
    artifactDialogStatus,
    artifactDialogImage,
    artifactDialogPdf,
    artifactDialogTextFrame,
    artifactDialogFallback,
    artifactDialogMeta,
  );
  const artifactDialogDownload = button(
    "Download",
    "ui-action ui-action--primary agentic-artifact-dialog__download",
  );
  artifactDialogDownload.disabled = true;
  setUiTooltip(artifactDialogDownload, "Download this exact file");
  const artifactDialogFilePrevious = button(
    "Previous",
    "ui-action agentic-artifact-dialog__file-navigation-action",
  );
  artifactDialogFilePrevious.setAttribute("aria-label", "Previous file");
  setUiTooltip(
    artifactDialogFilePrevious,
    "Show the previous file in this conversation",
  );
  const artifactDialogFileNext = button(
    "Next",
    "ui-action agentic-artifact-dialog__file-navigation-action",
  );
  artifactDialogFileNext.setAttribute("aria-label", "Next file");
  setUiTooltip(
    artifactDialogFileNext,
    "Show the next file in this conversation",
  );
  const artifactDialogFilePosition = element(
    "output",
    "agentic-artifact-dialog__file-position",
    "File 1 / 1",
  );
  artifactDialogFilePosition.setAttribute("aria-live", "polite");
  const artifactDialogFileNavigation = element(
    "nav",
    "agentic-artifact-dialog__file-navigation",
  );
  artifactDialogFileNavigation.hidden = true;
  artifactDialogFileNavigation.setAttribute(
    "aria-label",
    "Conversation file navigation",
  );
  artifactDialogFileNavigation.append(
    artifactDialogFilePrevious,
    artifactDialogFilePosition,
    artifactDialogFileNext,
  );
  const artifactDialogCopyStatus = element(
    "span",
    "agentic-visually-hidden agentic-artifact-dialog__copy-status",
  );
  artifactDialogCopyStatus.setAttribute("role", "status");
  artifactDialogCopyStatus.setAttribute("aria-live", "polite");
  artifactDialogCopyStatus.setAttribute("aria-atomic", "true");
  const artifactDialogPrimaryActions = element(
    "div",
    "agentic-artifact-dialog__primary-actions",
  );
  artifactDialogPrimaryActions.append(
    artifactDialogDownload,
    artifactDialogCopyStatus,
  );
  const artifactDialogActions = element(
    "footer",
    "agentic-artifact-dialog__actions",
  );
  artifactDialogActions.append(
    artifactDialogFileNavigation,
    artifactDialogPrimaryActions,
  );
  const artifactDialogFrame = element("div", "agentic-artifact-dialog__frame");
  artifactDialogFrame.append(
    artifactDialogHeader,
    artifactDialogBody,
    artifactDialogActions,
  );
  artifactDialog.append(artifactDialogFrame);

  const goal = document.createElement("textarea");
  goal.rows = 2;
  goal.maxLength = 16_384;
  goal.placeholder = "Ask the agent, attach context, or enter a command…";
  form.append(
    labeledControl(
      `goal-${suffix}`,
      "Goal",
      goal,
      "agentic-field--goal",
    ),
  );

  const attachments = document.createElement("input");
  attachments.type = "file";
  attachments.multiple = true;
  attachments.id = `attachments-${suffix}`;
  attachments.className = "agentic-attachment-input";
  const attachmentField = document.createElement("label");
  attachmentField.className = "agentic-attachment-action";
  attachmentField.htmlFor = attachments.id;
  setUiTooltip(attachmentField, "Add files and images", {
    describedElement: attachments,
  });
  attachmentField.append(
    attachments,
    element("span", "agentic-attachment-action__icon", "+"),
    element(
      "span",
      "agentic-visually-hidden",
      "Add files and images",
    ),
  );
  const attachmentStatus = element(
    "p",
    "agentic-attachment-status",
    "Files stay on this device. This profile does not support attachments yet.",
  );
  attachmentStatus.setAttribute("role", "status");
  attachmentStatus.dataset.visible = "false";
  const attachmentLoading = loadingIndicator(
    "Importing files…",
    "agentic-attachment-loading",
  );
  attachmentLoading.hidden = true;
  const attachmentList = element("ul", "agentic-attachment-list");
  attachmentList.setAttribute("aria-label", "Imported local artifacts");
  const run = button("", "agentic-run-action");
  run.type = "submit";
  run.append(
    sendIcon(),
    element(
      "span",
      "agentic-visually-hidden agentic-run-action__label",
      "Send",
    ),
  );
  run.setAttribute("aria-label", "Send message");
  setUiTooltip(run, "Send message");
  const composerFooter = element("div", "agentic-composer-footer");
  const composerStart = element("div", "agentic-composer-footer__start");
  const composerEnd = element("div", "agentic-composer-footer__end");
  const profileControlGroup = element(
    "div",
    "agentic-profile-control-group",
  );
  profileControlGroup.append(profileField, manageAuthority);
  composerStart.append(attachmentField);
  composerEnd.append(profileControlGroup, modelField, run);
  composerFooter.append(composerStart, composerEnd);
  form.append(
    attachmentLoading,
    attachmentStatus,
    attachmentList,
    composerFooter,
  );
  composer.append(form);

  layout.append(reader, composer);
  const spatialOutlet = element("div", "agentic-spatial-outlet");
  spatialOutlet.setAttribute("aria-label", "Optional spatial presentation");
  root.append(
    header,
    layout,
    spatialOutlet,
    operationApprovalDock,
    authorityDialog,
    artifactDialog,
  );
  return {
    root,
    reader,
    composer,
    spatialOutlet,
    status,
    sessionLoading,
    sessionStatus,
    profileLoading,
    profileMessage,
    profile,
    modelMessage,
    model,
    profileName,
    modelSummary,
    egress,
    technicalDetails,
    technicalFacts,
    runDetails,
    runDetailsSummary,
    runDetailsBody,
    manageAuthority,
    authorityDialog,
    authorityDialogContent,
    authorityGrantManagement,
    authorityGrantList,
    closeAuthorityDialog,
    artifactDialog,
    artifactDialogTitle,
    artifactDialogMeta,
    artifactDialogStatus,
    artifactDialogBody,
    artifactDialogImage,
    artifactDialogPdf,
    artifactDialogPdfViewport,
    artifactDialogPdfCanvas,
    artifactDialogPdfPrevious,
    artifactDialogPdfPage,
    artifactDialogPdfNext,
    artifactDialogTextFrame,
    artifactDialogText,
    artifactDialogFallback,
    artifactDialogFallbackType,
    artifactDialogFileNavigation,
    artifactDialogFilePrevious,
    artifactDialogFilePosition,
    artifactDialogFileNext,
    artifactDialogCopy,
    artifactDialogCopyStatus,
    artifactDialogDownload,
    closeArtifactDialog,
    authorityHeading,
    authorityStatus,
    authorityGuidance,
    authorize,
    revoke,
    attachments,
    attachmentLoading,
    attachmentStatus,
    attachmentList,
    goal,
    run,
    result,
    resultSection,
    resultFacts,
    cancelTurn,
    operationApprovalDock,
    operationApproval,
    operationApprovalHeading,
    operationApprovalCopy,
    operationApprovalFacts,
    operationApprovalCommand,
    operationApprovalCwd,
    operationApprovalResource,
    operationApprovalFingerprint,
    operationApprovalExpiry,
    operationApprovalStatus,
    operationApprovalActions,
    approveOperation,
    denyOperation,
    history,
    historyStatus,
    outputAnnouncer,
    refreshHistory,
    form,
  };
}

function loadingIndicator(label: string, className: string): HTMLElement {
  const indicator = element(
    "div",
    `ui-loading-indicator ui-loading-indicator--circular ${className}`,
  );
  indicator.setAttribute("role", "status");
  indicator.setAttribute("aria-live", "polite");
  indicator.setAttribute("aria-atomic", "true");
  const graphic = element("span", "ui-loading-indicator__graphic");
  graphic.setAttribute("aria-hidden", "true");
  graphic.append(element("span", "ui-loading-indicator__bar"));
  indicator.append(
    graphic,
    element("span", "ui-loading-indicator__label", label),
  );
  return indicator;
}

export function setLoadingIndicator(
  indicator: HTMLElement,
  label: string,
  visible: boolean,
): void {
  const labelElement = indicator.querySelector<HTMLElement>(
    ".ui-loading-indicator__label",
  );
  if (labelElement === null) {
    throw new TypeError("Loading indicator label is unavailable.");
  }
  labelElement.textContent = label;
  indicator.hidden = !visible;
}

function operationFact(
  list: HTMLDListElement,
  label: string,
  command = false,
): HTMLElement {
  const row = element("div", "agentic-operation-approval__fact");
  const description = element("dd");
  const value = command
    ? element("code", "agentic-operation-approval__command")
    : description;
  if (command) description.append(value);
  row.append(element("dt", "", label), description);
  list.append(row);
  return value;
}

export function clearSelect(select: HTMLSelectElement, label: string): void {
  clearNode(select);
  select.append(option("", label));
}

export function option(value: string, label: string): HTMLOptionElement {
  const item = document.createElement("option");
  item.value = value;
  item.textContent = label;
  return item;
}

export function element<K extends keyof HTMLElementTagNameMap>(
  name: K,
  className = "",
  text?: string,
): HTMLElementTagNameMap[K] {
  const value = document.createElement(name);
  value.className = className;
  if (text !== undefined) value.textContent = text;
  return value;
}

export function clearNode(node: Node): void {
  while (node.firstChild !== null) node.removeChild(node.firstChild);
}

function labeledControl(
  id: string,
  text: string,
  control: HTMLSelectElement | HTMLTextAreaElement | HTMLInputElement,
  modifier = "",
): HTMLLabelElement {
  const label = document.createElement("label");
  label.className = ["agentic-field", modifier].filter(Boolean).join(" ");
  label.htmlFor = id;
  control.id = id;
  control.className = "agentic-control";
  label.append(element("span", "agentic-field__label", text), control);
  return label;
}

function button(label: string, className: string): HTMLButtonElement {
  const value = document.createElement("button");
  value.type = "button";
  value.className = className;
  value.textContent = label;
  return value;
}

function authorityShieldIcon(): SVGSVGElement {
  const namespace = "http://www.w3.org/2000/svg";
  const icon = document.createElementNS(namespace, "svg");
  icon.classList.add("agentic-authority-management-action__icon");
  icon.setAttribute("viewBox", "0 0 20 20");
  icon.setAttribute("aria-hidden", "true");
  const shield = document.createElementNS(namespace, "path");
  shield.setAttribute(
    "d",
    "M10 2.5 16 5v4.4c0 3.6-2.3 6.2-6 8.1-3.7-1.9-6-4.5-6-8.1V5l6-2.5Z",
  );
  const check = document.createElementNS(namespace, "path");
  check.setAttribute("d", "m7.2 10 1.8 1.8 3.8-4");
  icon.append(shield, check);
  return icon;
}

function copyIcon(): SVGSVGElement {
  const namespace = "http://www.w3.org/2000/svg";
  const icon = document.createElementNS(namespace, "svg");
  icon.setAttribute("viewBox", "0 0 24 24");
  icon.setAttribute("aria-hidden", "true");
  icon.setAttribute("focusable", "false");
  icon.setAttribute("fill", "none");
  icon.setAttribute("stroke", "currentColor");
  icon.setAttribute("stroke-linecap", "round");
  icon.setAttribute("stroke-linejoin", "round");
  icon.setAttribute("stroke-width", "1.8");
  const back = document.createElementNS(namespace, "rect");
  back.setAttribute("x", "8");
  back.setAttribute("y", "8");
  back.setAttribute("width", "11");
  back.setAttribute("height", "11");
  back.setAttribute("rx", "2");
  const front = document.createElementNS(namespace, "path");
  front.setAttribute(
    "d",
    "M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2",
  );
  icon.append(back, front);
  return icon;
}

function sendIcon(): SVGSVGElement {
  const namespace = "http://www.w3.org/2000/svg";
  const icon = document.createElementNS(namespace, "svg");
  icon.classList.add("agentic-run-action__icon");
  icon.setAttribute("viewBox", "0 0 20 20");
  icon.setAttribute("aria-hidden", "true");
  icon.setAttribute("focusable", "false");
  const shaft = document.createElementNS(namespace, "path");
  shaft.setAttribute("d", "M10 16V4");
  const head = document.createElementNS(namespace, "path");
  head.setAttribute("d", "m5.5 8.5 4.5-4.5 4.5 4.5");
  icon.append(shaft, head);
  return icon;
}
