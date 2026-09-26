import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import {
  DomainRecordAuthorityConflictError,
  DomainRecordMutationOutcomeUnknownError,
  type DomainRecord,
  type DomainRecordMutationResult,
  type DomainRecordOperations,
  type DomainRecordType,
  type DomainRecordTypeReference,
} from "../../contracts/records/domainRecords";
import {
  reviewDomainRecordChange,
  type DomainRecordChangeReviewOptions,
} from "./domainRecordChangeReview";

const RECORD_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const ACTION_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const AUTHORITY = { modeId: "local", settingsRevision: null, scopeDigest: "sha256:authority" };
const reference: DomainRecordTypeReference = {
  declaringPluginId: "example.records",
  recordTypeId: "example.record.v1",
  declarationDigest: `sha256:${"a".repeat(64)}`,
};
const recordType: DomainRecordType = {
  ...reference,
  stableBraneType: "example.record",
  versionBraneType: "example.record.version",
  hasVersionRelationType: "example.has_version",
  recordSchemaId: "example.record.schema.v1",
  fields: [
    { fieldId: "name", valueKind: "text", required: true, minLength: 1, maxLength: 256 },
    { fieldId: "amount", valueKind: "integer", required: true, minLength: 0, maxLength: 0,
      minimum: 0, maximum: 10000 },
  ],
  references: [],
  presentations: [{
    id: "example.update", operation: "update", title: "Update record", description: "Edit record values.",
    fields: [{ name: "name", label: "Name", control: "text" },
      { name: "amount", label: "Amount", control: "integer" }],
  }],
};

