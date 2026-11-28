import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import { ApiClientError } from "../../bridge/transport/apiClient";
import {
  DomainRecordMutationOutcomeUnknownError,
  type DomainRecord,
  type DomainRecordMutationResult,
  type DomainRecordOperations,
  type DomainRecordType,
  type DomainRecordTypeCatalog,
} from "../../contracts/records/domainRecords";
import { DomainRecordPresentationHost } from "./domainRecordPresentationHost";
import { bindUiTooltips } from "../ui/tooltipOverlay";

const ACTION_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const RETRY_ACTION_ID = "cccccccc-cccc-4ccc-8ccc-cccccccccccc";
const RECORD_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const ACCOUNT_ID = "dddddddd-dddd-4ddd-8ddd-dddddddddddd";
const originalShowModal = Object.getOwnPropertyDescriptor(
  HTMLDivElement.prototype,
  "showModal",
);
const originalClose = Object.getOwnPropertyDescriptor(
  HTMLDivElement.prototype,
  "close",
);

describe("host-owned domain-record presentations", () => {
  beforeEach(() => {
    document.body.replaceChildren();
    vi.stubGlobal("crypto", { randomUUID: () => ACTION_ID });
    vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
    vi.spyOn(window, "scrollTo").mockImplementation(() => {});
    Object.defineProperty(HTMLDivElement.prototype, "showModal", {
      configurable: true,
      value: function showModal(this: HTMLDivElement) {
        this.setAttribute("open", "");
      },
    });
    Object.defineProperty(HTMLDivElement.prototype, "close", {
      configurable: true,
      value: function close(this: HTMLDivElement) {
        this.removeAttribute("open");
        this.dispatchEvent(new Event("close"));
      },
    });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    restoreDescriptor(HTMLDivElement.prototype, "showModal", originalShowModal);
    restoreDescriptor(HTMLDivElement.prototype, "close", originalClose);
    document.body.replaceChildren();
  });

  test("lists only plugins with create actions and opens their submenus without catalog work", async () => {
    const type = recordType();
    const operations = operationsFixture({
      listDomainRecordTypes: vi.fn().mockResolvedValue({ schemaVersion: 1, recordTypes: [
        type,
        { ...type, declaringPluginId: "ai.example.other", recordTypeId: "other.record.v1" },
        { ...type, declaringPluginId: "ai.example.readonly", recordTypeId: "readonly.record.v1",
          presentations: type.presentations.filter(item => item.operation !== "create") },
      ] }),
    });
    const { host, toolbar } = mountedHost(operations);
    await host.refreshCatalog();
    const trigger = toolbar.querySelector<HTMLButtonElement>('[aria-label="New record"]')!;
    trigger.focus();
    pressKey(trigger, "ArrowDown");
    await waitFor(() => document.querySelector('[role="menuitem"]') !== null);
    const plugins = [...document.querySelectorAll<HTMLElement>('[role="menuitem"]')];
    expect(plugins.map(plugin => plugin.textContent)).toEqual(["Example records", "ai.example.other"]);
    pressKey(plugins[1]!, "ArrowRight");
    await waitFor(() => plugins[1]!.getAttribute("aria-expanded") === "true");
    expect(operations.listDomainRecordTypes).toHaveBeenCalledTimes(1);
    expect(operations.createDomainRecord).not.toHaveBeenCalled();
    host.dispose();
  });

  test.each(["hover", "focus"])("exposes the New record icon tooltip on %s", async interaction => {
    const { host, toolbar } = mountedHost(operationsFixture());
    const binding = bindUiTooltips(toolbar, { enterDelayMs: 0 });
    try {
      await host.refreshCatalog();
      const trigger = toolbar.querySelector<HTMLButtonElement>('[aria-label="New record"]')!;
      expect(trigger.querySelector("svg")).not.toBeNull();
      if (interaction === "focus") trigger.focus();
      else trigger.dispatchEvent(new MouseEvent("pointerover", { bubbles: true }));
      const tooltip = document.getElementById(binding.descriptionId)!;
      await waitFor(() => tooltip.getAttribute("aria-hidden") === "false");
      expect(tooltip.textContent).toBe("Create a record from an installed module");
      expect(trigger.getAttribute("aria-describedby")).toContain(binding.descriptionId);
    } finally {
      binding.dispose();
      host.dispose();
    }
  });

  test("renders an inert create component and sends only the typed intent", async () => {
    const created = mutation("created", 1, "active");
    const operations = operationsFixture({
      createDomainRecord: vi.fn().mockResolvedValue(created),
      readDomainRecord: vi.fn().mockResolvedValue(record()),
    });
    const { host, toolbar } = mountedHost(operations);
    await host.refreshCatalog();

    await chooseCreate(toolbar, "Create example");
    const dialog = document.querySelector<HTMLDivElement>(".domain-record-dialog");
    expect(dialog?.isConnected ?? false).toBe(true);
    expect(dialog?.textContent).toContain("Add one record.");
    expect(dialog?.querySelector('input[name="label"]')).not.toBeNull();
    expect(dialog?.querySelector('select[name="status"]')).not.toBeNull();
    expect(dialog?.querySelector('textarea[name="tags"]')).not.toBeNull();

    changeValue(input(dialog, "label"), "Created");
    changeValue(select(dialog, "status"), "open");
    changeValue(textarea(dialog, "tags"), "alpha\nbeta");
    submit(dialog);
    await waitFor(() => operations.createDomainRecord.mock.calls.length === 1);

    expect(operations.createDomainRecord).toHaveBeenCalledWith({
      declaringPluginId: "ai.example.records",
      recordTypeId: "example.record.v1",
      declarationDigest:
        "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      actionId: ACTION_ID,
      document: { label: "Created", status: "open", tags: ["alpha", "beta"] },
    });
    await waitFor(() => dialog?.textContent?.includes("Record details") === true);
    expect(dialog?.textContent).toContain("Record details");
    host.dispose();
  });

  test("keeps trusted one-shot recovery uncertainty out of the presentation result", async () => {
    const operations = operationsFixture({
      createDomainRecord: vi.fn().mockRejectedValue(
        new DomainRecordMutationOutcomeUnknownError(),
      ),
    });
    const { host } = mountedHost(operations);
    const outcome = host.presentCreate(reference());
    await waitFor(() =>
      document.querySelector<HTMLDivElement>(".domain-record-dialog")?.hasAttribute("data-expanded") === true
    );
    const dialog = document.querySelector<HTMLDivElement>(".domain-record-dialog");
    changeValue(input(dialog, "label"), "Uncertain");
    changeValue(select(dialog, "status"), "open");
    submit(dialog);

    await expect(outcome).resolves.toBe("outcome_unknown");
    expect(operations.createDomainRecord).toHaveBeenCalledTimes(1);
    expect(document.body.textContent).not.toContain("request_digest");
    expect(document.body.textContent).not.toContain("authority_scope_digest");
    host.dispose();
  });

  test.each(["keyboard", "pointer"] as const)("hands %s menu selection to the form and restores its persistent trigger on cancel", async interaction => {
    const operations = operationsFixture();
    const { host, toolbar } = mountedHost(operations);
    await host.refreshCatalog();
    await chooseCreate(toolbar, "Create example", interaction);
    const dialog = document.querySelector<HTMLDivElement>(".domain-record-dialog")!;
    await waitFor(() => document.activeElement === input(dialog, "label"));
    expect(document.querySelector('[role="menu"]')).toBeNull();
    expect(operations.createDomainRecord).not.toHaveBeenCalled();
    button(dialog, "Cancel").click();
    const trigger = toolbar.querySelector<HTMLButtonElement>('[aria-label="New record"]')!;
    await waitFor(() => document.activeElement === trigger);
    expect(trigger.getAttribute("aria-expanded")).toBe("false");
    host.dispose();
  });

  test("preserves unpresented JSON, fences revision, and requires tombstone confirmation", async () => {
    const current = record();
    const next = { ...current, revision: 8, label: "Revised", document: {
      ...current.document,
      label: "Revised",
    } } satisfies DomainRecord;
    const operations = operationsFixture({
      readDomainRecord: vi.fn()
        .mockResolvedValueOnce(current)
        .mockResolvedValueOnce(next),
      replaceDomainRecord: vi.fn().mockResolvedValue(
        mutation("updated", 8, "active"),
      ),
      tombstoneDomainRecord: vi.fn().mockResolvedValue(
        mutation("tombstoned", 9, "tombstoned"),
      ),
    });
    const changed = vi.fn();
    const { host } = mountedHost(operations, changed);
    await host.refreshCatalog();
    await host.openRecord("example.record.v1", RECORD_ID);
    const dialog = document.querySelector<HTMLDivElement>(".domain-record-dialog");

    button(dialog, "Update example").click();
    changeValue(input(dialog, "label"), "Revised");
    submit(dialog);
    await waitFor(() => operations.replaceDomainRecord.mock.calls.length === 1);
    expect(operations.replaceDomainRecord).toHaveBeenCalledWith(
      expect.objectContaining({
        recordId: RECORD_ID,
        expectedRevision: 7,
        document: expect.objectContaining({
          label: "Revised",
          opaque: { preserved: true },
        }),
      }),
    );

    await waitFor(() => dialog?.textContent?.includes("Revision 8") === true);
    button(dialog, "Remove example").click();
    expect(dialog?.textContent).toContain("logical removal from active results");
    button(dialog, "Remove record").click();
    await waitFor(() => operations.tombstoneDomainRecord.mock.calls.length === 1);
    expect(operations.tombstoneDomainRecord).toHaveBeenCalledWith(
      expect.objectContaining({ recordId: RECORD_ID, expectedRevision: 8 }),
    );
    expect(changed).toHaveBeenCalledTimes(2);
    expect(dialog?.isConnected ?? false).toBe(false);
    host.dispose();
  });

  test("keeps an uncertain mutation disabled and never retries it", async () => {
    const createDomainRecord = vi.fn().mockRejectedValue(new Error("503"));
    const operations = operationsFixture({ createDomainRecord });
    const { host, toolbar } = mountedHost(operations);
    await host.refreshCatalog();
    await chooseCreate(toolbar, "Create example");
    const dialog = document.querySelector<HTMLDivElement>(".domain-record-dialog");
    changeValue(input(dialog, "label"), "Uncertain");
    changeValue(select(dialog, "status"), "open");
    submit(dialog);
    await waitFor(() => dialog?.textContent?.includes("did not retry") === true);
    expect(createDomainRecord).toHaveBeenCalledTimes(1);
    expect(dialog?.querySelector<HTMLButtonElement>('button[type="submit"]')?.disabled)
      .toBe(true);
    host.dispose();
  });

  test("accepts only one submit while a record save is pending", async () => {
    const pending = deferredValue<DomainRecordMutationResult>();
    const operations = operationsFixture({
      createDomainRecord: vi.fn().mockReturnValue(pending.promise),
    });
    const { host, toolbar } = mountedHost(operations);
    await host.refreshCatalog();
    await chooseCreate(toolbar, "Create example");
    const dialog = document.querySelector<HTMLDivElement>(".domain-record-dialog");
    changeValue(input(dialog, "label"), "One record");
    changeValue(select(dialog, "status"), "open");
    submit(dialog);
    submit(dialog);
    expect(operations.createDomainRecord).toHaveBeenCalledTimes(1);
    expect(dialog?.querySelector<HTMLButtonElement>('button[type="submit"]')?.disabled).toBe(true);
    pending.resolve(mutation("created", 1, "active"));
    await waitFor(() => dialog?.textContent?.includes("Record details") === true);
    host.dispose();
  });

  test("reports a late save success without reopening a cancelled form", async () => {
    const pending = deferredValue<DomainRecordMutationResult>();
    const operations = operationsFixture({ createDomainRecord: vi.fn().mockReturnValue(pending.promise) });
    const changed = vi.fn();
    const { host, toolbar } = mountedHost(operations, changed);
    await host.refreshCatalog();
    await chooseCreate(toolbar, "Create example");
    const dialog = document.querySelector<HTMLDivElement>(".domain-record-dialog");
    changeValue(input(dialog, "label"), "Save once");
    changeValue(select(dialog, "status"), "open");
    submit(dialog);
    button(dialog, "Cancel").click();
    expect(dialog?.isConnected).toBe(false);

    pending.resolve(mutation("created", 1, "active"));
    await waitFor(() => changed.mock.calls.length === 1);
    expect(document.querySelector(".domain-record-dialog")).toBeNull();
    expect(operations.readDomainRecord).not.toHaveBeenCalled();
    expect(operations.createDomainRecord).toHaveBeenCalledTimes(1);
    host.dispose();
  });

  test("dismisses the field popup first and disposes open portals with the record dialog", async () => {
    const operations = operationsFixture();
    const { host } = mountedHost(operations);
    const pending = host.presentCreate(reference());
    await waitFor(() => document.querySelector('.domain-record-dialog button[aria-haspopup="listbox"]') !== null);
    const dialog = document.querySelector<HTMLDivElement>(".domain-record-dialog")!;
    const choice = dialog.querySelector<HTMLElement>('button[aria-haspopup="listbox"]')!;
    choice.focus();
    pressKey(choice, "ArrowDown");
    await waitFor(() => document.querySelector('[role="listbox"]') !== null);
    const popup = document.querySelector<HTMLElement>('[role="listbox"]')!;
    expect(popup.closest('[role="dialog"]')).toBe(dialog);
    pressKey(popup, "Escape");
    await waitFor(() => document.querySelector('[role="listbox"]') === null);
    expect(dialog.isConnected).toBe(true);
    await waitFor(() => document.activeElement === choice);

    pressKey(choice, "ArrowDown");
    await waitFor(() => document.querySelector('[role="listbox"]') !== null);
    host.dispose();
    await expect(pending).resolves.toBe("unavailable");
    expect(document.querySelector('[role="listbox"]')).toBeNull();
    expect(document.querySelector('.domain-record-dialog')).toBeNull();
    expect(operations.createDomainRecord).not.toHaveBeenCalled();
  });

  test("returns focus to the invoking record action after cancellation", async () => {
    const { host } = mountedHost(operationsFixture());
    const trigger = document.createElement("button");
    trigger.textContent = "Open create form";
    document.body.append(trigger);
    trigger.focus();
    const pending = host.presentCreate(reference(), trigger);
    await waitFor(() => document.querySelector('input[name="label"]') !== null);
    await waitFor(() => document.activeElement === input(document, "label"));
    button(document.querySelector(".domain-record-dialog"), "Cancel").click();
    await expect(pending).resolves.toBe("cancelled");
    await waitFor(() => document.activeElement === trigger);
    host.dispose();
  });

  test("keeps a proven validation rejection editable and uses a fresh action on retry", async () => {
    const randomUUID = vi.fn()
      .mockReturnValueOnce(ACTION_ID)
      .mockReturnValueOnce(RETRY_ACTION_ID);
    vi.stubGlobal("crypto", { randomUUID });
    const createDomainRecord = vi.fn()
      .mockRejectedValueOnce(
        new ApiClientError("Record values were rejected.", "http", 422),
      )
      .mockResolvedValueOnce({
        ...mutation("created", 1, "active"),
        actionId: RETRY_ACTION_ID,
      });
    const operations = operationsFixture({
      createDomainRecord,
      readDomainRecord: vi.fn().mockResolvedValue(record()),
    });
    const { host, toolbar } = mountedHost(operations);
    await host.refreshCatalog();
    await chooseCreate(toolbar, "Create example");
    const dialog = document.querySelector<HTMLDivElement>(".domain-record-dialog");
    changeValue(input(dialog, "label"), "Rejected first");
    changeValue(select(dialog, "status"), "open");

    submit(dialog);
    await waitFor(() => dialog?.textContent?.includes("Review the fields") === true);
    expect(dialog?.querySelector<HTMLButtonElement>('button[type="submit"]')?.disabled)
      .toBe(false);
    expect(createDomainRecord).toHaveBeenCalledTimes(1);

    changeValue(input(dialog, "label"), "Accepted second");
    submit(dialog);
    await waitFor(() => createDomainRecord.mock.calls.length === 2);
    expect(createDomainRecord.mock.calls.map(([options]) => options.actionId)).toEqual([
      ACTION_ID,
      RETRY_ACTION_ID,
    ]);
    await waitFor(() => dialog?.textContent?.includes("Record details") === true);
    host.dispose();
  });

  test("loads bounded reference choices and submits integer values exactly", async () => {
    const contactType = relationalContactType();
    const accountType = relationalAccountType();
    const operations = operationsFixture({
      listDomainRecordTypes: vi.fn().mockResolvedValue({
        schemaVersion: 1,
        recordTypes: [contactType, accountType],
      }),
      queryDomainRecords: vi.fn().mockResolvedValue({
        schemaVersion: 1,
        declaringPluginId: accountType.declaringPluginId,
        recordTypeId: accountType.recordTypeId,
        declarationDigest: accountType.declarationDigest,
        corpusRevision: 1,
        records: [{
          recordId: ACCOUNT_ID,
          revision: 1,
          lifecycleState: "active",
          label: "Analytical Engines Ltd",
          summary: "London",
          createdEventSequence: 1,
          createdAt: "2026-08-31T10:00:00Z",
          changedEventSequence: 1,
          changedAt: "2026-08-31T10:00:00Z",
        }],
      }),
      createDomainRecord: vi.fn().mockResolvedValue({
        schemaVersion: 1,
        declaringPluginId: contactType.declaringPluginId,
        recordTypeId: contactType.recordTypeId,
        declarationDigest: contactType.declarationDigest,
        actionId: ACTION_ID,
        resultState: "created",
        recordId: RECORD_ID,
        revision: 1,
        lifecycleState: "active",
        corpusRevision: 2,
        replayed: false,
      }),
      readDomainRecord: vi.fn().mockResolvedValue(relationalContact()),
    });
    const { host, toolbar } = mountedHost(operations);
    await host.refreshCatalog();

    await chooseCreate(toolbar, "Create contact");
    await waitFor(() => document.querySelector('select[name="account_id"]') !== null);
    const dialog = document.querySelector<HTMLDivElement>(".domain-record-dialog");
    changeValue(input(dialog, "name"), "Ada Lovelace");
    changeValue(select(dialog, "account_id"), ACCOUNT_ID);
    changeValue(input(dialog, "probability"), "75");
    submit(dialog);
    await waitFor(() => operations.createDomainRecord.mock.calls.length === 1);

    expect(operations.queryDomainRecords).toHaveBeenCalledWith(
      expect.objectContaining({ recordTypeId: "example.account.v1", limit: 50 }),
    );
    expect(operations.createDomainRecord).toHaveBeenCalledWith(
      expect.objectContaining({
        recordTypeId: "example.contact.v1",
        document: {
          name: "Ada Lovelace",
          account_id: ACCOUNT_ID,
          probability: 75,
        },
      }),
    );
    host.dispose();
  });

  test("awaitable presentations resolve cancellation, teardown, and abort without a hanging dialog", async () => {
    const operations = operationsFixture();
    const { host } = mountedHost(operations);
    const cancelled = host.presentCreate(reference());
    await waitFor(() => document.querySelector<HTMLDivElement>(".domain-record-dialog")?.hasAttribute("data-expanded") === true);
    document.querySelector<HTMLDivElement>(".domain-record-dialog")?.dispatchEvent(
      new KeyboardEvent("keydown", {key: "Escape", bubbles: true, cancelable: true}),
    );
    await expect(cancelled).resolves.toBe("cancelled");

    const unavailable = host.presentCreate(reference());
    await waitFor(() => document.querySelector<HTMLDivElement>(".domain-record-dialog")?.hasAttribute("data-expanded") === true);
    host.dispose();
    await expect(unavailable).resolves.toBe("unavailable");

    const deferred = deferredValue<DomainRecordTypeCatalog>();
    const abortOperations = operationsFixture({
      listDomainRecordTypes: vi.fn().mockReturnValue(deferred.promise),
    });
    const mounted = mountedHost(abortOperations);
    const controller = new AbortController();
    const aborted = mounted.host.presentCreate(reference(), undefined, controller.signal);
    controller.abort();
    deferred.resolve(catalog());
    await expect(aborted).resolves.toBe("unavailable");
    expect(document.querySelector<HTMLDivElement>(".domain-record-dialog")?.hasAttribute("data-expanded") ?? false).not.toBe(true);
    mounted.host.dispose();
  });

  test("aborts a pending read and maps tombstone not_found to unavailable", async () => {
    const readOperations = operationsFixture({
      readDomainRecord: vi.fn().mockImplementation((options: { signal?: AbortSignal }) =>
        new Promise((_resolve, reject) => {
          options.signal?.addEventListener("abort", () => reject(new Error("aborted")), {
            once: true,
          });
        })),
    });
    const first = mountedHost(readOperations);
    const controller = new AbortController();
    const pending = first.host.presentUpdate(
      reference(),
      RECORD_ID,
      undefined,
      controller.signal,
    );
    await waitFor(() => readOperations.readDomainRecord.mock.calls.length === 1);
    controller.abort();
    await expect(pending).resolves.toBe("unavailable");
    expect(document.querySelector<HTMLDivElement>(".domain-record-dialog")?.hasAttribute("data-expanded") ?? false).not.toBe(true);
    first.host.dispose();

    const tombstoneOperations = operationsFixture({
      tombstoneDomainRecord: vi.fn().mockResolvedValue(mutation("not_found", 7, "active")),
    });
    const second = mountedHost(tombstoneOperations);
    const outcome = second.host.presentDelete(reference(), RECORD_ID);
    await waitFor(() => [...document.querySelectorAll("button")].some(
      (candidate) => candidate.textContent === "Remove record",
    ));
    expect(document.body.textContent).toContain(`Identity${RECORD_ID}`);
    button(document, "Remove record").click();
    await expect(outcome).resolves.toBe("unavailable");
    second.host.dispose();
  });
});

