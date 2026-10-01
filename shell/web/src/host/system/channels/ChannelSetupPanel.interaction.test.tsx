import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import type { ChannelModule, ChannelNativeStatus, ChannelRoute, ChannelSetupCatalog, ChannelSetupOperations,
  ChannelSetupResult } from "../../../contracts/channels/channelSetup";
import { ChannelSetupPanel } from "./ChannelSetupPanel";

vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} unobserve() {} });
const disposers: (() => void)[] = [];
const module: ChannelModule = { plugin_id: "example.messaging", title: "Example messaging", provider_id: "example.messaging.receive",
  runtime_revision: "runtime-one", manifest_digest: `sha256:${"a".repeat(64)}` };
const native: ChannelNativeStatus = { schema_version: 1, supported: true, helper_state: "identified", message: "Helper identified; messaging access is checked separately.",
  settings_json: '{"helper_path":"/hidden/helper","helper_digest":"sha256:private"}',
  checks: [{ id: "helper", title: "Message helper", state: "ready", detail: "Identified" }],
  actions: [{ id: "permissions", title: "Open privacy settings", description: "Review Mac access", available: true }] };
const destination = { account_id: "account", chat_id: "chat", participant_id: "participant", direction: "self" as const, settings_json: "{}", label: "My phone" };
const route: ChannelRoute = { route_id: "route-one", revision: 1, state: "enabled", plugin_id: module.plugin_id,
  profile_id: "profile-one", profile_revision: "revision-one", chat_label: "My phone", direction: "self",
  allow_submit: true, allow_reply: true, allow_review: true, listener: { state: "listening", message: "Listening" } };

