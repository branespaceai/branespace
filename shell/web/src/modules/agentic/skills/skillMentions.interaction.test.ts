import { afterEach, describe, expect, test, vi } from "vitest";
import { bindSkillMentions, skillToken } from "./skillMentions";
import type { SkillDescriptor } from "../../../contracts/agents/skills";

const skill = (plugin: string): SkillDescriptor => ({
  id: `${plugin}:review`, plugin_id: plugin, plugin_version: "0.1.0", name: "review",
  description: "Review code", manifest_digest: `sha256:${"a".repeat(64)}`,
  runtime_artifact_revision: `sha256:${"b".repeat(64)}`,
});

describe("Skill invocation picker", () => {
  afterEach(() => document.body.replaceChildren());
  test("supports both markers and ignores money, paths and quoted code", () => {
    for (const value of ["/review", "/100k", "$local.app:100k", "$3d", "Please $rev", "$local.code:rev", "~~~\n$code\n~~~~\n$rev"]) expect(skillToken(value, value.length)).toBeDefined();
    for (const value of ["/Users/me", "cost $50", "budget $100k", "$1.5m", "$2bn", "$PATH", "escaped \\$rev", "`$rev", "```\n$rev", "~~~\n$rev", "````\n```\n$rev", "> $rev"]) {
      expect(skillToken(value, value.length)).toBeUndefined();
    }
  });

  test("restoring inactive composers does not fetch skills; focusing one reads a fresh catalog", async () => {
    const controller = new AbortController();
    const list = vi.fn().mockResolvedValue([skill("local.first")]);
    const goals = Array.from({ length: 12 }, (_, index) => {
      const goal = document.createElement("textarea");
      goal.id = `restored-goal-${index}`;
      document.body.append(goal);
      bindSkillMentions(goal, { list }, controller.signal);
      return goal;
    });
    await Promise.resolve();
    expect(list).not.toHaveBeenCalled();
    const selected = goals[4]!;
    selected.focus();
    selected.value = "$rev";
    selected.setSelectionRange(4, 4);
    selected.dispatchEvent(new Event("input"));
    await vi.waitFor(() => expect(document.querySelectorAll('[role="option"]')).toHaveLength(1));
    expect(list).toHaveBeenCalledTimes(1);
    selected.blur();
    list.mockResolvedValue([]);
    selected.focus();
    await vi.waitFor(() => expect(document.querySelectorAll('[role="option"]')).toHaveLength(0));
    expect(list).toHaveBeenCalledTimes(2);
    controller.abort();
    selected.blur();
    selected.focus();
    expect(list).toHaveBeenCalledTimes(2);
  });

  test("Enter selects a skill without submitting the conversation; collisions insert qualified identity", async () => {
    const goal = document.createElement("textarea"); goal.id = "goal";
    document.body.append(goal);
    const controller = new AbortController();
    const list = vi.fn().mockResolvedValue([skill("local.first"), skill("local.second")]);
    bindSkillMentions(goal, { list }, controller.signal);
    const submit = vi.fn(); goal.addEventListener("keydown", submit);
    goal.focus(); goal.value = "/rev"; goal.setSelectionRange(4, 4);
    goal.dispatchEvent(new Event("input"));
    await vi.waitFor(() => expect(document.querySelectorAll('[role="option"]')).toHaveLength(2));
    goal.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    expect(goal.value).toBe("/local.first:review ");
    expect(submit).not.toHaveBeenCalled();
    expect(document.querySelector<HTMLElement>('[role="listbox"]')?.hidden).toBe(true);
    controller.abort();
  });

  test("qualifies a selected dollar amount name so it remains an explicit request", async () => {
    const controller = new AbortController();
    const goal = document.createElement("textarea"); goal.id = "goal"; document.body.append(goal);
    const list = async () => [{ ...skill("local.app"), name: "100k", id: "local.app:100k" }];
    bindSkillMentions(goal, { list }, controller.signal);
    goal.focus(); goal.value = "$local.app"; goal.setSelectionRange(10, 10);
    goal.dispatchEvent(new Event("input"));
    await vi.waitFor(() => expect(document.querySelectorAll('[role="option"]')).toHaveLength(1));
    goal.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    expect(goal.value).toBe("$local.app:100k ");
    controller.abort();
  });

  test("refreshes available plugins on focus and inserts a unique short name", async () => {
    const goal = document.createElement("textarea"); goal.id = "goal"; document.body.append(goal);
    const controller = new AbortController();
    const list = vi.fn().mockResolvedValue([skill("local.first")]);
    bindSkillMentions(goal, { list }, controller.signal);
    goal.focus(); goal.value = "$rev"; goal.setSelectionRange(4, 4); goal.dispatchEvent(new Event("input"));
    await vi.waitFor(() => expect(document.querySelectorAll('[role="option"]')).toHaveLength(1));
    goal.dispatchEvent(new KeyboardEvent("keydown", { key: "Tab", bubbles: true, cancelable: true }));
    expect(goal.value).toBe("$review ");
    controller.abort();
  });
});