function reference() {
  return {
    declaringPluginId: "ai.example.records",
    recordTypeId: "example.record.v1",
    declarationDigest:
      "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  } as const;
}

function deferredValue<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((complete) => {
    resolve = complete;
  });
  return { promise, resolve };
}

function mountedHost(
  operations: MockedOperations,
  onRecordsChanged = vi.fn(),
) {
  const toolbar = document.createElement("div");
  const owner = document.createElement("div");
  document.body.append(toolbar, owner);
  const host = new DomainRecordPresentationHost({
    toolbar,
    overlayOwner: owner,
    operations: () => operations as unknown as DomainRecordOperations,
    pluginName: id => id === "ai.example.records" ? "Example records" : undefined,
    onRecordsChanged,
  });
  return { host, toolbar };
}

type MockedOperations = {
  [Method in keyof DomainRecordOperations]: ReturnType<typeof vi.fn>;
};

function operationsFixture(
  overrides: Partial<MockedOperations> = {},
): MockedOperations {
  return {
    listDomainRecordTypes: vi.fn().mockResolvedValue(catalog()),
    queryDomainRecords: vi.fn(),
    readDomainRecord: vi.fn().mockResolvedValue(record()),
    createDomainRecord: vi.fn(),
    replaceDomainRecord: vi.fn(),
    tombstoneDomainRecord: vi.fn(),
    ...overrides,
  };
}

