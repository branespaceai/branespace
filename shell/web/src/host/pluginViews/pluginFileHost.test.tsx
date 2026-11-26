import { webcrypto } from "node:crypto";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { PluginViewTypeDescriptor } from "../../contracts/plugins/pluginViews";
import { PluginFileHost, type PluginFileResult } from "./pluginFileHost";
import type { FilesRequest } from "./sandboxViewProtocol";

const digest = `sha256:${"a".repeat(64)}`;
const hosts: PluginFileHost[] = [];
function fixture(access: readonly ("open" | "save" | "export")[] = ["open", "save", "export"],
  bridgeVersion: PluginViewTypeDescriptor["bridgeVersion"] = 5) {
  const view: PluginViewTypeDescriptor = {
    declaringPluginId: "fixture.editor", pluginName: "Example editor", pluginVersion: "1.0.0", viewTypeId: "editor.v5",
    title: "Editor", description: "File editor", declarationDigest: digest, manifestDigest: digest,
    activationLifecycleRevision: 1, runtimeArtifactRevision: digest, assets: [], recordAccess: [], bridgeVersion,
    placement: "workspace", fileAccess: access,
  };
  const lifetime = new AbortController();
  const isCurrent = vi.fn<() => Promise<boolean>>().mockResolvedValue(true);
  const host = new PluginFileHost({ view, signal: lifetime.signal, isCurrent });
  hosts.push(host);
  return { host, lifetime, isCurrent, invoke: (request: FilesRequest, signal = new AbortController().signal) => host.invoke(request, signal) };
}
const open: FilesRequest = { requestId: "open", method: "files.open" };
function save(target?: string): FilesRequest {
  return { requestId: "save", method: "files.save", name: "scene.bin", mediaType: "application/octet-stream",
    blob: new Blob(["scene bytes"]), ...(target ? { target } : {}) };
}
function selectedFile() {
  const file = new File(["existing scene"], "selected.scene", { type: "application/octet-stream" });
  const writable = { write: vi.fn<(blob: Blob) => Promise<void>>().mockResolvedValue(),
    close: vi.fn<() => Promise<void>>().mockResolvedValue(), abort: vi.fn<() => Promise<void>>().mockResolvedValue() };
  const handle = { kind: "file", name: file.name, getFile: vi.fn().mockResolvedValue(file),
    requestPermission: vi.fn().mockResolvedValue("granted"), createWritable: vi.fn().mockResolvedValue(writable) };
  return { file, handle, writable };
}
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}
function button(label: string) {
  const value = [...document.querySelectorAll<HTMLButtonElement>("button")].find(item => item.textContent === label);
  if (!value) throw new Error(`Missing button: ${label}`);
  return value;
}
async function click(label: string) {
  await vi.waitFor(() => expect(button(label).disabled).toBe(false));
  button(label).click();
}
async function opened(h: ReturnType<typeof fixture>, source = selectedFile()) {
  const picker = vi.fn().mockResolvedValue([source.handle]);
  vi.stubGlobal("showOpenFilePicker", picker);
  const pending = h.invoke(open);
  await click("Choose file");
  const result = await pending;
  expect(result.outcome).toBe("opened");
  return { source, picker, result: result as Extract<PluginFileResult, { outcome: "opened" }> };
}

