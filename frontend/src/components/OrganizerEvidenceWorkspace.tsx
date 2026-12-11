import {
  AlertTriangle,
  CheckCircle2,
  ClipboardList,
  Clock,
  Download,
  Eye,
  FileArchive,
  FileSpreadsheet,
  Film,
  Filter,
  FolderPlus,
  Hash,
  History,
  Link2,
  Loader2,
  MessageSquarePlus,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  UploadCloud,
  X,
  XCircle,
} from 'lucide-react';
import type { FormEvent } from 'react';
import { useCallback, useEffect, useState } from 'react';

import type { CompetitionsHookResult } from '../hooks/useCompetitions';
import { rerunComplianceWithEvidence } from '../services/complianceService';
import {
  addEvidenceNote,
  associateEvidence,
  fetchBaseAnimations,
  fetchEvidenceDetail,
  fetchEvidenceList,
  fetchOrganizerAssets,
  fetchRecentSubmissionsForSelect,
  fetchUnmatchedEvidenceQueue,
  importTimestampsFile,
  resolveBackendAssetUrl,
  uploadEvidenceFile,
  verifyEvidence,
} from '../services/evidenceService';
import type {
  BaseAnimationComparison,
  EvidenceCategory,
  EvidenceVerificationStatus,
  OrganizerAssetInventoryResponse,
  OrganizerEvidenceDetailResponse,
  OrganizerEvidenceListResponse,
  UnmatchedEvidenceQueueResponse,
} from '../types/evidence';
import type { SubmissionRecord } from '../types/submission';
import { formatBytes, formatDateTime } from '../utils/format';

interface OrganizerEvidenceWorkspaceProps {
  competitions: CompetitionsHookResult;
}

type WorkspaceTab = 'inventory' | 'unmatched' | 'upload' | 'assets' | 'base-animations';

const EVIDENCE_CATEGORIES: Array<{ value: EvidenceCategory; label: string }> = [
  { value: 'screenshot_timestamps', label: 'Screenshot Timestamps (CSV/XLSX)' },
  { value: 'portal_submission_timestamps', label: 'Portal Submission Timestamps (CSV/XLSX)' },
  { value: 'alpha_map_proof', label: 'Alpha-Map Proof (3D Sculpting)' },
  { value: 'official_stock_pack', label: 'Official Stock Pack / Reference Assets' },
  { value: 'official_base_animation', label: 'Official Base Animation (3D Animation)' },
  { value: 'manual_evaluator_evidence', label: 'Manual Evaluator Evidence' },
];

const VERIFICATION_STATUSES: Array<{ value: EvidenceVerificationStatus; label: string }> = [
  { value: 'pending', label: 'Pending' },
  { value: 'matched', label: 'Matched (Unverified)' },
  { value: 'unmatched', label: 'Unmatched' },
  { value: 'requires_review', label: 'Requires Review' },
  { value: 'verified', label: 'Verified' },
  { value: 'rejected', label: 'Rejected' },
];

function statusPillClasses(status: string): string {
  switch (status) {
    case 'verified':
      return 'border-emerald-500/45 bg-emerald-500/15 text-emerald-300';
    case 'matched':
      return 'border-sky-500/45 bg-sky-500/15 text-sky-300';
    case 'unmatched':
      return 'border-amber-500/50 bg-amber-500/15 text-amber-200';
    case 'requires_review':
      return 'border-amber-500/60 bg-amber-500/20 text-amber-200';
    case 'rejected':
      return 'border-rose-500/50 bg-rose-500/15 text-rose-300';
    default:
      return 'border-slate-600 bg-slate-800 text-slate-300';
  }
}

