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
    name: 'Graphic Design Competition',
    shortCode: 'GDC',
    category: 'Visual Communication',
    description:
      'Brand systems, vector layouts, print-ready exports, and typography packages.',
  },
  {
    id: '3d_animation_competition',
    name: '3D Animation Competition',
    shortCode: '3DA',
    category: '3D Motion & Rendering',
    description:
      'Rendered video sequences, scene files, playblasts, and production assets.',
  },
  {
    id: 'design_marathon',
    name: 'Design Marathon',
    shortCode: 'DMR',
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
    title: 'Naming & Image References',
    summary: 'Filename compliance, automatic renaming, and reverse-image reference identification.',
    capabilities: [
      'Rule-driven filename validation & traceable renaming',
      'Automated reverse-image lookup for external references',
      'Reference provenance mapping per submission file',
    ],
    targetIteration: 'Forthcoming · Planned',
  },
  {
    stageNumber: 3,
    title: 'AI Detection',
    summary: 'File-specific AI-generation likelihood assessment and forensic signal scoring.',
    capabilities: [
      'Per-file synthetic content & metadata analysis',
      'Competition-aware confidence thresholds',
      'Aggregated evidence feed for final audit reports',
    ],
    targetIteration: 'Forthcoming · Planned',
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
