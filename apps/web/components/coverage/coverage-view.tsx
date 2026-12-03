"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";

import { RepositorySelector } from "@/components/repositories/repository-selector";
import { RepositoryReadinessNotice } from "@/components/repositories/repository-readiness-notice";
import { RepositoryStatusBadge } from "@/components/repositories/repository-status";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { Icon } from "@/components/ui/icons";
import { Panel } from "@/components/ui/panel";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError } from "@/lib/api/client";
import {
  getCoverageFile,
  getCoverageGitImpact,
  getCoverageSummary,
  getFunctionCoverage,
  importCoverage,
  listCoverageFiles,
  listCoverageReports,
  previewCoverage,
  type CoverageFile,
  type CoverageFileDetail,
  type CoverageFormat,
  type CoverageFunctionDetail,
  type CoverageImpact,
  type CoveragePreview,
  type CoverageReport,
  type CoverageSummary,
} from "@/lib/api/coverage";
import { errorMessage, formatCount } from "@/lib/format";
import { useRepositorySelection } from "@/lib/hooks/use-repository-selection";
import { cn } from "@/lib/utils/cn";

const STATUS_TONE: Record<string, string> = {
  COVERED: "border-ok/40 bg-ok/10 text-ok",
  PARTIALLY_COVERED: "border-warn/40 bg-warn/10 text-warn",
  UNCOVERED: "border-danger/40 bg-danger/10 text-danger",
  NO_EVIDENCE: "border-line bg-canvas/40 text-ink-muted",
  INSUFFICIENT_EVIDENCE: "border-line bg-canvas/40 text-ink-muted",
  CURRENT: "border-ok/40 bg-ok/10 text-ok",
  STALE: "border-danger/40 bg-danger/10 text-danger",
  PARTIALLY_MATCHED: "border-warn/40 bg-warn/10 text-warn",
  UNKNOWN_REVISION: "border-line bg-canvas/40 text-ink-muted",
};

function parseId(value: string | null): number | null {
  if (!value) return null;
  const parsed = Number(value);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : null;
}

function percent(value: number | null): string {
  return value === null ? "—" : `${(value * 100).toFixed(1)}%`;
}

function StatusBadge({ value }: { value: string }) {
  return (
    <span
      className={cn(
        "rounded-full border px-2 py-0.5 text-[10px] font-medium uppercase tracking-wide",
        STATUS_TONE[value] ?? STATUS_TONE.NO_EVIDENCE,
      )}
    >
      {value.replaceAll("_", " ")}
    </span>
  );
}

function explorerHref(repoId: number, path: string, line: number) {
  return `/explorer?${new URLSearchParams({
    repo: String(repoId),
    path,
    line: String(line),
  }).toString()}`;
}

