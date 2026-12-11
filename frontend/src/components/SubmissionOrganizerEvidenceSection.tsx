import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  Download,
  ExternalLink,
  FileArchive,
  Film,
  Hash,
  Layers,
  Loader2,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  XCircle,
} from 'lucide-react';
import { useCallback, useEffect, useState } from 'react';

import { rerunComplianceWithEvidence } from '../services/complianceService';
import {
  fetchSubmissionEvidenceOverview,
  resolveBackendAssetUrl,
  verifyEvidence,
} from '../services/evidenceService';
import type {
  EvidenceVerificationStatus,
  SubmissionEvidenceOverviewResponse,
} from '../types/evidence';
import { formatDateTime } from '../utils/format';

interface SubmissionOrganizerEvidenceSectionProps {
  submissionId: string;
  onComplianceRerunStarted?: () => void;
}

const CATEGORY_LABELS: Record<string, string> = {
  screenshot_timestamps: 'Screenshot Timestamps',
  portal_submission_timestamps: 'Portal Timestamps',
  alpha_map_proof: 'Alpha-Map Proof',
  official_stock_pack: 'Official Stock Pack',
  official_base_animation: 'Official Base Animation',
  manual_evaluator_evidence: 'Manual Evaluator Evidence',
};

function getVerificationBadge(status: string): { label: string; className: string } {
  switch (status) {
    case 'verified':
      return {
        label: 'Verified',
        className: 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300',
      };
    case 'matched':
      return {
        label: 'Matched (Unverified)',
        className: 'border-sky-500/40 bg-sky-500/15 text-sky-300',
      };
    case 'unmatched':
      return {
        label: 'Unmatched',
        className: 'border-amber-500/45 bg-amber-500/15 text-amber-300',
      };
    case 'requires_review':
      return {
        label: 'Requires Review',
        className: 'border-amber-500/50 bg-amber-500/20 text-amber-200',
      };
    case 'rejected':
      return {
        label: 'Rejected',
        className: 'border-rose-500/45 bg-rose-500/15 text-rose-300',
      };
    default:
      return {
        label: 'Pending Verification',
        className: 'border-slate-600 bg-slate-800 text-slate-300',
      };
  }
}

