import type { Metadata } from "next";

import { PlaceholderPage } from "@/components/ui/placeholder-page";

export const metadata: Metadata = {
  title: "Code Explorer",
};

export default function ExplorerPage() {
  return (
    <PlaceholderPage
      title="Code Explorer"
      description="Browse repository files and inspect the symbols extracted from each one."
      phase="Phase 2–3"
      icon="code"
      planned={[
        "Read-only source viewer with line numbers and syntax highlighting.",
        "Symbol outlines for functions, classes, imports and exports.",
        "Jump from a symbol to its definition and references.",
        "Fast file search by name and path.",
      ]}
    />
  );
}
