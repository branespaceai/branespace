import { createComponent } from "solid-js";
import { render } from "solid-js/web";
import { UiAlert, UiApprovalPanel, UiApprovalDetails } from "../../../host/ui/UiPrimitives";
import { createDialogController, type DialogController } from "@brane-uikit";
import { createIconElement } from "@brane-uikit";
import { setUiTooltip } from "../../../host/ui/tooltipOverlay";
import { createProfileMenu, type ProfileMenuControl } from "../profiles/ProfileMenu";
import { createProfileLoadNotice, type ProfileLoadNoticeControl } from "../profiles/ProfileLoadNotice";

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
  readonly profileLoadNotice: ProfileLoadNoticeControl;
  readonly profile: ProfileMenuControl;
  readonly profileName: HTMLElement;
  readonly modelSummary: HTMLElement;
  readonly egress: HTMLElement;
  readonly technicalDetails: HTMLDetailsElement;
  readonly technicalFacts: HTMLElement;
  readonly runDetails: HTMLDetailsElement;
  readonly runDetailsSummary: HTMLElement;
  readonly runDetailsBody: HTMLElement;
  readonly manageAuthority: HTMLButtonElement;
  readonly authorityDialog: DialogController;
  readonly authorityDialogContent: HTMLElement;
  readonly authorityGrantManagement: HTMLElement;
  readonly authorityGrantList: HTMLElement;
  readonly artifactDialog: DialogController;
  readonly artifactDialogTitle: HTMLElement;
  readonly artifactDialogHeaderActions: HTMLElement;
  readonly artifactDialogInfo: HTMLButtonElement;
  readonly artifactDialogStatus: HTMLElement;
  readonly artifactDialogBody: HTMLElement;
  readonly artifactDialogImage: HTMLImageElement;
  readonly artifactDialogPdf: HTMLElement;
  readonly artifactDialogPdfControls: HTMLElement;
  readonly artifactDialogPdfViewport: HTMLElement;
  readonly artifactDialogPdfCanvas: HTMLCanvasElement;
  readonly artifactDialogPdfPrevious: HTMLButtonElement;
  readonly artifactDialogPdfPage: HTMLElement;
  readonly artifactDialogPdfNext: HTMLButtonElement;
  readonly artifactDialogPdfZoomOut: HTMLButtonElement;
  readonly artifactDialogPdfZoomIn: HTMLButtonElement;
  readonly artifactDialogPdfFit: HTMLButtonElement;
  readonly artifactDialogPdfZoom: HTMLElement;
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
  readonly authorityHeading: HTMLElement;
  readonly authorityStatus: HTMLElement;
  readonly authorityGuidance: HTMLElement;
  readonly authorize: HTMLButtonElement;
  readonly revoke: HTMLButtonElement;
  readonly attachments: HTMLInputElement;
  readonly attachmentLoading: HTMLElement;
  readonly attachmentStatus: HTMLElement;
  readonly attachmentCompatibility: HTMLElement;
  readonly excludePromptFiles: HTMLButtonElement;
  readonly disposeAttachmentCompatibility: () => void;
  readonly attachmentList: HTMLElement;
  readonly goal: HTMLTextAreaElement;
  readonly run: HTMLButtonElement;
  readonly result: HTMLElement;
  readonly resultSection: HTMLElement;
  readonly resultFacts: HTMLElement;
  readonly cancelTurn: HTMLButtonElement;
  readonly operationApprovalDock: HTMLElement;
  readonly disposeOperationApproval: () => void;
  readonly operationApproval: HTMLElement;
  readonly operationApprovalHeading: HTMLElement;
  readonly operationApprovalCopy: HTMLElement;
  readonly operationApprovalFacts: HTMLElement;
  readonly operationApprovalCommand: HTMLElement;
  readonly operationApprovalCommandDetail: HTMLElement;
  readonly operationApprovalCwd: HTMLElement;
  readonly operationApprovalResource: HTMLElement;
  readonly operationApprovalFingerprint: HTMLElement;
  readonly operationApprovalExpiry: HTMLElement;
  readonly operationApprovalStatus: HTMLElement;
  readonly operationApprovalActions: HTMLElement;
  readonly approveOperation: HTMLButtonElement;
  readonly allowOperationForRequest: HTMLButtonElement;
  readonly denyOperation: HTMLButtonElement;
  readonly history: HTMLElement;
  readonly historyStatus: HTMLElement;
  readonly outputAnnouncer: HTMLElement;
  readonly form: HTMLFormElement;
}

