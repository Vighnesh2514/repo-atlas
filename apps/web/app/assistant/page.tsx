import type { Metadata } from "next";

import { PlaceholderPage } from "@/components/ui/placeholder-page";

export const metadata: Metadata = {
  title: "AI Assistant",
};

export default function AssistantPage() {
  return (
    <PlaceholderPage
      title="AI Assistant"
      description="Ask questions about an indexed repository and get answers with file and line citations."
      phase="Phase 6"
      icon="sparkles"
      planned={[
        "Local retrieval over symbols and full-text code search.",
        "Answers that cite the exact files and line ranges used.",
        "Disabled by default: nothing is sent anywhere without explicit configuration.",
        "Pre-flight preview of the exact context before the first request.",
      ]}
    />
  );
}
