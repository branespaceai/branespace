import { createUniqueId } from "solid-js";
import { createDialogController } from "@brane-uikit";
import "./domain-records.css";
import type { Disposable } from "../../composition/contracts";
import { ApiClientError } from "../../bridge/transport/apiClient";
import type {
  DomainRecord,
  DomainRecordDocument,
  DomainRecordOperations,
  DomainRecordPresentation,
  DomainRecordType,
  DomainRecordTypeCatalog,
  DomainRecordTypeReference,
} from "../../contracts/records/domainRecords";
import { setUiTooltip } from "../ui/tooltipOverlay";
import {
  documentFromForm,
  type DomainRecordReferenceOption,
  type DomainRecordReferenceOptions,
} from "./domainRecordFields";
import { renderField } from "./domainRecordFieldControls";
import {
  renderRecordDelete,
  renderRecordFailure,
  renderRecordFormActions,
  renderRecordLoading,
  renderRecordRead,
  setRecordActionBusy,
  type RecordDialogStatus,
} from "./domainRecordDialogContent";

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

/**
 * Host-owned renderer for inert, Core-cross-validated record presentations.
 * Plugin declarations contribute bounded text and control choices only; no
 * plugin executable, transport, credential, or raw capability enters here.
 */
export class DomainRecordPresentationHost implements Disposable {
  readonly #menu = document.createElement("details");
  readonly #menuSummary = document.createElement("summary");
  readonly #menuPanel = document.createElement("div");
  readonly #dialog = createDialogController({
    id: `domain-record-dialog-${createUniqueId()}`, class: "domain-record-dialog",
    title: "Record", closeLabel: "Close record dialog", size: "large", restoreFocus: false,
  });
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
  #contentDisposers: Array<() => void> = [];

  constructor(readonly options: DomainRecordPresentationHostOptions) {
    this.#menu.className = "domain-record-create-menu";
    this.#menu.hidden = true;
    this.#menuSummary.className = "domain-record-create-menu__summary";
    this.#menuSummary.textContent = "New record";
    setUiTooltip(this.#menuSummary, "Create a record from an installed module");
    this.#menuPanel.className = "domain-record-create-menu__panel";
    this.#menuPanel.setAttribute("role", "menu");
    this.#menu.append(this.#menuSummary, this.#menuPanel);

    this.#surface.className = "domain-record-dialog__surface";
    this.#dialog.body.append(this.#surface);
    options.toolbar.append(this.#menu);
    options.overlayOwner.append(this.#dialog.host);

    this.#dialog.events.addEventListener("close", () => {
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
    this.#dialog.dispose();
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
      control.className = "br-button domain-record-create-menu__item";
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
    this.#dialog.title.textContent = descriptor.title;
    this.#dialog.setDescription(descriptor.description);
    this.clearSurface();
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
    const update = presentation(recordType, "update");
    const remove = presentation(recordType, "delete");
    this.#contentDisposers.push(renderRecordRead(this.#surface, descriptor, record, {
      ...(update !== undefined && record.lifecycleState === "active" ? {
        edit: { label: update.title, run: () => {
          this.#view = { mode: "update", recordType, record };
          this.renderView();
        } },
      } : {}),
      ...(remove !== undefined && record.lifecycleState === "active" ? {
        remove: { label: remove.title, run: () => {
          this.#view = { mode: "delete", recordType, record };
          this.renderView();
        } },
      } : {}),
    }));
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
    const activeView = this.#view;
    this.#contentDisposers.push(renderRecordLoading(this.#surface, "Loading form options…"));
    void this.loadReferenceOptions(recordType).then((referenceOptions) => {
      if (this.#disposed || this.#view !== activeView) return;
      this.clearSurface();
      this.renderFormWithOptions(
        recordType,
        descriptor,
        mode,
        existing,
        referenceOptions,
      );
      this.focusFirstControl();
    }).catch(() => {
      if (this.#disposed || this.#view !== activeView) return;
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
      const mounted = renderField(
        recordType,
        field,
        existing?.document?.[field.name],
        referenceOptions.get(field.name) ?? [],
      );
      fields.append(mounted.element);
      this.#contentDisposers.push(mounted.dispose);
    }
    const actions = document.createElement("div");
    actions.className = "domain-record-form__actions";
    const { status, submit, dispose } = renderRecordFormActions(actions, descriptor.actionLabel ?? descriptor.title, () => {
      if (this.#pendingPresentation !== undefined) this.close();
      else if (existing === undefined) this.close();
      else {
        this.#view = { mode: "read", recordType, record: existing };
        this.renderView();
      }
    });
    this.#contentDisposers.push(dispose);
    form.append(fields, actions);
    const onSubmit = (event: SubmitEvent) => {
      event.preventDefault();
      void this.submitForm(form, status, submit, recordType, descriptor, mode, existing);
    };
    form.addEventListener("submit", onSubmit);
    this.#contentDisposers.push(() => form.removeEventListener("submit", onSubmit));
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
    status: RecordDialogStatus,
    submit: HTMLButtonElement,
    recordType: DomainRecordType,
    descriptor: DomainRecordPresentation,
    mode: "create" | "update",
    existing: DomainRecord | undefined,
  ): Promise<void> {
    if (submit.disabled || this.#disposed) return;
    const activeView = this.#view;
    const operations = this.options.operations();
    if (operations === undefined) {
      status.set("Command authority is unavailable.");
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
      status.set(error instanceof Error ? error.message : "Record values are invalid.");
      return;
    }
    const actionId = newActionId();
    if (actionId === undefined) {
      status.set("A secure action identity could not be created.");
      submit.disabled = true;
      return;
    }
    submit.disabled = true;
    setRecordActionBusy(submit, true);
    status.set(mode === "create" ? "Creating record…" : "Saving record…", "info");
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
        if (!this.#disposed) this.options.onRecordsChanged();
        if (this.#disposed || this.#view !== activeView) return;
        if (this.#pendingPresentation !== undefined) {
          this.settlePending("completed");
          this.close();
          return;
        }
        if (outcome.recordId === undefined) {
          status.set("Core completed the operation without a readable record identity.");
          return;
        }
        const current = await operations.readDomainRecord({
          declaringPluginId: recordType.declaringPluginId,
          recordTypeId: recordType.recordTypeId,
          declarationDigest: recordType.declarationDigest,
          recordId: outcome.recordId,
        });
        if (this.#disposed || this.#view !== activeView) return;
        this.#view = { mode: "read", recordType, record: current };
        this.renderView();
        return;
      }
      if (this.#disposed || this.#view !== activeView) return;
      if (outcome.resultState === "revision_conflict" && existing !== undefined) {
        if (this.#pendingPresentation !== undefined) {
          this.settlePending("conflict");
          this.close();
          return;
        }
        status.set("The record changed. Reloading the current revision for review…");
        await this.openRecord(recordType.recordTypeId, existing.recordId);
        return;
      }
      status.set(mutationMessage(outcome.resultState));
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
      if (this.#disposed || this.#view !== activeView) return;
      if (
        error instanceof ApiClientError &&
        error.kind === "http" &&
        error.status === 422
      ) {
        status.set("Core rejected these record values. Review the fields and try again.");
        submit.disabled = false;
        return;
      }
      status.set(`${OPERATION_FAILURE} Close this dialog and refresh before deciding what to do next.`);
      // The action stays disabled. A user may close and reconcile, but this
      // host never invents an automatic retry for an uncertain mutation.
      if (this.#pendingPresentation !== undefined) {
        this.settlePending("outcome_unknown");
        this.close();
      }
    } finally {
      setRecordActionBusy(submit, false);
    }
  }

  private renderDelete(
    recordType: DomainRecordType,
    descriptor: DomainRecordPresentation,
    record: DomainRecord,
  ): void {
    this.#contentDisposers.push(renderRecordDelete(this.#surface, {
      recordType, descriptor, record,
      cancel: () => {
        if (this.#pendingPresentation !== undefined) this.close();
        else {
          this.#view = { mode: "read", recordType, record };
          this.renderView();
        }
      },
      confirm: (status, button) => void this.submitTombstone(status, button, recordType, record),
    }));
  }

  private async submitTombstone(
    status: RecordDialogStatus,
    confirm: HTMLButtonElement,
    recordType: DomainRecordType,
    record: DomainRecord,
  ): Promise<void> {
    if (confirm.disabled || this.#disposed) return;
    const activeView = this.#view;
    const operations = this.options.operations();
    const actionId = newActionId();
    if (operations === undefined || actionId === undefined) {
      status.set("Command authority is unavailable.");
      confirm.disabled = true;
      return;
    }
    confirm.disabled = true;
    setRecordActionBusy(confirm, true);
    status.set("Removing record from active results…", "info");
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
        if (!this.#disposed) this.options.onRecordsChanged();
        if (this.#disposed || this.#view !== activeView) return;
        this.settlePending("completed");
        this.close();
        return;
      }
      if (this.#disposed || this.#view !== activeView) return;
      if (outcome.resultState === "revision_conflict") {
        if (this.#pendingPresentation !== undefined) {
          this.settlePending("conflict");
          this.close();
          return;
        }
        status.set("The record changed. Reloading the current revision for review…");
        await this.openRecord(recordType.recordTypeId, record.recordId);
        return;
      }
      status.set(mutationMessage(outcome.resultState));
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
      if (this.#disposed || this.#view !== activeView) return;
      status.set(`${OPERATION_FAILURE} Close this dialog and refresh before deciding what to do next.`);
      if (this.#pendingPresentation !== undefined) {
        this.settlePending("outcome_unknown");
        this.close();
      }
    } finally {
      setRecordActionBusy(confirm, false);
    }
  }

  private openLoading(message: string): void {
    this.#view = undefined;
    this.#dialog.title.textContent = "Record";
    this.#dialog.setDescription("");
    this.clearSurface();
    this.#contentDisposers.push(renderRecordLoading(this.#surface, message));
    this.showDialog();
  }

  private renderFailure(title: string, message: string): void {
    this.clearSurface();
    this.#view = undefined;
    this.#dialog.title.textContent = title;
    this.#dialog.setDescription("");
    this.#contentDisposers.push(renderRecordFailure(this.#surface, message, () => this.close()));
    this.showDialog();
  }

  private showDialog(): void {
    this.#dialog.show();
    this.focusFirstControl();
  }

  private focusFirstControl(): void {
    queueMicrotask(() => {
      if (this.#disposed || !this.#dialog.open) return;
      const initial = this.#surface.querySelector<HTMLElement>("[data-record-initial-focus]") ??
        [...this.#surface.querySelectorAll<HTMLElement>("input, textarea, select, button")]
        .find(control => control.tabIndex >= 0 && !control.matches(":disabled") &&
          !control.closest('[hidden], [aria-hidden="true"]'));
      initial?.focus();
    });
  }

  private clearSurface(): void {
    for (const dispose of this.#contentDisposers.splice(0).reverse()) dispose();
    this.#surface.replaceChildren();
  }

  private close(restoreFocus = true): void {
    this.#request?.abort();
    this.#request = undefined;
    this.#restoreFocusOnClose = restoreFocus;
    if (this.#dialog.open) this.#dialog.close();
    else this.finishClose(restoreFocus);
  }

  private finishClose(restoreFocus = true): void {
    this.settlePending("cancelled");
    this.#view = undefined;
    this.clearSurface();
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
