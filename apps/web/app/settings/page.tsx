import type { Metadata } from "next";

import { SettingsView } from "@/components/settings/settings-view";
import { PageHeader } from "@/components/ui/page-header";

export const metadata: Metadata = {
  title: "Settings",
};

export default function SettingsPage() {
  return (
    <div className="space-y-8">
      <PageHeader
        eyebrow="Workspace"
        title="Settings & about"
        description="Installation status, AI consent state, indexing details, privacy controls and current limitations."
      />
      <SettingsView />
    </div>
  );
}
