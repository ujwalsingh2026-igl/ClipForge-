export interface UserSummary {
  id: string;
  email: string;
  display_name: string;
  org_id: string;
  role: string;
}

export interface ProjectItem {
  id: string;
  organization_id: string;
  name: string;
  description: string | null;
  created_at: string;
}

export interface SourceItem {
  id: string;
  project_id: string;
  origin: string;
  title: string;
  original_filename: string | null;
  duration_ms: number | null;
  status: string;
  created_at: string;
}

export interface WorkflowItem {
  id: string;
  source_id: string;
  execution_mode: "agentic" | "classic_fallback";
  status: string;
  current_node: string;
  budget: {
    max_cost_usd: number;
    spent_cost_usd: number;
    max_tokens: number;
    spent_tokens: number;
    tool_calls_used: number;
    max_tool_calls: number;
  };
  degraded_flags: string[];
  cancel_requested: boolean;
  error_code?: string | null;
  error_message?: string | null;
  checkpoints_count?: number;
  created_at: string;
}

export interface ClipItem {
  id: string;
  source_id: string;
  version: number;
  status: string;
  title: string | null;
  description: string | null;
  hashtags: string[];
  start_ms: number;
  end_ms: number;
  duration_ms: number;
  heuristic_score: number | null;
  confidence: number | null;
  components: Record<string, number> | null;
  tags: string[];
  flags: string[];
  score_label: string;
  degraded: boolean;
  content_hash: string | null;
  approval: {
    id: string;
    decision: string;
    stage: string;
    destination_platform: string | null;
    social_account_id: string | null;
    decided_at: string;
  } | null;
  latest_qc: {
    verdict: string;
    qc_score: number | null;
    defects: Array<{ code: string; severity: string; remediation_hint: string }>;
  } | null;
  created_at: string;
}

export interface UsageSummary {
  totals: {
    requests: number;
    cache_hits: number;
    prompt_tokens: number;
    cached_tokens: number;
    completion_tokens: number;
    total_tokens: number;
    estimated_cost_usd: number;
    cost_note: string;
  };
  by_tier: Array<{ complexity_tier: string; requests: number; total_tokens: number }>;
  rate_cards: Array<{
    provider: string;
    model_name: string;
    complexity_tier: string;
    is_free_allowance: boolean;
    allows_provider_training: boolean;
    verified_at: string | null;
  }>;
}

export interface OrgBudgetSettings {
  organization_id: string;
  allow_cloud_ai: boolean;
  cloud_ai_data_policy: "no_training_only" | "free_tier_allowed";
  max_job_budget_usd: number;
  monthly_ai_budget_usd: number;
  max_concurrent_workflows: number;
}