function catalog(): DomainRecordTypeCatalog {
  return { schemaVersion: 1, recordTypes: [recordType()] };
}

function recordType(): DomainRecordType {
  return {
    declaringPluginId: "ai.example.records",
    recordTypeId: "example.record.v1",
    declarationDigest:
      "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    stableBraneType: "example.record",
    versionBraneType: "example.record.version",
    hasVersionRelationType: "example.record.has_version",
    recordSchemaId: "example.record.schema.v1",
    references: [],
    fields: [
      { fieldId: "label", valueKind: "text", required: true, minLength: 1, maxLength: 160 },
      { fieldId: "tags", valueKind: "tags", required: false, minLength: 1, maxLength: 32, maxItems: 8 },
      {
        fieldId: "status",
        valueKind: "text",
        required: true,
        minLength: 1,
        maxLength: 16,
        enumValues: ["open", "closed"],
      },
    ],
    presentations: [
      {
        id: "example.create.v1",
        operation: "create",
        title: "Create example",
        description: "Add one record.",
        fields: [
          { name: "label", label: "Label", control: "text" },
          { name: "tags", label: "Tags", control: "tags" },
          { name: "status", label: "Status", control: "select" },
        ],
        actionLabel: "Create record",
      },
      {
        id: "example.read.v1",
        operation: "read",
        title: "Record details",
        description: "Inspect the current record.",
        fields: [
          { name: "label", label: "Label", control: "text" },
          { name: "status", label: "Status", control: "select" },
        ],
      },
      {
        id: "example.update.v1",
        operation: "update",
        title: "Update example",
        description: "Change this record.",
        fields: [
          { name: "label", label: "Label", control: "text" },
          { name: "tags", label: "Tags", control: "tags" },
          { name: "status", label: "Status", control: "select" },
        ],
        actionLabel: "Save record",
      },
      {
        id: "example.delete.v1",
        operation: "delete",
        title: "Remove example",
        description: "Remove this record from active use.",
        fields: [],
        actionLabel: "Remove record",
        confirmation: "Confirm this record removal.",
      },
    ],
  };
}

