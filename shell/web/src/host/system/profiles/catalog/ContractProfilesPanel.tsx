import { Button } from "@brane-uikit";
import { For, Show, createMemo, createSignal } from "solid-js";
import {
  AGENT_RUN_AUTHORITY_PROFILE,
  AGENT_RUN_CAPABILITY,
  COMPUTER_DELEGATION_AUTHORITY_PROFILE,
  COMPUTER_DELEGATION_CAPABILITY,
  type RunControlsOperations,
} from "../../../../contracts/agents/runRequestControls";
import type { ContractProfile, ContractProfileCatalog } from "../../../../contracts/plugins/pluginSystem";
import { CapabilityPolicyPanel } from "../../../runControls/CapabilityPolicyPanel";
import { SystemAgendaDialog } from "../../../ui/SystemAgendaDialog";
import { UiKeyValueTable } from "../../../ui/UiPrimitives";
import { ProfileDisclosure, ProfileIconAction } from "../configuration/ProfileControls";
import { ProfileDialog, ProfileError, humanizeCapability, providerDisplayName } from "./SystemProfilePresentation";
import "./contract-profiles.css";

interface ContractGroup {
  readonly capabilityName: string;
  readonly profiles: readonly ContractProfile[];
}

const POLICY_RESOURCES = [
  { capabilityName: COMPUTER_DELEGATION_CAPABILITY, authorityProfileId: COMPUTER_DELEGATION_AUTHORITY_PROFILE,
    inspect: "inspectPolicy", replace: "replacePolicy" },
  { capabilityName: AGENT_RUN_CAPABILITY, authorityProfileId: AGENT_RUN_AUTHORITY_PROFILE,
    inspect: "inspectAgentPolicy", replace: "replaceAgentPolicy" },
] as const;

interface ContractProfilesPanelProps {
  readonly profiles?: ContractProfileCatalog;
  readonly query?: string;
  readonly loading?: boolean;
  readonly error?: string;
  readonly runControlOperations?: RunControlsOperations;
}

