import Link from "next/link";

import { Badge } from "@/components/ui/badge";
import { Icon } from "@/components/ui/icons";
import { Panel } from "@/components/ui/panel";

export function ImportCta() {
  return (
    <Panel className="overflow-hidden">
      <div className="flex items-start justify-between gap-4 border-b border-line px-5 py-4">
        <div>
          <h2 className="text-sm font-medium text-ink">Import a repository</h2>
          <p className="mt-0.5 text-[11px] text-ink-faint">
            Register a local folder and scan its structure
          </p>
        </div>
        <Badge tone="accent">Local-first</Badge>
      </div>

      <div className="grid-backdrop p-6">
        <div className="flex flex-col items-start gap-4 sm:flex-row sm:items-center">
          <span className="flex size-11 shrink-0 items-center justify-center rounded-xl border border-line bg-surface-raised text-accent">
            <Icon name="folder-open" className="size-5" />
          </span>
          <div className="min-w-0 flex-1">
            <p className="text-sm font-medium text-ink">Point RepoAtlas at a local repository</p>
            <p className="mt-1 text-xs leading-relaxed text-ink-faint">
              Supported source files are parsed locally into symbols and imports. Secrets,
              binaries and build output are excluded, and your files are never modified.
            </p>
          </div>
          <Link
            href="/repositories"
            className="inline-flex h-9 shrink-0 items-center gap-2 rounded-lg bg-accent px-3.5 text-[13px] font-medium text-canvas transition-colors hover:bg-accent-strong"
          >
            Open repository manager
            <Icon name="arrow-right" className="size-3.5" />
          </Link>
        </div>
      </div>
    </Panel>
  );
}