export function CoverageView() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const requestedRepo = parseId(searchParams.get("repo"));
  const {
    repositories,
    repository,
    selectRepository,
    loading,
    error,
    refresh,
  } = useRepositorySelection(requestedRepo);

  const [reports, setReports] = useState<CoverageReport[]>([]);
  const [selectedReportId, setSelectedReportId] = useState<number | null>(null);
  const [summary, setSummary] = useState<CoverageSummary | null>(null);
  const [files, setFiles] = useState<CoverageFile[]>([]);
  const [filesTotal, setFilesTotal] = useState(0);
  const [fileQuery, setFileQuery] = useState("");
  const [fileStatus, setFileStatus] = useState("");
  const [selectedFile, setSelectedFile] = useState<CoverageFile | null>(null);
  const [fileDetail, setFileDetail] = useState<CoverageFileDetail | null>(null);
  const [functionDetail, setFunctionDetail] = useState<CoverageFunctionDetail | null>(null);
  const [loadingState, setLoadingState] = useState(false);
  const [stateError, setStateError] = useState<string | null>(null);

  const [importText, setImportText] = useState("");
  const [importName, setImportName] = useState("");
  const [importFormat, setImportFormat] = useState<CoverageFormat>("auto");
  const [importRevision, setImportRevision] = useState("");
  const [preview, setPreview] = useState<CoveragePreview | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [importing, setImporting] = useState(false);
  const [importError, setImportError] = useState<string | null>(null);
  const [importMessage, setImportMessage] = useState<string | null>(null);

  const [gitImpact, setGitImpact] = useState<CoverageImpact | null>(null);
  const [gitLoading, setGitLoading] = useState(false);
  const [gitError, setGitError] = useState<string | null>(null);

  const repoId = repository?.id ?? null;

  const loadReport = useCallback((id: number) => {
    setSelectedReportId(id);
    setSelectedFile(null);
    setFileDetail(null);
    setFunctionDetail(null);
  }, []);

  const loadReports = useCallback(async () => {
    if (repoId === null) return;
    setLoadingState(true);
    setStateError(null);
    try {
      const payload = await listCoverageReports(repoId);
      setReports(payload.reports);
      setSelectedReportId((current) => {
        if (current !== null && payload.reports.some((item) => item.id === current)) {
          return current;
        }
        return payload.active_report_id ?? payload.reports[0]?.id ?? null;
      });
      if (payload.reports.length === 0) {
        setSummary(null);
        setFiles([]);
        setFilesTotal(0);
      }
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === "coverage_report_not_found") {
        setReports([]);
      } else {
        setStateError(errorMessage(caught));
      }
    } finally {
      setLoadingState(false);
    }
  }, [repoId]);

  useEffect(() => {
    const timer = setTimeout(() => {
      void loadReports();
    }, 0);
    return () => clearTimeout(timer);
  }, [loadReports]);

  useEffect(() => {
    if (repoId === null || selectedReportId === null) {
      const timer = setTimeout(() => setSummary(null), 0);
      return () => clearTimeout(timer);
    }
    let cancelled = false;
    getCoverageSummary(repoId, selectedReportId)
      .then((payload) => {
        if (!cancelled) setSummary(payload);
      })
      .catch((caught: unknown) => {
        if (!cancelled) setStateError(errorMessage(caught));
      });
    return () => {
      cancelled = true;
    };
  }, [repoId, selectedReportId]);

  useEffect(() => {
    if (selectedReportId === null || repoId === null) return;
    let cancelled = false;
    const timer = setTimeout(() => {
      listCoverageFiles(repoId, selectedReportId, {
        q: fileQuery || undefined,
        status: fileStatus || undefined,
      })
        .then((payload) => {
          if (cancelled) return;
          setFiles(payload.files);
          setFilesTotal(payload.total);
        })
        .catch((caught: unknown) => {
          if (!cancelled) setStateError(errorMessage(caught));
        });
    }, fileQuery ? 250 : 0);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [repoId, selectedReportId, fileQuery, fileStatus]);

  const chooseFile = async (file: CoverageFile) => {
    if (repoId === null || !file.matched || file.file_id === null) {
      setSelectedFile(file);
      setFileDetail(null);
      setFunctionDetail(null);
      return;
    }
    setSelectedFile(file);
    setFileDetail(null);
    setFunctionDetail(null);
    try {
      setFileDetail(await getCoverageFile(repoId, file.report_id, file.file_id));
    } catch (caught) {
      setStateError(errorMessage(caught));
    }
  };

  const chooseFunction = async (symbolId: number | null) => {
    if (repoId === null || symbolId === null || selectedReportId === null) return;
    try {
      setFunctionDetail(
        await getFunctionCoverage(repoId, symbolId, selectedReportId),
      );
    } catch (caught) {
      setStateError(errorMessage(caught));
    }
  };

  const readFile = async (file: File | undefined) => {
    setPreview(null);
    setPreviewError(null);
    setImportError(null);
    setImportMessage(null);
    if (!file) {
      setImportText("");
      setImportName("");
      return;
    }
    if (file.size > 5_000_000) {
      setPreviewError("Coverage files are limited to 5 MB.");
      return;
    }
    setImportName(file.name);
    setImportText(await file.text());
  };

  const runPreview = async () => {
    if (repoId === null || !importText) return;
    setPreviewError(null);
    setImportMessage(null);
    try {
      setPreview(
        await previewCoverage(repoId, {
          format: importFormat,
          content: importText,
          revision: importRevision.trim() || undefined,
        }),
      );
    } catch (caught) {
      setPreview(null);
      setPreviewError(errorMessage(caught));
    }
  };

  const confirmImport = async () => {
    if (repoId === null || !importText || !preview) return;
    setImporting(true);
    setImportError(null);
    setImportMessage(null);
    try {
      const report = await importCoverage(repoId, {
        format: importFormat,
        content: importText,
        sourceName: importName || undefined,
        revision: importRevision.trim() || undefined,
      });
      setImportMessage(
        `Imported ${formatCount(report.matched_files)} matched and ${formatCount(
          report.unmatched_files,
        )} unmatched file record(s).`,
      );
      setPreview(null);
      setImportText("");
      setImportName("");
      await loadReports();
      await loadReport(report.id);
    } catch (caught) {
      setImportError(errorMessage(caught));
    } finally {
      setImporting(false);
    }
  };

  const analyzeGit = async () => {
    if (repoId === null) return;
    setGitLoading(true);
    setGitError(null);
    try {
      setGitImpact(await getCoverageGitImpact(repoId, selectedReportId ?? undefined));
    } catch (caught) {
      setGitError(errorMessage(caught));
    } finally {
      setGitLoading(false);
    }
  };

  const changeRepository = (nextId: number) => {
    selectRepository(nextId);
    router.replace(`/coverage?repo=${nextId}`, { scroll: false });
  };

  const activeReport = summary?.report ?? reports.find((item) => item.id === selectedReportId) ?? null;
  const selectedCoverageFunctions = useMemo(
    () => fileDetail?.functions ?? [],
    [fileDetail],
  );

  if (loading && repositories.length === 0) {
    return (
      <Panel className="p-6">
        <Skeleton className="h-9 w-56" />
        <Skeleton className="mt-4 h-24 w-full" />
        <Skeleton className="mt-4 h-[420px] w-full" />
      </Panel>
    );
  }

  if (error) {
    return (
      <Panel className="p-6">
        <div role="alert" className="text-sm text-danger">
          {error}
        </div>
        <Button variant="secondary" size="sm" className="mt-4" onClick={() => void refresh()}>
          <Icon name="refresh" className="size-3.5" />
          Try again
        </Button>
      </Panel>
    );
  }

  if (!repository) {
    return (
      <Panel>
        <EmptyState
          icon={<Icon name="repositories" className="size-5" />}
          title="No repositories yet"
          description="Import and scan a repository before importing coverage evidence."
        />
      </Panel>
    );
  }

  return (
    <div className="space-y-4">
      <RepositoryReadinessNotice repository={repository} compact />
      <div className="flex flex-wrap items-center gap-3">
        <RepositorySelector
          repositories={repositories}
          value={repository.id}
          onChange={changeRepository}
          ariaLabel="Coverage repository"
        />
        <RepositoryStatusBadge status={repository.status} />
        <span className="text-[11px] text-ink-faint">
          Runtime evidence is aggregate; it does not identify which individual test executed a function.
        </span>
      </div>

      {stateError ? (
        <div role="alert" className="rounded-panel border border-danger/30 bg-danger/10 px-4 py-3 text-xs text-danger">
          {stateError}
        </div>
      ) : null}

      <Panel className="p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="text-sm font-medium text-ink">Import coverage report</h2>
            <p className="mt-0.5 text-[11px] text-ink-faint">
              Coverage.py/Cobertura XML or LCOV. Reports are validated and previewed before import; tests are never executed.
            </p>
          </div>
          <span className="rounded-full border border-line px-2 py-0.5 text-[10px] text-ink-faint">
            Read-only
          </span>
        </div>
        <div className="mt-3 grid gap-3 sm:grid-cols-[minmax(0,1fr)_150px_180px]">
          <label className="text-[11px] text-ink-faint">
            Coverage file
            <input
              type="file"
              accept=".xml,.info,.lcov,.txt,application/xml,text/plain"
              onChange={(event) => void readFile(event.target.files?.[0])}
              className="mt-1 block w-full rounded-lg border border-line bg-canvas px-2 py-1.5 text-[11px] text-ink file:mr-2 file:rounded file:border-0 file:bg-surface-raised file:px-2 file:py-1 file:text-[11px] file:text-ink"
            />
          </label>
          <label className="text-[11px] text-ink-faint">
            Format
            <select
              value={importFormat}
              onChange={(event) => setImportFormat(event.target.value as CoverageFormat)}
              className="mt-1 h-8 w-full rounded-lg border border-line bg-surface px-2 text-[11px] text-ink"
            >
              <option value="auto">Auto-detect</option>
              <option value="coverage_xml">Coverage.py XML</option>
              <option value="cobertura">Cobertura XML</option>
              <option value="lcov">LCOV</option>
            </select>
          </label>
          <label className="text-[11px] text-ink-faint">
            Revision (optional)
            <input
              value={importRevision}
              onChange={(event) => setImportRevision(event.target.value)}
              placeholder="Git commit / build id"
              className="mt-1 h-8 w-full rounded-lg border border-line bg-canvas px-2 text-[11px] text-ink"
            />
          </label>
        </div>
        <div className="mt-3 flex flex-wrap gap-2">
          <Button variant="secondary" size="sm" onClick={() => void runPreview()} disabled={!importText}>
            <Icon name="search" className="size-3.5" />
            Validate & preview
          </Button>
          <Button size="sm" onClick={() => void confirmImport()} disabled={!preview || importing}>
            <Icon name="check" className="size-3.5" />
            {importing ? "Importing…" : "Confirm import"}
          </Button>
          {importName ? <span className="self-center font-mono text-[10px] text-ink-faint">{importName}</span> : null}
        </div>
        {previewError ? (
          <p role="alert" className="mt-2 text-[11px] text-danger">{previewError}</p>
        ) : null}
        {importError ? (
          <p role="alert" className="mt-2 text-[11px] text-danger">{importError}</p>
        ) : null}
        {importMessage ? (
          <p role="status" className="mt-2 text-[11px] text-ok">{importMessage}</p>
        ) : null}
        {preview ? (
          <div className="mt-3 rounded-lg border border-line bg-canvas/40 p-3">
            <div className="flex flex-wrap items-center gap-3 text-[11px]">
              <span className="font-medium text-ink">{preview.format}</span>
              <span>{formatCount(preview.summary.matched_files)} matched</span>
              <span className={preview.summary.unmatched_files ? "text-warn" : ""}>
                {formatCount(preview.summary.unmatched_files)} unmatched
              </span>
              <span>{formatCount(preview.summary.covered_lines)} / {formatCount(preview.summary.executable_lines)} lines</span>
              <span>{percent(preview.summary.line_rate)}</span>
            </div>
            {preview.warnings.length > 0 ? (
              <ul className="mt-2 space-y-1 text-[10px] text-warn">
                {preview.warnings.slice(0, 6).map((warning) => <li key={warning}>{warning}</li>)}
              </ul>
            ) : null}
            <div className="mt-2 grid gap-2 md:grid-cols-2">
              <div>
                <p className="text-[10px] uppercase tracking-wide text-ink-faint">Matched sample</p>
                <ul className="mt-1 space-y-0.5 font-mono text-[10px] text-ink-muted">
                  {preview.matched_files.slice(0, 8).map((item) => (
                    <li key={String(item.path)} className="truncate">{String(item.path)}</li>
                  ))}
                </ul>
              </div>
              <div>
                <p className="text-[10px] uppercase tracking-wide text-ink-faint">Unmatched sample</p>
                <ul className="mt-1 space-y-0.5 font-mono text-[10px] text-warn">
                  {preview.unmatched_files.slice(0, 8).map((item) => (
                    <li key={String(item.path)} className="truncate">{String(item.path)}</li>
                  ))}
                </ul>
              </div>
            </div>
          </div>
        ) : null}
      </Panel>

      <div className="grid gap-4 lg:grid-cols-[320px_minmax(0,1fr)]">
        <div className="space-y-4">
          <Panel className="p-4">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-sm font-medium text-ink">Imported reports</h2>
              <span className="text-[10px] text-ink-faint">{formatCount(reports.length)}</span>
            </div>
            {reports.length === 0 ? (
              <p className="mt-2 text-[11px] text-ink-faint">No coverage report has been imported.</p>
            ) : (
              <ul className="mt-2 space-y-1">
                {reports.map((report) => (
                  <li key={report.id}>
                    <button
                      type="button"
                      aria-pressed={report.id === selectedReportId}
                      onClick={() => void loadReport(report.id)}
                      className={cn(
                        "w-full rounded-lg px-2 py-2 text-left transition-colors",
                        report.id === selectedReportId
                          ? "bg-surface-raised text-ink"
                          : "text-ink-muted hover:bg-surface-raised/70 hover:text-ink",
                      )}
                    >
                      <span className="flex items-center justify-between gap-2">
                        <span className="text-[11px] font-medium">#{report.id} · {report.format}</span>
                        <StatusBadge value={report.freshness.status} />
                      </span>
                      <span className="mt-0.5 block text-[10px] text-ink-faint">
                        {formatCount(report.matched_files)} matched · {formatCount(report.unmatched_files)} unmatched · {percent(report.line_rate)}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </Panel>

          {activeReport ? (
            <Panel className="p-4">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <h2 className="text-sm font-medium text-ink">Repository coverage</h2>
                  <p className="mt-0.5 text-[10px] text-ink-faint">
                    {activeReport.format} · {activeReport.imported_at}
                  </p>
                </div>
                <StatusBadge value={activeReport.freshness.status} />
              </div>
              <dl className="mt-3 grid grid-cols-2 gap-2 text-[11px]">
                <div><dt className="text-[10px] uppercase text-ink-faint">Line coverage</dt><dd className="mt-0.5 font-mono text-ink">{percent(activeReport.line_rate)}</dd></div>
                <div><dt className="text-[10px] uppercase text-ink-faint">Covered / total</dt><dd className="mt-0.5 font-mono text-ink">{formatCount(activeReport.covered_lines)} / {formatCount(activeReport.executable_lines)}</dd></div>
                <div><dt className="text-[10px] uppercase text-ink-faint">Uncovered</dt><dd className="mt-0.5 font-mono text-danger">{formatCount(activeReport.uncovered_lines)}</dd></div>
                <div><dt className="text-[10px] uppercase text-ink-faint">Branches</dt><dd className="mt-0.5 font-mono text-ink">{activeReport.branch_total ? `${activeReport.branch_covered}/${activeReport.branch_total}` : "—"}</dd></div>
                <div><dt className="text-[10px] uppercase text-ink-faint">Matched files</dt><dd className="mt-0.5 font-mono text-ink">{formatCount(activeReport.matched_files)}</dd></div>
                <div><dt className="text-[10px] uppercase text-ink-faint">Unmatched</dt><dd className="mt-0.5 font-mono text-warn">{formatCount(activeReport.unmatched_files)}</dd></div>
              </dl>
              <p className="mt-2 truncate font-mono text-[10px] text-ink-faint">
                revision {activeReport.revision ?? "unknown"}
              </p>
              <ul className="mt-2 space-y-1 text-[10px] text-ink-faint">
                {activeReport.freshness.reasons.map((reason) => <li key={reason}>{reason}</li>)}
              </ul>
              <Button variant="secondary" size="sm" className="mt-3" onClick={() => void analyzeGit()} disabled={gitLoading}>
                <Icon name="branch" className="size-3.5" />
                {gitLoading ? "Analyzing…" : "Coverage-aware Git impact"}
              </Button>
              {gitError ? <p role="alert" className="mt-2 text-[10px] text-danger">{gitError}</p> : null}
            </Panel>
          ) : null}
        </div>

        <div className="space-y-4">
          {selectedReportId ? (
            <Panel className="p-4">
              <div className="flex flex-wrap items-center gap-2">
                <input
                  value={fileQuery}
                  onChange={(event) => setFileQuery(event.target.value)}
                  placeholder="Search coverage files…"
                  aria-label="Search coverage files"
                  className="h-8 min-w-[180px] flex-1 rounded-lg border border-line bg-canvas px-2 text-[11px] text-ink"
                />
                <select
                  value={fileStatus}
                  onChange={(event) => setFileStatus(event.target.value)}
                  aria-label="Coverage file status"
                  className="h-8 rounded-lg border border-line bg-surface px-2 text-[11px] text-ink"
                >
                  <option value="">All files</option>
                  <option value="matched">Matched</option>
                  <option value="unmatched">Unmatched</option>
                  <option value="covered">Covered</option>
                  <option value="partial">Partial</option>
                  <option value="uncovered">Uncovered</option>
                  <option value="no_evidence">No evidence</option>
                </select>
                <span className="text-[10px] text-ink-faint">{formatCount(filesTotal)} files</span>
              </div>
              <div className="mt-2 max-h-[360px] overflow-auto">
                {loadingState ? <p role="status" className="text-[11px] text-ink-faint">Loading coverage…</p> : null}
                {!loadingState && files.length === 0 ? (
                  <p className="text-[11px] text-ink-faint">No file coverage matches this filter.</p>
                ) : null}
                <ul className="space-y-1">
                  {files.map((file) => (
                    <li key={file.id}>
                      <button
                        type="button"
                        aria-pressed={selectedFile?.id === file.id}
                        onClick={() => void chooseFile(file)}
                        className={cn(
                          "w-full rounded-lg border px-2 py-1.5 text-left transition-colors",
                          selectedFile?.id === file.id
                            ? "border-accent/40 bg-surface-raised"
                            : "border-line bg-canvas/30 hover:bg-surface-raised/60",
                        )}
                      >
                        <span className="flex items-center justify-between gap-2">
                          <span className="truncate font-mono text-[11px] text-ink">{file.path}</span>
                          <StatusBadge value={file.status} />
                        </span>
                        <span className="mt-0.5 flex gap-3 text-[10px] text-ink-faint">
                          <span>{formatCount(file.covered_lines)} covered</span>
                          <span className={file.uncovered_lines ? "text-danger" : ""}>{formatCount(file.uncovered_lines)} uncovered</span>
                          <span>{percent(file.line_rate)}</span>
                          {file.branch_total ? <span>{file.branch_covered}/{file.branch_total} branches</span> : null}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            </Panel>
          ) : (
            <Panel>
              <EmptyState
                icon={<Icon name="graph" className="size-5" />}
                title="No coverage evidence yet"
                description="Import a coverage.py/Cobertura XML or LCOV report to compare runtime-observed lines with static potential tests."
              />
            </Panel>
          )}

          {selectedFile && !selectedFile.matched ? (
            <Panel className="p-4">
              <p className="text-xs text-warn">
                This report path did not match an indexed file. RepoAtlas did not read any filesystem path for it.
              </p>
              <p className="mt-1 font-mono text-[10px] text-ink-faint">{selectedFile.path}</p>
            </Panel>
          ) : null}

          {fileDetail ? (
            <Panel className="p-4">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <h2 className="text-sm font-medium text-ink">Function coverage</h2>
                  <p className="mt-0.5 font-mono text-[10px] text-ink-faint">{fileDetail.file.path}</p>
                </div>
                <span className="rounded-full border border-accent/40 bg-accent/10 px-2 py-0.5 text-[9px] uppercase text-accent">
                  Runtime observed
                </span>
              </div>
              {fileDetail.functions.length === 0 ? (
                <p className="mt-2 text-[11px] text-ink-faint">No function symbols overlap reported lines.</p>
              ) : (
                <ul className="mt-2 space-y-1">
                  {selectedCoverageFunctions.map((item) => (
                    <li key={item.id}>
                      <button
                        type="button"
                        onClick={() => void chooseFunction(item.symbol_id)}
                        className="w-full rounded-lg border border-line bg-canvas/30 px-2 py-1.5 text-left hover:bg-surface-raised/60"
                      >
                        <span className="flex items-center justify-between gap-2">
                          <span className="truncate text-[11px] text-ink">{item.qualname}</span>
                          <StatusBadge value={item.status} />
                        </span>
                        <span className="mt-0.5 flex gap-3 text-[10px] text-ink-faint">
                          <span>{formatCount(item.covered_lines)} covered</span>
                          <span className={item.uncovered_lines ? "text-danger" : ""}>{formatCount(item.uncovered_lines)} uncovered</span>
                          <span>{percent(item.line_rate)}</span>
                          <span>{item.mapping_confidence}</span>
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
              <div className="mt-3">
                <p className="text-[10px] uppercase tracking-wide text-ink-faint">Reported lines</p>
                <div className="mt-1 flex max-h-24 flex-wrap gap-1 overflow-auto">
                  {fileDetail.lines.slice(0, 400).map((line) => (
                    <span
                      key={line.line}
                      title={`${line.line}: ${line.covered ? "executed" : "not executed"}${line.hits === null ? "" : ` (${line.hits})`}`}
                      className={cn(
                        "inline-flex min-w-7 justify-center rounded px-1 py-0.5 font-mono text-[9px]",
                        line.covered ? "bg-ok/15 text-ok" : "bg-danger/15 text-danger",
                      )}
                    >
                      {line.line}
                    </span>
                  ))}
                </div>
                {fileDetail.lines_truncated ? <p className="mt-1 text-[10px] text-warn">Line list truncated.</p> : null}
              </div>
            </Panel>
          ) : null}

          {functionDetail ? (
            <Panel className="p-4">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <h2 className="text-sm font-medium text-ink">{functionDetail.function.name}</h2>
                  <p className="mt-0.5 font-mono text-[10px] text-ink-faint">
                    {functionDetail.function.path}:{functionDetail.function.start_line}
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <StatusBadge value={functionDetail.coverage_status} />
                  <Link
                    href={explorerHref(repository.id, functionDetail.function.path, functionDetail.function.start_line)}
                    className="inline-flex items-center gap-1 text-[10px] text-ink-muted hover:text-ink"
                  >
                    <Icon name="code" className="size-3" /> source
                  </Link>
                </div>
              </div>
              {functionDetail.coverage ? (
                <div className="mt-2 rounded-lg border border-accent/30 bg-accent/5 p-2">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[10px] uppercase tracking-wide text-accent">Runtime observed</span>
                    <span className="font-mono text-[10px] text-ink">{percent(functionDetail.coverage.line_rate)}</span>
                  </div>
                  <p className="mt-1 text-[10px] text-ink-muted">
                    {formatCount(functionDetail.coverage.covered_lines)} covered ·{" "}
                    {formatCount(functionDetail.coverage.uncovered_lines)} uncovered reported executable line(s)
                  </p>
                  <p className="mt-1 text-[10px] text-ink-faint">
                    Freshness: {functionDetail.coverage.freshness?.status ?? "unknown"} · mapping {functionDetail.coverage.mapping_confidence}
                  </p>
                </div>
              ) : (
                <p className="mt-2 text-[11px] text-ink-faint">No runtime coverage evidence for this function.</p>
              )}
              <div className="mt-3 border-t border-line pt-2">
                <div className="flex items-center gap-2">
                  <span className="rounded-full border border-warn/40 bg-warn/10 px-2 py-0.5 text-[9px] uppercase text-warn">
                    Static potential
                  </span>
                  <span className="text-[10px] text-ink-faint">
                    {functionDetail.static_tests.length} test(s) reach this function through resolved calls
                  </span>
                </div>
                {functionDetail.static_tests.length === 0 ? (
                  <p className="mt-1 text-[10px] text-ink-faint">No static potential tests were detected.</p>
                ) : (
                  <ul className="mt-1 space-y-1">
                    {functionDetail.static_tests.map((test) => (
                      <li key={test.id} className="rounded border border-line bg-canvas/30 px-2 py-1 text-[10px]">
                        <span className="font-medium text-ink">{test.name}</span>
                        <span className="ml-2 font-mono text-ink-faint">{test.path}:{test.start_line}</span>
                        <span className="ml-2 text-ink-faint">{test.direct ? "direct" : `depth ${test.depth}`}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
              <ul className="mt-2 space-y-1 text-[10px] text-ink-faint">
                {functionDetail.limitations.map((item) => <li key={item}>{item}</li>)}
              </ul>
            </Panel>
          ) : null}

          {gitImpact ? (
            <Panel className="p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="text-sm font-medium text-ink">Coverage-aware Git impact</h2>
                  <p className="mt-0.5 text-[10px] text-ink-faint">
                    Changed functions with runtime evidence and static test relationships.
                  </p>
                </div>
                <span className="text-[10px] text-ink-faint">
                  {String(gitImpact.summary.overall_risk ?? "UNKNOWN")}
                </span>
              </div>
              {gitImpact.changed_functions?.length ? (
                <ul className="mt-2 space-y-1">
                  {gitImpact.changed_functions.map((item, index) => (
                    <li key={`${String(item.path)}:${String(item.qualname)}:${index}`} className="rounded-lg border border-line bg-canvas/30 p-2">
                      <div className="flex items-center justify-between gap-2">
                        <span className="truncate text-[11px] text-ink">{String(item.qualname)}</span>
                        <StatusBadge value={String((item.coverage as { status?: string } | null)?.status ?? "NO_EVIDENCE")} />
                      </div>
                      <p className="mt-0.5 font-mono text-[10px] text-ink-faint">
                        {String(item.path)}:{String(item.start_line)} · {String(item.change)}
                      </p>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="mt-2 text-[11px] text-ink-faint">No function-level Git changes were detected.</p>
              )}
              <ul className="mt-2 space-y-1 text-[10px] text-ink-faint">
                {gitImpact.limitations.map((item) => <li key={item}>{item}</li>)}
              </ul>
            </Panel>
          ) : null}
        </div>
      </div>
    </div>
  );
}
