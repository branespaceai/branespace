import { Button, Icon } from "@brane-uikit";
import { For, Show, createMemo, createSignal, onCleanup, onMount } from "solid-js";
import { withDeadline } from "../../../../composition/lifecycle";
import { RoutingProfileMutationError, type RoutingCandidate, type RoutingChoices, type RoutingProfile, type RoutingProfileOperations } from "../../../../contracts/routing/routingProfiles";
import { UiAlert } from "../../../ui/UiPrimitives";
import { providerDisplayName, providerOptionLabel } from "../../../ui/providerLabels";
import { ProfileCheckbox, ProfileSelect, ProfileTextField } from "../configuration/ProfileControls";
import { ProfileBasicsFields, ProfileReview, ProfileWizard, type ProfileRunType } from "../configuration/ProfileWizard";

type Destination = RoutingChoices["destinations"][number];
type DestinationIdentity = Pick<RoutingCandidate, "family" | "presetId">;
const sameDestination = (left: DestinationIdentity, right: DestinationIdentity) =>
  left.presetId === right.presetId && left.family === right.family;

function destinationLabel({ displayName, modelId }: Destination) {
  return displayName === modelId || displayName.endsWith(` ${modelId}`) || displayName.endsWith(`(${modelId})`)
    ? displayName : `${displayName} · ${modelId}`;
}

