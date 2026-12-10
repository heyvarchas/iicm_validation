import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  Download,
  FileWarning,
  Info,
  Loader2,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  XCircle,
} from 'lucide-react';
import { Fragment, useEffect, useState } from 'react';

import {
  fetchFileDetail,
  fetchStage1Summary,
  fetchSubmissionProgress,
  getProcessedDownloadUrl,
} from '../services/submissionService';
import type {
  FileOperationRecord,
  Stage1SummaryResponse,
  SubmissionFileRecord,
  SubmissionProgressResponse,
} from '../types/submission';
import { formatBytes, formatDateTime } from '../utils/format';

interface Stage1ProcessingPanelProps {
  submissionId: string;
  onStartAnother?: () => void;
}

const TERMINAL_STATUSES = new Set(['completed', 'completed_with_warnings', 'failed']);

const STAGE1_STEPS: Array<{ key: string; label: string }> = [
  { key: 'extraction', label: 'Extraction' },
  { key: 'inventory', label: 'File Inventory' },
  { key: 'inspection', label: 'Format Inspection' },
  { key: 'conversion', label: 'Conversion' },
  { key: 'validation', label: 'Validation' },
];

function getOutcomeBadge(status: string): { label: string; className: string } {
  switch (status) {
    case 'CONVERSION_SUCCESSFUL':
      return {
        label: 'Converted',
        className: 'border-sky-500/35 bg-sky-500/15 text-sky-300',
      };
    case 'EXPLICITLY_PERMITTED':
    case 'UNCHANGED':
      return {
        label: 'Already Compliant',
        className: 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300',
      };
    case 'UNSPECIFIED':
      return {
        label: 'Unspecified · Manual Review',
        className: 'border-amber-500/35 bg-amber-500/15 text-amber-300',
      };
    case 'ACTUAL_FORMAT_MISMATCH':
      return {
        label: 'Format Mismatch · Review',
        className: 'border-orange-500/40 bg-orange-500/15 text-orange-300',
      };
    case 'MANUAL_REVIEW_REQUIRED':
      return {
        label: 'Manual Review Required',
        className: 'border-amber-500/35 bg-amber-500/15 text-amber-200',
      };
    case 'CONVERSION_FAILED':
      return {
        label: 'Conversion Failed',
        className: 'border-rose-500/40 bg-rose-500/15 text-rose-300',
      };
    case 'EXPLICITLY_PROHIBITED':
      return {
        label: 'Prohibited',
        className: 'border-rose-500/40 bg-rose-500/15 text-rose-300',
      };
    case 'CONVERSION_REQUIRED':
      return {
        label: 'Converting',
        className: 'border-sky-500/30 bg-sky-500/10 text-sky-300',
      };
    default:
      return {
        label: status,
        className: 'border-slate-700 bg-slate-800 text-slate-300',
      };
  }
}

function getSubmissionStatusStyle(status: string): {
  label: string;
  className: string;
} {
  switch (status) {
    case 'completed':
      return {
        label: 'Completed',
        className: 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300',
      };
    case 'completed_with_warnings':
      return {
        label: 'Completed with Warnings',
        className: 'border-amber-500/35 bg-amber-500/15 text-amber-300',
      };
    case 'failed':
      return {
        label: 'Failed',
        className: 'border-rose-500/40 bg-rose-500/15 text-rose-300',
      };
    case 'queued':
      return {
        label: 'Queued',
        className: 'border-slate-700 bg-slate-800 text-slate-300',
      };
    default:
      return {
        label: status.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase()),
        className: 'border-sky-500/35 bg-sky-500/15 text-sky-300',
      };
  }
}

