export type RuleStatus =
  | 'allowed'
  | 'prohibited'
  | 'conditional'
  | 'unspecified'
  | 'ambiguous'
  | 'requires_manual_review';

export type InterpretationType = 'explicit' | 'inferred' | 'ambiguous';

export type RuleCategory =
  | 'event_details'
  | 'submission_requirements'
  | 'file_format'
  | 'file_naming'
  | 'content_restriction'
  | 'external_assets'
  | 'ai_policy'
  | 'software_hardware'
  | 'screenshot_requirements'
  | 'timing_and_deadline'
  | 'penalties'
  | 'judging'
  | 'plagiarism_and_integrity';

export interface RulebookSource {
  document_title: string;
  source_path: string;
  event_dates: string;
  venue: string;
  pages: number[];
}

export interface RuleProvenance {
  competition_id: string;
  page: number;
  rule_number: string | null;
  original_text: string;
  structured_interpretation: string;
  interpretation_type: InterpretationType;
  notes: string | null;
}

export interface CompetitionRule {
  rule_id: string;
  title: string;
  category: RuleCategory;
  status: RuleStatus;
  summary: string;
  conditions: string[];
  parameters: Record<string, unknown>;
  provenance: RuleProvenance;
  ambiguity_flag: boolean;
  ambiguity_reason: string | null;
  conflicting_rule_ids: string[];
  requires_manual_review: boolean;
}

export interface TeamConstraints {
  teams_per_iit_min: number;
  teams_per_iit_max: number;
  teams_per_iit_display: string;
  participants_per_team_min: number | null;
  participants_per_team_max: number | null;
  participants_display: string;
  provenance: RuleProvenance;
}

export interface TimingConstraints {
  duration_display: string;
  duration_hours: number | null;
  theme_disclosure: string | null;
  submission_deadline: string | null;
  submission_deadline_status: RuleStatus;
  submission_channel: string | null;
  notes: string | null;
  provenance: RuleProvenance;
}

export interface DeliverableRequirement {
  deliverable_id: string;
  name: string;
  required: boolean;
  status: RuleStatus;
  description: string;
  permitted_extensions: string[];
  prohibited_extensions: string[];
  extension_status: RuleStatus;
  extension_notes: string | null;
  packaging_location: string | null;
  provenance: RuleProvenance;
}

export interface FileFormatPolicy {
  explicitly_permitted_extensions: string[];
  explicitly_prohibited_extensions: string[];
  prohibited_content_types: string[];
  software_dependent_source_allowed: boolean;
  unspecified_extensions_policy: RuleStatus;
  archive_required: boolean;
  archive_format: string | null;
  notes: string;
  deliverables: DeliverableRequirement[];
}

export interface NamingConventionConfig {
  configured: boolean;
  status: RuleStatus;
  exact_patterns: string[];
  regex_patterns: string[];
  required_components: string[];
  case_sensitive: boolean | null;
  file_specific_rules: Array<{
    deliverable_id: string;
    exact_pattern: string | null;
    regex_pattern: string | null;
    required_components: string[];
    case_sensitive: boolean | null;
    notes: string | null;
  }>;
  notes: string;
  provenance: RuleProvenance | null;
}

export interface ExternalAssetPolicy {
  status: RuleStatus;
  summary: string;
  allowed_assets: string[];
  prohibited_assets: string[];
  conditional_assets: string[];
  declaration_required: boolean | null;
  declaration_notes: string | null;
  internet_inspiration_status: RuleStatus;
  ambiguity_flag: boolean;
  ambiguity_notes: string | null;
  related_rule_ids: string[];
}

export interface AIPolicy {
  status: RuleStatus;
  generative_fill_prohibited: boolean;
  summary: string;
  related_rule_ids: string[];
}

export interface ScreenshotRequirements {
  required: boolean;
  cadence: string;
  minimum_count: number | null;
  per_laptop_minimum: number | null;
  per_project_minimum: number | null;
  submission_channel: string | null;
  capture_window_minutes: number | null;
  submission_window_minutes: number | null;
  delay_window_minutes: number | null;
  delay_penalty_points: number | null;
  daily_form_open_minutes: number | null;
  full_screen_required: boolean | null;
  timestamp_visible_required: boolean | null;
  ambiguity_flag: boolean;
  ambiguity_notes: string | null;
  related_rule_ids: string[];
}

export interface PenaltyTier {
  label: string;
  min_value: number | null;
  max_value: number | null;
  min_inclusive: boolean;
  max_inclusive: boolean;
  points_deducted: number | null;
  action: string;
  notes: string | null;
}

export interface PenaltySchedule {
  penalty_id: string;
  name: string;
  category: string;
  unit: string;
  status: RuleStatus;
  progressive_continuation: boolean;
  continuation_formula_note: string | null;
  tiers: PenaltyTier[];
  ambiguity_flag: boolean;
  ambiguity_notes: string | null;
  provenance: RuleProvenance;
}

export interface JudgingCriterion {
  name: string;
  weight_percent: number;
  description: string | null;
  provenance: RuleProvenance;
}

export interface AmbiguityRecord {
  ambiguity_id: string;
  competition_id: string;
  competition_name: string;
  title: string;
  description: string;
  status: RuleStatus;
  affected_rule_ids: string[];
  pages: number[];
  original_excerpts: string[];
  recommended_manual_review_action: string;
}

export interface CompetitionConfig {
  competition_id: string;
  display_name: string;
  short_code: string;
  category: string;
  cup_points: number;
  description: string;
  event_type: string;
  event_mode: string;
  source: RulebookSource;
  team_constraints: TeamConstraints;
  timing: TimingConstraints;
  project_categories: string[];
  file_formats: FileFormatPolicy;
  naming_conventions: NamingConventionConfig;
  external_assets: ExternalAssetPolicy;
  ai_policy: AIPolicy;
  screenshot_requirements: ScreenshotRequirements;
  penalties: PenaltySchedule[];
  judging_criteria: JudgingCriterion[];
  rules: CompetitionRule[];
  ambiguities: AmbiguityRecord[];
}

export interface CompetitionSummary {
  competition_id: string;
  display_name: string;
  short_code: string;
  category: string;
  cup_points: number;
  event_type: string;
  event_mode: string;
  description: string;
  teams_per_iit: string;
  participants_per_team: string;
  duration: string;
  submission_deadline: string | null;
  rule_count: number;
  ambiguity_count: number;
  rulebook_pages: number[];
}

export interface CompetitionListResponse {
  rulebook_title: string;
  total: number;
  competitions: CompetitionSummary[];
}

export interface CompetitionDetailResponse {
  competition: CompetitionConfig;
}

export interface AmbiguitiesResponse {
  total: number;
  by_competition: Record<string, number>;
  ambiguities: AmbiguityRecord[];
}

export interface RulesHealthResponse {
  status: string;
  rulebook_source_present: boolean;
  rulebook_source_path: string;
  expected_competitions: number;
  loaded_competitions: number;
  total_rules: number;
  total_ambiguities: number;
  competitions: Array<{
    competition_id: string;
    display_name: string;
    loaded: boolean;
    valid: boolean;
    rule_count: number;
    ambiguity_count: number;
    judging_weight_sum: number;
    errors: string[];
  }>;
  errors: string[];
}
