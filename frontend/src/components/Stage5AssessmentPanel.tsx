import {
  AlertOctagon,
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  Cpu,
  Download,
  FileWarning,
  Info,
  Loader2,
  RefreshCw,
  ShieldAlert,
  XCircle,
} from 'lucide-react';
import { Fragment, useEffect, useState } from 'react';

import {
  fetchStage5FileDetail,
  fetchStage5Files,
  fetchStage5Progress,
  fetchStage5Summary,
  getStage5ReportDownloadUrl,
  triggerStage5Run,
} from '../services/stage5Service';
import type {
  AIAssessmentFileSummaryRecord,
  Stage5FileDetailResponse,
  Stage5FilesListResponse,
  Stage5ProgressResponse,
  Stage5SummaryResponse,
} from '../types/stage5';
import { formatDateTime } from '../utils/format';
import { ComplianceEvaluationPanel } from './ComplianceEvaluationPanel';

interface Stage5AssessmentPanelProps {
  submissionId: string;
}

const TERMINAL_STAGE5 = new Set([
  'completed',
  'completed_with_warnings',
  'failed',
  'skipped',
]);

const STAGE5_STEPS: Array<{ key: string; label: string }> = [
  { key: 'dispatch', label: 'Strategy Dispatch' },
  { key: 'file_assessment', label: 'File-Specific Analysis' },
  { key: 'scoring', label: 'Evidence Scoring' },
  { key: 'reporting', label: 'Final Report Generation' },
];

const INLINE_METRICS_LIMIT = 4;

const RED_FLAG_WARNING_DEFAULT =
  'High AI-generation indicators detected. This assessment is not proof of AI generation and requires human review.';

const NOT_ASSESSABLE_DEFAULT =
  'Not assessable — no reliable assessment method is currently available for this file type.';

function getAssessmentStatusBadge(status: string): { label: string; className: string } {
  switch (status) {
    case 'assessed':
      return {
        label: 'Assessed',
        className: 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300',
      };
    case 'insufficient_evidence':
      return {
        label: 'Insufficient Evidence',
        className: 'border-slate-600 bg-slate-800/90 text-slate-300',
      };
    case 'not_assessable':
      return {
        label: 'Not Assessable',
        className: 'border-amber-500/35 bg-amber-500/15 text-amber-300',
      };
    case 'assessment_failed':
      return {
        label: 'Assessment Failed',
        className: 'border-rose-500/40 bg-rose-500/15 text-rose-300',
      };
    default:
      return {
        label: status.replace(/_/g, ' '),
        className: 'border-sky-500/35 bg-sky-500/15 text-sky-300',
      };
  }
}

function getClassificationBadge(
  classification: string | null,
  redFlag: boolean,
): { label: string; className: string } | null {
  if (!classification) return null;
  if (redFlag || classification === 'high_indication') {
    return {
      label: 'High Indication · RED FLAG',
      className: 'border-rose-500/60 bg-rose-500/20 text-rose-200 font-semibold',
    };
  }
  switch (classification) {
    case 'elevated_indication':
      return {
        label: 'Elevated Indication',
        className: 'border-amber-500/45 bg-amber-500/15 text-amber-200',
      };
    case 'limited_indication':
      return {
        label: 'Limited Indication',
        className: 'border-slate-600 bg-slate-800/90 text-slate-200',
      };
    case 'low_indication':
      return {
        label: 'Low Indication',
        className: 'border-slate-700 bg-slate-900/90 text-slate-300',
      };
    default:
      return {
        label: classification.replace(/_/g, ' '),
        className: 'border-slate-700 bg-slate-800 text-slate-300',
      };
  }
}

function getRunStatusStyle(status: string): { label: string; className: string } {
  switch (status) {
    case 'completed':
      return {
        label: 'Completed',
        className: 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300',
      };
    case 'completed_with_warnings':
      return {
        label: 'Completed · Review Flags',
        className: 'border-amber-500/40 bg-amber-500/15 text-amber-200',
      };
    case 'failed':
      return {
        label: 'Failed',
        className: 'border-rose-500/40 bg-rose-500/15 text-rose-300',
      };
    case 'queued':
    case 'pending':
      return {
        label: 'Queued',
        className: 'border-slate-700 bg-slate-800 text-slate-300',
      };
    default:
      return {
        label: status.replace(/_/g, ' '),
        className: 'border-sky-500/35 bg-sky-500/15 text-sky-300',
      };
  }
}