export function Stage1ProcessingPanel({
  submissionId,
  onStartAnother,
}: Stage1ProcessingPanelProps) {
  const [progress, setProgress] = useState<SubmissionProgressResponse | null>(null);
  const [summary, setSummary] = useState<Stage1SummaryResponse | null>(null);
  const [pollError, setPollError] = useState<string | null>(null);
  const [expandedFileId, setExpandedFileId] = useState<string | null>(null);
  const [fileOpsCache, setFileOpsCache] = useState<Record<string, FileOperationRecord[]>>({});
  const [loadingFileOps, setLoadingFileOps] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    let timerId: number | undefined;

    const poll = async () => {
      try {
        const prog = await fetchSubmissionProgress(submissionId);
        if (cancelled) return;
        setProgress(prog);
        setPollError(null);

        const sum = await fetchStage1Summary(submissionId);
        if (cancelled) return;
        setSummary(sum);

        if (!TERMINAL_STATUSES.has(prog.status)) {
          timerId = window.setTimeout(poll, 1200);
        }
      } catch (err) {
        if (cancelled) return;
        setPollError(
          err instanceof Error ? err.message : 'Unable to fetch Stage 1 status.',
        );
        timerId = window.setTimeout(poll, 2500);
      }
    };

    setProgress(null);
    setSummary(null);
    setExpandedFileId(null);
    setFileOpsCache({});
    void poll();

    return () => {
      cancelled = true;
      if (timerId !== undefined) window.clearTimeout(timerId);
    };
  }, [submissionId]);

  const handleToggleFile = async (file: SubmissionFileRecord) => {
    if (expandedFileId === file.id) {
      setExpandedFileId(null);
      return;
    }
    setExpandedFileId(file.id);
    if (fileOpsCache[file.id]) return;

    setLoadingFileOps(file.id);
    try {
      const detail = await fetchFileDetail(submissionId, file.id);
      setFileOpsCache((prev) => ({ ...prev, [file.id]: detail.operations }));
    } catch {
      setFileOpsCache((prev) => ({ ...prev, [file.id]: [] }));
    } finally {
      setLoadingFileOps(null);
    }
  };

  const currentStatus = progress?.status ?? summary?.submission.status ?? 'queued';
  const statusStyle = getSubmissionStatusStyle(currentStatus);
  const isTerminal = TERMINAL_STATUSES.has(currentStatus);
  const pct = progress?.percentage_completion ?? (isTerminal ? 100 : 5);
  const files = summary?.files ?? [];
  const counts = summary?.counts;

  return (
    <section
      aria-labelledby="stage1-processing-heading"
      className="rounded-lg border border-slate-800/90 bg-surface p-6 shadow-sm"
    >
      {/* Header & Submission Information */}
      <div className="flex flex-col gap-3 border-b border-slate-800/80 pb-4 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h2
              id="stage1-processing-heading"
              className="text-base font-semibold text-slate-100"
            >
              Stage 1 Audit Progress &amp; Results
            </h2>
            <span
              className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium ${statusStyle.className}`}
            >
              {!isTerminal && <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />}
              {currentStatus === 'completed' && (
                <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
              )}
              {currentStatus === 'completed_with_warnings' && (
                <AlertTriangle className="h-3 w-3" aria-hidden="true" />
              )}
              {currentStatus === 'failed' && (
                <XCircle className="h-3 w-3" aria-hidden="true" />
              )}
              {statusStyle.label}
            </span>
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 font-mono text-xs text-slate-400">
            <span>
              ID: <strong className="text-slate-200">{submissionId}</strong>
            </span>
            {summary?.submission && (
              <>
                <span>
                  Competition:{' '}
                  <strong className="text-sky-300">{summary.submission.competition_name}</strong>
                </span>
                <span>
                  Upload:{' '}
                  <strong className="text-slate-200">
                    {summary.submission.original_filename}
                  </strong>
                </span>
                <span>Uploaded: {formatDateTime(summary.submission.uploaded_at)}</span>
              </>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {summary?.download_ready && (
            <a
              href={getProcessedDownloadUrl(submissionId)}
              download
              className="inline-flex items-center gap-2 rounded-md border border-sky-500/40 bg-sky-500/15 px-3.5 py-2 text-xs font-medium text-sky-200 transition-colors hover:bg-sky-500/25"
            >
              <Download className="h-3.5 w-3.5" aria-hidden="true" />
              Download Processed ZIP
            </a>
          )}
          {onStartAnother && (
            <button
              type="button"
              onClick={onStartAnother}
              className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-elevated px-3 py-2 text-xs font-medium text-slate-300 transition-colors hover:bg-slate-800 hover:text-slate-100"
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              New Upload
            </button>
          )}
        </div>
      </div>

      {pollError && (
        <div className="mt-4 rounded-md border border-rose-500/35 bg-rose-500/10 p-3 text-xs text-rose-200">
          {pollError}
        </div>
      )}

      {/* Progress Bar & 5 Stage 1 Steps */}
      <div className="mt-5 rounded-md border border-slate-800 bg-canvas/70 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <span className="font-medium text-slate-200">
            {progress?.current_operation || 'Initializing Stage 1 pipeline...'}
          </span>
          <span className="font-mono text-sky-300">{pct.toFixed(0)}%</span>
        </div>

        <div className="mt-2 h-2 w-full overflow-hidden rounded-full bg-slate-800">
          <div
            className={`h-full transition-all duration-300 ${
              currentStatus === 'failed'
                ? 'bg-rose-500'
                : currentStatus === 'completed_with_warnings'
                  ? 'bg-amber-400'
                  : 'bg-sky-400'
            }`}
            style={{ width: `${Math.max(pct, 4)}%` }}
          />
        </div>

        <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-5">
          {STAGE1_STEPS.map((step) => {
            const state = progress?.stages?.[step.key] ?? 'pending';
            const stepStyles =
              state === 'completed'
                ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300'
                : state === 'in_progress'
                  ? 'border-sky-500/40 bg-sky-500/10 text-sky-300'
                  : state === 'failed'
                    ? 'border-rose-500/40 bg-rose-500/10 text-rose-300'
                    : 'border-slate-800 bg-elevated/50 text-slate-500';
            return (
              <div
                key={step.key}
                className={`flex items-center gap-2 rounded border px-2.5 py-2 text-xs ${stepStyles}`}
              >
                {state === 'completed' && (
                  <CheckCircle2 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                )}
                {state === 'in_progress' && (
                  <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" aria-hidden="true" />
                )}
                {state === 'failed' && (
                  <XCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                )}
                {state === 'pending' && (
                  <Clock className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                )}
                <span className="truncate font-medium">{step.label}</span>
              </div>
            );
          })}
        </div>
      </div>

      {/* Failure Alert (e.g. rejected archive) */}
      {currentStatus === 'failed' && (progress?.error_message || summary?.submission.error_message) && (
        <div className="mt-4 flex items-start gap-3 rounded-md border border-rose-500/40 bg-rose-500/10 p-4 text-xs text-rose-200">
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" aria-hidden="true" />
          <div>
            <p className="font-semibold text-rose-100">Stage 1 Processing Rejected / Failed</p>
            <p className="mt-1 leading-relaxed">
              {progress?.error_message || summary?.submission.error_message}
            </p>
            <p className="mt-1.5 text-rose-300/80">
              Original uploaded file(s) remain preserved verbatim in isolated original storage.
            </p>
          </div>
        </div>
      )}

      {/* Stage 1 Summary Metric Cards */}
      {counts && (
        <div className="mt-5 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
          <div className="rounded-md border border-slate-800 bg-elevated/60 p-3">
            <p className="text-[11px] uppercase tracking-wider text-slate-400">Inspected</p>
            <p className="mt-1 font-mono text-xl font-semibold text-slate-100">
              {counts.total_files_inspected}
            </p>
            <p className="mt-0.5 text-[11px] text-slate-500">
              {counts.ignored_os_files} OS files ignored
            </p>
          </div>
          <div className="rounded-md border border-emerald-500/25 bg-emerald-500/5 p-3">
            <p className="text-[11px] uppercase tracking-wider text-emerald-300/80">
              Already Compliant
            </p>
            <p className="mt-1 font-mono text-xl font-semibold text-emerald-300">
              {counts.compliant_files}
            </p>
            <p className="mt-0.5 text-[11px] text-slate-500">Unchanged &amp; verified</p>
          </div>
          <div className="rounded-md border border-sky-500/25 bg-sky-500/5 p-3">
            <p className="text-[11px] uppercase tracking-wider text-sky-300/80">Converted</p>
            <p className="mt-1 font-mono text-xl font-semibold text-sky-300">
              {counts.converted_files}
            </p>
            <p className="mt-0.5 text-[11px] text-slate-500">Signature verified</p>
          </div>
          <div className="rounded-md border border-rose-500/25 bg-rose-500/5 p-3">
            <p className="text-[11px] uppercase tracking-wider text-rose-300/80">
              Conversion Failures
            </p>
            <p className="mt-1 font-mono text-xl font-semibold text-rose-300">
              {counts.failed_conversions}
            </p>
            <p className="mt-0.5 text-[11px] text-slate-500">Logged in manifest</p>
          </div>
          <div className="rounded-md border border-amber-500/25 bg-amber-500/5 p-3">
            <p className="text-[11px] uppercase tracking-wider text-amber-300/80">
              Unspecified
            </p>
            <p className="mt-1 font-mono text-xl font-semibold text-amber-300">
              {counts.unspecified_files}
            </p>
            <p className="mt-0.5 text-[11px] text-slate-500">Not auto-converted</p>
          </div>
          <div className="rounded-md border border-amber-500/25 bg-amber-500/5 p-3">
            <p className="text-[11px] uppercase tracking-wider text-amber-200/80">
              Manual Review
            </p>
            <p className="mt-1 font-mono text-xl font-semibold text-amber-200">
              {counts.manual_review_files}
            </p>
            <p className="mt-0.5 text-[11px] text-slate-500">
              {counts.mismatch_files} mismatch · {counts.corrupted_files} corrupt
            </p>
          </div>
        </div>
      )}

      {/* File Processing Table */}
      {files.length > 0 && (
        <div className="mt-6">
          <div className="flex items-center justify-between gap-2 pb-2.5">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-300">
              File Inventory &amp; Stage 1 Processing Log ({files.length})
            </h3>
            <span className="text-[11px] text-slate-500">
              Click any row to inspect hashes &amp; operation history
            </span>
          </div>

          <div className="overflow-x-auto rounded-md border border-slate-800">
            <table className="min-w-full divide-y divide-slate-800 text-left text-xs">
              <thead className="bg-elevated/80 text-[11px] uppercase tracking-wider text-slate-400">
                <tr>
                  <th className="px-3 py-2.5 font-medium">Filename</th>
                  <th className="px-3 py-2.5 font-medium">Original Format</th>
                  <th className="px-3 py-2.5 font-medium">Detected Format</th>
                  <th className="px-3 py-2.5 font-medium">Required Format</th>
                  <th className="px-3 py-2.5 font-medium">Status</th>
                  <th className="px-3 py-2.5 font-medium">Action Taken</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/80 bg-canvas/50">
                {files.map((file) => {
                  const badge = getOutcomeBadge(file.processing_status);
                  const isExpanded = expandedFileId === file.id;
                  const isMismatch = file.detection_status === 'extension_mismatch';
                  return (
                    <Fragment key={file.id}>
                      <tr
                        onClick={() => void handleToggleFile(file)}
                        className="cursor-pointer transition-colors hover:bg-elevated/60"
                      >
                        <td className="px-3 py-2.5">
                          <div className="flex items-start gap-2">
                            {isExpanded ? (
                              <ChevronDown className="mt-0.5 h-3.5 w-3.5 shrink-0 text-slate-400" />
                            ) : (
                              <ChevronRight className="mt-0.5 h-3.5 w-3.5 shrink-0 text-slate-500" />
                            )}
                            <div className="min-w-0">
                              <p className="truncate font-mono font-medium text-slate-200">
                                {file.original_filename}
                              </p>
                              <p className="truncate text-[11px] text-slate-500">
                                {file.original_path} · {formatBytes(file.size_bytes)}
                                {file.deliverable_name ? ` · ${file.deliverable_name}` : ''}
                              </p>
                            </div>
                          </div>
                        </td>
                        <td className="whitespace-nowrap px-3 py-2.5 font-mono text-slate-300">
                          {file.original_extension || '(none)'}
                        </td>
                        <td className="whitespace-nowrap px-3 py-2.5 font-mono">
                          <span
                            className={
                              isMismatch || file.detection_status === 'corrupted'
                                ? 'text-orange-300'
                                : 'text-slate-200'
                            }
                          >
                            {file.detected_format.toUpperCase()}
                          </span>
                          {isMismatch && (
                            <span className="ml-1.5 inline-flex items-center rounded border border-orange-500/35 bg-orange-500/10 px-1.5 py-0.5 text-[10px] text-orange-300">
                              Mismatch
                            </span>
                          )}
                        </td>
                        <td className="px-3 py-2.5 font-mono text-slate-400">
                          {file.required_format || 'Unspecified'}
                        </td>
                        <td className="whitespace-nowrap px-3 py-2.5">
                          <span
                            className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-medium ${badge.className}`}
                          >
                            {badge.label}
                          </span>
                        </td>
                        <td className="max-w-xs px-3 py-2.5 text-slate-300">
                          {file.action_taken}
                        </td>
                      </tr>

                      {isExpanded && (
                        <tr className="bg-elevated/40">
                          <td colSpan={6} className="px-4 py-3">
                            <div className="space-y-3 text-xs">
                              <p className="text-slate-300">{file.reason}</p>
                              <div className="grid grid-cols-1 gap-2 font-mono text-[11px] text-slate-400 md:grid-cols-2">
                                <div>
                                  <span className="text-slate-500">MIME:</span> {file.mime_type}
                                </div>
                                <div>
                                  <span className="text-slate-500">Deliverable:</span>{' '}
                                  {file.deliverable_category} ({file.deliverable_confidence})
                                </div>
                                <div className="truncate">
                                  <span className="text-slate-500">Original SHA-256:</span>{' '}
                                  {file.sha256}
                                </div>
                                <div className="truncate">
                                  <span className="text-slate-500">Processed Output:</span>{' '}
                                  {file.processed_path
                                    ? `${file.processed_path} (${file.processed_sha256?.slice(0, 12)}…)`
                                    : 'Omitted from processed ZIP (see manifest)'}
                                </div>
                              </div>

                              <div className="border-t border-slate-800 pt-2">
                                <p className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                                  Recorded Operation Trail
                                </p>
                                {loadingFileOps === file.id ? (
                                  <p className="text-slate-500">Loading operation log...</p>
                                ) : (fileOpsCache[file.id] || []).length === 0 ? (
                                  <p className="text-slate-500">No operations recorded.</p>
                                ) : (
                                  <ul className="space-y-1">
                                    {(fileOpsCache[file.id] || []).map((op) => (
                                      <li
                                        key={op.id}
                                        className="flex items-start gap-2 text-[11px] text-slate-300"
                                      >
                                        <span
                                          className={`mt-1 h-1.5 w-1.5 shrink-0 rounded-full ${
                                            op.success ? 'bg-emerald-400' : 'bg-amber-400'
                                          }`}
                                        />
                                        <span>
                                          <strong className="font-mono text-sky-300">
                                            [{op.stage}:{op.operation_type}]
                                          </strong>{' '}
                                          {op.explanation}
                                        </span>
                                      </li>
                                    ))}
                                  </ul>
                                )}
                              </div>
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

      {/* Stage 2 & Stage 3 Forthcoming Notice */}
      <div className="mt-5 grid grid-cols-1 gap-3 border-t border-slate-800/80 pt-4 sm:grid-cols-2">
        <div className="flex items-start gap-2.5 rounded-md border border-slate-800 bg-canvas/70 px-3.5 py-2.5 text-xs">
          <FileWarning className="mt-0.5 h-4 w-4 shrink-0 text-slate-500" aria-hidden="true" />
          <div>
            <p className="font-medium text-slate-300">
              Stage 2 · Naming &amp; Image References{' '}
              <span className="ml-1 rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
                Forthcoming
              </span>
            </p>
            <p className="mt-0.5 text-[11px] text-slate-500">
              Filename compliance and reverse-image lookup will append to this Stage 1 audit trail in a future iteration.
            </p>
          </div>
        </div>
        <div className="flex items-start gap-2.5 rounded-md border border-slate-800 bg-canvas/70 px-3.5 py-2.5 text-xs">
          <Sparkles className="mt-0.5 h-4 w-4 shrink-0 text-slate-500" aria-hidden="true" />
          <div>
            <p className="font-medium text-slate-300">
              Stage 3 · AI Detection &amp; Final Report{' '}
              <span className="ml-1 rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
                Forthcoming
              </span>
            </p>
            <p className="mt-0.5 text-[11px] text-slate-500">
              AI-generation assessment and consolidated audit report generation are not yet active.
            </p>
          </div>
        </div>
      </div>

      {/* Immutable original storage guarantee */}
      <div className="mt-3 flex items-center gap-2 text-[11px] text-slate-500">
        <Info className="h-3.5 w-3.5 shrink-0 text-sky-400" aria-hidden="true" />
        <span>
          Original submission files remain unmodified in{' '}
          <code className="text-slate-300">
            {summary?.submission.original_storage_path || `uploads/${submissionId}/original`}
          </code>
          . Downloaded ZIP includes <code className="text-slate-300">stage1_processing_manifest.json</code>.
        </span>
      </div>
    </section>
  );
}
