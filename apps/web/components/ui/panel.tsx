import type { ComponentPropsWithRef } from "react";

import { cn } from "@/lib/utils/cn";

type PanelProps = ComponentPropsWithRef<"div">;

export function Panel({ className, ...props }: PanelProps) {
  return (
    <div
      className={cn("rounded-panel border border-line bg-surface", className)}
      {...props}
    />
  );
}
