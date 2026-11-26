export interface Rect { x: number; y: number; width: number; height: number }
export type Grip = "move" | "n" | "ne" | "e" | "se" | "s" | "sw" | "w" | "nw";
type Size = Pick<Rect, "width" | "height">;
const minWidth = 320, minHeight = 240;
const clamp = (value: number, min: number, max: number) => Math.max(min, Math.min(max, value));

export function placeWindow(area: Size, saved?: Rect): Rect {
  const width = clamp(saved?.width ?? Math.min(420, area.width - 24), Math.min(minWidth, area.width), area.width);
  const height = clamp(saved?.height ?? area.height - 24, Math.min(minHeight, area.height), area.height);
  return {
    x: clamp(saved?.x ?? area.width - width - 12, 0, area.width - width),
    y: clamp(saved?.y ?? 12, 0, area.height - height), width, height,
  };
}

export function adjustWindow(start: Rect, grip: Grip, dx: number, dy: number, area: Size): Rect {
  if (grip === "move") return placeWindow(area, { ...start, x: start.x + dx, y: start.y + dy });
  const right = start.x + start.width, bottom = start.y + start.height;
  const x = grip.includes("w") ? clamp(start.x + dx, 0, right - Math.min(minWidth, area.width)) : start.x;
  const y = grip.includes("n") ? clamp(start.y + dy, 0, bottom - Math.min(minHeight, area.height)) : start.y;
  const endX = grip.includes("e") ? clamp(right + dx, x + Math.min(minWidth, area.width), area.width) : right;
  const endY = grip.includes("s") ? clamp(bottom + dy, y + Math.min(minHeight, area.height), area.height) : bottom;
  return placeWindow(area, { x, y, width: endX - x, height: endY - y });
}

export function readWindow(key: string): Rect | undefined {
  try {
    const stored: unknown = JSON.parse(localStorage.getItem(key) ?? "null");
    if (!stored || typeof stored !== "object") return;
    const { x, y, width, height } = stored as Rect;
    if ([x, y, width, height].every(Number.isFinite) && width > 0 && height > 0) return { x, y, width, height };
  } catch { /* Browser storage is optional. */ }
}
export function storeWindow(key: string, rect: Rect) {
  try { localStorage.setItem(key, JSON.stringify(rect)); } catch { /* Placement still works for this window. */ }
}