export function SubmissionOrganizerEvidenceSection({
  submissionId,
  onComplianceRerunStarted,
}: SubmissionOrganizerEvidenceSectionProps) {
  const [overview, setOverview] = useState<SubmissionEvidenceOverviewResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [rerunning, setRerunning] = useState(false);
  const [actionMessage, setActionMessage] = useState<string | null>(null);

  const loadOverview = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await fetchSubmissionEvidenceOverview(submissionId);
      setOverview(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load organizer evidence overview');
    } finally {
      setLoading(false);
    }
  }, [submissionId]);

  useEffect(() => {
    void loadOverview();
  }, [loadOverview]);

  const handleQuickVerify = async (
    evidenceId: string,
    status: EvidenceVerificationStatus,
  ) => {
    setBusyId(evidenceId);
    setActionMessage(null);
    try {
      await verifyEvidence(evidenceId, {
        verification_status: status,
        evaluator_notes: `Marked ${status} from submission compliance workspace.`,
      });
      setActionMessage(
        `Evidence ${evidenceId} marked '${status}'. Rerun compliance evaluation to reflect updated evidence.`,
      );
      await loadOverview();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to update evidence status');
    } finally {
      setBusyId(null);
    }
  };

  const handleRerunCompliance = async () => {
    setRerunning(true);
    setActionMessage(null);
    setError(null);
    try {
      const res = await rerunComplianceWithEvidence(submissionId, false);
      setActionMessage(res.message);
      onComplianceRerunStarted?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to trigger compliance rerun');
    } finally {
      setRerunning(false);
    }
  };

  if (loading && !overview) {
    return (
      <div className="rounded-lg border border-slate-800 bg-canvas/70 p-4 text-xs text-slate-400">
        <Loader2 className="mr-2 inline h-3.5 w-3.5 animate-spin text-sky-400" />
        Loading organizer evidence context for submission...
      </div>
    );
  }

  if (!overview) {
    return error ? (
      <div className="rounded-lg border border-rose-500/35 bg-rose-500/10 p-3 text-xs text-rose-200">
        {error}
      </div>
    ) : null;
  }

  const verifiedCount = overview.evidence_items.filter(
    (e) => e.verification_status === 'verified',
  ).length;
  const unverifiedCount = overview.evidence_items.filter(
    (e) => e.verification_status !== 'verified' && e.verification_status !== 'rejected',
  ).length;

  return (
    <div className="space-y-4 rounded-lg border border-slate-800/90 bg-canvas/70 p-4">
      {/* Header */}
      <div className="flex flex-col gap-3 border-b border-slate-800 pb-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <div className="flex items-center gap-2">
            <ShieldCheck className="h-4 w-4 text-sky-400" aria-hidden="true" />
            <h4 className="text-sm font-semibold text-slate-100">
              Organizer Evidence &amp; External Provenance (Itch 7)
            </h4>
          </div>
          <p className="mt-0.5 text-xs text-slate-400">
            External organizer timestamps, alpha-map proofs, official stock packs, and base animations
            linked to <span className="font-mono text-slate-300">{overview.competition_name}</span>.
            Unverified evidence is never presented as confirmed fact.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => void loadOverview()}
            className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-elevated px-2.5 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800"
          >
            <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
            Refresh
          </button>
          <button
            type="button"
            disabled={rerunning}
            onClick={() => void handleRerunCompliance()}
            className="inline-flex items-center gap-1.5 rounded-md border border-sky-500/50 bg-sky-500/20 px-3 py-1.5 text-xs font-medium text-sky-200 hover:bg-sky-500/30 disabled:opacity-50"
          >
            {rerunning ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            ) : (
              <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            Rerun Compliance with Updated Evidence
          </button>
        </div>
      </div>

      {actionMessage && (
        <div className="rounded-md border border-emerald-500/35 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-200">
          {actionMessage}
        </div>
      )}
      {error && (
        <div className="rounded-md border border-rose-500/35 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
          {error}
        </div>
      )}

      {/* Summary KPI Row */}
      <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
        <div className="rounded-md border border-slate-800 bg-surface p-2.5">
          <p className="text-[11px] text-slate-400">Verified Evidence</p>
          <p className="mt-1 font-mono text-lg font-semibold text-emerald-300">{verifiedCount}</p>
        </div>
        <div className="rounded-md border border-slate-800 bg-surface p-2.5">
          <p className="text-[11px] text-slate-400">Unverified Linked</p>
          <p className="mt-1 font-mono text-lg font-semibold text-amber-300">{unverifiedCount}</p>
        </div>
        <div className="rounded-md border border-slate-800 bg-surface p-2.5">
          <p className="text-[11px] text-slate-400">Missing Categories</p>
          <p className="mt-1 font-mono text-lg font-semibold text-slate-200">
            {overview.missing_categories.length}
          </p>
        </div>
        <div className="rounded-md border border-slate-800 bg-surface p-2.5">
          <p className="text-[11px] text-slate-400">Unmatched Competition Queue</p>
          <p className="mt-1 font-mono text-lg font-semibold text-sky-300">
            {overview.unmatched_competition_evidence_count +
              overview.unmatched_competition_timestamp_records_count}
          </p>
        </div>
      </div>

      {/* Expected Evidence Checklist & Dependent Rules */}
      <div className="space-y-2">
        <p className="text-xs font-semibold uppercase tracking-wider text-slate-400">
          Competition Evidence Coverage &amp; Rule Dependencies
        </p>
        <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
          {overview.requirements.map((req) => (
            <div
              key={req.category}
              className="rounded-md border border-slate-800 bg-surface/90 p-3 text-xs"
            >
              <div className="flex items-start justify-between gap-2">
                <span className="font-medium text-slate-100">{req.label}</span>
                <span
                  className={`shrink-0 rounded border px-1.5 py-0.5 font-mono text-[10px] ${
                    req.status === 'verified'
                      ? 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300'
                      : req.status === 'present_unverified'
                        ? 'border-amber-500/45 bg-amber-500/15 text-amber-200'
                        : 'border-slate-700 bg-slate-900 text-slate-400'
                  }`}
                >
                  {req.status === 'verified'
                    ? 'VERIFIED'
                    : req.status === 'present_unverified'
                      ? 'PRESENT (UNVERIFIED)'
                      : 'MISSING'}
                </span>
              </div>
              <p className="mt-1 text-[11px] text-slate-400">{req.description}</p>
              <div className="mt-2 flex flex-wrap gap-1">
                {req.dependent_rule_ids.map((rid) => (
                  <span
                    key={rid}
                    className="rounded bg-elevated px-1.5 py-0.5 font-mono text-[10px] text-slate-300"
                  >
                    {rid}
                  </span>
                ))}
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* Strict Timestamp Separation Box */}
      {overview.timestamp_records.length > 0 && (
        <div className="space-y-2 rounded-md border border-slate-800 bg-surface/80 p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="flex items-center gap-1.5 text-xs font-semibold text-slate-200">
              <Clock className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" />
              Official Organizer Timestamp Records ({overview.timestamp_records.length})
            </p>
            <span className="font-mono text-[11px] text-slate-400">
              Validator Upload Time (distinct): {formatDateTime(overview.validator_uploaded_at)}
            </span>
          </div>
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-800 text-left text-xs">
              <thead className="text-[11px] uppercase text-slate-500">
                <tr>
                  <th className="py-1.5 pr-3">Type / File</th>
                  <th className="py-1.5 pr-3">Official Timestamp (Original)</th>
                  <th className="py-1.5 pr-3">Timezone</th>
                  <th className="py-1.5 pr-3">Imported At</th>
                  <th className="py-1.5 pr-3">Platform</th>
                  <th className="py-1.5">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70 text-slate-300">
                {overview.timestamp_records.map((ts) => {
                  const badge = getVerificationBadge(ts.verification_status);
                  return (
                    <tr key={ts.id}>
                      <td className="py-1.5 pr-3 font-mono text-[11px]">
                        <div>{ts.record_type === 'portal_submission_timestamp' ? 'Portal' : 'Screenshot'}</div>
                        {ts.screenshot_identifier && (
                          <div className="text-slate-400">{ts.screenshot_identifier}</div>
                        )}
                      </td>
                      <td className="py-1.5 pr-3 font-mono text-[11px] text-slate-100">
                        {ts.official_timestamp_raw}
                      </td>
                      <td className="py-1.5 pr-3 font-mono text-[11px] text-sky-300">
                        {ts.original_timezone || 'unspecified'}
                      </td>
                      <td className="py-1.5 pr-3 text-[11px] text-slate-400">
                        {formatDateTime(ts.imported_at)}
                      </td>
                      <td className="py-1.5 pr-3 text-[11px]">{ts.source_platform || '—'}</td>
                      <td className="py-1.5">
                        <span
                          className={`inline-flex rounded border px-1.5 py-0.5 font-mono text-[10px] ${badge.className}`}
                        >
                          {badge.label}
                        </span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Official Stock Pack Matches (Exact SHA-256 strictly separate from Visual Similarity!) */}
      {overview.stock_pack_matches.packs_available > 0 && (
        <div className="space-y-2 rounded-md border border-slate-800 bg-surface/80 p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="flex items-center gap-1.5 text-xs font-semibold text-slate-200">
              <FileArchive className="h-3.5 w-3.5 text-emerald-400" aria-hidden="true" />
              Official Stock Pack Matching ({overview.stock_pack_matches.total_catalogued_assets}{' '}
              reference assets)
            </p>
            <div className="flex items-center gap-2 font-mono text-[11px]">
              <span className="rounded border border-emerald-500/40 bg-emerald-500/15 px-2 py-0.5 text-emerald-300">
                Exact SHA-256: {overview.stock_pack_matches.distinct_exact_sha256_count}
              </span>
              <span className="rounded border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 text-amber-200">
                Visual Similarity (Unconfirmed):{' '}
                {overview.stock_pack_matches.distinct_visual_similarity_count}
              </span>
            </div>
          </div>

          <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
            <div className="rounded border border-emerald-500/25 bg-canvas/80 p-2.5">
              <p className="flex items-center gap-1.5 text-[11px] font-semibold text-emerald-300">
                <Hash className="h-3.5 w-3.5" aria-hidden="true" />
                Exact Cryptographic SHA-256 Matches (
                {overview.stock_pack_matches.exact_sha256_matches.length})
              </p>
              {overview.stock_pack_matches.exact_sha256_matches.length === 0 ? (
                <p className="mt-1.5 text-[11px] text-slate-400">
                  No byte-identical SHA-256 matches found (compositing/editing alters image hashes).
                </p>
              ) : (
                <ul className="mt-1.5 space-y-1.5 text-[11px]">
                  {overview.stock_pack_matches.exact_sha256_matches.map((m, i) => (
                    <li
                      key={`${m.asset_file_id}-${i}`}
                      className="rounded border border-slate-800 bg-surface px-2 py-1.5 text-slate-300"
                    >
                      <div className="font-mono text-emerald-300">{m.asset_filename}</div>
                      <div className="text-slate-400">
                        Matched: {m.submission_filename || m.extracted_image_id} · SHA-256:{' '}
                        <span className="font-mono">{m.asset_sha256.slice(0, 14)}…</span>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <div className="rounded border border-amber-500/25 bg-canvas/80 p-2.5">
              <p className="flex items-center gap-1.5 text-[11px] font-semibold text-amber-300">
                <Layers className="h-3.5 w-3.5" aria-hidden="true" />
                Visual Similarity Candidates — dHash Only (
                {overview.stock_pack_matches.visual_similarity_matches.length})
              </p>
              <p className="mt-0.5 text-[10px] text-amber-200/80">
                Visual similarity NEVER proves stock asset usage automatically; inspect manually.
              </p>
              {overview.stock_pack_matches.visual_similarity_matches.length === 0 ? (
                <p className="mt-1.5 text-[11px] text-slate-400">
                  No perceptual dHash similarity candidates within threshold.
                </p>
              ) : (
                <ul className="mt-1.5 space-y-1.5 text-[11px]">
                  {overview.stock_pack_matches.visual_similarity_matches.map((m, i) => (
                    <li
                      key={`${m.asset_file_id}-vis-${i}`}
                      className="rounded border border-slate-800 bg-surface px-2 py-1.5 text-slate-300"
                    >
                      <div className="font-mono text-amber-200">
                        {m.asset_filename} (Hamming: {m.hamming_distance}/64)
                      </div>
                      <div className="text-slate-400">
                        Candidate source: {m.submission_filename || m.extracted_image_id}
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Base Animation Side-by-Side Comparison Workspace */}
      {overview.base_animation_comparisons.length > 0 && (
        <div className="space-y-3 rounded-md border border-slate-800 bg-surface/80 p-3">
          <div className="flex items-center gap-2">
            <Film className="h-4 w-4 text-sky-400" aria-hidden="true" />
            <h5 className="text-xs font-semibold text-slate-100">
              Official Base Animation Side-by-Side Comparison Workspace
            </h5>
          </div>
          {overview.base_animation_comparisons.map((comp) => (
            <div key={comp.evidence_id} className="space-y-2.5">
              <div className="flex items-start gap-2 rounded border border-amber-500/30 bg-amber-500/10 p-2 text-[11px] text-amber-200">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>{comp.limitations_notice}</span>
              </div>
              <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
                <div className="rounded border border-slate-800 bg-canvas p-2.5">
                  <div className="mb-1.5 flex items-center justify-between text-xs">
                    <span className="font-medium text-sky-300">
                      Official Base: {comp.filename}
                    </span>
                    <a
                      href={resolveBackendAssetUrl(comp.base_download_url)}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1 text-[11px] text-slate-400 hover:text-sky-300"
                    >
                      <Download className="h-3 w-3" /> Original
                    </a>
                  </div>
                  <video
                    controls
                    preload="metadata"
                    className="max-h-56 w-full rounded bg-black"
                    src={resolveBackendAssetUrl(comp.base_download_url)}
                  />
                  <p className="mt-1.5 font-mono text-[10px] text-slate-400">
                    Duration: {String(comp.base_video_metadata.duration_seconds ?? '—')}s ·
                    Resolution: {String(comp.base_video_metadata.width ?? '—')}x
                    {String(comp.base_video_metadata.height ?? '—')} · FPS:{' '}
                    {String(comp.base_video_metadata.fps ?? '—')}
                  </p>
                </div>

                <div className="rounded border border-slate-800 bg-canvas p-2.5">
                  <div className="mb-1.5 flex items-center justify-between text-xs">
                    <span className="font-medium text-emerald-300">
                      Submitted: {comp.submitted_video_filename || 'No MP4 found'}
                    </span>
                    {comp.submitted_video_download_url && (
                      <a
                        href={resolveBackendAssetUrl(comp.submitted_video_download_url)}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 text-[11px] text-slate-400 hover:text-emerald-300"
                      >
                        <ExternalLink className="h-3 w-3" /> Open
                      </a>
                    )}
                  </div>
                  {comp.submitted_video_download_url ? (
                    <video
                      controls
                      preload="metadata"
                      className="max-h-56 w-full rounded bg-black"
                      src={resolveBackendAssetUrl(comp.submitted_video_download_url)}
                    />
                  ) : (
                    <div className="flex h-40 items-center justify-center rounded border border-dashed border-slate-800 text-xs text-slate-500">
                      No playable submitted animation file detected.
                    </div>
                  )}
                  <p className="mt-1.5 font-mono text-[10px] text-slate-400">
                    Duration: {String(comp.submitted_video_metadata.duration_seconds ?? '—')}s ·
                    Delta: {String(comp.factual_comparison.duration_delta_seconds ?? '—')}s ·
                    Resolution Match: {String(comp.factual_comparison.resolution_matches ?? '—')}
                  </p>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Linked Evidence Files List with Quick Verify / Reject / Original Download */}
      <div className="space-y-2">
        <p className="text-xs font-semibold uppercase tracking-wider text-slate-400">
          Linked Organizer Evidence Records ({overview.evidence_items.length})
        </p>
        {overview.evidence_items.length === 0 ? (
          <div className="rounded-md border border-dashed border-slate-800 p-3 text-xs text-slate-400">
            No organizer evidence is linked to this submission yet. Use the{' '}
            <strong className="text-slate-200">Organizer Evidence</strong> workspace in the sidebar
            to upload official timestamps, stock packs, alpha-map proofs, or base animations.
          </div>
        ) : (
          <div className="space-y-2">
            {overview.evidence_items.map((ev) => {
              const badge = getVerificationBadge(ev.verification_status);
              return (
                <div
                  key={ev.id}
                  className="flex flex-col gap-2 rounded-md border border-slate-800 bg-surface p-3 sm:flex-row sm:items-center sm:justify-between"
                >
                  <div className="min-w-0 space-y-0.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="truncate text-xs font-semibold text-slate-100">
                        {ev.original_filename}
                      </span>
                      <span className="rounded border border-slate-700 bg-elevated px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                        {CATEGORY_LABELS[ev.evidence_category] || ev.evidence_category}
                      </span>
                      <span
                        className={`rounded border px-1.5 py-0.5 font-mono text-[10px] ${badge.className}`}
                      >
                        {badge.label}
                      </span>
                    </div>
                    <p className="font-mono text-[11px] text-slate-400">
                      ID: {ev.id} · SHA-256: {ev.sha256.slice(0, 16)}… · Imported:{' '}
                      {formatDateTime(ev.imported_at)}
                      {ev.source_platform ? ` · Source: ${ev.source_platform}` : ''}
                    </p>
                    {ev.evaluator_notes && (
                      <p className="text-[11px] text-slate-300">Notes: {ev.evaluator_notes}</p>
                    )}
                  </div>

                  <div className="flex shrink-0 flex-wrap items-center gap-1.5">
                    <a
                      href={resolveBackendAssetUrl(ev.download_url)}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1 rounded border border-slate-700 bg-elevated px-2 py-1 text-[11px] text-slate-200 hover:bg-slate-800"
                    >
                      <Download className="h-3 w-3" /> Original
                    </a>
                    {ev.verification_status !== 'verified' && (
                      <button
                        type="button"
                        disabled={busyId === ev.id}
                        onClick={() => void handleQuickVerify(ev.id, 'verified')}
                        className="inline-flex items-center gap-1 rounded border border-emerald-500/45 bg-emerald-500/15 px-2 py-1 text-[11px] font-medium text-emerald-300 hover:bg-emerald-500/25 disabled:opacity-50"
                      >
                        <CheckCircle2 className="h-3 w-3" /> Verify
                      </button>
                    )}
                    {ev.verification_status !== 'rejected' && (
                      <button
                        type="button"
                        disabled={busyId === ev.id}
                        onClick={() => void handleQuickVerify(ev.id, 'rejected')}
                        className="inline-flex items-center gap-1 rounded border border-rose-500/45 bg-rose-500/15 px-2 py-1 text-[11px] font-medium text-rose-300 hover:bg-rose-500/25 disabled:opacity-50"
                      >
                        <XCircle className="h-3 w-3" /> Reject
                      </button>
                    )}
                    {ev.verification_status === 'verified' && (
                      <button
                        type="button"
                        disabled={busyId === ev.id}
                        onClick={() => void handleQuickVerify(ev.id, 'requires_review')}
                        className="inline-flex items-center gap-1 rounded border border-amber-500/40 bg-amber-500/10 px-2 py-1 text-[11px] text-amber-200 hover:bg-amber-500/20 disabled:opacity-50"
                      >
                        <ShieldAlert className="h-3 w-3" /> Flag Review
                      </button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
