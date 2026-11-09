"use client";

import { useId, useState, type FormEvent } from "react";

import { DirectoryPicker } from "@/components/repositories/directory-picker";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icons";
import { importRepository, type RepositorySummary } from "@/lib/api/repos";
import { errorMessage } from "@/lib/format";

interface ImportFormProps {
  onImported?: (repository: RepositorySummary) => void;
}

export function ImportForm({ onImported }: ImportFormProps) {
  const inputId = useId();
  const [path, setPath] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [pickerOpen, setPickerOpen] = useState(false);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const value = path.trim();
    if (!value) {
      setError("Enter an absolute folder path.");
      return;
    }

    setSubmitting(true);
    setError(null);
    setNotice(null);

    try {
      const repository = await importRepository(value);
      setPath("");
      setNotice(`${repository.name} registered. Starting scan…`);
      onImported?.(repository);
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div>
      <form onSubmit={submit} className="flex flex-col gap-2.5 sm:flex-row">
        <div className="min-w-0 flex-1">
          <label htmlFor={inputId} className="sr-only">
            Local repository path
          </label>
          <input
            id={inputId}
            value={path}
            onChange={(event) => setPath(event.target.value)}
            placeholder="C:\projects\my-app"
            spellCheck={false}
            autoComplete="off"
            className="h-9 w-full rounded-lg border border-line bg-canvas px-3 font-mono text-[12px] text-ink placeholder:text-ink-faint focus:border-accent/60 focus:outline-none"
          />
        </div>
        <div className="flex items-center gap-2">
          <Button variant="secondary" onClick={() => setPickerOpen(true)} type="button">
            <Icon name="folder-open" className="size-3.5" />
            Browse
          </Button>
          <Button type="submit" disabled={submitting}>
            <Icon name="plus" className="size-3.5" />
            {submitting ? "Registering…" : "Import repository"}
          </Button>
        </div>
      </form>

      <p className="mt-2 text-[11px] text-ink-faint">
        Local drives only. <code className="font-mono">node_modules</code>,{" "}
        <code className="font-mono">.git</code>, build output and credential files are excluded.
      </p>

      {error ? (
        <p role="alert" className="mt-2 text-xs text-danger">
          {error}
        </p>
      ) : null}
      {notice ? (
        <p role="status" className="mt-2 text-xs text-ok">
          {notice}
        </p>
      ) : null}

      {pickerOpen ? (
        <DirectoryPicker
          onClose={() => setPickerOpen(false)}
          onSelect={(selected) => setPath(selected)}
        />
      ) : null}
    </div>
  );
}