function relationalAccountType(): DomainRecordType {
  return {
    declaringPluginId: "ai.example.records",
    recordTypeId: "example.account.v1",
    declarationDigest:
      "sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    stableBraneType: "example.account",
    versionBraneType: "example.account.version",
    hasVersionRelationType: "example.account.has_version",
    recordSchemaId: "example.account.schema.v1",
    references: [],
    fields: [
      { fieldId: "name", valueKind: "text", required: true, minLength: 1, maxLength: 160 },
    ],
    presentations: [],
  };
}

function relationalContactType(): DomainRecordType {
  return {
    declaringPluginId: "ai.example.records",
    recordTypeId: "example.contact.v1",
    declarationDigest:
      "sha256:cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc",
    stableBraneType: "example.contact",
    versionBraneType: "example.contact.version",
    hasVersionRelationType: "example.contact.has_version",
    recordSchemaId: "example.contact.schema.v1",
    references: [{
      fieldId: "account_id",
      targetRecordTypeId: "example.account.v1",
      relationType: "example.contact.belongs_to_account",
    }],
    fields: [
      { fieldId: "name", valueKind: "text", required: true, minLength: 1, maxLength: 160 },
      {
        fieldId: "account_id",
        valueKind: "text",
        required: true,
        minLength: 36,
        maxLength: 36,
      },
      {
        fieldId: "probability",
        valueKind: "integer",
        required: true,
        minLength: 0,
        maxLength: 0,
        minimum: 0,
        maximum: 100,
      },
    ],
    presentations: [
      {
        id: "example.contact.create.v1",
        operation: "create",
        title: "Create contact",
        description: "Add one contact.",
        fields: [
          { name: "name", label: "Name", control: "text" },
          { name: "account_id", label: "Account", control: "record_reference" },
          { name: "probability", label: "Probability", control: "integer" },
        ],
        actionLabel: "Create contact",
      },
      {
        id: "example.contact.read.v1",
        operation: "read",
        title: "Contact",
        description: "Inspect one contact.",
        fields: [
          { name: "name", label: "Name", control: "text" },
          { name: "account_id", label: "Account", control: "record_reference" },
          { name: "probability", label: "Probability", control: "integer" },
        ],
      },
    ],
  };
}

