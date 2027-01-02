import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import type { AgenticHostOperations, AgenticViewOperations, ModelOnlyRunAuthority } from "../../../../contracts/agents/agentic";
import type { CompositionPreset } from "../../../../contracts/onboarding/onboarding";
import { createAgenticHostOperations } from "../../../../bridge/agents/agenticClient";
import { compositionPresets, modelAuthority, routeClient } from "../../../../bridge/agents/agenticClient.test.fixture";
import { parseCompositionPresetCatalog } from "../../../../bridge/agents/agenticProfileProjections";
import { plugin } from "../../plugins/manager/pluginManager.test.fixture";
import { chooseProfileOption, profileControl } from "../configuration/profileTestControls";
import { ProfileDetails } from "./SystemRunProfilesPanel";
import { BasicProfileAccess } from "./BasicProfileAccess";

const profile: CompositionPreset = { presetId: "basic", revision: "r1", displayName: "Writing", agentProviderId: "engine", agentProviderPluginId: "engine-plugin", modelProviderId: "model", modelProviderPluginId: "model-plugin", modelId: "writer", availability: "available", availabilityReason: null };
const authority: ModelOnlyRunAuthority = {
  operation: "inspect", state: "missing", reason: "Missing", agentProviderId: "engine", agentProviderPluginId: "engine-plugin", modelProviderId: "model", modelProviderPluginId: "model-plugin", modelId: "writer", providerClass: "cloud_api", dataEgressClass: "external", connectionTypeId: null,
  callerPluginId: "engine-plugin", capabilityName: "model.infer", riskClass: "high", executionProfile: "agent.run.single_move.conversation_history.model_only.v1", bindingDigest: "binding",
  requiredGrants: [{ kind: "leaf_model", state: "missing", authorityScopeSchemaId: "model.infer.authority_scope.v1", authorityScopeDigest: "model-scope" }, { kind: "conversation_history", state: "missing", authorityScopeSchemaId: "agent.run.conversation_context_egress_authority_scope.v2", authorityScopeDigest: "context-scope" }],
  conjunctionActive: false, alreadyGranted: false, reactivated: false, grantFound: false, alreadyRevoked: false,
};
const allowed: ModelOnlyRunAuthority = { ...authority, state: "active", conjunctionActive: true, requiredGrants: authority.requiredGrants.map(item => ({ ...item, state: "active" })) };
const disposers: (() => void)[] = [];
afterEach(() => { disposers.splice(0).forEach(dispose => dispose()); document.body.replaceChildren(); vi.restoreAllMocks(); });
function fixture() {
  const granted = new Set<string>();
  const view = {
    listModelOnlyCompositionPresets: vi.fn(async () => ({ defaultPresetId: null, presets: [profile] })),
    inspectModelOnlyRunAuthority: vi.fn<AgenticViewOperations["inspectModelOnlyRunAuthority"]>(async ({ selection }) => ({ ...(granted.has(selection.executionProfile) ? allowed : authority), executionProfile: selection.executionProfile })),
    grantModelOnlyRunAuthority: vi.fn<AgenticViewOperations["grantModelOnlyRunAuthority"]>(async ({ selection }) => { granted.add(selection.executionProfile); return { ...allowed, operation: "grant", executionProfile: selection.executionProfile }; }),
  };
  const host = { bindAgenticView: vi.fn(() => view as unknown as AgenticViewOperations) } as unknown as AgenticHostOperations;
  return { view, host, granted };
}
function mount(component: () => import("solid-js").JSX.Element) { const node = document.createElement("div"); document.body.append(node); disposers.push(render(component, node)); }
function button(label: string) { const element = [...document.body.querySelectorAll<HTMLButtonElement>("button")].find(item => (item.getAttribute("aria-label") ?? item.textContent?.trim()) === label); if (!element) throw new Error(`Missing ${label}`); return element; }
async function ready() { await vi.waitFor(() => expect(document.body.textContent).toContain("Conversation context")); }
const allow = "Allow model and conversation access";

