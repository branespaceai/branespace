import type { Disposable } from "../../composition/contracts";
import { ApiClientError } from "../../bridge/apiClient";
import type {
  DomainRecord,
  DomainRecordControlKind,
  DomainRecordDocument,
  DomainRecordOperations,
  DomainRecordPresentation,
  DomainRecordPresentationField,
  DomainRecordType,
  DomainRecordTypeCatalog,
  DomainRecordTypeReference,
} from "../../contracts/domainRecords";
import { setUiTooltip } from "../../host/tooltipOverlay";

interface DomainRecordPresentationHostOptions {
  readonly toolbar: HTMLElement;
  readonly overlayOwner: HTMLElement;
  readonly operations: () => DomainRecordOperations | undefined;
  readonly onRecordsChanged: () => void;
}

export type DomainRecordPresentationOutcome =
  | "completed"
  | "cancelled"
  | "conflict"
  | "unavailable"
  | "outcome_unknown";

interface PendingPresentation {
  readonly resolve: (outcome: DomainRecordPresentationOutcome) => void;
  removeAbortListener?: () => void;
}

type DialogView =
  | { readonly mode: "create"; readonly recordType: DomainRecordType }
  | { readonly mode: "read"; readonly recordType: DomainRecordType; readonly record: DomainRecord }
  | { readonly mode: "update"; readonly recordType: DomainRecordType; readonly record: DomainRecord }
  | { readonly mode: "delete"; readonly recordType: DomainRecordType; readonly record: DomainRecord };

const OPERATION_FAILURE =
  "The operation outcome could not be confirmed. Branespace did not retry it automatically.";
const MAX_REFERENCE_OPTIONS = 200;

interface DomainRecordReferenceOption {
  readonly value: string;
  readonly label: string;
}

type DomainRecordReferenceOptions = ReadonlyMap<
  string,
  readonly DomainRecordReferenceOption[]
>;

/**
 * Host-owned renderer for inert, Core-cross-validated record presentations.
 * Plugin declarations contribute bounded text and control choices only; no
 * plugin executable, transport, credential, or raw capability enters here.
 */
export class DomainRecordPresentationHost implements Disposable {
  readonly #menu = document.createElement("details");
  readonly #menuSummary = document.createElement("summary");
  readonly #menuPanel = document.createElement("div");
  readonly #dialog = document.createElement("dialog");
  readonly #surface = document.createElement("section");
  readonly #abort = new AbortController();
  #catalog: DomainRecordTypeCatalog | undefined;
  #catalogSequence = 0;
  #request: AbortController | undefined;
  #trigger: HTMLElement | undefined;
  #view: DialogView | undefined;
  #restoreFocusOnClose = true;
  #pendingPresentation: PendingPresentation | undefined;
  #disposed = false;

