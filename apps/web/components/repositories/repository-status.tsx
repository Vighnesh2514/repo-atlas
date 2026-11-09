import { Badge } from "@/components/ui/badge";
import type { RepositoryStatus } from "@/lib/api/repos";

const presentation: Record<
  RepositoryStatus,
  { label: string; tone: "neutral" | "accent" | "ok" | "danger" }
> = {
  new: { label: "Not scanned", tone: "neutral" },
  indexing: { label: "Scanning", tone: "accent" },
  ready: { label: "Ready", tone: "ok" },
  error: { label: "Scan failed", tone: "danger" },
};

export function RepositoryStatusBadge({ status }: { status: RepositoryStatus }) {
  const { label, tone } = presentation[status] ?? presentation.new;
  return <Badge tone={tone}>{label}</Badge>;
}
