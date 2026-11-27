import type { Metadata } from "next";

import { AssistantView } from "@/components/assistant/assistant-view";
import { PageHeader } from "@/components/ui/page-header";

export const metadata: Metadata = {
  title: "AI Assistant",
};

export default function AssistantPage() {
  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Workspace"
        title="AI Assistant"
        description="Ask grounded questions about the selected repository. Answers use validated source evidence, and every citation links back to an exact file and line range."
      />
      <AssistantView />
    </div>
  );
}