export function Stage5AssessmentPanel({ submissionId }: Stage5AssessmentPanelProps) {
  const [progress, setProgress] = useState<Stage5ProgressResponse | null>(null);
  const [summary, setSummary] = useState<Stage5SummaryResponse | null>(null);
  const [filesPage, setFilesPage] = useState<Stage5FilesListResponse | null>(null);
  const [statusFilter, setStatusFilter] = useState<string>('all');
  const [pageNum, setPageNum] = useState(1);

  const [expandedFileId, setExpandedFileId] = useState<string | null>(null);
  const [detailCache, setDetailCache] = useState<Record<string, Stage5FileDetailResponse>>({});
  const [loadingDetailId, setLoadingDetailId] = useState<string | null>(null);
  const [detailedMetricsFileId, setDetailedMetricsFileId] = useState<string | null>(null);

  const [isTriggering, setIsTriggering] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reloadNonce, setReloadNonce] = useState(0);

  useEffect(() => {
    let cancelled = false;
    let timerId: number | null = null;
    const controller = new AbortController();

    const loadDetails = async () => {
      try {
        const sum = await fetchStage5Summary(submissionId, controller.signal);
        if (cancelled) return;
        setSummary(sum);
        if (sum.run) {
          const filesRes = await fetchStage5Files(
            submissionId,
            pageNum,
            50,
            statusFilter === 'red_flag'
              ? { redFlagOnly: true }
              : statusFilter !== 'all'
                ? { status: statusFilter }
                : undefined,
            controller.signal,
          );
          if (!cancelled) setFilesPage(filesRes);
        }
      } catch (err) {
        if (!cancelled && !controller.signal.aborted) {
          setError(err instanceof Error ? err.message : 'Failed to load Stage 5 AI assessment.');
        }
      }
    };

    const poll = async () => {
      try {
        const prog = await fetchStage5Progress(submissionId, controller.signal);
        if (cancelled) return;
        setProgress(prog);
        setError(null);

        if (TERMINAL_STAGE5.has(prog.status)) {
          await loadDetails();
          return;
        }
        timerId = window.setTimeout(() => {
          void poll();
        }, 1200);
      } catch (err) {
        if (cancelled || controller.signal.aborted) return;
        setError(err instanceof Error ? err.message : 'Failed to poll Stage 5 progress.');
        timerId = window.setTimeout(() => {
          void poll();
        }, 2500);
      }
    };

    void poll();
    return () => {
      cancelled = true;
      controller.abort();
      if (timerId !== null) window.clearTimeout(timerId);
    };
  }, [submissionId, reloadNonce]);

  useEffect(() => {
    if (!summary?.run) return;
    const controller = new AbortController();
    fetchStage5Files(
      submissionId,
      pageNum,
      50,
      statusFilter === 'red_flag'
        ? { redFlagOnly: true }
        : statusFilter !== 'all'
          ? { status: statusFilter }
          : undefined,
      controller.signal,
    )
      .then((res) => setFilesPage(res))
      .catch(() => {});
    return () => controller.abort();
  }, [submissionId, summary?.run?.id, pageNum, statusFilter]);

  const handleToggleFile = async (row: AIAssessmentFileSummaryRecord) => {
    if (expandedFileId === row.file_id) {
      setExpandedFileId(null);
      return;
    }
    setExpandedFileId(row.file_id);
    if (detailCache[row.file_id]) return;

    setLoadingDetailId(row.file_id);
    try {
      const detail = await fetchStage5FileDetail(submissionId, row.file_id);
      setDetailCache((prev) => ({ ...prev, [row.file_id]: detail }));
    } catch {
      // keep expandable area showing summary info cleanly
    } finally {
      setLoadingDetailId(null);
    }
  };

  const handleRerunStage5 = async () => {
    setIsTriggering(true);
    setError(null);
    try {
      await triggerStage5Run(submissionId);
      setDetailCache({});
      setExpandedFileId(null);
      setDetailedMetricsFileId(null);
      setReloadNonce((n) => n + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to trigger Stage 5 rerun.');
    } finally {
      setIsTriggering(false);
    }
  };

  const currentStatus = progress?.status ?? summary?.stage5_status ?? 'queued';
  const isTerminal = TERMINAL_STAGE5.has(currentStatus);
  const pct = progress?.percentage_completion ?? (isTerminal ? 100 : 5);
  const statusStyle = getRunStatusStyle(currentStatus);
  const run = summary?.run;
  const counts = summary?.counts;

  const focusedDetail = detailedMetricsFileId ? detailCache[detailedMetricsFileId] : null;

  return (
    <>
    <section
      aria-labelledby="stage5-panel-heading"
      className="rounded-lg border border-slate-800/90 bg-surface p-6 shadow-sm"
    >
      {/* Header */}
      <div className="flex flex-col gap-3 border-b border-slate-800/80 pb-4 lg:flex-row lg:items-center lg:justify-between">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1.5 font-mono text-xs font-semibold uppercase tracking-wider text-sky-400">
              <Cpu className="h-3.5 w-3.5" aria-hidden="true" />
              Stage 5 · Multimodal AI-Generation Assessment
            </span>
            <span
              className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium ${statusStyle.className}`}
            >
              {!isTerminal && <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />}
              {statusStyle.label}
            </span>
            {run && (
              <span className="rounded border border-slate-700 bg-canvas px-2 py-0.5 font-mono text-[11px] text-slate-400">
                Run #{run.run_number}
              </span>
            )}
          </div>
          <h2 id="stage5-panel-heading" className="mt-1.5 text-base font-semibold text-slate-100">
            File-Specific AI-Generation Indicators &amp; Human Review Report
          </h2>
          <p className="mt-1 text-xs text-slate-400">
            {progress?.current_operation ||
              run?.current_operation ||
              'Waiting for Stage 2 completion to start Stage 5 assessment...'}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {summary?.report_ready && (
            <a
              href={getStage5ReportDownloadUrl(submissionId)}
              download
              className="inline-flex items-center gap-1.5 rounded-md border border-emerald-500/40 bg-emerald-500/15 px-3 py-1.5 text-xs font-medium text-emerald-200 transition-colors hover:bg-emerald-500/25"
            >
              <Download className="h-3.5 w-3.5" aria-hidden="true" />
              Download Stage 5 Report (JSON)
            </a>
          )}
          <button
            type="button"
            disabled={isTriggering || !isTerminal}
            onClick={() => void handleRerunStage5()}
            className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-elevated px-3 py-1.5 text-xs font-medium text-slate-200 transition-colors hover:border-sky-500/60 hover:text-sky-200 disabled:opacity-50"
          >
            <RefreshCw
              className={`h-3.5 w-3.5 ${isTriggering ? 'animate-spin' : ''}`}
              aria-hidden="true"
            />
            Re-run Stage 5
          </button>
        </div>
      </div>

      {/* Explicit Human Review & Non-Proof Disclaimer */}
      <div className="mt-4 flex items-start gap-2.5 rounded-md border border-sky-500/25 bg-sky-500/5 px-3.5 py-2.5 text-xs text-sky-100/90">
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-sky-400" aria-hidden="true" />
        <p>
          <strong>Assessment Philosophy:</strong> AI-generation scores above{' '}
          <span className="font-mono font-semibold text-rose-300">
            {summary?.red_flag_threshold ?? 70}%
          </span>{' '}
          (strictly &gt;70%; exactly 70% is Elevated, not a red flag) trigger a review flag.
          Scores are heuristic indicators — <strong>never proof</strong> of AI generation or a
          rule violation. External detection APIs:{' '}
          <span className="font-mono text-slate-200">
            {run?.external_detectors_enabled ? 'ENABLED (opt-in)' : 'DISABLED (local-only)'}
          </span>
          .
        </p>
      </div>

      {/* Progress Bar & Step Indicators */}
      <div className="mt-4">
        <div className="flex items-center justify-between text-xs text-slate-400">
          <span>Stage 5 Progress</span>
          <span className="font-mono text-slate-200">{pct.toFixed(0)}%</span>
        </div>
        <div className="mt-1.5 h-2 w-full overflow-hidden rounded-full bg-slate-800">
          <div
            className={`h-full transition-all duration-300 ${
              currentStatus === 'failed'
                ? 'bg-rose-500'
                : (counts?.red_flag_files ?? 0) > 0
                  ? 'bg-rose-400'
                  : 'bg-sky-400'
            }`}
            style={{ width: `${Math.min(100, Math.max(2, pct))}%` }}
          />
        </div>
        <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
          {STAGE5_STEPS.map((step) => {
            const st = progress?.steps?.[step.key] ?? 'pending';
            return (
              <div
                key={step.key}
                className="flex items-center gap-2 rounded border border-slate-800/80 bg-canvas/60 px-2.5 py-1.5 text-[11px]"
              >
                {st === 'completed' ? (
                  <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-400" />
                ) : st === 'in_progress' ? (
                  <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-sky-400" />
                ) : st === 'failed' ? (
                  <XCircle className="h-3.5 w-3.5 shrink-0 text-rose-400" />
                ) : (
                  <Clock className="h-3.5 w-3.5 shrink-0 text-slate-500" />
                )}
                <span className="truncate text-slate-300">{step.label}</span>
              </div>
            );
          })}
        </div>
      </div>

      {error && (
        <div className="mt-4 rounded-md border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-200">
          {error}
        </div>
      )}

      {/* Overall Submission Assessment KPI Cards */}
      {counts && (
        <div className="mt-5 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
          <div className="rounded-md border border-slate-800 bg-canvas/70 p-3">
            <p className="text-[11px] uppercase tracking-wider text-slate-400">Total Files</p>
            <p className="mt-1 font-mono text-lg font-semibold text-slate-100">
              {counts.total_files}
            </p>
          </div>
          <div className="rounded-md border border-emerald-500/25 bg-emerald-500/5 p-3">
            <p className="text-[11px] uppercase tracking-wider text-emerald-300/80">Assessed</p>
            <p className="mt-1 font-mono text-lg font-semibold text-emerald-300">
              {counts.assessed_files}
            </p>
          </div>
          <div className="rounded-md border border-slate-700/80 bg-canvas/70 p-3">
            <p className="text-[11px] uppercase tracking-wider text-slate-400">
              Insufficient Evidence
            </p>
            <p className="mt-1 font-mono text-lg font-semibold text-slate-200">
              {counts.insufficient_evidence_files}
            </p>
          </div>
          <div className="rounded-md border border-amber-500/25 bg-amber-500/5 p-3">
            <p className="text-[11px] uppercase tracking-wider text-amber-300/80">Not Assessable</p>
            <p className="mt-1 font-mono text-lg font-semibold text-amber-300">
              {counts.not_assessable_files}
            </p>
          </div>
          <div className="rounded-md border border-rose-500/25 bg-rose-500/5 p-3">
            <p className="text-[11px] uppercase tracking-wider text-rose-300/80">Failures</p>
            <p className="mt-1 font-mono text-lg font-semibold text-rose-300">
              {counts.failed_files}
            </p>
          </div>
          <div
            className={`rounded-md border p-3 ${
              counts.red_flag_files > 0
                ? 'border-rose-500/60 bg-rose-500/15'
                : 'border-slate-800 bg-canvas/70'
            }`}
          >
            <p className="text-[11px] uppercase tracking-wider text-rose-300">
              Red Flags (&gt;70%)
            </p>
            <p className="mt-1 font-mono text-lg font-semibold text-rose-200">
              {counts.red_flag_files}
            </p>
          </div>
        </div>
      )}

      {/* High-Risk Banner if any file triggered >70% */}
      {counts && counts.red_flag_files > 0 && (
        <div
          role="alert"
          className="mt-4 flex items-start gap-2.5 rounded-md border border-rose-500/50 bg-rose-500/15 px-4 py-3 text-xs text-rose-100"
        >
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" aria-hidden="true" />
          <div>
            <p className="font-semibold text-rose-200">
              {counts.red_flag_files} file(s) exceeded the 70% AI-generation indicator threshold
            </p>
            <p className="mt-0.5 text-rose-100/90">
              {summary?.red_flag_warning_text || RED_FLAG_WARNING_DEFAULT}
            </p>
          </div>
        </div>
      )}

      {/* Filter Bar & Per-File Results Table */}
      {run && (
        <div className="mt-5">
          <div className="flex flex-wrap items-center justify-between gap-2 pb-3">
            <h3 className="text-sm font-semibold text-slate-200">Per-File AI Assessment Results</h3>
            <div className="flex flex-wrap gap-1.5 text-xs">
              {[
                { key: 'all', label: 'All Files' },
                { key: 'red_flag', label: 'Red Flags (>70%)' },
                { key: 'assessed', label: 'Assessed' },
                { key: 'insufficient_evidence', label: 'Insufficient Evidence' },
                { key: 'not_assessable', label: 'Not Assessable' },
                { key: 'assessment_failed', label: 'Failed' },
              ].map((tab) => (
                <button
                  key={tab.key}
                  type="button"
                  onClick={() => {
                    setStatusFilter(tab.key);
                    setPageNum(1);
                  }}
                  className={`rounded border px-2.5 py-1 transition-colors ${
                    statusFilter === tab.key
                      ? 'border-sky-500/60 bg-sky-500/20 text-sky-100'
                      : 'border-slate-800 bg-canvas/60 text-slate-400 hover:text-slate-200'
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>
          </div>

          <div className="overflow-x-auto rounded-md border border-slate-800">
            <table className="min-w-full divide-y divide-slate-800 text-left text-xs">
              <thead className="bg-canvas/80 text-[11px] uppercase tracking-wider text-slate-400">
                <tr>
                  <th className="px-3 py-2.5">File</th>
                  <th className="px-3 py-2.5">Type</th>
                  <th className="px-3 py-2.5">Status</th>
                  <th className="px-3 py-2.5">Indicator Score</th>
                  <th className="px-3 py-2.5">Classification</th>
                  <th className="px-3 py-2.5">Engine</th>
                  <th className="px-3 py-2.5 text-right">Evidence</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/80 bg-surface">
                {(filesPage?.items ?? []).length === 0 && (
                  <tr>
                    <td colSpan={7} className="px-4 py-6 text-center text-slate-500">
                      No files match the selected filter.
                    </td>
                  </tr>
                )}
                {(filesPage?.items ?? []).map((row) => {
                  const isExpanded = expandedFileId === row.file_id;
                  const statusBadge = getAssessmentStatusBadge(row.assessment_status);
                  const clsBadge = getClassificationBadge(row.classification, row.red_flag);
                  const detail = detailCache[row.file_id];
                  const isLoadingDetail = loadingDetailId === row.file_id;

                  return (
                    <Fragment key={row.id}>
                      <tr
                        onClick={() => void handleToggleFile(row)}
                        className={`cursor-pointer transition-colors hover:bg-elevated/60 ${
                          row.red_flag ? 'bg-rose-500/5' : ''
                        }`}
                      >
                        <td className="px-3 py-2.5">
                          <div className="flex items-center gap-2">
                            {isExpanded ? (
                              <ChevronDown className="h-3.5 w-3.5 shrink-0 text-sky-400" />
                            ) : (
                              <ChevronRight className="h-3.5 w-3.5 shrink-0 text-slate-500" />
                            )}
                            <div className="min-w-0">
                              <p className="truncate font-mono font-medium text-slate-100">
                                {row.filename}
                              </p>
                              <p className="truncate text-[11px] text-slate-500">
                                {row.relative_path}
                              </p>
                            </div>
                          </div>
                        </td>
                        <td className="px-3 py-2.5 font-mono uppercase text-slate-300">
                          {row.file_type}
                        </td>
                        <td className="px-3 py-2.5">
                          <span
                            className={`inline-flex rounded border px-2 py-0.5 text-[11px] font-medium ${statusBadge.className}`}
                          >
                            {statusBadge.label}
                          </span>
                        </td>
                        <td className="px-3 py-2.5 font-mono">
                          {row.overall_score !== null ? (
                            <span
                              className={
                                row.red_flag
                                  ? 'font-bold text-rose-300'
                                  : row.overall_score > 50
                                    ? 'font-semibold text-amber-300'
                                    : 'text-slate-200'
                              }
                            >
                              {row.overall_score.toFixed(1)}%
                            </span>
                          ) : (
                            <span className="text-slate-500">—</span>
                          )}
                        </td>
                        <td className="px-3 py-2.5">
                          {clsBadge ? (
                            <span
                              className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[11px] ${clsBadge.className}`}
                            >
                              {row.red_flag && (
                                <AlertOctagon className="h-3 w-3 shrink-0" aria-hidden="true" />
                              )}
                              {clsBadge.label}
                            </span>
                          ) : (
                            <span className="text-slate-500">Unclassified</span>
                          )}
                        </td>
                        <td className="px-3 py-2.5 font-mono text-[11px] text-slate-400">
                          {row.engine_used}
                        </td>
                        <td className="px-3 py-2.5 text-right font-mono text-slate-300">
                          {row.evidence_count} / {row.metrics_count}m
                        </td>
                      </tr>

                      {/* Expandable Technical Details */}
                      {isExpanded && (
                        <tr className="bg-canvas/75">
                          <td colSpan={7} className="px-4 py-4">
                            <div className="space-y-3">
                              {/* Red Flag Warning Banner */}
                              {row.red_flag && (
                                <div className="flex items-start gap-2 rounded-md border border-rose-500/50 bg-rose-500/15 px-3 py-2.5 text-xs text-rose-100">
                                  <AlertOctagon className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
                                  <p className="font-medium">
                                    {row.red_flag_warning || RED_FLAG_WARNING_DEFAULT}
                                  </p>
                                </div>
                              )}

                              {/* Not Assessable Notice */}
                              {row.assessment_status === 'not_assessable' && (
                                <div className="flex items-start gap-2 rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2.5 text-xs text-amber-100">
                                  <FileWarning className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
                                  <div>
                                    <p className="font-medium">{NOT_ASSESSABLE_DEFAULT}</p>
                                    {row.sufficiency_reason && (
                                      <p className="mt-1 text-amber-200/80">
                                        {row.sufficiency_reason}
                                      </p>
                                    )}
                                  </div>
                                </div>
                              )}

                              {/* Insufficient Evidence Reason */}
                              {row.assessment_status === 'insufficient_evidence' && (
                                <div className="rounded-md border border-slate-700 bg-slate-900/70 px-3 py-2 text-xs text-slate-300">
                                  <span className="font-semibold text-slate-200">
                                    Insufficient Evidence:
                                  </span>{' '}
                                  {row.sufficiency_reason}
                                </div>
                              )}

                              {/* Assessment Failure */}
                              {row.assessment_status === 'assessment_failed' && (
                                <div className="rounded-md border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
                                  <p className="font-semibold">
                                    Assessment Failed (NOT a negative AI-generation result)
                                  </p>
                                  <p className="mt-0.5 text-rose-300/90">
                                    {row.error_message || row.sufficiency_reason}
                                  </p>
                                </div>
                              )}

                              {/* Score Type & Techniques */}
                              <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                                <div className="rounded border border-slate-800 bg-surface/80 p-3">
                                  <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                                    Detection Techniques &amp; Score Type
                                  </p>
                                  <p className="mt-1 text-xs text-slate-300">
                                    Score type:{' '}
                                    <code className="text-sky-300">
                                      {row.score_type || 'none (no score assigned)'}
                                    </code>{' '}
                                    · Calibrated probability:{' '}
                                    <span className="font-mono text-slate-200">
                                      {row.is_calibrated_probability ? 'Yes' : 'No'}
                                    </span>
                                  </p>
                                  {row.techniques_used.length > 0 && (
                                    <ul className="mt-2 list-disc space-y-0.5 pl-4 text-[11px] text-slate-400">
                                      {row.techniques_used.map((tech) => (
                                        <li key={tech}>{tech}</li>
                                      ))}
                                    </ul>
                                  )}
                                </div>

                                <div className="rounded border border-slate-800 bg-surface/80 p-3">
                                  <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                                    Models / Detectors &amp; Limitations
                                  </p>
                                  {row.detector_info.length > 0 && (
                                    <ul className="mt-1 space-y-1 text-[11px] text-slate-300">
                                      {row.detector_info.map((det) => (
                                        <li key={`${det.detector_name}-${det.model_version}`}>
                                          <span className="font-mono text-sky-300">
                                            {det.detector_name} v{det.model_version}
                                          </span>{' '}
                                          ({det.deployment_mode}) — {det.interpretation}
                                        </li>
                                      ))}
                                    </ul>
                                  )}
                                  {row.limitations.length > 0 && (
                                    <ul className="mt-2 list-disc space-y-0.5 pl-4 text-[11px] text-amber-200/80">
                                      {row.limitations.slice(0, 4).map((lim, idx) => (
                                        <li key={idx}>{lim}</li>
                                      ))}
                                    </ul>
                                  )}
                                </div>
                              </div>

                              {/* Detailed Metrics & Evidence (Loaded on demand) */}
                              {isLoadingDetail ? (
                                <div className="flex items-center gap-2 py-2 text-xs text-slate-400">
                                  <Loader2 className="h-3.5 w-3.5 animate-spin text-sky-400" />
                                  Loading individual technical metrics and evidence...
                                </div>
                              ) : detail ? (
                                <div className="space-y-3">
                                  {/* Evidence Items */}
                                  {detail.evidence.length > 0 && (
                                    <div className="rounded border border-slate-800 bg-surface/80 p-3">
                                      <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                                        Supporting Evidence ({detail.evidence.length})
                                      </p>
                                      <ul className="mt-2 space-y-1.5 text-xs">
                                        {detail.evidence.map((ev) => (
                                          <li
                                            key={ev.id}
                                            className="flex items-start justify-between gap-3 rounded border border-slate-800/80 bg-canvas/60 px-2.5 py-1.5"
                                          >
                                            <div>
                                              <span className="font-mono text-[11px] text-sky-300">
                                                [{ev.evidence_type}]
                                              </span>{' '}
                                              <span className="text-slate-200">
                                                {ev.evidence_description}
                                              </span>
                                            </div>
                                            <div className="shrink-0 font-mono text-[11px] text-slate-400">
                                              {ev.video_timestamp_seconds !== null &&
                                                `t=${ev.video_timestamp_seconds.toFixed(2)}s `}
                                              {ev.document_page !== null &&
                                                `p.${ev.document_page} `}
                                              {ev.file_location || ''}
                                            </div>
                                          </li>
                                        ))}
                                      </ul>
                                    </div>
                                  )}

                                  {/* Metrics: inline if <= 4, otherwise concise summary + jump link to detailed metrics section */}
                                  {detail.metrics.length > 0 && (
                                    <div className="rounded border border-slate-800 bg-surface/80 p-3">
                                      <div className="flex items-center justify-between gap-2">
                                        <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                                          Technical Metrics ({detail.metrics.length})
                                        </p>
                                        {detail.metrics.length > INLINE_METRICS_LIMIT && (
                                          <a
                                            href="#stage5-detailed-metrics"
                                            onClick={() => setDetailedMetricsFileId(row.file_id)}
                                            className="text-[11px] font-medium text-sky-400 underline hover:text-sky-300"
                                          >
                                            View all {detail.metrics.length} metrics in detailed
                                            report section ↓
                                          </a>
                                        )}
                                      </div>

                                      <div className="mt-2 grid grid-cols-1 gap-2 md:grid-cols-2">
                                        {detail.metrics
                                          .slice(
                                            0,
                                            detail.metrics.length <= INLINE_METRICS_LIMIT
                                              ? detail.metrics.length
                                              : 2,
                                          )
                                          .map((m) => (
                                            <div
                                              key={m.id}
                                              className="rounded border border-slate-800 bg-canvas/60 p-2.5 text-[11px]"
                                            >
                                              <div className="flex items-center justify-between gap-2">
                                                <span className="font-mono font-semibold text-slate-200">
                                                  {m.metric_name}
                                                </span>
                                                <span className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                                                  {m.contributes_to_score &&
                                                  m.indicator_score !== null
                                                    ? `${m.indicator_score.toFixed(1)}% (${m.reliability})`
                                                    : 'Observational'}
                                                </span>
                                              </div>
                                              <p className="mt-1 text-slate-300">
                                                {m.metric_interpretation}
                                              </p>
                                              <p className="mt-0.5 text-slate-500">
                                                {m.evidence_description}
                                              </p>
                                            </div>
                                          ))}
                                      </div>
                                    </div>
                                  )}
                                </div>
                              ) : null}
                            </div>
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Detailed Metrics Section at the End of the Report (linked when a file has >4 metrics) */}
      {focusedDetail && (
        <div
          id="stage5-detailed-metrics"
          className="mt-6 rounded-md border border-sky-500/30 bg-canvas/80 p-4"
        >
          <div className="flex items-center justify-between gap-2 border-b border-slate-800 pb-2">
            <div>
              <h3 className="text-sm font-semibold text-slate-100">
                Detailed Technical Metrics —{' '}
                <span className="font-mono text-sky-300">
                  {focusedDetail.file_assessment.filename}
                </span>
              </h3>
              <p className="text-[11px] text-slate-400">
                Complete breakdown of all {focusedDetail.metrics.length} measured metrics,
                correlation groups, weights, and reliability caveats.
              </p>
            </div>
            <button
              type="button"
              onClick={() => setDetailedMetricsFileId(null)}
              className="rounded border border-slate-700 bg-elevated px-2 py-1 text-[11px] text-slate-300 hover:text-white"
            >
              Close
            </button>
          </div>
          <div className="mt-3 overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-800 text-left text-[11px]">
              <thead className="text-slate-400">
                <tr>
                  <th className="px-2 py-2">Metric</th>
                  <th className="px-2 py-2">Category / Group</th>
                  <th className="px-2 py-2">Value</th>
                  <th className="px-2 py-2">Indicator</th>
                  <th className="px-2 py-2">Interpretation &amp; Limitations</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {focusedDetail.metrics.map((m) => (
                  <tr key={m.id}>
                    <td className="px-2 py-2 font-mono text-slate-200">{m.metric_name}</td>
                    <td className="px-2 py-2 font-mono text-slate-400">
                      {m.metric_category}
                      <br />
                      <span className="text-[10px] text-slate-500">{m.correlation_group}</span>
                    </td>
                    <td className="px-2 py-2 font-mono text-slate-300">
                      {m.metric_value_num !== null
                        ? `${m.metric_value_num}${m.metric_unit ? ` ${m.metric_unit}` : ''}`
                        : m.metric_value_text || '—'}
                    </td>
                    <td className="px-2 py-2 font-mono">
                      {m.contributes_to_score && m.indicator_score !== null ? (
                        <span className="text-sky-300">{m.indicator_score.toFixed(1)}%</span>
                      ) : (
                        <span className="text-slate-500">Observational</span>
                      )}
                    </td>
                    <td className="px-2 py-2 text-slate-300">
                      <p>{m.metric_interpretation}</p>
                      {m.limitations && (
                        <p className="mt-0.5 text-[10px] text-amber-200/75">
                          Limitation: {m.limitations}
                        </p>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Footer Metadata & Human Review Disclaimer */}
      <div className="mt-5 flex flex-col gap-2 border-t border-slate-800/80 pt-3 text-[11px] text-slate-500 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-start gap-2">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-400" aria-hidden="true" />
          <span>{summary?.human_review_disclaimer}</span>
        </div>
        {run?.completed_at && (
          <span className="shrink-0 font-mono text-slate-400">
            Completed {formatDateTime(run.completed_at)}
          </span>
        )}
      </div>
    </section>

    {/* Itch 6 Final Rule-Based Compliance Evaluation & Report Panel */}
    {isTerminal && (
      <div className="mt-6">
        <ComplianceEvaluationPanel submissionId={submissionId} />
      </div>
    )}
    </>
  );
}
