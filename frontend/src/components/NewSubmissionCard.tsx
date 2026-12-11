import {
  AlertTriangle,
  BookOpen,
  FileArchive,
  File as FileIcon,
  FolderOpen,
  Loader2,
  Play,
  RefreshCw,
  Trash2,
  UploadCloud,
} from 'lucide-react';
import type { ChangeEvent, DragEvent } from 'react';
import { useRef, useState } from 'react';

import type { CompetitionsHookResult } from '../hooks/useCompetitions';
import { uploadSubmission } from '../services/submissionService';
import type { SelectedUploadItem } from '../types/submission';
import { formatBytes } from '../utils/format';
import { Stage1ProcessingPanel } from './Stage1ProcessingPanel';
import { StatusBadge } from './StatusBadge';

interface NewSubmissionCardProps {
  competitionsState: CompetitionsHookResult;
  onSubmissionStarted?: (submissionId: string) => void;
}

interface FileSystemEntryLike {
  isFile: boolean;
  isDirectory: boolean;
  name: string;
  fullPath?: string;
  file?: (callback: (file: File) => void, err?: (error: unknown) => void) => void;
  createReader?: () => {
    readEntries: (
      callback: (entries: FileSystemEntryLike[]) => void,
      err?: (error: unknown) => void,
    ) => void;
  };
}

async function readEntryRecursively(
  entry: FileSystemEntryLike,
  prefix = '',
): Promise<SelectedUploadItem[]> {
  if (entry.isFile && entry.file) {
    return new Promise((resolve) => {
      entry.file!(
        (file) => {
          const rel = prefix ? `${prefix}/${file.name}` : file.name;
          resolve([{ file, relativePath: rel }]);
        },
        () => resolve([]),
      );
    });
  }
  if (entry.isDirectory && entry.createReader) {
    const reader = entry.createReader();
    const allEntries: FileSystemEntryLike[] = [];
    const readBatch = (): Promise<void> =>
      new Promise((resolve) => {
        reader.readEntries(
          (batch) => {
            if (!batch.length) {
              resolve();
              return;
            }
            allEntries.push(...batch);
            void readBatch().then(resolve);
          },
          () => resolve(),
        );
      });
    await readBatch();
    const nextPrefix = prefix ? `${prefix}/${entry.name}` : entry.name;
    const nested = await Promise.all(
      allEntries.map((child) => readEntryRecursively(child, nextPrefix)),
    );
    return nested.flat();
  }
  return [];
}

function filesToSelectedItems(fileList: FileList | File[]): SelectedUploadItem[] {
  return Array.from(fileList).map((file) => {
    const withRel = file as File & { webkitRelativePath?: string };
    const relativePath =
      withRel.webkitRelativePath && withRel.webkitRelativePath.trim().length > 0
        ? withRel.webkitRelativePath
        : file.name;
    return { file, relativePath };
  });
}

