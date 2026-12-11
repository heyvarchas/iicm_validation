import {
  AlertOctagon,
  AlertTriangle,
  BookOpen,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  ClipboardCheck,
  Clock,
  Download,
  FileJson,
  FileText,
  Filter,
  HelpCircle,
  Loader2,
  RefreshCw,
  Scale,
  ShieldAlert,
  ShieldCheck,
  UserCheck,
  XCircle,
} from 'lucide-react';
import { Fragment, useEffect, useState } from 'react';

import {
  fetchComplianceProgress,
  fetchComplianceRuleDetail,
  fetchComplianceRules,
  fetchComplianceSummary,
  getComplianceReportDownloadUrl,
  submitHumanReview,
  triggerComplianceRun,
} from '../services/complianceService';
import { fetchStage5FileDetail } from '../services/stage5Service';
import type {
  ComplianceProgressResponse,
  ComplianceRulesListResponse,
  ComplianceSummaryResponse,
  HumanReviewDecision,
  OverallComplianceStatus,
  RuleComplianceStatus,
  RuleEvaluationDetailResponse,
} from '../types/compliance';
import type { Stage5FileDetailResponse } from '../types/stage5';
import { formatDateTime } from '../utils/format';
import { SubmissionOrganizerEvidenceSection } from './SubmissionOrganizerEvidenceSection';

interface ComplianceEvaluationPanelProps {
  submissionId: string;
}

const TERMINAL_STATES = new Set(['completed', 'completed_with_warnings', 'failed']);

const COMPLIANCE_STEPS: Array<{ key: string; label: string }> = [
  { key: 'evidence_mapping', label: 'Stage 1/2/5 Evidence Mapping' },
  { key: 'rule_evaluation', label: 'Rulebook Evaluation' },
  { key: 'penalty_assessment', label: 'Penalty Reference Linking' },
  { key: 'report_generation', label: 'PDF & JSON Report Generation' },
];

const RULE_CATEGORIES = [
  'submission_requirements',
  'file_format',
  'file_naming',
  'ai_policy',
  'external_assets',
  'plagiarism_and_integrity',
  'content_restriction',
  'software_hardware',
  'screenshot_requirements',
  'timing_and_deadline',
  'penalties',
  'event_details',
  'judging',
];

const HUMAN_DECISION_OPTIONS: Array<{ value: HumanReviewDecision; label: string }> = [
  { value: 'pending_review', label: 'Pending Review' },
  { value: 'confirmed_by_evaluator', label: 'Confirmed by Evaluator' },
  { value: 'dismissed_by_evaluator', label: 'Dismissed by Evaluator' },
  { value: 'needs_additional_information', label: 'Needs Additional Information' },
];

function getOverallStatusBadge(status: OverallComplianceStatus): {
  label: string;
  className: string;
} {
  switch (status) {
    case 'compliant':
      return {
        label: 'COMPLIANT',
        className: 'border-emerald-500/50 bg-emerald-500/20 text-emerald-200',
      };
    case 'compliant_with_observations':
      return {
        label: 'COMPLIANT WITH OBSERVATIONS',
        className: 'border-teal-500/45 bg-teal-500/15 text-teal-200',
      };
    case 'requires_review':
      return {
        label: 'REQUIRES HUMAN REVIEW',
        className: 'border-sky-500/45 bg-sky-500/15 text-sky-200',
      };
    case 'potential_violations':
      return {
        label: 'POTENTIAL VIOLATIONS (UNCONFIRMED)',
        className: 'border-amber-500/55 bg-amber-500/20 text-amber-200',
      };
    case 'non_compliant':
      return {
        label: 'NON-COMPLIANT (CONFIRMED VIOLATIONS)',
        className: 'border-rose-500/60 bg-rose-500/20 text-rose-200',
      };
    default:
      return {
        label: 'EVALUATION INCOMPLETE',
        className: 'border-slate-600 bg-slate-800 text-slate-300',
      };
  }
}

function getRuleStatusBadge(status: RuleComplianceStatus): {
  label: string;
  className: string;
} {
  switch (status) {
    case 'compliant':
      return {
        label: 'Compliant',
        className: 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300',
      };
    case 'violation':
      return {
        label: 'Confirmed Violation',
        className: 'border-rose-500/60 bg-rose-500/20 text-rose-200 font-semibold',
      };
    case 'potential_violation':
      return {
        label: 'Potential Violation (Unconfirmed)',
        className: 'border-amber-500/50 bg-amber-500/15 text-amber-200 font-medium',
      };
    case 'manual_review':
      return {
        label: 'Manual Review Required',
        className: 'border-sky-500/40 bg-sky-500/15 text-sky-200',
      };
    case 'not_verifiable':
      return {
        label: 'Not Verifiable',
        className: 'border-slate-600 bg-slate-800/90 text-slate-300',
      };
    case 'not_applicable':
      return {
        label: 'Not Applicable',
        className: 'border-slate-700/80 bg-slate-900/90 text-slate-400',
      };
  }
}

function getHumanDecisionBadge(decision: HumanReviewDecision): {
  label: string;
  className: string;
} {
  switch (decision) {
    case 'confirmed_by_evaluator':
      return {
        label: 'Confirmed by Evaluator',
        className: 'border-rose-500/45 bg-rose-500/15 text-rose-200',
      };
    case 'dismissed_by_evaluator':
      return {
        label: 'Dismissed by Evaluator',
        className: 'border-emerald-500/40 bg-emerald-500/15 text-emerald-200',
      };
    case 'needs_additional_information':
      return {
        label: 'Needs Additional Info',
        className: 'border-amber-500/45 bg-amber-500/15 text-amber-200',
      };
    default:
      return {
        label: 'Pending Review',
        className: 'border-slate-700 bg-slate-900/80 text-slate-400',
      };
  }
}

