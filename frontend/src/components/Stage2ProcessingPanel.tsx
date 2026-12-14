import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  Download,
  ExternalLink,
  FileSignature,
  Image as ImageIcon,
  Info,
  Loader2,
  RefreshCw,
  ScanSearch,
  ShieldAlert,
  XCircle,
} from 'lucide-react';
import { Fragment, useEffect, useState } from 'react';

import {
  fetchStage2ImageDetail,
  fetchStage2Images,
  fetchStage2Naming,
  fetchStage2Progress,
  fetchStage2Summary,
  getStage2ThumbnailAbsoluteUrl,
  triggerStage2Run,
} from '../services/stage2Service';
import { getProcessedDownloadUrl } from '../services/submissionService';
import type {
  ExtractedImageWithDiscoveryRecord,
  FileRenameOperationRecord,
  Stage2ImageDetailResponse,
  Stage2ImagesListResponse,
  Stage2NamingListResponse,
  Stage2ProgressResponse,
  Stage2SummaryResponse,
} from '../types/stage2';
import { formatBytes, formatDateTime } from '../utils/format';
import {
  formatAuditCandidateHeader,
  formatPrimaryMatchDisplay,
  getMissingProviderFallbackHint,
  isUnscoredSourceProvider,
} from '../utils/stage2SourceDisplay';
import { Stage5AssessmentPanel } from './Stage5AssessmentPanel';

interface Stage2ProcessingPanelProps {
  submissionId: string;
}

const TERMINAL_STAGE2 = new Set([
  'completed',
  'completed_with_warnings',
  'failed',
  'skipped',
]);

const STAGE2_STEPS: Array<{ key: string; label: string }> = [
  { key: 'naming', label: 'Naming Validation & Renaming' },
  { key: 'image_extraction', label: 'Image Extraction & Hashing' },
  { key: 'source_discovery', label: 'Reverse Image Search' },
  { key: 'packaging', label: 'Manifest & Package Update' },
];

function getRenameBadge(status: string): { label: string; className: string } {
  switch (status) {
    case 'already_compliant':
      return {
        label: 'Already Compliant',
        className: 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300',
      };
    case 'renamed':
      return {
        label: 'Renamed',
        className: 'border-sky-500/35 bg-sky-500/15 text-sky-300',
      };
    case 'renamed_with_collision_suffix':
      return {
        label: 'Renamed · Collision Handled',
        className: 'border-amber-500/40 bg-amber-500/15 text-amber-300',
      };
    case 'skipped_excluded':
      return {
        label: 'Excluded in Stage 1',
        className: 'border-slate-700 bg-slate-800 text-slate-400',
      };
    case 'failed':
      return {
        label: 'Rename Failed',
        className: 'border-rose-500/40 bg-rose-500/15 text-rose-300',
      };
    default:
      return {
        label: status,
        className: 'border-slate-700 bg-slate-800 text-slate-300',
      };
  }
}

function getSearchStatusBadge(status: string): { label: string; className: string } {
  switch (status) {
    case 'matches_found':
      return {
        label: 'High-Confidence Match',
        className: 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300',
      };
    case 'no_reliable_match':
      return {
        label: 'No Reliable Match',
        className: 'border-slate-600/80 bg-slate-800/80 text-slate-300',
      };
    case 'not_assessable':
      return {
        label: 'Not Assessable',
        className: 'border-amber-500/35 bg-amber-500/15 text-amber-300',
      };
    case 'filtered_out':
      return {
        label: 'Filtered (UI/Tiny)',
        className: 'border-slate-700 bg-slate-900 text-slate-400',
      };
    case 'provider_not_configured':
      return {
        label: 'Provider Not Configured',
        className: 'border-amber-500/40 bg-amber-500/15 text-amber-200',
      };
    case 'provider_timeout':
      return {
        label: 'Provider Timeout',
        className: 'border-rose-500/40 bg-rose-500/15 text-rose-300',
      };
    case 'provider_rate_limited':
      return {
        label: 'Rate Limited',
        className: 'border-orange-500/40 bg-orange-500/15 text-orange-300',
      };
    case 'provider_unavailable':
    case 'provider_error':
      return {
        label: 'Provider Error',
        className: 'border-rose-500/40 bg-rose-500/15 text-rose-300',
      };
    default:
      return {
        label: status.replace(/_/g, ' '),
        className: 'border-sky-500/35 bg-sky-500/15 text-sky-300',
      };
  }
}

function getStage2StatusStyle(status: string): { label: string; className: string } {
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
    case 'pending':
      return {
        label: status === 'queued' ? 'Queued' : 'Pending',
        className: 'border-slate-700 bg-slate-800 text-slate-300',
      };
    default:
      return {
        label: status.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase()),
        className: 'border-sky-500/35 bg-sky-500/15 text-sky-300',
      };
  }
}

