import { basicProfileAuthoritySelection, completeBasicAuthority } from "../../../modules/agentic/profiles/basicAuthority";
import { createEffect, createSignal, onCleanup, untrack, type Accessor } from "solid-js";
import type { AgenticHostOperations, ModelOnlyRunAuthority, ModelOnlyRunAuthorityInput } from "../../../contracts/agents/agentic";
import type { OnboardingApplyResult, OnboardingDefaultSelection, OnboardingProviderStatus, OnboardingSnapshot } from "../../../contracts/onboarding/onboarding";
import type { ProviderSelection } from "../providers/providerSelection";
import { ApiClientError } from "../../../bridge/transport/apiClient";
import { OnboardingCommandRejectedError } from "../../../bridge/onboarding/onboardingClient";
import { onboardingFailureMessage } from "../../../bridge/onboarding/onboardingProjections";
import { profileSupportsSequentialRun, selectableSequentialProfiles } from "../../../modules/agentic/profiles/catalog";
import { authorityIsActiveForExecutionProfile, authoritySelection, reviewedAuthoritySelection } from "../../../modules/agentic/profiles/presentation";
import type { DiscoveryRole, OnboardingActivity, OnboardingStepIndex } from "./OnboardingWizardView";

export type PendingDefaults = "defaults" | "review" | OnboardingApplyResult;

/** A read can confirm the current defaults, but cannot prove a connection or extra profile was saved. */
export function savedDefaultsMatch(
  saved: OnboardingSnapshot, pending: PendingDefaults, inference: ProviderSelection, embedding: ProviderSelection,
): boolean {
  if (pending === "review" || saved.state !== "configured" || saved.readinessState !== "ready" ||
      saved.restartRequired || saved.readinessBlockers.length || !saved.hasDefaultPreset || !saved.hasDefaultEmbeddingPreset) return false;
  if (pending !== "defaults" && (saved.defaultInference?.presetId !== pending.inferencePresetId ||
      saved.defaultEmbedding?.presetId !== pending.embeddingPresetId)) return false;
  function matches(role: ProviderSelection, current: OnboardingDefaultSelection | null) {
    const key = role.defaultKey(), provider = role.provider(key);
    return provider?.runtimeLoaded === true && provider.defaultConnectionAvailable && !role.unresolvedSaved() &&
      current?.providerKey === key && current.modelId === role.draft(key).modelId.trim();
  }
  return matches(inference, saved.defaultInference) && matches(embedding, saved.defaultEmbedding);
}

export function discoveryRoleForStep(
  step: OnboardingStepIndex,
): DiscoveryRole | undefined {
  if (step === 1) return "inference";
  if (step === 2) return "embedding";
  return undefined;
}

export function modelDiscoveryActivity(
  roles: readonly DiscoveryRole[],
  inferenceProvider: OnboardingProviderStatus | undefined,
  embeddingProvider: OnboardingProviderStatus | undefined,
): OnboardingActivity {
  if (roles.length !== 1) {
    return {
      kind: "discovering_models",
      label: "Fetching available models from the selected providers…",
    };
  }
  const role = roles[0]!;
  const provider =
    role === "inference" ? inferenceProvider : embeddingProvider;
  return {
    kind: "discovering_models",
    label: `Fetching ${role} models${provider === undefined ? "" : ` from ${provider.label}`}…`,
    role,
    providerKey: provider?.providerKey,
  };
}

export function message(caught: unknown): string {
  return caught instanceof Error
    ? caught.message
    : "Onboarding could not continue.";
}