  constructor(readonly options: DomainRecordPresentationHostOptions) {
    this.#menu.className = "domain-record-create-menu";
    this.#menu.hidden = true;
    this.#menuSummary.className = "domain-record-create-menu__summary";
    this.#menuSummary.textContent = "New record";
    setUiTooltip(this.#menuSummary, "Create a record from an installed module");
    this.#menuPanel.className = "domain-record-create-menu__panel";
    this.#menuPanel.setAttribute("role", "menu");
    this.#menu.append(this.#menuSummary, this.#menuPanel);

    this.#dialog.className = "domain-record-dialog";
    this.#dialog.setAttribute("aria-modal", "true");
    this.#surface.className = "domain-record-dialog__surface";
    this.#dialog.append(this.#surface);
    options.toolbar.append(this.#menu);
    options.overlayOwner.append(this.#dialog);

    this.#dialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      this.close();
    }, { signal: this.#abort.signal });
    this.#dialog.addEventListener("click", (event) => {
      if (event.target === this.#dialog) this.close();
    }, { signal: this.#abort.signal });
    this.#dialog.addEventListener("close", () => {
      const restoreFocus = this.#restoreFocusOnClose;
      this.#restoreFocusOnClose = true;
      this.finishClose(restoreFocus);
    }, {
      signal: this.#abort.signal,
    });
  }

  catalog(): DomainRecordTypeCatalog | undefined {
    return this.#catalog;
  }

  recordType(recordTypeId: string): DomainRecordType | undefined {
    return this.#catalog?.recordTypes.find(
      (candidate) => candidate.recordTypeId === recordTypeId,
    );
  }

  async refreshCatalog(): Promise<void> {
    const operations = this.options.operations();
    const sequence = ++this.#catalogSequence;
    if (operations === undefined || this.#disposed) {
      this.releaseCatalog();
      return;
    }
    const request = new AbortController();
    this.#request?.abort();
    this.#request = request;
    try {
      const catalog = await operations.listDomainRecordTypes({
        signal: request.signal,
      });
      if (
        this.#disposed ||
        request.signal.aborted ||
        sequence !== this.#catalogSequence ||
        operations !== this.options.operations()
      ) return;
      this.#catalog = catalog;
      this.renderCreateMenu();
      if (
        this.#view !== undefined &&
        this.recordType(this.#view.recordType.recordTypeId)?.declarationDigest !==
          this.#view.recordType.declarationDigest
      ) {
        this.close();
      }
    } catch {
      if (!request.signal.aborted && sequence === this.#catalogSequence) {
        this.releaseCatalog();
      }
    } finally {
      if (this.#request === request) this.#request = undefined;
    }
  }

  async openRecord(
    recordTypeId: string,
    recordId: string,
    trigger?: HTMLElement,
  ): Promise<boolean> {
    const recordType = this.recordType(recordTypeId);
    const operations = this.options.operations();
    if (
      recordType === undefined ||
      operations === undefined ||
      presentation(recordType, "read") === undefined
    ) return false;
    this.#trigger = trigger;
    this.openLoading("Loading record…");
    const request = new AbortController();
    this.#request?.abort();
    this.#request = request;
    try {
      const record = await operations.readDomainRecord({
        declaringPluginId: recordType.declaringPluginId,
        recordTypeId: recordType.recordTypeId,
        declarationDigest: recordType.declarationDigest,
        recordId,
        signal: request.signal,
      });
      if (
        this.#disposed ||
        request.signal.aborted ||
        operations !== this.options.operations() ||
        this.recordType(recordTypeId)?.declarationDigest !==
          recordType.declarationDigest
      ) {
        this.close();
        return false;
      }
      this.#view = { mode: "read", recordType, record };
      this.renderView();
      return true;
    } catch {
      if (!request.signal.aborted) {
        this.renderFailure(
          "Record unavailable",
          "The current record could not be read from Core.",
        );
      }
      return false;
    } finally {
      if (this.#request === request) this.#request = undefined;
    }
  }

  async presentCreate(
    reference: DomainRecordTypeReference,
    trigger?: HTMLElement,
    signal?: AbortSignal,
  ): Promise<DomainRecordPresentationOutcome> {
    if (this.#pendingPresentation !== undefined || signal?.aborted === true) {
      return "unavailable";
    }
    if (!(await this.prepareExactType(reference, "create"))) return "unavailable";
    if (isAborted(signal) || this.#disposed) return "unavailable";
    const recordType = this.recordType(reference.recordTypeId);
    if (recordType === undefined) return "unavailable";
    this.#trigger = trigger;
    return new Promise((resolve) => {
      this.replacePending({ resolve }, signal);
      if (this.#pendingPresentation === undefined) return;
      this.#view = { mode: "create", recordType };
      this.renderView();
    });
  }

  async presentUpdate(
    reference: DomainRecordTypeReference,
    recordId: string,
    trigger?: HTMLElement,
    signal?: AbortSignal,
  ): Promise<DomainRecordPresentationOutcome> {
    return this.presentExisting(reference, recordId, "update", trigger, signal);
  }

  async presentDelete(
    reference: DomainRecordTypeReference,
    recordId: string,
    trigger?: HTMLElement,
    signal?: AbortSignal,
  ): Promise<DomainRecordPresentationOutcome> {
    return this.presentExisting(reference, recordId, "delete", trigger, signal);
  }

  releaseCatalog(): void {
    this.#catalogSequence += 1;
    this.#request?.abort();
    this.#request = undefined;
    this.#catalog = undefined;
    this.#menu.hidden = true;
    this.#menu.open = false;
    this.#menuPanel.replaceChildren();
    this.settlePending("unavailable");
    this.close(false);
  }

  dispose(): void {
    if (this.#disposed) return;
    this.#disposed = true;
    this.releaseCatalog();
    this.#abort.abort();
    this.#menu.remove();
    this.#dialog.remove();
  }

  private renderCreateMenu(): void {
    this.#menuPanel.replaceChildren();
    const createTypes = (this.#catalog?.recordTypes ?? []).flatMap((recordType) => {
      const descriptor = presentation(recordType, "create");
      return descriptor === undefined ? [] : [{ recordType, descriptor }];
    });
    this.#menu.hidden = createTypes.length === 0;
    this.#menuSummary.textContent = createTypes.length === 1
      ? createTypes[0]?.descriptor.title ?? "New record"
      : "New record";
    for (const { recordType, descriptor } of createTypes) {
      const control = document.createElement("button");
      control.type = "button";
      control.className = "domain-record-create-menu__item";
      control.setAttribute("role", "menuitem");
      control.textContent = descriptor.title;
      control.addEventListener("click", () => {
        this.#menu.open = false;
        this.openCreate(recordType, control);
      }, { signal: this.#abort.signal });
      this.#menuPanel.append(control);
    }
  }

  private openCreate(recordType: DomainRecordType, trigger: HTMLElement): void {
    this.#trigger = trigger;
    this.#view = { mode: "create", recordType };
    this.renderView();
    this.showDialog();
  }

  private async prepareExactType(
    reference: DomainRecordTypeReference,
    operation: "create" | "update" | "delete",
  ): Promise<boolean> {
    await this.refreshCatalog();
    const recordType = this.recordType(reference.recordTypeId);
    return recordType !== undefined &&
      recordType.declaringPluginId === reference.declaringPluginId &&
      recordType.declarationDigest === reference.declarationDigest &&
      presentation(recordType, operation) !== undefined;
  }

  private async presentExisting(
    reference: DomainRecordTypeReference,
    recordId: string,
    mode: "update" | "delete",
    trigger?: HTMLElement,
    signal?: AbortSignal,
  ): Promise<DomainRecordPresentationOutcome> {
    if (this.#pendingPresentation !== undefined || signal?.aborted === true) {
      return "unavailable";
    }
    if (!(await this.prepareExactType(reference, mode))) return "unavailable";
    const recordType = this.recordType(reference.recordTypeId);
    const operations = this.options.operations();
    if (recordType === undefined || operations === undefined) return "unavailable";
    this.#trigger = trigger;
    this.openLoading("Loading current record…");
    const request = new AbortController();
    const abortRead = () => request.abort();
    signal?.addEventListener("abort", abortRead, { once: true });
    this.#request?.abort();
    this.#request = request;
    let record: DomainRecord;
    try {
      record = await operations.readDomainRecord({
        ...reference,
        recordId,
        signal: request.signal,
      });
    } catch {
      this.close(false);
      return "unavailable";
    } finally {
      signal?.removeEventListener("abort", abortRead);
      if (this.#request === request) this.#request = undefined;
    }
    if (
      this.#disposed ||
      request.signal.aborted ||
      isAborted(signal) ||
      record.lifecycleState !== "active" ||
      this.recordType(reference.recordTypeId)?.declarationDigest !==
        reference.declarationDigest
    ) {
      this.close();
      return "unavailable";
    }
    return new Promise((resolve) => {
      this.replacePending({ resolve }, signal);
      if (this.#pendingPresentation === undefined) return;
      this.#view = { mode, recordType, record };
      this.renderView();
    });
  }

  private replacePending(
    next: PendingPresentation,
    signal?: AbortSignal,
  ): void {
    this.settlePending("unavailable");
    this.#pendingPresentation = next;
    if (signal !== undefined) {
      const abort = () => {
        if (this.#pendingPresentation !== next) return;
        this.settlePending("unavailable");
        this.close(false);
      };
      next.removeAbortListener = () => signal.removeEventListener("abort", abort);
      signal.addEventListener("abort", abort, { once: true });
      if (signal.aborted) abort();
    }
  }

  private settlePending(outcome: DomainRecordPresentationOutcome): void {
    const pending = this.#pendingPresentation;
    this.#pendingPresentation = undefined;
    pending?.removeAbortListener?.();
    pending?.resolve(outcome);
  }

  private renderView(): void {
    const view = this.#view;
    if (view === undefined) return;
    const descriptor = presentation(view.recordType, view.mode);
    if (descriptor === undefined) {
      this.renderFailure(
        "Component unavailable",
        "This operation is not declared by the current activated module release.",
      );
      return;
    }
    this.#surface.replaceChildren(dialogHeader(descriptor, () => this.close()));
    if (view.mode === "read") {
      this.renderRead(view.recordType, descriptor, view.record);
    } else if (view.mode === "delete") {
      this.renderDelete(view.recordType, descriptor, view.record);
    } else {
      void this.renderForm(
        view.recordType,
        descriptor,
        view.mode,
        view.mode === "update" ? view.record : undefined,
      );
    }
    this.showDialog();
  }

  private renderRead(
    recordType: DomainRecordType,
    descriptor: DomainRecordPresentation,
    record: DomainRecord,
  ): void {
    const values = document.createElement("dl");
    values.className = "domain-record-fields domain-record-fields--read";
    for (const field of descriptor.fields) {
      const row = document.createElement("div");
      const term = document.createElement("dt");
      const detail = document.createElement("dd");
      term.textContent = field.label;
      detail.textContent = displayValue(record.document?.[field.name]);
      row.append(term, detail);
      values.append(row);
    }
    const metadata = document.createElement("p");
    metadata.className = "domain-record-dialog__metadata";
    metadata.textContent = `Revision ${record.revision} · Updated ${formatTime(record.changedAt)}`;
    const actions = actionBar();
    const update = presentation(recordType, "update");
    if (update !== undefined && record.lifecycleState === "active") {
      actions.append(actionButton(update.title, () => {
        this.#view = { mode: "update", recordType, record };
        this.renderView();
      }));
    }
    const remove = presentation(recordType, "delete");
    if (remove !== undefined && record.lifecycleState === "active") {
      actions.append(actionButton(remove.title, () => {
        this.#view = { mode: "delete", recordType, record };
        this.renderView();
      }, "danger"));
    }
    this.#surface.append(values, metadata, actions);
  }

  private renderForm(
    recordType: DomainRecordType,
    descriptor: DomainRecordPresentation,
    mode: "create" | "update",
    existing: DomainRecord | undefined,
  ): void {
    if (recordType.references.length === 0) {
      this.renderFormWithOptions(
        recordType,
        descriptor,
        mode,
        existing,
        new Map(),
      );
      return;
    }
    const loading = document.createElement("p");
    loading.className = "domain-record-loading";
    loading.setAttribute("role", "status");
    loading.textContent = "Loading form options…";
    this.#surface.append(loading);
    void this.loadReferenceOptions(recordType).then((referenceOptions) => {
      if (
        this.#disposed ||
        this.#view?.recordType.declarationDigest !== recordType.declarationDigest ||
        this.#view.mode !== mode
      ) return;
      loading.remove();
      this.renderFormWithOptions(
        recordType,
        descriptor,
        mode,
        existing,
        referenceOptions,
      );
    }).catch(() => {
      if (this.#view?.recordType.declarationDigest !== recordType.declarationDigest) return;
      this.renderFailure(
        "Form unavailable",
        "The current record-reference choices could not be read from Core.",
      );
    });
  }

  private renderFormWithOptions(
    recordType: DomainRecordType,
    descriptor: DomainRecordPresentation,
    mode: "create" | "update",
    existing: DomainRecord | undefined,
    referenceOptions: DomainRecordReferenceOptions,
  ): void {
    const form = document.createElement("form");
    form.className = "domain-record-form";
    const fields = document.createElement("div");
    fields.className = "domain-record-fields";
    for (const field of descriptor.fields) {
      fields.append(
        renderField(
          recordType,
          field,
          existing?.document?.[field.name],
          referenceOptions.get(field.name) ?? [],
        ),
      );
    }
    const status = document.createElement("p");
    status.className = "domain-record-dialog__status";
    status.setAttribute("aria-live", "polite");
    const actions = actionBar();
    const cancel = actionButton("Cancel", () => {
      if (this.#pendingPresentation !== undefined) this.close();
      else if (existing === undefined) this.close();
      else {
        this.#view = { mode: "read", recordType, record: existing };
        this.renderView();
      }
    });
    cancel.classList.add("domain-record-action--secondary");
    const submit = document.createElement("button");
    submit.type = "submit";
    submit.className = "domain-record-action domain-record-action--primary";
    submit.textContent = descriptor.actionLabel ?? descriptor.title;
    actions.append(cancel, submit);
    form.append(fields, status, actions);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      void this.submitForm(form, status, submit, recordType, descriptor, mode, existing);
    }, { signal: this.#abort.signal });
    this.#surface.append(form);
  }

  private async loadReferenceOptions(
    recordType: DomainRecordType,
  ): Promise<DomainRecordReferenceOptions> {
    const operations = this.options.operations();
    if (operations === undefined) throw new TypeError("Record authority is unavailable.");
    const result = new Map<string, readonly DomainRecordReferenceOption[]>();
    const byTarget = new Map<string, readonly DomainRecordReferenceOption[]>();
    for (const reference of recordType.references) {
      let options = byTarget.get(reference.targetRecordTypeId);
      if (options === undefined) {
        const target = this.recordType(reference.targetRecordTypeId);
        if (
          target === undefined ||
          target.declaringPluginId !== recordType.declaringPluginId
        ) throw new TypeError("Record reference target is unavailable.");
        const collected: DomainRecordReferenceOption[] = [];
        let cursor: string | undefined;
        do {
          const page = await operations.queryDomainRecords({
            declaringPluginId: target.declaringPluginId,
            recordTypeId: target.recordTypeId,
            declarationDigest: target.declarationDigest,
            limit: 50,
            ...(cursor === undefined ? {} : { cursor }),
          });
          collected.push(...page.records.map((record) => ({
            value: record.recordId,
            label: record.summary.length > 0
              ? `${record.label} — ${record.summary.replaceAll("\n", " · ")}`
              : record.label,
          })));
          cursor = page.nextCursor;
          if (collected.length >= MAX_REFERENCE_OPTIONS && cursor !== undefined) {
            throw new TypeError("Record reference choices exceed the bounded form limit.");
          }
        } while (cursor !== undefined);
        options = collected;
        byTarget.set(reference.targetRecordTypeId, options);
      }
      result.set(reference.fieldId, options);
    }
    return result;
  }

  private async submitForm(
    form: HTMLFormElement,
    status: HTMLElement,
    submit: HTMLButtonElement,
    recordType: DomainRecordType,
    descriptor: DomainRecordPresentation,
    mode: "create" | "update",
    existing: DomainRecord | undefined,
  ): Promise<void> {
    const operations = this.options.operations();
    if (operations === undefined) {
      status.textContent = "Command authority is unavailable.";
      submit.disabled = true;
      return;
    }
    let documentValue: DomainRecordDocument;
    try {
      documentValue = documentFromForm(
        form,
        recordType,
        descriptor,
        existing?.document ?? undefined,
      );
    } catch (error) {
      status.textContent = error instanceof Error ? error.message : "Record values are invalid.";
      return;
    }
    const actionId = newActionId();
    if (actionId === undefined) {
      status.textContent = "A secure action identity could not be created.";
      submit.disabled = true;
      return;
    }
    submit.disabled = true;
    status.textContent = mode === "create" ? "Creating record…" : "Saving record…";
    try {
      const outcome = mode === "create"
        ? await operations.createDomainRecord({
          declaringPluginId: recordType.declaringPluginId,
          recordTypeId: recordType.recordTypeId,
          declarationDigest: recordType.declarationDigest,
          actionId,
          document: documentValue,
        })
        : await operations.replaceDomainRecord({
          declaringPluginId: recordType.declaringPluginId,
          recordTypeId: recordType.recordTypeId,
          declarationDigest: recordType.declarationDigest,
          actionId,
          recordId: existing?.recordId ?? "",
          expectedRevision: existing?.revision ?? 0,
          document: documentValue,
        });
      if (
        outcome.resultState === "created" ||
        outcome.resultState === "updated" ||
        (outcome.resultState === "duplicate_completed" &&
          outcome.lifecycleState === "active")
      ) {
        this.options.onRecordsChanged();
        if (this.#pendingPresentation !== undefined) {
          this.settlePending("completed");
          this.close();
          return;
        }
        if (outcome.recordId === undefined) {
          status.textContent =
            "Core completed the operation without a readable record identity.";
          return;
        }
        const current = await operations.readDomainRecord({
          declaringPluginId: recordType.declaringPluginId,
          recordTypeId: recordType.recordTypeId,
          declarationDigest: recordType.declarationDigest,
          recordId: outcome.recordId,
        });
        this.#view = { mode: "read", recordType, record: current };
        this.renderView();
        return;
      }
      if (outcome.resultState === "revision_conflict" && existing !== undefined) {
        if (this.#pendingPresentation !== undefined) {
          this.settlePending("conflict");
          this.close();
          return;
        }
        status.textContent = "The record changed. Reloading the current revision for review…";
        await this.openRecord(recordType.recordTypeId, existing.recordId);
        return;
      }
      status.textContent = mutationMessage(outcome.resultState);
      if (this.#pendingPresentation !== undefined) {
        const presentOutcome = outcome.resultState === "idempotency_conflict"
          ? "conflict"
          : outcome.resultState === "duplicate_in_progress"
            ? "outcome_unknown"
            : "unavailable";
        this.settlePending(presentOutcome);
        this.close();
        return;
      }
      submit.disabled =
        outcome.resultState === "duplicate_in_progress" ||
        outcome.resultState === "duplicate_failed" ||
        outcome.resultState === "idempotency_conflict";
    } catch (error) {
      if (
        error instanceof ApiClientError &&
        error.kind === "http" &&
        error.status === 422
      ) {
        status.textContent =
          "Core rejected these record values. Review the fields and try again.";
        submit.disabled = false;
        return;
      }
      status.textContent = `${OPERATION_FAILURE} Close this dialog and refresh before deciding what to do next.`;
      // The action stays disabled. A user may close and reconcile, but this
      // host never invents an automatic retry for an uncertain mutation.
      if (this.#pendingPresentation !== undefined) {
        this.settlePending("outcome_unknown");
        this.close();
      }
    }
  }

  private renderDelete(
    recordType: DomainRecordType,
    descriptor: DomainRecordPresentation,
    record: DomainRecord,
  ): void {
    const warning = document.createElement("div");
    warning.className = "domain-record-confirmation";
    warning.setAttribute("role", "alert");
    const copy = document.createElement("p");
    copy.textContent = descriptor.confirmation ?? descriptor.description;
    const boundary = document.createElement("p");
    boundary.textContent =
      "This is a logical removal from active results. It does not claim physical erasure.";
    const identity = document.createElement("dl");
    identity.className = "domain-record-confirmation__identity";
    for (const [label, value] of [
      ["Record type", recordType.recordTypeId],
      ["Record", record.label],
      ["Identity", record.recordId],
      ["Current revision", String(record.revision)],
    ] as const) {
      const term = document.createElement("dt");
      const detail = document.createElement("dd");
      term.textContent = label;
      detail.textContent = value;
      identity.append(term, detail);
    }
    warning.append(copy, identity, boundary);
    const status = document.createElement("p");
    status.className = "domain-record-dialog__status";
    status.setAttribute("aria-live", "polite");
    const actions = actionBar();
    const cancel = actionButton("Cancel", () => {
      if (this.#pendingPresentation !== undefined) this.close();
      else {
        this.#view = { mode: "read", recordType, record };
        this.renderView();
      }
    });
    const confirm = actionButton(
      descriptor.actionLabel ?? descriptor.title,
      () => void this.submitTombstone(status, confirm, recordType, record),
      "danger",
    );
    actions.append(cancel, confirm);
    this.#surface.append(warning, status, actions);
  }

  private async submitTombstone(
    status: HTMLElement,
    confirm: HTMLButtonElement,
    recordType: DomainRecordType,
    record: DomainRecord,
  ): Promise<void> {
    const operations = this.options.operations();
    const actionId = newActionId();
    if (operations === undefined || actionId === undefined) {
      status.textContent = "Command authority is unavailable.";
      confirm.disabled = true;
      return;
    }
    confirm.disabled = true;
    status.textContent = "Removing record from active results…";
    try {
      const outcome = await operations.tombstoneDomainRecord({
        declaringPluginId: recordType.declaringPluginId,
        recordTypeId: recordType.recordTypeId,
        declarationDigest: recordType.declarationDigest,
        actionId,
        recordId: record.recordId,
        expectedRevision: record.revision,
      });
      if (
        outcome.resultState === "tombstoned" ||
        outcome.resultState === "already_tombstoned" ||
        (outcome.resultState === "duplicate_completed" &&
          outcome.lifecycleState === "tombstoned")
      ) {
        this.options.onRecordsChanged();
        this.settlePending("completed");
        this.close();
        return;
      }
      if (outcome.resultState === "revision_conflict") {
        if (this.#pendingPresentation !== undefined) {
          this.settlePending("conflict");
          this.close();
          return;
        }
        status.textContent = "The record changed. Reloading the current revision for review…";
        await this.openRecord(recordType.recordTypeId, record.recordId);
        return;
      }
      status.textContent = mutationMessage(outcome.resultState);
      if (this.#pendingPresentation !== undefined) {
        const presentOutcome = outcome.resultState === "idempotency_conflict"
          ? "conflict"
          : outcome.resultState === "duplicate_in_progress"
            ? "outcome_unknown"
            : "unavailable";
        this.settlePending(presentOutcome);
        this.close();
        return;
      }
      confirm.disabled =
        outcome.resultState === "duplicate_in_progress" ||
        outcome.resultState === "duplicate_failed" ||
        outcome.resultState === "idempotency_conflict";
    } catch {
      status.textContent = `${OPERATION_FAILURE} Close this dialog and refresh before deciding what to do next.`;
      if (this.#pendingPresentation !== undefined) {
        this.settlePending("outcome_unknown");
        this.close();
      }
    }
  }

  private openLoading(message: string): void {
    this.#view = undefined;
    this.#surface.replaceChildren();
    const loading = document.createElement("p");
    loading.className = "domain-record-loading";
    loading.setAttribute("role", "status");
    loading.textContent = message;
    this.#surface.append(loading);
    this.showDialog();
  }

  private renderFailure(title: string, message: string): void {
    this.#surface.replaceChildren();
    const heading = document.createElement("h2");
    heading.textContent = title;
    const copy = document.createElement("p");
    copy.textContent = message;
    const close = actionButton("Close", () => this.close());
    this.#surface.append(heading, copy, close);
    this.showDialog();
  }

  private showDialog(): void {
    if (!this.#dialog.open) {
      if (typeof this.#dialog.showModal === "function") this.#dialog.showModal();
      else this.#dialog.setAttribute("open", "");
    }
    queueMicrotask(() => {
      this.#surface.querySelector<HTMLElement>(
        "input, textarea, select, button",
      )?.focus();
    });
  }

  private close(restoreFocus = true): void {
    this.#request?.abort();
    this.#request = undefined;
    if (this.#dialog.open && typeof this.#dialog.close === "function") {
      this.#restoreFocusOnClose = restoreFocus;
      this.#dialog.close();
    } else {
      this.#dialog.removeAttribute("open");
      this.finishClose(restoreFocus);
    }
  }

  private finishClose(restoreFocus = true): void {
    this.settlePending("cancelled");
    this.#view = undefined;
    this.#surface.replaceChildren();
    const trigger = this.#trigger;
    this.#trigger = undefined;
    if (restoreFocus) queueMicrotask(() => trigger?.focus());
  }
}

function presentation(
  recordType: DomainRecordType,
  operation: "create" | "read" | "update" | "delete",
): DomainRecordPresentation | undefined {
  return recordType.presentations.find((candidate) => candidate.operation === operation);
}

function isAborted(signal: AbortSignal | undefined): boolean {
  return signal?.aborted === true;
}

function dialogHeader(
  descriptor: DomainRecordPresentation,
  onClose: () => void,
): HTMLElement {
  const header = document.createElement("header");
  header.className = "domain-record-dialog__header";
  const copy = document.createElement("div");
  const title = document.createElement("h2");
  title.textContent = descriptor.title;
  const description = document.createElement("p");
  description.textContent = descriptor.description;
  copy.append(title, description);
  const close = actionButton("Close", onClose);
  close.classList.add("domain-record-dialog__close");
  close.setAttribute("aria-label", "Close record dialog");
  close.textContent = "×";
  header.append(copy, close);
  return header;
}

function renderField(
  recordType: DomainRecordType,
  presentationField: DomainRecordPresentationField,
  value: unknown,
  referenceOptions: readonly DomainRecordReferenceOption[],
): HTMLElement {
  const schema = recordType.fields.find(
    (candidate) => candidate.fieldId === presentationField.name,
  );
  if (schema === undefined) throw new TypeError("Presentation field schema is unavailable.");
  const label = document.createElement("label");
  label.className = "domain-record-field";
  const caption = document.createElement("span");
  caption.textContent = presentationField.label;
  let control: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement;
  if (presentationField.control === "multiline_text" || presentationField.control === "tags") {
    control = document.createElement("textarea");
    if (presentationField.control === "tags") {
      control.rows = 3;
      control.value = Array.isArray(value)
        ? value.filter((item): item is string => typeof item === "string").join("\n")
        : "";
      control.setAttribute("aria-description", "Enter one value per line.");
    } else {
      control.rows = 5;
      control.value = typeof value === "string" ? value : "";
    }
  } else if (
    presentationField.control === "select" ||
    presentationField.control === "record_reference"
  ) {
    control = document.createElement("select");
    if (!schema.required) {
      const empty = document.createElement("option");
      empty.value = "";
      empty.textContent = "None";
      control.append(empty);
    }
    const options = presentationField.control === "record_reference"
      ? referenceOptions
      : (schema.enumValues ?? []).map((item) => ({ value: item, label: item }));
    for (const item of options) {
      const option = document.createElement("option");
      option.value = item.value;
      option.textContent = item.label;
      option.selected = item.value === value;
      control.append(option);
    }
  } else {
    control = document.createElement("input");
    if (presentationField.control === "integer") {
      control.type = "number";
      control.step = "1";
      control.min = String(schema.minimum ?? Number.MIN_SAFE_INTEGER);
      control.max = String(schema.maximum ?? Number.MAX_SAFE_INTEGER);
      control.value = typeof value === "number" ? String(value) : "";
    } else {
      control.type = inputType(presentationField.control);
      control.value = typeof value === "string" ? value : "";
    }
  }
  control.name = presentationField.name;
  control.required = schema.required;
  if (control instanceof HTMLInputElement || control instanceof HTMLTextAreaElement) {
    control.maxLength = schema.valueKind === "tags"
      ? Math.min(32_768, schema.maxLength * (schema.maxItems ?? 1))
      : schema.maxLength;
  }
  label.append(caption, control);
  if (presentationField.control === "tags") {
    const hint = document.createElement("small");
    hint.textContent = "One value per line";
    label.append(hint);
  }
  return label;
}

function documentFromForm(
  form: HTMLFormElement,
  recordType: DomainRecordType,
  descriptor: DomainRecordPresentation,
  existing: DomainRecordDocument | undefined,
): DomainRecordDocument {
  const result: Record<string, unknown> = { ...(existing ?? {}) };
  for (const field of descriptor.fields) {
    const schema = recordType.fields.find((candidate) => candidate.fieldId === field.name);
    const control = form.elements.namedItem(field.name);
    if (
      schema === undefined ||
      !(control instanceof HTMLInputElement ||
        control instanceof HTMLTextAreaElement ||
        control instanceof HTMLSelectElement)
    ) throw new TypeError("A declared record field is unavailable.");
    if (field.control === "tags") {
      const values = control.value
        .split(/\r?\n/u)
        .map((item) => item.trim())
        .filter((item) => item.length > 0);
      if (new Set(values).size !== values.length) {
        throw new TypeError(`${field.label} contains duplicate values.`);
      }
      if (values.length > (schema.maxItems ?? 0)) {
        throw new TypeError(`${field.label} contains too many values.`);
      }
      if (values.some((item) => [...item].length > schema.maxLength)) {
        throw new TypeError(`${field.label} contains a value that is too long.`);
      }
      result[field.name] = values;
    } else if (field.control === "integer") {
      if (!schema.required && control.value.length === 0) {
        delete result[field.name];
      } else {
        const integer = Number(control.value);
        if (
          !Number.isSafeInteger(integer) ||
          integer < (schema.minimum ?? Number.MIN_SAFE_INTEGER) ||
          integer > (schema.maximum ?? Number.MAX_SAFE_INTEGER)
        ) throw new TypeError(`${field.label} must be a whole number in range.`);
        result[field.name] = integer;
      }
    } else {
      if (!schema.required && control.value.length === 0) {
        delete result[field.name];
      } else {
        result[field.name] = control.value;
      }
    }
  }
  return result as DomainRecordDocument;
}

function displayValue(value: unknown): string {
  if (typeof value === "string") return value.length === 0 ? "—" : value;
  if (typeof value === "number" && Number.isSafeInteger(value)) return String(value);
  if (Array.isArray(value) && value.every((item) => typeof item === "string")) {
    return value.length === 0 ? "—" : value.join(", ");
  }
  return "—";
}

function inputType(control: DomainRecordControlKind): "text" | "email" | "tel" {
  return control === "email" ? "email" : control === "tel" ? "tel" : "text";
}

function actionBar(): HTMLElement {
  const actions = document.createElement("footer");
  actions.className = "domain-record-dialog__actions";
  return actions;
}

function actionButton(
  label: string,
  action: () => void,
  emphasis: "normal" | "danger" = "normal",
): HTMLButtonElement {
  const control = document.createElement("button");
  control.type = "button";
  control.className = emphasis === "danger"
    ? "domain-record-action domain-record-action--danger"
    : "domain-record-action";
  control.textContent = label;
  control.addEventListener("click", action);
  return control;
}

function mutationMessage(outcome: string): string {
  return outcome === "not_found"
    ? "The record no longer exists in active storage."
    : outcome === "already_tombstoned"
      ? "The record was already removed from active results."
      : "Core did not accept this record operation.";
}

function newActionId(): string | undefined {
  try {
    return globalThis.crypto?.randomUUID?.();
  } catch {
    return undefined;
  }
}

function formatTime(value: string): string {
  const date = new Date(value);
  return Number.isFinite(date.valueOf()) ? date.toLocaleString() : value;
}
