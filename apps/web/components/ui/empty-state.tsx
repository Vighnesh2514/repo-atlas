import type { ReactNode } from "react";

import { cn } from "@/lib/utils/cn";

interface EmptyStateProps {
  icon?: ReactNode;
  title: string;
  description: string;
  action?: ReactNode;
  className?: string;
}

export function EmptyState({ icon, title, description, action, className }: EmptyStateProps) {
  return (
    <div
      className={cn(
        "flex flex-col items-center justify-center px-6 py-10 text-center",
        className,
      )}
    >
      {icon ? (
        <div className="flex size-11 items-center justify-center rounded-xl border border-line bg-surface-raised text-ink-faint">
          {icon}
        </div>
      ) : null}
      <p className="mt-4 text-sm font-medium text-ink">{title}</p>
      <p className="mt-1.5 max-w-sm text-xs leading-relaxed text-ink-faint">{description}</p>
      {action ? <div className="mt-4">{action}</div> : null}
    </div>
  );
}