export function RoutingProfileEditor(props: {
  readonly operations: RoutingProfileOperations;
  readonly profile?: RoutingProfile;
  readonly initialStep?: "basics" | "destinations";
  readonly name?: string;
  readonly onSaved: (profile: RoutingProfile) => void;
  readonly onCancel: () => void;
  readonly onInspectSaved: () => void;
  readonly onBusyChange: (busy: boolean) => void;
  readonly onSelectFamily?: (family: ProfileRunType, name: string) => void;
  readonly onOpenModuleSettings?: (pluginId: string) => void;
}) {
  const [name, setName] = createSignal(props.profile?.displayName ?? props.name ?? "");
  const [provider, setProvider] = createSignal(props.profile?.routerProviderId ?? "");
  const [candidates, setCandidates] = createSignal<readonly RoutingCandidate[]>(props.profile?.candidates ?? []);
  const [fallback, setFallback] = createSignal(props.profile?.fallbackAlias ?? "");
  const [compactionId, setCompactionId] = createSignal(props.profile?.compactionProviderId ?? "");
  const [strategy, setStrategy] = createSignal<"compact" | "recent">(props.profile?.contextStrategy ?? "compact");
  const [recentTokens, setRecentTokens] = createSignal(String(props.profile?.recentContextTokens ?? 20_000));
  const [timeout, setTimeout] = createSignal(String(props.profile?.preparationTimeoutSeconds ?? 300));
  const compactor = () => choices()?.compactionProviders?.find(item => item.providerId === compactionId());
  const contextIssue = () => router()?.classifier && !compactor() ? "Choose a context compaction provider." :
    !Number.isSafeInteger(Number(recentTokens())) || Number(recentTokens()) < 1 ? "Enter a positive recent-context token limit." :
    !Number.isInteger(Number(timeout())) || Number(timeout()) < 1 || Number(timeout()) > 3600 ? "Enter a preparation time budget from 1 to 3600 seconds." : undefined;
  const [choices, setChoices] = createSignal<RoutingChoices>();
  const [step, setStep] = createSignal<string>(props.initialStep ?? "basics");
  const [busy, setBusy] = createSignal(false);
  const [error, setError] = createSignal<string>();
  const [unknown, setUnknown] = createSignal(false);
  let destinations!: HTMLElement;
  let disposed = false;
  let active: AbortController | undefined;
  onCleanup(() => { disposed = true; active?.abort(); props.onBusyChange(false); });
  onMount(() => void load());
  async function load() {
    active?.abort();
    const request = active = new AbortController();
    setError(undefined);
    try {
      const result = await withDeadline(props.operations.listChoices({ signal: request.signal }), 8_000, "Routing choices");
      if (disposed || active !== request || request.signal.aborted) return;
      setChoices(result);
      // The router plugin and context provider can change independently of the saved profile.
      const saved = props.profile, current = router();
      if (step() === "destinations" && saved && (!current || current.routerPluginId !== saved.routerPluginId ||
        current.routerManifestDigest !== saved.routerManifestDigest || current.routerRuntimeArtifactRevision !== saved.routerRuntimeArtifactRevision ||
        current.routerSettingsRevision !== saved.routerSettingsRevision || contextIssue() ||
        (compactor()?.providerPluginId ?? null) !== (saved.compactionProviderPluginId ?? null))) {
        setStep("basics");
      }
    } catch { request.abort(); if (!disposed && active === request) setError("Routing choices could not be read. Refresh to try again."); }
  }
  const router = () => choices()?.routers.find(item => item.routerProviderId === provider());
  const routerOptions = () => {
    const routers = (choices()?.routers ?? []).map(item => ({ providerId: item.routerProviderId, providerPluginId: item.routerPluginId, displayName: item.displayName }));
    return routers.map(item => ({ value: item.providerId, label: providerOptionLabel(item, routers) }));
  };
  const currentDestination = (candidate: RoutingCandidate) => choices()?.destinations.find(item => sameDestination(item, candidate));
  const unavailable = createMemo(() => choices() ? candidates().filter(item => !currentDestination(item)) : []);
  const destinationName = (candidate: RoutingCandidate) => currentDestination(candidate)?.displayName ?? `Destination ${candidates().indexOf(candidate) + 1}`;
  const fallbackName = () => {
    const candidate = candidates().find(item => item.alias === fallback());
    return candidate ? destinationName(candidate) : "Ask me to choose";
  };
  const selectedCandidate = (item: Destination) => candidates().find(candidate => sameDestination(candidate, item));
  const versionUpdates = createMemo(() => {
    const updates = new Map<string, Destination>();
    for (const candidate of candidates()) {
      const current = currentDestination(candidate);
      if (current && current.presetRevision !== candidate.presetRevision) updates.set(candidate.alias, current);
    }
    return updates;
  });
  const nameIssue = () => !name().trim() ? "Name this profile." : !boundedText(name().trim(), 128) ? "The profile name must be valid text of at most 128 UTF-8 bytes." : undefined;
  const destinationIssue = () => {
    if (!candidates().length) return "Choose at least one destination profile.";
    if (!choices()) return "Load the destination profiles to continue.";
    if (unavailable().length) return "Remove unavailable destinations to continue.";
    if (candidates().some(item => !boundedText(item.description, 4096) || item.description !== item.description.trim())) {
      return "Each purpose description must be valid text of at most 4,096 UTF-8 bytes, without leading or trailing whitespace.";
    }
  };
  const issue = () => nameIssue() ?? contextIssue() ?? (!router() ? "Choose an available router." : destinationIssue()) ??
    (versionUpdates().size ? "Review the updated destinations before saving." : undefined);
  function goToStep(id: string) {
    setStep(id === "review" && (!choices() || unavailable().length || versionUpdates().size) ? "destinations" : id);
  }
  function useCurrentVersions() {
    const updates = versionUpdates();
    setCandidates(items => items.map(item => {
      const current = updates.get(item.alias);
      return current ? { ...item, presetRevision: current.presetRevision } : item;
    }));
  }
  function removeDestination(alias: string) {
    setCandidates(items => items.filter(item => item.alias !== alias));
    if (alias === fallback()) setFallback("");
  }
  function toggleDestination(selected: Destination, checked: boolean) {
    const existing = selectedCandidate(selected);
    if (!checked) {
      if (existing) removeDestination(existing.alias);
      return;
    }
    if (existing || candidates().length >= 32) return;
    let number = 1;
    while (candidates().some(item => item.alias === `profile_${number}`)) number += 1;
    setCandidates(items => [...items, { alias: `profile_${number}`, family: selected.family, presetId: selected.presetId, presetRevision: selected.presetRevision, description: "" }]);
  }
  async function save() {
    if (busy() || unknown() || issue()) return;
    const request = active = new AbortController();
    setBusy(true); props.onBusyChange(true); setError(undefined);
    try {
      const input = { displayName: name().trim(), routerProviderId: provider(), candidates: candidates(), fallbackAlias: fallback() || null, compactionProviderId: compactor()?.providerId ?? null, compactionProviderPluginId: compactor()?.providerPluginId ?? null, contextStrategy: strategy(), recentContextTokens: Number(recentTokens()), preparationTimeoutSeconds: Number(timeout()), signal: request.signal };
      const result = await withDeadline(props.profile ? props.operations.replaceProfile({ ...input, profileId: props.profile.profileId, expectedRevision: props.profile.revision }) : props.operations.createProfile(input), 60_000, "Save routing profile");
      if (!disposed && !request.signal.aborted) props.onSaved(result.profile);
    } catch (cause) {
      request.abort();
      if (disposed) return;
      const failure = cause instanceof RoutingProfileMutationError ? cause : new RoutingProfileMutationError("outcome_unknown");
      setUnknown(failure.state === "outcome_unknown"); setError(failure.message);
    } finally { if (!disposed) { setBusy(false); props.onBusyChange(false); } }
  }
  return <ProfileWizard step={step()} onStep={goToStep} editing={!!props.profile} busy={busy()} canFinish={!issue() && !unknown()} finishIssue={issue()}
    onFinish={() => void save()} onCancel={props.onCancel} finishLabel="Save and review access" saveNotice="Save these exact choices, then review routing and destination compaction permissions together. Saving alone grants no access. If authorization is interrupted, reopen the saved profile to resume its review."
    steps={[{ id: "basics", title: "Name and router", description: "Choose a plugin to select from your saved profiles.", issue: nameIssue() ?? contextIssue() ?? (!router() ? "Choose a router." : undefined) },
      { id: "destinations", title: "Destination profiles", description: "Choose profiles and describe when the router should use each one.", issue: destinationIssue(),
        nextAction: versionUpdates().size ? { label: versionUpdates().size === 1 ? "Use current version and continue" : "Use current versions and continue", onClick: useCurrentVersions } : undefined },
      { id: "review", title: "Review profile", description: "Routing uses only these exact saved revisions.", issue: issue() }]}
    notices={<><Show when={error()}>{message => <UiAlert severity="warning">{message()}</UiAlert>}</Show><Show when={unknown()}><Button variant="secondary" onClick={props.onInspectSaved}>Inspect saved profiles</Button></Show></>}>
    <Show when={step() === "basics"}>
      <ProfileBasicsFields name={name()} onName={setName} family="routing" disabled={busy()} onFamily={props.onSelectFamily ? family => props.onSelectFamily?.(family, name()) : undefined} />
      <ProfileSelect label="Router" value={provider()} required disabled={busy()} options={routerOptions()} onChange={setProvider} />
      <Show when={router()?.classifier}>
        <ProfileSelect label="Context compaction" value={compactionId()} required disabled={busy()} options={(choices()?.compactionProviders ?? []).map(item => ({ value: item.providerId, label: providerDisplayName(item.providerId, item.providerPluginId) }))} onChange={setCompactionId} />
        <ProfileSelect label="Routing context strategy" value={strategy()} disabled={busy()} options={[{ value: "compact", label: "Compact when needed" }, { value: "recent", label: "Recent context only (faster)" }]} onChange={value => setStrategy(value as "compact" | "recent")} />
        <Show when={strategy() === "recent"}><ProfileTextField label="Recent context tokens" value={recentTokens()} disabled={busy()} onChange={setRecentTokens} /></Show>
        <ProfileTextField label="Preparation time budget (seconds)" value={timeout()} disabled={busy()} onChange={setTimeout} />
        <p class="profile-wizard__hint">Compaction keeps history through summaries only when the model needs space. Recent context keeps the latest history within your token limit and skips older content without summarizing. Current instructions, message and destination definitions are always preserved.</p>
      </Show>
      <Show when={!choices() || !router()}><Button variant="quiet" onClick={() => void load()}>Refresh router choices</Button></Show>
      <Show when={choices() && !router() && props.profile && provider() === props.profile.routerProviderId}>
        <UiAlert severity="warning">The saved router is unavailable. Check its module settings and required configuration, then refresh router choices.</UiAlert>
        <Show when={props.onOpenModuleSettings}><Button variant="secondary" type="button" onClick={() => props.onOpenModuleSettings?.(props.profile!.routerPluginId)}>Open router settings</Button></Show>
      </Show>
      <Show when={router()}>{selected => <>
        <p class="profile-wizard__hint">Classifier: {selected().classifier ? `${providerDisplayName(selected().classifier!.providerId, selected().classifier!.providerPluginId)} (${selected().classifier!.modelId})` : "No classifier selected"}. The router’s model and instructions are configured in its module settings.</p>
        <Show when={props.onOpenModuleSettings}><Button variant="secondary" type="button" onClick={() => props.onOpenModuleSettings?.(selected().routerPluginId)}>Open router settings</Button></Show>
      </>}</Show>
    </Show>
    <Show when={step() === "destinations"}>
      <section ref={destinations} class="routing-destinations" aria-label="Destination profiles" tabIndex={-1}>
        <For each={unavailable()}>{item =>
          <UiAlert severity="warning" class="routing-destinations__notice">
            <div class="routing-destinations__repair" role="group" aria-label={destinationName(item)}>
              <div>
                <strong>{destinationName(item)} is unavailable</strong>
                <Show when={item.description}><div class="routing-destinations__purpose">“{item.description}”</div></Show>
                <div>{fallback() === item.alias ? "Removing it also clears the fallback." : "Remove it from this routing profile to continue."}</div>
              </div>
              <Button type="button" variant="secondary" disabled={busy()} aria-label={`Remove ${destinationName(item)}`}
                onClick={() => { removeDestination(item.alias); destinations.focus(); }}><Icon name="minus" />Remove destination</Button>
            </div>
          </UiAlert>
        }</For>
        <Show when={versionUpdates().size > 0}>
          <UiAlert severity="info" title={versionUpdates().size === 1 ? "One destination profile has changed" : `${versionUpdates().size} destination profiles have changed`}>
            <p>Review the current models below. Your descriptions and fallback carry over when you save.</p>
            <ul aria-label="Updated destination profiles"><For each={[...versionUpdates().values()]}>{item => <li>{destinationLabel(item)}</li>}</For></ul>
          </UiAlert>
        </Show>
        <Show when={!choices() && error()}><Button type="button" variant="quiet" onClick={() => void load()}>Refresh router choices</Button></Show>
        <Show when={choices()?.destinations.length === 0}><UiAlert severity="info">Create a Basic Inference or current Agent profile first.</UiAlert></Show>
        <Show when={choices()?.destinations.length}>
          <div>
            <div class="routing-destinations__head" aria-hidden="true"><span>Profile</span><span>When to use</span></div>
            <ul class="routing-destinations__list" aria-label="Available destination profiles">
              <For each={choices()?.destinations}>{item =>
                <li>
                  <ProfileCheckbox label={destinationLabel(item)} checked={!!selectedCandidate(item)}
                    disabled={busy() || (candidates().length >= 32 && !selectedCandidate(item))} onChange={checked => toggleDestination(item, checked)} />
                  <Show when={selectedCandidate(item)}>{candidate =>
                    <ProfileTextField label="When to use" ariaLabel={`When to use ${item.displayName}`} placeholder="Describe the tasks for this profile"
                      maxLength={4096} value={candidate().description} disabled={busy()}
                      onChange={description => setCandidates(items => items.map(entry => entry.alias === candidate().alias ? { ...entry, description } : entry))} />
                  }</Show>
                </li>
              }</For>
            </ul>
          </div>
        </Show>
        <ProfileSelect label="If the router is unsure" value={fallback()} disabled={busy()} onChange={setFallback}
          description="Errors and denied access never trigger this fallback."
          options={[{ value: "", label: "Leave unresolved for me to choose" }, ...candidates().map(item => ({
            value: item.alias, label: destinationName(item), disabled: !currentDestination(item),
          }))]} />
      </section>
    </Show>
    <Show when={step() === "review"}><ProfileReview items={[{ label: "Name", value: name() }, { label: "Type", value: "Router" }, { label: "Context strategy", value: strategy() === "compact" ? "Compact when needed" : `Recent ${recentTokens()} tokens` }, { label: "Preparation budget", value: `${timeout()} seconds` }, { label: "Router", value: router()?.displayName ?? "" }, ...candidates().map(item => {
      const current = currentDestination(item);
      return { label: current ? destinationLabel(current) : destinationName(item), value: item.description || "No purpose description" };
    }), { label: "Uncertain decision", value: fallbackName() }]} /></Show>
  </ProfileWizard>;
}

function boundedText(value: string, maximum: number): boolean {
  return new TextEncoder().encode(value).byteLength <= maximum &&
    !Array.from(value).some(character => { const point = character.codePointAt(0)!; return point >= 0xd800 && point <= 0xdfff; });
}
