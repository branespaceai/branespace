export interface WorkspaceElements {
  readonly root: HTMLElement;
  readonly reader: HTMLElement;
  readonly composer: HTMLElement;
  readonly spatialOutlet: HTMLElement;
  readonly status: HTMLElement;
  readonly sessionStatus: HTMLElement;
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
  readonly authorityHeading: HTMLElement;
  readonly authorityStatus: HTMLElement;
  readonly authorityGuidance: HTMLElement;
  readonly authorize: HTMLButtonElement;
  readonly revoke: HTMLButtonElement;
  readonly attachments: HTMLInputElement;
  readonly attachmentStatus: HTMLElement;
  readonly attachmentList: HTMLElement;
  readonly attachmentConsent: HTMLLabelElement;
  readonly attachmentConsentInput: HTMLInputElement;
  readonly attachmentConsentText: HTMLElement;
  readonly goal: HTMLTextAreaElement;
  readonly run: HTMLButtonElement;
  readonly result: HTMLElement;
  readonly resultSection: HTMLElement;
  readonly resultFacts: HTMLElement;
  readonly cancelTurn: HTMLButtonElement;
  readonly history: HTMLElement;
  readonly historyStatus: HTMLElement;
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
  const sessionStatus = element(
    "p",
    "agentic-session-status",
    "Loading conversation…",
  );
  sessionStatus.setAttribute("role", "status");
  const cancelTurn = button("Stop", "agentic-secondary-action");
  cancelTurn.hidden = true;
  sessionBar.append(sessionStatus, cancelTurn);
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
  historyHeading.append(historyCopy, refreshHistory);
  const historyStatus = element(
    "p",
    "agentic-history-status",
    "Loading…",
  );
  historyStatus.setAttribute("role", "status");
  const history = element("div", "agentic-history");
  history.id = `agentic-conversation-${suffix}`;
  history.tabIndex = -1;
  historySection.append(historyHeading, historyStatus, history);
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
    "Loading profiles…",
  );
  profileMessage.setAttribute("role", "status");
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
  const model = document.createElement("select");
  const modelField = labeledControl(
    `run-model-${suffix}`,
    "Model",
    model,
    "agentic-field--model",
  );
  form.append(profileMessage, modelMessage);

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
    "Revoke conversation-history access",
    "agentic-secondary-action agentic-history-authority-revoke",
  );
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
  attachments.accept = "image/*,.pdf,.txt,.md,.csv,.json,.doc,.docx,.xls,.xlsx,.ppt,.pptx";
  attachments.id = `attachments-${suffix}`;
  attachments.className = "agentic-attachment-input";
  const attachmentField = document.createElement("label");
  attachmentField.className = "agentic-attachment-action";
  attachmentField.htmlFor = attachments.id;
  attachmentField.title = "Add files and images";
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
  const attachmentList = element("ul", "agentic-attachment-list");
  attachmentList.setAttribute("aria-label", "Imported local artifacts");
  const attachmentConsentInput = document.createElement("input");
  attachmentConsentInput.type = "checkbox";
  attachmentConsentInput.className = "agentic-attachment-consent__input";
  const attachmentConsentText = element(
    "span",
    "agentic-attachment-consent__text",
    "Confirm the selected files for this turn.",
  );
  const attachmentConsent = document.createElement("label");
  attachmentConsent.className = "agentic-attachment-consent";
  attachmentConsent.hidden = true;
  attachmentConsent.append(attachmentConsentInput, attachmentConsentText);
  const run = button("Send", "agentic-run-action");
  run.type = "submit";
  run.title = "Send message";
  const composerFooter = element("div", "agentic-composer-footer");
  const composerStart = element("div", "agentic-composer-footer__start");
  const composerEnd = element("div", "agentic-composer-footer__end");
  composerStart.append(attachmentField);
  composerEnd.append(profileField, modelField, run);
  composerFooter.append(composerStart, composerEnd);
  form.append(
    attachmentStatus,
    attachmentList,
    attachmentConsent,
    composerFooter,
  );
  composer.append(form);

  layout.append(reader, composer);
  const spatialOutlet = element("div", "agentic-spatial-outlet");
  spatialOutlet.setAttribute("aria-label", "Optional spatial presentation");
  root.append(header, layout, spatialOutlet);
  return {
    root,
    reader,
    composer,
    spatialOutlet,
    status,
    sessionStatus,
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
    authorityHeading,
    authorityStatus,
    authorityGuidance,
    authorize,
    revoke,
    attachments,
    attachmentStatus,
    attachmentList,
    attachmentConsent,
    attachmentConsentInput,
    attachmentConsentText,
    goal,
    run,
    result,
    resultSection,
    resultFacts,
    cancelTurn,
    history,
    historyStatus,
    refreshHistory,
    form,
  };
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
