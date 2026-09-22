import { profileControl, profileOptions, chooseProfileOption } from "./profileTestControls";
import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, expect, test, vi } from "vitest";
import { ProfileMemoryFields } from "./ProfileMemoryFields";
import type { AgenticProviderCatalog } from "../../../../contracts/agents/agentic";

let dispose: (() => void) | undefined;
afterEach(() => {
  dispose?.();
  document.body.replaceChildren();
});
function fixture() {
  const [mode, setMode] = createSignal<"disabled" | "bound">("disabled");
  const [recall, setRecall] = createSignal("");
  const [observe, setObserve] = createSignal("");
  const [scope, setScope] = createSignal("");
  const host = document.createElement("div");
  document.body.append(host);
  const providers: AgenticProviderCatalog = {
    runtimeStarted: true,
    lifecycleError: null,
    activationError: null,
    agentProviders: [],
    modelProviders: [],
    embeddingProviders: [],
    memoryRecallProviders: [
      {
        providerId: "memory.recall",
        providerPluginId: "memory.plugin",
        capabilityName: "memory.recall",
        riskClass: "low",
      },
    ],
    memoryObserveProviders: [
      {
        providerId: "memory.observe",
        providerPluginId: "memory.plugin",
        capabilityName: "memory.observe",
        riskClass: "medium",
      },
    ],
    memoryRevectorizeProviders: [
      {
        providerId: "memory.rebuild",
        providerPluginId: "memory.plugin",
        capabilityName: "memory.revectorize",
        riskClass: "high",
      },
    ],
  };
  const preview = vi
    .fn()
    .mockResolvedValue({
      resultState: "compatible",
      jobId: null,
      latestJobId: null,
    });
  dispose = render(
    () => (
      <ProfileMemoryFields
        providers={providers}
        management={{
          collections: [
            {
              pluginId: "memory.plugin",
              providerId: "memory.rebuild",
              scopeId: "work",
              profileNames: ["Work"],
            },
            {
              pluginId: "another.plugin",
              providerId: "another.rebuild",
              scopeId: "private",
              profileNames: ["Other"],
            },
          ],
          embeddingProfiles: [],
          operations: { previewMemoryRebuild: preview } as never,
          settings: {
            listPluginSettings: vi
              .fn()
              .mockResolvedValue({
                snapshots: [
                  { pluginId: "memory.plugin", revision: "r1", settings: {} },
                ],
              }),
          } as never,
        }}
        mode={mode()}
        recallId={recall()}
        observeId={observe()}
        scope={scope()}
        onMode={setMode}
        onProvider={(r, o) => {
          setRecall(r);
          setObserve(o);
        }}
        onScope={setScope}
      />
    ),
    host,
  );
  const enable = () =>
    host.querySelectorAll<HTMLInputElement>('input[type="radio"]')[1]!.click();
  const select = () => profileControl(host, "Choose Memory collection");
  const choose = (value: string) => chooseProfileOption(select(), value);
  return { host, enable, select, choose, scope, observe, preview };
}
test("Memory starts off, then selects a matching learning provider and offers only this plugin's collections", () => {
  const { host, enable, select, scope, observe } = fixture();
  expect(host.textContent).toContain("conversations remain saved");
  enable();
  expect(scope()).toBe("default");
  expect(observe()).toBe("memory.observe");
  expect(profileOptions(select()).map(item => item.querySelector("[data-part=item-label]")?.textContent ?? item.textContent)).toEqual([
    "default · Shared collection",
    "work",
    "Create a separate collection…",
  ]);
});
test("a separate collection is named without database setup and an existing one can be reused", () => {
  const { host, enable, choose, scope } = fixture();
  enable();
  choose("new");
  expect(scope()).toBe("");
  const input = host.querySelector<HTMLInputElement>(
    '[aria-label="Memory collection"]',
  )!;
  input.value = "Výskum";
  input.dispatchEvent(new Event("input", { bubbles: true }));
  expect(scope()).toBe("Výskum");
  expect(host.textContent).toContain(
    "Created when the first memory is retained",
  );
  choose(JSON.stringify("work"));
  expect(scope()).toBe("work");
  expect(
    host.querySelector('input[aria-label="Memory collection"]'),
  ).toBeNull();
});
test("collection inspection is explicit and uses the selected draft collection", async () => {
  const { host, enable, choose, preview } = fixture();
  enable();
  choose(JSON.stringify("work"));
  expect(preview).not.toHaveBeenCalled();
  [...host.querySelectorAll<HTMLButtonElement>("button")]
    .find((item) => item.textContent === "Check or manage this collection")!
    .click();
  await vi.waitFor(() =>
    expect(preview).toHaveBeenCalledExactlyOnceWith({
      memoryProviderId: "memory.rebuild",
      memoryScopeId: "work",
      expectedSettingsRevision: "r1",
    }),
  );
  expect(document.body.textContent).toContain("no rebuild is needed");
});
