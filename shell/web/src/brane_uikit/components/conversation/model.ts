import type { ComposerKey } from "./types.ts";

export const MAX_MESSAGE_LENGTH = 12000;

/** Desktop Enter sends; Shift+Enter and touch Enter keep their newline behavior. */
export function isSendShortcut(event: ComposerKey, coarsePointer = false): boolean {
  if (event.defaultPrevented || event.isComposing || event.keyCode === 229 || event.repeat) return false;
  return event.key === "Enter" && !event.shiftKey && !event.altKey
    && (event.ctrlKey || event.metaKey || !coarsePointer);
}

export function canSendMessage(text: string, attachmentCount: number, busy = false, disabled = false): boolean {
  return !busy && !disabled && text.length <= MAX_MESSAGE_LENGTH
    && (text.trim().length > 0 || attachmentCount > 0);
}

export function formatFileSize(bytes?: number): string {
  if (bytes === undefined || !Number.isFinite(bytes) || bytes < 0) return "File";
  if (bytes === 0) return "0 B";
  if (bytes < 1024) return `${Math.round(bytes)} B`;
  const divisor = bytes < 1024 * 1024 ? 1024 : 1024 * 1024;
  const amount = bytes / divisor;
  return `${Number(amount.toFixed(amount < 10 ? 1 : 0))} ${divisor === 1024 ? "KB" : "MB"}`;
}

