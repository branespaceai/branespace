/** Built-in skin metadata; the actual materials are CSS files beside this module. */
export const skins = [
  { id: "lunar", name: "Lunar", description: "Moon dust. Brushed silver. A quieter dark." },
  { id: "pearl", name: "Pearl", description: "Soft porcelain. Warm light. Room to breathe." },
  { id: "eclipse", name: "Eclipse", description: "Deep graphite. Violet light. Smoked glass." },
] as const;

export type Skin = (typeof skins)[number]["id"];

export type SkinDefinition = (typeof skins)[number];

export function isSkin(value: unknown): value is Skin {
  return skins.some((skin) => skin.id === value);
}
