"use client";

import { usePathname } from "next/navigation";

import { ApiStatusPill } from "@/components/system/api-status";
import { Icon } from "@/components/ui/icons";
import { getNavItem } from "@/lib/navigation";

interface TopbarProps {
  onOpenMenu: () => void;
}

export function Topbar({ onOpenMenu }: TopbarProps) {
  const pathname = usePathname();
  const current = getNavItem(pathname);

  return (
    <header className="sticky top-0 z-20 flex h-16 items-center gap-3 border-b border-line bg-canvas/80 px-4 backdrop-blur-md sm:px-6 lg:px-8">
      <button
        type="button"
        onClick={onOpenMenu}
        aria-label="Open navigation"
        className="flex size-9 items-center justify-center rounded-lg border border-line text-ink-muted transition-colors hover:bg-surface-raised hover:text-ink lg:hidden"
      >
        <Icon name="menu" className="size-4" />
      </button>

      <div className="min-w-0">
        <p className="truncate text-sm font-medium text-ink">{current?.label ?? "RepoAtlas"}</p>
        <p className="hidden text-[11px] text-ink-faint sm:block">Local workspace</p>
      </div>

      <div className="ml-auto flex items-center gap-2.5">
        <span className="hidden items-center gap-1.5 rounded-full border border-line px-2.5 py-1 text-[11px] text-ink-muted md:inline-flex">
          <span aria-hidden="true" className="size-1 rounded-full bg-accent" />
          Phase 8.4 · Review reports
        </span>
        <ApiStatusPill />
      </div>
    </header>
  );
}
