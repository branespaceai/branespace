import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import type { AgenticHostOperations, AgenticViewOperations, ModelOnlyRunAuthority } from "../../../../contracts/agents/agentic";
import { defaultCatalog, toolSequentialCatalog, toolAuthority, sequentialPresetV4 } from "../../../../modules/agentic/interactionFixtures/profiles.test.fixture";
import { queryButton } from "../../../../modules/agentic/interactionFixtures/browser.test.fixture";
import { createWorkspaceFixture } from "../../../../modules/agentic/interactionFixtures/workspace.test.fixture";
import { onboardingOperations } from "../../composition/systemSurfaceFixtures";
import { SystemProfilesPanel } from "../catalog/SystemProfilesPanel";
import { chooseProfileOption, profileControl } from "../configuration/profileTestControls";
import { ProfileDetails } from "./RunProfileDetails";
import { AgentProfileAccess } from "./AgentProfileAccess";

vi.mock("../../../../bridge/agents/agenticClient", async importOriginal => ({
  ...(await importOriginal<typeof import("../../../../bridge/agents/agenticClient")>()),
  agenticRuntimeOperations: { listProviders: vi.fn().mockResolvedValue({
    runtimeStarted: true, lifecycleError: null, activationError: null,
    agentProviders: [], modelProviders: [], embeddingProviders: [], memoryRecallProviders: [], memoryObserveProviders: [], compactionProviders: [],
  }) },
}));

const profile = toolSequentialCatalog().presets[0]!;
const states = { leaf_model: "missing", conversation_history: "missing", memory_retention: "missing", memory_embedding: "missing", image_generation: "missing", web_search: "missing" } as const;
const authority = toolAuthority("inspect", "agent.run.sequential.conversation_tools_trusted_host.v4", states);
const allowed: ModelOnlyRunAuthority = { ...authority, state: "active", conjunctionActive: true, requiredGrants: authority.requiredGrants.map(item => ({ ...item, state: "active" })) };
const disposers: (() => void)[] = [];
afterEach(() => { disposers.splice(0).forEach(dispose => dispose()); document.body.replaceChildren(); vi.restoreAllMocks(); vi.useRealTimers(); });
function fixture() {
  const granted = new Set<string>();
  const view = {
    listModelOnlyCompositionPresets: vi.fn<AgenticViewOperations["listModelOnlyCompositionPresets"]>(async () => defaultCatalog()),
    listSequentialCompositionPresets: vi.fn<NonNullable<AgenticViewOperations["listSequentialCompositionPresets"]>>(async () => toolSequentialCatalog()),
    inspectModelOnlyRunAuthority: vi.fn<AgenticViewOperations["inspectModelOnlyRunAuthority"]>(async ({ selection }) => ({ ...(granted.has(selection.executionProfile) ? allowed : authority), executionProfile: selection.executionProfile })),
    grantModelOnlyRunAuthority: vi.fn<AgenticViewOperations["grantModelOnlyRunAuthority"]>(async ({ selection }) => { granted.add(selection.executionProfile); return { ...allowed, operation: "grant", executionProfile: selection.executionProfile }; }),
  };
  const host = { bindAgenticView: vi.fn(() => view as unknown as AgenticViewOperations) } as unknown as AgenticHostOperations;
  return { view, host, granted };
}
function mount(component: () => import("solid-js").JSX.Element) { const node = document.createElement("div"); document.body.append(node); const dispose = render(component, node); disposers.push(dispose); return dispose; }
function button(label: string) { const element = [...document.body.querySelectorAll<HTMLButtonElement>("button")].find(item => (item.getAttribute("aria-label") ?? item.textContent?.trim()) === label); if (!element) throw new Error(`Missing ${label}`); return element; }
async function ready() { await vi.waitFor(() => expect(document.body.querySelector('[aria-label="Agent destination access"]')).not.toBeNull()); }
const allow = "Allow model, context and native tools";

