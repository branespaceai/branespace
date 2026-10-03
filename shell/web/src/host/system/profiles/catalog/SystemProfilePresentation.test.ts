import { expect, test } from "vitest";
import { providerDisplayName, providerOptionLabel } from "./SystemProfilePresentation";

const pluginId = "ai.branespace.core.agentic_engine";
const providers = ["agent_run", "agent_run.memory_aware", "agent_run.sequential_trusted_host"].map(suffix => ({
  providerPluginId: pluginId,
  providerId: `${pluginId}.${suffix}`,
}));

test("the full engine has a clear label with or without sibling providers", () => {
  const engine = providers[2]!;
  expect(providerOptionLabel(engine, providers)).toBe("Branespace Agentic Engine — Full agentic engine");
  expect(providerOptionLabel(engine, [engine])).toBe("Branespace Agentic Engine — Full agentic engine");
  expect(providerOptionLabel(providers[0]!, providers)).toBe("Branespace Agentic Engine — Agent Run");
  expect(providerOptionLabel(providers[1]!, providers)).toBe("Branespace Agentic Engine — Memory Aware");
});

test("the display alias does not infer another provider's behavior from a matching suffix", () => {
  const other = { providerPluginId: "example.engine", providerId: "example.engine.sequential_trusted_host" };
  expect(providerOptionLabel(other, [other])).not.toContain("Full agentic engine");
  const differentOwner = { ...providers[2]!, providerPluginId: "example.engine" };
  expect(providerOptionLabel(differentOwner, [differentOwner])).not.toContain("Full agentic engine");
});

test("provider names are readable and router names prefer declared metadata", () => {
  expect(providerDisplayName("ai.branespace.provider.openai.default", "ai.branespace.provider.openai")).toBe("OpenAI");
  const router = { providerId: "ai.branespace.profile.router.default", providerPluginId: "ai.branespace.profile.router", displayName: "Smart task routing" };
  expect(providerOptionLabel(router, [router])).toBe("Smart task routing");
  expect(providerOptionLabel({ ...router, displayName: router.providerId }, [])).toBe("Profile Router");
});

test("duplicate names and suffixes retain distinguishable exact identities", () => {
  const peers = ["example.first.default", "example.second.default"].map(providerId => ({ providerId, providerPluginId: "example.router", displayName: "Task router" }));
  expect(peers.map(item => providerOptionLabel(item, peers))).toEqual([
    "Task router (example.first.default)", "Task router (example.second.default)",
  ]);
  expect(providerOptionLabel(peers[0]!, [peers[0]!])).toBe("Task router");
});
