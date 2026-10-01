import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import type { PluginSettingsOperations } from "../../../contracts/plugins/pluginSettings";
import { ModuleSettingsForm } from "./ModuleSettingsForm";

const disposers: (() => void)[] = [];
const pluginId = "example.engine";

describe("module settings draft integrity", () => {
  afterEach(() => {
    disposers.splice(0).reverse().forEach((dispose) => dispose());
    document.body.replaceChildren();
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
      pluginId, expectedRevision: "revision-1", settings,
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
