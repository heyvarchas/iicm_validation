import {
  ArrowRight,
  Cpu,
  FileCheck2,
  Scale,
  ScanSearch,
  Wrench,
} from 'lucide-react';
import { Fragment } from 'react';

import { PIPELINE_STAGES } from '../utils/competitions';
import { StatusBadge } from './StatusBadge';

const STAGE_ICONS = {
  1: FileCheck2,
  2: ScanSearch,
  3: Cpu,
  4: Scale,
} as const;

export function PipelineOverview() {
  return (
    <section
      aria-labelledby="pipeline-overview-heading"
      className="rounded-lg border border-slate-800/90 bg-surface p-6 shadow-sm"
    >
      <div className="flex flex-col gap-3 border-b border-slate-800/80 pb-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h2
            id="pipeline-overview-heading"
            className="text-base font-semibold text-slate-100"
          >
            Processing Pipeline Overview
          </h2>
          <p className="mt-1 text-sm text-slate-400">
            Sequential four-stage automated auditing and compliance reporting architecture for Inter IIT Cultural Meet 9.0 submissions.
          </p>
        </div>
        <StatusBadge tone="healthy" label="Full Pipeline + Organizer Evidence · Itch 7" />
      </div>

      <div className="mt-4 flex items-start gap-2.5 rounded-md border border-emerald-500/25 bg-emerald-500/5 px-3.5 py-2.5 text-xs text-emerald-100/90">
        <Wrench className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-400" aria-hidden="true" />
        <p>
          Stage 1 (Format Validation &amp; Conversion), Stage 2 (Naming Standardization &amp; Image Source Discovery),
          Stage 5 (Multimodal AI-Generation Assessment), Itch 6 (Rule-Based Compliance Evaluation &amp; PDF/JSON Reporting),
          and Itch 7 (Organizer Evidence Integration &amp; Human Review Operations) are all operational.
        </p>
      </div>

      <div className="mt-5 grid grid-cols-1 items-stretch gap-4 lg:grid-cols-2 xl:grid-cols-[1fr_auto_1fr_auto_1fr_auto_1fr]">
        {PIPELINE_STAGES.map((stage, index) => {
          const StageIcon = STAGE_ICONS[stage.stageNumber];
          const isOperational = true;
          return (
            <Fragment key={stage.stageNumber}>
              <article
                className={`flex flex-col justify-between rounded-lg border p-4 ${
                  isOperational
                    ? 'border-emerald-500/35 bg-elevated/90'
                    : 'border-slate-800 bg-elevated/70'
                }`}
              >
                <div>
                  <div className="flex items-center justify-between gap-2">
                    <span className="inline-flex items-center gap-2 font-mono text-xs font-medium text-sky-400">
                      <StageIcon className="h-4 w-4" aria-hidden="true" />
                      STAGE 0{stage.stageNumber}
                    </span>
                    <span
                      className={`rounded border px-2 py-0.5 text-[11px] font-medium ${
                        isOperational
                          ? 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300'
                          : 'border-slate-700/80 bg-slate-900/90 text-slate-400'
                      }`}
                    >
                      {isOperational ? 'Operational' : 'Forthcoming'}
                    </span>
                  </div>

                  <h3 className="mt-3 text-sm font-semibold text-slate-100">
                    {stage.title}
                  </h3>
                  <p className="mt-1.5 text-xs leading-relaxed text-slate-400">
                    {stage.summary}
                  </p>

                  <ul className="mt-3 space-y-1.5 border-t border-slate-800/80 pt-3">
                    {stage.capabilities.map((item) => (
                      <li
                        key={item}
                        className="flex items-start gap-2 text-xs text-slate-400"
                      >
                        <span className="mt-1.5 h-1 w-1 shrink-0 rounded-full bg-slate-500" />
                        <span>{item}</span>
                      </li>
                    ))}
                  </ul>
                </div>

                <div
                  className={`mt-4 pt-2 font-mono text-[11px] ${
                    isOperational ? 'text-emerald-300/90' : 'text-amber-300/80'
                  }`}
                >
                  {stage.targetIteration}
                </div>
              </article>

              {index < PIPELINE_STAGES.length - 1 && (
                <div
                  className="hidden items-center justify-center text-slate-600 xl:flex"
                  aria-hidden="true"
                >
                  <ArrowRight className="h-4 w-4" />
                </div>
              )}
            </Fragment>
          );
        })}
      </div>
    </section>
  );
}
