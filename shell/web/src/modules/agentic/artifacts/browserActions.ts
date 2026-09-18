export async function writeClipboardText(
  value: string,
  fallbackMount: HTMLElement = document.body,
): Promise<void> {
  if (navigator.clipboard?.writeText !== undefined) {
    await navigator.clipboard.writeText(value);
    return;
  }
  const activeElement =
    document.activeElement instanceof HTMLElement
      ? document.activeElement
      : undefined;
  const field = document.createElement("textarea");
  field.value = value;
  field.readOnly = true;
  field.style.position = "fixed";
  field.style.opacity = "0";
  fallbackMount.append(field);
  field.select();
  try {
    if (!document.execCommand("copy")) {
      throw new TypeError("Clipboard access is unavailable.");
    }
  } finally {
    field.remove();
    if (activeElement?.isConnected) {
      activeElement.focus({ preventScroll: true });
    }
  }
}

export function printArtifactContent(content: Blob, printWindow: Window): void {
  if (content.type !== "application/pdf") {
    throw new TypeError("Only generated PDF files can be printed.");
  }
  const url = URL.createObjectURL(content);
  let handedOff = false;
  try {
    printWindow.addEventListener(
      "load",
      () => {
        printWindow.focus();
        printWindow.print();
      },
      { once: true },
    );
    printWindow.location.replace(url);
    window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
    handedOff = true;
  } finally {
    if (!handedOff) URL.revokeObjectURL(url);
  }
}

export function downloadArtifactContent(content: Blob, displayName: string): void {
  const url = URL.createObjectURL(content);
  const link = document.createElement("a");
  link.href = url;
  link.download = displayName;
  link.hidden = true;
  document.body.append(link);
  try {
    link.click();
  } finally {
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 0);
  }
}

export function setMessageActionState(
  button: HTMLButtonElement,
  state: "done" | "error",
): void {
  button.dataset.state = state;
  window.setTimeout(() => {
    if (button.isConnected && button.dataset.state === state) {
      delete button.dataset.state;
    }
  }, 1_800);
}