describe("trusted record draft review", () => {
  beforeEach(() => {
    document.body.replaceChildren();
    vi.stubGlobal("crypto", { randomUUID: () => ACTION_ID });
    vi.spyOn(window, "scrollTo").mockImplementation(() => {});
  });

  afterEach(() => {
    document.querySelector<HTMLButtonElement>('[aria-label="Close record change review"]')?.click();
    document.body.replaceChildren();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  test("refuses a stale source snapshot before displaying a review", async () => {
    const operations = fixture();
    operations.readDomainRecord.mockResolvedValue({ ...record(), revision: 8, versionBraneId: "version-8" });
    await expect(reviewDomainRecordChange(options(operations))).resolves.toEqual({ outcome: "conflict" });
    expect(operations.readDomainRecord).toHaveBeenCalledWith(expect.objectContaining({
      ...reference, recordId: RECORD_ID, expectedAuthority: AUTHORITY,
    }));
    expect(document.querySelector(".domain-record-change-review")).toBeNull();
    expect(operations.replaceDomainRecord).not.toHaveBeenCalled();
  });

  test("reviews literal values and the trusted source, then saves the entire draft with CAS", async () => {
    const operations = fixture();
    const draft = { ...record().document, name: '<img src=x onerror="alert(1)">', amount: 400 };
    const updated = { ...record(), document: draft, revision: 8, versionBraneId: "version-8" };
    operations.readDomainRecord.mockResolvedValueOnce(record()).mockResolvedValueOnce(updated);
    const changed = vi.fn();
    const result = reviewDomainRecordChange(options(operations, { document: draft, onRecordsChanged: changed }));
    await reviewReady();

    const dialog = document.querySelector(".domain-record-change-review")!;
    expect(dialog.textContent).toContain("Local test source");
    expect(dialog.textContent).toContain(reference.declaringPluginId);
    expect(dialog.textContent).toContain(RECORD_ID);
    expect(dialog.textContent).toContain(JSON.stringify(draft.name));
    expect(dialog.querySelector("img")).toBeNull();
    expect(dialog.querySelectorAll("tbody tr")).toHaveLength(2);
    expect(operations.replaceDomainRecord).not.toHaveBeenCalled();
    button("Save changes").click();

    await expect(result).resolves.toEqual({ outcome: "completed", record: updated });
    expect(operations.replaceDomainRecord).toHaveBeenCalledExactlyOnceWith({
      ...reference, expectedAuthority: AUTHORITY,
      recordId: RECORD_ID, expectedRevision: 7, actionId: ACTION_ID, document: draft,
    });
    expect(changed).toHaveBeenCalledTimes(1);
    expect(document.querySelector(".domain-record-change-review")).toBeNull();
  });

  test("rejects declared invalid values before asking the user to save", async () => {
    const operations = fixture();
    await expect(reviewDomainRecordChange(options(operations, {
      document: { name: "Example", amount: -1 },
    }))).resolves.toEqual({ outcome: "unavailable" });
    expect(operations.replaceDomainRecord).not.toHaveBeenCalled();
    expect(document.querySelector(".domain-record-change-review")).toBeNull();
  });

  test("reviews custom-only records without requiring inert form declarations", async () => {
    const operations = fixture();
    operations.listDomainRecordTypes.mockResolvedValue({
      schemaVersion: 1, recordTypes: [{ ...recordType, fields: [], presentations: [] }],
    });
    const result = reviewDomainRecordChange(options(operations, {
      document: { ...record().document, opaque: { preserved: false, custom: [1, 2] } },
    }));
    await reviewReady();
    expect(document.querySelector("tbody th")?.textContent).toBe("opaque");
    button("Save changes").click();
    await expect(result).resolves.toMatchObject({ outcome: "completed" });
    expect(operations.replaceDomainRecord).toHaveBeenCalledWith(expect.objectContaining({
      document: { ...record().document, opaque: { preserved: false, custom: [1, 2] } },
    }));
  });

  test("preserves special JSON member names as reviewed data", async () => {
    const operations = fixture();
    const opaque = JSON.parse('{"__proto__":{"marker":"literal"},"constructor":"value"}');
    const result = reviewDomainRecordChange(options(operations, {
      document: { ...record().document, opaque },
    }));
    await reviewReady();
    expect(document.body.textContent).toContain('"__proto__"');
    button("Save changes").click();
    await expect(result).resolves.toMatchObject({ outcome: "completed" });
    const saved = operations.replaceDomainRecord.mock.calls[0]?.[0].document.opaque;
    expect(JSON.stringify(saved)).toBe(JSON.stringify(opaque));
    expect(Object.getPrototypeOf(saved)).toBe(Object.prototype);
    expect(Object.hasOwn(saved as object, "__proto__")).toBe(true);
  });

  test("cancels without an effect when its renderer closes before dispatch", async () => {
    const operations = fixture();
    const abort = new AbortController();
    const result = reviewDomainRecordChange(options(operations, { signal: abort.signal }));
    await reviewReady();
    abort.abort();
    await expect(result).resolves.toEqual({ outcome: "cancelled" });
    expect(operations.replaceDomainRecord).not.toHaveBeenCalled();
    expect(document.querySelector(".domain-record-change-review")).toBeNull();
  });

  test("cancels during the final binding check without dispatching later", async () => {
    const operations = fixture();
    const abort = new AbortController();
    const check = deferred<boolean>();
    const isCurrent = vi.fn().mockResolvedValueOnce(true).mockResolvedValueOnce(true)
      .mockReturnValueOnce(check.promise);
    const result = reviewDomainRecordChange(options(operations, { signal: abort.signal, isCurrent }));
    await reviewReady();
    button("Save changes").click();
    await vi.waitFor(() => expect(isCurrent).toHaveBeenCalledTimes(3));
    abort.abort();
    check.resolve(true);
    await expect(result).resolves.toEqual({ outcome: "cancelled" });
    expect(operations.replaceDomainRecord).not.toHaveBeenCalled();
  });

  test("owns a dispatched save across renderer abort and host close attempts", async () => {
    const pending = deferred<DomainRecordMutationResult>();
    const operations = fixture();
    operations.replaceDomainRecord.mockReturnValue(pending.promise);
    const abort = new AbortController();
    const changed = vi.fn();
    const result = reviewDomainRecordChange(options(operations, { signal: abort.signal, onRecordsChanged: changed }));
    let settled = false;
    void result.then(() => { settled = true; });
    await reviewReady();
    button("Save changes").click();
    await vi.waitFor(() => expect(operations.replaceDomainRecord).toHaveBeenCalledTimes(1));
    abort.abort();
    document.querySelector<HTMLButtonElement>('[aria-label="Close record change review"]')!.click();
    await Promise.resolve();
    expect(settled).toBe(false);
    expect(document.querySelector(".domain-record-change-review")?.hasAttribute("data-expanded")).toBe(true);
    expect(operations.replaceDomainRecord.mock.calls[0]?.[0]).not.toHaveProperty("signal");
    pending.resolve(mutation("updated"));
    await expect(result).resolves.toMatchObject({ outcome: "completed" });
    expect(changed).toHaveBeenCalledTimes(1);
  });

  test("retains explicit uncertainty in trusted UI and never retries", async () => {
    const operations = fixture();
    operations.replaceDomainRecord.mockRejectedValue(new DomainRecordMutationOutcomeUnknownError());
    const result = reviewDomainRecordChange(options(operations));
    await reviewReady();
    button("Save changes").click();
    await expect(result).resolves.toEqual({ outcome: "outcome_unknown" });
    expect(document.body.textContent).toContain("did not retry");
    expect(button("Save changes").disabled).toBe(true);
    button("Save changes").click();
    expect(operations.replaceDomainRecord).toHaveBeenCalledTimes(1);
    button("Close").click();
    expect(document.querySelector(".domain-record-change-review")).toBeNull();
  });

  test("reports a compare-and-swap race without overwriting the newer source", async () => {
    const operations = fixture();
    operations.replaceDomainRecord.mockResolvedValue(mutation("revision_conflict"));
    const changed = vi.fn();
    const result = reviewDomainRecordChange(options(operations, { onRecordsChanged: changed }));
    await reviewReady();
    button("Save changes").click();
    await expect(result).resolves.toEqual({ outcome: "conflict" });
    expect(document.body.textContent).toContain("Your draft was not saved");
    expect(operations.replaceDomainRecord).toHaveBeenCalledTimes(1);
    expect(changed).not.toHaveBeenCalled();
    button("Close").click();
  });

  test("reports a proven authority refusal as a conflict instead of an unknown effect", async () => {
    const operations = fixture();
    operations.replaceDomainRecord.mockRejectedValue(new DomainRecordAuthorityConflictError());
    const changed = vi.fn();
    const result = reviewDomainRecordChange(options(operations, { onRecordsChanged: changed }));
    await reviewReady();
    button("Save changes").click();
    await expect(result).resolves.toEqual({ outcome: "conflict" });
    expect(document.body.textContent).toContain("The record source changed. Your draft was not saved.");
    expect(document.body.textContent).not.toContain("could not be confirmed");
    expect(operations.replaceDomainRecord).toHaveBeenCalledTimes(1);
    expect(changed).not.toHaveBeenCalled();
    expect(button("Save changes").disabled).toBe(true);
    button("Close").click();
  });

  test("refuses a revoked binding at the final Save boundary", async () => {
    const operations = fixture();
    const isCurrent = vi.fn().mockResolvedValueOnce(true).mockResolvedValueOnce(true).mockResolvedValueOnce(false);
    const result = reviewDomainRecordChange(options(operations, { isCurrent }));
    await reviewReady();
    button("Save changes").click();
    await expect(result).resolves.toEqual({ outcome: "unavailable" });
    expect(operations.replaceDomainRecord).not.toHaveBeenCalled();
    button("Close").click();
  });
});

function record(): DomainRecord {
  return {
    ...reference, recordId: RECORD_ID, versionBraneId: "version-7", revision: 7,
    lifecycleState: "active", label: "Example", summary: "A test record",
    createdEventSequence: 1, createdAt: "2026-09-25T08:00:00Z",
    changedEventSequence: 7, changedAt: "2026-09-25T09:00:00Z", corpusRevision: 7,
    document: { name: "Example", amount: 200, opaque: { preserved: true } },
  };
}

function mutation(resultState: DomainRecordMutationResult["resultState"]): DomainRecordMutationResult {
  return {
    ...reference, schemaVersion: 1, actionId: ACTION_ID, resultState, recordId: RECORD_ID,
    revision: 8, lifecycleState: "active", corpusRevision: 8, replayed: false,
  };
}

function fixture() {
  return {
    listDomainRecordTypes: vi.fn<DomainRecordOperations["listDomainRecordTypes"]>()
      .mockResolvedValue({ schemaVersion: 1, recordTypes: [recordType] }),
    readDomainRecord: vi.fn<DomainRecordOperations["readDomainRecord"]>().mockResolvedValue(record()),
    replaceDomainRecord: vi.fn<DomainRecordOperations["replaceDomainRecord"]>().mockResolvedValue(mutation("updated")),
    createDomainRecord: vi.fn<DomainRecordOperations["createDomainRecord"]>(),
    queryDomainRecords: vi.fn<DomainRecordOperations["queryDomainRecords"]>(),
    tombstoneDomainRecord: vi.fn<DomainRecordOperations["tombstoneDomainRecord"]>(),
  } satisfies DomainRecordOperations;
}

function options(
  operations: DomainRecordOperations,
  overrides: Partial<DomainRecordChangeReviewOptions> = {},
): DomainRecordChangeReviewOptions {
  return {
    overlayOwner: document.body, operations, reference, record: record(), expectedRevision: 7,
    expectedAuthority: AUTHORITY, document: { ...record().document, amount: 400 },
    authorityLabel: "Local test source", isCurrent: async () => true, ...overrides,
  };
}

async function reviewReady(): Promise<void> {
  await vi.waitFor(() => expect(document.querySelector(".domain-record-change-review")?.hasAttribute("data-expanded")).toBe(true));
}

function button(text: string): HTMLButtonElement {
  const button = [...document.querySelectorAll<HTMLButtonElement>(".domain-record-change-review button")]
    .find((candidate) => candidate.textContent === text);
  if (button === undefined) throw new Error(`Missing button: ${text}`);
  return button;
}

function deferred<T>(): { promise: Promise<T>; resolve: (value: T) => void } {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((complete) => { resolve = complete; });
  return { promise, resolve };
}