export function OrganizerEvidenceWorkspace({ competitions }: OrganizerEvidenceWorkspaceProps) {
  const [activeTab, setActiveTab] = useState<WorkspaceTab>('inventory');

  // Shared filters
  const [filterCompetition, setFilterCompetition] = useState<string>('');
  const [filterCategory, setFilterCategory] = useState<string>('');
  const [filterStatus, setFilterStatus] = useState<string>('');
  const [searchQuery, setSearchQuery] = useState<string>('');

  // Data state
  const [listData, setListData] = useState<OrganizerEvidenceListResponse | null>(null);
  const [unmatchedData, setUnmatchedData] = useState<UnmatchedEvidenceQueueResponse | null>(null);
  const [assetsData, setAssetsData] = useState<OrganizerAssetInventoryResponse | null>(null);
  const [baseAnimations, setBaseAnimations] = useState<BaseAnimationComparison[]>([]);
  const [submissions, setSubmissions] = useState<SubmissionRecord[]>([]);
  const [comparisonSubmissionId, setComparisonSubmissionId] = useState<string>('');
  const [loading, setLoading] = useState(false);
  const [bannerError, setBannerError] = useState<string | null>(null);
  const [bannerSuccess, setBannerSuccess] = useState<string | null>(null);

  // Detail inspector drawer
  const [selectedDetail, setSelectedDetail] = useState<OrganizerEvidenceDetailResponse | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [assocSubmissionId, setAssocSubmissionId] = useState('');
  const [assocParticipantId, setAssocParticipantId] = useState('');
  const [assocTsRecordId, setAssocTsRecordId] = useState('');
  const [verifyNote, setVerifyNote] = useState('');
  const [extraNote, setExtraNote] = useState('');
  const [detailBusy, setDetailBusy] = useState(false);

  // Upload / import form state
  const [uploadCategory, setUploadCategory] = useState<EvidenceCategory>('portal_submission_timestamps');
  const [uploadCompetition, setUploadCompetition] = useState<string>('photoshop_battle');
  const [uploadSubmissionId, setUploadSubmissionId] = useState<string>('');
  const [uploadParticipantId, setUploadParticipantId] = useState<string>('');
  const [uploadPlatform, setUploadPlatform] = useState<string>('');
  const [uploadTimestamp, setUploadTimestamp] = useState<string>('');
  const [uploadTimezone, setUploadTimezone] = useState<string>('IST');
  const [uploadNotes, setUploadNotes] = useState<string>('');
  const [uploadTargetRules, setUploadTargetRules] = useState<string>('');
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);

  // Quick reconcile map for Unmatched Queue
  const [reconcileTargetSub, setReconcileTargetSub] = useState<Record<string, string>>({});

  useEffect(() => {
    if (competitions.competitions.length > 0 && !uploadCompetition) {
      setUploadCompetition(competitions.competitions[0].competition_id);
    }
  }, [competitions.competitions, uploadCompetition]);

  const loadSubmissions = useCallback(async () => {
    try {
      const list = await fetchRecentSubmissionsForSelect();
      setSubmissions(list);
    } catch {
      // ignore if empty
    }
  }, []);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setBannerError(null);
    try {
      const [inv, unm] = await Promise.all([
        fetchEvidenceList({
          competition_id: filterCompetition || undefined,
          category: filterCategory || undefined,
          verification_status: filterStatus || undefined,
          search: searchQuery.trim() || undefined,
          page_size: 100,
        }),
        fetchUnmatchedEvidenceQueue({
          competition_id: filterCompetition || undefined,
          category: filterCategory || undefined,
        }),
      ]);
      setListData(inv);
      setUnmatchedData(unm);
    } catch (err) {
      setBannerError(err instanceof Error ? err.message : 'Failed to load organizer evidence');
    } finally {
      setLoading(false);
    }
  }, [filterCategory, filterCompetition, filterStatus, searchQuery]);

  const loadAssetsAndAnimations = useCallback(async () => {
    try {
      const [assetsRes, animRes] = await Promise.all([
        fetchOrganizerAssets({
          competition_id: filterCompetition || undefined,
          submission_id: comparisonSubmissionId || undefined,
        }),
        fetchBaseAnimations({
          competition_id: filterCompetition || '3d_animation_competition',
          submission_id: comparisonSubmissionId || undefined,
        }),
      ]);
      setAssetsData(assetsRes);
      setBaseAnimations(animRes.items);
    } catch (err) {
      setBannerError(err instanceof Error ? err.message : 'Failed to load reference assets');
    }
  }, [comparisonSubmissionId, filterCompetition]);

  useEffect(() => {
    void loadSubmissions();
  }, [loadSubmissions]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  useEffect(() => {
    if (activeTab === 'assets' || activeTab === 'base-animations') {
      void loadAssetsAndAnimations();
    }
  }, [activeTab, loadAssetsAndAnimations]);

  const openDetail = async (evidenceId: string) => {
    setLoadingDetail(true);
    setBannerError(null);
    try {
      const detail = await fetchEvidenceDetail(evidenceId);
      setSelectedDetail(detail);
      setAssocSubmissionId(detail.evidence.submission_id || '');
      setAssocParticipantId(detail.evidence.participant_id || '');
      setAssocTsRecordId('');
      setVerifyNote('');
      setExtraNote('');
    } catch (err) {
      setBannerError(err instanceof Error ? err.message : 'Unable to load evidence details');
    } finally {
      setLoadingDetail(false);
    }
  };

  const handleUploadSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!uploadFile) {
      setBannerError('Please select a file to upload.');
      return;
    }
    setUploading(true);
    setBannerError(null);
    setBannerSuccess(null);
    try {
      const isTimestampImport =
        (uploadCategory === 'screenshot_timestamps' ||
          uploadCategory === 'portal_submission_timestamps') &&
        (uploadFile.name.toLowerCase().endsWith('.csv') ||
          uploadFile.name.toLowerCase().endsWith('.xlsx'));

      if (isTimestampImport) {
        const res = await importTimestampsFile({
          file: uploadFile,
          evidence_category: uploadCategory,
          competition_id: uploadCompetition,
          submission_id: uploadSubmissionId || undefined,
          source_platform: uploadPlatform || undefined,
          evaluator_notes: uploadNotes || undefined,
        });
        setBannerSuccess(res.message);
        await openDetail(res.evidence.id);
      } else {
        const res = await uploadEvidenceFile({
          file: uploadFile,
          evidence_category: uploadCategory,
          competition_id: uploadCompetition,
          submission_id: uploadSubmissionId || undefined,
          participant_id: uploadParticipantId || undefined,
          source_platform: uploadPlatform || undefined,
          source_timestamp: uploadTimestamp || undefined,
          source_timezone: uploadTimezone || undefined,
          evaluator_notes: uploadNotes || undefined,
          target_rule_ids: uploadTargetRules || undefined,
        });
        setBannerSuccess(res.message);
        await openDetail(res.evidence.id);
      }
      setUploadFile(null);
      setUploadNotes('');
      await loadAll();
    } catch (err) {
      setBannerError(err instanceof Error ? err.message : 'Upload failed');
    } finally {
      setUploading(false);
    }
  };

  const handleAssociate = async () => {
    if (!selectedDetail) return;
    setDetailBusy(true);
    setBannerError(null);
    setBannerSuccess(null);
    try {
      const updated = await associateEvidence(selectedDetail.evidence.id, {
        submission_id: assocSubmissionId || null,
        participant_id: assocParticipantId || null,
        timestamp_record_id: assocTsRecordId || null,
        note: 'Associated via Organizer Evidence workspace.',
      });
      setSelectedDetail(updated);
      setBannerSuccess(`Updated association for evidence ${updated.evidence.id}.`);
      await loadAll();
    } catch (err) {
      setBannerError(err instanceof Error ? err.message : 'Association failed');
    } finally {
      setDetailBusy(false);
    }
  };

  const handleVerifyAction = async (status: EvidenceVerificationStatus) => {
    if (!selectedDetail) return;
    setDetailBusy(true);
    setBannerError(null);
    setBannerSuccess(null);
    try {
      const updated = await verifyEvidence(selectedDetail.evidence.id, {
        verification_status: status,
        evaluator_notes: verifyNote,
      });
      setSelectedDetail(updated);
      setVerifyNote('');
      setBannerSuccess(
        `Evidence ${updated.evidence.id} transitioned to '${updated.evidence.verification_status}'.`,
      );
      await loadAll();
    } catch (err) {
      setBannerError(err instanceof Error ? err.message : 'Verification update failed');
    } finally {
      setDetailBusy(false);
    }
  };

  const handleAddNote = async () => {
    if (!selectedDetail || !extraNote.trim()) return;
    setDetailBusy(true);
    setBannerError(null);
    try {
      const updated = await addEvidenceNote(selectedDetail.evidence.id, extraNote.trim());
      setSelectedDetail(updated);
      setExtraNote('');
      setBannerSuccess('Evaluator note appended to audit log.');
    } catch (err) {
      setBannerError(err instanceof Error ? err.message : 'Failed to append note');
    } finally {
      setDetailBusy(false);
    }
  };

  const handleRerunForSubmission = async (submissionId: string) => {
    setDetailBusy(true);
    setBannerError(null);
    setBannerSuccess(null);
    try {
      const res = await rerunComplianceWithEvidence(submissionId, false);
      setBannerSuccess(res.message);
      if (selectedDetail) {
        await openDetail(selectedDetail.evidence.id);
      }
    } catch (err) {
      setBannerError(err instanceof Error ? err.message : 'Compliance rerun failed');
    } finally {
      setDetailBusy(false);
    }
  };

  const handleQuickReconcileTs = async (evidenceId: string, tsId: string, key: string) => {
    const targetSub = reconcileTargetSub[key];
    if (!targetSub) {
      setBannerError('Select a submission in the same competition before reconciling.');
      return;
    }
    setBannerError(null);
    setBannerSuccess(null);
    try {
      await associateEvidence(evidenceId, {
        submission_id: targetSub,
        timestamp_record_id: tsId,
        note: 'Reconciled from Unmatched Evidence Queue.',
      });
      setBannerSuccess(`Reconciled timestamp record ${tsId} to submission ${targetSub}.`);
      await loadAll();
    } catch (err) {
      setBannerError(err instanceof Error ? err.message : 'Reconciliation failed');
    }
  };

  const counts = listData?.counts;
  const unmatchedTotal =
    (unmatchedData?.unmatched_evidence_total ?? 0) +
    (unmatchedData?.unmatched_timestamp_records_total ?? 0);

  return (
    <div className="space-y-6">
      {/* Header */}
      <section className="flex flex-col gap-3 border-b border-slate-800/80 pb-5 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <p className="font-mono text-xs uppercase tracking-widest text-sky-400">
            Itch 7 · External Evidence &amp; Human Review Operations
          </p>
          <h1 className="mt-1 text-2xl font-semibold tracking-tight text-slate-100">
            Organizer Evidence Management
          </h1>
          <p className="mt-1.5 max-w-3xl text-sm text-slate-400">
            Import official screenshot and portal submission timestamps (CSV/XLSX), manage
            pre-event alpha-map proofs, official stock packs, and base animations. Original files
            are stored immutably with SHA-256 verification and append-only audit logs.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => void loadAll()}
            className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-surface px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-elevated"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('upload')}
            className="inline-flex items-center gap-1.5 rounded-md border border-sky-500/50 bg-sky-500/20 px-3 py-1.5 text-xs font-medium text-sky-200 hover:bg-sky-500/30"
          >
            <FolderPlus className="h-3.5 w-3.5" />
            Add / Import Evidence
          </button>
        </div>
      </section>

      {/* Banners */}
      {bannerSuccess && (
        <div className="flex items-center justify-between rounded-md border border-emerald-500/35 bg-emerald-500/10 px-4 py-2.5 text-xs text-emerald-200">
          <span>{bannerSuccess}</span>
          <button type="button" onClick={() => setBannerSuccess(null)} className="text-emerald-300">
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}
      {bannerError && (
        <div className="flex items-center justify-between rounded-md border border-rose-500/40 bg-rose-500/10 px-4 py-2.5 text-xs text-rose-200">
          <span>{bannerError}</span>
          <button type="button" onClick={() => setBannerError(null)} className="text-rose-300">
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {/* Status Summary KPI Row */}
      <section className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
        {[
          { label: 'Total Evidence', val: counts?.total ?? 0, tone: 'text-slate-100' },
          { label: 'Verified', val: counts?.verified ?? 0, tone: 'text-emerald-300' },
          { label: 'Matched (Unverified)', val: counts?.matched ?? 0, tone: 'text-sky-300' },
          { label: 'Pending', val: counts?.pending ?? 0, tone: 'text-slate-300' },
          { label: 'Unmatched / Review', val: (counts?.unmatched ?? 0) + (counts?.requires_review ?? 0), tone: 'text-amber-300' },
          { label: 'Rejected', val: counts?.rejected ?? 0, tone: 'text-rose-300' },
        ].map((kpi) => (
          <div
            key={kpi.label}
            className="rounded-lg border border-slate-800 bg-surface p-3 shadow-sm"
          >
            <p className="text-[11px] font-medium text-slate-400">{kpi.label}</p>
            <p className={`mt-1 font-mono text-xl font-semibold ${kpi.tone}`}>{kpi.val}</p>
          </div>
        ))}
      </section>

      {/* Tabs */}
      <div className="flex flex-wrap gap-2 border-b border-slate-800 pb-3">
        {[
          { id: 'inventory', label: 'Evidence Inventory', icon: ClipboardList },
          {
            id: 'unmatched',
            label: `Unmatched Queue (${unmatchedTotal})`,
            icon: ShieldAlert,
          },
          { id: 'upload', label: 'Upload & CSV/XLSX Import', icon: UploadCloud },
          { id: 'assets', label: 'Official Stock Packs & Matches', icon: FileArchive },
          { id: 'base-animations', label: 'Base Animation Workspace', icon: Film },
        ].map((tab) => {
          const Icon = tab.icon;
          const active = activeTab === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              onClick={() => setActiveTab(tab.id as WorkspaceTab)}
              className={`inline-flex items-center gap-2 rounded-md border px-3 py-1.5 text-xs font-medium transition-colors ${
                active
                  ? 'border-sky-500/50 bg-sky-500/15 text-sky-200'
                  : 'border-slate-800 bg-surface text-slate-400 hover:bg-elevated hover:text-slate-200'
              }`}
            >
              <Icon className="h-3.5 w-3.5" aria-hidden="true" />
              {tab.label}
            </button>
          );
        })}
      </div>

      {/* Filter Bar (Inventory / Unmatched / Assets / Base Animations) */}
      {activeTab !== 'upload' && (
        <div className="flex flex-wrap items-center gap-3 rounded-lg border border-slate-800 bg-surface p-3">
          <div className="flex items-center gap-1.5 text-xs text-slate-400">
            <Filter className="h-3.5 w-3.5" />
            <span>Filters:</span>
          </div>
          <select
            value={filterCompetition}
            onChange={(e) => setFilterCompetition(e.target.value)}
            className="rounded-md border border-slate-700 bg-canvas px-2.5 py-1.5 text-xs text-slate-200"
          >
            <option value="">All Competitions</option>
            {competitions.competitions.map((c) => (
              <option key={c.competition_id} value={c.competition_id}>
                {c.display_name}
              </option>
            ))}
          </select>

          {(activeTab === 'inventory' || activeTab === 'unmatched') && (
            <select
              value={filterCategory}
              onChange={(e) => setFilterCategory(e.target.value)}
              className="rounded-md border border-slate-700 bg-canvas px-2.5 py-1.5 text-xs text-slate-200"
            >
              <option value="">All Categories</option>
              {EVIDENCE_CATEGORIES.map((c) => (
                <option key={c.value} value={c.value}>
                  {c.label}
                </option>
              ))}
            </select>
          )}

          {activeTab === 'inventory' && (
            <>
              <select
                value={filterStatus}
                onChange={(e) => setFilterStatus(e.target.value)}
                className="rounded-md border border-slate-700 bg-canvas px-2.5 py-1.5 text-xs text-slate-200"
              >
                <option value="">All Verification States</option>
                {VERIFICATION_STATUSES.map((s) => (
                  <option key={s.value} value={s.value}>
                    {s.label}
                  </option>
                ))}
              </select>
              <div className="relative min-w-[200px] flex-1">
                <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-500" />
                <input
                  type="text"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Search filename, SHA-256, participant, platform..."
                  className="w-full rounded-md border border-slate-700 bg-canvas py-1.5 pl-8 pr-3 text-xs text-slate-200 placeholder:text-slate-500"
                />
              </div>
            </>
          )}

          {(activeTab === 'assets' || activeTab === 'base-animations') && (
            <select
              value={comparisonSubmissionId}
              onChange={(e) => setComparisonSubmissionId(e.target.value)}
              className="rounded-md border border-slate-700 bg-canvas px-2.5 py-1.5 text-xs text-slate-200"
            >
              <option value="">Compare Against Submission (Optional)</option>
              {submissions.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.id} · {s.competition_name} · {s.original_filename}
                </option>
              ))}
            </select>
          )}
        </div>
      )}

      {/* TAB 1: INVENTORY */}
      {activeTab === 'inventory' && (
        <section className="rounded-lg border border-slate-800 bg-surface">
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-800 text-left text-xs">
              <thead className="bg-elevated/60 text-[11px] uppercase tracking-wider text-slate-400">
                <tr>
                  <th className="px-4 py-3">Evidence File / ID</th>
                  <th className="px-4 py-3">Category</th>
                  <th className="px-4 py-3">Competition</th>
                  <th className="px-4 py-3">Submission / Participant</th>
                  <th className="px-4 py-3">Verification</th>
                  <th className="px-4 py-3">SHA-256 / Imported</th>
                  <th className="px-4 py-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/80 text-slate-200">
                {!listData || listData.items.length === 0 ? (
                  <tr>
                    <td colSpan={7} className="px-4 py-8 text-center text-slate-400">
                      No organizer evidence records match the current filters.
                    </td>
                  </tr>
                ) : (
                  listData.items.map((ev) => (
                    <tr key={ev.id} className="hover:bg-elevated/40">
                      <td className="px-4 py-3">
                        <div className="font-medium text-slate-100">{ev.original_filename}</div>
                        <div className="font-mono text-[11px] text-slate-400">
                          {ev.id} · {formatBytes(ev.size_bytes)}
                          {ev.timestamp_records_count > 0 && ` · ${ev.timestamp_records_count} rows`}
                          {ev.asset_files_count > 0 && ` · ${ev.asset_files_count} assets`}
                        </div>
                      </td>
                      <td className="px-4 py-3 font-mono text-[11px] text-slate-300">
                        {ev.evidence_category}
                      </td>
                      <td className="px-4 py-3 text-slate-300">{ev.competition_id}</td>
                      <td className="px-4 py-3 font-mono text-[11px]">
                        <div>{ev.submission_id || <span className="text-slate-500">Unlinked</span>}</div>
                        {ev.participant_id && (
                          <div className="text-slate-400">Participant: {ev.participant_id}</div>
                        )}
                      </td>
                      <td className="px-4 py-3">
                        <span
                          className={`inline-flex rounded border px-2 py-0.5 font-mono text-[10px] uppercase ${statusPillClasses(ev.verification_status)}`}
                        >
                          {ev.verification_status}
                        </span>
                      </td>
                      <td className="px-4 py-3 font-mono text-[11px] text-slate-400">
                        <div>{ev.sha256.slice(0, 14)}…</div>
                        <div>{formatDateTime(ev.imported_at)}</div>
                      </td>
                      <td className="px-4 py-3 text-right">
                        <div className="inline-flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => void openDetail(ev.id)}
                            className="inline-flex items-center gap-1 rounded border border-sky-500/40 bg-sky-500/15 px-2.5 py-1 text-[11px] font-medium text-sky-200 hover:bg-sky-500/25"
                          >
                            <Eye className="h-3 w-3" /> Inspect
                          </button>
                          <a
                            href={resolveBackendAssetUrl(ev.download_url)}
                            target="_blank"
                            rel="noreferrer"
                            className="inline-flex items-center gap-1 rounded border border-slate-700 bg-elevated px-2 py-1 text-[11px] text-slate-300 hover:bg-slate-800"
                          >
                            <Download className="h-3 w-3" />
                          </a>
                        </div>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* TAB 2: UNMATCHED EVIDENCE QUEUE */}
      {activeTab === 'unmatched' && (
        <div className="space-y-4">
          <section className="rounded-lg border border-amber-500/30 bg-surface p-4">
            <h2 className="flex items-center gap-2 text-sm font-semibold text-amber-200">
              <Clock className="h-4 w-4" />
              Unmatched / Ambiguous Timestamp Records (
              {unmatchedData?.unmatched_timestamp_records_total ?? 0})
            </h2>
            <p className="mt-1 text-xs text-slate-400">
              Unmatched timestamps remain strictly unverified until manually reconciled to a
              submission in the same competition.
            </p>

            {!unmatchedData || unmatchedData.unmatched_timestamp_records.length === 0 ? (
              <p className="mt-3 text-xs text-slate-400">No unmatched timestamp records in queue.</p>
            ) : (
              <div className="mt-3 space-y-2">
                {unmatchedData.unmatched_timestamp_records.map((rec) => {
                  const rowKey = `ts-${rec.id}`;
                  const compSubs = submissions.filter(
                    (s) => s.competition_id === rec.competition_id,
                  );
                  return (
                    <div
                      key={rec.id}
                      className="flex flex-col gap-2 rounded-md border border-slate-800 bg-canvas p-3 lg:flex-row lg:items-center lg:justify-between"
                    >
                      <div className="space-y-0.5 text-xs">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-mono font-semibold text-amber-200">{rec.id}</span>
                          <span className="rounded border border-slate-700 bg-elevated px-1.5 py-0.5 font-mono text-[10px]">
                            {rec.record_type}
                          </span>
                          <span className="font-mono text-[11px] text-sky-300">
                            {rec.competition_id}
                          </span>
                        </div>
                        <p className="font-mono text-[11px] text-slate-200">
                          Official Time: {rec.official_timestamp_raw} ({rec.original_timezone || 'unspecified'}) ·
                          Participant: {rec.participant_id || '—'} · Screenshot:{' '}
                          {rec.screenshot_identifier || '—'}
                        </p>
                        <p className="text-[11px] text-slate-400">
                          Source: {rec.source_filename || rec.evidence_id} ({rec.source_platform || 'unknown'}) ·
                          Status: {rec.match_status} / {rec.verification_status}
                        </p>
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        <select
                          value={reconcileTargetSub[rowKey] || ''}
                          onChange={(e) =>
                            setReconcileTargetSub((prev) => ({ ...prev, [rowKey]: e.target.value }))
                          }
                          className="rounded border border-slate-700 bg-surface px-2 py-1 text-xs text-slate-200"
                        >
                          <option value="">Select {rec.competition_id} submission...</option>
                          {compSubs.map((s) => (
                            <option key={s.id} value={s.id}>
                              {s.id} · {s.original_filename}
                            </option>
                          ))}
                        </select>
                        <button
                          type="button"
                          onClick={() => void handleQuickReconcileTs(rec.evidence_id, rec.id, rowKey)}
                          className="inline-flex items-center gap-1 rounded border border-sky-500/45 bg-sky-500/20 px-2.5 py-1 text-xs font-medium text-sky-200 hover:bg-sky-500/30"
                        >
                          <Link2 className="h-3 w-3" /> Associate
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </section>

          <section className="rounded-lg border border-slate-800 bg-surface p-4">
            <h2 className="text-sm font-semibold text-slate-100">
              Unmatched / Needs-Review Evidence Files (
              {unmatchedData?.unmatched_evidence_total ?? 0})
            </h2>
            {!unmatchedData || unmatchedData.unmatched_evidence.length === 0 ? (
              <p className="mt-2 text-xs text-slate-400">No unmatched evidence files.</p>
            ) : (
              <div className="mt-3 space-y-2">
                {unmatchedData.unmatched_evidence.map((ev) => (
                  <div
                    key={ev.id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-slate-800 bg-canvas p-3 text-xs"
                  >
                    <div>
                      <div className="font-medium text-slate-100">
                        {ev.original_filename}{' '}
                        <span className="font-mono text-[11px] text-slate-400">({ev.id})</span>
                      </div>
                      <div className="text-[11px] text-slate-400">
                        {ev.evidence_category} · {ev.competition_id} · Status: {ev.verification_status}
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => void openDetail(ev.id)}
                      className="inline-flex items-center gap-1 rounded border border-sky-500/40 bg-sky-500/15 px-2.5 py-1 text-xs text-sky-200 hover:bg-sky-500/25"
                    >
                      <Eye className="h-3 w-3" /> Reconcile &amp; Verify
                    </button>
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      )}

      {/* TAB 3: UPLOAD & CSV/XLSX IMPORT */}
      {activeTab === 'upload' && (
        <section className="rounded-lg border border-slate-800 bg-surface p-6">
          <div className="mb-4 border-b border-slate-800 pb-4">
            <h2 className="flex items-center gap-2 text-base font-semibold text-slate-100">
              <FileSpreadsheet className="h-4 w-4 text-sky-400" />
              Upload Organizer Evidence or Import Timestamp Records (CSV / XLSX)
            </h2>
            <p className="mt-1 text-xs text-slate-400">
              Files are stored immutably with SHA-256 verification. Ingestion never automatically
              verifies evidence; an evaluator must inspect and verify records explicitly.
            </p>
          </div>

          <form onSubmit={(e) => void handleUploadSubmit(e)} className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <div>
              <label className="block text-xs font-medium text-slate-300">Evidence Category</label>
              <select
                value={uploadCategory}
                onChange={(e) => setUploadCategory(e.target.value as EvidenceCategory)}
                className="mt-1 w-full rounded-md border border-slate-700 bg-canvas px-3 py-2 text-xs text-slate-100"
              >
                {EVIDENCE_CATEGORIES.map((c) => (
                  <option key={c.value} value={c.value}>
                    {c.label}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-300">Competition</label>
              <select
                value={uploadCompetition}
                onChange={(e) => setUploadCompetition(e.target.value)}
                className="mt-1 w-full rounded-md border border-slate-700 bg-canvas px-3 py-2 text-xs text-slate-100"
              >
                {competitions.competitions.map((c) => (
                  <option key={c.competition_id} value={c.competition_id}>
                    {c.display_name} ({c.competition_id})
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-300">
                Associate Submission (Optional — same competition only)
              </label>
              <select
                value={uploadSubmissionId}
                onChange={(e) => setUploadSubmissionId(e.target.value)}
                className="mt-1 w-full rounded-md border border-slate-700 bg-canvas px-3 py-2 text-xs text-slate-100"
              >
                <option value="">Leave unlinked / match automatically from CSV/XLSX</option>
                {submissions
                  .filter((s) => s.competition_id === uploadCompetition)
                  .map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.id} · {s.original_filename}
                    </option>
                  ))}
              </select>
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-300">
                Participant / Team ID (Optional)
              </label>
              <input
                type="text"
                value={uploadParticipantId}
                onChange={(e) => setUploadParticipantId(e.target.value)}
                placeholder="e.g. IIT47_TeamA"
                className="mt-1 w-full rounded-md border border-slate-700 bg-canvas px-3 py-2 text-xs text-slate-100"
              />
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-300">
                Source Platform (e.g. Google Forms, Competition Portal)
              </label>
              <input
                type="text"
                value={uploadPlatform}
                onChange={(e) => setUploadPlatform(e.target.value)}
                placeholder="Google Forms / Official Portal / Email"
                className="mt-1 w-full rounded-md border border-slate-700 bg-canvas px-3 py-2 text-xs text-slate-100"
              />
            </div>

            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="block text-xs font-medium text-slate-300">
                  Source Timestamp (Optional)
                </label>
                <input
                  type="text"
                  value={uploadTimestamp}
                  onChange={(e) => setUploadTimestamp(e.target.value)}
                  placeholder="2026-12-24T23:45:00+05:30"
                  className="mt-1 w-full rounded-md border border-slate-700 bg-canvas px-3 py-2 text-xs text-slate-100"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-300">Timezone</label>
                <input
                  type="text"
                  value={uploadTimezone}
                  onChange={(e) => setUploadTimezone(e.target.value)}
                  placeholder="IST / UTC / +05:30"
                  className="mt-1 w-full rounded-md border border-slate-700 bg-canvas px-3 py-2 text-xs text-slate-100"
                />
              </div>
            </div>

            {uploadCategory === 'manual_evaluator_evidence' && (
              <div className="md:col-span-2">
                <label className="block text-xs font-medium text-slate-300">
                  Target Rule IDs (Optional, comma-separated)
                </label>
                <input
                  type="text"
                  value={uploadTargetRules}
                  onChange={(e) => setUploadTargetRules(e.target.value)}
                  placeholder="e.g. photoshop_battle.stock_image_usage"
                  className="mt-1 w-full rounded-md border border-slate-700 bg-canvas px-3 py-2 text-xs text-slate-100"
                />
              </div>
            )}

            <div className="md:col-span-2">
              <label className="block text-xs font-medium text-slate-300">Evidence File</label>
              <input
                type="file"
                onChange={(e) => setUploadFile(e.target.files?.[0] ?? null)}
                className="mt-1 block w-full rounded-md border border-slate-700 bg-canvas px-3 py-2 text-xs text-slate-200 file:mr-3 file:rounded file:border-0 file:bg-sky-500/20 file:px-3 file:py-1 file:text-xs file:font-medium file:text-sky-200"
              />
            </div>

            <div className="md:col-span-2">
              <label className="block text-xs font-medium text-slate-300">Evaluator Notes</label>
              <textarea
                rows={2}
                value={uploadNotes}
                onChange={(e) => setUploadNotes(e.target.value)}
                placeholder="Provenance notes, export source, or verification instructions..."
                className="mt-1 w-full rounded-md border border-slate-700 bg-canvas px-3 py-2 text-xs text-slate-100"
              />
            </div>

            <div className="flex justify-end md:col-span-2">
              <button
                type="submit"
                disabled={uploading || !uploadFile}
                className="inline-flex items-center gap-2 rounded-md border border-sky-500/50 bg-sky-500/20 px-4 py-2 text-xs font-semibold text-sky-200 hover:bg-sky-500/30 disabled:opacity-50"
              >
                {uploading ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <UploadCloud className="h-4 w-4" />
                )}
                {uploading ? 'Validating & Storing Immutably...' : 'Upload & Register Evidence'}
              </button>
            </div>
          </form>
        </section>
      )}

      {/* TAB 4: OFFICIAL STOCK PACKS & REFERENCE ASSETS */}
      {activeTab === 'assets' && (
        <section className="space-y-4">
          {assetsData?.submission_matches && (
            <div className="rounded-lg border border-slate-800 bg-surface p-4">
              <h3 className="text-sm font-semibold text-slate-100">
                Submission Match Report ({assetsData.submission_id})
              </h3>
              <div className="mt-2 flex flex-wrap gap-3 text-xs font-mono">
                <span className="rounded border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-1 text-emerald-300">
                  Exact SHA-256 Matches: {assetsData.submission_matches.distinct_exact_sha256_count}
                </span>
                <span className="rounded border border-amber-500/40 bg-amber-500/15 px-2.5 py-1 text-amber-200">
                  Visual Similarity Candidates (dHash, Unconfirmed):{' '}
                  {assetsData.submission_matches.distinct_visual_similarity_count}
                </span>
              </div>
            </div>
          )}

          <div className="rounded-lg border border-slate-800 bg-surface p-4">
            <h3 className="text-sm font-semibold text-slate-100">
              Catalogued Official Stock &amp; Reference Assets ({assetsData?.total_assets ?? 0}{' '}
              assets across {assetsData?.total_packs ?? 0} pack(s))
            </h3>
            {!assetsData || assetsData.assets.length === 0 ? (
              <p className="mt-2 text-xs text-slate-400">
                No official stock packs uploaded for the selected filter.
              </p>
            ) : (
              <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {assetsData.assets.map((asset) => (
                  <div
                    key={asset.id}
                    className="rounded-md border border-slate-800 bg-canvas p-3 text-xs"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate font-medium text-slate-100">{asset.filename}</span>
                      <a
                        href={resolveBackendAssetUrl(asset.download_url)}
                        target="_blank"
                        rel="noreferrer"
                        className="text-sky-300 hover:underline"
                      >
                        <Download className="h-3.5 w-3.5" />
                      </a>
                    </div>
                    <p className="mt-1 truncate font-mono text-[10px] text-slate-400">
                      {asset.relative_path}
                    </p>
                    <p className="mt-1 font-mono text-[10px] text-slate-400">
                      SHA-256: {asset.sha256.slice(0, 16)}…
                      {asset.perceptual_hash ? ` · dHash: ${asset.perceptual_hash}` : ''}
                    </p>
                    <p className="mt-0.5 text-[10px] text-slate-500">
                      {asset.detected_format.toUpperCase()} · {formatBytes(asset.size_bytes)}
                      {asset.width && asset.height ? ` · ${asset.width}x${asset.height}` : ''}
                    </p>
                  </div>
                ))}
              </div>
            )}
          </div>
        </section>
      )}

      {/* TAB 5: BASE ANIMATIONS COMPARISON WORKSPACE */}
      {activeTab === 'base-animations' && (
        <section className="space-y-4">
          {baseAnimations.length === 0 ? (
            <div className="rounded-lg border border-slate-800 bg-surface p-6 text-center text-xs text-slate-400">
              No official base animations uploaded yet for this competition. Upload an official MP4
              under the <strong>Upload &amp; Import</strong> tab.
            </div>
          ) : (
            baseAnimations.map((comp) => (
              <div
                key={comp.evidence_id}
                className="space-y-3 rounded-lg border border-slate-800 bg-surface p-4"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h3 className="text-sm font-semibold text-slate-100">{comp.filename}</h3>
                    <p className="font-mono text-[11px] text-slate-400">
                      ID: {comp.evidence_id} · SHA-256: {comp.sha256.slice(0, 16)}… · Status:{' '}
                      {comp.verification_status}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => void openDetail(comp.evidence_id)}
                    className="inline-flex items-center gap-1 rounded border border-sky-500/40 bg-sky-500/15 px-2.5 py-1 text-xs text-sky-200"
                  >
                    <Eye className="h-3.5 w-3.5" /> Inspect &amp; Verify
                  </button>
                </div>

                <div className="flex items-start gap-2 rounded border border-amber-500/35 bg-amber-500/10 p-2.5 text-xs text-amber-200">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                  <span>{comp.limitations_notice}</span>
                </div>

                <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                  <div className="rounded-md border border-slate-800 bg-canvas p-3">
                    <p className="mb-2 text-xs font-semibold text-sky-300">Official Base Animation</p>
                    <video
                      controls
                      preload="metadata"
                      className="max-h-64 w-full rounded bg-black"
                      src={resolveBackendAssetUrl(comp.base_download_url)}
                    />
                    <p className="mt-2 font-mono text-[11px] text-slate-400">
                      Duration: {String(comp.base_video_metadata.duration_seconds ?? '—')}s ·
                      Resolution: {String(comp.base_video_metadata.width ?? '—')}x
                      {String(comp.base_video_metadata.height ?? '—')} · FPS:{' '}
                      {String(comp.base_video_metadata.fps ?? '—')} · Codec:{' '}
                      {String(comp.base_video_metadata.video_codec ?? '—')}
                    </p>
                  </div>

                  <div className="rounded-md border border-slate-800 bg-canvas p-3">
                    <p className="mb-2 text-xs font-semibold text-emerald-300">
                      Submitted Animation:{' '}
                      {comp.submitted_video_filename || 'Select a submission above to compare'}
                    </p>
                    {comp.submitted_video_download_url ? (
                      <video
                        controls
                        preload="metadata"
                        className="max-h-64 w-full rounded bg-black"
                        src={resolveBackendAssetUrl(comp.submitted_video_download_url)}
                      />
                    ) : (
                      <div className="flex h-48 items-center justify-center rounded border border-dashed border-slate-800 text-xs text-slate-500">
                        Select a 3D Animation submission in the filter bar above to compare side-by-side.
                      </div>
                    )}
                    {comp.submitted_video_file_id && (
                      <p className="mt-2 font-mono text-[11px] text-slate-400">
                        Duration: {String(comp.submitted_video_metadata.duration_seconds ?? '—')}s ·
                        Delta: {String(comp.factual_comparison.duration_delta_seconds ?? '—')}s ·
                        Resolution Match: {String(comp.factual_comparison.resolution_matches ?? '—')}
                      </p>
                    )}
                  </div>
                </div>
              </div>
            ))
          )}
        </section>
      )}

      {/* DETAIL INSPECTOR PANEL */}
      {(selectedDetail || loadingDetail) && (
        <section className="space-y-4 rounded-lg border border-sky-500/40 bg-surface p-5 shadow-lg">
          {loadingDetail && !selectedDetail ? (
            <div className="text-xs text-slate-400">
              <Loader2 className="mr-2 inline h-4 w-4 animate-spin text-sky-400" />
              Loading evidence details...
            </div>
          ) : (
            selectedDetail && (
              <>
                <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-800 pb-3">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <h2 className="text-base font-semibold text-slate-100">
                        {selectedDetail.evidence.original_filename}
                      </h2>
                      <span
                        className={`rounded border px-2 py-0.5 font-mono text-[10px] uppercase ${statusPillClasses(selectedDetail.evidence.verification_status)}`}
                      >
                        {selectedDetail.evidence.verification_status}
                      </span>
                      <span
                        className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 font-mono text-[10px] ${
                          selectedDetail.integrity_verified
                            ? 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300'
                            : 'border-rose-500/50 bg-rose-500/15 text-rose-300'
                        }`}
                      >
                        <Hash className="h-3 w-3" />
                        {selectedDetail.integrity_verified ? 'SHA-256 Verified' : 'Integrity Failed'}
                      </span>
                    </div>
                    <p className="mt-1 font-mono text-[11px] text-slate-400">
                      ID: {selectedDetail.evidence.id} · Category:{' '}
                      {selectedDetail.evidence.evidence_category} · Competition:{' '}
                      {selectedDetail.evidence.competition_id} · Full SHA-256:{' '}
                      {selectedDetail.evidence.sha256}
                    </p>
                  </div>

                  <div className="flex items-center gap-2">
                    <a
                      href={resolveBackendAssetUrl(selectedDetail.evidence.download_url)}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-elevated px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800"
                    >
                      <Download className="h-3.5 w-3.5" /> Download Original
                    </a>
                    {selectedDetail.evidence.submission_id && (
                      <button
                        type="button"
                        disabled={detailBusy}
                        onClick={() =>
                          void handleRerunForSubmission(selectedDetail.evidence.submission_id!)
                        }
                        className="inline-flex items-center gap-1.5 rounded-md border border-sky-500/50 bg-sky-500/20 px-3 py-1.5 text-xs font-medium text-sky-200 hover:bg-sky-500/30"
                      >
                        <Sparkles className="h-3.5 w-3.5" /> Rerun Compliance
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => setSelectedDetail(null)}
                      className="rounded p-1.5 text-slate-400 hover:bg-elevated hover:text-slate-100"
                    >
                      <X className="h-4 w-4" />
                    </button>
                  </div>
                </div>

                {/* Dependent rules */}
                {selectedDetail.dependent_rule_ids.length > 0 && (
                  <div className="text-xs">
                    <span className="font-semibold text-slate-300">Dependent Compliance Rules: </span>
                    <div className="mt-1 flex flex-wrap gap-1.5">
                      {selectedDetail.dependent_rule_ids.map((rid) => (
                        <span
                          key={rid}
                          className="rounded border border-slate-700 bg-canvas px-2 py-0.5 font-mono text-[11px] text-sky-300"
                        >
                          {rid}
                        </span>
                      ))}
                    </div>
                  </div>
                )}

                {/* Evaluator Actions: Associate & Verify/Reject */}
                <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                  {/* Association box */}
                  <div className="space-y-2.5 rounded-md border border-slate-800 bg-canvas p-3">
                    <p className="flex items-center gap-1.5 text-xs font-semibold text-slate-200">
                      <Link2 className="h-3.5 w-3.5 text-sky-400" />
                      Associate Submission / Participant
                    </p>
                    <select
                      value={assocSubmissionId}
                      onChange={(e) => setAssocSubmissionId(e.target.value)}
                      className="w-full rounded border border-slate-700 bg-surface px-2.5 py-1.5 text-xs text-slate-200"
                    >
                      <option value="">Select {selectedDetail.evidence.competition_id} submission...</option>
                      {submissions
                        .filter((s) => s.competition_id === selectedDetail.evidence.competition_id)
                        .map((s) => (
                          <option key={s.id} value={s.id}>
                            {s.id} · {s.original_filename}
                          </option>
                        ))}
                    </select>
                    <input
                      type="text"
                      value={assocParticipantId}
                      onChange={(e) => setAssocParticipantId(e.target.value)}
                      placeholder="Participant / Team Identifier"
                      className="w-full rounded border border-slate-700 bg-surface px-2.5 py-1.5 text-xs text-slate-200"
                    />
                    {selectedDetail.timestamp_records.length > 0 && (
                      <select
                        value={assocTsRecordId}
                        onChange={(e) => setAssocTsRecordId(e.target.value)}
                        className="w-full rounded border border-slate-700 bg-surface px-2.5 py-1.5 text-xs text-slate-200"
                      >
                        <option value="">All unmatched rows in this import</option>
                        {selectedDetail.timestamp_records.map((r) => (
                          <option key={r.id} value={r.id}>
                            Row {r.row_number}: {r.participant_id || '—'} · {r.official_timestamp_raw} (
                            {r.match_status})
                          </option>
                        ))}
                      </select>
                    )}
                    <button
                      type="button"
                      disabled={detailBusy}
                      onClick={() => void handleAssociate()}
                      className="inline-flex items-center gap-1.5 rounded border border-sky-500/45 bg-sky-500/20 px-3 py-1.5 text-xs font-medium text-sky-200 hover:bg-sky-500/30 disabled:opacity-50"
                    >
                      <Link2 className="h-3.5 w-3.5" /> Save Association
                    </button>
                  </div>

                  {/* Verification box */}
                  <div className="space-y-2.5 rounded-md border border-slate-800 bg-canvas p-3">
                    <p className="flex items-center gap-1.5 text-xs font-semibold text-slate-200">
                      <ShieldCheck className="h-3.5 w-3.5 text-emerald-400" />
                      Evaluator Verification Decision
                    </p>
                    <textarea
                      rows={2}
                      value={verifyNote}
                      onChange={(e) => setVerifyNote(e.target.value)}
                      placeholder="Verification rationale or rejection reason (appended to audit history)..."
                      className="w-full rounded border border-slate-700 bg-surface px-2.5 py-1.5 text-xs text-slate-200"
                    />
                    <div className="flex flex-wrap gap-2">
                      <button
                        type="button"
                        disabled={detailBusy}
                        onClick={() => void handleVerifyAction('verified')}
                        className="inline-flex items-center gap-1.5 rounded border border-emerald-500/50 bg-emerald-500/20 px-3 py-1.5 text-xs font-medium text-emerald-200 hover:bg-emerald-500/30"
                      >
                        <CheckCircle2 className="h-3.5 w-3.5" /> Verify Evidence
                      </button>
                      <button
                        type="button"
                        disabled={detailBusy}
                        onClick={() => void handleVerifyAction('requires_review')}
                        className="inline-flex items-center gap-1.5 rounded border border-amber-500/45 bg-amber-500/15 px-3 py-1.5 text-xs font-medium text-amber-200 hover:bg-amber-500/25"
                      >
                        <ShieldAlert className="h-3.5 w-3.5" /> Needs Review
                      </button>
                      <button
                        type="button"
                        disabled={detailBusy}
                        onClick={() => void handleVerifyAction('rejected')}
                        className="inline-flex items-center gap-1.5 rounded border border-rose-500/50 bg-rose-500/20 px-3 py-1.5 text-xs font-medium text-rose-200 hover:bg-rose-500/30"
                      >
                        <XCircle className="h-3.5 w-3.5" /> Reject
                      </button>
                    </div>
                  </div>
                </div>

                {/* Append Evaluator Note */}
                <div className="flex flex-wrap items-center gap-2">
                  <input
                    type="text"
                    value={extraNote}
                    onChange={(e) => setExtraNote(e.target.value)}
                    placeholder="Append standalone evaluator note..."
                    className="min-w-[220px] flex-1 rounded border border-slate-700 bg-canvas px-3 py-1.5 text-xs text-slate-200"
                  />
                  <button
                    type="button"
                    disabled={detailBusy || !extraNote.trim()}
                    onClick={() => void handleAddNote()}
                    className="inline-flex items-center gap-1.5 rounded border border-slate-700 bg-elevated px-3 py-1.5 text-xs text-slate-200 hover:bg-slate-800 disabled:opacity-50"
                  >
                    <MessageSquarePlus className="h-3.5 w-3.5" /> Add Note
                  </button>
                </div>

                {/* Timestamp Rows Table */}
                {selectedDetail.timestamp_records.length > 0 && (
                  <div className="rounded-md border border-slate-800 bg-canvas p-3">
                    <p className="mb-2 text-xs font-semibold text-slate-200">
                      Imported Timestamp Records ({selectedDetail.timestamp_records.length})
                    </p>
                    <div className="overflow-x-auto">
                      <table className="min-w-full divide-y divide-slate-800 text-left text-[11px]">
                        <thead className="text-slate-500">
                          <tr>
                            <th className="py-1 pr-3">Row</th>
                            <th className="py-1 pr-3">Participant / Sub</th>
                            <th className="py-1 pr-3">Screenshot</th>
                            <th className="py-1 pr-3">Official Timestamp</th>
                            <th className="py-1 pr-3">Timezone</th>
                            <th className="py-1 pr-3">Match</th>
                            <th className="py-1">Status</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-800/70 font-mono text-slate-300">
                          {selectedDetail.timestamp_records.map((r) => (
                            <tr key={r.id}>
                              <td className="py-1 pr-3">{r.row_number}</td>
                              <td className="py-1 pr-3">
                                {r.submission_id || 'unlinked'} / {r.participant_id || '—'}
                              </td>
                              <td className="py-1 pr-3">{r.screenshot_identifier || '—'}</td>
                              <td className="py-1 pr-3 text-slate-100">{r.official_timestamp_raw}</td>
                              <td className="py-1 pr-3 text-sky-300">
                                {r.original_timezone || 'unspecified'}
                              </td>
                              <td className="py-1 pr-3">{r.match_status}</td>
                              <td className="py-1">
                                <span
                                  className={`rounded border px-1.5 py-0.5 text-[10px] ${statusPillClasses(r.verification_status)}`}
                                >
                                  {r.verification_status}
                                </span>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}

                {/* Append-Only Audit Trail */}
                <div className="rounded-md border border-slate-800 bg-canvas p-3">
                  <p className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-slate-200">
                    <History className="h-3.5 w-3.5 text-sky-400" />
                    Append-Only Evidence Audit History ({selectedDetail.audit_logs.length})
                  </p>
                  <ul className="space-y-1.5 text-xs">
                    {selectedDetail.audit_logs.map((log) => (
                      <li
                        key={log.id}
                        className="rounded border border-slate-800/80 bg-surface px-3 py-2"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[11px]">
                          <span className="font-semibold text-sky-300">{log.action}</span>
                          <span className="text-slate-500">{formatDateTime(log.created_at)}</span>
                        </div>
                        {(log.previous_status || log.new_status) && (
                          <p className="mt-0.5 font-mono text-[10px] text-slate-400">
                            Status: {log.previous_status || 'none'} → {log.new_status || 'none'}
                          </p>
                        )}
                        {log.note && <p className="mt-1 text-[11px] text-slate-300">{log.note}</p>}
                      </li>
                    ))}
                  </ul>
                </div>
              </>
            )
          )}
        </section>
      )}
    </div>
  );
}