beforeEach(() => {
  vi.stubGlobal("crypto", webcrypto);
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.stubGlobal("showOpenFilePicker", undefined);
  vi.stubGlobal("showSaveFilePicker", undefined);
  vi.spyOn(window, "scrollTo").mockImplementation(() => undefined);
});
afterEach(async () => {
  hosts.splice(0).forEach(host => host.dispose());
  await Promise.resolve();
  document.body.replaceChildren();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("installed view browser-local files", () => {
  test("v6 supports Open, Save, Save As, Export and release for declared files", async () => {
    expect(await fixture(undefined, 4).invoke(open)).toEqual({ outcome: "refused" });
    expect(await fixture(["open"], 6).invoke(save())).toEqual({ outcome: "refused" });
    const h = fixture(undefined, 6);
    const { source, result } = await opened(h);
    const overwrite = h.invoke(save(result.target)); await click("Save file");
    expect(await overwrite).toMatchObject({ outcome: "saved", target: result.target });
    vi.stubGlobal("showSaveFilePicker", vi.fn().mockResolvedValue(source.handle));
    const copy = h.invoke(save()); await click("Choose destination");
    expect(await copy).toMatchObject({ outcome: "saved", target: expect.any(String) });
    const exported = h.invoke({ ...save(), method: "files.export" } as FilesRequest); await click("Export file");
    expect(await exported).toEqual({ outcome: "saved", name: source.file.name });
    expect(source.writable.close).toHaveBeenCalledTimes(3);
    expect(await h.invoke({ requestId: "release", method: "files.release", target: result.target! })).toEqual({ outcome: "released" });
  });

  test("requires declared access, live authority and a trusted host click", async () => {
    const picker = vi.fn(); vi.stubGlobal("showOpenFilePicker", picker);
    expect(await fixture([]).invoke(open)).toEqual({ outcome: "refused" });
    const h = fixture();
    const check = deferred<boolean>(); h.isCurrent.mockReturnValueOnce(check.promise);
    const pending = h.invoke(open);
    expect(button("Choose file").disabled).toBe(true);
    expect(picker).not.toHaveBeenCalled();
    check.resolve(false);
    expect(await pending).toEqual({ outcome: "refused" });
    expect(picker).not.toHaveBeenCalled();
  });

  test("opens an immutable File and exposes only a same-mount opaque target", async () => {
    const h = fixture(), source = selectedFile();
    const picker = vi.fn().mockResolvedValue([source.handle]); vi.stubGlobal("showOpenFilePicker", picker);
    const pending = h.invoke(open);
    await vi.waitFor(() => expect(button("Choose file").disabled).toBe(false));
    expect(picker).not.toHaveBeenCalled();
    button("Choose file").click();
    await vi.waitFor(() => expect(picker).toHaveBeenCalledExactlyOnceWith({ multiple: false }));
    const result = await pending;
    expect(result).toEqual({ outcome: "opened", name: source.file.name, mediaType: source.file.type, blob: source.file, target: expect.any(String) });
    const target = (result as Extract<PluginFileResult, { outcome: "opened" }>).target!;
    expect(await fixture().invoke(save(target))).toEqual({ outcome: "refused" });
    expect(result).not.toHaveProperty("handle");
    expect(result).not.toHaveProperty("path");
  });

  test("fallback open shares only the selected File, with no overwrite target", async () => {
    const h = fixture(), file = new File(["data"], "local.bin");
    const pending = h.invoke(open);
    await click("Choose file");
    const input = document.querySelector<HTMLInputElement>('input[type="file"]')!;
    Object.defineProperty(input, "files", { value: [file] });
    input.dispatchEvent(new Event("change"));
    expect(await pending).toEqual({ outcome: "opened", name: "local.bin", mediaType: "application/octet-stream", blob: file });
  });

  test("revocation while confirmation is open prevents even launching the picker", async () => {
    const h = fixture(), picker = vi.fn(); vi.stubGlobal("showSaveFilePicker", picker);
    h.isCurrent.mockResolvedValueOnce(true).mockResolvedValue(false);
    const pending = h.invoke(save()); await click("Choose destination");
    expect(await pending).toEqual({ outcome: "refused" });
    expect(picker).not.toHaveBeenCalled();
  });

  test("expired browser activation leaves an explicit retry without opening a picker", async () => {
    const h = fixture(), source = selectedFile(), activation = { isActive: false, hasBeenActive: true };
    vi.stubGlobal("navigator", Object.create(navigator, { userActivation: { value: activation } }));
    const picker = vi.fn().mockResolvedValue([source.handle]); vi.stubGlobal("showOpenFilePicker", picker);
    const pending = h.invoke(open); await click("Choose file");
    await vi.waitFor(() => expect(document.body.textContent).toContain("browser needs another click"));
    expect(picker).not.toHaveBeenCalled();
    expect(button("Choose file").disabled).toBe(false);
    activation.isActive = true;
    await click("Choose file");
    expect((await pending).outcome).toBe("opened");
    expect(picker).toHaveBeenCalledOnce();
  });

  test("fallback picker cancellation releases its action", async () => {
    const h = fixture(), pending = h.invoke(open);
    await click("Choose file");
    document.querySelector<HTMLInputElement>('input[type="file"]')!.dispatchEvent(new Event("cancel"));
    expect(await pending).toEqual({ outcome: "cancelled" });
    const next = h.invoke(open); await click("Cancel");
    expect(await next).toEqual({ outcome: "cancelled" });
  });

  test("every overwrite needs host confirmation and writes the Blob before confirmed close", async () => {
    const h = fixture(), { source, result } = await opened(h);
    const closed = deferred<void>(); source.writable.close.mockReturnValueOnce(closed.promise);
    const request = save(result.target), pending = h.invoke(request);
    expect(source.handle.requestPermission).not.toHaveBeenCalled();
    expect(source.handle.createWritable).not.toHaveBeenCalled();
    await click("Save file");
    await vi.waitFor(() => expect(source.writable.close).toHaveBeenCalledOnce());
    expect(source.writable.write).toHaveBeenCalledExactlyOnceWith((request as Extract<FilesRequest, { method: "files.save" | "files.export" }>).blob);
    expect(await h.invoke(save(result.target))).toEqual({ outcome: "refused" });
    expect(await h.invoke({ requestId: "release", method: "files.release", target: result.target! })).toEqual({ outcome: "refused" });
    closed.resolve();
    expect(await pending).toEqual({ outcome: "saved", name: source.file.name, target: result.target });
    const next = h.invoke(save(result.target)); await click("Cancel");
    expect(await next).toEqual({ outcome: "cancelled" });
    expect(source.handle.createWritable).toHaveBeenCalledOnce();
  });

  test("Save As retains a new target while Export does not", async () => {
    const h = fixture(), source = selectedFile();
    const picker = vi.fn().mockResolvedValue(source.handle); vi.stubGlobal("showSaveFilePicker", picker);
    const pending = h.invoke(save()); await click("Choose destination");
    expect(await pending).toEqual({ outcome: "saved", name: source.file.name, target: expect.any(String) });
    expect(picker).toHaveBeenCalledExactlyOnceWith({ suggestedName: "scene.bin" });
    const exported = h.invoke({ ...save(), method: "files.export" } as FilesRequest); await click("Export file");
    expect(await exported).toEqual({ outcome: "saved", name: source.file.name });
  });

  test("browser cancellation and denied overwrite permission perform no write", async () => {
    const h = fixture(), { source, result } = await opened(h);
    source.handle.requestPermission.mockResolvedValueOnce("denied");
    const denied = h.invoke(save(result.target)); await click("Save file");
    expect(await denied).toEqual({ outcome: "refused" });
    expect(source.handle.createWritable).not.toHaveBeenCalled();
    vi.stubGlobal("showSaveFilePicker", vi.fn().mockRejectedValue(new DOMException("Cancelled", "AbortError")));
    const cancelled = h.invoke(save()); await click("Choose destination");
    expect(await cancelled).toEqual({ outcome: "cancelled" });
    expect(source.handle.createWritable).not.toHaveBeenCalled();
  });

  test("revocation after destination selection is uncertain and prevents writing", async () => {
    const h = fixture(), source = selectedFile();
    vi.stubGlobal("showSaveFilePicker", vi.fn().mockResolvedValue(source.handle));
    h.isCurrent.mockResolvedValueOnce(true).mockResolvedValueOnce(true).mockResolvedValue(false);
    const pending = h.invoke(save()); await click("Choose destination");
    expect(await pending).toEqual({ outcome: "outcome_unknown" });
    expect(source.handle.createWritable).not.toHaveBeenCalled();
  });

  test("a save picker security refusal before selection performs no write", async () => {
    const h = fixture(), source = selectedFile();
    vi.stubGlobal("showSaveFilePicker", vi.fn().mockRejectedValue(new DOMException("No activation", "SecurityError")));
    const pending = h.invoke(save()); await click("Choose destination");
    expect(await pending).toEqual({ outcome: "refused" });
    expect(source.handle.createWritable).not.toHaveBeenCalled();
  });

  test("closing during Save As preserves uncertainty and fences a late picker result", async () => {
    const h = fixture(), source = selectedFile(), picked = deferred<typeof source.handle>();
    const picker = vi.fn().mockReturnValue(picked.promise); vi.stubGlobal("showSaveFilePicker", picker);
    const pending = h.invoke(save()); await click("Choose destination");
    await vi.waitFor(() => expect(picker).toHaveBeenCalledOnce());
    h.host.dispose();
    expect(await pending).toEqual({ outcome: "outcome_unknown" });
    picked.resolve(source.handle); await Promise.resolve(); await Promise.resolve();
    expect(source.handle.createWritable).not.toHaveBeenCalled();
    expect(await h.invoke(open)).toEqual({ outcome: "refused" });
  });

  test.each(["write", "close"] as const)("a failed %s preserves uncertainty and never retries", async method => {
    const h = fixture(), { source, result } = await opened(h);
    source.writable[method].mockRejectedValueOnce(new Error("Native failure"));
    const pending = h.invoke(save(result.target)); await click("Save file");
    expect(await pending).toEqual({ outcome: "outcome_unknown" });
    expect(source.handle.createWritable).toHaveBeenCalledOnce();
    expect(source.writable[method]).toHaveBeenCalledOnce();
    expect(source.writable.abort).toHaveBeenCalledOnce();
  });

  test("an interrupted write remains locked until the browser settles it", async () => {
    const h = fixture(), { source, result } = await opened(h), writing = deferred<void>();
    source.writable.write.mockReturnValueOnce(writing.promise);
    const signal = new AbortController(), pending = h.invoke(save(result.target), signal.signal);
    await click("Save file"); await vi.waitFor(() => expect(source.writable.write).toHaveBeenCalledOnce());
    signal.abort();
    expect(await pending).toEqual({ outcome: "outcome_unknown" });
    expect(await h.invoke(save(result.target))).toEqual({ outcome: "refused" });
    writing.resolve(); await vi.waitFor(() => expect(source.writable.abort).toHaveBeenCalled());
    expect(source.writable.close).not.toHaveBeenCalled();
  });

  test("teardown fences a late open and discards all retained targets", async () => {
    const h = fixture(), source = selectedFile(), read = deferred<File>();
    source.handle.getFile.mockReturnValueOnce(read.promise);
    vi.stubGlobal("showOpenFilePicker", vi.fn().mockResolvedValue([source.handle]));
    const pending = h.invoke(open); await click("Choose file");
    await vi.waitFor(() => expect(source.handle.getFile).toHaveBeenCalledOnce());
    h.lifetime.abort(); read.resolve(source.file);
    expect(await pending).toEqual({ outcome: "cancelled" });
    expect(await h.invoke(save("unknown"))).toEqual({ outcome: "refused" });
  });

  test("keeps at most sixteen selected handles and refuses another before prompting", async () => {
    const h = fixture();
    const first = await opened(h);
    for (let index = 1; index < 16; index++) await opened(h);
    const picker = vi.fn(); vi.stubGlobal("showOpenFilePicker", picker);
    expect(await h.invoke(open)).toEqual({ outcome: "refused" });
    expect(picker).not.toHaveBeenCalled();
    expect(await h.invoke({ requestId: "release", method: "files.release", target: first.result.target! })).toEqual({ outcome: "released" });
    await opened(h);
  });

  test("read-only imports retain no handles and do not exhaust the document budget", async () => {
    const h = fixture(["open"]);
    for (let index = 0; index < 17; index++) {
      const { result } = await opened(h);
      expect(result.target).toBeUndefined();
    }
  });

  test("release reduces only this mount's current target authority without filesystem effects", async () => {
    const h = fixture(), { source, result } = await opened(h);
    const release: FilesRequest = { requestId: "release", method: "files.release", target: result.target! };
    expect(await fixture().invoke(release)).toEqual({ outcome: "refused" });
    expect(await h.invoke(release)).toEqual({ outcome: "released" });
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    expect(await h.invoke(save(result.target))).toEqual({ outcome: "refused" });
    expect(await h.invoke(release)).toEqual({ outcome: "refused" });
    expect(source.handle.createWritable).not.toHaveBeenCalled();
    expect(source.handle.requestPermission).not.toHaveBeenCalled();
  });

  test("download fallback reports only browser handoff and never claims saved", async () => {
    const h = fixture(), create = vi.fn().mockReturnValue("blob:fixture"), revoke = vi.fn();
    vi.stubGlobal("URL", class extends URL { static createObjectURL = create; static revokeObjectURL = revoke; });
    const download = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    const pending = h.invoke(save());
    expect(document.body.textContent).toContain("cannot save back to a selected file");
    expect(download).not.toHaveBeenCalled();
    await click("Download a copy");
    expect(await pending).toEqual({ outcome: "download_started" });
    expect(create).toHaveBeenCalledOnce();
    expect(download).toHaveBeenCalledOnce();
    expect(document.querySelector("a[download]")).toBeNull();
  });
});
