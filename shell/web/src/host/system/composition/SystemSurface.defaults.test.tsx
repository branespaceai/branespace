// @vitest-environment jsdom
import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, expect, test, vi } from "vitest";

import type { AgenticRunDefaultsSource } from "../../../contracts/agents/agenticRunDefaults";

const captured = vi.hoisted(() => ({ profiles: undefined as Record<string, unknown> | undefined }));
vi.mock("../profiles/catalog/SystemProfilesPanel", () => ({ SystemProfilesPanel: (props: Record<string, unknown>) => {
  captured.profiles = props;
  return document.createElement("div");
} }));
vi.mock("../../../bridge/plugins/pluginSystemClient", () => ({
  fetchActivatedSettingsCatalog: vi.fn().mockRejectedValue(new Error("No catalog fixture")),
  fetchContractProfiles: vi.fn().mockRejectedValue(new Error("No catalog fixture")),
  fetchPluginInventory: vi.fn().mockRejectedValue(new Error("No catalog fixture")),
}));
import { SystemSurface } from "./SystemSurface";

let dispose: (() => void) | undefined;
afterEach(() => { dispose?.(); dispose = undefined; captured.profiles = undefined; document.body.replaceChildren(); });

test("Profiles receives the exact shared defaults source and module-navigation callback", () => {
  const first = source(7);
  const next = source(11);
  const [defaults, setDefaults] = createSignal<AgenticRunDefaultsSource | undefined>(first);
  const navigate = vi.fn();
  const host = document.createElement("div");
  document.body.append(host);
  dispose = render(() => <SystemSurface pluginSettings={undefined} pluginLifecycle={undefined}
    agenticRunDefaults={defaults()} onOpenAgenticSettings={navigate} />, host);
  expect(captured.profiles?.agenticRunDefaults).toBe(first);
  expect(captured.profiles?.onOpenAgenticSettings).toBe(navigate);
  (captured.profiles?.onOpenAgenticSettings as () => void)();
  expect(navigate).toHaveBeenCalledOnce();
  setDefaults(undefined);
  expect(captured.profiles?.agenticRunDefaults).toBeUndefined();
  setDefaults(next);
  expect(captured.profiles?.agenticRunDefaults).toBe(next);
  for (const current of [first, next]) {
    expect(current.getSnapshot).not.toHaveBeenCalled();
    expect(current.refresh).not.toHaveBeenCalled();
    expect(current.subscribe).not.toHaveBeenCalled();
  }
});

test("Profiles gets no substituted defaults or navigation when bindings are unavailable", () => {
  const host = document.createElement("div");
  document.body.append(host);
  dispose = render(() => <SystemSurface pluginSettings={undefined} pluginLifecycle={undefined} />, host);
  expect(captured.profiles?.agenticRunDefaults).toBeUndefined();
  expect(captured.profiles?.onOpenAgenticSettings).toBeUndefined();
});

function source(revision: number) {
  return {
    getSnapshot: vi.fn(() => ({ revision, defaults: {
      computerAllowance: revision, delegationLifetimeSeconds: 600, responseOperators: null,
    } })),
    refresh: vi.fn<AgenticRunDefaultsSource["refresh"]>(),
    subscribe: vi.fn<AgenticRunDefaultsSource["subscribe"]>(),
  } satisfies AgenticRunDefaultsSource;
}
