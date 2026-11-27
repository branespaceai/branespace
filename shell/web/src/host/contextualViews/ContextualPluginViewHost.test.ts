import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { PluginViewTypeDescriptor } from "../../contracts/plugins/pluginViews";
import type { DomainRecord } from "../../contracts/records/domainRecords";
import type { DomainRecordAuthority } from "../../contracts/records/domainRecordAuthorities";
import type { SandboxedPluginViewOptions } from "../pluginViews/sandboxedPluginView";
import { ContextualPluginViewHost } from "./ContextualPluginViewHost";

const captured = vi.hoisted(() => ({ controllers: [] as { options: SandboxedPluginViewOptions; dispose: ReturnType<typeof vi.fn> }[] }));
vi.mock("../pluginViews/sandboxedPluginView", () => ({
  SandboxedPluginViewController: class {
    dispose = vi.fn();
    constructor(readonly options: SandboxedPluginViewOptions) { captured.controllers.push(this); }
    async mount(container: HTMLElement) { container.append(document.createElement("iframe")); }
  },
}));
vi.mock("../recordPresentations/domainRecordChangeReview", () => ({ reviewDomainRecordChange: vi.fn() }));
import { reviewDomainRecordChange } from "../recordPresentations/domainRecordChangeReview";

const digest = (letter: string) => `sha256:${letter.repeat(64)}`;
const reference = { declaringPluginId: "example.app", recordTypeId: "example.record.v1", declarationDigest: digest("a") };
const view: PluginViewTypeDescriptor = {
  declaringPluginId: reference.declaringPluginId, pluginName: "Example", pluginVersion: "1.0.0",
  viewTypeId: "example.context.v1", title: "Record workspace", description: "Example contextual view",
  declarationDigest: digest("b"), manifestDigest: digest("c"), runtimeArtifactRevision: digest("d"), activationLifecycleRevision: 1,
  assets: [], recordAccess: [{ recordTypeId: reference.recordTypeId, declarationDigest: reference.declarationDigest, operations: ["read", "propose_update"] }],
  bridgeVersion: 3, placement: "contextual", subjectAccess: [{ kind: "domain_record", recordTypeId: reference.recordTypeId, declarationDigest: reference.declarationDigest }],
};
const authority: DomainRecordAuthority = {
  pluginId: reference.declaringPluginId, pluginVersion: view.pluginVersion, manifestDigest: view.manifestDigest,
  settingsRevision: null, selectedModeId: "local", authorityScopeDigest: digest("e"), recordTypeIds: [reference.recordTypeId], disclosureCodes: [],
  modes: [{ modeId: "local", kind: "core_local", selected: true, ready: true, blockerCodes: [] }],
};
function record(recordId = "record-1"): DomainRecord {
  return { ...reference, recordId, versionBraneId: `version-${recordId}`, revision: 1, lifecycleState: "active", label: recordId,
    summary: "Example", createdEventSequence: 1, createdAt: "2026-09-25T10:00:00Z", changedEventSequence: 1, changedAt: "2026-09-25T10:00:00Z", corpusRevision: 1, document: { title: "Before" } };
}
function setup() {
  let selectedAuthority = authority;
  let currentViews: readonly PluginViewTypeDescriptor[] = [view];
  let currentRecord = record();
  const pluginViews = { listPluginViewTypes: vi.fn(async () => ({ schemaVersion: 1 as const, viewTypes: currentViews })), readPluginViewAsset: vi.fn() };
  const domainRecords = { listDomainRecordTypes: vi.fn(), queryDomainRecords: vi.fn(), createDomainRecord: vi.fn(), replaceDomainRecord: vi.fn(), tombstoneDomainRecord: vi.fn(),
    readDomainRecord: vi.fn(async ({ recordId }: { recordId: string }) => ({ ...currentRecord, recordId, versionBraneId: `version-${recordId}` })) };
  const authorities = { listDomainRecordAuthorities: vi.fn(), selectExternalDomainRecordAuthority: vi.fn(), selectLocalDomainRecordAuthority: vi.fn(),
    inspectDomainRecordAuthority: vi.fn(async () => selectedAuthority) };
  const owner = document.createElement("div");
  const contextualOwner = document.createElement("section");
  owner.append(contextualOwner);
  document.body.append(owner);
  const host = new ContextualPluginViewHost({ overlayOwner: owner, contextualOwner,
    pluginViews: () => pluginViews, domainRecords: () => domainRecords, authorities: () => authorities, onRecordsChanged: vi.fn() });
  host.setConversation("conversation-1");
  return { host, owner, contextualOwner, domainRecords, pluginViews, authorities,
    setAuthority: (next: DomainRecordAuthority) => { selectedAuthority = next; },
    setViews: (next: readonly PluginViewTypeDescriptor[]) => { currentViews = next; },
    setRecord: (next: DomainRecord) => { currentRecord = next; },
    open: (recordId = "record-1") => host.open({ reference, recordId, versionBraneId: `version-${recordId}`, observedRevision: 1, authorityId: "example.app/local", authorityScopeDigest: digest("e"), title: recordId }),
    offer: (recordId = "record-1", stillEligible = () => true) => host.offer({ reference, recordId, versionBraneId: `version-${recordId}`, observedRevision: 1, authorityId: "example.app/local", authorityScopeDigest: digest("e"), title: recordId }, stillEligible),
  };
}
function click(label: string) {
  const element = [...document.querySelectorAll("button")].find((button) => button.textContent === label);
  if (!element) throw new Error(`Missing button ${label}`);
  element.click();
}
async function settle() { for (let count = 0; count < 30; count++) await Promise.resolve(); }

