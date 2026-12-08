export function waitForDialogCleanup(): Promise<void> {
  // Kobalte restores focus on a timer and removes aria-hidden on the following frame.
  return new Promise(resolve => {
    window.setTimeout(() => window.requestAnimationFrame(() => resolve()), 0);
  });
}
