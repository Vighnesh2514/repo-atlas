import Link from "next/link";

import { EmptyState } from "@/components/ui/empty-state";
import { Icon } from "@/components/ui/icons";
import { Panel } from "@/components/ui/panel";

export function RecentRepositories() {
  return (
    <Panel className="overflow-hidden">
      <div className="flex items-center justify-between gap-4 border-b border-line px-5 py-4">
        <div>
          <h2 className="text-sm font-medium text-ink">Recent repositories</h2>
          <p className="mt-0.5 text-[11px] text-ink-faint">Repositories you have opened locally</p>
        </div>
        <Link
          href="/repositories"
          className="inline-flex items-center gap-1.5 text-[11px] text-ink-muted transition-colors hover:text-ink"
        >
          View all
          <Icon name="arrow-right" className="size-3.5" />
        </Link>
      </div>

      <EmptyState
        icon={<Icon name="repositories" className="size-5" />}
        title="No repositories yet"
        description="Once Phase 2 lands, imported repositories will be listed here with their index status and last analysis time."
      />
    </Panel>
  );
}
