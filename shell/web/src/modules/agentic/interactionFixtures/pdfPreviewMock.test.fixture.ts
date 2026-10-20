import { vi } from "vitest";
const pdfPreviewMocks = vi.hoisted(() => ({
  openLocalPdfPreview: vi.fn(),
}));
vi.mock("../artifacts/presentation/pdfPreview", () => pdfPreviewMocks);

export { pdfPreviewMocks };