function relationalContact(): DomainRecord {
  return {
    declaringPluginId: "ai.example.records",
    recordTypeId: "example.contact.v1",
    declarationDigest:
      "sha256:cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc",
    recordId: RECORD_ID,
    versionBraneId: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
    revision: 1,
    lifecycleState: "active",
    label: "Ada Lovelace",
    summary: "75",
    createdEventSequence: 2,
    createdAt: "2026-08-31T10:01:00Z",
    changedEventSequence: 2,
    changedAt: "2026-08-31T10:01:00Z",
    corpusRevision: 2,
    document: {
      name: "Ada Lovelace",
      account_id: ACCOUNT_ID,
      probability: 75,
    },
  };
}

function record(): DomainRecord {
  return {
    declaringPluginId: "ai.example.records",
    recordTypeId: "example.record.v1",
    declarationDigest:
      "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    recordId: RECORD_ID,
    versionBraneId: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
    revision: 7,
    lifecycleState: "active",
    label: "Example",
    summary: "open",
    createdEventSequence: 1,
    createdAt: "2026-08-29T10:00:00Z",
    changedEventSequence: 7,
    changedAt: "2026-08-29T11:00:00Z",
    corpusRevision: 7,
    document: {
      label: "Example",
      tags: ["alpha"],
      status: "open",
      opaque: { preserved: true },
    },
  };
}