describe("native Agent destination permissions", () => {
  const { renderAgentic } = createWorkspaceFixture();

  test.each(["confirmed", "response lost"])("a fresh conversation rechecks a Settings grant (%s) without sending its draft", async outcome => {
    const { host, view } = fixture();
    let access: Parameters<typeof toolAuthority>[2] = {
      leaf_model: "active", conversation_history: "missing", memory_retention: "active",
      memory_embedding: "missing", image_generation: "active", web_search: "active",
    };
    view.inspectModelOnlyRunAuthority.mockImplementation(async ({ selection }) =>
      toolAuthority("inspect", selection.executionProfile, access));
    view.grantModelOnlyRunAuthority.mockImplementation(async ({ selection }) => {
      access = { ...access, conversation_history: "active", memory_embedding: "active" };
      if (outcome === "response lost") throw new Error("response lost");
      return toolAuthority("grant", selection.executionProfile, access);
    });
    const revokeModelOnlyRunAuthority = vi.fn<AgenticViewOperations["revokeModelOnlyRunAuthority"]>(async ({ selection }) => {
      access = { ...access, memory_embedding: "revoked" };
      return toolAuthority("revoke", selection.executionProfile, access);
    });
    let refresh!: () => void;
    const chat = await renderAgentic({
      ...view, revokeModelOnlyRunAuthority,
      subscribeCoreConfigurationInvalidation: listener => { refresh = listener; return { dispose() {} }; },
    });
    const draft = chat.host.querySelector<HTMLTextAreaElement>("textarea")!;
    draft.value = "Keep this draft.";
    draft.dispatchEvent(new Event("input", { bubbles: true }));
    const send = queryButton(chat.host, "Send")!;
    expect(send.disabled).toBe(true);

    const operations = onboardingOperations({
      listCompositionPresets: view.listModelOnlyCompositionPresets,
      listSequentialCompositionPresets: view.listSequentialCompositionPresets,
      listEmbeddingTargetPresets: async () => ({ presets: [], defaultPresetId: null }),
    });
    const changed = vi.fn(() => refresh());
    mount(() => <SystemProfilesPanel profiles={undefined} loading={false} error={undefined}
      agenticHost={host} operations={operations} onRunProfilesChanged={changed} />);
    const open = await vi.waitFor(() => button(`View details for ${profile.displayName}`));
    open.click(); await ready(); button("Done").click();
    expect(changed).not.toHaveBeenCalled();
    open.click(); await ready(); button(allow).click();
    const message = outcome === "confirmed" ? "Access is allowed for Text." : "Access could not be confirmed";
    await vi.waitFor(() => expect(document.body.textContent).toContain(message));
    expect(changed).not.toHaveBeenCalled();
    const beforeClose = view.inspectModelOnlyRunAuthority.mock.calls.length;
    button("Done").click();
    await vi.waitFor(() => expect(send.disabled).toBe(false));
    expect(view.inspectModelOnlyRunAuthority.mock.calls.length).toBeGreaterThan(beforeClose);
    expect(changed).toHaveBeenCalledOnce();
    expect(chat.host.querySelector<HTMLDetailsElement>(".agentic-run-details")!.hidden).toBe(true);
    expect(revokeModelOnlyRunAuthority).not.toHaveBeenCalled();
    chat.host.querySelector<HTMLButtonElement>(".agentic-authority-management-action")!.click();
    document.querySelector<HTMLButtonElement>('[data-authority-grant-kind="memory_embedding"]')!.click();
    await vi.waitFor(() => expect(chat.host.textContent).toContain("Memory embedding is revoked"));
    expect(send.disabled).toBe(true);
    const beforeRefresh = view.inspectModelOnlyRunAuthority.mock.calls.length;
    refresh();
    await vi.waitFor(() => {
      expect(view.inspectModelOnlyRunAuthority.mock.calls.length).toBeGreaterThan(beforeRefresh);
      expect(chat.host.querySelector<HTMLElement>(".agentic-profile-loading")?.hidden).toBe(true);
    });
    expect(chat.host.textContent).toContain("Conversation context is active");
    expect(chat.host.textContent).toContain("Memory embedding is revoked");
    expect(send.disabled).toBe(true);
    expect(revokeModelOnlyRunAuthority).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ grantKind: "memory_embedding" }));
    expect(view.grantModelOnlyRunAuthority).toHaveBeenCalledOnce();
    expect(draft.value).toBe("Keep this draft.");
    expect(chat.operations.submitAgentSessionTurn).not.toHaveBeenCalled();
  });

  test("the actual Agent details dialog exposes its existing model, history, Memory and native-tool permissions", async () => {
    const { host, view } = fixture();
    const onAccessReview = vi.fn();
    mount(() => <ProfileDetails profile={{ family: "sequential", preset: profile, isDefault: false }} agenticHost={host} onReturn={() => {}} onAccessReview={onAccessReview} />);
    await ready();
    for (const label of ["Model access", "Conversation context", "Memory retention", "Memory embedding", "Image generation", "Web search", "gpt-image-1", "text-embedding-3-small"]) expect(document.body.textContent).toContain(label);
    expect(button(allow).disabled).toBe(false);
    expect(view.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
    button(allow).click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Access is allowed for Text."));
    expect(view.grantModelOnlyRunAuthority).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ selection: expect.objectContaining({
      agentProviderId: profile.agentProviderId, modelId: profile.modelId,
      conversationAuthorityAgentProviderId: defaultCatalog().presets[0]!.agentProviderId,
      memoryScopeId: profile.memoryScopeId, imageGenerationProviderId: profile.imageGenerationProviderId, webSearchProviderId: profile.webSearchProviderId,
      executionProfile: "agent.run.sequential.conversation_tools_trusted_host.v4",
    }) }));
    expect(onAccessReview).toHaveBeenLastCalledWith({ presetId: profile.presetId, presetRevision: profile.revision, state: "allowed", scope: "agent_text" });
    expect(view.inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(3);
  });
  test("selected files require their own contextual review and never inherit text-only approval", async () => {
    const { host, view, granted } = fixture(); const onAccessReview = vi.fn();
    granted.add("agent.run.sequential.conversation_tools_trusted_host.v4");
    mount(() => <AgentProfileAccess profile={profile} host={host} onAccessReview={onAccessReview} />);
    await ready(); expect(document.body.textContent).toContain("Access is allowed for Text.");
    chooseProfileOption(profileControl(document.body, "Conversation input"), "files");
    await vi.waitFor(() => expect(button(allow).disabled).toBe(false));
    expect(document.body.textContent).not.toContain("Access is allowed");
    expect(document.body.textContent).toContain("including the files selected for the prompt");
    expect(view.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
    button(allow).click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Access is allowed for Text and selected files."));
    expect(view.grantModelOnlyRunAuthority).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ selection: expect.objectContaining({ executionProfile: "agent.run.sequential.conversation_contextual_tools_trusted_host.v5" }) }));
    expect(onAccessReview).toHaveBeenLastCalledWith(expect.objectContaining({ scope: "agent_text_and_files", state: "allowed" }));
  });
  test.each([false, true])("the destination model's image input support (%s) sets the default independently of its companion", async supported => {
    const { host, view } = fixture();
    const companions = defaultCatalog();
    view.listModelOnlyCompositionPresets.mockResolvedValue({ ...companions, presets: companions.presets.map(item => ({ ...item, modelId: "different-companion-model", supportsImageInput: !supported })) });
    const destination = { ...profile, supportsImageInput: supported };
    mount(() => <AgentProfileAccess profile={destination} host={host} />); await ready();
    expect(profileControl(document.body, "Conversation input").textContent?.trim()).toBe(supported ? "Text and selected files" : "Text");
    expect(view.inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(supported ? 2 : 1);
    for (const [{ selection }] of view.inspectModelOnlyRunAuthority.mock.calls) {
      expect(selection).toMatchObject({ modelId: profile.modelId, modelProviderId: profile.modelProviderId });
    }
    expect(view.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
  });
  test("Text and selected files explicitly reviews and allows both input modes", async () => {
    const { host, view } = fixture();
    mount(() => <AgentProfileAccess profile={profile} host={host} />); await ready();
    chooseProfileOption(profileControl(document.body, "Conversation input"), "files");
    await vi.waitFor(() => expect(button(allow).disabled).toBe(false));
    expect(document.body.textContent).toContain("both with and without selected files");
    expect(view.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
    button(allow).click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Access is allowed for Text and selected files."));
    expect(view.grantModelOnlyRunAuthority.mock.calls.map(([input]) => input.selection.executionProfile)).toEqual([
      "agent.run.sequential.conversation_tools_trusted_host.v4",
      "agent.run.sequential.conversation_contextual_tools_trusted_host.v5",
    ]);
    chooseProfileOption(profileControl(document.body, "Conversation input"), "text");
    await vi.waitFor(() => expect(document.body.textContent).toContain("Access is allowed for Text."));
    expect(view.grantModelOnlyRunAuthority).toHaveBeenCalledTimes(2);
  });
  test("an existing files-only grant does not pretend text access is allowed or silently add it", async () => {
    const { host, view, granted } = fixture();
    granted.add("agent.run.sequential.conversation_contextual_tools_trusted_host.v5");
    mount(() => <AgentProfileAccess profile={profile} host={host} />); await ready();
    chooseProfileOption(profileControl(document.body, "Conversation input"), "files");
    await vi.waitFor(() => expect(button(allow).disabled).toBe(false));
    expect(document.body.textContent).not.toContain("Access is allowed");
    expect(view.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
    button(allow).click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Access is allowed for Text and selected files."));
    expect(view.grantModelOnlyRunAuthority).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ selection: expect.objectContaining({ executionProfile: "agent.run.sequential.conversation_tools_trusted_host.v4" }) }));
  });
  test.each(["first", "second"])("an uncertain %s grant stops the combined review without replay", async uncertain => {
    const { host, view } = fixture();
    const grant = view.grantModelOnlyRunAuthority.getMockImplementation()!;
    view.grantModelOnlyRunAuthority.mockImplementation(async input => {
      const text = input.selection.executionProfile === "agent.run.sequential.conversation_tools_trusted_host.v4";
      if (text === (uncertain === "first")) throw new Error("uncertain fixture outcome");
      return grant(input);
    });
    mount(() => <AgentProfileAccess profile={profile} host={host} />); await ready();
    chooseProfileOption(profileControl(document.body, "Conversation input"), "files");
    await vi.waitFor(() => expect(button(allow).disabled).toBe(false)); button(allow).click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("command was not repeated"));
    expect(view.grantModelOnlyRunAuthority).toHaveBeenCalledTimes(uncertain === "first" ? 1 : 2);
    expect(document.body.textContent).not.toContain("Access is allowed");
  });
  test("scope drift after the first confirmation stops before granting the second scope", async () => {
    const { host, view, granted } = fixture();
    const inspect = view.inspectModelOnlyRunAuthority.getMockImplementation()!;
    view.inspectModelOnlyRunAuthority.mockImplementation(async input => ({
      ...await inspect(input), bindingDigest: granted.size ? "changed-after-first-grant" : "original-binding",
    }));
    mount(() => <AgentProfileAccess profile={profile} host={host} />); await ready();
    chooseProfileOption(profileControl(document.body, "Conversation input"), "files");
    await vi.waitFor(() => expect(button(allow).disabled).toBe(false)); button(allow).click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("permissions changed while confirming access"));
    expect(view.grantModelOnlyRunAuthority).toHaveBeenCalledOnce();
    expect(document.body.textContent).not.toContain("Access is allowed");
  });
  test.each(["missing", "changed", "unavailable", "ambiguous companion", "historical"])("a %s destination cannot acquire authority", async scenario => {
    const { host, view } = fixture();
    if (scenario === "missing") view.listSequentialCompositionPresets.mockResolvedValue({ defaultPresetId: null, presets: [] });
    if (scenario === "changed") view.listSequentialCompositionPresets.mockResolvedValue({ defaultPresetId: null, presets: [{ ...profile, revision: "new-revision" }] });
    if (scenario === "unavailable") view.listSequentialCompositionPresets.mockResolvedValue({ defaultPresetId: null, presets: [{ ...profile, availability: "unavailable" }] });
    if (scenario === "ambiguous companion") {
      const companion = defaultCatalog().presets[0]!;
      view.listModelOnlyCompositionPresets.mockResolvedValue({ defaultPresetId: null, presets: [companion, { ...companion, presetId: "another", agentProviderId: "different-agent" }] });
    }
    mount(() => <AgentProfileAccess profile={scenario === "historical" ? sequentialPresetV4() : profile} host={host} />);
    await vi.waitFor(() => expect(document.body.textContent).toContain("This Agent could not be reviewed"));
    expect(view.inspectModelOnlyRunAuthority).not.toHaveBeenCalled(); expect(view.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
  });
  test("a replaced profile is rechecked before an explicit grant", async () => {
    const { host, view } = fixture();
    mount(() => <AgentProfileAccess profile={profile} host={host} />); await ready();
    view.listSequentialCompositionPresets.mockResolvedValue({ defaultPresetId: null, presets: [{ ...profile, revision: "new-revision" }] });
    button(allow).click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Access could not be confirmed"));
    expect(view.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
  });
  test("changed scope digests require reviewing the new recipients before a second explicit Allow", async () => {
    const { host, view } = fixture();
    mount(() => <AgentProfileAccess profile={profile} host={host} />); await ready();
    view.inspectModelOnlyRunAuthority.mockImplementation(async ({ selection }) => ({ ...authority, executionProfile: selection.executionProfile, bindingDigest: "changed-binding" }));
    button(allow).click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Review the updated recipients"));
    expect(view.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
    button(allow).click(); await vi.waitFor(() => expect(view.grantModelOnlyRunAuthority).toHaveBeenCalledOnce());
  });
  test.each(["grant", "readback"])("uncertain %s never reports success or repeats the grant", async scenario => {
    const { host, view } = fixture(); const onAccessReview = vi.fn();
    mount(() => <AgentProfileAccess profile={profile} host={host} onAccessReview={onAccessReview} />); await ready();
    if (scenario === "grant") view.grantModelOnlyRunAuthority.mockRejectedValue(new Error("private provider detail"));
    else view.inspectModelOnlyRunAuthority.mockResolvedValueOnce(authority).mockRejectedValue(new Error("private provider detail"));
    button(allow).click(); await vi.waitFor(() => expect(document.body.textContent).toContain("Access could not be confirmed"));
    expect(view.grantModelOnlyRunAuthority).toHaveBeenCalledOnce();
    expect(document.body.textContent).not.toContain("private provider detail");
    expect(document.body.textContent).not.toContain("Access is allowed");
    expect(onAccessReview).toHaveBeenLastCalledWith(expect.objectContaining({ state: "unavailable" }));
    view.inspectModelOnlyRunAuthority.mockResolvedValue(allowed);
    button("Refresh destination permissions").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Access is allowed for Text."));
    expect(view.grantModelOnlyRunAuthority).toHaveBeenCalledOnce();
  });
  test("a changed recipient at readback is not shown as completed approval", async () => {
    const { host, view } = fixture();
    mount(() => <AgentProfileAccess profile={profile} host={host} />); await ready();
    view.inspectModelOnlyRunAuthority.mockResolvedValueOnce(authority).mockResolvedValueOnce({ ...allowed, bindingDigest: "changed-binding" });
    button(allow).click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("permissions changed while confirming access"));
    expect(document.body.textContent).not.toContain("Access is allowed");
    expect(document.body.querySelector('[aria-current="step"]')?.textContent).toContain("Allow permissions");
  });
  test("an incomplete native-tool review cannot expose an Allow button", async () => {
    const { host, view } = fixture();
    view.inspectModelOnlyRunAuthority.mockResolvedValue({ ...allowed, requiredGrants: allowed.requiredGrants.slice(0, -1) });
    mount(() => <AgentProfileAccess profile={profile} host={host} />);
    await vi.waitFor(() => expect(document.body.textContent).toContain("This Agent could not be reviewed"));
    expect(document.body.textContent).not.toContain(allow); expect(view.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
  });
  test("closing during catalog loading cancels the read and never inspects or grants later", async () => {
    const { host, view } = fixture(); let finish!: (value: ReturnType<typeof toolSequentialCatalog>) => void;
    view.listSequentialCompositionPresets.mockImplementation(() => new Promise(resolve => { finish = resolve; }));
    const dispose = mount(() => <AgentProfileAccess profile={profile} host={host} />);
    await vi.waitFor(() => expect(view.listSequentialCompositionPresets).toHaveBeenCalledOnce());
    dispose(); finish(toolSequentialCatalog()); await new Promise(resolve => window.setTimeout(resolve, 0));
    expect(view.listSequentialCompositionPresets.mock.calls[0]![0]!.signal!.aborted).toBe(true);
    expect(view.inspectModelOnlyRunAuthority).not.toHaveBeenCalled(); expect(view.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
  });
  test("catalog and authority reads have separate deadlines on a slower storage provider", async () => {
    vi.useFakeTimers();
    const { host, view } = fixture();
    view.listSequentialCompositionPresets.mockImplementation(() => new Promise(resolve => window.setTimeout(() => resolve(toolSequentialCatalog()), 7_500)));
    view.inspectModelOnlyRunAuthority.mockImplementation(() => new Promise(resolve => window.setTimeout(() => resolve(authority), 7_500)));
    mount(() => <AgentProfileAccess profile={profile} host={host} />);
    await vi.advanceTimersByTimeAsync(7_500);
    expect(view.inspectModelOnlyRunAuthority).toHaveBeenCalledOnce();
    await vi.advanceTimersByTimeAsync(7_500);
    expect(document.body.querySelector('[aria-label="Agent destination access"]')).not.toBeNull();
    expect(button(allow).disabled).toBe(false);
    expect(document.activeElement?.textContent).toBe("Destination permissions");
    expect(view.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
  });
  test("a timed-out catalog cannot start a late authority read", async () => {
    vi.useFakeTimers(); const { host, view } = fixture();
    view.listSequentialCompositionPresets.mockImplementation(() => new Promise(resolve => window.setTimeout(() => resolve(toolSequentialCatalog()), 9_000)));
    mount(() => <AgentProfileAccess profile={profile} host={host} />);
    await vi.advanceTimersByTimeAsync(8_000);
    expect(document.body.textContent).toContain("This Agent could not be reviewed");
    await vi.advanceTimersByTimeAsync(1_000);
    expect(view.inspectModelOnlyRunAuthority).not.toHaveBeenCalled(); expect(view.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
  });
  test("combined review serializes slow authority reads with a separate budget for each", async () => {
    vi.useFakeTimers(); const { host, view } = fixture();
    view.inspectModelOnlyRunAuthority.mockImplementation(({ selection }) => new Promise(resolve => window.setTimeout(() => resolve({ ...authority, executionProfile: selection.executionProfile }), 7_500)));
    mount(() => <AgentProfileAccess profile={profile} host={host} />);
    await vi.advanceTimersByTimeAsync(7_500);
    chooseProfileOption(profileControl(document.body, "Conversation input"), "files");
    await vi.advanceTimersByTimeAsync(0);
    expect(view.inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(7_500);
    expect(view.inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(3);
    await vi.advanceTimersByTimeAsync(7_500);
    expect(button(allow).disabled).toBe(false);
    expect(document.body.textContent).toContain("Conversation context · Text");
    expect(document.body.textContent).toContain("Conversation context · With selected files");
    expect(document.body.textContent).not.toContain("could not be reviewed");
  });
});
