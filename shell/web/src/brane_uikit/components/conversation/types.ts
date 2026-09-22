/** Presentation data only. No kernel, transport, persistence, or model dependency. */
export type ChatAttachment = {
  id: string;
  name: string;
  size?: number;
  /** A short visible qualifier, e.g. "Sample" or "PDF". */
  detail?: string;
};

export type ChatMessage = {
  id: string;
  role: "user" | "assistant";
  text: string;
  /** Display-only metadata supplied by the host. */
  meta?: string;
  attachments?: readonly ChatAttachment[];
  status?: "complete" | "stopped";
};

export type ComposerKey = {
  key: string;
  shiftKey: boolean;
  ctrlKey: boolean;
  metaKey: boolean;
  altKey: boolean;
  isComposing: boolean;
  repeat: boolean;
  defaultPrevented: boolean;
  keyCode?: number;
};
