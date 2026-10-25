import { createEffect, createSignal, onCleanup, untrack, type Accessor } from "solid-js";
import type { AgenticHostOperations, ModelOnlyRunAuthority, ModelOnlyRunAuthorityInput } from "../../contracts/agents/agentic";
import type { OnboardingProviderStatus, OnboardingSnapshot } from "../../contracts/onboarding/onboarding";
import { OnboardingCommandRejectedError } from "../../bridge/onboarding/onboardingClient";
import { profileSupportsSequentialRun, selectableSequentialProfiles } from "../../modules/agentic/profiles/catalog";
import { authorityIsActiveForExecutionProfile, authoritySelection, reviewedAuthoritySelection } from "../../modules/agentic/profiles/presentation";
import type { DiscoveryRole, OnboardingActivity, OnboardingStepIndex } from "./OnboardingWizardView";

export function providerSettings(
  providerKey: string,
  organizationId: string,
  baseUrl: string,
): Readonly<Record<string, string>> {
  const settings: Record<string, string> = {};
  if (providerKey === "openai" && organizationId.trim()) {
    settings.organization_id = organizationId.trim();
  }
  if (providerKey === "ollama" && baseUrl.trim()) {
    settings.base_url = baseUrl.trim();
  }
  return settings;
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

export function initialBaseUrl(
  provider: OnboardingProviderStatus | undefined,
): string {
  if (provider === undefined || provider.defaultConnectionAvailable) return "";
  return provider.suggestedBaseUrl ?? "";
}

export function validateApiKey(
  role: "Inference" | "Embedding",
  provider: OnboardingSnapshot["providers"][number],
  settings: Readonly<Record<string, string>>,
  value: string,
): string | undefined {
  if (!provider.requiredSecretNames.includes("api_key")) return undefined;
  if (value && value !== value.trim()) {
    return `${role} API key must not begin or end with whitespace.`;
  }
  if (value) return undefined;
  if (provider.defaultConnectionAvailable && Object.keys(settings).length === 0) {
    return undefined;
  }
  return `${role} API key is required for ${provider.label}.`;
}

export function message(caught: unknown): string {
  return caught instanceof Error
    ? caught.message
    : "Onboarding could not continue.";
}

export function messageWithoutSecrets(
  caught: unknown,
  secrets: readonly string[],
): string {
  if (caught instanceof OnboardingCommandRejectedError &&
      caught.failureCode === "secret_backend_precondition_unavailable") {
    return new OnboardingCommandRejectedError(caught.failureCode, []).message;
  }
  if (secrets.some((secret) => secret.length > 0)) {
    if (message(caught) === "Onboarding outcome is unknown.") {
      return "Onboarding outcome is unknown.";
    }
    return "Onboarding operation failed without disclosing provider details.";
  }
  return message(caught);
}

/** Read the same default profile and exact grants that the conversation composer uses. */
export function createOnboardingProfileAuthorization(options: {
  active: Accessor<boolean>;
  host: Accessor<AgenticHostOperations | undefined>;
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
      if (!view?.listSequentialCompositionPresets) throw new Error();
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
