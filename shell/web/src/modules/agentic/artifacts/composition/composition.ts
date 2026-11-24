import type { AgenticViewOperations, AgentSessionView, ImportedLocalArtifact } from "../../../../contracts/agents/agentic";
import { FUNCTION_TOOL_FAMILY, TEXT_FUNCTION_TOOLS } from "../../../../contracts/functionTools/functionTools";
import type { SelectableSequentialProfile } from "../../profiles/catalog";
import type { BoundedRequest } from "../../lifecycle/requests";
import { setLoadingIndicator, type WorkspaceElements } from "../../workspace/view";
import { commandError, mutationOutcomeMayBeUnknown, renderNotice } from "../../workspace/feedback";
import { createAttachmentPreviewUrl, renderAttachments, revokeAttachmentPreviewUrl } from "./attachments";
import { setMessageActionState } from "../content/browserActions";
import { ShellAuthorityUnavailableError } from "../../../../bridge/governance/authority/stableShellAuthority";
import { ApiClientError } from "../../../../bridge/transport/apiClient";
const ARTIFACT_IMPORT_DEADLINE_MS = 60_000;
export const MAX_COMPOSED_ARTIFACTS = 8;
const MAX_ARTIFACT_BYTES = 16 * 1024 * 1024;
const MAX_COMPOSED_ARTIFACT_BYTES = 16 * 1024 * 1024;
interface ArtifactCompositionOptions {
  readonly operations: Pick<AgenticViewOperations, "importLocalArtifact"> | undefined;
  readonly getElements: () => WorkspaceElements | undefined;
  readonly getSession: () => AgentSessionView | undefined;
  readonly getSelectedProfile: () => SelectableSequentialProfile | undefined;
  readonly isRunning: () => boolean;
  readonly isAuthorityChanging: () => boolean;
  readonly isUncertain: () => boolean;
  readonly isDisposed: () => boolean;
  readonly request: (deadlineMs: number) => BoundedRequest;
  readonly onAttachmentCountChanged: (previousCount: number) => void;
  readonly onProjectionChanged: (view: AgentSessionView) => void;
  readonly onChange: () => void;
}
/** Owns the unsent files and bounded, exact-version context of the next prompt. */
export class ArtifactCompositionController {
  #attachments: ImportedLocalArtifact[] = [];
  #conversationContextAttachments: readonly ImportedLocalArtifact[] = [];
  readonly #excludedContextArtifactVersionIds = new Set<string>();
  readonly #attachmentPreviewUrls = new Map<string, string>();
  #importingArtifacts = false;
  #defaultContextWarningVisible = false;
  #disposed = false;
  constructor(private readonly options: ArtifactCompositionOptions) { }
  get importing(): boolean { return this.#importingArtifacts; }
  get pendingCount(): number { return this.#attachments.length; }
  get includedConversationFiles(): readonly ImportedLocalArtifact[] { return this.#conversationContextAttachments; }
  get excludedVersionIds(): ReadonlySet<string> { return this.#excludedContextArtifactVersionIds; }
  dispose(): void {
    this.#disposed = true;
    for (const url of this.#attachmentPreviewUrls.values()) revokeAttachmentPreviewUrl(url);
    this.#attachmentPreviewUrls.clear();
  }


  handleArtifactContextAction(
    button: HTMLButtonElement,
  ): void {
    const elements = this.options.getElements();
    const action = button.dataset.artifactContextAction;
    const turnId = button.dataset.turnId;
    const versionId = button.dataset.artifactVersionId;
    const turn = this.options.getSession()?.turns.find(
      (candidate) => candidate.turnId === turnId,
    );
    const artifact = [...(turn?.attachments ?? []), ...(turn?.outputArtifacts ?? []), ...(turn?.acquiredArtifacts ?? [])].find(
      (candidate) => candidate.versionId === versionId,
    );
    if (
      elements === undefined ||
      this.#disposed || this.options.isDisposed() ||
      artifact === undefined ||
      (action !== "include" && action !== "exclude") ||
      this.options.isRunning() ||
      this.#importingArtifacts ||
      this.options.isAuthorityChanging() ||
      this.options.isUncertain()
    ) {
      setMessageActionState(button, "error");
      return;
    }
    const selected = this.options.getSession();
    if (selected === undefined || selected.summary.activeTurnId !== null) {
      setMessageActionState(button, "error");
      return;
    }
    const previousAttachmentCount = this.submissionAttachmentCount();
    const restoreActionFocus = document.activeElement === button;
    const ordinaryEligible = this.completedConversationArtifactCandidates(selected)
      .some((candidate) => candidate.versionId === artifact.versionId);
    const acquiredOnly = !ordinaryEligible && (turn?.acquiredArtifacts ?? [])
      .some((candidate) => candidate.versionId === artifact.versionId);
    const eligibleVersionIds = this.eligibleArtifactVersionIds(selected);
    if (
      !eligibleVersionIds.has(artifact.versionId) ||
      (action === "include" && (this.includedArtifactVersionIds().has(artifact.versionId) ||
        (!acquiredOnly && !this.#excludedContextArtifactVersionIds.has(artifact.versionId)))) ||
      (action === "exclude" &&
        !this.includedArtifactVersionIds().has(artifact.versionId))
    ) {
      setMessageActionState(button, "error");
      return;
    }
    if (action === "include") {
      if (acquiredOnly) {
        const current = this.submissionAttachments();
        if (current.length >= MAX_COMPOSED_ARTIFACTS || current.reduce(
          (total, item) => total + item.contentSizeBytes, artifact.contentSizeBytes,
        ) > MAX_COMPOSED_ARTIFACT_BYTES) {
          setAttachmentStatus(elements, `${artifact.displayName} could not be included because the bounded file context is full.`);
          setMessageActionState(button, "error");
          return;
        }
        // Acquisition is provenance, never default context. Only this explicit
        // draft action queues the already stored, exact immutable version.
        this.#attachments.push({
          artifactId: artifact.artifactId, versionId: artifact.versionId,
          contentObjectId: artifact.contentObjectId, contentSizeBytes: artifact.contentSizeBytes,
          displayName: artifact.displayName, mediaType: artifact.mediaType,
        });
      }
      this.#excludedContextArtifactVersionIds.delete(artifact.versionId);
    } else {
      this.#attachments = this.#attachments.filter((item) => item.versionId !== artifact.versionId);
      const previewUrl = this.#attachmentPreviewUrls.get(artifact.artifactId);
      if (previewUrl !== undefined) {
        revokeAttachmentPreviewUrl(previewUrl);
        this.#attachmentPreviewUrls.delete(artifact.artifactId);
      }
      this.#excludedContextArtifactVersionIds.add(artifact.versionId);
    }
    renderAttachments(elements, this.#attachments, this.#attachmentPreviewUrls);
    this.syncDefaultArtifactContext(selected, false);
    const included = this.submissionAttachments().some(
      (candidate) => candidate.versionId === artifact.versionId,
    );
    if (action === "exclude") {
      if (!this.#defaultContextWarningVisible) {
        announceHiddenAttachmentStatus(elements, "File excluded from the next prompt.");
      }
    } else {
      setAttachmentStatus(
        elements,
        included
          ? `${artifact.displayName} will be used in the next prompt.`
          : `${artifact.displayName} could not be included because the bounded file context is full.`,
      );
    }
    this.options.onAttachmentCountChanged(previousAttachmentCount);
    this.options.onProjectionChanged(selected);
    if (restoreActionFocus) {
      const replacement = Array.from(
        elements.history.querySelectorAll<HTMLButtonElement>(
          "button[data-artifact-context-action]",
        ),
      ).find(
        (candidate) =>
          candidate.dataset.turnId === turnId &&
          candidate.dataset.artifactVersionId === versionId,
      );
      replacement?.focus();
    }
    this.options.onChange();
    setMessageActionState(
      button,
      action === "include" && !included ? "error" : "done",
    );
  }

  async importFiles(files: readonly File[]): Promise<void> {
    const elements = this.options.getElements();
    const operations = this.options.operations;
    const selectedProfile = this.options.getSelectedProfile();
    if (selectedProfile?.preset.family === FUNCTION_TOOL_FAMILY && selectedProfile.preset.executionProfile === TEXT_FUNCTION_TOOLS) {
      if (elements) renderNotice(elements.result, "Choose a contextual tool Profile to attach files.", "warning");
      return;
    }
    if (
      elements === undefined ||
      operations === undefined ||
      files.length === 0 ||
      this.#disposed ||
      this.options.isDisposed() ||
      this.#importingArtifacts ||
      this.options.isRunning() ||
      this.options.isAuthorityChanging() ||
      this.options.isUncertain()
    ) {
      return;
    }
    const isCurrentImport = () => !this.#disposed && !this.options.isDisposed() &&
      this.options.getElements() === elements;
    if (this.#attachments.length + files.length > MAX_COMPOSED_ARTIFACTS) {
      setAttachmentStatus(
        elements,
        `Choose at most ${MAX_COMPOSED_ARTIFACTS} files for one composition. ` +
        "No files from this selection were imported.",
      );
      return;
    }
    const oversized = files.find((file) => file.size > MAX_ARTIFACT_BYTES);
    if (oversized !== undefined) {
      setAttachmentStatus(
        elements,
        `${oversized.name || "A selected file"} exceeds the 16 MiB local import limit. ` +
        "No files from this selection were imported.",
      );
      return;
    }
    const pendingBytes = this.#attachments.reduce(
      (total, artifact) => total + artifact.contentSizeBytes,
      0,
    );
    const selectedBytes = files.reduce((total, file) => total + file.size, 0);
    if (pendingBytes + selectedBytes > MAX_COMPOSED_ARTIFACT_BYTES) {
      setAttachmentStatus(
        elements,
        "Newly selected files may total at most 16 MiB for one composition. " +
        "No files from this selection were imported.",
      );
      return;
    }

    const previousAttachmentCount = this.submissionAttachmentCount();
    this.#importingArtifacts = true;
    elements.attachmentStatus.dataset.visible = "false";
    setLoadingIndicator(
      elements.attachmentLoading,
      files.length === 1 ? "Importing file…" : `Importing ${files.length} files…`,
      true,
    );
    this.options.onChange();
    let imported = 0;
    try {
      for (const [index, file] of files.entries()) {
        if (!isCurrentImport()) {
          return;
        }
        setLoadingIndicator(
          elements.attachmentLoading,
          files.length === 1
            ? `Importing ${file.name || "unnamed file"}…`
            : `Importing ${index + 1} of ${files.length}: ${file.name || "unnamed file"}…`,
          true,
        );
        const request = this.options.request(ARTIFACT_IMPORT_DEADLINE_MS);
        try {
          const outcome = await operations.importLocalArtifact({
            input: {
              content: file,
              displayName: file.name,
              mediaType: file.type || "application/octet-stream",
            },
            signal: request.signal,
          });
          if (!isCurrentImport()) return;
          if (outcome.resultState !== "completed" || outcome.artifact === null) {
            setAttachmentStatus(
              elements,
              `Core did not complete the local import: ${outcome.resultReason}`,
            );
            return;
          }
          const artifact = outcome.artifact;
          if (
            !this.#attachments.some(
              (item) => item.versionId === artifact.versionId,
            )
          ) {
            this.#attachments.push(artifact);
            const previewUrl = createAttachmentPreviewUrl(file);
            if (previewUrl !== undefined) {
              this.#attachmentPreviewUrls.set(artifact.artifactId, previewUrl);
            }
          }
          imported += 1;
          renderAttachments(
            elements,
            this.#attachments,
            this.#attachmentPreviewUrls,
          );
        } catch (error) {
          if (!isCurrentImport()) return;
          setAttachmentStatus(
            elements,
            // This ordinary import facade resolves authority before dispatch;
            // it never runs managed lifecycle recovery after a mutation.
            error instanceof ShellAuthorityUnavailableError
              ? "This file import was not sent because Branespace is not connected. Reconnect, then choose the file again."
              : error instanceof ApiClientError && error.kind === "invalid_request"
              ? "The file could not be prepared for import. Check its name, type and size, then choose it again. Nothing was sent."
              : mutationOutcomeMayBeUnknown(error)
              ? "The local import response is uncertain. Branespace will not retry it automatically; inspect local artifacts before trying again."
              : commandError(error),
          );
          return;
        } finally {
          request.finish();
        }
      }
      setAttachmentStatus(
        elements,
        `${imported} ${imported === 1 ? "file was" : "files were"} stored locally. ` +
        "It will be used in the next prompt unless you remove it.",
      );
    } finally {
      this.#importingArtifacts = false;
      if (isCurrentImport()) {
        setLoadingIndicator(
          elements.attachmentLoading,
          "Importing files…",
          false,
        );
        const selected = this.options.getSession();
        if (selected !== undefined) this.syncDefaultArtifactContext(selected, false);
        this.options.onAttachmentCountChanged(previousAttachmentCount);
        this.options.onChange();
      }
    }
  }

  removeAttachment(artifactId: string): void {
    const elements = this.options.getElements();
    if (elements === undefined || this.#importingArtifacts || this.options.isRunning()) {
      return;
    }
    const previousAttachmentCount = this.submissionAttachmentCount();
    const removed = this.#attachments.find(
      (artifact) => artifact.artifactId === artifactId,
    );
    if (removed === undefined) {
      return;
    }
    this.#attachments = this.#attachments.filter(
      (artifact) => artifact.artifactId !== artifactId,
    );
    const previewUrl = this.#attachmentPreviewUrls.get(artifactId);
    if (previewUrl !== undefined) {
      revokeAttachmentPreviewUrl(previewUrl);
      this.#attachmentPreviewUrls.delete(artifactId);
    }
    renderAttachments(elements, this.#attachments, this.#attachmentPreviewUrls);
    const session = this.options.getSession();
    if (session !== undefined) this.syncDefaultArtifactContext(session, false);
    setAttachmentStatus(
      elements,
      "Removed before sending. The imported artifact remains in local Branespace storage.",
    );
    this.options.onAttachmentCountChanged(
      previousAttachmentCount,
    );
    this.options.onChange();
  }

  clearComposedAttachments(): void {
    const elements = this.options.getElements();
    const previousAttachmentCount = this.submissionAttachmentCount();
    for (const previewUrl of this.#attachmentPreviewUrls.values()) {
      revokeAttachmentPreviewUrl(previewUrl);
    }
    this.#attachmentPreviewUrls.clear();
    this.#attachments = [];
    this.#excludedContextArtifactVersionIds.clear();
    if (elements !== undefined) {
      renderAttachments(elements, [], this.#attachmentPreviewUrls);
      elements.attachmentStatus.dataset.visible = "false";
      this.#defaultContextWarningVisible = false;
    }
    this.options.onAttachmentCountChanged(
      previousAttachmentCount,
    );
  }

  /** An explicit draft choice; stored conversation files and the profile stay intact. */
  excludeFilesFromNextPrompt(): boolean {
    const elements = this.options.getElements();
    const session = this.options.getSession();
    if (elements === undefined || this.#disposed || this.options.isDisposed() ||
        this.#importingArtifacts || this.options.isRunning() ||
        this.options.isAuthorityChanging() || this.options.isUncertain() ||
        session?.summary.activeTurnId != null) return false;
    const previousCount = this.submissionAttachmentCount();
    // Exclude all eligible history, including files outside the bounded current
    // selection, so clearing a slot cannot silently backfill another file.
    if (session) for (const versionId of this.eligibleArtifactVersionIds(session)) {
      this.#excludedContextArtifactVersionIds.add(versionId);
    }
    for (const url of this.#attachmentPreviewUrls.values()) revokeAttachmentPreviewUrl(url);
    this.#attachmentPreviewUrls.clear();
    this.#attachments = [];
    this.#conversationContextAttachments = [];
    renderAttachments(elements, [], this.#attachmentPreviewUrls);
    if (session) this.syncDefaultArtifactContext(session, false);
    if (!this.#defaultContextWarningVisible) {
      announceHiddenAttachmentStatus(elements, "Files excluded from the next prompt. Stored files remain available.");
    }
    this.options.onAttachmentCountChanged(previousCount);
    if (session) this.options.onProjectionChanged(session);
    this.options.onChange();
    elements.goal.focus();
    return true;
  }

  syncDefaultArtifactContext(
    view: AgentSessionView,
    invalidateAuthority = true,
  ): void {
    const elements = this.options.getElements();
    if (elements === undefined) return;

    const previousAttachmentCount = this.submissionAttachmentCount();
    const candidates = this.completedConversationArtifactCandidates(view);
    const pendingVersionIds = new Set(
      this.#attachments.map((artifact) => artifact.versionId),
    );
    const selectedContextVersionIds = new Set<string>();
    let selectedCount = this.#attachments.length;
    let selectedBytes = this.#attachments.reduce(
      (total, artifact) => total + artifact.contentSizeBytes,
      0,
    );

    const admit = (artifact: ImportedLocalArtifact): void => {
      if (
        pendingVersionIds.has(artifact.versionId) ||
        selectedContextVersionIds.has(artifact.versionId) ||
        this.#excludedContextArtifactVersionIds.has(artifact.versionId) ||
        selectedCount >= MAX_COMPOSED_ARTIFACTS ||
        selectedBytes + artifact.contentSizeBytes > MAX_COMPOSED_ARTIFACT_BYTES
      ) {
        return;
      }
      selectedContextVersionIds.add(artifact.versionId);
      selectedCount += 1;
      selectedBytes += artifact.contentSizeBytes;
    };

    for (const artifact of [...candidates].reverse()) admit(artifact);

    const automatic = candidates.filter((artifact) =>
      selectedContextVersionIds.has(artifact.versionId),
    );
    const changed =
      automatic.length !== this.#conversationContextAttachments.length ||
      automatic.some(
        (artifact, index) =>
          artifact.versionId !==
          this.#conversationContextAttachments[index]?.versionId,
      );
    this.#conversationContextAttachments = automatic;
    if (view.hasMore) {
      setAttachmentStatus(
        elements,
        "Conversation file context is incomplete: the bounded session read could not prove the newest eligible versions, so no prior conversation files will be sent. Newly selected unsent files may still be sent.",
      );
      this.#defaultContextWarningVisible = true;
    } else if (this.#defaultContextWarningVisible) {
      elements.attachmentStatus.dataset.visible = "false";
      this.#defaultContextWarningVisible = false;
    }
    if (changed && invalidateAuthority) {
      this.options.onAttachmentCountChanged(previousAttachmentCount);
    }
  }

  private completedConversationArtifactCandidates(
    view: AgentSessionView,
  ): readonly ImportedLocalArtifact[] {
    if (view.summary.archived || view.hasMore) return [];
    const seenVersionIds = new Set<string>();
    const candidates: ImportedLocalArtifact[] = [];
    for (const turn of view.turns) {
      if (turn.state !== "completed") continue;
      for (const artifact of [...turn.attachments, ...turn.outputArtifacts]) {
        if (seenVersionIds.has(artifact.versionId)) continue;
        seenVersionIds.add(artifact.versionId);
        candidates.push({
          artifactId: artifact.artifactId,
          versionId: artifact.versionId,
          contentObjectId: artifact.contentObjectId,
          contentSizeBytes: artifact.contentSizeBytes,
          displayName: artifact.displayName,
          mediaType: artifact.mediaType,
        });
      }
    }
    return candidates;
  }

  private get textOnlyProfile(): boolean {
    return this.options.getSelectedProfile()?.preset.executionProfile === TEXT_FUNCTION_TOOLS;
  }

  get omitsImagesForProfile(): boolean {
    return this.textOnlyProfile && [...this.#attachments, ...this.#conversationContextAttachments]
      .some(artifact => artifact.mediaType.startsWith("image/"));
  }

  submissionAttachments(): readonly ImportedLocalArtifact[] {
    const seenVersionIds = new Set<string>();
    const textOnly = this.textOnlyProfile;
    return [...this.#attachments, ...this.#conversationContextAttachments].filter(
      (artifact) => {
        if ((textOnly && artifact.mediaType.startsWith("image/")) || seenVersionIds.has(artifact.versionId)) return false;
        seenVersionIds.add(artifact.versionId);
        return true;
      },
    );
  }

  submissionAttachmentCount(): number {
    return this.submissionAttachments().length;
  }

  includedArtifactVersionIds(): ReadonlySet<string> {
    return new Set(
      this.submissionAttachments().map((artifact) => artifact.versionId),
    );
  }

  eligibleArtifactVersionIds(view: AgentSessionView): ReadonlySet<string> {
    if (view.summary.archived) return new Set();
    return new Set([
      ...this.completedConversationArtifactCandidates(view).map((artifact) => artifact.versionId),
      ...view.turns.flatMap((turn) => (turn.acquiredArtifacts ?? []).map((artifact) => artifact.versionId)),
    ]);
  }
}


export function setAttachmentStatus(
  elements: WorkspaceElements,
  message: string,
): void {
  elements.attachmentStatus.textContent = message;
  elements.attachmentStatus.dataset.visible = "true";
}


export function announceHiddenAttachmentStatus(
  elements: WorkspaceElements,
  message: string,
): void {
  elements.attachmentStatus.textContent = message;
  elements.attachmentStatus.dataset.visible = "false";
}