describe("Basic destination independent authority", () => {
  test.each(["confirmed", "changed", "lost", "absent"] as const)("a %s prior approval requires an exact separate revoke before any new access", async outcome => {
    const selected = { ...profile, compactionProviderId: "compact", compactionProviderPluginId: "compact-plugin" };
    const exact: ModelOnlyRunAuthority = { ...authority, requiredGrants: [...authority.requiredGrants,
      { kind: "context_compaction", state: "missing", authorityScopeSchemaId: "context.compact.authority_scope.v1", authorityScopeDigest: "compaction" },
      { kind: "compaction_summary", state: "missing", authorityScopeSchemaId: "model.infer.authority_scope.v1", authorityScopeDigest: "summary" },
    ] };
    let state = exact;
    const view = {
      listModelOnlyCompositionPresets: vi.fn(async () => ({ defaultPresetId: null, presets: [selected] })),
      inspectModelOnlyRunAuthority: vi.fn(async () => state),
      revokeModelOnlyRunAuthority: vi.fn<AgenticViewOperations["revokeModelOnlyRunAuthority"]>(async () => {
        if (outcome === "lost") throw new Error("No acknowledgement");
        if (outcome !== "absent") state = { ...exact, requiredGrants: exact.requiredGrants.map(item =>
          item.kind === "compaction_summary" ? { ...item, state: "revoked" } : item) };
        return { ...state, operation: "revoke", state: "revoked", grantFound: outcome !== "absent" };
      }),
      grantModelOnlyRunAuthority: vi.fn(),
    };
    const onGrantStart = vi.fn();
    mount(() => <BasicProfileAccess profile={selected} onGrantStart={onGrantStart} host={{ bindAgenticView: () => view } as unknown as AgenticHostOperations} />);
    await ready();
    button("After restoring a backup").click();
    expect(onGrantStart).not.toHaveBeenCalled();
    expect(view.revokeModelOnlyRunAuthority).not.toHaveBeenCalled();
    if (outcome === "changed") state = { ...exact, requiredGrants: exact.requiredGrants.map(item =>
      item.kind === "compaction_summary" ? { ...item, state: "active" } : item) };
    const clear = button("Revoke shared access for summary");
    clear.click(); clear.click();
    await vi.waitFor(() => expect(document.body.textContent).toContain({
      confirmed: "Permission revoked for summary", changed: "Permissions changed", lost: "Revocation could not be confirmed", absent: "No prior approval was found",
    }[outcome]));
    if (outcome === "confirmed") expect(document.body.textContent).toContain("Revoked");
    expect(onGrantStart).toHaveBeenCalledTimes(outcome === "changed" ? 0 : 1);
    if (outcome === "changed") expect(view.revokeModelOnlyRunAuthority).not.toHaveBeenCalled();
    else expect(view.revokeModelOnlyRunAuthority).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      selection: expect.objectContaining({ presetId: "basic", expectedPresetRevision: "r1", expectedCompactionScopeDigest: "compaction" }),
      grantKind: "compaction_summary",
    }));
    expect(view.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
  });
  test.each(["files", "replaced"] as const)("revoke preflight respects the %s destination", async outcome => {
    const selected = { ...profile, supportsImageInput: true, compactionProviderId: "compact", compactionProviderPluginId: "compact-plugin" };
    const [current, setCurrent] = createSignal(selected);
    let revoked = false;
    const view = {
      listModelOnlyCompositionPresets: vi.fn(async () => ({ defaultPresetId: null, presets: [current()] })),
      inspectModelOnlyRunAuthority: vi.fn<AgenticViewOperations["inspectModelOnlyRunAuthority"]>(async ({ selection }) => ({
        ...authority, executionProfile: selection.executionProfile, requiredGrants: [
          authority.requiredGrants[0]!,
          { ...authority.requiredGrants[1]!, authorityScopeDigest: selection.executionProfile,
            state: revoked && selection.executionProfile === "agent.run.single_move.conversation_history.contextual.v1" ? "revoked" : "missing" },
          { kind: "context_compaction", state: "missing", authorityScopeSchemaId: "context.compact.authority_scope.v1", authorityScopeDigest: "compaction" },
          { kind: "compaction_summary", state: "missing", authorityScopeSchemaId: "model.infer.authority_scope.v1", authorityScopeDigest: "summary" },
        ],
      })),
      revokeModelOnlyRunAuthority: vi.fn(async () => { revoked = true; return { grantFound: true }; }),
      grantModelOnlyRunAuthority: vi.fn(),
    };
    mount(() => <BasicProfileAccess profile={current()} host={{ bindAgenticView: () => view } as unknown as AgenticHostOperations} />);
    await ready();
    button("After restoring a backup").click();
    let resume!: (value: ModelOnlyRunAuthority) => void;
    const pending = new Promise<ModelOnlyRunAuthority>(resolve => { resume = resolve; });
    if (outcome === "replaced") view.inspectModelOnlyRunAuthority.mockReturnValueOnce(pending);
    button("Revoke shared access for conversation with selected files").click();
    if (outcome === "replaced") {
      await vi.waitFor(() => expect(view.inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(3));
      const { signal } = view.inspectModelOnlyRunAuthority.mock.calls[2]![0];
      setCurrent({ ...selected, revision: "r2" });
      expect(signal?.aborted).toBe(true);
      resume(authority);
      await ready();
      expect(view.revokeModelOnlyRunAuthority).not.toHaveBeenCalled();
      expect(document.body.textContent).not.toContain("Permission revoked");
    } else {
      await vi.waitFor(() => expect(document.body.textContent).toContain("Permission revoked for conversation with selected files"));
      expect(view.revokeModelOnlyRunAuthority).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
        grantKind: "conversation_history", selection: expect.objectContaining({ executionProfile: "agent.run.single_move.conversation_history.contextual.v1" }),
      }));
      expect(button("Revoke shared access for text conversation").disabled).toBe(false);
    }
    expect(view.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
  });

  test("a provider update discovered after inspection replaces the permission prompt", async () => {
    const { host, view } = fixture();
    const [blocked, setBlocked] = createSignal(false);
    const update = { ...plugin(1, { installed: true, enabled: true }), pluginId: profile.modelProviderPluginId,
      name: "Model provider", sourceVersion: "1.1.0" };
    const openPlugin = vi.fn();
    mount(() => <ProfileDetails profile={{ family: "model-only", preset: profile, isDefault: false }}
      agenticHost={host} providerUpdate={blocked() ? update : undefined} onOpenPlugin={openPlugin} />);
    await ready();
    setBlocked(true);
    button("Review plugin update").click();
    expect(openPlugin).toHaveBeenCalledExactlyOnceWith(profile.modelProviderPluginId);
    expect(document.body.textContent).not.toContain(allow);
    expect(view.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
  });
  test("a provider update arriving during a grant preserves the unconfirmed outcome", async () => {
    const { host, view } = fixture();
    const [blocked, setBlocked] = createSignal(false);
    const update = { ...plugin(1), pluginId: profile.modelProviderPluginId };
    view.grantModelOnlyRunAuthority.mockImplementationOnce(async () => {
      setBlocked(true);
      throw new Error("lost response");
    });
    mount(() => <ProfileDetails profile={{ family: "model-only", preset: profile, isDefault: false }}
      agenticHost={host} providerUpdate={blocked() ? update : undefined} />);
    await ready();
    button(allow).click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Access could not be confirmed"));
    expect(view.grantModelOnlyRunAuthority).toHaveBeenCalledOnce();
  });
  test("a manual Text choice survives refresh and a new revision gets its own model default", async () => {
    const { host, view } = fixture();
    const [saved, setSaved] = createSignal({ ...profile, supportsImageInput: true });
    view.listModelOnlyCompositionPresets.mockImplementation(async () => ({ presets: [saved()], defaultPresetId: null }));
    mount(() => <BasicProfileAccess profile={saved()} host={host} />); await ready();
    const input = () => profileControl(document.body, "Conversation input");
    expect(input().textContent).toContain("Text and selected files");
    chooseProfileOption(input(), "text"); await ready();
    setSaved({ ...saved() }); await ready();
    button("Refresh destination permissions").click(); await ready();
    expect(input().textContent?.trim()).toBe("Text");
    expect(document.body.textContent).not.toContain("With selected files");
    setSaved({ ...saved(), revision: "r2" }); await ready();
    expect(input().textContent).toContain("Text and selected files");
    setSaved({ ...saved(), revision: "r3", supportsImageInput: false }); await ready();
    expect(input().textContent?.trim()).toBe("Text");
    expect(view.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
  });
  test.each([
    ["local_runtime", "local_process", "This device"],
    ["cloud_api", "external_provider", "External provider"],
  ] as const)("reviews %s summary calls and sends the exact reviewed compaction digest", async (providerClass, dataEgressClass, destination) => {
    const selected = { ...profile, compactionProviderId: "fixture.compact.default", compactionProviderPluginId: "fixture.compact" };
    const exact = { ...authority, providerClass, dataEgressClass, requiredGrants: [...authority.requiredGrants,
      { kind: "context_compaction" as const, state: "missing" as const, authorityScopeSchemaId: "context.compact.authority_scope.v1" as const, authorityScopeDigest: `sha256:${"c".repeat(64)}` },
      { kind: "compaction_summary" as const, state: "missing" as const, authorityScopeSchemaId: "model.infer.authority_scope.v1" as const, authorityScopeDigest: `sha256:${"d".repeat(64)}` },
    ] };
    let granted = false;
    const state = (): ModelOnlyRunAuthority => granted ? { ...exact, state: "active", conjunctionActive: true,
      requiredGrants: exact.requiredGrants.map(item => ({ ...item, state: "active" })) } : exact;
    const view = {
      listModelOnlyCompositionPresets: vi.fn(async () => ({ defaultPresetId: null, presets: [selected] })),
      inspectModelOnlyRunAuthority: vi.fn(async () => state()),
      grantModelOnlyRunAuthority: vi.fn(async () => { granted = true; return { ...state(), operation: "grant" }; }),
    };
    const host = { bindAgenticView: () => view } as unknown as AgenticHostOperations;
    mount(() => <BasicProfileAccess profile={selected} host={host} />);
    await vi.waitFor(() => expect(document.body.textContent).toContain("Generate context summaries"));
    const row = [...document.querySelectorAll("tr")].find(item => item.querySelector("th")?.textContent === "Data destination");
    expect(row?.querySelector("td")?.textContent).toBe(destination);
    expect(document.body.textContent).toContain("Summaries use separate calls to this model.");
    if (dataEgressClass === "local_process") expect(document.body.textContent).not.toMatch(/charg|cost|bill/i);
    else expect(document.body.textContent).toContain("Providers with usage-based pricing may charge");
    button(allow).click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Model and conversation access is allowed"));
    expect(view.grantModelOnlyRunAuthority).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ selection: expect.objectContaining({
      presetId: profile.presetId, expectedPresetRevision: profile.revision,
      expectedCompactionScopeDigest: exact.requiredGrants[2]!.authorityScopeDigest,
    }) }));
  });
  test.each(["replaced", "missing"])("a %s default does not block exact destination review through the real catalog adapter", async state => {
    const wire = compositionPresets();
    const destination = parseCompositionPresetCatalog(wire).presets[0]!;
    if (state === "replaced") wire.default.preset_revision = `rev_${"f".repeat(32)}`;
    else wire.default.preset_id = `preset_${"f".repeat(32)}`;
    const get = vi.fn(async (path: string) => {
      if (path === "/api/v1/agent-run-composition-presets?limit=100") return wire;
      if (path.startsWith("/api/v1/agent-runs/model-authority?")) return modelAuthority("inspect", "active");
      throw new Error(`Unexpected review read: ${path}`);
    });
    const post = vi.fn(), put = vi.fn(), remove = vi.fn();
    const host = createAgenticHostOperations(routeClient(get, post, put, remove));
    disposers.push(host.clear);
    const onAccessReview = vi.fn();
    mount(() => <BasicProfileAccess profile={destination} host={host.operations} onAccessReview={onAccessReview} />);
    await vi.waitFor(() => expect(document.body.textContent).toContain("Model and conversation access is allowed for Text."));
    expect(parseCompositionPresetCatalog(wire)).toEqual({ defaultPresetId: null, presets: [destination] });
    expect(get.mock.calls.some(([path]) => path.startsWith("/api/v1/agent-runs/model-authority?"))).toBe(true);
    expect(onAccessReview).toHaveBeenLastCalledWith(expect.objectContaining({ presetId: destination.presetId, presetRevision: destination.revision, state: "allowed" }));
    expect(post).not.toHaveBeenCalled(); expect(put).not.toHaveBeenCalled(); expect(remove).not.toHaveBeenCalled();
  });
  test("a stale default cannot make a changed destination eligible for review", async () => {
    const wire = compositionPresets();
    const destination = parseCompositionPresetCatalog(wire).presets[0]!;
    wire.presets[0]!.revision = `rev_${"f".repeat(32)}`;
    const get = vi.fn(async () => wire), put = vi.fn();
    const host = createAgenticHostOperations(routeClient(get, vi.fn(), put));
    disposers.push(host.clear);
    mount(() => <BasicProfileAccess profile={destination} host={host.operations} />);
    await vi.waitFor(() => expect(document.body.textContent).toContain("This exact destination could not be reviewed"));
    expect(get.mock.calls).toHaveLength(1);
    expect(put).not.toHaveBeenCalled();
    expect(document.body.textContent).not.toContain("Model and conversation access is allowed");
  });
  test("malformed defaults and incomplete catalogs still fail validation", () => {
    const wire = compositionPresets();
    expect(() => parseCompositionPresetCatalog({ ...wire, default: { ...wire.default, preset_revision: "invalid" } })).toThrow();
    expect(() => parseCompositionPresetCatalog({ ...wire, next_after_preset_id: wire.presets[0]!.preset_id })).toThrow();
    expect(() => parseCompositionPresetCatalog({ ...wire, presets: [{ ...wire.presets[0]!, model_provider_id: "" }] })).toThrow();
  });
  test("existing Basic details expose exact model and history review, with mutation only on explicit consent", async () => {
    const { view, host } = fixture();
    mount(() => <ProfileDetails profile={{ family: "model-only", preset: profile, isDefault: false }} agenticHost={host} />);
    await ready(); expect(document.body.textContent).toContain("external"); expect(view.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
    button(allow).click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Model and conversation access is allowed for Text."));
    expect(view.grantModelOnlyRunAuthority).toHaveBeenCalledExactlyOnceWith({ selection: { agentProviderId: "engine", expectedAgentProviderPluginId: "engine-plugin", modelProviderId: "model", expectedModelProviderPluginId: "model-plugin", modelId: "writer", executionProfile: "agent.run.single_move.conversation_history.model_only.v1" }, signal: expect.any(AbortSignal) });
    expect(view.inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(3);
  });
  test("selected files use their separate contextual lane and never inherit a text-only grant", async () => {
    const { view, host } = fixture();
    view.inspectModelOnlyRunAuthority.mockImplementation(async ({ selection }) => ({ ...(selection.executionProfile.endsWith("model_only.v1") ? allowed : authority), executionProfile: selection.executionProfile }));
    mount(() => <BasicProfileAccess profile={profile} host={host} />); await ready();
    expect(document.body.textContent).toContain("access is allowed");
    chooseProfileOption(profileControl(document.body, "Conversation input"), "files");
    await vi.waitFor(() => expect(document.body.textContent).toContain(allow));
    expect(document.body.textContent).toContain("including the files selected for the prompt");
    expect(view.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
    button(allow).click(); await vi.waitFor(() => expect(view.grantModelOnlyRunAuthority).toHaveBeenCalledOnce());
    expect(view.grantModelOnlyRunAuthority.mock.calls[0]![0].selection.executionProfile).toBe("agent.run.single_move.conversation_history.contextual.v1");
  });
  test("Text and selected files explicitly approves both exact conversation scopes", async () => {
    const { view, host } = fixture();
    const onAccessReview = vi.fn();
    mount(() => <BasicProfileAccess profile={profile} host={host} onAccessReview={onAccessReview} />); await ready();
    chooseProfileOption(profileControl(document.body, "Conversation input"), "files");
    await vi.waitFor(() => expect(button(allow).disabled).toBe(false));
    button(allow).click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Model and conversation access is allowed for Text and selected files."));
    expect(onAccessReview).toHaveBeenLastCalledWith(expect.objectContaining({ scope: "text_and_files", state: "allowed" }));
    chooseProfileOption(profileControl(document.body, "Conversation input"), "text");
    await vi.waitFor(() => expect(document.body.textContent).toContain("Model and conversation access is allowed for Text."));
    expect(onAccessReview).toHaveBeenLastCalledWith(expect.objectContaining({ scope: "text", state: "allowed" }));
    expect(view.grantModelOnlyRunAuthority.mock.calls.map(([input]) => input.selection.executionProfile)).toEqual([
      "agent.run.single_move.conversation_history.model_only.v1",
      "agent.run.single_move.conversation_history.contextual.v1",
    ]);
  });
  test("a changed saved destination refuses the grant before invoking it", async () => {
    const { view, host } = fixture(); mount(() => <BasicProfileAccess profile={profile} host={host} />); await ready();
    view.listModelOnlyCompositionPresets.mockResolvedValue({ defaultPresetId: null, presets: [{ ...profile, revision: "r2" }] });
    button(allow).click(); await vi.waitFor(() => expect(document.body.textContent).toContain("Access could not be confirmed"));
    expect(view.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
  });
  test("an exact file-message review requested by a caller remains limited to that input", async () => {
    const { host, view } = fixture();
    mount(() => <BasicProfileAccess profile={profile} host={host} inputScope="text_and_files" />);
    await ready(); button(allow).click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("access is allowed"));
    expect(view.grantModelOnlyRunAuthority).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ selection: expect.objectContaining({ executionProfile: "agent.run.single_move.conversation_history.contextual.v1" }) }));
  });
  test("an uncertain first permission stops before another input scope is granted", async () => {
    const { host, view } = fixture();
    view.grantModelOnlyRunAuthority.mockRejectedValue(new Error("unknown"));
    mount(() => <BasicProfileAccess profile={profile} host={host} />); await ready();
    chooseProfileOption(profileControl(document.body, "Conversation input"), "files");
    await vi.waitFor(() => expect(button(allow).disabled).toBe(false)); button(allow).click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("command was not repeated"));
    expect(view.grantModelOnlyRunAuthority).toHaveBeenCalledOnce();
    expect(document.body.textContent).not.toContain("access is allowed");
  });
  test("changed exact permission scopes require a fresh explicit decision", async () => {
    const { view, host } = fixture(); mount(() => <BasicProfileAccess profile={profile} host={host} />); await ready();
    view.inspectModelOnlyRunAuthority.mockResolvedValue({ ...authority, bindingDigest: "changed-binding" });
    button(allow).click(); await vi.waitFor(() => expect(document.body.textContent).toContain("exact permissions changed"));
    expect(view.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
  });
  test("an uncertain grant is never repeated and requires readback", async () => {
    const { view, host } = fixture(); view.grantModelOnlyRunAuthority.mockRejectedValue(new Error("lost response"));
    mount(() => <BasicProfileAccess profile={profile} host={host} />); await ready(); button(allow).click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("command was not repeated"));
    expect(view.grantModelOnlyRunAuthority).toHaveBeenCalledOnce();
    view.inspectModelOnlyRunAuthority.mockResolvedValue(allowed); button("Refresh destination permissions").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("access is allowed")); expect(view.grantModelOnlyRunAuthority).toHaveBeenCalledOnce();
  });
  test("a late post-grant confirmation cannot overwrite a replacement destination review", async () => {
    const { view, host } = fixture(); let finish!: (value: ModelOnlyRunAuthority) => void;
    view.inspectModelOnlyRunAuthority.mockResolvedValueOnce(authority).mockResolvedValueOnce(authority).mockImplementationOnce(() => new Promise(resolve => { finish = resolve; })).mockResolvedValue(authority);
    const [current, setCurrent] = createSignal(profile);
    mount(() => <BasicProfileAccess profile={current()} host={host} />); await ready(); button(allow).click();
    await vi.waitFor(() => expect(view.inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(3));
    const replacement = { ...profile, revision: "r2" }; view.listModelOnlyCompositionPresets.mockResolvedValue({ defaultPresetId: null, presets: [replacement] }); setCurrent(replacement);
    await vi.waitFor(() => expect(view.inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(4)); finish(allowed); await new Promise(resolve => window.setTimeout(resolve, 0));
    expect(document.body.textContent).not.toContain("Model and conversation access is allowed for Text."); expect(button(allow).disabled).toBe(false);
  });
});