function mutation(
  resultState: DomainRecordMutationResult["resultState"],
  revision: number,
  lifecycleState: "active" | "tombstoned",
): DomainRecordMutationResult {
  return {
    schemaVersion: 1,
    declaringPluginId: "ai.example.records",
    recordTypeId: "example.record.v1",
    declarationDigest:
      "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    actionId: ACTION_ID,
    resultState,
    recordId: RECORD_ID,
    revision,
    lifecycleState,
    corpusRevision: revision,
    replayed: false,
  };
}

function button(root: ParentNode | null, label: string): HTMLButtonElement {
  const candidate = [...(root?.querySelectorAll<HTMLButtonElement>("button") ?? [])]
    .find((item) => item.textContent === label);
  if (candidate === undefined) throw new Error(`Missing button ${label}.`);
  return candidate;
}

function input(root: ParentNode | null, name: string): HTMLInputElement {
  const candidate = root?.querySelector<HTMLInputElement>(`input[name="${name}"]`);
  if (candidate === null || candidate === undefined) throw new Error(`Missing input ${name}.`);
  return candidate;
}

function textarea(root: ParentNode | null, name: string): HTMLTextAreaElement {
  const candidate = root?.querySelector<HTMLTextAreaElement>(`textarea[name="${name}"]`);
  if (candidate === null || candidate === undefined) throw new Error(`Missing textarea ${name}.`);
  return candidate;
}