describe("host-owned channel setup", () => {
  afterEach(() => { disposers.splice(0).reverse().forEach(dispose => dispose()); document.body.replaceChildren(); vi.restoreAllMocks(); });

  test("shared setup identifies the host computer while preserving provider-specific facts", async () => {
    const { operations } = mount([route]);
    expect(document.body.textContent).toContain("Checking the host computer…");
    await ready();
    expect(document.body.textContent).toContain("The computer running Branespace hosts the connection.");
    expect(document.body.textContent).toContain("keep the host computer awake");
    button("Pair another conversation").click();
    expect(document.body.textContent).toContain("1. Prepare the host computer");
    expect(document.querySelector('[aria-label="Host computer readiness"]')).not.toBeNull();
    expect(document.body.textContent).toContain("Review Mac access");
    button("Continue").click();
    expect(document.body.textContent).toContain("Final responses and status leave the host computer through the messaging service.");
    expect(document.body.textContent).toContain("Complete action details leave the host computer.");
    expect(vi.mocked(operations.channelSetupCommand).mock.calls.map(call => call[0].operation)).toEqual(["inspect_native"]);
  });

  test("a pairing with an older Profile offers explicit pairing recovery instead of enable", async () => {
    const { operations } = mount([{ ...route, state: "paused", profile_revision: "revision-older" }]);
    await ready();
    expect(document.body.textContent).toContain("Your Agent Profile changed");
    expect(findButton("Review and enable")).toBeUndefined();
    button("Pair again").click();
    expect(document.body.textContent).toContain("Your previous local conversation stays available");
    expect(document.body.textContent).toContain("new local conversation");
    expect(button("Remove and pair again").disabled).toBe(false);
    expect(vi.mocked(operations.channelSetupCommand).mock.calls.map(call => call[0].operation)).toEqual(["inspect_native"]);
    button("Keep pairing").click();
    expect(findButton("Remove and pair again")).toBeUndefined();
  });

  test("certain removal opens a fresh pairing draft while another connection remains", async () => {
    const stale: ChannelRoute = { ...route, state: "paused", profile_revision: "revision-older", direction: "incoming" };
    const other: ChannelRoute = { ...route, route_id: "route-two", chat_label: "Other phone" };
    const { operations, catalog } = mount([stale, other]);
    await ready();
    // A previously edited draft must not supply chat metadata or consent to the replacement.
    button("Pair another conversation").click();
    button("Continue").click();
    button("Choose a conversation").click();
    await waitFor(() => !!findButton("Confirm and continue"));
    button("Confirm and continue").click();
    await waitFor(() => !!document.querySelector('[aria-label="Conversation"]'));
    await choose("Conversation", "My phone");
    await choose("Agent Profile", "Personal Agent");
    document.querySelectorAll<HTMLInputElement>('input[type="checkbox"]').forEach(input => input.click());
    button("Pair again").click();
    await waitFor(() => document.activeElement === document.querySelector('[aria-label="Remove pairing"]'));
    vi.mocked(operations.channelSetupCommand).mockResolvedValueOnce({ status: "ok", message: "Channel revoked.",
      route: { ...stale, state: "revoked", revision: stale.revision + 1 } });
    vi.mocked(operations.listChannelSetup).mockResolvedValue({ ...catalog, routes: [other] });
    button("Remove and pair again").click();
    await waitFor(() => document.activeElement === document.querySelector('[aria-label="Pair a conversation"]'));
    expect(document.body.textContent).toContain("Other phone");
    expect(document.querySelector('[aria-label="Conversation type"]')?.textContent).toContain("Another account");
    expect(document.querySelector('[aria-label="Agent Profile"]')?.textContent).toContain("Personal Agent");
    expect(document.querySelector('[aria-label="Conversation"]')).toBeNull();
    expect([...document.querySelectorAll<HTMLInputElement>('input[type="checkbox"]')].map(input => input.checked)).toEqual([false, false, false]);
    expect(button("Review pairing").disabled).toBe(true);
    expect(vi.mocked(operations.channelSetupCommand).mock.calls.map(call => call[0].operation)).toEqual(["inspect_native", "review_inspect", "confirm", "revoke"]);
    expect(vi.mocked(operations.channelSetupCommand).mock.calls.at(-1)?.[0]).toMatchObject({ routeId: stale.route_id, payload: { expected_revision: stale.revision } });
  });

  test.each(["failed", "unknown", "generic_ok", "wrong_route", "old_revision", "wrong_profile"])("%s removal does not open a replacement draft, even if catalog omits the route", async outcome => {
    const stale: ChannelRoute = { ...route, state: "paused", profile_revision: "revision-older" };
    const { operations, catalog } = mount([stale]);
    await ready();
    button("Pair again").click();
    let result: ChannelSetupResult = { status: "ok", message: "Action handled" };
    if (outcome === "failed") result = { status: "failed", message: "Removal refused. Refresh current state." };
    if (outcome === "unknown") result = { status: "outcome_unknown", message: "Removal is uncertain." };
    if (["wrong_route", "old_revision", "wrong_profile"].includes(outcome)) result = { ...result, route: {
      ...stale, state: "revoked", revision: stale.revision + 1,
      ...(outcome === "wrong_route" ? { route_id: "different-route" } : {}),
      ...(outcome === "old_revision" ? { revision: stale.revision } : {}),
      ...(outcome === "wrong_profile" ? { profile_id: "different-profile" } : {}),
    } };
    vi.mocked(operations.channelSetupCommand).mockResolvedValueOnce(result);
    vi.mocked(operations.listChannelSetup).mockResolvedValue({ ...catalog, routes: [] });
    button("Remove and pair again").click();
    await waitFor(() => !button("Refresh connection").disabled);
    expect(document.querySelector('[aria-label="Pair a conversation"]')).toBeNull();
    expect(vi.mocked(operations.channelSetupCommand).mock.calls.map(call => call[0].operation)).toEqual(["inspect_native", "revoke"]);
    if (outcome === "failed") expect(document.body.textContent).toContain("Removal refused");
    else expect(document.body.textContent).toContain("uncertain outcome");
  });

  test("lost removal response stays uncertain and refresh never repeats it or opens a draft", async () => {
    const { operations, catalog } = mount([{ ...route, state: "paused", profile_revision: "revision-older" }]);
    await ready();
    button("Pair again").click();
    vi.mocked(operations.channelSetupCommand).mockRejectedValueOnce(new Error("private response details"));
    button("Remove and pair again").click();
    await waitFor(() => document.body.textContent!.includes("Pairing removal could not be confirmed"));
    expect(document.body.textContent).not.toContain("private response details");
    vi.mocked(operations.listChannelSetup).mockResolvedValue({ ...catalog, routes: [] });
    button("Refresh connection").click();
    await ready();
    expect(document.querySelector('[aria-label="Pair a conversation"]')).toBeNull();
    expect(document.body.textContent).toContain("uncertain outcome");
    expect(vi.mocked(operations.channelSetupCommand).mock.calls.map(call => call[0].operation)).toEqual(["inspect_native", "revoke", "inspect_native"]);
  });

  test.each(["current", "absent"])("a %s Profile is not falsely labeled changed", async kind => {
    mount([{ ...route, state: "paused" }], undefined, kind === "absent" ? [] : undefined);
    await ready();
    expect(document.body.textContent).not.toContain("Your Agent Profile changed");
    expect(findButton("Pair again")).toBeUndefined();
    expect(button("Review and enable").disabled).toBe(false);
  });

  test("late removal completion after closing cannot refresh or focus another panel", async () => {
    const stale: ChannelRoute = { ...route, state: "paused", profile_revision: "revision-older" };
    const first = mount([stale]);
    await ready();
    const second = mount([stale]);
    await waitFor(() => !findButton("Refresh connection", second.root)!.disabled);
    findButton("Pair again", second.root)!.click();
    await waitFor(() => document.activeElement === second.root.querySelector('[aria-label="Remove pairing"]'));
    expect(first.root.querySelector('[aria-label="Remove pairing"]')).toBeNull();
    let finish!: (result: ChannelSetupResult) => void;
    vi.mocked(second.operations.channelSetupCommand).mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
    findButton("Remove and pair again", second.root)!.click();
    second.close();
    const firstButton = findButton("Pair again", first.root)!;
    firstButton.focus();
    finish({ status: "ok", message: "Removed", route: { ...stale, state: "revoked", revision: stale.revision + 1 } });
    await new Promise(resolve => setTimeout(resolve, 0));
    expect(document.activeElement).toBe(firstButton);
    expect(vi.mocked(second.operations.listChannelSetup)).toHaveBeenCalledTimes(1);
    expect(vi.mocked(first.operations.channelSetupCommand).mock.calls.map(call => call[0].operation)).toEqual(["inspect_native"]);
    expect(first.root.querySelector('[aria-label="Pair a conversation"]')).toBeNull();
  });

  test("pairing uses readable selectors and preserves three independent unchecked consents", async () => {
    const { operations } = mount();
    await ready();
    expect(document.body.textContent).not.toContain("/hidden/helper");
    button("Continue").click();
    expect(document.body.textContent).toContain("Self-chat authorizes every device");
    button("Choose a conversation").click();
    await waitFor(() => !!findButton("Confirm and continue"));
    expect(vi.mocked(operations.channelSetupCommand).mock.calls.map(call => call[0].operation)).toEqual(["inspect_native", "review_inspect"]);
    button("Confirm and continue").click();
    await waitFor(() => !!document.querySelector('[aria-label="Conversation"]'));
    await choose("Conversation", "My phone");
    await choose("Agent Profile", "Personal Agent");
    const consents = [...document.querySelectorAll<HTMLInputElement>('input[type="checkbox"]')];
    expect(consents.map(item => item.checked)).toEqual([false, false, false]);
    consents[0]!.click(); consents[2]!.click();
    expect(button("Review pairing").disabled).toBe(true);
    consents[2]!.click(); consents[1]!.click();
    button("Review pairing").click();
    await waitFor(() => vi.mocked(operations.channelSetupCommand).mock.calls.some(call => call[0].operation === "review_pair"));
    const call = vi.mocked(operations.channelSetupCommand).mock.calls.find(call => call[0].operation === "review_pair")![0];
    expect(call.payload).toMatchObject({ destination, profile_id: "profile-one", profile_revision: "revision-one",
      allow_submit: true, allow_reply: true, allow_review: false });
    expect(call.payload).not.toHaveProperty("host_policy");
  });

  test.each([
    { reason: "expired", message: "The selected Agent's MCP tool check expired. Discover tools in Connections, then review pairing again." },
    { reason: "unknown", message: "Pairing review did not start. The tool refresh result is unknown. Inspect the connection's Tools setup before continuing." },
  ])("$reason tool readiness preserves choices and clears on a later explicit review", async ({ message }) => {
    const { operations } = mount();
    await ready();
    button("Continue").click();
    button("Choose a conversation").click();
    await waitFor(() => !!findButton("Confirm and continue"));
    button("Confirm and continue").click();
    await waitFor(() => !!document.querySelector('[aria-label="Conversation"]'));
    await choose("Conversation", "My phone");
    await choose("Agent Profile", "Personal Agent");
    const consents = [...document.querySelectorAll<HTMLInputElement>('input[type="checkbox"]')];
    consents[0]!.click(); consents[1]!.click();
    vi.mocked(operations.channelSetupCommand).mockResolvedValueOnce({ status: "failed", message });
    button("Review pairing").click();
    await waitFor(() => document.body.textContent!.includes(message));
    expect(document.body.textContent).not.toContain("This action is unavailable");
    expect(document.body.textContent).not.toContain("uncertain outcome");
    expect(document.querySelector('[aria-label="Conversation"]')?.textContent).toContain("My phone");
    expect(document.querySelector('[aria-label="Agent Profile"]')?.textContent).toContain("Personal Agent");
    expect(findButton("Confirm and continue")).toBeUndefined();
    expect(vi.mocked(operations.channelSetupCommand).mock.calls.filter(call => call[0].operation === "review_pair")).toHaveLength(1);
    expect(vi.mocked(operations.channelSetupCommand).mock.calls.filter(call => call[0].operation === "confirm")).toHaveLength(1);
    await waitFor(() => !button("Review pairing").disabled);
    button("Review pairing").click();
    await waitFor(() => !!findButton("Confirm and continue"));
    expect(document.body.textContent).not.toContain(message);
    expect(document.body.textContent).not.toContain("uncertain outcome");
    expect(vi.mocked(operations.channelSetupCommand).mock.calls.filter(call => call[0].operation === "review_pair")).toHaveLength(2);
    expect(vi.mocked(operations.channelSetupCommand).mock.calls.filter(call => call[0].operation === "confirm")).toHaveLength(1);
  });

  test("native actions require a separate trusted review and cancel performs no effect", async () => {
    const { operations } = mount();
    await ready();
    button("Open privacy settings").click();
    await waitFor(() => !!findButton("Confirm and continue"));
    expect(document.body.textContent).toContain("Local Mac action");
    expect(document.activeElement).toBe(document.querySelector('[aria-label="Review channel action"]'));
    button("Back").click();
    expect(vi.mocked(operations.channelSetupCommand).mock.calls.some(call => call[0].operation === "confirm")).toBe(false);
  });

  test("a lost conversation-list response shows read recovery without implying a message effect", async () => {
    const { operations } = mount();
    await ready();
    button("Continue").click();
    button("Choose a conversation").click();
    await waitFor(() => !!findButton("Confirm and continue"));
    vi.mocked(operations.channelSetupCommand).mockRejectedValueOnce(new Error("private backend exception"));
    button("Confirm and continue").click();
    await waitFor(() => document.body.textContent!.includes("Could not load conversations"));
    expect(document.body.textContent).toContain("Use Back to check the host computer's channel setup");
    expect(document.body.textContent).not.toContain("uncertain outcome");
    expect(document.body.textContent).not.toContain("private backend exception");
    expect(document.querySelector('[aria-label="Conversation"]')).toBeNull();
    expect(button("Review pairing").disabled).toBe(true);
    expect(vi.mocked(operations.channelSetupCommand).mock.calls.filter(call => call[0].operation === "confirm")).toHaveLength(1);

    // A new explicit review can read again; the failed confirmation is never replayed.
    button("Choose a conversation").click();
    await waitFor(() => !!findButton("Confirm and continue"));
    button("Confirm and continue").click();
    await waitFor(() => !!document.querySelector('[aria-label="Conversation"]'));
    expect(document.body.textContent).not.toContain("Could not load conversations");
    expect(vi.mocked(operations.channelSetupCommand).mock.calls.map(call => call[0].operation))
      .toEqual(["inspect_native", "review_inspect", "confirm", "review_inspect", "confirm"]);
  });

  test("a known conversation-list failure preserves its actionable explanation", async () => {
    mount([], { status: "failed", message: "Messages read access is unavailable. Review Full Disk Access." });
    await ready();
    button("Continue").click();
    button("Choose a conversation").click();
    await waitFor(() => !!findButton("Confirm and continue"));
    button("Confirm and continue").click();
    await waitFor(() => document.body.textContent!.includes("Messages read access is unavailable"));
    expect(document.body.textContent).not.toContain("uncertain outcome");
    expect(button("Review pairing").disabled).toBe(true);
  });

  test("an empty conversation list explains eligibility and how to populate it", async () => {
    mount([], { status: "ok", message: "Choose a direct conversation.", destinations: [] });
    await ready();
    button("Continue").click();
    expect(document.body.textContent).toContain("Only direct conversations with complete account and participant details are listed");
    button("Choose a conversation").click();
    await waitFor(() => !!findButton("Confirm and continue"));
    button("Confirm and continue").click();
    await waitFor(() => document.body.textContent!.includes("No eligible direct conversations were found"));
    expect(document.body.textContent).toContain("open or create a direct conversation, then choose a conversation again");
    expect(document.querySelector('[aria-label="Conversation"]')).toBeNull();
    expect(document.body.textContent).not.toContain("uncertain outcome");
    expect(button("Review pairing").disabled).toBe(true);
  });

  test("a failed conversation read preserves uncertainty from an earlier native action", async () => {
    const { operations } = mount();
    await ready();
    button("Open privacy settings").click();
    await waitFor(() => !!findButton("Confirm and continue"));
    vi.mocked(operations.channelSetupCommand).mockRejectedValueOnce(new Error("native response lost"));
    button("Confirm and continue").click();
    await waitFor(() => document.body.textContent!.includes("uncertain outcome"));
    expect(document.querySelectorAll('[data-tone="warning"]')).toHaveLength(1);
    button("Continue").click();
    button("Choose a conversation").click();
    await waitFor(() => !!findButton("Confirm and continue"));
    vi.mocked(operations.channelSetupCommand).mockRejectedValueOnce(new Error("read response lost"));
    button("Confirm and continue").click();
    await waitFor(() => document.body.textContent!.includes("Could not load conversations"));
    expect(document.body.textContent).toContain("uncertain outcome");
    expect(document.querySelectorAll('[data-tone="warning"]')).toHaveLength(1);
    expect(vi.mocked(operations.channelSetupCommand).mock.calls.filter(call => call[0].operation === "confirm")).toHaveLength(2);
  });

  test("closing the dialog does not pause or revoke the backend listener", async () => {
    const { operations, close } = mount([route]);
    await ready();
    expect(document.body.textContent).toContain("You can close this window");
    expect(document.body.textContent).toContain("!brane Hello");
    expect(document.body.textContent).toContain("!brane /status");
    close();
    expect(vi.mocked(operations.channelSetupCommand).mock.calls.map(call => call[0].operation)).toEqual(["inspect_native"]);
  });

  test("a possibly sent test stays uncertain; refresh never resends it", async () => {
    const { operations } = mount([route], { status: "outcome_unknown", message: "Delivery acknowledgement lost" });
    await ready();
    button("Send test message").click();
    await waitFor(() => !!findButton("Confirm and continue"));
    button("Confirm and continue").click();
    await waitFor(() => document.body.textContent!.includes("uncertain outcome"));
    expect(button("Send test message").disabled).toBe(true);
    expect(document.querySelectorAll('[data-tone="warning"]')).toHaveLength(1);
    expect(document.body.textContent).toContain("Delivery acknowledgement lost");
    button("Refresh connection").click();
    await ready();
    expect(vi.mocked(operations.channelSetupCommand).mock.calls.filter(call => call[0].operation === "confirm")).toHaveLength(1);
    expect(document.body.textContent).toContain("uncertain outcome");
    expect(document.body.textContent).toContain("Delivery acknowledgement lost");
  });

  test("a lost confirmation response never causes a second confirmation", async () => {
    const { operations } = mount([route]);
    await ready();
    vi.mocked(operations.channelSetupCommand).mockImplementation(async options => {
      if (options.operation === "confirm") throw new Error("private backend exception");
      return reviewResult("Send a test message");
    });
    button("Send test message").click();
    await waitFor(() => !!findButton("Confirm and continue"));
    button("Confirm and continue").click();
    await waitFor(() => document.body.textContent!.includes("uncertain outcome"));
    expect(document.body.textContent).not.toContain("private backend exception");
    expect(vi.mocked(operations.channelSetupCommand).mock.calls.filter(call => call[0].operation === "confirm")).toHaveLength(1);
  });

  test("uncertainty without a provider explanation still blocks another test message", async () => {
    mount([route], { status: "outcome_unknown", message: "" });
    await ready();
    button("Send test message").click();
    await waitFor(() => !!findButton("Confirm and continue"));
    button("Confirm and continue").click();
    await waitFor(() => document.body.textContent!.includes("uncertain outcome"));
    expect(button("Send test message").disabled).toBe(true);
    expect(document.querySelectorAll('[data-tone="warning"]')).toHaveLength(1);
  });

  test("a successful action stays completed when a later status read fails", async () => {
    const { operations } = mount([route], { status: "ok", message: "Test accepted" });
    await ready();
    button("Send test message").click();
    await waitFor(() => !!findButton("Confirm and continue"));
    vi.mocked(operations.listChannelSetup).mockRejectedValueOnce(new Error("read failed"));
    button("Confirm and continue").click();
    await waitFor(() => document.body.textContent!.includes("current connection status could not be read"));
    expect(document.body.textContent).not.toContain("uncertain outcome");
    expect(vi.mocked(operations.channelSetupCommand).mock.calls.filter(call => call[0].operation === "confirm")).toHaveLength(1);
  });
});