export function ContractProfilesPanel(props: ContractProfilesPanelProps) {
  const [capability, setCapability] = createSignal<string>();
  const [details, setDetails] = createSignal<ContractProfile>();
  const [policyResource, setPolicyResource] = createSignal<typeof POLICY_RESOURCES[number]>();
  const [policySaving, setPolicySaving] = createSignal(false);
  const query = () => (props.query ?? "").trim().toLowerCase();
  const groups = createMemo(() => {
    const grouped = new Map<string, ContractProfile[]>();
    for (const profile of props.profiles?.profiles ?? []) {
      const profiles = grouped.get(profile.capabilityName) ?? [];
      profiles.push(profile);
      grouped.set(profile.capabilityName, profiles);
    }
    return [...grouped].sort(([left], [right]) => left.localeCompare(right)).map(([capabilityName, profiles]) => ({
      capabilityName,
      profiles: profiles.sort((left, right) => left.contractId.localeCompare(right.contractId, undefined, { numeric: true }) ||
        left.profileId.localeCompare(right.profileId) || left.stewardPluginId.localeCompare(right.stewardPluginId)),
    }));
  });
  const selectedCapability = createMemo(() => groups().find(group => group.capabilityName === capability()));
  const visible = createMemo(() => groups().filter(group => group.profiles.some(profile => [
      profile.capabilityName, humanizeCapability(profile.capabilityName), profile.contractId,
      contractVariant(profile), profile.profileId, profile.stewardPluginId,
      providerDisplayName(profile.stewardPluginId, profile.stewardPluginId), profile.mediaType,
      profile.requestSchemaId, profile.responseSchemaId,
    ].join(" ").toLowerCase().includes(query())
  )));
  const visibleProfileCount = () => visible().reduce((total, group) => total + group.profiles.length, 0);
  const policyOperations = () => {
    const resource = policyResource(); const operations = props.runControlOperations;
    return resource && operations ? {
      inspectPolicy: operations[resource.inspect], replacePolicy: operations[resource.replace],
    } : undefined;
  };

  return <section class="profile-inventory contract-profiles" aria-label="Capability contract profiles">
    <Show when={props.error}>{message => <ProfileError message={message()} />}</Show>
    <Show when={props.profiles?.structurallyValid === false}>
      <ProfileError message="Core reports that the capability-contract catalog is structurally invalid." />
    </Show>
    <Show when={props.profiles?.allReferencesResolved === false}>
      <ProfileError message="Core reports unresolved capability-contract references." />
    </Show>
    <Show when={visible().length > 0} fallback={<Show when={!props.loading && props.error === undefined}>
      <p class="system-empty">{query() ? "No capability contracts match your search." : "No capability contract profiles found."}</p>
    </Show>}>
      <div class="system-inventory__scroll profile-inventory__scroll" aria-label="Capability contract profiles table" tabIndex={0}>
        <table class="system-inventory__table profile-inventory__table contract-profiles__table" aria-label="Capability contracts">
          <thead><tr>
            <th scope="col">Capability</th><th scope="col">Profiles</th>
            <th scope="col" class="profile-inventory__actions-heading">Actions</th>
          </tr></thead>
          <tbody><For each={visible()}>{group => <tr>
            <th scope="row"><span class="profile-inventory__name">{humanizeCapability(group.capabilityName)}</span><code>{group.capabilityName}</code></th>
            <td>{group.profiles.length}</td>
            <td><div class="profile-inventory__row-actions">
              <ProfileIconAction icon="eye" label={`View ${humanizeCapability(group.capabilityName)} contracts`}
                onClick={() => setCapability(group.capabilityName)} />
              <Show when={POLICY_RESOURCES.some(resource => resource.capabilityName === group.capabilityName)}>
                <Button variant="secondary" size="small" aria-label={`Policy defaults for ${humanizeCapability(group.capabilityName)}`}
                  onClick={() => setPolicyResource(POLICY_RESOURCES.find(resource => resource.capabilityName === group.capabilityName))}>Policy defaults</Button>
              </Show>
            </div></td>
          </tr>}</For></tbody>
        </table>
      </div>
    </Show>
    <p class="profile-inventory__count">Capabilities: {visible().length}{query() ? ` of ${groups().length}` : ""}
      {" · "}Contract profiles: {visibleProfileCount()}{query() ? ` of ${props.profiles?.profiles.length ?? 0}` : ""}</p>
    <Show when={selectedCapability()}>{group => <CapabilityContractsDialog group={group()}
      onClose={() => setCapability(undefined)} onDetails={setDetails} />}</Show>
    <Show when={details()}>{profile => <ContractDetails profile={profile()} onClose={() => setDetails(undefined)} />}</Show>
    <Show when={policyResource()} keyed>{resource =>
      <SystemAgendaDialog title={`${humanizeCapability(resource.capabilityName)} policy defaults`} size="small"
        description="Review and update the limits published for this capability."
        closeLabel={`Close ${humanizeCapability(resource.capabilityName)} policy defaults`} closeDisabled={policySaving()}
        onClose={() => setPolicyResource(undefined)}>
        <CapabilityPolicyPanel operations={policyOperations()} onSavingChange={setPolicySaving} />
        <ProfileDisclosure title="Policy scope">
          <UiKeyValueTable label={`${humanizeCapability(resource.capabilityName)} policy scope`} compact>
            <tr><th scope="row">Capability</th><td><code>{resource.capabilityName}</code></td></tr>
            <tr><th scope="row">Authority profile</th><td><code>{resource.authorityProfileId}</code></td></tr>
          </UiKeyValueTable>
        </ProfileDisclosure>
      </SystemAgendaDialog>}
    </Show>
  </section>;
}

