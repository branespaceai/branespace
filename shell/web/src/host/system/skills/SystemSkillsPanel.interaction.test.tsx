import { render } from "solid-js/web";
import { createSignal } from "solid-js";
import { afterEach, expect, test, vi } from "vitest";
import { SystemSkillsPanel } from "./SystemSkillsPanel";
import { decodeSkillText, encodeSkillBytes } from "../../../bridge/agents/skillsClient";
import type { SkillDescriptor } from "../../../contracts/agents/skills";
import type { PluginInventory } from "../../../contracts/plugins/pluginSystem";

let dispose: (() => void) | undefined;
afterEach(() => { dispose?.(); document.body.replaceChildren(); });
const skill: SkillDescriptor = {
  id: "local.skills.test:review", plugin_id: "local.skills.test", plugin_version: "0.1.0", name: "review",
  description: "Review code", manifest_digest: `sha256:${"a".repeat(64)}`, runtime_artifact_revision: `sha256:${"b".repeat(64)}`,
};

test("editing keeps supporting resources and sends the expected plugin revision", async () => {
  const encoder = new TextEncoder();
  const files = { "review/SKILL.md": encodeSkillBytes(encoder.encode("ORIGINAL")),
    "review/assets/data.bin": "AAEC/w==" };
  const operations = { list: vi.fn().mockResolvedValue([skill]),
    read: vi.fn().mockResolvedValue({ skill, editable: true, files }), save: vi.fn().mockResolvedValue(undefined) };
  const changed = vi.fn();
  const host = document.createElement("div"); document.body.append(host);
  dispose = render(() => <SystemSkillsPanel operations={operations} onChanged={changed} />, host);
  await vi.waitFor(() => expect(host.textContent).toContain("Review code"));
  [...host.querySelectorAll("button")].find((button) => button.textContent === "Open")!.click();
  await vi.waitFor(() => expect(host.querySelector("textarea")?.value).toBe("ORIGINAL"));
  const input = host.querySelector("textarea")!; input.value = "NEW CONTENT";
  input.dispatchEvent(new Event("input", { bubbles: true }));
  host.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
  await vi.waitFor(() => expect(operations.save).toHaveBeenCalledOnce());
  const saved = operations.save.mock.calls[0]![0] as { files: Record<string, string>; plugin_id: string; expected_manifest_digest: string };
  expect(saved.plugin_id).toBe(skill.plugin_id);
  expect(saved.expected_manifest_digest).toBe(skill.manifest_digest);
  expect(saved.files["review/assets/data.bin"]).toBe(files["review/assets/data.bin"]);
  expect(decodeSkillText(saved.files["review/SKILL.md"]!)).toBe("NEW CONTENT");
  await vi.waitFor(() => expect(changed).toHaveBeenCalledOnce());
});

test("refreshing plugin lifecycle removes disabled skills from the visible list", async () => {
  const [inventory, setInventory] = createSignal<PluginInventory>();
  const operations = { list: vi.fn().mockResolvedValueOnce([skill]).mockResolvedValue([]),
    read: vi.fn(), save: vi.fn() };
  const host = document.createElement("div"); document.body.append(host);
  dispose = render(() => <SystemSkillsPanel operations={operations} inventory={inventory()} onChanged={() => {}} />, host);
  await vi.waitFor(() => expect(host.textContent).toContain("Review code"));
  setInventory({ entries: [] } as unknown as PluginInventory);
  await vi.waitFor(() => expect(host.textContent).toContain("No enabled skills yet"));
  expect(host.textContent).not.toContain("Review code");
});
