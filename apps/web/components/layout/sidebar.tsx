"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

import { Icon } from "@/components/ui/icons";
import { isActivePath, systemNavigation, workspaceNavigation, type NavItem } from "@/lib/navigation";
import { cn } from "@/lib/utils/cn";

function LogoMark() {
  return (
    <div className="flex size-9 items-center justify-center rounded-lg border border-line bg-surface-raised">
      <svg
        viewBox="0 0 24 24"
        className="size-5 text-accent"
        fill="none"
        aria-hidden="true"
        focusable="false"
      >
        <circle cx="12" cy="4.75" r="2.15" stroke="currentColor" strokeWidth="1.5" />
        <circle cx="5.25" cy="17.25" r="2.15" stroke="currentColor" strokeWidth="1.5" />
        <circle cx="18.75" cy="17.25" r="2.15" stroke="currentColor" strokeWidth="1.5" />
        <path
          d="M12 6.9v3.1M11.1 11.2 6.4 15.4M12.9 11.2l4.7 4.2"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeLinecap="round"
        />
        <circle cx="12" cy="12" r="1.35" fill="currentColor" />
      </svg>
    </div>
  );
}

function NavLink({ item, active }: { item: NavItem; active: boolean }) {
  return (
    <Link
      href={item.href}
      aria-current={active ? "page" : undefined}
      className={cn(
        "group flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-[13px] transition-colors duration-150",
        active
          ? "bg-surface-raised text-ink"
          : "text-ink-muted hover:bg-surface-raised/70 hover:text-ink",
      )}
    >
      <Icon
        name={item.icon}
        className={cn("size-4", active ? "text-accent" : "text-ink-faint group-hover:text-ink-muted")}
      />
      <span className="truncate">{item.label}</span>
      {active ? (
        <span aria-hidden="true" className="ml-auto size-1 rounded-full bg-accent" />
      ) : null}
    </Link>
  );
}

interface SidebarProps {
  className?: string;
  onNavigate?: () => void;
}

export function Sidebar({ className, onNavigate }: SidebarProps) {
  const pathname = usePathname();

  return (
    <aside
      className={cn("flex h-full w-[272px] flex-col border-r border-line bg-surface/70", className)}
    >
      <div className="flex h-16 shrink-0 items-center gap-3 border-b border-line px-4">
        <LogoMark />
        <div className="min-w-0">
          <p className="text-[15px] font-semibold leading-tight tracking-tight text-ink">RepoAtlas</p>
          <p className="truncate text-[11px] text-ink-faint">Visual Codebase Intelligence</p>
        </div>
      </div>

      <nav className="flex-1 overflow-y-auto px-3 py-5" aria-label="Primary" onClick={onNavigate}>
        <p className="px-2 pb-2 text-[10px] font-medium uppercase tracking-[0.14em] text-ink-faint">
          Workspace
        </p>
        <ul className="space-y-0.5">
          {workspaceNavigation.map((item) => (
            <li key={item.href}>
              <NavLink item={item} active={isActivePath(pathname, item.href)} />
            </li>
          ))}
        </ul>

        <p className="mt-6 px-2 pb-2 text-[10px] font-medium uppercase tracking-[0.14em] text-ink-faint">
          System
        </p>
        <ul className="space-y-0.5">
          {systemNavigation.map((item) => (
            <li key={item.href}>
              <NavLink item={item} active={isActivePath(pathname, item.href)} />
            </li>
          ))}
        </ul>
      </nav>

      <div className="shrink-0 border-t border-line p-3">
        <div className="rounded-lg border border-line bg-canvas/60 p-3">
          <div className="flex items-center gap-1.5 text-[11px] font-medium text-ink">
            <Icon name="shield" className="size-3.5 text-ok" />
            Local-first by design
          </div>
          <p className="mt-1.5 text-[11px] leading-relaxed text-ink-faint">
            Repository indexing and static analysis run locally. Source evidence is sent to an
            external AI provider only after you enable it and grant per-repository consent.
          </p>
        </div>
      </div>
    </aside>
  );
}