function CapabilityContractsDialog(props: {
  group: ContractGroup; onClose: () => void; onDetails: (profile: ContractProfile) => void;
}) {
  const title = () => humanizeCapability(props.group.capabilityName);
  return <SystemAgendaDialog title={`${title()} contracts`}
    description={`Declared variants and semantic profiles for ${props.group.capabilityName}.`}
    closeLabel={`Close ${title()} contracts`} onClose={props.onClose}>
    <div class="contract-profiles__details system-inventory__scroll profile-inventory__scroll" tabIndex={0}
      aria-label={`${title()} contracts table`}>
      <table class="contract-profiles__variants" aria-label={`${title()} contract profiles`}>
        <thead><tr><th scope="col">Variant / contract</th><th scope="col">Semantic profile</th><th scope="col">Steward</th>
          <th scope="col" class="profile-inventory__actions-heading">Actions</th></tr></thead>
        <tbody><For each={props.group.profiles}>{profile => <tr>
          <th scope="row"><span class="profile-inventory__name">{contractVariant(profile)}</span><code>{profile.contractId}</code></th>
          <td><code>{profile.profileId}</code></td>
          <td>{providerDisplayName(profile.stewardPluginId, profile.stewardPluginId)}</td>
          <td><div class="profile-inventory__row-actions"><ProfileIconAction icon="eye" label={`View details for ${profile.contractId}`}
            onClick={() => props.onDetails(profile)} /></div></td>
        </tr>}</For></tbody>
      </table>
    </div>
    <p class="profile-inventory__count">Contract profiles: {props.group.profiles.length}</p>
  </SystemAgendaDialog>;
}

/** Use declared identities, so new contract variants need no shell-specific catalogue. */
function contractVariant(profile: ContractProfile): string {
  const prefix = `${profile.capabilityName}.`;
  const suffix = profile.contractId.startsWith(prefix) ? profile.contractId.slice(prefix.length) : profile.contractId;
  const version = /^(?:(.*)\.)?(v\d+)$/.exec(suffix);
  return version ? `${version[1] ? humanizeCapability(version[1]) : "Base"} · ${version[2]}` : humanizeCapability(suffix);
}

function ContractDetails(props: { profile: ContractProfile; onClose: () => void }) {
  return <ProfileDialog title={contractVariant(props.profile)} description={`${humanizeCapability(props.profile.capabilityName)} contract profile`}
    closeLabel="Close capability contract details" onClose={props.onClose}>
    <UiKeyValueTable label="Contract profile information" compact>
      <tr><th scope="row">Capability</th><td><code>{props.profile.capabilityName}</code></td></tr>
      <tr><th scope="row">Contract</th><td><code>{props.profile.contractId}</code></td></tr>
      <tr><th scope="row">Semantic profile</th><td><code>{props.profile.profileId}</code></td></tr>
      <tr><th scope="row">Steward</th><td>{providerDisplayName(props.profile.stewardPluginId, props.profile.stewardPluginId)}</td></tr>
      <tr><th scope="row">Media type</th><td>{props.profile.mediaType}</td></tr>
      <tr><th scope="row">Request schema</th><td><code>{props.profile.requestSchemaId}</code></td></tr>
      <tr><th scope="row">Response schema</th><td><code>{props.profile.responseSchemaId}</code></td></tr>
    </UiKeyValueTable>
    <ProfileDisclosure title="Technical identities">
      <UiKeyValueTable label="Contract identities" compact>
        <tr><th scope="row">Steward plugin</th><td><code>{props.profile.stewardPluginId}</code></td></tr>
        <tr><th scope="row">Contract digest</th><td><code>{props.profile.contractDigest}</code></td></tr>
      </UiKeyValueTable>
    </ProfileDisclosure>
    <div class="profile-subdialog__actions"><Button variant="secondary" onClick={props.onClose}>Done</Button></div>
  </ProfileDialog>;
}