export function buildWorkspace(viewId: string, onProfileSelect: (value: string) => void = () => {},
  onProfilesRetry: () => Promise<void> = async () => undefined,
  onOpenProfiles?: (origin: HTMLAnchorElement) => void): WorkspaceElements {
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
  const cancelTurn = button("", "agentic-stop-action br-send");
  cancelTurn.dataset.variant = "primary";
  cancelTurn.append(createIconElement("stop"),
    element("span", "agentic-visually-hidden agentic-stop-action__label", "Stop"));
  setCancelActionLabel(cancelTurn, "Stop");
  cancelTurn.hidden = true;
  sessionBarCopy.append(sessionLoading, sessionStatus);
  sessionBar.append(sessionBarCopy);
  const operationApproval = element(
    "section",
    "agentic-operation-approval",
  );
  operationApproval.hidden = true;
  operationApproval.tabIndex = -1;
  operationApproval.setAttribute("role", "region");
  operationApproval.setAttribute("aria-live", "polite");
  operationApproval.setAttribute("aria-atomic", "true");
  const operationApprovalHeading = element(
    "h3",
    "ui-alert__title",
    "Allow this computer operation?",
  );
  operationApprovalHeading.id = `agentic-operation-approval-title-${suffix}`;
  const operationApprovalCopy = element(
    "p",
    "agentic-operation-approval__copy",
    "Can change files and access networks or devices; approval applies once to this exact command.",
  );
  operationApprovalCopy.id = `agentic-operation-approval-copy-${suffix}`;
  operationApproval.setAttribute("aria-labelledby", operationApprovalHeading.id);
  operationApproval.setAttribute("aria-describedby", operationApprovalCopy.id);
  const operationApprovalFacts = element(
    "div",
    "agentic-operation-approval__facts",
  );
  operationApprovalFacts.tabIndex = 0;
  operationApprovalFacts.setAttribute(
    "aria-label",
    "Exact computer operation details",
  );
  const primaryOperationFacts = element("dl", "agentic-operation-approval__facts");
  const additionalOperationFacts = element("dl", "agentic-operation-approval__facts");
  const operationApprovalCommand = operationFact(
    primaryOperationFacts,
    "Command",
    true,
  );
  const operationApprovalCwd = operationFact(
    primaryOperationFacts,
    "Working directory",
  );
  const operationApprovalCommandDetail = operationFact(additionalOperationFacts, "Exact command", true);
  operationApprovalCommandDetail.closest<HTMLElement>(".agentic-operation-approval__fact")!.hidden = true;
  const operationApprovalResource = operationFact(
    additionalOperationFacts,
    "Computer resource",
  );
  const operationApprovalFingerprint = operationFact(
    additionalOperationFacts,
    "Approval fingerprint",
  );
  const operationApprovalExpiry = operationFact(
    additionalOperationFacts,
    "Expires",
  );
  const operationApprovalStatus = element(
    "p",
    "agentic-operation-approval__status",
    "",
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
  const allowOperationForRequest = button("Allow for this request", "ui-action");
  allowOperationForRequest.dataset.variant = "secondary";
  allowOperationForRequest.hidden = true;
  setUiTooltip(allowOperationForRequest, "Allow this exact command here until the prompt finishes");
  const denyOperation = button(
    "Deny",
    "ui-action agentic-operation-approval__deny",
  );
  approveOperation.dataset.variant = "primary";
  denyOperation.dataset.variant = "secondary";
  setUiTooltip(approveOperation, "Approve this exact computer operation once");
  setUiTooltip(denyOperation, "Deny this computer operation");
  operationApprovalActions.append(approveOperation, allowOperationForRequest, denyOperation);
  const disposeOperationFacts = render(() => [primaryOperationFacts,
    createComponent(UiApprovalDetails, { children: additionalOperationFacts })], operationApprovalFacts);
  const disposeOperationPanel = render(() => createComponent(UiApprovalPanel, {
    heading: operationApprovalHeading,
    description: operationApprovalCopy,
    children: [operationApprovalFacts, operationApprovalStatus],
    actions: operationApprovalActions,
  }), operationApproval);
  const disposeOperationApproval = () => { disposeOperationFacts(); disposeOperationPanel(); };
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
  const historyCopy = element("div", "agentic-history-title");
  historyCopy.append(element("h3", "", "Conversation"));
  historyHeading.append(historyCopy);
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
  const history = element("div", "agentic-history br-chat-thread");
  history.id = `agentic-conversation-${suffix}`;
  history.tabIndex = -1;
  historySection.append(
    historyHeading,
    historyStatus,
    outputAnnouncer,
    history,
  );
  reader.append(sessionBar, historySection, resultSection);

  const composer = element("aside", "agentic-composer br-composer br-frosted");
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
  const profile = createProfileMenu(`run-profile-${suffix}`, onProfileSelect);

  const profileLoadNotice = createProfileLoadNotice(onProfilesRetry, onOpenProfiles);
  form.append(profileLoadNotice.element, profileLoading, profileMessage);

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

  const authorityContent = element("section", "agentic-authority-content");
  const authorityHeading = element("h4", "agentic-authority-heading", "Model authorization");
  const authorityStatus = element(
    "p",
    "agentic-authority-status",
    "Select an available run profile to review authorization.",
  );
  authorityStatus.setAttribute("role", "status");
  const authorityActions = element("div", "agentic-authority-actions");
  const authorize = button("Authorize this profile", "agentic-secondary-action");
  authorize.dataset.variant = "primary";
  const revoke = button(
    "Revoke conversation-context access",
    "agentic-secondary-action agentic-history-authority-revoke",
  );
  setUiTooltip(authorize, "Authorize this exact model profile");
  setUiTooltip(revoke, "Revoke conversation-context access for this profile");
  authorize.hidden = true;
  revoke.hidden = true;
  authorityActions.append(authorize, revoke);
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
  authorityContent.append(authorityHeading, authorityStatus, authorityGuidance, authorityActions);
  runDetailsBody.append(authorityContent);
  runDetails.append(runDetailsBody);
  form.append(profileSummary, runDetails);

  const authorityDialog = createDialogController({
    id: `agentic-authority-dialog-${suffix}`, class: "agentic-authority-dialog",
    title: "Model data access", closeLabel: "Close model data access", size: "large",
  });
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
  authorityDialog.body.append(authorityDialogContent);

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

  const artifactDialogHeaderActions = element("div", "agentic-artifact-dialog__header-actions");
  const artifactDialog = createDialogController({
    id: `agentic-artifact-dialog-${suffix}`, class: "agentic-artifact-dialog",
    title: "File preview", closeLabel: "Close file preview", size: "large", restoreFocus: false,
    headerActions: artifactDialogHeaderActions,
  });
  const artifactDialogTitle = artifactDialog.title;
  const artifactDialogInfo = button("", "br-icon-button agentic-artifact-dialog__info");
  artifactDialogInfo.setAttribute("aria-label", "File information");
  artifactDialogInfo.append(createIconElement("info"));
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
    "",
    "br-icon-button agentic-artifact-dialog__pdf-navigation",
  );
  const artifactDialogPdfNext = button(
    "",
    "br-icon-button agentic-artifact-dialog__pdf-navigation",
  );
  artifactDialogPdfPrevious.setAttribute("aria-label", "Previous page");
  artifactDialogPdfNext.setAttribute("aria-label", "Next page");
  artifactDialogPdfPrevious.append(createIconElement("left"));
  artifactDialogPdfNext.append(createIconElement("right"));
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
  artifactDialogPdfControls.setAttribute("aria-label", "PDF page and zoom controls");
  artifactDialogPdfControls.hidden = true;
  const artifactDialogPdfZoomOut = button("", "br-icon-button");
  const artifactDialogPdfZoomIn = button("", "br-icon-button");
  const artifactDialogPdfFit = button("", "br-icon-button");
  for (const [control, label, icon] of [
    [artifactDialogPdfZoomOut, "Zoom out", "minus"],
    [artifactDialogPdfZoomIn, "Zoom in", "plus"],
    [artifactDialogPdfFit, "Fit to width", "expandHorizontal"],
  ] as const) {
    control.setAttribute("aria-label", label);
    setUiTooltip(control, label);
    control.append(createIconElement(icon));
    control.disabled = true;
  }
  artifactDialogPdfFit.setAttribute("aria-pressed", "true");
  const artifactDialogPdfZoom = element("output", "agentic-artifact-dialog__pdf-zoom", "");
  artifactDialogPdfZoom.setAttribute("aria-label", "PDF zoom");
  artifactDialogPdfZoom.setAttribute("aria-live", "polite");
  artifactDialogPdfControls.append(
    artifactDialogPdfPrevious,
    artifactDialogPdfPage,
    artifactDialogPdfNext,
    artifactDialogPdfZoomOut,
    artifactDialogPdfZoom,
    artifactDialogPdfZoomIn,
    artifactDialogPdfFit,
  );
  artifactDialogPdf.append(artifactDialogPdfViewport);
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
    "br-icon-button agentic-artifact-dialog__copy",
  );
  artifactDialogCopy.hidden = true;
  artifactDialogCopy.setAttribute("aria-label", "Copy preview text");
  setUiTooltip(artifactDialogCopy, "Copy preview text");
  artifactDialogCopy.append(
    createIconElement("copy"),
    element("span", "agentic-visually-hidden", "Copy preview text"),
  );
  artifactDialogTextViewport.append(artifactDialogText);
  artifactDialogTextFrame.append(artifactDialogTextViewport);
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
  );
  const artifactDialogDownload = button(
    "",
    "br-icon-button agentic-artifact-dialog__download",
  );
  artifactDialogDownload.setAttribute("aria-label", "Download");
  artifactDialogDownload.append(createIconElement("download"));
  artifactDialogDownload.disabled = true;
  setUiTooltip(artifactDialogDownload, "Download this exact file");
  const artifactDialogFilePrevious = button(
    "",
    "br-icon-button agentic-artifact-dialog__file-navigation-action",
  );
  artifactDialogFilePrevious.append(createIconElement("left"));
  artifactDialogFilePrevious.setAttribute("aria-label", "Previous file");
  setUiTooltip(
    artifactDialogFilePrevious,
    "Show the previous file in this conversation",
  );
  const artifactDialogFileNext = button(
    "",
    "br-icon-button agentic-artifact-dialog__file-navigation-action",
  );
  artifactDialogFileNext.append(createIconElement("right"));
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
  artifactDialogHeaderActions.append(
    artifactDialogFileNavigation,
    artifactDialogPdfControls,
    artifactDialogInfo,
    artifactDialogCopy,
    artifactDialogDownload,
    artifactDialogCopyStatus,
  );
  artifactDialog.body.append(artifactDialogBody);

  const attachmentCompatibility = element("div", "agentic-attachment-compatibility");
  attachmentCompatibility.hidden = true;
  const excludePromptFiles = button("Exclude files from next prompt", "ui-action ui-action--primary");
  excludePromptFiles.dataset.variant = "primary";
  const disposeAttachmentCompatibility = render(() => createComponent(UiAlert, {
    severity: "warning", role: "status", title: "Selected files need a compatible profile",
    children: "This profile accepts text only, but files are selected for the next prompt. Choose a profile with Text and files to use them, or exclude them to continue with text only.",
    actions: excludePromptFiles,
  }), attachmentCompatibility);
  form.append(attachmentCompatibility);

  const goal = document.createElement("textarea");
  goal.rows = 2;
  goal.maxLength = 16_384;
  goal.placeholder = "Ask the agent, paste files or images, or enter a command…";
  form.append(
    labeledControl(
      `goal-${suffix}`,
      "Goal",
      goal,
      "agentic-field--goal",
    ),
  );

  goal.className = "agentic-control br-composer__input";
  const attachments = document.createElement("input");
  attachments.type = "file";
  attachments.multiple = true;
  attachments.id = `attachments-${suffix}`;
  attachments.className = "agentic-attachment-input";
  const attachmentField = document.createElement("label");
  attachmentField.className = "agentic-attachment-action br-icon-button br-composer__attach";
  attachmentField.htmlFor = attachments.id;
  setUiTooltip(attachmentField, "Add files and images", {
    describedElement: attachments,
  });
  attachmentField.append(
    attachments,
    createIconElement("plus", "agentic-attachment-action__icon"),
    element(
      "span",
      "agentic-visually-hidden",
      "Add files and images",
    ),
  );
  const attachmentStatus = element("p", "agentic-attachment-status");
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
  run.dataset.variant = "primary";
  run.classList.add("br-send");
  run.append(
    createIconElement("up", "agentic-run-action__icon"),
    element(
      "span",
      "agentic-visually-hidden agentic-run-action__label",
      "Send",
    ),
  );
  run.setAttribute("aria-label", "Send message");
  setUiTooltip(run, "Send message");
  const composerFooter = element("div", "agentic-composer-footer br-composer__footer");
  const composerStart = element("div", "agentic-composer-footer__start br-composer__tools");
  const composerEnd = element("div", "agentic-composer-footer__end br-composer__tools");
  const profileControlGroup = element(
    "div",
    "agentic-profile-control-group",
  );
  profileControlGroup.append(profile.element, manageAuthority);
  composerStart.append(attachmentField, profileControlGroup);
  composerEnd.append(run, cancelTurn);
  composerFooter.append(composerStart, composerEnd);
  form.append(
    attachmentLoading,
    attachmentStatus,
    attachmentList,
    composerFooter,
  );
  composer.append(form);

  layout.append(reader, operationApprovalDock, composer);
  const spatialOutlet = element("div", "agentic-spatial-outlet");
  spatialOutlet.setAttribute("aria-label", "Optional spatial presentation");
  root.append(
    header,
    layout,
    spatialOutlet,
    authorityDialog.host,
    artifactDialog.host,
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
    profileLoadNotice,
    profile,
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
    artifactDialog,
    artifactDialogTitle,
    artifactDialogHeaderActions,
    artifactDialogInfo,
    artifactDialogStatus,
    artifactDialogBody,
    artifactDialogImage,
    artifactDialogPdf,
    artifactDialogPdfControls,
    artifactDialogPdfViewport,
    artifactDialogPdfCanvas,
    artifactDialogPdfPrevious,
    artifactDialogPdfPage,
    artifactDialogPdfNext,
    artifactDialogPdfZoomOut,
    artifactDialogPdfZoomIn,
    artifactDialogPdfFit,
    artifactDialogPdfZoom,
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
    attachmentCompatibility,
    excludePromptFiles,
    disposeAttachmentCompatibility,
    run,
    result,
    resultSection,
    resultFacts,
    cancelTurn,
    operationApprovalDock,
    disposeOperationApproval,
    operationApproval,
    operationApprovalHeading,
    operationApprovalCopy,
    operationApprovalFacts,
    operationApprovalCommand,
    operationApprovalCommandDetail,
    operationApprovalCwd,
    operationApprovalResource,
    operationApprovalFingerprint,
    operationApprovalExpiry,
    operationApprovalStatus,
    operationApprovalActions,
    approveOperation,
    allowOperationForRequest,
    denyOperation,
    history,
    historyStatus,
    outputAnnouncer,
    form,
  };
}

export function setCancelActionLabel(button: HTMLButtonElement, label: string): void {
  button.querySelector<HTMLElement>(".agentic-stop-action__label")!.textContent = label;
  button.setAttribute("aria-label", label);
  setUiTooltip(button, label === "Stop" ? "Stop the running turn" : label);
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
  control.className = "br-input agentic-control";
  label.append(element("span", "agentic-field__label", text), control);
  return label;
}

function button(label: string, className: string): HTMLButtonElement {
  const value = document.createElement("button");
  value.type = "button";
  value.className = `br-button ${className}`;
  value.dataset.variant = className.includes("run-action") ? "primary" : "quiet";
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
