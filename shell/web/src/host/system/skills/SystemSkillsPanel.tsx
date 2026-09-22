import { Button } from "@brane-uikit";
import { For, Show, createEffect, createSignal, on, onMount } from "solid-js";
import type { SkillDescriptor, SkillOperations, SkillPackage } from "../../../contracts/agents/skills";
import type { PluginInventory } from "../../../contracts/plugins/pluginSystem";
import { decodeSkillText, encodeSkillBytes } from "../../../bridge/agents/skillsClient";
import "../../../styles/system/system-skills.css";

const template = "---\nname: my-skill\ndescription: Describe when the Agent should use this skill.\n---\n\nWrite the workflow instructions here.\n";

export function SystemSkillsPanel(props: { operations: SkillOperations; inventory?: PluginInventory; onChanged(): void }) {
  const [skills, setSkills] = createSignal<readonly SkillDescriptor[]>([]);
  const [busy, setBusy] = createSignal(false);
  const [feedback, setFeedback] = createSignal("");
  const [draft, setDraft] = createSignal<string>();
  const [selected, setSelected] = createSignal<SkillPackage>();
  const [copy, setCopy] = createSignal(false);
  let folder!: HTMLInputElement;
  let document!: HTMLInputElement;
  let catalogRequest = 0;

  async function refresh() {
    const request = ++catalogRequest;
    const next = await props.operations.list();
    if (request === catalogRequest) setSkills(next);
  }
  async function action(work: () => Promise<void>) {
    setBusy(true); setFeedback("");
    try { await work(); } catch (error) {
      setFeedback(error instanceof Error ? error.message : "Skill operation failed.");
    } finally { setBusy(false); }
  }
  onMount(() => { folder.setAttribute("webkitdirectory", ""); });
  createEffect(on(() => props.inventory, () => { void action(refresh); }));

  async function imported(list: FileList | null) {
    if (!list?.length) return;
    await action(async () => {
      const files: Record<string, string> = {};
      let bytes = 0;
      if (list.length > 256) throw new Error("Import up to 256 files per plugin.");
      for (const file of Array.from(list)) {
        bytes += file.size;
        if (file.size > 1024 * 1024 || bytes > 8 * 1024 * 1024) throw new Error("Import up to 1 MiB per file and 8 MiB per plugin.");
        files[file.webkitRelativePath || file.name] = encodeSkillBytes(new Uint8Array(await file.arrayBuffer()));
      }
      await props.operations.save({ files });
      await refresh(); props.onChanged();
      setFeedback("Installed and available in Agent Profiles. Use $name or /name in a message.");
    });
  }

  async function edit(skill: SkillDescriptor, asCopy: boolean) {
    await action(async () => {
      const value = await props.operations.read(skill.id);
      setSelected(value); setCopy(asCopy || !value.editable);
      setDraft(decodeSkillText(value.files[`${skill.name}/SKILL.md`]!));
    });
  }

  async function save() {
    await action(async () => {
      const current = selected();
      const files = { ...current?.files };
      files[current ? `${current.skill.name}/SKILL.md` : "SKILL.md"] = encodeSkillBytes(new TextEncoder().encode(draft()!));
      await props.operations.save({ files, ...(current && !copy() ? {
        plugin_id: current.skill.plugin_id, expected_manifest_digest: current.skill.manifest_digest,
      } : {}) });
      setDraft(undefined); setSelected(undefined);
      await refresh(); props.onChanged();
      setFeedback("Saved. Future Runs will use this revision; active Runs keep their selected revision.");
    });
  }

  return <section class="system-skills" aria-label="Skills">
    <h3>Skills</h3>
    <p>Enabled skills are available across Agent Profiles. Invoke one with <code>$name</code> or <code>/name</code>, or let the Agent choose a relevant skill. Manage its plugin in the Plugins tab to disable it.</p>
    <div class="system-skills__actions">
      <Button variant="secondary" class="system-action" type="button" disabled={busy()} onClick={() => { setSelected(undefined); setCopy(false); setDraft(template); }}>New skill</Button>
      <Button variant="quiet" class="system-action system-action--quiet" type="button" disabled={busy()} onClick={() => folder.click()}>Import folder</Button>
      <Button variant="quiet" class="system-action system-action--quiet" type="button" disabled={busy()} onClick={() => document.click()}>Import SKILL.md</Button>
      <Button variant="quiet" class="system-action system-action--quiet" type="button" disabled={busy()} onClick={() => void action(refresh)}>Refresh skills</Button>
      <input ref={folder} type="file" multiple hidden onChange={(event) => { void imported(event.currentTarget.files); event.currentTarget.value = ""; }} />
      <input ref={document} type="file" accept=".md" hidden onChange={(event) => { void imported(event.currentTarget.files); event.currentTarget.value = ""; }} />
    </div>
    <Show when={feedback()}><p role="status">{feedback()}</p></Show>
    <Show when={draft() !== undefined}>
      <form onSubmit={(event) => { event.preventDefault(); void save(); }}>
        <label>SKILL.md<textarea class="br-input" aria-label="Skill instructions" rows={14} spellcheck={false} disabled={busy()} value={draft() ?? ""} onInput={(event) => setDraft(event.currentTarget.value)} /></label>
        <p>Use YAML name and description fields above the instructions. Supporting files in this plugin are preserved.</p>
        <div class="system-skills__actions">
          <Button variant="secondary" class="system-action" type="submit" disabled={busy()}>{selected() && !copy() ? "Save revision" : "Create skill plugin"}</Button>
          <Button variant="quiet" class="system-action system-action--quiet" type="button" disabled={busy()} onClick={() => { setDraft(undefined); setSelected(undefined); }}>Cancel</Button>
        </div>
      </form>
    </Show>
    <ul><For each={skills()}>{(skill) => <li>
      <strong>{skill.name}</strong> <span>{skill.description}</span>
      <small> {skill.plugin_id} · {skill.plugin_version}</small>{" "}
      <Button variant="quiet" class="system-action system-action--quiet" type="button" disabled={busy()} onClick={() => void edit(skill, false)}>Open</Button>{" "}
      <Button variant="quiet" class="system-action system-action--quiet" type="button" disabled={busy()} onClick={() => void edit(skill, true)}>Copy</Button>
    </li>}</For></ul>
    <Show when={!skills().length && !busy()}><p>No enabled skills yet. Import a skill folder or create your first skill.</p></Show>
  </section>;
}