export function messageWithoutSecrets(
  caught: unknown,
  secrets: readonly string[],
  operation: "prepare" | "apply",
): string {
  const fallback = operation === "prepare"
    ? "Branespace could not confirm the provider connection. Check its status in Plugins and its connection settings before fetching models again."
    : "Branespace could not confirm the setup changes. Check the saved providers and setup status before continuing.";
  if (caught instanceof OnboardingCommandRejectedError) {
    // Reconstruct from the closed set of client messages. The error object may
    // also carry a native diagnostic, even if the form has cleared its secrets.
    return onboardingFailureMessage(caught.failureCode, fallback);
  }
  if (caught instanceof ApiClientError) {
    if (caught.status === 401) {
      return "Browser command authority expired or was replaced. Reload or reopen Branespace in this tab, then review setup before continuing.";
    }
    if (caught.status === 503) {
      return "Onboarding outcome is unknown. Check the saved setup before submitting another change.";
    }
    if (caught.status === 502 || caught.kind === "network") {
      return "Branespace Core could not be reached. Check that Branespace is running, then review the saved setup before trying again.";
    }
    if (caught.status === 422) {
      return "The onboarding request was rejected by Core. Check the selected provider settings and model IDs before trying again.";
    }
  }
  const text = message(caught);
  if (text === "Onboarding outcome is unknown.") {
    return "Onboarding outcome is unknown.";
  }
  if (text === "Command authority unavailable.") {
    return "Browser command authority is unavailable in this tab. Reload or reopen Branespace, then review setup before continuing.";
  }
  if (secrets.some((secret) => secret.length > 0)) {
    return fallback;
  }
  return text;
}

