import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import type { JsonValue, PluginSettingsOperations, PluginSettingsSnapshot } from "../../../contracts/plugins/pluginSettings";
import { ModuleSettingsForm } from "./ModuleSettingsForm";
import { ModuleSettingsDialog } from "./ModuleSettingsDialog";

const disposers: (() => void)[] = [];
const pluginId = "example.engine";

describe("module settings draft integrity", () => {
  afterEach(() => {
    disposers.splice(0).reverse().forEach((dispose) => dispose());
    document.body.replaceChildren();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  test.each(["pointer", "keyboard"])("enum settings stay editable in the dialog using %s without saving", async input => {
    vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
    vi.spyOn(window, "scrollTo").mockImplementation(() => {});
    const operations: PluginSettingsOperations = {
      listPluginSettings: vi.fn().mockResolvedValue({ snapshots: [{ pluginId, revision: "revision-1",
        settings: { conversation_mode: "new", retained: "Keep" } }] }),
      replacePluginSettings: vi.fn().mockImplementation(async request => ({
        pluginId, revision: "revision-2", settings: request.settings,
      })),
    };
    const close = vi.fn();
    const host = document.createElement("div"); document.body.append(host);
    disposers.push(render(() => <ModuleSettingsDialog title="Scheduler" pluginId={pluginId}
      schema={{ type: "object", properties: { conversation_mode: { type: "string",
        title: "Conversations for scheduled runs", enum: ["new", "reuse"], default: "new" } } }}
      settings={operations} connections={[]} signal={new AbortController().signal}
      onClose={close} onOpenConnections={() => {}} />, host));
    await waitFor(() => document.querySelector<HTMLButtonElement>('button[type="submit"]')?.disabled === false);
    await vi.waitFor(() => expect(document.activeElement?.getAttribute("aria-label")).toBe("Close module settings"));
    const trigger = document.querySelector<HTMLButtonElement>('button[aria-label="Conversations for scheduled runs"]')!;
    for (const value of ["reuse", "new", "new", "reuse"]) {
      if (input === "pointer") {
        trigger.dispatchEvent(new PointerEvent("pointerdown", { pointerType: "mouse", button: 0, bubbles: true, cancelable: true }));
      } else {
        trigger.focus();
        trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
      }
      await vi.waitFor(() => expect(trigger.getAttribute("aria-expanded"), `Opening for ${value}`).toBe("true"));
      const option = document.querySelector<HTMLElement>(`[role="option"][data-value="${value}"]`)!;
      expect(option).not.toBeNull();
      expect(option.closest('[role="dialog"]')).toBe(trigger.closest('[role="dialog"]'));
      expect(option.closest('[aria-hidden="true"]')).toBeNull();
      option.focus();
      if (input === "pointer") {
        option.dispatchEvent(new PointerEvent("pointerup", { pointerType: "mouse", button: 0, bubbles: true }));
      } else {
        option.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
      }
      await vi.waitFor(() => {
        expect(trigger.textContent).toBe(value);
        expect(trigger.getAttribute("aria-expanded")).toBe("false");
        expect(document.querySelector('[role="listbox"]')).toBeNull();
      });
      await vi.waitFor(() => expect(document.activeElement).toBe(trigger));
      expect(operations.replacePluginSettings).not.toHaveBeenCalled();
    }
    trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(document.querySelector('[role="listbox"]')).not.toBeNull());
    document.querySelector('[role="listbox"]')!.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(document.querySelector('[role="listbox"]')).toBeNull());
    expect(trigger.textContent).toBe("reuse");
    expect(close).not.toHaveBeenCalled();
    document.querySelector<HTMLButtonElement>('button[type="submit"]')!.click();
    await vi.waitFor(() => expect(operations.replacePluginSettings).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      expectedRevision: "revision-1", settings: { conversation_mode: "reuse", retained: "Keep" },
    })));
  });

  test("the first successful read restores saved values after an initial read failure", async () => {
    const settings = { mode: "saved", nested: { keep: true } };
    const operations: PluginSettingsOperations = {
      listPluginSettings: vi.fn().mockRejectedValueOnce(new Error("unavailable"))
        .mockResolvedValue({ snapshots: [{ pluginId, revision: "revision-1", settings }] }),
      replacePluginSettings: vi.fn().mockImplementation(async request => ({
        pluginId, revision: "revision-2", settings: request.settings,
      })),
    };
    const controller = new AbortController();
    disposers.push(() => controller.abort());
    const host = document.createElement("div");
    document.body.append(host);
    disposers.push(render(() => <ModuleSettingsForm pluginId={pluginId} operations={operations}
      schema={{ type: "object", properties: { mode: { type: "string", title: "Mode" } } }}
      signal={controller.signal} />, host));
    const save = host.querySelector<HTMLButtonElement>('button[type="submit"]')!;
    [...host.querySelectorAll<HTMLButtonElement>("button")].find(button => button.textContent === "Settings document")!.click();
    const editor = host.querySelector<HTMLTextAreaElement>('textarea[aria-label="Complete settings document"]')!;
    await waitFor(() => host.textContent!.includes("Settings could not be read"));
    expect(save.disabled).toBe(true);
    [...host.querySelectorAll<HTMLButtonElement>("button")].find(button => button.getAttribute("aria-label") === "Refresh settings")!.click();
    await waitFor(() => !save.disabled);
    expect(JSON.parse(editor.value)).toEqual(settings);
    save.click();
    await waitFor(() => host.textContent!.includes("Settings saved."));
    expect(operations.replacePluginSettings).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      pluginId, expectedRevision: "revision-1", settings,
    }));
  });

  test.each([true, false])("notifies index observers only after a confirmed save (confirmed: %s)", async confirmed => {
    const operations: PluginSettingsOperations = {
      listPluginSettings: vi.fn().mockResolvedValue({ snapshots: [{ pluginId, revision: "revision-1", settings: {} }] }),
      replacePluginSettings: confirmed
        ? vi.fn().mockResolvedValue({ pluginId, revision: "revision-2", settings: {} })
        : vi.fn().mockRejectedValue(new Error("lost reply")),
    };
    const onSaved = vi.fn();
    const host = document.createElement("div"); document.body.append(host);
    disposers.push(render(() => <ModuleSettingsForm pluginId={pluginId} operations={operations}
      schema={{ type: "object", properties: {} }} signal={new AbortController().signal} onSaved={onSaved} />, host));
    const save = host.querySelector<HTMLButtonElement>('button[type="submit"]')!;
    await waitFor(() => !save.disabled);
    expect(onSaved).not.toHaveBeenCalled();
    save.click();
    await waitFor(() => host.textContent!.includes(confirmed ? "Settings saved." : "save could not be confirmed"));
    expect(onSaved).toHaveBeenCalledTimes(confirmed ? 1 : 0);
    expect(operations.replacePluginSettings).toHaveBeenCalledOnce();
  });

  test("reviews settings after a release change and clears the warning only after saving", async () => {
    const settings = { mode: "saved", nested: { keep: true } };
    const activeManifestDigest = `sha256:${"a".repeat(64)}`;
    const operations: PluginSettingsOperations = {
      listPluginSettings: vi.fn().mockResolvedValue({ snapshots: [{ pluginId, pluginVersion: "1.0.0",
        manifestDigest: `sha256:${"b".repeat(64)}`, revision: "revision-1", settings }] }),
      replacePluginSettings: vi.fn().mockImplementation(async request => ({ pluginId, pluginVersion: "1.1.0",
        manifestDigest: activeManifestDigest, revision: "revision-2", settings: request.settings })),
    };
    const host = document.createElement("div");
    document.body.append(host);
    disposers.push(render(() => <ModuleSettingsForm pluginId={pluginId} operations={operations}
      activeManifestDigest={activeManifestDigest} schema={{ type: "object", properties: {} }}
      signal={new AbortController().signal} />, host));
    await waitFor(() => host.textContent!.includes("Review settings after the plugin update"));
    expect(operations.replacePluginSettings).not.toHaveBeenCalled();
    host.querySelector<HTMLButtonElement>('button[type="submit"]')!.click();
    await waitFor(() => host.textContent!.includes("Settings saved."));
    expect(host.textContent).not.toContain("Review settings after the plugin update");
    expect(operations.replacePluginSettings).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      pluginId, expectedRevision: "revision-1", expectedManifestDigest: activeManifestDigest, settings,
    }));
  });

  test.each([false, true])("saving inherited multiline defaults preserves omission (existing document: %s)", async existing => {
    const operations: PluginSettingsOperations = {
      listPluginSettings: vi.fn().mockResolvedValue({ snapshots: existing ? [{
        pluginId, revision: "revision-1", settings: { retained: "Keep" },
      }] : [] }),
      replacePluginSettings: vi.fn().mockImplementation(async request => ({
        pluginId, revision: "revision-2", settings: request.settings,
      })),
    };
    const host = document.createElement("div");
    document.body.append(host);
    disposers.push(render(() => <ModuleSettingsForm pluginId={pluginId} operations={operations}
      schema={{ type: "object", properties: { notes: { type: "string", title: "Notes",
        default: "Module default\ntext", "x-branespace-ui": "multiline" } } }}
      signal={new AbortController().signal} />, host));
    const save = host.querySelector<HTMLButtonElement>('button[type="submit"]')!;
    await waitFor(() => !save.disabled);
    expect(host.querySelector<HTMLTextAreaElement>('textarea[aria-label="Notes"]')!.value).toBe("Module default\ntext");
    expect(host.textContent).toContain("Saving settings can interrupt active work using this module.");
    save.click();
    await waitFor(() => host.textContent!.includes("Settings saved."));
    expect(operations.replacePluginSettings).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      expectedRevision: existing ? "revision-1" : null, settings: existing ? { retained: "Keep" } : {},
    }));
  });

  test("resetting a custom multiline field takes effect only on explicit save", async () => {
    const operations: PluginSettingsOperations = {
      listPluginSettings: vi.fn().mockResolvedValue({ snapshots: [{ pluginId, revision: "revision-1",
        settings: { notes: "Old custom value", retained: "Keep" } }] }),
      replacePluginSettings: vi.fn().mockImplementation(async request => ({
        pluginId, revision: "revision-2", settings: request.settings,
      })),
    };
    const host = document.createElement("div");
    document.body.append(host);
    disposers.push(render(() => <ModuleSettingsForm pluginId={pluginId} operations={operations}
      schema={{ type: "object", properties: { notes: { type: "string", title: "Notes",
        default: "New release default", "x-branespace-ui": "multiline" } } }}
      signal={new AbortController().signal} />, host));
    const save = host.querySelector<HTMLButtonElement>('button[type="submit"]')!;
    await waitFor(() => !save.disabled);
    const notes = host.querySelector<HTMLTextAreaElement>('textarea[aria-label="Notes"]')!;
    expect(notes.value).toBe("Old custom value");
    host.querySelector<HTMLButtonElement>('[aria-label="Use plugin default for notes"]')!.click();
    expect(notes.value).toBe("New release default");
    expect(operations.replacePluginSettings).not.toHaveBeenCalled();
    save.click();
    await waitFor(() => host.textContent!.includes("Settings saved."));
    expect(operations.replacePluginSettings).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      expectedRevision: "revision-1", settings: { retained: "Keep" },
    }));
  });

  test("an optional routing response budget saves omission, restores custom tokens and clears without minimum clamping", async () => {
    let saved: Record<string, JsonValue> = { retained: "Keep" };
    let revision = 1;
    const snapshot = (): PluginSettingsSnapshot => ({
      pluginId, pluginVersion: "1.0.0", manifestDigest: `sha256:${"a".repeat(64)}`,
      revision: `revision-${revision}`, settings: saved,
      createdAt: "2026-10-01T10:00:00Z", updatedAt: "2026-10-01T10:00:00Z",
    });
    const operations = {
      listPluginSettings: vi.fn<PluginSettingsOperations["listPluginSettings"]>(async () => ({
        snapshots: [snapshot()], limit: 100, returnedCount: 1,
      })),
      replacePluginSettings: vi.fn<PluginSettingsOperations["replacePluginSettings"]>(async request => {
        saved = { ...request.settings }; revision += 1;
        return snapshot();
      }),
    } satisfies PluginSettingsOperations;
    const schema: JsonValue = { type: "object", properties: { max_output_tokens: {
      type: "integer", minimum: 1, title: "Routing response budget (tokens)",
      description: "Provider default when empty. Enter a custom maximum for the routing response.",
    } } };
    function mount() {
      const host = document.createElement("div"); document.body.append(host);
      const dispose = render(() => <ModuleSettingsForm pluginId={pluginId} operations={operations}
        schema={schema} signal={new AbortController().signal} />, host);
      disposers.push(dispose);
      return { host, field: host.querySelector<HTMLInputElement>('input[aria-label="Routing response budget (tokens)"]')!,
        save: host.querySelector<HTMLButtonElement>('button[type="submit"]')! };
    }
    let form = mount();
    await waitFor(() => !form.save.disabled);
    expect(form.host.textContent).toContain("Provider default when empty.");
    expect(form.field.value).toBe("");
    form.field.focus(); form.field.blur();
    expect(form.field.value).toBe("");
    expect(form.field.getAttribute("aria-invalid")).not.toBe("true");
    form.save.click();
    await waitFor(() => !form.save.disabled && operations.replacePluginSettings.mock.calls.length === 1);
    expect(saved).toEqual({ retained: "Keep" });

    form.field.focus(); setValue(form.field, "8192"); form.field.blur();
    expect(form.field.value).toBe("8192");
    form.save.click();
    await waitFor(() => !form.save.disabled && operations.replacePluginSettings.mock.calls.length === 2);
    expect(saved).toEqual({ retained: "Keep", max_output_tokens: 8192 });
    disposers.pop()!(); form.host.remove();
    form = mount();
    await waitFor(() => !form.save.disabled);
    expect(form.field.value).toBe("8192");

    form.field.focus(); setValue(form.field, ""); form.field.blur();
    expect(form.field.value).toBe("");
    expect(form.field.getAttribute("aria-invalid")).not.toBe("true");
    expect(saved.max_output_tokens).toBe(8192);
    form.save.click();
    await waitFor(() => !form.save.disabled && operations.replacePluginSettings.mock.calls.length === 3);
    expect(saved).toEqual({ retained: "Keep" });
    expect(operations.replacePluginSettings).toHaveBeenLastCalledWith(expect.objectContaining({
      expectedRevision: "revision-3", settings: { retained: "Keep" },
    }));
    disposers.pop()!(); form.host.remove();
    form = mount();
    await waitFor(() => !form.save.disabled);
    form.field.focus(); form.field.blur();
    expect(form.field.value).toBe("");
    expect(operations.replacePluginSettings).toHaveBeenCalledTimes(3);
  });

  test.each([
    ["malformed JSON", '{"mode":"fast","nested":{"keep":true},', "not valid JSON"],
    ["a non-object document", '[{"mode":"fast"}]', "must be one JSON object"],
    ["an oversized document", JSON.stringify({ mode: "x".repeat(65_536) }), "exceeds the 64 KiB"],
  ])("preserves %s and disables typed edits until the document is repaired", async (_, invalidDraft, issue) => {
    const operations: PluginSettingsOperations = {
      listPluginSettings: vi.fn().mockResolvedValue({ snapshots: [{
        pluginId, revision: "revision-1", settings: { mode: "safe", nested: { keep: true } },
      }] }),
      replacePluginSettings: vi.fn().mockImplementation(async (request) => ({
        pluginId, revision: "revision-2", settings: request.settings,
      })),
    };
    const controller = new AbortController();
    disposers.push(() => controller.abort());
    const host = document.createElement("div");
    document.body.append(host);
    disposers.push(render(() => <ModuleSettingsForm pluginId={pluginId} operations={operations}
      schema={{ type: "object", properties: { mode: { type: "string", title: "Mode" } } }}
      signal={controller.signal} />, host));
    [...host.querySelectorAll<HTMLButtonElement>("button")].find(button => button.textContent === "Settings document")!.click();
    const editor = host.querySelector<HTMLTextAreaElement>('textarea[aria-label="Complete settings document"]')!;
    const mode = host.querySelector<HTMLInputElement>('input[aria-label="Mode"]')!;
    const save = host.querySelector<HTMLButtonElement>('button[type="submit"]')!;
    await waitFor(() => !save.disabled);
    setValue(editor, invalidDraft);
    expect(editor.value).toBe(invalidDraft);
    expect(mode.disabled).toBe(true);
    expect(save.disabled).toBe(true);
    expect(editor.getAttribute("aria-invalid")).toBe("true");
    expect(host.querySelector('[role="alert"]')?.textContent).toContain(issue);

    // A pending input event must not replace an invalid document with a partial object.
    setValue(mode, "overwrite");
    editor.form!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    expect(editor.value).toBe(invalidDraft);
    expect(operations.replacePluginSettings).not.toHaveBeenCalled();

    setValue(editor, '{"mode":"fast","nested":{"keep":true},"extra":[1,2]}');
    expect(mode.disabled).toBe(false);
    expect(mode.value).toBe("fast");
    expect(save.disabled).toBe(false);
    expect(host.querySelector('[role="alert"]')).toBeNull();
    setValue(mode, "custom");
    expect(JSON.parse(editor.value)).toEqual({ mode: "custom", nested: { keep: true }, extra: [1, 2] });
    save.click();
    await waitFor(() => host.textContent!.includes("Settings saved."));
    expect(operations.replacePluginSettings).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      pluginId, expectedRevision: "revision-1", settings: { mode: "custom", nested: { keep: true }, extra: [1, 2] },
    }));
  });
});

function setValue(element: HTMLInputElement | HTMLTextAreaElement, value: string) {
  element.value = value;
  element.dispatchEvent(new Event("input", { bubbles: true }));
}

async function waitFor(predicate: () => boolean) {
  for (let attempt = 0; attempt < 100; attempt++) {
    if (predicate()) return;
    await new Promise(resolve => setTimeout(resolve, 5));
  }
  throw new Error("Settings form did not settle");
}
