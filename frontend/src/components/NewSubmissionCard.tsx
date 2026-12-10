import {
  AlertTriangle,
  BookOpen,
  FolderArchive,
  Lock,
  Play,
  RefreshCw,
  UploadCloud,
} from 'lucide-react';

import type { CompetitionsHookResult } from '../hooks/useCompetitions';
import { StatusBadge } from './StatusBadge';

interface NewSubmissionCardProps {
  competitionsState: CompetitionsHookResult;
}

export function NewSubmissionCard({ competitionsState }: NewSubmissionCardProps) {
  const {
    competitions,
    selectedCompetitionId,
    setSelectedCompetitionId,
    isLoadingList,
    listError,
    reload,
  } = competitionsState;

  const selectedCompetition =
    competitions.find((comp) => comp.competition_id === selectedCompetitionId) ??
    competitions[0] ??
    null;

  return (
    <section
      aria-labelledby="new-submission-heading"
      className="rounded-lg border border-slate-800/90 bg-surface p-6 shadow-sm"
    >
      <div className="flex flex-col gap-2 border-b border-slate-800/80 pb-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h2
            id="new-submission-heading"
            className="text-base font-semibold text-slate-100"
          >
            New Submission Audit
          </h2>
          <p className="mt-1 text-sm text-slate-400">
            Select a Digital Arts Cup event loaded from the centralized rules engine and inspect its
            official rulebook profile below.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <StatusBadge tone="healthy" label="Rules Engine Active" />
          <StatusBadge tone="development" label="Upload Workflow Pending" />
        </div>
      </div>

      <div className="mt-5 grid grid-cols-1 gap-5 lg:grid-cols-12">
        <div className="space-y-4 lg:col-span-5">
          <div>
            <div className="flex items-center justify-between gap-2">
              <label
                htmlFor="competition-select"
                className="block text-xs font-medium uppercase tracking-wider text-slate-400"
              >
                Competition
              </label>
              <button
                type="button"
                onClick={reload}
                title="Reload competitions from backend rules registry"
                className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[11px] text-slate-400 hover:bg-elevated hover:text-slate-200"
              >
                <RefreshCw
                  className={`h-3 w-3 ${isLoadingList ? 'animate-spin' : ''}`}
                  aria-hidden="true"
                />
                Sync
              </button>
            </div>

            {listError ? (
              <div className="mt-2 rounded-md border border-rose-500/35 bg-rose-500/10 p-3 text-xs text-rose-200">
                <p className="font-medium">Failed to load backend competition registry</p>
                <p className="mt-1 text-rose-300/80">{listError}</p>
              </div>
            ) : (
              <select
                id="competition-select"
                value={selectedCompetitionId}
                disabled={isLoadingList || competitions.length === 0}
                onChange={(event) => setSelectedCompetitionId(event.target.value)}
                className="mt-2 block w-full rounded-md border border-slate-700 bg-elevated px-3 py-2.5 text-sm text-slate-100 focus:border-sky-500 focus:outline-none focus:ring-1 focus:ring-sky-500 disabled:opacity-60"
              >
                {isLoadingList && competitions.length === 0 && (
                  <option value="">Loading competitions from /api/v1/competitions...</option>
                )}
                {competitions.map((competition) => (
                  <option
                    key={competition.competition_id}
                    value={competition.competition_id}
                  >
                    {competition.display_name} ({competition.short_code})
                  </option>
                ))}
              </select>
            )}
          </div>

          {selectedCompetition && (
            <div className="rounded-md border border-slate-800 bg-canvas/70 p-4">
              <div className="flex items-center justify-between gap-2">
                <span className="font-mono text-xs font-semibold text-sky-400">
                  {selectedCompetition.short_code} · {selectedCompetition.cup_points} pts
                </span>
                <span className="text-xs text-slate-400">
                  {selectedCompetition.event_type}
                </span>
              </div>
              <p className="mt-2 text-sm font-medium text-slate-200">
                {selectedCompetition.display_name}
              </p>
              <p className="mt-1 text-xs leading-relaxed text-slate-400">
                {selectedCompetition.description}
              </p>
              <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-slate-800/80 pt-2.5 font-mono text-[11px] text-slate-400">
                <span className="inline-flex items-center gap-1">
                  <BookOpen className="h-3 w-3 text-sky-400" aria-hidden="true" />
                  Pages{' '}
                  {selectedCompetition.rulebook_pages.length > 1
                    ? `${selectedCompetition.rulebook_pages[0]}–${selectedCompetition.rulebook_pages[selectedCompetition.rulebook_pages.length - 1]}`
                    : selectedCompetition.rulebook_pages[0]}
                </span>
                <span>·</span>
                <span>{selectedCompetition.rule_count} rules</span>
                {selectedCompetition.ambiguity_count > 0 && (
                  <>
                    <span>·</span>
                    <span className="inline-flex items-center gap-1 text-amber-300">
                      <AlertTriangle className="h-3 w-3" aria-hidden="true" />
                      {selectedCompetition.ambiguity_count} ambiguous
                    </span>
                  </>
                )}
              </div>
            </div>
          )}
        </div>

        <div className="flex flex-col justify-between gap-4 lg:col-span-7">
          <div>
            <span className="block text-xs font-medium uppercase tracking-wider text-slate-400">
              Submission Package
            </span>
            <div
              aria-disabled="true"
              className="mt-2 flex min-h-[172px] flex-col items-center justify-center rounded-lg border border-dashed border-slate-700/90 bg-canvas/50 px-6 py-7 text-center"
            >
              <div className="rounded-full border border-slate-800 bg-elevated p-3 text-slate-400">
                <UploadCloud className="h-5 w-5" aria-hidden="true" />
              </div>
              <p className="mt-3 text-sm font-medium text-slate-200">
                Submission upload area placeholder
              </p>
              <p className="mt-1 max-w-md text-xs text-slate-500">
                Drag-and-drop archive or directory upload for{' '}
                <span className="text-slate-300">
                  {selectedCompetition ? selectedCompetition.display_name : 'the selected event'}
                </span>{' '}
                will be enabled once ingestion storage and Stage 1 validation endpoints are
                implemented.
              </p>
              <div className="mt-3 inline-flex items-center gap-1.5 rounded border border-slate-800 bg-surface px-2.5 py-1 font-mono text-[11px] text-slate-500">
                <FolderArchive className="h-3.5 w-3.5" aria-hidden="true" />
                Target storage: /storage/uploads (originals isolated)
              </div>
            </div>
          </div>

          <div className="flex flex-col gap-3 border-t border-slate-800/80 pt-4 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-center gap-2 text-xs text-slate-500">
              <Lock className="h-3.5 w-3.5 shrink-0 text-slate-400" aria-hidden="true" />
              <span>Disabled until file upload &amp; Stage 1 processing are built.</span>
            </div>
            <button
              type="button"
              disabled
              aria-disabled="true"
              title="Submission upload and audit pipeline are under development"
              className="inline-flex cursor-not-allowed items-center justify-center gap-2 rounded-md border border-slate-700/80 bg-slate-800/70 px-4 py-2 text-sm font-medium text-slate-400"
            >
              <Play className="h-3.5 w-3.5" aria-hidden="true" />
              Start Audit
            </button>
          </div>
        </div>
      </div>
    </section>
  );
}