export function ComplianceEvaluationPanel({ submissionId }: ComplianceEvaluationPanelProps) {
  const [summary, setSummary] = useState<ComplianceSummaryResponse | null>(null);
  const [progress, setProgress] = useState<ComplianceProgressResponse | null>(null);
  const [rulesPage, setRulesPage] = useState<ComplianceRulesListResponse | null>(null);
  const [reviewQueue, setReviewQueue] = useState<ComplianceRulesListResponse | null>(null);

  const [statusFilter, setStatusFilter] = useState<string>('');
  const [categoryFilter, setCategoryFilter] = useState<string>('');
  const [severityFilter, setSeverityFilter] = useState<string>('');
  const [reviewOnlyFilter, setReviewOnlyFilter] = useState<boolean>(false);
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [pageNum, setPageNum] = useState<number>(1);

  const [expandedRuleId, setExpandedRuleId] = useState<string | null>(null);
  const [ruleDetailCache, setRuleDetailCache] = useState<
    Record<string, RuleEvaluationDetailResponse>
  >({});
  const [loadingRuleId, setLoadingRuleId] = useState<string | null>(null);

  // Evidence file inspector modal/card
  const [inspectedFile, setInspectedFile] = useState<Stage5FileDetailResponse | null>(null);
  const [loadingFileId, setLoadingFileId] = useState<string | null>(null);
  const [fileInspectError, setFileInspectError] = useState<string | null>(null);

  // Human review form state per expanded rule
  const [reviewDecisionInput, setReviewDecisionInput] =
    useState<HumanReviewDecision>('confirmed_by_evaluator');
  const [reviewNoteInput, setReviewNoteInput] = useState<string>('');
  const [isSavingReview, setIsSavingReview] = useState<boolean>(false);
  const [reviewFeedback, setReviewFeedback] = useState<string | null>(null);

  const [isTriggering, setIsTriggering] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [pollTick, setPollTick] = useState<number>(0);

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | null = null;

    const poll = async () => {
      try {
        const [progData, sumData] = await Promise.all([
          fetchComplianceProgress(submissionId),
          fetchComplianceSummary(submissionId),
        ]);
        if (cancelled) return;
        setProgress(progData);
        setSummary(sumData);
        setError(null);

        if (sumData.run && TERMINAL_STATES.has(progData.status)) {
          const queueData = await fetchComplianceRules(submissionId, {
            requires_human_review: true,
            page: 1,
            page_size: 100,
          });
          if (!cancelled) setReviewQueue(queueData);
        }

        if (!TERMINAL_STATES.has(progData.status)) {
          timer = setTimeout(() => {
            if (!cancelled) void poll();
          }, 1500);
        }
      } catch (err) {
        if (cancelled) return;
        setError(
          err instanceof Error
            ? err.message
            : 'Unable to load compliance evaluation status.',
        );
        timer = setTimeout(() => {
          if (!cancelled) void poll();
        }, 3000);
      }
    };

    void poll();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [submissionId, pollTick]);

  const currentStatus = progress?.status || summary?.compliance_status || 'pending';
  const hasRun = Boolean(summary?.run);

  useEffect(() => {
    if (!hasRun) return;
    let cancelled = false;
    const loadRules = async () => {
      try {
        const data = await fetchComplianceRules(submissionId, {
          status: statusFilter || undefined,
          category: categoryFilter || undefined,
          severity: severityFilter || undefined,
          requires_human_review: reviewOnlyFilter ? true : undefined,
          search: searchQuery.trim() || undefined,
          page: pageNum,
          page_size: 25,
        });
        if (!cancelled) setRulesPage(data);
      } catch {
        // surfaced via main error banner if needed
      }
    };
    void loadRules();
    return () => {
      cancelled = true;
    };
  }, [
    submissionId,
    hasRun,
    summary?.run?.id,
    statusFilter,
    categoryFilter,
    severityFilter,
    reviewOnlyFilter,
    searchQuery,
    pageNum,
  ]);

  const handleTriggerRerun = async () => {
    setIsTriggering(true);
    setError(null);
    try {
      await triggerComplianceRun(submissionId);
      setRuleDetailCache({});
      setExpandedRuleId(null);
      setPollTick((t) => t + 1);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : 'Failed to trigger compliance evaluation.',
      );
    } finally {
      setIsTriggering(false);
    }
  };

  const handleToggleRule = async (ruleId: string) => {
    if (expandedRuleId === ruleId) {
      setExpandedRuleId(null);
      setReviewFeedback(null);
      return;
    }
    setExpandedRuleId(ruleId);
    setReviewFeedback(null);
    setReviewNoteInput('');
    setLoadingRuleId(ruleId);
    try {
      const detail = await fetchComplianceRuleDetail(submissionId, ruleId);
      setRuleDetailCache((prev) => ({ ...prev, [ruleId]: detail }));
      setReviewDecisionInput(
        detail.rule_evaluation.latest_review_decision === 'pending_review'
          ? 'confirmed_by_evaluator'
          : detail.rule_evaluation.latest_review_decision,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load rule evidence details.');
    } finally {
      setLoadingRuleId(null);
    }
  };

  const handleInspectFile = async (fileId: string) => {
    setLoadingFileId(fileId);
    setFileInspectError(null);
    try {
      const detail = await fetchStage5FileDetail(submissionId, fileId);
      setInspectedFile(detail);
    } catch (err) {
      setFileInspectError(
        err instanceof Error
          ? err.message
          : 'Stage 5 file detail is unavailable for this file.',
      );
    } finally {
      setLoadingFileId(null);
    }
  };

  const handleSaveReview = async (ruleId: string, evidenceIds: string[]) => {
    setIsSavingReview(true);
    setReviewFeedback(null);
    setError(null);
    try {
      const resp = await submitHumanReview(submissionId, {
        rule_id: ruleId,
        reviewer_decision: reviewDecisionInput,
        reviewer_note: reviewNoteInput,
        related_evidence_ids: evidenceIds,
      });
      setReviewFeedback(resp.message);
      setReviewNoteInput('');
      // Refresh rule detail, table, and queue without altering automated compliance status
      const freshDetail = await fetchComplianceRuleDetail(submissionId, ruleId);
      setRuleDetailCache((prev) => ({ ...prev, [ruleId]: freshDetail }));
      const freshRules = await fetchComplianceRules(submissionId, {
        status: statusFilter || undefined,
        category: categoryFilter || undefined,
        severity: severityFilter || undefined,
        requires_human_review: reviewOnlyFilter ? true : undefined,
        search: searchQuery.trim() || undefined,
        page: pageNum,
        page_size: 25,
      });
      setRulesPage(freshRules);
      const freshQueue = await fetchComplianceRules(submissionId, {
        requires_human_review: true,
        page: 1,
        page_size: 100,
      });
      setReviewQueue(freshQueue);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to record human review.');
    } finally {
      setIsSavingReview(false);
    }
  };

  const run = summary?.run ?? null;
  const counts = summary?.counts;
  const overallBadge = getOverallStatusBadge(
    summary?.overall_status || 'evaluation_incomplete',
  );

  return (
    <section
      aria-labelledby="itch6-compliance-heading"
      className="rounded-lg border border-sky-500/35 bg-surface p-6 shadow-sm"
    >
      {/* Header */}
      <div className="flex flex-col gap-3 border-b border-slate-800/80 pb-4 lg:flex-row lg:items-start lg:justify-between">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <Scale className="h-4 w-4 text-sky-400" aria-hidden="true" />
            <h2
              id="itch6-compliance-heading"
              className="text-base font-semibold text-slate-100"
            >
              Final Compliance Evaluation &amp; Submission Report (Itch 6)
            </h2>
            <span
              className={`inline-flex items-center rounded border px-2 py-0.5 font-mono text-[11px] font-semibold ${overallBadge.className}`}
            >
              {overallBadge.label}
            </span>
          </div>
          <p className="mt-1 text-xs text-slate-400">
            Evidence-backed evaluation of{' '}
            <span className="font-medium text-slate-200">
              {summary?.competition_name || submissionId}
            </span>{' '}
            against the official Digital Arts Cup rulebook (Stages 1, 2 &amp; 5 integrated).
            {run && (
              <span className="ml-2 font-mono text-slate-500">
                Run #{run.run_number}
                {run.iit_code ? ` · IIT ${run.iit_code} (${run.iit_code_status})` : ''}
                {run.event_code ? ` · ${run.event_code}` : ''}
              </span>
            )}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {summary?.pdf_report_ready && (
            <a
              href={getComplianceReportDownloadUrl(submissionId, 'pdf')}
              className="inline-flex items-center gap-1.5 rounded-md border border-emerald-500/50 bg-emerald-500/20 px-3 py-1.5 text-xs font-medium text-emerald-100 transition-colors hover:bg-emerald-500/30"
            >
              <Download className="h-3.5 w-3.5" aria-hidden="true" />
              Download PDF Report
            </a>
          )}
          {summary?.json_report_ready && (
            <a
              href={getComplianceReportDownloadUrl(submissionId, 'json')}
              className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-elevated px-3 py-1.5 text-xs font-medium text-slate-200 transition-colors hover:border-slate-600 hover:bg-slate-800"
            >
              <FileJson className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" />
              JSON Audit Report
            </a>
          )}
          <button
            type="button"
            disabled={isTriggering}
            onClick={() => void handleTriggerRerun()}
            className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-elevated px-3 py-1.5 text-xs font-medium text-slate-300 transition-colors hover:border-slate-600 hover:text-slate-100 disabled:opacity-50"
          >
            {isTriggering ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            ) : (
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            {hasRun ? 'Re-run Evaluation' : 'Run Compliance Evaluation'}
          </button>
        </div>
      </div>

      {/* Error / Partial Evidence Warnings */}
      {error && (
        <div className="mt-4 flex items-start gap-2 rounded-md border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-200">
          <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" aria-hidden="true" />
          <span>{error}</span>
        </div>
      )}

      {run?.partial_evidence_warning && (
        <div className="mt-4 flex items-start gap-2 rounded-md border border-amber-500/35 bg-amber-500/10 p-3 text-xs text-amber-100">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" aria-hidden="true" />
          <div>
            <p className="font-medium text-amber-200">Partial Evidence Notice</p>
            <p className="mt-0.5 text-amber-100/90">{run.partial_evidence_warning}</p>
          </div>
        </div>
      )}

      {/* Progress Bar when Running */}
      {!TERMINAL_STATES.has(currentStatus) && (
        <div className="mt-4 rounded-md border border-slate-800 bg-canvas/70 p-4">
          <div className="flex items-center justify-between text-xs">
            <span className="flex items-center gap-2 font-medium text-sky-300">
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              {progress?.current_operation || 'Evaluating compliance against competition rules...'}
            </span>
            <span className="font-mono text-slate-300">
              {Math.round(progress?.percentage_completion ?? 0)}%
            </span>
          </div>
          <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
            <div
              className="h-full rounded-full bg-sky-400 transition-all duration-300"
              style={{ width: `${Math.min(100, progress?.percentage_completion ?? 5)}%` }}
            />
          </div>
          <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
            {COMPLIANCE_STEPS.map((st) => {
              const stepState = progress?.steps?.[st.key] || 'pending';
              return (
                <div
                  key={st.key}
                  className="flex items-center gap-1.5 rounded border border-slate-800 bg-elevated/60 px-2.5 py-1.5 text-[11px]"
                >
                  {stepState === 'completed' ? (
                    <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" aria-hidden="true" />
                  ) : stepState === 'in_progress' ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin text-sky-400" aria-hidden="true" />
                  ) : (
                    <Clock className="h-3.5 w-3.5 text-slate-500" aria-hidden="true" />
                  )}
                  <span className="text-slate-300">{st.label}</span>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* Organizer Evidence Integration & Human Review Operations (Itch 7) */}
      <div className="mt-4">
        <SubmissionOrganizerEvidenceSection
          submissionId={submissionId}
          onComplianceRerunStarted={() => {
            setPollTick((n) => n + 1);
          }}
        />
      </div>

      {/* Overall Summary Reason & KPI Cards */}
      {counts && hasRun && (
        <>
          <div className="mt-4 rounded-md border border-slate-800 bg-elevated/50 px-4 py-3 text-xs text-slate-200">
            <p className="font-medium text-slate-100">{summary?.overall_status_reason}</p>
            {counts.methodology_note && (
              <p className="mt-1 text-[11px] text-slate-400">{counts.methodology_note}</p>
            )}
          </div>

          <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
            <div className="rounded-md border border-slate-800 bg-elevated/60 p-3">
              <p className="text-[11px] uppercase tracking-wider text-slate-400">Applicable</p>
              <p className="mt-1 font-mono text-xl font-semibold text-slate-100">
                {counts.total_applicable_rules}
              </p>
              <p className="mt-0.5 text-[11px] text-slate-500">
                {counts.not_applicable_rules} N/A · {counts.total_rules_in_competition} total
              </p>
            </div>
            <div className="rounded-md border border-emerald-500/25 bg-emerald-500/5 p-3">
              <p className="text-[11px] uppercase tracking-wider text-emerald-300/90">Compliant</p>
              <p className="mt-1 font-mono text-xl font-semibold text-emerald-300">
                {counts.compliant_rules}
              </p>
              <p className="mt-0.5 text-[11px] text-slate-500">Evidence-backed</p>
            </div>
            <div className="rounded-md border border-rose-500/35 bg-rose-500/10 p-3">
              <p className="text-[11px] uppercase tracking-wider text-rose-300">
                Confirmed Violations
              </p>
              <p className="mt-1 font-mono text-xl font-semibold text-rose-300">
                {counts.confirmed_violations}
              </p>
              <p className="mt-0.5 text-[11px] text-rose-300/75">Deterministic evidence</p>
            </div>
            <div className="rounded-md border border-amber-500/35 bg-amber-500/10 p-3">
              <p className="text-[11px] uppercase tracking-wider text-amber-300">
                Potential Violations
              </p>
              <p className="mt-1 font-mono text-xl font-semibold text-amber-200">
                {counts.potential_violations}
              </p>
              <p className="mt-0.5 text-[11px] text-amber-300/75">Unconfirmed · Review req.</p>
            </div>
            <div className="rounded-md border border-sky-500/30 bg-sky-500/5 p-3">
              <p className="text-[11px] uppercase tracking-wider text-sky-300">Manual Review</p>
              <p className="mt-1 font-mono text-xl font-semibold text-sky-300">
                {counts.manual_review_findings}
              </p>
              <p className="mt-0.5 text-[11px] text-slate-500">
                {counts.rules_requiring_human_review} total needing attention
              </p>
            </div>
            <div className="rounded-md border border-slate-700 bg-elevated/60 p-3">
              <p className="text-[11px] uppercase tracking-wider text-slate-400">
                Not Verifiable
              </p>
              <p className="mt-1 font-mono text-xl font-semibold text-slate-200">
                {counts.not_verifiable_rules}
              </p>
              <p className="mt-0.5 text-[11px] text-slate-500">Outside automation scope</p>
            </div>
          </div>
        </>
      )}

      {/* Manual Review & Potential Violation Action Panel */}
      {reviewQueue && reviewQueue.items.length > 0 && (
        <div className="mt-6 rounded-md border border-amber-500/30 bg-amber-500/5 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <ClipboardCheck className="h-4 w-4 text-amber-300" aria-hidden="true" />
              <h3 className="text-sm font-semibold text-slate-100">
                Human Review Queue ({reviewQueue.total} finding{reviewQueue.total === 1 ? '' : 's'})
              </h3>
            </div>
            <span className="text-[11px] text-amber-200/85">
              Potential violations &amp; AI indicators are NOT confirmed violations until verified by an evaluator.
            </span>
          </div>

          <div className="mt-3 grid grid-cols-1 gap-2 md:grid-cols-2">
            {reviewQueue.items.slice(0, 8).map((item) => {
              const badge = getRuleStatusBadge(item.compliance_status);
              const humanBadge = getHumanDecisionBadge(item.latest_review_decision);
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => void handleToggleRule(item.rule_id)}
                  className="flex flex-col items-start gap-1.5 rounded-md border border-slate-800 bg-surface/90 p-3 text-left transition-colors hover:border-sky-500/45"
                >
                  <div className="flex w-full flex-wrap items-center justify-between gap-1.5">
                    <span className="font-mono text-[11px] font-semibold text-sky-300">
                      {item.rule_id} · p.{item.rulebook_page}
                    </span>
                    <div className="flex flex-wrap gap-1">
                      <span
                        className={`rounded border px-1.5 py-0.5 text-[10px] ${badge.className}`}
                      >
                        {badge.label}
                      </span>
                      <span
                        className={`rounded border px-1.5 py-0.5 text-[10px] ${humanBadge.className}`}
                      >
                        {humanBadge.label}
                      </span>
                    </div>
                  </div>
                  <p className="text-xs font-medium text-slate-100">{item.rule_title}</p>
                  <p className="line-clamp-2 text-[11px] text-slate-400">
                    {item.manual_review_action || item.explanation}
                  </p>
                </button>
              );
            })}
          </div>
          {reviewQueue.total > 8 && (
            <p className="mt-2 text-[11px] text-slate-400">
              Showing top 8 items requiring attention. Enable “Human Review Only” filter in the table below to inspect all {reviewQueue.total} items.
            </p>
          )}
        </div>
      )}

      {/* Rule Evaluation Table + Filters */}
      {hasRun && (
        <div className="mt-6">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-center gap-2">
              <Filter className="h-4 w-4 text-sky-400" aria-hidden="true" />
              <h3 className="text-sm font-semibold text-slate-100">
                Rule-by-Rule Compliance Evaluation
              </h3>
              {rulesPage && (
                <span className="font-mono text-xs text-slate-400">
                  ({rulesPage.total} matching)
                </span>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => {
                  setSearchQuery(e.target.value);
                  setPageNum(1);
                }}
                placeholder="Search requirement / rule..."
                className="rounded border border-slate-700 bg-elevated px-2.5 py-1 text-xs text-slate-200 placeholder:text-slate-500 focus:border-sky-500 focus:outline-none"
              />
              <select
                aria-label="Filter by compliance status"
                value={statusFilter}
                onChange={(e) => {
                  setStatusFilter(e.target.value);
                  setPageNum(1);
                }}
                className="rounded border border-slate-700 bg-elevated px-2 py-1 text-xs text-slate-200"
              >
                <option value="">All Statuses</option>
                <option value="violation">Confirmed Violation</option>
                <option value="potential_violation">Potential Violation</option>
                <option value="manual_review">Manual Review</option>
                <option value="not_verifiable">Not Verifiable</option>
                <option value="compliant">Compliant</option>
                <option value="not_applicable">Not Applicable</option>
              </select>
              <select
                aria-label="Filter by rule category"
                value={categoryFilter}
                onChange={(e) => {
                  setCategoryFilter(e.target.value);
                  setPageNum(1);
                }}
                className="rounded border border-slate-700 bg-elevated px-2 py-1 text-xs text-slate-200"
              >
                <option value="">All Categories</option>
                {RULE_CATEGORIES.map((cat) => (
                  <option key={cat} value={cat}>
                    {cat.replace(/_/g, ' ')}
                  </option>
                ))}
              </select>
              <select
                aria-label="Filter by severity"
                value={severityFilter}
                onChange={(e) => {
                  setSeverityFilter(e.target.value);
                  setPageNum(1);
                }}
                className="rounded border border-slate-700 bg-elevated px-2 py-1 text-xs text-slate-200"
              >
                <option value="">All Severities</option>
                <option value="critical">Critical</option>
                <option value="high">High</option>
                <option value="medium">Medium</option>
                <option value="low">Low</option>
                <option value="info">Info</option>
              </select>
              <label className="inline-flex cursor-pointer items-center gap-1.5 rounded border border-slate-700 bg-elevated px-2.5 py-1 text-xs text-slate-200">
                <input
                  type="checkbox"
                  checked={reviewOnlyFilter}
                  onChange={(e) => {
                    setReviewOnlyFilter(e.target.checked);
                    setPageNum(1);
                  }}
                  className="rounded border-slate-600 bg-canvas text-sky-500"
                />
                Human Review Only
              </label>
            </div>
          </div>

          <div className="mt-3 overflow-x-auto rounded-md border border-slate-800">
            <table className="min-w-full divide-y divide-slate-800 text-left text-xs">
              <thead className="bg-elevated/80 text-[11px] uppercase tracking-wider text-slate-400">
                <tr>
                  <th className="px-3 py-2.5">Rule ID</th>
                  <th className="px-3 py-2.5">Rule Description</th>
                  <th className="px-3 py-2.5">Automated Status</th>
                  <th className="px-3 py-2.5">Evidence</th>
                  <th className="px-3 py-2.5">Rulebook Penalty</th>
                  <th className="px-3 py-2.5">Review Requirement</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/80 bg-canvas/50">
                {(rulesPage?.items || []).map((rule) => {
                  const isExpanded = expandedRuleId === rule.rule_id;
                  const detail = ruleDetailCache[rule.rule_id];
                  const statusBadge = getRuleStatusBadge(rule.compliance_status);
                  const humanBadge = getHumanDecisionBadge(rule.latest_review_decision);

                  return (
                    <Fragment key={rule.id}>
                      <tr
                        onClick={() => void handleToggleRule(rule.rule_id)}
                        className="cursor-pointer transition-colors hover:bg-elevated/50"
                      >
                        <td className="whitespace-nowrap px-3 py-2.5 align-top font-mono text-[11px] text-sky-300">
                          <div className="flex items-center gap-1.5">
                            {isExpanded ? (
                              <ChevronDown className="h-3.5 w-3.5 text-slate-400" />
                            ) : (
                              <ChevronRight className="h-3.5 w-3.5 text-slate-400" />
                            )}
                            <div>
                              <p>{rule.rule_id}</p>
                              <p className="text-[10px] text-slate-500">
                                Page {rule.rulebook_page} · {rule.rule_category.replace(/_/g, ' ')}
                              </p>
                            </div>
                          </div>
                        </td>
                        <td className="max-w-xs px-3 py-2.5 align-top">
                          <p className="font-medium text-slate-100">{rule.rule_title}</p>
                          <p className="mt-0.5 line-clamp-2 text-[11px] text-slate-400">
                            {rule.explanation}
                          </p>
                          {rule.is_ambiguous && (
                            <span className="mt-1 inline-flex items-center gap-1 rounded border border-amber-500/40 bg-amber-500/10 px-1.5 py-0.5 text-[10px] text-amber-200">
                              <HelpCircle className="h-2.5 w-2.5" />
                              Rulebook Ambiguity Preserved
                            </span>
                          )}
                        </td>
                        <td className="whitespace-nowrap px-3 py-2.5 align-top">
                          <span
                            className={`inline-flex rounded border px-2 py-0.5 text-[11px] ${statusBadge.className}`}
                          >
                            {statusBadge.label}
                          </span>
                          <p className="mt-1 font-mono text-[10px] uppercase text-slate-500">
                            Severity: {rule.severity}
                          </p>
                        </td>
                        <td className="whitespace-nowrap px-3 py-2.5 align-top text-[11px] text-slate-300">
                          <p>{rule.evidence_count} item(s)</p>
                          <p className="font-mono text-[10px] text-slate-500">
                            {rule.related_stages.join(', ') || 'rulebook'}
                          </p>
                          {(rule.used_organizer_evidence ||
                            rule.related_stages.includes('organizer_evidence')) && (
                            <span className="mt-1 inline-flex rounded border border-sky-500/45 bg-sky-500/15 px-1.5 py-0.5 font-mono text-[9px] uppercase text-sky-200">
                              Organizer Evidence
                            </span>
                          )}
                        </td>
                        <td className="max-w-[180px] px-3 py-2.5 align-top text-[11px]">
                          {rule.penalty ? (
                            <div>
                              <p className="font-medium text-amber-200">
                                {rule.penalty.penalty_name}
                              </p>
                              <p className="text-[10px] text-slate-400">
                                Rulebook p.{rule.penalty.penalty_page}
                              </p>
                            </div>
                          ) : (
                            <span className="text-slate-500">None specified</span>
                          )}
                        </td>
                        <td className="whitespace-nowrap px-3 py-2.5 align-top">
                          <div className="flex flex-col gap-1">
                            <span
                              className={`inline-flex w-fit items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] ${
                                rule.requires_human_review
                                  ? 'border-sky-500/40 bg-sky-500/10 text-sky-200'
                                  : 'border-slate-700 bg-slate-900 text-slate-400'
                              }`}
                            >
                              {rule.requires_human_review ? 'Human Review Needed' : 'Automated OK'}
                            </span>
                            <span
                              className={`inline-flex w-fit rounded border px-1.5 py-0.5 text-[10px] ${humanBadge.className}`}
                            >
                              {humanBadge.label}
                            </span>
                          </div>
                        </td>
                      </tr>

                      {isExpanded && (
                        <tr className="bg-elevated/40">
                          <td colSpan={6} className="px-4 py-4">
                            {loadingRuleId === rule.rule_id && !detail ? (
                              <div className="flex items-center gap-2 text-xs text-slate-400">
                                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                Loading traceable evidence and review history...
                              </div>
                            ) : (
                              <div className="space-y-4">
                                {/* Rulebook Wording & Provenance */}
                                <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
                                  <div className="rounded-md border border-slate-800 bg-canvas/70 p-3">
                                    <div className="flex items-center justify-between gap-2">
                                      <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-sky-300">
                                        <BookOpen className="h-3.5 w-3.5" />
                                        Official Rulebook Wording
                                      </span>
                                      <span className="rounded border border-sky-500/35 bg-sky-500/10 px-2 py-0.5 font-mono text-[10px] text-sky-200">
                                        Rulebook Page {rule.rulebook_page}
                                        {rule.rule_number ? ` · Rule ${rule.rule_number}` : ''}
                                      </span>
                                    </div>
                                    <blockquote className="mt-2 border-l-2 border-sky-500/40 pl-3 text-xs italic text-slate-200">
                                      “{rule.original_wording}”
                                    </blockquote>
                                    <p className="mt-2 text-[11px] text-slate-400">
                                      <strong className="text-slate-300">Interpretation:</strong>{' '}
                                      {rule.interpretation}
                                    </p>
                                    <p className="mt-1 text-[11px] text-slate-400">
                                      <strong className="text-slate-300">Applicability:</strong>{' '}
                                      {rule.applicability.replace(/_/g, ' ')} — {rule.applicability_reason}
                                    </p>
                                  </div>

                                  {/* Automated Decision & Ambiguity / Penalty */}
                                  <div className="space-y-2.5 rounded-md border border-slate-800 bg-canvas/70 p-3">
                                    <div className="flex items-center justify-between gap-2">
                                      <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-300">
                                        Immutable Automated Finding
                                      </span>
                                      <span
                                        className={`rounded border px-2 py-0.5 text-[11px] ${statusBadge.className}`}
                                      >
                                        {statusBadge.label}
                                      </span>
                                    </div>
                                    <p className="text-xs leading-relaxed text-slate-200">
                                      {rule.explanation}
                                    </p>
                                    {rule.is_ambiguous && rule.ambiguity_notes && (
                                      <div className="rounded border border-amber-500/35 bg-amber-500/10 p-2.5 text-[11px] text-amber-100">
                                        <p className="font-semibold text-amber-200">
                                          Documented Rulebook Ambiguity
                                        </p>
                                        <p className="mt-0.5">{rule.ambiguity_notes}</p>
                                        {rule.conflicting_rule_ids.length > 0 && (
                                          <p className="mt-1 font-mono text-[10px] text-amber-300">
                                            Conflicting rules: {rule.conflicting_rule_ids.join(', ')}
                                          </p>
                                        )}
                                      </div>
                                    )}
                                    {rule.penalty && (
                                      <div className="rounded border border-slate-700/80 bg-elevated/80 p-2.5 text-[11px]">
                                        <p className="font-semibold text-amber-200">
                                          Rulebook Penalty Reference · {rule.penalty.penalty_name} (Page{' '}
                                          {rule.penalty.penalty_page})
                                        </p>
                                        <p className="mt-1 italic text-slate-300">
                                          “{rule.penalty.penalty_wording}”
                                        </p>
                                        {typeof rule.penalty.details?.calculation_note === 'string' && (
                                          <p className="mt-1 text-slate-400">
                                            {rule.penalty.details.calculation_note}
                                          </p>
                                        )}
                                      </div>
                                    )}
                                  </div>
                                </div>

                                {/* Traceable Evidence List */}
                                <div className="rounded-md border border-slate-800 bg-canvas/70 p-3">
                                  <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-300">
                                    Supporting Evidence ({detail?.evidence.length ?? rule.evidence_count})
                                  </p>
                                  <div className="mt-2 space-y-2">
                                    {(detail?.evidence || []).map((ev) => (
                                      <div
                                        key={ev.id}
                                        className="flex flex-col gap-1.5 rounded border border-slate-800/90 bg-elevated/50 p-2.5 text-xs sm:flex-row sm:items-start sm:justify-between"
                                      >
                                        <div className="space-y-1">
                                          <div className="flex flex-wrap items-center gap-1.5">
                                            <span className="rounded border border-sky-500/35 bg-sky-500/10 px-1.5 py-0.5 font-mono text-[10px] uppercase text-sky-300">
                                              {ev.source_stage}
                                            </span>
                                            <span className="font-mono text-[10px] text-slate-400">
                                              {ev.evidence_type}
                                            </span>
                                            {ev.source_filename && (
                                              <span className="font-mono text-[11px] text-slate-200">
                                                · {ev.source_filename}
                                              </span>
                                            )}
                                            {ev.document_page !== null && (
                                              <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                                                Doc p.{ev.document_page}
                                              </span>
                                            )}
                                            {ev.video_timestamp_seconds !== null && (
                                              <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                                                t={ev.video_timestamp_seconds.toFixed(2)}s
                                              </span>
                                            )}
                                          </div>
                                          <p className="text-[11px] text-slate-300">
                                            {ev.evidence_description}
                                          </p>
                                        </div>
                                        {ev.source_file_id && (
                                          <button
                                            type="button"
                                            onClick={() => void handleInspectFile(ev.source_file_id!)}
                                            className="inline-flex shrink-0 items-center gap-1 rounded border border-slate-700 bg-surface px-2 py-1 text-[11px] text-sky-300 hover:border-sky-500/50 hover:text-sky-200"
                                          >
                                            {loadingFileId === ev.source_file_id ? (
                                              <Loader2 className="h-3 w-3 animate-spin" />
                                            ) : (
                                              <FileText className="h-3 w-3" />
                                            )}
                                            Inspect File Evidence
                                          </button>
                                        )}
                                      </div>
                                    ))}
                                  </div>
                                </div>

                                {/* Human Evaluator Review Workflow (Append-Only Audit Trail) */}
                                <div className="rounded-md border border-sky-500/30 bg-sky-500/5 p-3">
                                  <div className="flex flex-wrap items-center justify-between gap-2">
                                    <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-sky-200">
                                      <UserCheck className="h-3.5 w-3.5" />
                                      Human Evaluator Decision (Separate Append-Only Audit Trail)
                                    </span>
                                    <span className="text-[10px] text-slate-400">
                                      Automated finding is permanently preserved and never overwritten.
                                    </span>
                                  </div>

                                  <div className="mt-3 grid grid-cols-1 gap-3 lg:grid-cols-12">
                                    <div className="space-y-2 lg:col-span-5">
                                      <label className="block text-[11px] text-slate-300">
                                        Evaluator Decision
                                      </label>
                                      <select
                                        value={reviewDecisionInput}
                                        onChange={(e) =>
                                          setReviewDecisionInput(
                                            e.target.value as HumanReviewDecision,
                                          )
                                        }
                                        className="w-full rounded border border-slate-700 bg-elevated px-2.5 py-1.5 text-xs text-slate-100"
                                      >
                                        {HUMAN_DECISION_OPTIONS.map((opt) => (
                                          <option key={opt.value} value={opt.value}>
                                            {opt.label}
                                          </option>
                                        ))}
                                      </select>
                                      <textarea
                                        rows={2}
                                        value={reviewNoteInput}
                                        onChange={(e) => setReviewNoteInput(e.target.value)}
                                        placeholder="Record evaluator reasoning, evidence reviewed, or follow-up needed..."
                                        className="w-full rounded border border-slate-700 bg-elevated px-2.5 py-1.5 text-xs text-slate-100 placeholder:text-slate-500"
                                      />
                                      <button
                                        type="button"
                                        disabled={isSavingReview}
                                        onClick={() =>
                                          void handleSaveReview(
                                            rule.rule_id,
                                            (detail?.evidence || []).map((e) => e.id),
                                          )
                                        }
                                        className="inline-flex items-center gap-1.5 rounded-md border border-sky-500/50 bg-sky-500/20 px-3 py-1.5 text-xs font-medium text-sky-100 hover:bg-sky-500/30 disabled:opacity-50"
                                      >
                                        {isSavingReview ? (
                                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                        ) : (
                                          <ShieldCheck className="h-3.5 w-3.5" />
                                        )}
                                        Record Audit Decision
                                      </button>
                                      {reviewFeedback && (
                                        <p className="text-[11px] text-emerald-300">
                                          {reviewFeedback}
                                        </p>
                                      )}
                                    </div>

                                    <div className="lg:col-span-7">
                                      <p className="text-[11px] font-medium text-slate-300">
                                        Decision Audit History ({detail?.reviews.length ?? 0})
                                      </p>
                                      {!detail || detail.reviews.length === 0 ? (
                                        <p className="mt-1.5 text-[11px] text-slate-500">
                                          No human evaluator decisions recorded yet for this rule.
                                        </p>
                                      ) : (
                                        <ul className="mt-1.5 space-y-1.5">
                                          {detail.reviews.map((rev) => {
                                            const hBadge = getHumanDecisionBadge(
                                              rev.reviewer_decision,
                                            );
                                            return (
                                              <li
                                                key={rev.id}
                                                className="rounded border border-slate-800 bg-surface/80 p-2 text-[11px]"
                                              >
                                                <div className="flex flex-wrap items-center justify-between gap-1.5">
                                                  <span
                                                    className={`rounded border px-1.5 py-0.5 text-[10px] ${hBadge.className}`}
                                                  >
                                                    {hBadge.label}
                                                  </span>
                                                  <span className="font-mono text-[10px] text-slate-500">
                                                    {formatDateTime(rev.reviewed_at)} · Automated snapshot:{' '}
                                                    {rev.automated_status_snapshot}
                                                  </span>
                                                </div>
                                                {rev.reviewer_note && (
                                                  <p className="mt-1 text-slate-300">
                                                    {rev.reviewer_note}
                                                  </p>
                                                )}
                                              </li>
                                            );
                                          })}
                                        </ul>
                                      )}
                                    </div>
                                  </div>
                                </div>
                              </div>
                            )}
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
                {rulesPage && rulesPage.items.length === 0 && (
                  <tr>
                    <td colSpan={6} className="px-4 py-6 text-center text-xs text-slate-400">
                      No rules match the selected filters.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>

          {/* Pagination */}
          {rulesPage && rulesPage.total > rulesPage.page_size && (
            <div className="mt-3 flex items-center justify-between text-xs text-slate-400">
              <span>
                Page {rulesPage.page} of {Math.ceil(rulesPage.total / rulesPage.page_size)} (
                {rulesPage.total} rules)
              </span>
              <div className="flex gap-2">
                <button
                  type="button"
                  disabled={pageNum <= 1}
                  onClick={() => setPageNum((p) => Math.max(1, p - 1))}
                  className="rounded border border-slate-700 bg-elevated px-2.5 py-1 text-slate-200 disabled:opacity-40"
                >
                  Previous
                </button>
                <button
                  type="button"
                  disabled={pageNum * rulesPage.page_size >= rulesPage.total}
                  onClick={() => setPageNum((p) => p + 1)}
                  className="rounded border border-slate-700 bg-elevated px-2.5 py-1 text-slate-200 disabled:opacity-40"
                >
                  Next
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {/* Inline File Evidence Inspector Card */}
      {fileInspectError && (
        <div className="mt-4 rounded border border-amber-500/35 bg-amber-500/10 p-3 text-xs text-amber-200">
          {fileInspectError}
        </div>
      )}
      {inspectedFile && (
        <div className="mt-5 rounded-md border border-sky-500/40 bg-canvas/90 p-4">
          <div className="flex items-center justify-between gap-2 border-b border-slate-800 pb-2">
            <div>
              <p className="font-mono text-xs font-semibold text-sky-300">
                File Evidence Details · {inspectedFile.file_assessment.filename}
              </p>
              <p className="text-[11px] text-slate-400">
                Type: {inspectedFile.file_assessment.file_type} · Stage 5 Engine:{' '}
                {inspectedFile.file_assessment.engine_used} · Status:{' '}
                {inspectedFile.file_assessment.assessment_status}
                {inspectedFile.file_assessment.overall_score !== null
                  ? ` · AI Indicator: ${inspectedFile.file_assessment.overall_score.toFixed(1)}%`
                  : ''}
              </p>
            </div>
            <button
              type="button"
              onClick={() => setInspectedFile(null)}
              className="rounded border border-slate-700 px-2 py-1 text-[11px] text-slate-300 hover:bg-elevated"
            >
              Close
            </button>
          </div>
          {inspectedFile.file_assessment.red_flag && (
            <div className="mt-2.5 flex items-start gap-2 rounded border border-amber-500/50 bg-amber-500/10 p-2 text-[11px] text-amber-100">
              <AlertOctagon className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-300" />
              <span>
                {inspectedFile.file_assessment.red_flag_warning ||
                  'High AI-generation indicator (>70%). Not proof of AI generation; human review required.'}
              </span>
            </div>
          )}
          <div className="mt-3 space-y-1.5">
            {inspectedFile.evidence.map((e) => (
              <div
                key={e.id}
                className="rounded border border-slate-800 bg-elevated/50 px-2.5 py-2 text-[11px] text-slate-300"
              >
                <span className="font-mono text-sky-300">[{e.evidence_type}]</span>{' '}
                {e.evidence_description}
                {e.document_page !== null && (
                  <span className="ml-2 font-mono text-slate-400">(Page {e.document_page})</span>
                )}
                {e.video_timestamp_seconds !== null && (
                  <span className="ml-2 font-mono text-slate-400">
                    (Timestamp {e.video_timestamp_seconds.toFixed(2)}s)
                  </span>
                )}
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Mandatory Disclaimer Footer */}
      <div className="mt-6 flex flex-col gap-2 border-t border-slate-800/80 pt-3 text-[11px] text-slate-400 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-start gap-2">
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" aria-hidden="true" />
          <span>{summary?.mandatory_disclaimer}</span>
        </div>
        {run?.completed_at && (
          <span className="shrink-0 font-mono text-slate-500">
            Evaluated {formatDateTime(run.completed_at)}
          </span>
        )}
      </div>
    </section>
  );
}
