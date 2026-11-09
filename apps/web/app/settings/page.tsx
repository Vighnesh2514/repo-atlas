import type { Metadata } from "next";

import { PlaceholderPage } from "@/components/ui/placeholder-page";

export const metadata: Metadata = {
  title: "Settings",
};

export default function SettingsPage() {
  return (
    <PlaceholderPage
      title="Settings"
      description="Configure indexing limits, appearance and AI provider consent."
      phase="Phase 7"
      icon="settings"
      planned={[
        "Indexing limits: file size caps, ignore rules and exclusions.",
        "AI provider configuration with an explicit consent step.",
        "Workspace preferences and data reset controls.",
        "Environment files already configure the backend today; this screen will expose safe subset.",
      ]}
    />
  );
}