function reviewResult(title: string): ChannelSetupResult {
  return { status: "review_required", message: "Review this action", review: { review_id: "review-one", title,
    items: [{ label: "Action", value: "Local Mac action" }], expires_seconds: 300 } };
}
function mount(routes: readonly ChannelRoute[] = [], confirmed?: ChannelSetupResult, profiles?: ChannelSetupCatalog["profiles"]) {
  const catalog: ChannelSetupCatalog = { modules: [module], profiles: profiles ?? [{ profile_id: "profile-one", revision: "revision-one", title: "Personal Agent" }], routes };
  const operations: ChannelSetupOperations = {
    listChannelSetup: vi.fn().mockResolvedValue(catalog),
    channelSetupCommand: vi.fn().mockImplementation(async options => {
      if (options.operation === "inspect_native") return { status: "ok", message: "Mac checked", native };
      if (options.operation === "confirm") return confirmed ?? { status: "ok", message: "Conversations read", destinations: [destination] };
      return reviewResult("Review channel action");
    }),
  };
  const controller = new AbortController();
  const root = document.createElement("div"); document.body.append(root);
  const dispose = render(() => <ChannelSetupPanel module={module} operations={operations} signal={controller.signal} />, root);
  const close = () => { controller.abort(); dispose(); };
  disposers.push(close);
  return { operations, close, catalog, root };
}
function findButton(label: string, owner: Document | HTMLElement = document) { return [...owner.querySelectorAll<HTMLButtonElement>("button")].find(button => button.textContent?.trim() === label); }
function button(label: string) { const found = findButton(label); if (!found) throw new Error(`Missing ${label}`); return found; }
async function ready() { await waitFor(() => findButton("Refresh connection")?.disabled === false && document.body.textContent!.includes("Mac checked")); }
async function waitFor(predicate: () => boolean) { for (let i = 0; i < 100; i++) { if (predicate()) return; await new Promise(resolve => setTimeout(resolve, 5)); } throw new Error("Channel UI did not settle"); }
async function choose(label: string, text: string) {
  const trigger = document.querySelector<HTMLButtonElement>(`[aria-label="${label}"]`)!;
  trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
  await waitFor(() => !![...document.querySelectorAll('[role="option"]')].find(item => item.textContent === text));
  const option = [...document.querySelectorAll<HTMLElement>('[role="option"]')].find(item => item.textContent === text)!;
  option.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true }));
  option.dispatchEvent(new MouseEvent("pointerup", { bubbles: true }));
  option.click();
  await waitFor(() => trigger.textContent?.includes(text) === true);
}