export function Stage2ProcessingPanel({ submissionId }: Stage2ProcessingPanelProps) {
  const [progress, setProgress] = useState<Stage2ProgressResponse | null>(null);
  const [summary, setSummary] = useState<Stage2SummaryResponse | null>(null);
  const [namingPage, setNamingPage] = useState<Stage2NamingListResponse | null>(null);
  const [imagesPage, setImagesPage] = useState<Stage2ImagesListResponse | null>(null);
  const [pollError, setPollError] = useState<string | null>(null);
  const [isTriggering, setIsTriggering] = useState(false);
  const [pollNonce, setPollNonce] = useState(0);

  const [namingPageNum, setNamingPageNum] = useState(1);
  const [imagesPageNum, setImagesPageNum] = useState(1);
  const [imageStatusFilter, setImageStatusFilter] = useState<string>('');

  const [expandedRenameId, setExpandedRenameId] = useState<string | null>(null);
  const [expandedImageId, setExpandedImageId] = useState<string | null>(null);
  const [imageDetailCache, setImageDetailCache] = useState<
    Record<string, Stage2ImageDetailResponse>
  >({});
  const [loadingImageDetail, setLoadingImageDetail] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    let timerId: number | undefined;

    const poll = async () => {
      try {
        const prog = await fetchStage2Progress(submissionId);
        if (cancelled) return;
        setProgress(prog);
        setPollError(null);

        const sum = await fetchStage2Summary(submissionId);
        if (cancelled) return;
        setSummary(sum);

        if (sum.run) {
          const [nam, imgs] = await Promise.all([
            fetchStage2Naming(submissionId, namingPageNum, 50),
            fetchStage2Images(
              submissionId,
              imagesPageNum,
              20,
              imageStatusFilter || undefined,
            ),
          ]);
          if (cancelled) return;
          setNamingPage(nam);
          setImagesPage(imgs);
        }

        if (!TERMINAL_STAGE2.has(prog.status)) {
          timerId = window.setTimeout(poll, 1400);
        }
      } catch (err) {
        if (cancelled) return;
        setPollError(
          err instanceof Error ? err.message : 'Unable to fetch Stage 2 status.',
        );
        timerId = window.setTimeout(poll, 2500);
      }
    };

    void poll();
    return () => {
      cancelled = true;
      if (timerId !== undefined) window.clearTimeout(timerId);
    };
  }, [submissionId, namingPageNum, imagesPageNum, imageStatusFilter, pollNonce]);

  const handleRerunStage2 = async () => {
    setIsTriggering(true);
    setPollError(null);
    try {
      await triggerStage2Run(submissionId);
      setImageDetailCache({});
      setPollNonce((n) => n + 1);
    } catch (err) {
      setPollError(
        err instanceof Error ? err.message : 'Failed to queue Stage 2 run.',
      );
    } finally {
      setIsTriggering(false);
    }
  };

  const handleToggleImage = async (img: ExtractedImageWithDiscoveryRecord) => {
    if (expandedImageId === img.id) {
      setExpandedImageId(null);
      return;
    }
    setExpandedImageId(img.id);
    if (imageDetailCache[img.id]) return;

    setLoadingImageDetail(img.id);
    try {
      const detail = await fetchStage2ImageDetail(submissionId, img.id);
      setImageDetailCache((prev) => ({ ...prev, [img.id]: detail }));
    } catch {
      // Fall back gracefully to summary data already present on `img`
    } finally {
      setLoadingImageDetail(null);
    }
  };

  const currentStatus = progress?.status ?? summary?.stage2_status ?? 'queued';
  const isTerminal = TERMINAL_STAGE2.has(currentStatus);
  const statusStyle = getStage2StatusStyle(currentStatus);
  const pct = progress?.percentage_completion ?? (isTerminal ? 100 : 5);
  const run = summary?.run ?? null;
  const namingCounts = summary?.naming_counts;
  const imageCounts = summary?.image_counts;

  const renameItems: FileRenameOperationRecord[] = namingPage?.items ?? [];
  const imageItems: ExtractedImageWithDiscoveryRecord[] = imagesPage?.items ?? [];

  return (
    <>
    <section
      aria-labelledby="stage2-processing-heading"
      className="rounded-lg border border-slate-800/90 bg-surface p-6 shadow-sm"
    >
      {/* Stage 2 Header */}
      <div className="flex flex-col gap-3 border-b border-slate-800/80 pb-4 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h2
              id="stage2-processing-heading"
              className="text-base font-semibold text-slate-100"
            >
              Stage 2 · Naming Convention &amp; Image Source Discovery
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
              {currentStatus === 'failed' && <XCircle className="h-3 w-3" aria-hidden="true" />}
              {statusStyle.label}
            </span>
          </div>

          {run && (
            <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 font-mono text-xs text-slate-400">
              <span>
                Run: <strong className="text-slate-200">#{run.run_number}</strong>
              </span>
              <span>
                Prefix:{' '}
                <strong className="text-sky-300">
                  {run.iit_code}_{run.event_code}_
                </strong>
              </span>
              <span>
                IIT Code:{' '}
                <strong
                  className={
                    run.is_temporary_iit_code ? 'text-amber-300' : 'text-emerald-300'
                  }
                >
                  {run.iit_code} ({run.is_temporary_iit_code ? 'TEMPORARY' : 'Confirmed'})
                </strong>
              </span>
              <span>
                Search Provider:{' '}
                <strong className="text-slate-200">{run.search_provider}</strong>
              </span>
              {run.completed_at && (
                <span>Completed: {formatDateTime(run.completed_at)}</span>
              )}
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {summary?.download_ready && (
            <a
              href={getProcessedDownloadUrl(submissionId)}
              download
              className="inline-flex items-center gap-2 rounded-md border border-emerald-500/40 bg-emerald-500/15 px-3.5 py-2 text-xs font-medium text-emerald-200 transition-colors hover:bg-emerald-500/25"
            >
              <Download className="h-3.5 w-3.5" aria-hidden="true" />
              Download Renamed ZIP
            </a>
          )}
          <button
            type="button"
            disabled={isTriggering}
            onClick={() => void handleRerunStage2()}
            className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-elevated px-3 py-2 text-xs font-medium text-slate-300 transition-colors hover:bg-slate-800 hover:text-slate-100 disabled:opacity-50"
          >
            <RefreshCw
              className={`h-3.5 w-3.5 ${isTriggering ? 'animate-spin' : ''}`}
              aria-hidden="true"
            />
            Re-run Stage 2
          </button>
        </div>
      </div>

      {pollError && (
        <div className="mt-4 rounded-md border border-rose-500/35 bg-rose-500/10 p-3 text-xs text-rose-200">
          {pollError}
        </div>
      )}

      {/* Stage 2 Live Progress */}
      <div className="mt-5 rounded-md border border-slate-800 bg-canvas/70 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <span className="font-medium text-slate-200">
            {progress?.current_operation || 'Waiting for Stage 2 worker...'}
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

        <div className="mt-4 grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
          {STAGE2_STEPS.map((step) => {
            const state = progress?.steps?.[step.key] ?? 'pending';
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

      {/* Temporary IIT Code Warning Banner */}
      {run?.is_temporary_iit_code && (
        <div className="mt-4 flex items-start gap-3 rounded-md border border-amber-500/40 bg-amber-500/10 p-4 text-xs text-amber-100">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" aria-hidden="true" />
          <div>
            <p className="font-semibold text-amber-200">
              Temporary IIT Code Active ({run.iit_code}) — Not Officially Confirmed
            </p>
            <p className="mt-1 leading-relaxed text-amber-100/90">
              {run.iit_code_note ||
                `TEMPORARY fixed IIT code (${run.iit_code}) assigned for this offline event awaiting its official IIT code. Update COMPETITION_IIT_CODES or TEMPORARY_IIT_CODE_COMPETITIONS once the confirmed IIT code is issued and re-run Stage 2.`}
            </p>
          </div>
        </div>
      )}

      {/* Stage 2 Failure Alert */}
      {currentStatus === 'failed' && (progress?.error_message || run?.error_message) && (
        <div className="mt-4 flex items-start gap-3 rounded-md border border-rose-500/40 bg-rose-500/10 p-4 text-xs text-rose-200">
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" aria-hidden="true" />
          <div>
            <p className="font-semibold text-rose-100">Stage 2 Processing Failed</p>
            <p className="mt-1 leading-relaxed">
              {progress?.error_message || run?.error_message}
            </p>
          </div>
        </div>
      )}

      {/* ==================================================================== */}
      {/* PART A — NAMING CONVENTION SECTION                                   */}
      {/* ==================================================================== */}
      {run && namingCounts && (
        <div className="mt-6 rounded-lg border border-slate-800/90 bg-canvas/40 p-5">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 pb-3">
            <div className="flex items-center gap-2">
              <FileSignature className="h-4 w-4 text-sky-400" aria-hidden="true" />
              <h3 className="text-sm font-semibold text-slate-100">
                Part A · Naming Convention Validation &amp; Automated Renaming
              </h3>
            </div>
            <span className="font-mono text-xs text-slate-400">
              Pattern:{' '}
              <code className="text-sky-300">
                {run.iit_code}_{run.event_code}_&lt;ORIGINAL_FILENAME&gt;
              </code>
            </span>
          </div>

          {/* Naming KPI Cards */}
          <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
            <div className="rounded-md border border-slate-800 bg-elevated/60 p-3">
              <p className="text-[11px] uppercase tracking-wider text-slate-400">
                Total Inspected
              </p>
              <p className="mt-1 font-mono text-xl font-semibold text-slate-100">
                {namingCounts.total_files_inspected}
              </p>
              <p className="mt-0.5 text-[11px] text-slate-500">
                {namingCounts.skipped_files} Stage 1 excluded
              </p>
            </div>
            <div className="rounded-md border border-emerald-500/25 bg-emerald-500/5 p-3">
              <p className="text-[11px] uppercase tracking-wider text-emerald-300/80">
                Already Compliant
              </p>
              <p className="mt-1 font-mono text-xl font-semibold text-emerald-300">
                {namingCounts.already_compliant_files}
              </p>
              <p className="mt-0.5 text-[11px] text-slate-500">Prefix intact</p>
            </div>
            <div className="rounded-md border border-sky-500/25 bg-sky-500/5 p-3">
              <p className="text-[11px] uppercase tracking-wider text-sky-300/80">
                Successfully Renamed
              </p>
              <p className="mt-1 font-mono text-xl font-semibold text-sky-300">
                {namingCounts.renamed_files}
              </p>
              <p className="mt-0.5 text-[11px] text-slate-500">
                {namingCounts.collision_count} collision(s) resolved
              </p>
            </div>
            <div className="rounded-md border border-rose-500/25 bg-rose-500/5 p-3">
              <p className="text-[11px] uppercase tracking-wider text-rose-300/80">
                Failed Renames
              </p>
              <p className="mt-1 font-mono text-xl font-semibold text-rose-300">
                {namingCounts.failed_renames}
              </p>
              <p className="mt-0.5 text-[11px] text-slate-500">Audited errors</p>
            </div>
            <div
              className={`rounded-md border p-3 ${
                run.is_temporary_iit_code
                  ? 'border-amber-500/35 bg-amber-500/10'
                  : 'border-slate-800 bg-elevated/60'
              }`}
            >
              <p className="text-[11px] uppercase tracking-wider text-slate-400">
                IIT Code Used
              </p>
              <p
                className={`mt-1 font-mono text-xl font-semibold ${
                  run.is_temporary_iit_code ? 'text-amber-300' : 'text-slate-100'
                }`}
              >
                {run.iit_code}
              </p>
              <p className="mt-0.5 text-[11px] text-slate-400">
                {run.is_temporary_iit_code ? 'Temporary · Unconfirmed' : 'Confirmed Official'}
              </p>
            </div>
          </div>

          {/* Per-file expandable naming table */}
          {renameItems.length > 0 && (
            <div className="mt-4">
              <div className="overflow-x-auto rounded-md border border-slate-800">
                <table className="min-w-full divide-y divide-slate-800 text-left text-xs">
                  <thead className="bg-elevated/80 text-[11px] uppercase tracking-wider text-slate-400">
                    <tr>
                      <th className="px-3 py-2.5 font-medium">Original File</th>
                      <th className="px-3 py-2.5 font-medium">Final Standardized File</th>
                      <th className="px-3 py-2.5 font-medium">Code / Event</th>
                      <th className="px-3 py-2.5 font-medium">Rename Status</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/80 bg-canvas/50">
                    {renameItems.map((item) => {
                      const badge = getRenameBadge(item.status);
                      const isExpanded = expandedRenameId === item.id;
                      return (
                        <Fragment key={item.id}>
                          <tr
                            onClick={() =>
                              setExpandedRenameId(isExpanded ? null : item.id)
                            }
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
                                  <p className="truncate font-mono text-slate-200">
                                    {item.original_filename}
                                  </p>
                                  <p className="truncate text-[11px] text-slate-500">
                                    {item.original_path}
                                  </p>
                                </div>
                              </div>
                            </td>
                            <td className="px-3 py-2.5 font-mono">
                              {item.final_filename ? (
                                <div>
                                  <p className="truncate font-medium text-sky-200">
                                    {item.final_filename}
                                  </p>
                                  <p className="truncate text-[11px] text-slate-500">
                                    {item.final_path}
                                  </p>
                                </div>
                              ) : (
                                <span className="text-slate-500">— (Omitted)</span>
                              )}
                            </td>
                            <td className="whitespace-nowrap px-3 py-2.5 font-mono text-slate-300">
                              {item.iit_code}_{item.event_code}
                              {item.is_temporary_iit_code && (
                                <span className="ml-1.5 rounded border border-amber-500/40 bg-amber-500/15 px-1 py-0.5 text-[10px] text-amber-300">
                                  TEMPORARY
                                </span>
                              )}
                            </td>
                            <td className="whitespace-nowrap px-3 py-2.5">
                              <span
                                className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-medium ${badge.className}`}
                              >
                                {badge.label}
                              </span>
                            </td>
                          </tr>
                          {isExpanded && (
                            <tr className="bg-elevated/40">
                              <td colSpan={4} className="px-4 py-3 text-xs">
                                <p className="text-slate-300">{item.reason}</p>
                                {item.collision_resolution && (
                                  <p className="mt-1.5 text-amber-300">
                                    Collision Resolution: {item.collision_resolution}
                                  </p>
                                )}
                                {item.error_message && (
                                  <p className="mt-1.5 text-rose-300">
                                    Error: {item.error_message}
                                  </p>
                                )}
                                <div className="mt-2 grid grid-cols-1 gap-1.5 font-mono text-[11px] text-slate-400 md:grid-cols-2">
                                  <div>
                                    <span className="text-slate-500">Stage 1 Input Path:</span>{' '}
                                    {item.stage1_path || 'N/A'}
                                  </div>
                                  <div>
                                    <span className="text-slate-500">Compliance Check:</span>{' '}
                                    {item.compliance_issue}
                                  </div>
                                  <div className="truncate">
                                    <span className="text-slate-500">Source SHA-256:</span>{' '}
                                    {item.source_sha256 || 'N/A'}
                                  </div>
                                  <div className="truncate">
                                    <span className="text-slate-500">Final SHA-256:</span>{' '}
                                    {item.final_sha256 || 'N/A'}
                                    {item.source_sha256 &&
                                      item.final_sha256 &&
                                      item.source_sha256 === item.final_sha256 && (
                                        <span className="ml-1.5 text-emerald-400">
                                          (content unchanged)
                                        </span>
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

              {namingPage && namingPage.total > namingPage.page_size && (
                <div className="mt-3 flex items-center justify-between text-xs text-slate-400">
                  <span>
                    Showing page {namingPage.page} of{' '}
                    {Math.ceil(namingPage.total / namingPage.page_size)} ({namingPage.total}{' '}
                    files)
                  </span>
                  <div className="flex gap-2">
                    <button
                      type="button"
                      disabled={namingPageNum <= 1}
                      onClick={() => setNamingPageNum((p) => Math.max(1, p - 1))}
                      className="rounded border border-slate-700 bg-elevated px-2.5 py-1 text-slate-300 disabled:opacity-40"
                    >
                      Previous
                    </button>
                    <button
                      type="button"
                      disabled={namingPageNum * namingPage.page_size >= namingPage.total}
                      onClick={() => setNamingPageNum((p) => p + 1)}
                      className="rounded border border-slate-700 bg-elevated px-2.5 py-1 text-slate-300 disabled:opacity-40"
                    >
                      Next
                    </button>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {/* ==================================================================== */}
      {/* PART B — IMAGE SOURCE DISCOVERY SECTION                              */}
      {/* ==================================================================== */}
      {run && imageCounts && (
        <div className="mt-6 rounded-lg border border-slate-800/90 bg-canvas/40 p-5">
          <div className="flex flex-col gap-2 border-b border-slate-800 pb-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-center gap-2">
              <ScanSearch className="h-4 w-4 text-sky-400" aria-hidden="true" />
              <h3 className="text-sm font-semibold text-slate-100">
                Part B · Image Extraction &amp; Online Source Discovery
              </h3>
            </div>
            <div className="flex items-center gap-2">
              <label htmlFor="stage2-image-filter" className="text-[11px] text-slate-400">
                Filter:
              </label>
              <select
                id="stage2-image-filter"
                value={imageStatusFilter}
                onChange={(e) => {
                  setImageStatusFilter(e.target.value);
                  setImagesPageNum(1);
                }}
                className="rounded border border-slate-700 bg-elevated px-2 py-1 text-xs text-slate-200"
              >
                <option value="">All Discovered Images</option>
                <option value="matches_found">High-Confidence Matches</option>
                <option value="no_reliable_match">No Reliable Match</option>
                <option value="not_assessable">Not Assessable</option>
                <option value="provider_not_configured">Provider Not Configured</option>
                <option value="filtered_out">Filtered Out (UI/Tiny)</option>
              </select>
            </div>
          </div>

          {/* Image Source Discovery KPI Cards */}
          <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
            <div className="rounded-md border border-slate-800 bg-elevated/60 p-3">
              <p className="text-[11px] uppercase tracking-wider text-slate-400">
                Discovered
              </p>
              <p className="mt-1 font-mono text-xl font-semibold text-slate-100">
                {imageCounts.total_images_discovered}
              </p>
              <p className="mt-0.5 text-[11px] text-slate-500">
                {imageCounts.unique_images_count} unique · {imageCounts.duplicate_images_count} dup
              </p>
            </div>
            <div className="rounded-md border border-sky-500/25 bg-sky-500/5 p-3">
              <p className="text-[11px] uppercase tracking-wider text-sky-300/80">
                Analysed
              </p>
              <p className="mt-1 font-mono text-xl font-semibold text-sky-300">
                {imageCounts.images_analysed}
              </p>
              <p className="mt-0.5 text-[11px] text-slate-500">
                {imageCounts.near_duplicate_images_count} near-dup
              </p>
            </div>
            <div className="rounded-md border border-emerald-500/25 bg-emerald-500/5 p-3">
              <p className="text-[11px] uppercase tracking-wider text-emerald-300/80">
                High-Conf Matches
              </p>
              <p className="mt-1 font-mono text-xl font-semibold text-emerald-300">
                {imageCounts.images_with_high_confidence_match}
              </p>
              <p className="mt-0.5 text-[11px] text-slate-500">Top 2 reliable URLs</p>
            </div>
            <div className="rounded-md border border-slate-700 bg-elevated/60 p-3">
              <p className="text-[11px] uppercase tracking-wider text-slate-400">
                No Reliable Match
              </p>
              <p className="mt-1 font-mono text-xl font-semibold text-slate-200">
                {imageCounts.images_no_reliable_match}
              </p>
              <p className="mt-0.5 text-[11px] text-slate-500">Not assumed AI</p>
            </div>
            <div className="rounded-md border border-amber-500/25 bg-amber-500/5 p-3">
              <p className="text-[11px] uppercase tracking-wider text-amber-300/80">
                Not Assessable
              </p>
              <p className="mt-1 font-mono text-xl font-semibold text-amber-300">
                {imageCounts.images_not_assessable}
              </p>
              <p className="mt-0.5 text-[11px] text-slate-500">
                {imageCounts.filtered_out_images_count} UI/tiny filtered
              </p>
            </div>
            <div className="rounded-md border border-rose-500/25 bg-rose-500/5 p-3">
              <p className="text-[11px] uppercase tracking-wider text-rose-300/80">
                Provider Errors
              </p>
              <p className="mt-1 font-mono text-xl font-semibold text-rose-300">
                {imageCounts.provider_error_count}
              </p>
              <p className="mt-0.5 text-[11px] text-slate-500">
                {run.provider_configured ? run.search_provider : 'Unconfigured'}
              </p>
            </div>
          </div>

          {/* Provider Configuration Warning Banner */}
          {!run.provider_configured && (
            <div className="mt-4 flex items-start gap-3 rounded-md border border-amber-500/35 bg-amber-500/10 p-3.5 text-xs text-amber-100">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" aria-hidden="true" />
              <div>
                <p className="font-semibold text-amber-200">
                  Reverse Image Search Provider Unavailable (Missing Configuration)
                </p>
                <p className="mt-0.5 text-amber-100/90">
                  {run.provider_status_message ||
                    getMissingProviderFallbackHint(
                      imagesPage?.search_provider ?? run.search_provider,
                    )}
                </p>
              </div>
            </div>
          )}

          {/* Extracted Images & Discovery List */}
          {imageItems.length === 0 ? (
            <div className="mt-4 rounded-md border border-slate-800 bg-canvas/60 p-6 text-center text-xs text-slate-400">
              No extracted images match the current filter.
            </div>
          ) : (
            <div className="mt-4 space-y-3">
              {imageItems.map((img) => {
                const job = img.search_job;
                const searchStatus = job?.search_status ?? (img.assessable ? 'pending' : 'not_assessable');
                const sBadge = getSearchStatusBadge(searchStatus);
                const thumbUrl = getStage2ThumbnailAbsoluteUrl(img.thumbnail_url);
                const isExpanded = expandedImageId === img.id;
                const detail = imageDetailCache[img.id];
                const jobProvider = job?.search_provider ?? imagesPage?.search_provider ?? run.search_provider;
                const jobIsUnscored = isUnscoredSourceProvider(jobProvider, undefined, job);

                return (
                  <div
                    key={img.id}
                    className="rounded-md border border-slate-800 bg-canvas/70 p-4"
                  >
                    <div className="flex flex-col gap-4 sm:flex-row">
                      {/* Thumbnail Preview */}
                      <div className="flex h-20 w-20 shrink-0 items-center justify-center overflow-hidden rounded border border-slate-800 bg-elevated">
                        {thumbUrl ? (
                          <img
                            src={thumbUrl}
                            alt={`Extracted from ${img.parent_original_path}`}
                            className="h-full w-full object-cover"
                            loading="lazy"
                          />
                        ) : (
                          <ImageIcon className="h-6 w-6 text-slate-600" aria-hidden="true" />
                        )}
                      </div>

                      {/* Core Info & Primary Top-2 Reliable Source Links */}
                      <div className="min-w-0 flex-1 space-y-2">
                        <div className="flex flex-wrap items-start justify-between gap-2">
                          <div className="min-w-0">
                            <p className="truncate font-mono text-xs font-medium text-slate-100">
                              {img.parent_final_path || img.parent_original_path}
                            </p>
                            <p className="mt-0.5 text-[11px] text-slate-400">
                              Location:{' '}
                              <span className="font-mono text-slate-300">
                                {img.image_location || 'standalone'}
                              </span>
                              {img.width && img.height && (
                                <>
                                  {' '}
                                  · {img.width}×{img.height}px{' '}
                                  {img.image_format?.toUpperCase()}
                                </>
                              )}
                              {img.is_exact_duplicate && (
                                <span className="ml-2 rounded border border-sky-500/35 bg-sky-500/10 px-1.5 py-0.5 text-[10px] text-sky-300">
                                  Exact Duplicate
                                </span>
                              )}
                              {img.near_duplicate_of_image_id && (
                                <span className="ml-2 rounded border border-amber-500/35 bg-amber-500/10 px-1.5 py-0.5 text-[10px] text-amber-300">
                                  Near-Duplicate (d={img.near_duplicate_hamming_distance})
                                </span>
                              )}
                            </p>
                          </div>

                          <div className="flex flex-wrap items-center gap-2">
                            <span
                              className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${sBadge.className}`}
                            >
                              {sBadge.label}
                            </span>
                            <button
                              type="button"
                              onClick={() => void handleToggleImage(img)}
                              className="inline-flex items-center gap-1 rounded border border-slate-700 bg-elevated px-2 py-0.5 text-[11px] text-slate-300 hover:border-sky-500/50 hover:text-sky-200"
                            >
                              {isExpanded ? (
                                <ChevronDown className="h-3 w-3" />
                              ) : (
                                <ChevronRight className="h-3 w-3" />
                              )}
                              Technical Details
                            </button>
                          </div>
                        </div>

                        {/* Source Discovery Results */}
                        {img.primary_matches.length > 0 ? (
                          <div className="space-y-2 pt-1">
                            {img.primary_matches.slice(0, 2).map((match) => {
                              const matchDisplay = formatPrimaryMatchDisplay(
                                match,
                                jobProvider,
                                job,
                              );
                              return (
                                <div
                                  key={match.id}
                                  className="flex items-start justify-between gap-3 rounded border border-emerald-500/25 bg-emerald-500/5 px-3 py-2 text-xs"
                                >
                                  <div className="min-w-0 flex-1">
                                    <a
                                      href={match.source_page_url}
                                      target="_blank"
                                      rel="noopener noreferrer"
                                      className="inline-flex max-w-full items-center gap-1.5 font-medium text-sky-300 hover:text-sky-200 hover:underline"
                                    >
                                      <span className="truncate">
                                        #{match.rank} · {match.page_title || match.domain || match.source_page_url}
                                      </span>
                                      <ExternalLink className="h-3 w-3 shrink-0" aria-hidden="true" />
                                    </a>
                                    <p className="mt-0.5 truncate font-mono text-[11px] text-slate-400">
                                      {match.source_page_url}
                                    </p>
                                    {matchDisplay.showScore && matchDisplay.scoreLabel ? (
                                      <p className="mt-1 text-[11px] text-slate-400">
                                        Reliability/Similarity Score:{' '}
                                        <strong className="font-mono text-emerald-300">
                                          {matchDisplay.scoreLabel}
                                        </strong>{' '}
                                        ({matchDisplay.matchTypeLabel})
                                      </p>
                                    ) : (
                                      <p className="mt-1 text-[11px] text-slate-400">
                                        <span className="font-mono text-slate-200">
                                          {matchDisplay.providerOrderLabel}
                                        </span>
                                        {matchDisplay.siteRankLabel && (
                                          <> · {matchDisplay.siteRankLabel}</>
                                        )}{' '}
                                        ({matchDisplay.matchTypeLabel})
                                      </p>
                                    )}
                                  </div>
                                  {match.matched_image_url && (
                                    <a
                                      href={match.matched_image_url}
                                      target="_blank"
                                      rel="noopener noreferrer"
                                      title="Open provider-supplied matched image preview"
                                      className="shrink-0 overflow-hidden rounded border border-slate-700 bg-elevated"
                                    >
                                      <img
                                        src={match.matched_image_url}
                                        alt="Matched source preview"
                                        className="h-12 w-12 object-cover"
                                        loading="lazy"
                                        onError={(e) => {
                                          (e.currentTarget as HTMLImageElement).style.display = 'none';
                                        }}
                                      />
                                    </a>
                                  )}
                                </div>
                              );
                            })}
                          </div>
                        ) : (
                          <div className="rounded border border-slate-800 bg-elevated/40 px-3 py-2 text-xs text-slate-300">
                            {searchStatus === 'no_reliable_match' ? (
                              jobIsUnscored ? (
                                <span>
                                  <strong>No matches found.</strong>{' '}
                                  <span className="text-slate-400">
                                    (No valid source matches returned; this does not imply AI generation.)
                                  </span>
                                </span>
                              ) : (
                                <span>
                                  <strong>No reliable online match found.</strong>{' '}
                                  <span className="text-slate-400">
                                    (No candidate met the high-confidence threshold; this does not imply AI generation.)
                                  </span>
                                </span>
                              )
                            ) : (
                              <span>
                                {job?.summary_message ||
                                  img.not_assessable_reason ||
                                  img.filter_reason ||
                                  'Source discovery pending.'}
                              </span>
                            )}
                          </div>
                        )}

                        {/* Expandable Technical Metadata */}
                        {isExpanded && (
                          <div className="mt-2 rounded border border-slate-800 bg-elevated/40 p-3 text-[11px] text-slate-300">
                            <div className="grid grid-cols-1 gap-1.5 font-mono md:grid-cols-2">
                              <div>
                                <span className="text-slate-500">Image ID:</span> {img.id}
                              </div>
                              <div>
                                <span className="text-slate-500">Extraction Method:</span>{' '}
                                {img.extraction_method} ({img.is_standalone ? 'standalone' : 'embedded'})
                              </div>
                              <div>
                                <span className="text-slate-500">Parent Original:</span>{' '}
                                {img.parent_original_path}
                              </div>
                              <div>
                                <span className="text-slate-500">Size / Format:</span>{' '}
                                {img.size_bytes != null ? formatBytes(img.size_bytes) : 'N/A'} ·{' '}
                                {img.mime_type || img.image_format || 'unknown'}
                              </div>
                              <div className="truncate">
                                <span className="text-slate-500">SHA-256:</span>{' '}
                                {img.sha256 || 'N/A'}
                              </div>
                              <div>
                                <span className="text-slate-500">Perceptual Hash (dHash):</span>{' '}
                                {img.perceptual_hash || 'N/A'}
                              </div>
                              {job && (
                                <>
                                  <div>
                                    <span className="text-slate-500">Classification:</span>{' '}
                                    {jobIsUnscored
                                      ? `${job.top_match_classification} (no confidence threshold applied)`
                                      : `${job.top_match_classification} (threshold ≥ ${job.confidence_threshold})`}
                                  </div>
                                  <div>
                                    <span className="text-slate-500">Candidates Audited:</span>{' '}
                                    {detail?.all_candidates_count ?? job.total_candidates_returned}
                                  </div>
                                </>
                              )}
                            </div>

                            {job?.error_details && (
                              <p className="mt-2 text-rose-300">
                                Provider Error Details: {job.error_details}
                              </p>
                            )}

                            {loadingImageDetail === img.id && (
                              <p className="mt-2 text-slate-500">
                                Loading full candidate audit metadata...
                              </p>
                            )}

                            {detail && detail.internal_audit_candidates.length > 0 && (
                              <div className="mt-2 border-t border-slate-800 pt-2">
                                <p className="mb-1 font-semibold uppercase tracking-wider text-slate-400">
                                  {jobIsUnscored
                                    ? 'Provider Match Evidence (Original Provider Order — No Confidence Score)'
                                    : 'Scoring Evidence (Similarity/Reliability Scores — Not Probabilities)'}
                                </p>
                                <ul className="space-y-1">
                                  {detail.internal_audit_candidates.slice(0, 5).map((c) => (
                                    <li key={c.id} className="text-slate-400">
                                      <span className="font-mono text-slate-200">
                                        {formatAuditCandidateHeader(c, jobProvider, job)}
                                      </span>{' '}
                                      — {c.score_explanation}
                                    </li>
                                  ))}
                                </ul>
                              </div>
                            )}
                          </div>
                        )}
                      </div>
                    </div>
                  </div>
                );
              })}

              {imagesPage && imagesPage.total > imagesPage.page_size && (
                <div className="mt-3 flex items-center justify-between text-xs text-slate-400">
                  <span>
                    Showing page {imagesPage.page} of{' '}
                    {Math.ceil(imagesPage.total / imagesPage.page_size)} ({imagesPage.total}{' '}
                    images)
                  </span>
                  <div className="flex gap-2">
                    <button
                      type="button"
                      disabled={imagesPageNum <= 1}
                      onClick={() => setImagesPageNum((p) => Math.max(1, p - 1))}
                      className="rounded border border-slate-700 bg-elevated px-2.5 py-1 text-slate-300 disabled:opacity-40"
                    >
                      Previous
                    </button>
                    <button
                      type="button"
                      disabled={imagesPageNum * imagesPage.page_size >= imagesPage.total}
                      onClick={() => setImagesPageNum((p) => p + 1)}
                      className="rounded border border-slate-700 bg-elevated px-2.5 py-1 text-slate-300 disabled:opacity-40"
                    >
                      Next
                    </button>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {/* Stage 2 Storage & Manifest Guarantee */}
      <div className="mt-4 flex items-center gap-2 text-[11px] text-slate-500">
        <Info className="h-3.5 w-3.5 shrink-0 text-sky-400" aria-hidden="true" />
        <span>
          Stage 2 writes renamed files into{' '}
          <code className="text-slate-300">
            {run?.stage2_storage_path || `processed/${submissionId}/stage2`}
          </code>{' '}
          without modifying originals or Stage 1 outputs. Final ZIP includes{' '}
          <code className="text-slate-300">stage2_processing_manifest.json</code>.
        </span>
      </div>
    </section>

    {/* Stage 5 Multimodal AI-Generation Assessment Panel (starts after Stage 2 completes) */}
    {(currentStatus === 'completed' || currentStatus === 'completed_with_warnings') && (
      <div className="mt-6">
        <Stage5AssessmentPanel submissionId={submissionId} />
      </div>
    )}
    </>
  );
}
