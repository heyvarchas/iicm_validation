import type { CompetitionOption, PipelineStageInfo } from '../types/competition';

export const COMPETITIONS: CompetitionOption[] = [
  {
    id: 'photoshop_battle',
    name: 'Photoshop Battle',
    shortCode: 'PSB',
    category: '2D Digital Manipulation',
    description:
      'Layered raster compositions, source assets, and export deliverables.',
  },
  {
    id: '3d_sculpting_battle',
    name: '3D Sculpting Battle',
    shortCode: '3DS',
    category: '3D Modeling & Sculpting',
    description:
      'High-resolution sculpt project files, turntable renders, and clay previews.',
  },
  {
    id: 'graphic_design_competition',
    name: 'Online Graphic Design',
    shortCode: 'OGD',
    category: 'Visual Communication',
    description:
      'Brand systems, vector layouts, print-ready exports, and typography packages.',
  },
  {
    id: '3d_animation_competition',
    name: 'Online 3D Animation',
    shortCode: 'O3DA',
    category: '3D Motion & Rendering',
    description:
      'Rendered video sequences, scene files, playblasts, and production assets.',
  },
  {
    id: 'design_marathon',
    name: 'Design Marathon',
    shortCode: 'DM',
    category: 'Multi-Stage Design Sprint',
    description:
      'Timed multi-deliverable design sprint submissions and supporting references.',
  },
];

export const PIPELINE_STAGES: PipelineStageInfo[] = [
  {
    stageNumber: 1,
    title: 'Format Validation & Conversion',
    summary: 'Secure archive extraction, magic-signature detection, rulebook evaluation, and genuine format conversion.',
    capabilities: [
      'Safe ZIP extraction with Zip Slip & archive-bomb protection',
      'Signature-based format detection & rulebook deliverable checks',
      'Non-destructive conversion (Pillow, FFmpeg, LibreOffice) + manifest',
    ],
    targetIteration: 'Active · Itch 3',
  },
  {
    stageNumber: 2,
    title: 'Naming & Image Source Discovery',
    summary:
      'Official filename convention enforcement, idempotent renaming, embedded image extraction, and reverse-image source lookup.',
    capabilities: [
      '<IIT_CODE>_<EVENT_CODE>_<ORIGINAL> validation, collision handling & audit',
      'Standalone, PDF/DOCX/PPTX, PSD & Blender image extraction + deduplication',
      'Reverse-image source discovery (top 2 high-confidence URLs) & updated manifest',
    ],
    targetIteration: 'Active · Itch 4',
  },
  {
    stageNumber: 3,
    title: 'Multimodal AI-Generation Assessment (Stage 5)',
    summary:
      'File-specific forensic, provenance, temporal, 3D, design, document, and code assessment with >70% human-review red flags.',
    capabilities: [
      'Dedicated engines for Images, Video, 3D/Blender, PSD/KRA, Documents & Code',
      'Correlation-aware evidence scoring & strict sufficiency gating (never proof)',
      'Dedicated downloadable Stage 5 AI assessment report with limitations & audit trail',
    ],
    targetIteration: 'Active · Itch 5',
  },
  {
    stageNumber: 4,
    title: 'Rule-Based Compliance & Final Report (Itch 6)',
    summary:
      'Central rulebook compliance evaluation, penalty reference linking, human review audit trail, and downloadable PDF/JSON reports.',
    capabilities: [
      'Evaluates all 86 official Digital Arts Cup rules without duplicating rule definitions',
      'Preserves rulebook ambiguities, separates potential vs confirmed violations, and never treats AI indicators as proof',
      'Append-only human review decisions + evaluator-facing PDF & machine-readable JSON reports',
    ],
    targetIteration: 'Active · Itch 6',
  },
];

export const SAMPLE_DASHBOARD_METRICS = [
  {
    id: 'submissions',
    label: 'Total Submissions Processed',
    value: 148,
    meta: 'Across 5 Digital Arts Cup events',
  },
  {
    id: 'files',
    label: 'Files Processed',
    value: 1246,
    meta: 'Originals preserved separately',
  },
  {
    id: 'issues',
    label: 'Issues Detected',
    value: 39,
    meta: 'Format, naming & reference flags',
  },
  {
    id: 'reports',
    label: 'Reports Generated',
    value: 142,
    meta: 'Consolidated audit summaries',
  },
] as const;
