import {
  AlertTriangle,
  Award,
  BookOpen,
  Camera,
  Clock,
  Cpu,
  FileCheck2,
  FileCode2,
  FolderArchive,
  Layers,
  Scale,
  ShieldAlert,
  Users,
} from 'lucide-react';
import { useState } from 'react';

import type { CompetitionConfig, RuleStatus } from '../types/rules';
import { RuleStatusBadge } from './RuleStatusBadge';

interface CompetitionDetailsPanelProps {
  competition: CompetitionConfig | null;
  isLoading: boolean;
  error: string | null;
  onRetry?: () => void;
}

function PagePill({
  page,
  ruleNumber,
}: {
  page: number;
  ruleNumber?: string | null;
}) {
  return (
    <span className="inline-flex items-center gap-1 rounded border border-slate-700/80 bg-canvas px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
      <BookOpen className="h-2.5 w-2.5 text-slate-500" aria-hidden="true" />
      p.{page}
      {ruleNumber ? ` · #${ruleNumber}` : ''}
    </span>
  );
}

function formatPages(pages: number[]): string {
  if (pages.length === 0) return 'N/A';
  if (pages.length === 1) return `Page ${pages[0]}`;
  return `Pages ${pages[0]}–${pages[pages.length - 1]}`;
}

export function CompetitionDetailsPanel({
  competition,
  isLoading,
  error,
  onRetry,
}: CompetitionDetailsPanelProps) {
  const [statusFilter, setStatusFilter] = useState<RuleStatus | 'all'>('all');

  if (error) {
    return (
      <section className="rounded-lg border border-rose-500/30 bg-surface p-6">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-start gap-3">
            <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-rose-400" aria-hidden="true" />
            <div>
              <h2 className="text-sm font-semibold text-rose-200">
                Unable to load competition rulebook configuration
              </h2>
              <p className="mt-1 text-xs text-slate-400">{error}</p>
            </div>
          </div>
          {onRetry && (
            <button
              type="button"
              onClick={onRetry}
              className="rounded-md border border-slate-700 bg-elevated px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800"
            >
              Retry
            </button>
          )}
        </div>
      </section>
    );
  }

  if (isLoading || !competition) {
    return (
      <section className="rounded-lg border border-slate-800/90 bg-surface p-6">
        <div className="animate-pulse space-y-4">
          <div className="h-5 w-64 rounded bg-elevated" />
          <div className="h-4 w-full max-w-2xl rounded bg-elevated/70" />
          <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
            <div className="h-24 rounded bg-elevated/60" />
            <div className="h-24 rounded bg-elevated/60" />
            <div className="h-24 rounded bg-elevated/60" />
          </div>
        </div>
      </section>
    );
  }

  const contentRestrictionRules = competition.rules.filter(
    (r) =>
      r.category === 'content_restriction' ||
      r.category === 'software_hardware' ||
      r.category === 'plagiarism_and_integrity',
  );

  const filteredRules =
    statusFilter === 'all'
      ? competition.rules
      : competition.rules.filter((r) => r.status === statusFilter);

  const totalJudgingWeight = competition.judging_criteria.reduce(
    (acc, item) => acc + item.weight_percent,
    0,
  );

  return (
    <section
      aria-labelledby="competition-details-heading"
      className="space-y-6 rounded-lg border border-slate-800/90 bg-surface p-6 shadow-sm"
    >
      {/* 1. Event Overview Header */}
      <div className="border-b border-slate-800/80 pb-5">
        <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <span className="rounded border border-sky-500/30 bg-sky-500/10 px-2 py-0.5 font-mono text-xs font-semibold text-sky-300">
                {competition.short_code}
              </span>
              <span className="rounded border border-slate-700 bg-elevated px-2 py-0.5 font-mono text-xs text-slate-300">
                {competition.cup_points} Cup Points
              </span>
              <span className="rounded border border-slate-800 bg-canvas px-2 py-0.5 text-xs text-slate-400">
                {competition.event_type}
              </span>
              <span className="inline-flex items-center gap-1 rounded border border-slate-800 bg-canvas px-2 py-0.5 font-mono text-xs text-slate-400">
                <BookOpen className="h-3 w-3 text-sky-400" aria-hidden="true" />
                Rulebook {formatPages(competition.source.pages)}
              </span>
            </div>
            <h2
              id="competition-details-heading"
              className="mt-2.5 text-xl font-semibold tracking-tight text-slate-100"
            >
              {competition.display_name} — Official Rulebook Profile
            </h2>
            <p className="mt-1.5 max-w-3xl text-sm leading-relaxed text-slate-400">
              {competition.description}
            </p>
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-2">
            <span className="rounded-md border border-slate-800 bg-canvas px-2.5 py-1 font-mono text-xs text-slate-300">
              {competition.rules.length} Encoded Rules
            </span>
            {competition.ambiguities.length > 0 && (
              <span className="inline-flex items-center gap-1.5 rounded-md border border-amber-500/40 bg-amber-500/10 px-2.5 py-1 font-mono text-xs text-amber-300">
                <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" />
                {competition.ambiguities.length} Ambiguit
                {competition.ambiguities.length === 1 ? 'y' : 'ies'} Flagged
              </span>
            )}
          </div>
        </div>

        {/* Rule Status Legend */}
        <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-slate-800/70 pt-3">
          <span className="text-[11px] font-medium uppercase tracking-wider text-slate-500">
            Status Key:
          </span>
          <RuleStatusBadge status="allowed" compact />
          <RuleStatusBadge status="prohibited" compact />
          <RuleStatusBadge status="conditional" compact />
          <RuleStatusBadge status="unspecified" compact />
          <RuleStatusBadge status="ambiguous" compact />
          <RuleStatusBadge status="requires_manual_review" compact />
        </div>
      </div>

      {/* Unresolved Ambiguities Warning Banner (Always Prominent When Present) */}
      {competition.ambiguities.length > 0 && (
        <div className="rounded-lg border border-amber-500/35 bg-amber-500/5 p-4">
          <div className="flex items-center gap-2">
            <AlertTriangle className="h-4 w-4 shrink-0 text-amber-400" aria-hidden="true" />
            <h3 className="text-sm font-semibold text-amber-200">
              Rulebook Ambiguities &amp; Manual Review Warnings ({competition.ambiguities.length})
            </h3>
          </div>
          <p className="mt-1 text-xs text-amber-200/80">
            Contradictions, overlapping penalty bounds, and unspecified clauses from the official PDF
            are preserved verbatim below rather than silently resolved.
          </p>
          <div className="mt-3 space-y-3">
            {competition.ambiguities.map((amb) => (
              <div
                key={amb.ambiguity_id}
                className="rounded-md border border-amber-500/25 bg-canvas/80 p-3.5"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <RuleStatusBadge status={amb.status} compact />
                    <span className="text-xs font-semibold text-amber-100">{amb.title}</span>
                  </div>
                  <span className="font-mono text-[11px] text-amber-300/80">
                    {formatPages(amb.pages)}
                  </span>
                </div>
                <p className="mt-2 text-xs leading-relaxed text-slate-300">
                  {amb.description}
                </p>
                <div className="mt-2.5 space-y-1">
                  {amb.original_excerpts.map((excerpt, idx) => (
                    <blockquote
                      key={idx}
                      className="border-l-2 border-amber-500/40 pl-2.5 font-mono text-[11px] text-slate-400"
                    >
                      &ldquo;{excerpt}&rdquo;
                    </blockquote>
                  ))}
                </div>
                <p className="mt-2.5 text-[11px] text-amber-300/90">
                  <span className="font-semibold">Manual review:</span>{' '}
                  {amb.recommended_manual_review_action}
                </p>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* 2. Team, Participant & Timing Information */}
      <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
        <div className="rounded-md border border-slate-800 bg-canvas/70 p-4">
          <div className="flex items-center justify-between gap-2">
            <span className="flex items-center gap-1.5 text-xs font-medium uppercase tracking-wider text-slate-400">
              <Users className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" />
              Teams &amp; Participants
            </span>
            <PagePill
              page={competition.team_constraints.provenance.page}
              ruleNumber={competition.team_constraints.provenance.rule_number}
            />
          </div>
          <dl className="mt-3 space-y-2 text-xs">
            <div>
              <dt className="text-slate-500">Teams per IIT</dt>
              <dd className="mt-0.5 font-medium text-slate-100">
                {competition.team_constraints.teams_per_iit_display}
              </dd>
            </div>
            <div>
              <dt className="text-slate-500">Participants per Team</dt>
              <dd className="mt-0.5 font-medium text-slate-100">
                {competition.team_constraints.participants_display}
              </dd>
            </div>
          </dl>
        </div>

        <div className="rounded-md border border-slate-800 bg-canvas/70 p-4">
          <div className="flex items-center justify-between gap-2">
            <span className="flex items-center gap-1.5 text-xs font-medium uppercase tracking-wider text-slate-400">
              <Clock className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" />
              Duration &amp; Deadlines
            </span>
            <PagePill
              page={competition.timing.provenance.page}
              ruleNumber={competition.timing.provenance.rule_number}
            />
          </div>
          <dl className="mt-3 space-y-2 text-xs">
            <div>
              <dt className="text-slate-500">Duration</dt>
              <dd className="mt-0.5 font-medium text-slate-100">
                {competition.timing.duration_display}
              </dd>
            </div>
            <div>
              <dt className="text-slate-500">Submission Deadline</dt>
              <dd className="mt-0.5 flex flex-wrap items-center gap-1.5 font-medium text-slate-100">
                {competition.timing.submission_deadline ? (
                  <span>{competition.timing.submission_deadline}</span>
                ) : (
                  <RuleStatusBadge status={competition.timing.submission_deadline_status} compact />
                )}
              </dd>
            </div>
            {competition.timing.theme_disclosure && (
              <div>
                <dt className="text-slate-500">Theme / Prompt Disclosure</dt>
                <dd className="mt-0.5 text-slate-300">{competition.timing.theme_disclosure}</dd>
              </div>
            )}
          </dl>
        </div>

        <div className="rounded-md border border-slate-800 bg-canvas/70 p-4">
          <div className="flex items-center justify-between gap-2">
            <span className="flex items-center gap-1.5 text-xs font-medium uppercase tracking-wider text-slate-400">
              <BookOpen className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" />
              Source Provenance
            </span>
            <span className="font-mono text-[10px] text-slate-500">
              {formatPages(competition.source.pages)}
            </span>
          </div>
          <dl className="mt-3 space-y-2 text-xs">
            <div>
              <dt className="text-slate-500">Authoritative Document</dt>
              <dd className="mt-0.5 font-medium text-slate-200">
                {competition.source.document_title}
              </dd>
            </div>
            <div>
              <dt className="text-slate-500">Venue &amp; Dates</dt>
              <dd className="mt-0.5 text-slate-300">
                {competition.source.venue} · {competition.source.event_dates}
              </dd>
            </div>
            <div>
              <dt className="text-slate-500">Submission Channel</dt>
              <dd className="mt-0.5 text-slate-300">
                {competition.timing.submission_channel || 'Unspecified'}
              </dd>
            </div>
          </dl>
        </div>
      </div>

      {/* Optional Project Categories (Design Marathon) */}
      {competition.project_categories.length > 0 && (
        <div className="rounded-md border border-slate-800 bg-canvas/70 p-4">
          <div className="flex items-center justify-between gap-2">
            <h3 className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-300">
              <Layers className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" />
              Possible Project Categories ({competition.project_categories.length})
            </h3>
            <PagePill page={10} ruleNumber="3" />
          </div>
          <div className="mt-3 flex flex-wrap gap-2">
            {competition.project_categories.map((cat) => (
              <span
                key={cat}
                className="rounded-md border border-slate-700/80 bg-elevated px-2.5 py-1 text-xs text-slate-200"
              >
                {cat}
              </span>
            ))}
          </div>
        </div>
      )}

      {/* 3. Submission Requirements & 4. Permitted File Formats */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        {/* Submission Deliverables */}
        <div className="rounded-md border border-slate-800 bg-canvas/70 p-4 lg:col-span-7">
          <div className="flex items-center justify-between gap-2 border-b border-slate-800/80 pb-3">
            <h3 className="flex items-center gap-2 text-sm font-semibold text-slate-100">
              <FileCheck2 className="h-4 w-4 text-sky-400" aria-hidden="true" />
              Submission Requirements
            </h3>
            <span className="font-mono text-xs text-slate-500">
              {competition.file_formats.deliverables.length} deliverables
            </span>
          </div>

          <div className="mt-3 space-y-2.5">
            {competition.file_formats.deliverables.map((item) => (
              <div
                key={item.deliverable_id}
                className="rounded-md border border-slate-800/90 bg-surface/80 p-3"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-xs font-semibold text-slate-100">{item.name}</span>
                    <span
                      className={`rounded px-1.5 py-0.5 font-mono text-[10px] ${
                        item.required
                          ? 'bg-sky-500/15 text-sky-300'
                          : 'bg-slate-800 text-slate-400'
                      }`}
                    >
                      {item.required ? 'Required' : 'Optional / Conditional'}
                    </span>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <RuleStatusBadge status={item.extension_status} compact />
                    <PagePill
                      page={item.provenance.page}
                      ruleNumber={item.provenance.rule_number}
                    />
                  </div>
                </div>
                <p className="mt-1.5 text-xs text-slate-400">{item.description}</p>
                <div className="mt-2 flex flex-wrap items-center gap-2 text-[11px]">
                  {item.permitted_extensions.length > 0 ? (
                    item.permitted_extensions.map((ext) => (
                      <code
                        key={ext}
                        className="rounded border border-emerald-500/30 bg-emerald-500/10 px-1.5 py-0.5 font-mono text-emerald-300"
                      >
                        {ext}
                      </code>
                    ))
                  ) : (
                    <span className="font-mono text-slate-500">
                      Format: unspecified in rulebook
                    </span>
                  )}
                  {item.extension_notes && (
                    <span className="text-slate-500">· {item.extension_notes}</span>
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>

        {/* Permitted File Formats & Naming Extension Point */}
        <div className="space-y-4 lg:col-span-5">
          <div className="rounded-md border border-slate-800 bg-canvas/70 p-4">
            <div className="flex items-center justify-between gap-2 border-b border-slate-800/80 pb-3">
              <h3 className="flex items-center gap-2 text-sm font-semibold text-slate-100">
                <FileCode2 className="h-4 w-4 text-sky-400" aria-hidden="true" />
                Permitted File Formats
              </h3>
              {competition.file_formats.archive_required && (
                <span className="inline-flex items-center gap-1 rounded border border-sky-500/30 bg-sky-500/10 px-2 py-0.5 font-mono text-[11px] text-sky-300">
                  <FolderArchive className="h-3 w-3" aria-hidden="true" />
                  {competition.file_formats.archive_format ?? '.zip'} Required
                </span>
              )}
            </div>

            <div className="mt-3 space-y-3 text-xs">
              <div>
                <p className="font-medium text-emerald-300">Explicitly Permitted Extensions</p>
                <div className="mt-1.5 flex flex-wrap gap-1.5">
                  {competition.file_formats.explicitly_permitted_extensions.length > 0 ? (
                    competition.file_formats.explicitly_permitted_extensions.map((ext) => (
                      <code
                        key={ext}
                        className="rounded border border-emerald-500/35 bg-emerald-500/10 px-2 py-0.5 font-mono text-emerald-300"
                      >
                        {ext}
                      </code>
                    ))
                  ) : (
                    <RuleStatusBadge status="unspecified" compact />
                  )}
                </div>
              </div>

              <div>
                <p className="font-medium text-rose-300">Explicitly Prohibited Extensions / Types</p>
                <div className="mt-1.5 flex flex-wrap gap-1.5">
                  {competition.file_formats.explicitly_prohibited_extensions.map((ext) => (
                    <code
                      key={ext}
                      className="rounded border border-rose-500/35 bg-rose-500/10 px-2 py-0.5 font-mono text-rose-300"
                    >
                      {ext}
                    </code>
                  ))}
                  {competition.file_formats.prohibited_content_types.map((item) => (
                    <span
                      key={item}
                      className="rounded border border-rose-500/30 bg-rose-500/10 px-2 py-0.5 text-[11px] text-rose-200"
                    >
                      {item}
                    </span>
                  ))}
                </div>
              </div>

              <div className="rounded border border-dashed border-slate-700 bg-surface/60 p-2.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium text-slate-300">Unspecified Extensions Policy</span>
                  <RuleStatusBadge
                    status={competition.file_formats.unspecified_extensions_policy}
                    compact
                  />
                </div>
                <p className="mt-1.5 text-[11px] leading-relaxed text-slate-400">
                  {competition.file_formats.notes}
                </p>
              </div>
            </div>
          </div>

          {/* File Naming Conventions Extension Point */}
          <div className="rounded-md border border-slate-800 bg-canvas/70 p-4">
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-300">
                File Naming Conventions
              </h3>
              <RuleStatusBadge status={competition.naming_conventions.status} compact />
            </div>
            <p className="mt-2 text-xs leading-relaxed text-slate-400">
              {competition.naming_conventions.notes}
            </p>
          </div>
        </div>
      </div>

      {/* 5. Content Restrictions, 6. External Asset Policies, 7. AI Policy, 8. Screenshots */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        {/* 6. External Asset Policy */}
        <div
          className={`rounded-md border p-4 ${
            competition.external_assets.ambiguity_flag
              ? 'border-amber-500/40 bg-amber-500/5'
              : 'border-slate-800 bg-canvas/70'
          }`}
        >
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800/80 pb-3">
            <h3 className="flex items-center gap-2 text-sm font-semibold text-slate-100">
              <ShieldAlert className="h-4 w-4 text-sky-400" aria-hidden="true" />
              External Asset Policy
            </h3>
            <RuleStatusBadge status={competition.external_assets.status} />
          </div>

          <p className="mt-3 text-xs leading-relaxed text-slate-300">
            {competition.external_assets.summary}
          </p>

          {competition.external_assets.ambiguity_flag &&
            competition.external_assets.ambiguity_notes && (
              <div className="mt-3 flex items-start gap-2 rounded border border-amber-500/35 bg-amber-500/10 p-2.5 text-xs text-amber-200">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-400" />
                <span>{competition.external_assets.ambiguity_notes}</span>
              </div>
            )}

          <div className="mt-3 space-y-2.5 text-xs">
            {competition.external_assets.allowed_assets.length > 0 && (
              <div>
                <p className="font-medium text-emerald-300">Allowed</p>
                <ul className="mt-1 list-disc space-y-0.5 pl-4 text-slate-300">
                  {competition.external_assets.allowed_assets.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              </div>
            )}
            {competition.external_assets.conditional_assets.length > 0 && (
              <div>
                <p className="font-medium text-sky-300">Conditional</p>
                <ul className="mt-1 list-disc space-y-0.5 pl-4 text-slate-300">
                  {competition.external_assets.conditional_assets.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              </div>
            )}
            {competition.external_assets.prohibited_assets.length > 0 && (
              <div>
                <p className="font-medium text-rose-300">Prohibited / Restricted</p>
                <ul className="mt-1 list-disc space-y-0.5 pl-4 text-slate-300">
                  {competition.external_assets.prohibited_assets.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              </div>
            )}

            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-800/70 pt-2.5">
              <span className="text-slate-400">Internet Inspiration</span>
              <RuleStatusBadge
                status={competition.external_assets.internet_inspiration_status}
                compact
              />
            </div>
          </div>
        </div>

        {/* 7. AI-Generation Policy & 8. Screenshot Requirements */}
        <div className="space-y-4">
          {/* AI Policy */}
          <div className="rounded-md border border-rose-500/30 bg-rose-500/5 p-4">
            <div className="flex items-center justify-between gap-2">
              <h3 className="flex items-center gap-2 text-sm font-semibold text-slate-100">
                <Cpu className="h-4 w-4 text-rose-400" aria-hidden="true" />
                AI-Generation Policy
              </h3>
              <RuleStatusBadge status={competition.ai_policy.status} />
            </div>
            <p className="mt-2.5 text-xs leading-relaxed text-slate-200">
              {competition.ai_policy.summary}
            </p>
          </div>

          {/* Screenshot Requirements */}
          <div
            className={`rounded-md border p-4 ${
              competition.screenshot_requirements.ambiguity_flag
                ? 'border-amber-500/35 bg-canvas/80'
                : 'border-slate-800 bg-canvas/70'
            }`}
          >
            <div className="flex items-center justify-between gap-2 border-b border-slate-800/80 pb-2.5">
              <h3 className="flex items-center gap-2 text-sm font-semibold text-slate-100">
                <Camera className="h-4 w-4 text-sky-400" aria-hidden="true" />
                Screenshot Requirements
              </h3>
              <RuleStatusBadge
                status={
                  competition.screenshot_requirements.ambiguity_flag
                    ? 'ambiguous'
                    : 'conditional'
                }
                compact
              />
            </div>

            <dl className="mt-3 grid grid-cols-1 gap-2.5 text-xs sm:grid-cols-2">
              <div className="sm:col-span-2">
                <dt className="text-slate-500">Cadence</dt>
                <dd className="mt-0.5 font-medium text-slate-200">
                  {competition.screenshot_requirements.cadence}
                </dd>
              </div>
              {competition.screenshot_requirements.minimum_count !== null && (
                <div>
                  <dt className="text-slate-500">Minimum Count</dt>
                  <dd className="mt-0.5 font-mono text-slate-200">
                    {competition.screenshot_requirements.minimum_count} screenshots
                  </dd>
                </div>
              )}
              {competition.screenshot_requirements.capture_window_minutes !== null && (
                <div>
                  <dt className="text-slate-500">Capture / Submit Window</dt>
                  <dd className="mt-0.5 font-mono text-slate-200">
                    &le;{competition.screenshot_requirements.capture_window_minutes}m capture / &le;
                    {competition.screenshot_requirements.submission_window_minutes}m submit
                  </dd>
                </div>
              )}
              {competition.screenshot_requirements.daily_form_open_minutes !== null && (
                <div>
                  <dt className="text-slate-500">Daily Google Form Window</dt>
                  <dd className="mt-0.5 font-mono text-slate-200">
                    {competition.screenshot_requirements.daily_form_open_minutes} mins/day
                  </dd>
                </div>
              )}
              {competition.screenshot_requirements.submission_channel && (
                <div className="sm:col-span-2">
                  <dt className="text-slate-500">Channel</dt>
                  <dd className="mt-0.5 text-slate-300">
                    {competition.screenshot_requirements.submission_channel}
                  </dd>
                </div>
              )}
            </dl>

            {competition.screenshot_requirements.ambiguity_flag &&
              competition.screenshot_requirements.ambiguity_notes && (
                <div className="mt-3 flex items-start gap-2 rounded border border-amber-500/35 bg-amber-500/10 p-2.5 text-[11px] text-amber-200">
                  <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-400" />
                  <span>{competition.screenshot_requirements.ambiguity_notes}</span>
                </div>
              )}
          </div>
        </div>
      </div>

      {/* 5. Content Restrictions, Hardware/Software & Plagiarism Rules */}
      <div className="rounded-md border border-slate-800 bg-canvas/70 p-4">
        <div className="flex items-center justify-between gap-2 border-b border-slate-800/80 pb-3">
          <h3 className="text-sm font-semibold text-slate-100">
            Content Restrictions, Software/Hardware &amp; Integrity Rules
          </h3>
          <span className="font-mono text-xs text-slate-500">
            {contentRestrictionRules.length} rules
          </span>
        </div>
        <div className="mt-3 grid grid-cols-1 gap-3 md:grid-cols-2">
          {contentRestrictionRules.map((rule) => (
            <div
              key={rule.rule_id}
              className="rounded-md border border-slate-800 bg-surface/80 p-3"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-xs font-semibold text-slate-100">{rule.title}</span>
                <div className="flex items-center gap-1.5">
                  <RuleStatusBadge status={rule.status} compact />
                  <PagePill
                    page={rule.provenance.page}
                    ruleNumber={rule.provenance.rule_number}
                  />
                </div>
              </div>
              <p className="mt-1.5 text-xs leading-relaxed text-slate-400">{rule.summary}</p>
            </div>
          ))}
        </div>
      </div>

      {/* 9. Penalties & 10. Judging Criteria */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        {/* Penalties */}
        <div className="rounded-md border border-slate-800 bg-canvas/70 p-4 lg:col-span-7">
          <div className="flex items-center justify-between gap-2 border-b border-slate-800/80 pb-3">
            <h3 className="flex items-center gap-2 text-sm font-semibold text-slate-100">
              <Scale className="h-4 w-4 text-sky-400" aria-hidden="true" />
              Penalties &amp; Disqualification Schedules
            </h3>
            <span className="font-mono text-xs text-slate-500">
              {competition.penalties.length} schedules
            </span>
          </div>

          <div className="mt-3 space-y-3">
            {competition.penalties.map((penalty) => (
              <div
                key={penalty.penalty_id}
                className={`rounded-md border p-3 ${
                  penalty.ambiguity_flag
                    ? 'border-amber-500/35 bg-amber-500/5'
                    : 'border-slate-800 bg-surface/80'
                }`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-xs font-semibold text-slate-100">{penalty.name}</span>
                  <div className="flex items-center gap-1.5">
                    <RuleStatusBadge status={penalty.status} compact />
                    <PagePill
                      page={penalty.provenance.page}
                      ruleNumber={penalty.provenance.rule_number}
                    />
                  </div>
                </div>

                {penalty.ambiguity_flag && penalty.ambiguity_notes && (
                  <p className="mt-2 flex items-start gap-1.5 text-[11px] text-amber-300">
                    <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" aria-hidden="true" />
                    <span>{penalty.ambiguity_notes}</span>
                  </p>
                )}

                <ul className="mt-2.5 divide-y divide-slate-800/70 rounded border border-slate-800/80 bg-canvas/70 text-xs">
                  {penalty.tiers.map((tier, idx) => (
                    <li
                      key={`${penalty.penalty_id}-${idx}`}
                      className="flex flex-wrap items-center justify-between gap-2 px-3 py-2"
                    >
                      <div>
                        <span className="text-slate-200">{tier.label}</span>
                        {tier.notes && (
                          <p className="text-[11px] text-slate-500">{tier.notes}</p>
                        )}
                      </div>
                      <span
                        className={`font-mono text-xs font-medium ${
                          tier.action === 'disqualification' ||
                          tier.action === 'submission_rejected'
                            ? 'text-rose-300'
                            : tier.action === 'progressive_continuation'
                              ? 'text-amber-300'
                              : 'text-sky-300'
                        }`}
                      >
                        {tier.points_deducted !== null
                          ? `-${tier.points_deducted} pts`
                          : tier.action === 'submission_rejected'
                            ? 'Not Accepted'
                            : tier.action === 'disqualification'
                              ? 'Disqualification'
                              : 'Progressive'}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
        </div>

        {/* Judging Criteria */}
        <div className="rounded-md border border-slate-800 bg-canvas/70 p-4 lg:col-span-5">
          <div className="flex items-center justify-between gap-2 border-b border-slate-800/80 pb-3">
            <h3 className="flex items-center gap-2 text-sm font-semibold text-slate-100">
              <Award className="h-4 w-4 text-sky-400" aria-hidden="true" />
              Judging Criteria
            </h3>
            <span className="rounded border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 font-mono text-xs text-emerald-300">
              Total: {totalJudgingWeight}%
            </span>
          </div>

          <div className="mt-4 space-y-4">
            {competition.judging_criteria.map((criterion) => (
              <div key={criterion.name} className="space-y-1.5">
                <div className="flex items-baseline justify-between gap-2">
                  <div>
                    <p className="text-xs font-semibold text-slate-100">{criterion.name}</p>
                    {criterion.description && (
                      <p className="text-[11px] text-slate-400">{criterion.description}</p>
                    )}
                  </div>
                  <div className="flex items-center gap-2">
                    <PagePill page={criterion.provenance.page} />
                    <span className="font-mono text-sm font-semibold text-sky-300">
                      {criterion.weight_percent}%
                    </span>
                  </div>
                </div>
                <div className="h-2 w-full overflow-hidden rounded-full bg-slate-800">
                  <div
                    className="h-full rounded-full bg-sky-500/80 transition-all"
                    style={{ width: `${criterion.weight_percent}%` }}
                  />
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* Complete Rulebook Provenance Registry (Filterable) */}
      <div className="rounded-md border border-slate-800 bg-canvas/70 p-4">
        <div className="flex flex-col gap-3 border-b border-slate-800/80 pb-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h3 className="text-sm font-semibold text-slate-100">
              Complete Addressable Rules &amp; Source Provenance ({filteredRules.length}/
              {competition.rules.length})
            </h3>
            <p className="mt-0.5 text-xs text-slate-400">
              Every encoded rule includes its stable rule ID, status, verbatim PDF quote, and page reference.
            </p>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {(
              [
                'all',
                'allowed',
                'prohibited',
                'conditional',
                'unspecified',
                'ambiguous',
              ] as const
            ).map((filterOption) => (
              <button
                key={filterOption}
                type="button"
                onClick={() => setStatusFilter(filterOption)}
                className={`rounded-md border px-2 py-1 text-[11px] font-medium capitalize transition-colors ${
                  statusFilter === filterOption
                    ? 'border-sky-500/60 bg-sky-500/15 text-sky-200'
                    : 'border-slate-800 bg-surface text-slate-400 hover:border-slate-700 hover:text-slate-200'
                }`}
              >
                {filterOption}
              </button>
            ))}
          </div>
        </div>

        <div className="mt-3 space-y-2.5">
          {filteredRules.map((rule) => (
            <div
              key={rule.rule_id}
              className={`rounded-md border p-3 ${
                rule.ambiguity_flag
                  ? 'border-amber-500/35 bg-amber-500/5'
                  : 'border-slate-800 bg-surface/80'
              }`}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <code className="font-mono text-[11px] text-sky-400">{rule.rule_id}</code>
                  <span className="text-xs font-semibold text-slate-100">{rule.title}</span>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  <RuleStatusBadge status={rule.status} compact />
                  <span className="rounded border border-slate-800 bg-canvas px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
                    {rule.provenance.interpretation_type}
                  </span>
                  <PagePill
                    page={rule.provenance.page}
                    ruleNumber={rule.provenance.rule_number}
                  />
                </div>
              </div>
              <p className="mt-1.5 text-xs text-slate-300">{rule.summary}</p>
              {rule.ambiguity_flag && rule.ambiguity_reason && (
                <p className="mt-2 flex items-start gap-1.5 text-[11px] text-amber-300">
                  <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" aria-hidden="true" />
                  <span>{rule.ambiguity_reason}</span>
                </p>
              )}
              <blockquote className="mt-2 border-l-2 border-slate-700 pl-2.5 font-mono text-[11px] text-slate-400">
                &ldquo;{rule.provenance.original_text}&rdquo;
              </blockquote>
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}
