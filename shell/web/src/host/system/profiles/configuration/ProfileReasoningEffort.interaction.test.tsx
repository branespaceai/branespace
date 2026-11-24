import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, expect, test, vi } from "vitest";
import type { ProfileReasoningOperations, ProfileReasoningScope, ReasoningEffort } from "../../../../contracts/onboarding/onboarding";
import { ProfileReasoningEffort } from "./ProfileReasoningEffort";
import { chooseProfileOption, profileButton, profileControl, profileValue } from "./profileTestControls";

const scope: ProfileReasoningScope = { family: "function-tools", profileId: "fixture", revision: "one" };
let dispose: (() => void) | undefined;
afterEach(() => { dispose?.(); document.body.replaceChildren(); });

test("a profile can override its connection, use the model default, and return to inheritance", async () => {
  const save = vi.fn<ProfileReasoningOperations["save"]>(async (_scope, _expected, next) => next);
  const operations = { read: vi.fn(async () => null), save };
  dispose = render(() => <ProfileReasoningEffort operations={operations} scope={scope} />, document.body);
  const control = () => profileControl(document.body, "Reasoning effort");
  const button = () => profileButton(document.body, "Save reasoning effort");
  await vi.waitFor(() => expect(button().disabled).toBe(true));
  expect(profileValue(control())).toBe("inherit");
  let previous: ReasoningEffort | null = null;
  for (const next of ["high", "default", null] as const) {
    chooseProfileOption(control(), next ?? "inherit");
    expect(button().disabled).toBe(false);
    button().click();
    await vi.waitFor(() => expect(button().disabled).toBe(true));
    expect(save).toHaveBeenLastCalledWith(scope, previous, next, expect.any(AbortSignal));
    expect(document.body.textContent).toContain("Reasoning effort saved.");
    previous = next;
  }
});

test("a late read for a different profile cannot replace the current preference", async () => {
  let resolveFirst!: (value: ReasoningEffort) => void;
  const first = new Promise<ReasoningEffort>(resolve => { resolveFirst = resolve; });
  const read = vi.fn<ProfileReasoningOperations["read"]>(async selected => selected.revision === "one" ? first : "low");
  const save = vi.fn<ProfileReasoningOperations["save"]>();
  const [selected, setSelected] = createSignal(scope);
  dispose = render(() => <ProfileReasoningEffort operations={{ read, save }} scope={selected()} />, document.body);
  await vi.waitFor(() => expect(read).toHaveBeenCalledTimes(1));
  setSelected({ ...scope, revision: "two" });
  const control = () => profileControl(document.body, "Reasoning effort");
  await vi.waitFor(() => expect(profileValue(control())).toBe("low"));
  expect(read.mock.calls[0]![1].aborted).toBe(true);
  resolveFirst("high");
  await first;
  expect(profileValue(control())).toBe("low");
  expect(save).not.toHaveBeenCalled();
});
