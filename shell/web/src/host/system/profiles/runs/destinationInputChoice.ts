import { createComputed, createMemo, createSignal, on } from "solid-js";
import type { CompositionPreset } from "../../../../contracts/onboarding/onboarding";

/** A choice lasts for the current review of one saved destination. */
export function createDestinationInputChoice(profile: () => CompositionPreset) {
  const identity = createMemo(() => {
    const { presetId, revision } = profile();
    return JSON.stringify([presetId, revision]);
  });
  const [manualChoice, chooseFiles] = createSignal<boolean>();
  createComputed(on(identity, () => chooseFiles(undefined)));
  const files = () => manualChoice() ?? (profile().availability === "available" && profile().supportsImageInput === true);
  return [files, chooseFiles] as const;
}
