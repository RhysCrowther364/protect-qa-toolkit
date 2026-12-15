from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class JobType(str, Enum):
    PCT = "PCT"  # Patent Cooperation Treaty — eligible for Governed Enterprise AI Pass 2
    DCT = "DCT"  # Direct / National Filing — Strict Local-Only (AI Disabled by Policy)


class Segment(BaseModel):
    file_name: str
    seg_id: str
    source: str
    target: str
    status: str = "NotTranslated"
    locked: bool = False
    source_lang: str = ""
    target_lang: str = ""


class TermEntry(BaseModel):
    source: str
    target: str = ""
    targets: List[str] = Field(default_factory=list)
    forbidden_targets: List[str] = Field(default_factory=list)
    is_regex: bool = False


class QAIssue(BaseModel):
    id: str
    category: str
    sheet_name: str
    seg_id: str
    file_name: str
    source: str
    target: str
    rule_hit: str
    detail: str = ""
    severity: str = "warning"  # error | warning | info
    ai_eligible: bool = False
    source_lang: str = ""
    target_lang: str = ""
    # Links related inconsistency rows (e.g. INC-T-001, INC-S-001)
    group_id: Optional[str] = None
    group_size: int = 0
    # Suggested corrected target segment (deterministic local fix or Pass 2 AI suggestion)
    suggested_target: Optional[str] = None
    suggestion_source: Optional[str] = None  # "local" | "ai"
    # Populated when Pass 2 Enterprise AI runs
    ai_judgement: Optional[str] = None   # true_issue | false_positive | needs_review
    ai_confidence: Optional[int] = None
    ai_action: Optional[str] = None      # keep | revise | verify_with_glossary
    ai_reason: Optional[str] = None


class CategorySummary(BaseModel):
    key: str
    label: str
    sheet_name: str
    description: str
    issue_count: int
    pass2_capable: bool
    status: str  # "issues" | "clean"


class TokenBudgetEstimate(BaseModel):
    raw_eligible_issues: int
    unique_items_after_dedup: int
    dedup_saved_items: int
    batch_count: int
    naive_estimated_tokens: int
    optimized_estimated_tokens: int
    token_savings_pct: float


class Pass2BatchPreview(BaseModel):
    batch_number: int
    item_count: int
    estimated_input_tokens: int
    estimated_output_tokens: int
    redactions_applied: List[str]
    system_prompt: str
    wire_payload: List[Dict[str, Any]]


class Pass2RunResult(BaseModel):
    run_id: str
    mode: str  # "live" | "dry_run_no_credentials" | "no_eligible_items" | "error"
    message: str
    token_budget: TokenBudgetEstimate
    batches: List[Pass2BatchPreview] = Field(default_factory=list)
    verdicts_applied: int = 0
    updated_issues: List[QAIssue] = Field(default_factory=list)


class GovernanceSummary(BaseModel):
    job_type: JobType
    ai_allowed_by_policy: bool
    ai_active: bool = False
    ai_credentials_configured: bool = False
    policy_banner: str
    planned_endpoint: str
    rule_profile: str = "European ↔ European"
    user_email: str = ""
    job_ref: str = ""
    source_word_count: int = 0
    total_segments_parsed: int
    segments_checked: int
    total_issues: int
    ai_eligible_issues: int
    segments_kept_local_only: int
    data_minimization_pct: float
    token_budget: Optional[TokenBudgetEstimate] = None
    sample_batches: List[Pass2BatchPreview] = Field(default_factory=list)


class FileSummary(BaseModel):
    file_name: str
    source_lang: str
    target_lang: str
    rule_profile: str = "European ↔ European"
    total_segments: int
    checked_segments: int
    structural_units_skipped: int = 0
    parse_warning: Optional[str] = None


class AnalysisResponse(BaseModel):
    run_id: str
    app_version: str = "0.2.2"
    elapsed_ms: int
    files: List[FileSummary]
    governance: GovernanceSummary
    categories: List[CategorySummary]
    issues: List[QAIssue]
