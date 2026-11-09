import { Icon, type IconName } from "@/components/ui/icons";
import { Panel } from "@/components/ui/panel";

interface StatCardProps {
  label: string;
  value: string;
  hint: string;
  icon: IconName;
}

export function StatCard({ label, value, hint, icon }: StatCardProps) {
  return (
    <Panel className="p-5">
      <div className="flex items-center justify-between gap-3">
        <p className="text-[11px] font-medium uppercase tracking-[0.12em] text-ink-faint">{label}</p>
        <Icon name={icon} className="size-4 text-ink-faint" />
      </div>
      <p className="mt-3 font-mono text-2xl leading-none tracking-tight text-ink">{value}</p>
      <p className="mt-2 text-[11px] leading-relaxed text-ink-faint">{hint}</p>
    </Panel>
  );
}