export function NewSubmissionCard({
  competitionsState,
  onSubmissionStarted,
}: NewSubmissionCardProps) {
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

  const [selectedItems, setSelectedItems] = useState<SelectedUploadItem[]>([]);
  const [isDragging, setIsDragging] = useState(false);
  const [isUploading, setIsUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [activeSubmissionId, setActiveSubmissionId] = useState<string | null>(null);

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const folderInputRef = useRef<HTMLInputElement | null>(null);

  const totalSizeBytes = selectedItems.reduce((sum, item) => sum + item.file.size, 0);

  const handleFileInputChange = (event: ChangeEvent<HTMLInputElement>) => {
    if (!event.target.files || event.target.files.length === 0) return;
    setSelectedItems(filesToSelectedItems(event.target.files));
    setUploadError(null);
    event.target.value = '';
  };

  const handleDrop = async (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    event.stopPropagation();
    setIsDragging(false);
    setUploadError(null);

    const dataTransfer = event.dataTransfer;
    if (dataTransfer.items && dataTransfer.items.length > 0) {
      const entries: FileSystemEntryLike[] = [];
      for (let i = 0; i < dataTransfer.items.length; i += 1) {
        const item = dataTransfer.items[i] as DataTransferItem & {
          webkitGetAsEntry?: () => FileSystemEntryLike | null;
        };
        const entry = item.webkitGetAsEntry?.();
        if (entry) entries.push(entry);
      }
      if (entries.length > 0) {
        const collected = (
          await Promise.all(entries.map((entry) => readEntryRecursively(entry)))
        ).flat();
        if (collected.length > 0) {
          setSelectedItems(collected);
          return;
        }
      }
    }

    if (dataTransfer.files && dataTransfer.files.length > 0) {
      setSelectedItems(filesToSelectedItems(dataTransfer.files));
    }
  };

  const handleStartAudit = async () => {
    if (!selectedCompetition || selectedItems.length === 0 || isUploading) return;
    setIsUploading(true);
    setUploadProgress(0);
    setUploadError(null);

    try {
      const response = await uploadSubmission(
        selectedCompetition.competition_id,
        selectedItems,
        (pct) => setUploadProgress(pct),
      );
      setActiveSubmissionId(response.submission.id);
      setSelectedItems([]);
      onSubmissionStarted?.(response.submission.id);
    } catch (err) {
      setUploadError(
        err instanceof Error ? err.message : 'Failed to upload submission.',
      );
    } finally {
      setIsUploading(false);
    }
  };

  return (
    <div className="space-y-6">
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
              New Submission Audit — Stage 1, 2, 5 &amp; Compliance Pipeline
            </h2>
            <p className="mt-1 text-sm text-slate-400">
              Select a competition and upload a ZIP archive, files, or folder to run Stage 1 format
              validation/conversion, Stage 2 naming standardization and image source discovery,
              Stage 5 multimodal AI-generation assessment, and Itch 6 rule-based compliance reporting.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <StatusBadge tone="healthy" label="Rules Engine Active" />
            <StatusBadge tone="healthy" label="Full Pipeline Ready" />
          </div>
        </div>

        <div className="mt-5 grid grid-cols-1 gap-5 lg:grid-cols-12">
          {/* Step 1: Competition Selection */}
          <div className="space-y-4 lg:col-span-5">
            <div>
              <div className="flex items-center justify-between gap-2">
                <label
                  htmlFor="competition-select"
                  className="block text-xs font-medium uppercase tracking-wider text-slate-400"
                >
                  Step 1 · Competition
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
                  disabled={isLoadingList || competitions.length === 0 || isUploading}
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

          {/* Step 2: Submission Upload */}
          <div className="flex flex-col justify-between gap-4 lg:col-span-7">
            <div>
              <span className="block text-xs font-medium uppercase tracking-wider text-slate-400">
                Step 2 · Submission Package (ZIP, Multiple Files, or Folder)
              </span>

              {/* Hidden native inputs */}
              <input
                ref={fileInputRef}
                type="file"
                multiple
                onChange={handleFileInputChange}
                className="hidden"
                aria-label="Browse ZIP archive or files"
              />
              <input
                ref={folderInputRef}
                type="file"
                multiple
                // @ts-expect-error webkitdirectory is supported by modern Chromium/Firefox/Safari browsers
                webkitdirectory=""
                directory=""
                onChange={handleFileInputChange}
                className="hidden"
                aria-label="Select submission folder"
              />

              <div
                onDragOver={(e) => {
                  e.preventDefault();
                  setIsDragging(true);
                }}
                onDragLeave={() => setIsDragging(false)}
                onDrop={(e) => void handleDrop(e)}
                className={`mt-2 flex min-h-[168px] flex-col items-center justify-center rounded-lg border border-dashed px-6 py-6 text-center transition-colors ${
                  isDragging
                    ? 'border-sky-400 bg-sky-500/10'
                    : 'border-slate-700/90 bg-canvas/50 hover:border-slate-600'
                }`}
              >
                <div className="rounded-full border border-slate-800 bg-elevated p-3 text-sky-400">
                  <UploadCloud className="h-5 w-5" aria-hidden="true" />
                </div>
                <p className="mt-3 text-sm font-medium text-slate-200">
                  Drag &amp; drop a submission ZIP, files, or folder here
                </p>
                <p className="mt-1 max-w-md text-xs text-slate-400">
                  Original files are isolated verbatim under{' '}
                  <code className="text-sky-300">storage/uploads</code> and never overwritten.
                </p>

                <div className="mt-4 flex flex-wrap items-center justify-center gap-2">
                  <button
                    type="button"
                    disabled={isUploading}
                    onClick={() => fileInputRef.current?.click()}
                    className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-elevated px-3 py-1.5 text-xs font-medium text-slate-200 transition-colors hover:border-sky-500/60 hover:text-sky-200 disabled:opacity-50"
                  >
                    <FileArchive className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" />
                    Browse ZIP / Files
                  </button>
                  <button
                    type="button"
                    disabled={isUploading}
                    onClick={() => folderInputRef.current?.click()}
                    className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-elevated px-3 py-1.5 text-xs font-medium text-slate-200 transition-colors hover:border-sky-500/60 hover:text-sky-200 disabled:opacity-50"
                  >
                    <FolderOpen className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" />
                    Select Folder
                  </button>
                </div>
              </div>

              {/* Selected files summary */}
              {selectedItems.length > 0 && (
                <div className="mt-3 rounded-md border border-slate-800 bg-canvas/80 p-3">
                  <div className="flex items-center justify-between gap-2 border-b border-slate-800/80 pb-2 text-xs">
                    <span className="font-medium text-slate-200">
                      Selected: {selectedItems.length}{' '}
                      {selectedItems.length === 1 ? 'file' : 'files'} ·{' '}
                      <span className="font-mono text-sky-300">
                        {formatBytes(totalSizeBytes)}
                      </span>
                    </span>
                    <button
                      type="button"
                      disabled={isUploading}
                      onClick={() => setSelectedItems([])}
                      className="inline-flex items-center gap-1 text-[11px] text-slate-400 hover:text-rose-300"
                    >
                      <Trash2 className="h-3 w-3" aria-hidden="true" />
                      Clear
                    </button>
                  </div>
                  <ul className="mt-2 max-h-32 space-y-1 overflow-y-auto pr-1 font-mono text-[11px] text-slate-400">
                    {selectedItems.slice(0, 25).map((item, index) => (
                      <li
                        key={`${item.relativePath}-${index}`}
                        className="flex items-center justify-between gap-2"
                      >
                        <span className="inline-flex min-w-0 items-center gap-1.5 truncate">
                          <FileIcon className="h-3 w-3 shrink-0 text-slate-500" />
                          <span className="truncate text-slate-300">{item.relativePath}</span>
                        </span>
                        <span className="shrink-0 text-slate-500">
                          {formatBytes(item.file.size)}
                        </span>
                      </li>
                    ))}
                    {selectedItems.length > 25 && (
                      <li className="text-slate-500">
                        … and {selectedItems.length - 25} more files
                      </li>
                    )}
                  </ul>
                </div>
              )}

              {/* Upload progress */}
              {isUploading && (
                <div className="mt-3 rounded-md border border-sky-500/30 bg-sky-500/5 p-3">
                  <div className="flex items-center justify-between text-xs text-sky-200">
                    <span className="inline-flex items-center gap-1.5">
                      <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                      Uploading submission to backend storage...
                    </span>
                    <span className="font-mono">{uploadProgress}%</span>
                  </div>
                  <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
                    <div
                      className="h-full bg-sky-400 transition-all duration-150"
                      style={{ width: `${uploadProgress}%` }}
                    />
                  </div>
                </div>
              )}

              {uploadError && (
                <div className="mt-3 rounded-md border border-rose-500/35 bg-rose-500/10 p-3 text-xs text-rose-200">
                  <p className="font-medium">Upload failed</p>
                  <p className="mt-0.5 text-rose-300/90">{uploadError}</p>
                </div>
              )}
            </div>

            <div className="flex flex-col gap-3 border-t border-slate-800/80 pt-4 sm:flex-row sm:items-center sm:justify-between">
              <div className="text-xs text-slate-400">
                {selectedCompetition ? (
                  <span>
                    Target event:{' '}
                    <strong className="text-slate-200">
                      {selectedCompetition.display_name}
                    </strong>
                  </span>
                ) : (
                  <span>Select a competition to begin.</span>
                )}
              </div>
              <button
                type="button"
                disabled={
                  !selectedCompetition || selectedItems.length === 0 || isUploading
                }
                onClick={() => void handleStartAudit()}
                className="inline-flex items-center justify-center gap-2 rounded-md border border-sky-500/50 bg-sky-500/20 px-4 py-2 text-sm font-medium text-sky-100 transition-colors hover:bg-sky-500/30 disabled:cursor-not-allowed disabled:border-slate-700/80 disabled:bg-slate-800/70 disabled:text-slate-400"
              >
                {isUploading ? (
                  <>
                    <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                    Uploading...
                  </>
                ) : (
                  <>
                    <Play className="h-3.5 w-3.5" aria-hidden="true" />
                    Start Full Compliance Audit Pipeline
                  </>
                )}
              </button>
            </div>
          </div>
        </div>
      </section>

      {/* Step 3 & Step 4: Live Processing Dashboard & Results */}
      {activeSubmissionId && (
        <Stage1ProcessingPanel
          submissionId={activeSubmissionId}
          onStartAnother={() => {
            setActiveSubmissionId(null);
            setSelectedItems([]);
            setUploadError(null);
          }}
        />
      )}
    </div>
  );
}
