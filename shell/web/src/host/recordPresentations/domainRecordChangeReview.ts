import { createUniqueId } from "solid-js";
import { createDialogController } from "@brane-uikit";
import { ApiClientError } from "../../bridge/transport/apiClient";
import {
  serializeDocument,
  validateRecordDocument,
} from "../../bridge/records/domainRecordContractValidation";
import {
  DomainRecordAuthorityConflictError,
  type DomainRecord,
  type DomainRecordDocument,
  type DomainRecordOperations,
  type DomainRecordReadOptions,
  type DomainRecordType,
  type DomainRecordTypeReference,
} from "../../contracts/records/domainRecords";
import type { DomainRecordPresentationOutcome } from "./domainRecordPresentationHost";
import "./domain-records.css";
import "./domain-record-change-review.css";

export interface DomainRecordChangeReviewResult {
  readonly outcome: DomainRecordPresentationOutcome;
  readonly record?: DomainRecord;
}

export interface DomainRecordChangeReviewOptions {
  readonly overlayOwner: HTMLElement;
  readonly operations: DomainRecordOperations;
  readonly reference: DomainRecordTypeReference;
  /** The source-owned snapshot bound by the host, never a plugin-supplied target. */
  readonly record: DomainRecord;
  readonly expectedRevision: number;
  readonly expectedAuthority: NonNullable<DomainRecordReadOptions["expectedAuthority"]>;
  readonly document: DomainRecordDocument;
  readonly authorityLabel: string;
  /** Revalidates the host's renderer, subject, authority and disclosure grant. */
  readonly isCurrent: () => Promise<boolean>;
  readonly trigger?: HTMLElement;
  readonly signal?: AbortSignal;
  readonly onRecordsChanged?: () => void;
}

/**
 * A proposed document is a draft, not a write instruction. The trusted host
 * independently reads its bound subject and asks the user to review every
 * changed value before issuing the existing full-replacement CAS command.
 */
export async function reviewDomainRecordChange(
  options: DomainRecordChangeReviewOptions,
): Promise<DomainRecordChangeReviewResult> {
  if (options.signal?.aborted) return { outcome: "cancelled" };
  const request = new AbortController();
  const abortRead = () => request.abort();
  options.signal?.addEventListener("abort", abortRead, { once: true });
  let current: DomainRecord;
  let recordType: DomainRecordType;
  let proposed: DomainRecordDocument;
  try {
    if (!(await options.isCurrent())) return { outcome: "unavailable" };
    const catalog = await options.operations.listDomainRecordTypes({ signal: request.signal });
    const exactType = catalog.recordTypes.find((candidate) => sameType(candidate, options.reference));
    if (exactType === undefined) return { outcome: "unavailable" };
    recordType = exactType;
    proposed = serializeDocument(options.document);
    validateRecordDocument(proposed, recordType);
    current = await options.operations.readDomainRecord({
      ...options.reference,
      recordId: options.record.recordId,
      expectedAuthority: options.expectedAuthority,
      signal: request.signal,
    });
    if (options.signal?.aborted || request.signal.aborted) return { outcome: "cancelled" };
    if (!sameType(options.record, options.reference) || !sameType(current, options.reference) ||
      current.recordId !== options.record.recordId || current.lifecycleState !== "active" ||
      current.document === null) return { outcome: "unavailable" };
    if (!Number.isSafeInteger(options.expectedRevision) || options.expectedRevision < 1 ||
      current.revision !== options.expectedRevision || options.record.revision !== current.revision ||
      options.record.versionBraneId !== current.versionBraneId) return { outcome: "conflict" };
    if (!(await options.isCurrent())) return { outcome: "unavailable" };
    if (options.signal?.aborted) return { outcome: "cancelled" };
  } catch (error) {
    return { outcome: options.signal?.aborted ? "cancelled" :
      error instanceof DomainRecordAuthorityConflictError ? "conflict" : "unavailable" };
  } finally {
    options.signal?.removeEventListener("abort", abortRead);
  }
  const changes = changedFields(current.document, proposed);
  if (changes.length === 0) return { outcome: "cancelled" };
  return presentReview(options, recordType, current, proposed, changes);
}