function select(root: ParentNode | null, name: string): HTMLSelectElement {
  const candidate = root?.querySelector<HTMLSelectElement>(`select[name="${name}"]`);
  if (candidate === null || candidate === undefined) throw new Error(`Missing select ${name}.`);
  return candidate;
}

function submit(root: ParentNode | null): void {
  const form = root?.querySelector<HTMLFormElement>("form");
  if (form === null || form === undefined) throw new Error("Missing form.");
  form.dispatchEvent(new SubmitEvent("submit", { bubbles: true, cancelable: true }));
}

function changeValue(
  control: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement,
  value: string,
): void {
  control.value = value;
  control.dispatchEvent(new Event("input", { bubbles: true }));
  control.dispatchEvent(new Event("change", { bubbles: true }));
}

async function chooseCreate(toolbar: HTMLElement, title: string, interaction: "keyboard" | "pointer" = "keyboard"): Promise<void> {
  const trigger = toolbar.querySelector<HTMLButtonElement>('[aria-label="New record"]')!;
  trigger.focus();
  pressKey(trigger, "ArrowDown");
  await waitFor(() => document.querySelector('[role="menuitem"]') !== null);
  const plugin = document.querySelector<HTMLElement>('[role="menuitem"]')!;
  expect(plugin.textContent).toBe("Example records");
  if (interaction === "pointer") plugin.click();
  else pressKey(plugin, "ArrowRight");
  await waitFor(() => plugin.getAttribute("aria-expanded") === "true");
  const item = [...document.querySelectorAll<HTMLElement>('[role="menuitem"]')]
    .find(candidate => candidate.textContent === title)!;
  expect(item).toBeDefined();
  if (interaction === "pointer") item.dispatchEvent(new MouseEvent("pointerup", { bubbles: true, button: 0 }));
  else pressKey(item, "Enter");
  await waitFor(() => document.querySelector('.domain-record-dialog input') !== null);
}

function pressKey(target: HTMLElement, key: string): void {
  target.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true }));
}

async function waitFor(predicate: () => boolean): Promise<void> {
  const deadline = Date.now() + 1_000;
  while (!predicate()) {
    if (Date.now() >= deadline) throw new Error("Timed out waiting for condition.");
    await new Promise((resolve) => setTimeout(resolve, 0));
  }
}

function restoreDescriptor(
  target: object,
  key: string,
  descriptor: PropertyDescriptor | undefined,
): void {
  if (descriptor === undefined) Reflect.deleteProperty(target, key);
  else Object.defineProperty(target, key, descriptor);
}
