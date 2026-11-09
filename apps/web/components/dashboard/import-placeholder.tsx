import { AtlasIllustration } from "@/components/dashboard/atlas-illustration";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icons";
import { Panel } from "@/components/ui/panel";

/**
 * Deliberately inert. Charting a disabled control with an explicit "Phase 2"
 * label is more honest than a fake import flow.
 */
export function ImportPlaceholder() {
  return (
    <Panel className="overflow-hidden">
      <div className="flex items-start justify-between gap-4 border-b border-line px-5 py-4">
        <div>
          <h2 className="text-sm font-medium text-ink">Import a repository</h2>
          <p className="mt-0.5 text-[11px] text-ink-faint">Add a local Git repository to analyse</p>
        </div>
        <Badge tone="warn">Phase 2</Badge>
      </div>

      <div className="p-5">
        <div className="grid-backdrop rounded-xl border border-dashed border-line-strong bg-canvas/40 px-6 py-10 text-center">
          <AtlasIllustration className="mx-auto" />
          <h3 className="mt-4 text-sm font-medium text-ink">
            Repository import is not enabled yet
          </h3>
          <p className="mx-auto mt-1.5 max-w-sm text-xs leading-relaxed text-ink-faint">
            Phase 2 adds local path validation, ignore rules and a lazy file tree. This build has
            no repository filesystem access.
          </p>
          <div className="mt-5 flex flex-wrap items-center justify-center gap-2.5">
            <Button disabled>
              <Icon name="repositories" className="size-3.5" />
              Import repository
            </Button>
            <span className="text-[11px] text-ink-faint">Coming in Phase 2</span>
          </div>
        </div>
      </div>
    </Panel>
  );
}