function presentReview(
  options: DomainRecordChangeReviewOptions,
  recordType: DomainRecordType,
  current: DomainRecord,
  proposed: DomainRecordDocument,
  changes: readonly string[],
): Promise<DomainRecordChangeReviewResult> {
  const dialog = createDialogController({
    id: `domain-record-change-review-${createUniqueId()}`,
    title: "Review record changes",
    description: "Review the proposed changes before saving them to the record source.",
    class: "domain-record-dialog domain-record-change-review",
    closeLabel: "Close record change review",
    size: "large",
    dismissOnOutside: false,
    restoreFocus: false,
  });
  const surface = document.createElement("section");
  surface.className = "domain-record-dialog__surface";
  const identity = document.createElement("dl");
  identity.className = "domain-record-fields domain-record-fields--read";
  for (const [label, value] of [
    ["Source", options.authorityLabel],
    ["Plugin", current.declaringPluginId],
    ["Record type", current.recordTypeId],
    ["Record", current.label],
    ["Identity", current.recordId],
    ["Current revision", String(current.revision)],
  ]) {
    const row = document.createElement("div");
    const term = document.createElement("dt");
    const detail = document.createElement("dd");
    term.textContent = label ?? "";
    detail.textContent = value ?? "";
    row.append(term, detail);
    identity.append(row);
  }
  const table = renderChanges(recordType, current.document ?? {}, proposed, changes);
  const status = document.createElement("p");
  status.className = "domain-record-dialog__status";
  status.setAttribute("role", "status");
  status.setAttribute("aria-live", "polite");
  const actions = document.createElement("div");
  actions.className = "domain-record-dialog__actions";
  const cancel = action("Cancel");
  const save = action("Save changes");
  save.dataset.variant = "primary";
  actions.append(cancel, save);
  surface.append(identity, table, status, actions);
  dialog.body.append(surface);
  options.overlayOwner.append(dialog.host);

  return new Promise((resolve) => {
    let phase: "review" | "checking" | "dispatched" | "settled" = "review";
    let disposed = false;
    const dispose = () => {
      if (disposed) return;
      disposed = true;
      options.signal?.removeEventListener("abort", abortReview);
      dialog.dispose();
      if (options.trigger?.isConnected) options.trigger.focus();
    };
    const finish = (result: DomainRecordChangeReviewResult, message?: string) => {
      phase = "settled";
      options.signal?.removeEventListener("abort", abortReview);
      save.disabled = true;
      cancel.disabled = false;
      cancel.textContent = "Close";
      if (message === undefined) dispose();
      else status.textContent = message;
      resolve(result);
    };
    const abortReview = () => {
      if (phase === "review" || phase === "checking") finish({ outcome: "cancelled" });
    };
    dialog.events.addEventListener("close", () => {
      if (disposed) return;
      if (phase === "dispatched") {
        // A mounted iframe is not the owner of an already dispatched effect.
        // Keep its trusted pending state visible until the bridge resolves it.
        dialog.show();
      } else if (phase === "settled") dispose();
      else finish({ outcome: "cancelled" });
    });
    cancel.addEventListener("click", () => dialog.close());
    options.signal?.addEventListener("abort", abortReview, { once: true });
    save.addEventListener("click", () => { void submit(); });

    async function submit(): Promise<void> {
      if (phase !== "review") return;
      phase = "checking";
      save.disabled = true;
      status.textContent = "Checking the record source…";
      let stillCurrent = false;
      try { stillCurrent = await options.isCurrent(); } catch { /* Fail closed. */ }
      if (disposed || options.signal?.aborted) return;
      if (!stillCurrent) {
        finish({ outcome: "unavailable" }, "This component or record source changed. Reopen it before saving.");
        return;
      }
      const actionId = globalThis.crypto?.randomUUID?.();
      if (actionId === undefined) {
        finish({ outcome: "unavailable" }, "A secure action identity could not be created.");
        return;
      }
      phase = "dispatched";
      options.signal?.removeEventListener("abort", abortReview);
      cancel.disabled = true;
      status.textContent = "Saving record…";
      try {
        // Deliberately no iframe AbortSignal. The trusted bridge completes its
        // mutation/recovery inspection even if the renderer closes or expires.
        const result = await options.operations.replaceDomainRecord({
          ...options.reference,
          expectedAuthority: options.expectedAuthority,
          recordId: current.recordId,
          expectedRevision: current.revision,
          document: proposed,
          actionId,
        });
        if (result.resultState === "updated" ||
          (result.resultState === "duplicate_completed" && result.lifecycleState === "active")) {
          try { options.onRecordsChanged?.(); } catch { /* Notification cannot undo a completed write. */ }
          let record: DomainRecord | undefined;
          try {
            record = await options.operations.readDomainRecord({
              ...options.reference,
              expectedAuthority: options.expectedAuthority,
              recordId: current.recordId,
            });
            if (!sameType(record, options.reference) || record.recordId !== current.recordId) record = undefined;
          } catch { /* The confirmed write remains completed if refresh is unavailable. */ }
          finish({ outcome: "completed", ...(record === undefined ? {} : { record }) });
        } else if (result.resultState === "revision_conflict" || result.resultState === "idempotency_conflict") {
          finish({ outcome: "conflict" }, "The record changed. Your draft was not saved. Reload the current record before reviewing changes again.");
        } else if (result.resultState === "duplicate_in_progress") {
          unknown();
        } else {
          finish({ outcome: "unavailable" }, "The record source did not accept these changes. Reload the record before trying again.");
        }
      } catch (error) {
        if (error instanceof DomainRecordAuthorityConflictError) {
          finish({ outcome: "conflict" }, "The record source changed. Your draft was not saved. Reopen the current record before reviewing changes again.");
        } else if (error instanceof ApiClientError && error.kind === "http" && error.status === 422) {
          finish({ outcome: "unavailable" }, "The record source rejected these values. Review your draft before trying again.");
        } else unknown();
      }
    }

    function unknown(): void {
      finish({ outcome: "outcome_unknown" },
        "The save outcome could not be confirmed. Branespace did not retry it. Close this review and refresh the record before deciding what to do next.");
    }

    if (options.signal?.aborted) abortReview();
    else dialog.show();
  });
}

