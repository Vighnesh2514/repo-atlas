import { Badge } from "@/components/ui/badge";
import { Icon, type IconName } from "@/components/ui/icons";
import { PageHeader } from "@/components/ui/page-header";
import { Panel } from "@/components/ui/panel";

interface PlaceholderPageProps {
  title: string;
  description: string;
  phase: string;
  icon: IconName;
  planned: readonly string[];
}

/**
 * Honest placeholder. It states that nothing is implemented yet and lists the
 * scope for the phase that will build it — it never implies working features.
 */
export function PlaceholderPage({ title, description, phase, icon, planned }: PlaceholderPageProps) {
  return (
    <div className="space-y-8">
      <PageHeader
        eyebrow="Workspace"
        title={title}
        description={description}
        actions={<Badge tone="warn">{phase}</Badge>}
      />

      <Panel className="p-8">
        <div className="mx-auto max-w-xl">
          <div className="text-center">
            <div className="mx-auto flex size-12 items-center justify-center rounded-xl border border-line bg-surface-raised text-ink-muted">
              <Icon name={icon} className="size-5" />
            </div>
            <h2 className="mt-4 text-base font-medium text-ink">Not available yet</h2>
            <p className="mt-2 text-sm leading-relaxed text-ink-muted">
              This screen is a placeholder. {phase} will implement it — it is not connected to
              repository data today.
            </p>
          </div>

          <div className="mt-8 rounded-lg border border-line bg-canvas/40 p-4">
            <p className="text-[11px] font-medium uppercase tracking-[0.14em] text-ink-faint">
              Planned scope
            </p>
            <ul className="mt-3 space-y-2.5">
              {planned.map((item) => (
                <li key={item} className="flex gap-2.5 text-xs leading-relaxed text-ink-muted">
                  <span
                    aria-hidden="true"
                    className="mt-1.5 size-1 shrink-0 rounded-full bg-accent/70"
                  />
                  <span>{item}</span>
                </li>
              ))}
            </ul>
          </div>
        </div>
      </Panel>
    </div>
  );
}