/** Read the same default profile and exact grants that the conversation composer uses. */
export function createOnboardingProfileAuthorization(options: {
  active: Accessor<boolean>;
  host: Accessor<AgenticHostOperations | undefined>;
  chatDefault: Accessor<OnboardingDefaultSelection | null | undefined>;
  changed: () => void;
}) {
  const [authority, setAuthority] = createSignal<ModelOnlyRunAuthority>();
  const [selection, setSelection] = createSignal<ModelOnlyRunAuthorityInput>();
  const [name, setName] = createSignal("");
  const [busy, setBusy] = createSignal(false);
  const [error, setError] = createSignal<string>();
  let sequence = 0;
  let controller: AbortController | undefined;
  const ready = () => !!authority() && !!selection() &&
    authorityIsActiveForExecutionProfile(authority()!, selection()!.executionProfile);

  createEffect(() => {
    const active = options.active();
    const host = options.host();
    options.chatDefault();
    sequence += 1;
    controller?.abort();
    setAuthority(undefined); setSelection(undefined); setBusy(false);
    if (active) untrack(() => void refresh(host));
  });
  onCleanup(() => { sequence += 1; controller?.abort(); });

  async function refresh(host = options.host()): Promise<boolean> {
    const request = ++sequence;
    controller?.abort();
    const current = new AbortController();
    controller = current;
    let timedOut = false;
    const abortRead = () => { timedOut = true; current.abort(); };
    let timeout = window.setTimeout(abortRead, 8_000);
    setBusy(true); setError(undefined); setAuthority(undefined); setSelection(undefined);
    try {
      const view = host?.bindAgenticView({ moduleId: "ai.branespace.shell.onboarding", viewId: "onboarding-permissions" });
      if (!view) throw new Error();
      const chatDefault = options.chatDefault();
      if (chatDefault !== undefined) {
        if (!chatDefault) throw new Error();
        const catalog = await view.listModelOnlyCompositionPresets({ signal: current.signal });
        if (request !== sequence || current.signal.aborted) return false;
        const preset = catalog.presets.find(item => item.presetId === catalog.defaultPresetId &&
          item.presetId === chatDefault.presetId && item.modelProviderId === chatDefault.providerId &&
          item.modelProviderPluginId === chatDefault.providerPluginId && item.modelId === chatDefault.modelId);
        if (!preset || preset.availability !== "available" || !preset.compactionProviderId) throw new Error();
        const exact = basicProfileAuthoritySelection(preset);
        const inspected = await view.inspectModelOnlyRunAuthority({ selection: exact, signal: current.signal });
        if (request !== sequence || current.signal.aborted) return false;
        if (inspected.executionProfile !== exact.executionProfile || !completeBasicAuthority(preset, inspected)) throw new Error();
        setName(preset.displayName); setSelection(exact); setAuthority(inspected);
        return authorityIsActiveForExecutionProfile(inspected, exact.executionProfile);
      }
      if (!view.listSequentialCompositionPresets) throw new Error();
      const [companions, profiles] = await Promise.all([
        view.listModelOnlyCompositionPresets({ signal: current.signal }),
        view.listSequentialCompositionPresets({ signal: current.signal }),
      ]);
      if (request !== sequence || current.signal.aborted) return false;
      const profile = selectableSequentialProfiles(companions, profiles)
        .find(item => item.preset.presetId === profiles.defaultPresetId);
      if (!profile) throw new Error();
      if (!profileSupportsSequentialRun(profile)) {
        setName(profile.preset.displayName);
        setError(`${profile.availabilityReason ?? "The default conversation profile is unavailable."} Review its bindings in Settings → Profiles, then refresh permissions. No authorization was granted.`);
        return false;
      }
      const exact = authoritySelection(profile.companion, profile.preset, 0);
      // Discovery and exact authority are sequential reads. Neither should
      // consume the other's request budget on a slower storage provider.
      window.clearTimeout(timeout);
      timeout = window.setTimeout(abortRead, 8_000);
      const inspected = await view.inspectModelOnlyRunAuthority({ selection: exact, signal: current.signal });
      if (request !== sequence || current.signal.aborted) return false;
      setName(profile.preset.displayName); setSelection(exact); setAuthority(inspected);
      return authorityIsActiveForExecutionProfile(inspected, exact.executionProfile);
    } catch {
      if (request === sequence) setError("The default conversation profile could not be checked. Refresh permissions after reconnecting or reviewing the profile in Settings.");
      return false;
    } finally {
      window.clearTimeout(timeout);
      if (request === sequence) {
        if (timedOut) setError("The profile permission check timed out. Refresh profile permissions to try again. No permissions were changed.");
        setBusy(false);
      }
    }
  }

  async function authorize(): Promise<void> {
    const exact = selection();
    const reviewed = authority();
    const host = options.host();
    if (!host || !exact || !reviewed || busy() || ready()) return;
    const request = ++sequence;
    controller?.abort();
    const current = new AbortController();
    controller = current;
    const timeout = window.setTimeout(() => current.abort(), 12_000);
    setBusy(true); setError(undefined);
    try {
      const view = host.bindAgenticView({ moduleId: "ai.branespace.shell.onboarding", viewId: "onboarding-permissions" });
      if (options.chatDefault() !== undefined) {
        const currentDefault = await view.readChatOnlyPresetId?.({ signal: current.signal });
        if (request !== sequence || current.signal.aborted) return;
        if (!currentDefault || currentDefault !== exact.presetId) {
          setAuthority(undefined); setSelection(undefined);
          setError("The saved chat profile changed. Reopen setup to review its current permissions.");
          return;
        }
      }
      const inspected = await view.inspectModelOnlyRunAuthority({ selection: exact, signal: current.signal });
      if (request !== sequence || current.signal.aborted) return;
      if (inspected.bindingDigest !== reviewed.bindingDigest ||
          JSON.stringify(inspected.requiredGrants.map(item => item.authorityScopeDigest)) !==
          JSON.stringify(reviewed.requiredGrants.map(item => item.authorityScopeDigest))) {
        setAuthority(inspected);
        setError("The exact profile permissions changed. Review the updated destinations before authorizing.");
        return;
      }
      await view.grantModelOnlyRunAuthority({ selection: reviewedAuthoritySelection(exact, inspected), signal: current.signal });
      if (request !== sequence) return;
      if (current.signal.aborted) throw new Error();
      // Reconcile from a read, never repeat a grant whose response was uncertain.
      await refresh();
      options.changed();
    } catch {
      if (request !== sequence) return;
      setAuthority(undefined);
      setError("Profile authorization could not be confirmed. Refresh permissions to check its outcome before deciding again. The command was not repeated.");
    } finally {
      window.clearTimeout(timeout);
      if (request === sequence) setBusy(false);
    }
  }
  return { authority, name, busy, error, ready, refresh, authorize };
}

export type OnboardingProfileAuthorization = ReturnType<typeof createOnboardingProfileAuthorization>;