function renderChanges(
  recordType: DomainRecordType,
  before: DomainRecordDocument,
  after: DomainRecordDocument,
  changes: readonly string[],
): HTMLTableElement {
  const labels = new Map(recordType.presentations.find((item) => item.operation === "update")?.fields
    .map((field) => [field.name, field.label]));
  const table = document.createElement("table");
  table.className = "domain-record-change-review__changes";
  const caption = table.createCaption();
  caption.textContent = "Proposed changes";
  const head = table.createTHead().insertRow();
  for (const label of ["Field", "Current value", "Proposed value"]) {
    const header = document.createElement("th");
    header.scope = "col";
    header.textContent = label;
    head.append(header);
  }
  const body = table.createTBody();
  for (const key of changes) {
    const row = body.insertRow();
    const label = document.createElement("th");
    label.scope = "row";
    label.textContent = labels.get(key) ?? key;
    row.append(label);
    for (const value of [before[key], after[key]]) {
      row.insertCell().textContent = value === undefined ? "(not set)" : JSON.stringify(value, null, 2);
    }
  }
  return table;
}

function changedFields(before: DomainRecordDocument, after: DomainRecordDocument): string[] {
  return [...new Set([...Object.keys(before), ...Object.keys(after)])]
    .filter((key) => canonical(before[key]) !== canonical(after[key]));
}

function canonical(value: unknown): string | undefined {
  if (Array.isArray(value)) return `[${value.map(canonical).join(",")}]`;
  if (typeof value === "object" && value !== null) {
    return `{${Object.entries(value).sort(([a], [b]) => a.localeCompare(b))
      .map(([key, item]) => `${JSON.stringify(key)}:${canonical(item)}`).join(",")}}`;
  }
  return JSON.stringify(value);
}

function sameType(value: DomainRecordTypeReference, reference: DomainRecordTypeReference): boolean {
  return value.declaringPluginId === reference.declaringPluginId &&
    value.recordTypeId === reference.recordTypeId && value.declarationDigest === reference.declarationDigest;
}

function action(label: string): HTMLButtonElement {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "br-button domain-record-action";
  button.textContent = label;
  return button;
}