describe("contextual plugin view ownership", () => {
  let instance: ReturnType<typeof setup>;
  beforeEach(() => { document.body.replaceChildren(); captured.controllers.length = 0; instance = setup(); });
  afterEach(() => { instance.host.dispose(); vi.restoreAllMocks(); vi.clearAllMocks(); });

  test("discloses only after conversation consent and reads through the exact authority fence", async () => {
    await instance.open();
    expect(instance.domainRecords.readDomainRecord).not.toHaveBeenCalled();
    expect(captured.controllers).toHaveLength(0);
    click("Allow in this conversation");
    await settle();
    expect(captured.controllers).toHaveLength(1);
    expect(instance.domainRecords.readDomainRecord).toHaveBeenCalledWith(expect.objectContaining({
      ...reference, recordId: "record-1", expectedAuthority: { modeId: "local", settingsRevision: null, scopeDigest: digest("e") },
    }));
    const context = await captured.controllers[0]!.options.contextual!.read(new AbortController().signal);
    expect(Object.keys(context).sort()).toEqual(["host", "record", "subject"]);
    expect(context.subject.observedRevision).toBe(1);
  });

  test("reuses the exact renderer grant for another subject, and leaves mounted drafts intact during ranking refresh", async () => {
    await instance.open(); click("Allow in this conversation"); await settle();
    const frame = document.querySelector("iframe");
    instance.host.setConversation("conversation-1");
    await instance.host.refreshCatalog();
    expect(document.querySelector("iframe")).toBe(frame);
    expect(captured.controllers[0]!.dispose).not.toHaveBeenCalled();
    await instance.open("record-2");
    expect(captured.controllers).toHaveLength(2);
    expect(document.body.textContent).not.toContain("Allow in this conversation");
    click("Expand");
    expect(document.querySelector("iframe")).toBe(frame);
    expect(document.querySelector(".contextual-view--expanded")).not.toBeNull();
  });

  test("finds a record's native article by its exact version and authority without opening it or reading data", async () => {
    const target = { reference, recordId: "record-1", observedRevision: 1, versionBraneId: "version-record-1",
      authorityId: "example.app/local", authorityScopeDigest: digest("e"), title: "Record" };
    expect(instance.host.cardForRecord(target)).toBeUndefined();
    await instance.open();
    const article = instance.contextualOwner.querySelector<HTMLElement>("article")!;
    const before = instance.pluginViews.listPluginViewTypes.mock.calls.length;
    expect(instance.host.cardForRecord({ ...target, title: "Renamed label" })).toBe(article);
    for (const changed of [
      { recordId: "record-2" }, { observedRevision: 2 }, { versionBraneId: "different-version" },
      { authorityId: "example.app/other" }, { authorityScopeDigest: digest("f") },
      { reference: { ...reference, declarationDigest: digest("f") } },
      { reference: { ...reference, recordTypeId: "other" } }, { reference: { ...reference, declaringPluginId: "other" } },
    ]) expect(instance.host.cardForRecord({ ...target, ...changed })).toBeUndefined();
    expect(instance.pluginViews.listPluginViewTypes.mock.calls.length).toBe(before);
    expect(instance.domainRecords.readDomainRecord).not.toHaveBeenCalled();
    expect(captured.controllers).toHaveLength(0);
    click("Allow in this conversation"); await settle();
    const frame = article.querySelector("iframe");
    instance.setRecord({ ...record(), revision: 2 });
    await instance.host.open({ ...target, observedRevision: 2 });
    const second = instance.host.cardForRecord({ ...target, observedRevision: 2 });
    expect(second).toBeInstanceOf(HTMLElement);
    expect(second).not.toBe(article);
    expect(captured.controllers).toHaveLength(2);
    expect(frame).toBe(article.querySelector("iframe"));
    await captured.controllers[0]!.options.contextual!.read(new AbortController().signal);
    expect(instance.host.cardForRecord(target)).toBeUndefined();
    instance.host.setConversation("another");
    expect(instance.host.cardForRecord({ ...target, observedRevision: 2 })).toBeUndefined();
  });

  test("keeps existing saved record positions across revisions and preserves an older open editor", async () => {
    const storageKey = "branespace.contextual-card-order.v1:conversation-1";
    const saved = JSON.stringify(["record", reference.declaringPluginId, "example.app/local", reference.recordTypeId, "record-1"]);
    const order = JSON.stringify(["another card", saved]);
    localStorage.setItem(storageKey, order);
    try {
      instance.host.setConversation("other"); instance.host.setConversation("conversation-1");
      await instance.open(); click("Allow in this conversation"); await settle();
      const first = instance.contextualOwner.querySelector<HTMLElement>("article")!;
      const before = first.querySelector("iframe");
      expect(first.dataset.orderKey).toBe(saved);
      expect(first.style.getPropertyValue("--contextual-card-order")).toBe("1");
      const newer = { reference, recordId: "record-1", authorityId: "example.app/local", authorityScopeDigest: digest("e"),
        versionBraneId: "version-record-1", observedRevision: 2, title: "Record" };
      instance.setRecord({ ...record(), revision: 2 });
      await instance.host.open(newer);
      const second = instance.host.cardForRecord(newer)!;
      const frame = second.querySelector("iframe");
      expect(first.querySelector("iframe")).toBe(before);
      expect(second.dataset.orderKey).not.toBe(saved);
      first.querySelector<HTMLButtonElement>('button[aria-label^="Close "]')!.click();
      expect(second.dataset.orderKey).toBe(saved);
      expect(second.style.getPropertyValue("--contextual-card-order")).toBe("1");
      expect(second.querySelector("iframe")).toBe(frame);
      expect(localStorage.getItem(storageKey)).toBe(order);
    } finally { localStorage.removeItem(storageKey); }
  });

  test("pending explicit opens respect a changed selection and leave intervening keyboard focus alone", async () => {
    const target = { reference, recordId: "record-1", observedRevision: 1, versionBraneId: "version-record-1", title: "Record" };
    const trigger = document.createElement("button");
    const composer = document.createElement("textarea");
    document.body.append(trigger, composer);
    let release!: () => void;
    const delay = () => instance.pluginViews.listPluginViewTypes.mockImplementationOnce(() => new Promise(resolve => {
      release = () => resolve({ schemaVersion: 1, viewTypes: [view] });
    }));
    let selected = true;
    delay();
    trigger.focus();
    const obsolete = instance.host.open(target, () => selected);
    selected = false;
    composer.focus();
    release();
    expect(await obsolete).toBe(false);
    expect(instance.contextualOwner.querySelector("article")).toBeNull();
    expect(document.activeElement).toBe(composer);

    delay();
    trigger.focus();
    const current = instance.host.open(target, () => true);
    composer.focus();
    release();
    expect(await current).toBe(true);
    expect(document.activeElement).toBe(composer);
    instance.host.invalidate();
    expect(document.activeElement).toBe(composer);
    trigger.remove(); composer.remove();
  });

  test("revoking a renderer closes all its instances and requires new consent", async () => {
    await instance.open(); click("Allow in this conversation"); await settle();
    await instance.open("record-2");
    click("Revoke access");
    expect(document.querySelectorAll("iframe")).toHaveLength(0);
    for (const controller of captured.controllers) expect(controller.dispose).toHaveBeenCalled();
    await instance.open();
    expect(document.body.textContent).toContain("Allow in this conversation");
  });

  test("keeps the three-view bound and hides the stable region only after its last frame closes", async () => {
    expect(instance.contextualOwner.hidden).toBe(true);
    await instance.open(); click("Allow in this conversation"); await settle();
    await instance.open("record-2"); await instance.open("record-3");
    expect(instance.contextualOwner.hidden).toBe(false);
    expect(await instance.open("record-4")).toBe(false);
    expect(document.body.textContent).toContain("maximum three");
    click("Close"); click("Close");
    expect(instance.contextualOwner.hidden).toBe(false);
    click("Close");
    expect(instance.contextualOwner.hidden).toBe(true);
    expect(instance.contextualOwner.isConnected).toBe(true);
  });

  test("automatic discovery offers only trusted consent chrome without taking focus or disclosing records", async () => {
    const composer = document.createElement("textarea");
    document.body.append(composer); composer.focus();
    expect(await instance.offer()).toBe(true);
    expect(document.activeElement).toBe(composer);
    expect(instance.contextualOwner.hidden).toBe(false);
    expect(document.body.textContent).toContain("Allow in this conversation");
    expect(captured.controllers).toHaveLength(0);
    expect(instance.pluginViews.readPluginViewAsset).not.toHaveBeenCalled();
    expect(instance.domainRecords.readDomainRecord).not.toHaveBeenCalled();
  });

  test("closing an automatic offer neither resurrects it nor cascades through lower-ranked subjects", async () => {
    await instance.offer(); click("Close");
    expect(instance.host.hasAutomaticOffer).toBe(true);
    expect(await instance.offer()).toBe(false);
    expect(await instance.offer("record-2")).toBe(false);
    expect(document.querySelector(".contextual-view")).toBeNull();
    expect(await instance.open()).toBe(true);
    expect(document.body.textContent).toContain("Allow in this conversation");
    instance.host.setConversation("conversation-2");
    expect(await instance.offer("record-2")).toBe(true);
  });

  test("feedback confirmed while the renderer catalog loads prevents a stale automatic offer", async () => {
    let release!: () => void;
    let eligible = true;
    instance.pluginViews.listPluginViewTypes.mockImplementationOnce(() => new Promise(resolve => {
      release = () => resolve({ schemaVersion: 1, viewTypes: [view] });
    }));
    const offered = instance.offer("record-1", () => eligible);
    eligible = false;
    release();
    expect(await offered).toBe(false);
    expect(document.querySelector(".contextual-view")).toBeNull();
    expect(instance.domainRecords.readDomainRecord).not.toHaveBeenCalled();
    expect(instance.host.hasAutomaticOffer).toBe(false);
  });

  test("an explicit dismissal made before the automatic preflight finishes also stops the offer queue", async () => {
    await instance.open(); click("Close");
    expect(await instance.offer()).toBe(false);
    expect(await instance.offer("record-2")).toBe(false);
    expect(document.querySelector(".contextual-view")).toBeNull();
  });

  test("an existing exact renderer grant permits a later eligible automatic subject without another prompt", async () => {
    await instance.open(); click("Allow in this conversation"); await settle();
    const composer = document.createElement("textarea");
    document.body.append(composer); composer.focus();
    expect(await instance.offer("record-2")).toBe(true);
    expect(document.activeElement).toBe(composer);
    expect(captured.controllers).toHaveLength(2);
    expect(document.body.textContent).not.toContain("Allow in this conversation");
    expect(captured.controllers[1]!.options.contextual!.subject.recordId).toBe("record-2");
  });

  test("a stale particle never mounts a different record version", async () => {
    instance.setRecord({ ...record(), revision: 2 });
    await instance.open(); click("Allow in this conversation"); await settle();
    expect(captured.controllers).toHaveLength(0);
    expect(document.body.textContent).toContain("record changed since it was suggested");
  });

  test("authority or release replacement invalidates active frames", async () => {
    await instance.open(); click("Allow in this conversation"); await settle();
    instance.setAuthority({ ...authority, authorityScopeDigest: digest("f") });
    await instance.host.refreshCatalog();
    expect(captured.controllers[0]!.dispose).toHaveBeenCalled();
    expect(document.querySelector("iframe")).toBeNull();
    expect(document.body.textContent).toContain("record source or its permission changed");
    instance.host.invalidate(); instance.setAuthority(authority);
    await instance.open(); click("Allow in this conversation"); await settle();
    instance.setViews([{ ...view, activationLifecycleRevision: 2 }]);
    await instance.host.refreshCatalog();
    expect(document.querySelector("iframe")).toBeNull();
  });

  test("ordinary settings saves preserve the frame, its draft and exact source consent", async () => {
    await instance.open(); click("Allow in this conversation"); await settle();
    const frame = document.querySelector("iframe");
    const gateway = captured.controllers[0]!.options.contextual!;
    instance.setAuthority({ ...authority, settingsRevision: "ordinary-settings-save" });
    await instance.host.refreshCatalog();
    expect(document.querySelector("iframe")).toBe(frame);
    expect(captured.controllers[0]!.dispose).not.toHaveBeenCalled();
    const context = await gateway.read(new AbortController().signal);
    expect(context.record.recordId).toBe("record-1");
    vi.mocked(reviewDomainRecordChange).mockResolvedValue({ outcome: "cancelled" });
    expect(await gateway.proposeUpdate({ expectedRevision: 1, document: { title: "Draft" } }, new AbortController().signal)).toBe("cancelled");
    expect(reviewDomainRecordChange).toHaveBeenCalledTimes(1);
    expect(document.body.textContent).not.toContain("Allow in this conversation");
  });

  test("a connection replacement before opening cannot bind a cloned subject from another dataset", async () => {
    instance.setAuthority({ ...authority, authorityScopeDigest: digest("f") });
    expect(await instance.open()).toBe(false);
    expect(document.body.textContent).not.toContain("Allow in this conversation");
    expect(instance.domainRecords.readDomainRecord).not.toHaveBeenCalled();
    expect(captured.controllers).toHaveLength(0);
    const target = { reference, recordId: "record-1", observedRevision: 1, versionBraneId: "version-record-1",
      authorityId: "example.app/local", authorityScopeDigest: digest("e"), title: "Record" };
    const failed = instance.host.cardForRecord(target);
    expect(failed?.textContent).toContain("record source could not be verified");
    expect(failed?.querySelector("iframe")).toBeNull();
    expect(instance.host.cardForRecord({ ...target, authorityScopeDigest: digest("f") })).toBeUndefined();
    click("Close");
    instance.setAuthority(authority);
    expect(await instance.open()).toBe(true);
    expect(instance.host.cardForRecord(target)?.textContent).toContain("Allow in this conversation");
  });

  test("leaving the conversation destroys frames and disclosure grants", async () => {
    await instance.open(); click("Allow in this conversation"); await settle();
    instance.host.setConversation("conversation-2");
    expect(document.querySelector("iframe")).toBeNull();
    await instance.open();
    expect(document.body.textContent).toContain("Allow in this conversation");
  });

  test("scope changes during catalog loading force a fresh catalog before opening", async () => {
    let resolve!: (catalog: {schemaVersion: 1; viewTypes: readonly PluginViewTypeDescriptor[]}) => void;
    instance.pluginViews.listPluginViewTypes.mockImplementationOnce(() => new Promise((done) => { resolve = done; }));
    const stale = instance.host.refreshCatalog();
    instance.host.setConversation("conversation-2");
    const current = instance.host.refreshCatalog();
    resolve({ schemaVersion: 1, viewTypes: [] });
    await Promise.all([stale, current]);
    expect(instance.pluginViews.listPluginViewTypes).toHaveBeenCalledTimes(2);
    expect(instance.host.hasView(reference)).toBe(true);
  });

  test("revoked source permission tears down an unchanged coordinate", async () => {
    await instance.open(); click("Allow in this conversation"); await settle();
    instance.setAuthority({ ...authority, modes: [{ ...authority.modes[0]!, ready: false, blockerCodes: ["authorization_required"] }] });
    await instance.host.refreshCatalog();
    expect(captured.controllers[0]!.dispose).toHaveBeenCalled();
    expect(document.querySelector("iframe")).toBeNull();
  });

  test("a source change while a read is in flight prevents disclosure of its result", async () => {
    await instance.open(); click("Allow in this conversation"); await settle();
    instance.domainRecords.readDomainRecord.mockImplementationOnce(async () => {
      instance.setAuthority({ ...authority, authorityScopeDigest: digest("f") });
      return record();
    });
    await expect(captured.controllers[0]!.options.contextual!.read(new AbortController().signal)).rejects.toThrow();
  });

  test("concurrent proposals reserve one review before checking asynchronous currentness", async () => {
    vi.mocked(reviewDomainRecordChange).mockResolvedValue({ outcome: "cancelled" });
    await instance.open(); click("Allow in this conversation"); await settle();
    const gateway = captured.controllers[0]!.options.contextual!;
    const proposal = { expectedRevision: 1, document: { title: "After" } };
    const result = await Promise.all([gateway.proposeUpdate(proposal, new AbortController().signal), gateway.proposeUpdate(proposal, new AbortController().signal)]);
    expect(result).toEqual(["cancelled", "unavailable"]);
    expect(reviewDomainRecordChange).toHaveBeenCalledTimes(1);
  });

  test("a later explicit read refreshes canonical data without retargeting the observed subject", async () => {
    await instance.open(); click("Allow in this conversation"); await settle();
    instance.setRecord({ ...record(), revision: 2 });
    const context = await captured.controllers[0]!.options.contextual!.read(new AbortController().signal);
    expect(context.subject.observedRevision).toBe(1);
    expect(context.record.revision).toBe(2);
  });

  test("full draft proposals use host-held identity and uncertainty prevents another dispatch", async () => {
    vi.mocked(reviewDomainRecordChange).mockResolvedValue({ outcome: "outcome_unknown" });
    await instance.open(); click("Allow in this conversation"); await settle();
    const gateway = captured.controllers[0]!.options.contextual!;
    const proposal = { expectedRevision: 1, document: { title: "After" } };
    expect(await gateway.proposeUpdate(proposal, new AbortController().signal)).toBe("outcome_unknown");
    expect(reviewDomainRecordChange).toHaveBeenCalledWith(expect.objectContaining({ reference, record: expect.objectContaining({ recordId: "record-1" }), ...proposal }));
    expect(await gateway.proposeUpdate(proposal, new AbortController().signal)).toBe("unavailable");
    expect(reviewDomainRecordChange).toHaveBeenCalledTimes(1);
  });
});
