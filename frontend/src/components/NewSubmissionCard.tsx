import { FolderArchive, Info, Lock, Play, UploadCloud } from 'lucide-react';
import { useState } from 'react';

import type { CompetitionId } from '../types/competition';
import { COMPETITIONS } from '../utils/competitions';
import { StatusBadge } from './StatusBadge';

export function NewSubmissionCard() {
  const [selectedCompetitionId, setSelectedCompetitionId] = useState<CompetitionId>(
    COMPETITIONS[0].id,
  );

  const selectedCompetition =
    COMPETITIONS.find((comp) => comp.id === selectedCompetitionId) ?? COMPETITIONS[0];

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
            Select a Digital Arts Cup event and stage a submission bundle for automated verification.
          </p>
        </div>
        <StatusBadge tone="development" label="Upload Workflow Pending" />
      </div>

      <div className="mt-5 grid grid-cols-1 gap-5 lg:grid-cols-12">
        <div className="space-y-4 lg:col-span-5">
          <div>
            <label
              htmlFor="competition-select"
              className="block text-xs font-medium uppercase tracking-wider text-slate-400"
            >
              Competition
            </label>
            <select
              id="competition-select"
              value={selectedCompetitionId}
              onChange={(event) =>
                setSelectedCompetitionId(event.target.value as CompetitionId)
              }
              className="mt-2 block w-full rounded-md border border-slate-700 bg-elevated px-3 py-2.5 text-sm text-slate-100 focus:border-sky-500 focus:outline-none focus:ring-1 focus:ring-sky-500"
            >
              {COMPETITIONS.map((competition) => (
                <option key={competition.id} value={competition.id}>
                  {competition.name}
                </option>
              ))}
            </select>
          </div>

          <div className="rounded-md border border-slate-800 bg-canvas/70 p-4">
            <div className="flex items-center justify-between gap-2">
              <span className="font-mono text-xs font-semibold text-sky-400">
                {selectedCompetition.shortCode}
              </span>
              <span className="text-xs text-slate-400">
                {selectedCompetition.category}
              </span>
            </div>
            <p className="mt-2 text-sm font-medium text-slate-200">
              {selectedCompetition.name}
            </p>
            <p className="mt-1 text-xs leading-relaxed text-slate-400">
              {selectedCompetition.description}
            </p>
            <div className="mt-3 flex items-center gap-1.5 border-t border-slate-800/80 pt-2.5 text-[11px] text-slate-500">
              <Info className="h-3.5 w-3.5 shrink-0 text-slate-400" aria-hidden="true" />
              <span>Competition-specific rules engine activates in Itch 2.</span>
            </div>
          </div>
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
                <span className="text-slate-300">{selectedCompetition.name}</span> will be enabled once ingestion storage and validation endpoints are implemented.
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
