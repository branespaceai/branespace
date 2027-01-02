import type { SkillDescriptor, SkillOperations } from "../../../contracts/agents/skills";

export interface SkillToken { start: number; end: number; marker: "$" | "/"; query: string }

const DOLLAR_AMOUNT = /^\d+(?:\.\d*)?(?:[kmbt]|[mbt]n)?$/i;

export function skillToken(text: string, caret: number): SkillToken | undefined {
  const before = text.slice(0, caret);
  const match = /(?:^|\s)(\$|\/)([a-z0-9_.:-]*)$/i.exec(before);
  if (!match) return;
  const start = caret - match[2]!.length - 1;
  if (match[1] === "/" && text.slice(0, start).trim()) return;
  if (match[1] === "$" && (DOLLAR_AMOUNT.test(match[2]!) || /^[A-Z_][A-Z0-9_]*$/.test(match[2]!))) return;
  // Do not suggest invocations inside fenced or inline code.
  let fence = "";
  const prose: string[] = [];
  for (const line of before.split("\n")) {
    const marker = /^[ \t]*(`{3,}|~{3,})(.*)$/.exec(line);
    if (fence) {
      if (marker && marker[1]![0] === fence[0] && marker[1]!.length >= fence.length && !marker[2]!.trim()) fence = "";
    } else if (marker) fence = marker[1]!;
    else prose.push(line);
  }
  if (fence || (prose.join("\n").match(/(?<!`)`(?!`)/g)?.length ?? 0) % 2) return;
  if (/^\s*>/.test(before.slice(before.lastIndexOf("\n") + 1))) return;
  return { start, end: caret, marker: match[1] as "$" | "/", query: match[2]! };
}

export function bindSkillMentions(goal: HTMLTextAreaElement, operations: Pick<SkillOperations, "list">, signal: AbortSignal): void {
  const list = document.createElement("div");
  list.className = "agentic-skill-suggestions";
  list.id = `${goal.id}-skills`;
  list.setAttribute("role", "listbox");
  list.setAttribute("aria-label", "Available skills");
  list.hidden = true;
  goal.after(list);
  goal.setAttribute("aria-controls", list.id);
  goal.setAttribute("aria-autocomplete", "list");
  let catalog: readonly SkillDescriptor[] = [];
  let matches: readonly SkillDescriptor[] = [];
  let selected = 0;
  let sequence = 0;
  let failure = "";

  function hide() { list.hidden = true; goal.removeAttribute("aria-activedescendant"); }
  function choose(skill: SkillDescriptor) {
    const token = skillToken(goal.value, goal.selectionStart);
    if (!token) return;
    const amount = token.marker === "$" && DOLLAR_AMOUNT.test(skill.name);
    const name = !amount && catalog.filter((entry) => entry.name === skill.name).length === 1 ? skill.name : skill.id;
    goal.setRangeText(`${token.marker}${name} `, token.start, token.end, "end");
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    hide(); goal.focus();
  }
  function render() {
    const token = skillToken(goal.value, goal.selectionStart);
    if (!token) { hide(); return; }
    matches = catalog.filter((skill) => `${skill.name} ${skill.id}`.toLowerCase().includes(token.query.toLowerCase())).slice(0, 8);
    selected = Math.min(selected, Math.max(0, matches.length - 1));
    list.replaceChildren();
    if (!matches.length) {
      list.textContent = failure || "No matching skills. Manage skills in System → Plugins.";
      goal.removeAttribute("aria-activedescendant");
    }
    matches.forEach((skill, index) => {
      const button = document.createElement("button");
      button.className = "br-menu-item";
      button.type = "button"; button.id = `${list.id}-${index}`;
      button.setAttribute("role", "option");
      button.setAttribute("aria-selected", String(index === selected));
      button.textContent = `${skill.name} — ${skill.description}`;
      button.title = skill.id;
      button.addEventListener("mousedown", (event) => event.preventDefault());
      button.addEventListener("click", () => choose(skill));
      list.append(button);
      if (index === selected) goal.setAttribute("aria-activedescendant", button.id);
    });
    list.hidden = false;
  }
  async function refresh() {
    const request = ++sequence;
    try {
      const value = await operations.list(signal);
      if (signal.aborted || request !== sequence) return;
      catalog = value; failure = "";
    } catch {
      if (signal.aborted || request !== sequence) return;
      catalog = []; failure = "Skills are unavailable. Refresh the connection or check Plugins.";
    }
    if (document.activeElement === goal) render();
  }
  goal.addEventListener("focus", () => { void refresh(); }, { signal });
  goal.addEventListener("input", () => { selected = 0; render(); }, { signal });
  goal.addEventListener("click", render, { signal });
  goal.addEventListener("blur", hide, { signal });
  goal.addEventListener("keydown", (event) => {
    if (list.hidden || event.isComposing) return;
    if (event.key === "Escape") { event.preventDefault(); event.stopImmediatePropagation(); hide(); return; }
    if (!matches.length) return;
    if (["Enter", "Tab", "ArrowDown", "ArrowUp"].includes(event.key) && !event.shiftKey && !event.ctrlKey && !event.metaKey) {
      event.preventDefault(); event.stopImmediatePropagation();
      if (event.key === "Enter" || event.key === "Tab") choose(matches[selected]!);
      else { selected = (selected + (event.key === "ArrowDown" ? 1 : matches.length - 1)) % matches.length; render(); }
    }
  }, { signal, capture: true });
  signal.addEventListener("abort", () => list.remove(), { once: true });
  // Restored views mount while hidden. Fetch only when their composer receives
  // focus, so inactive conversations do not contend with the selected view.
}
