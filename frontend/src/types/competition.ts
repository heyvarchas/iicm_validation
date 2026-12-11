export type CompetitionId =
  | 'photoshop_battle'
  | '3d_sculpting_battle'
  | 'graphic_design_competition'
  | '3d_animation_competition'
  | 'design_marathon';

export interface CompetitionOption {
  id: CompetitionId;
  name: string;
  shortCode: string;
  category: string;
  description: string;
}

export interface PipelineStageInfo {
  stageNumber: 1 | 2 | 3 | 4;
  title: string;
  summary: string;
  capabilities: string[];
  targetIteration: string;
}
