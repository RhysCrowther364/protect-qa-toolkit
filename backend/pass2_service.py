from __future__ import annotations

import json
import os
import urllib.request
import urllib.error
from typing import Any, Dict, List, Optional, Tuple

from .models import (
    AnalysisResponse,
    JobType,
    Pass2BatchPreview,
    Pass2RunResult,
    QAIssue,
    TokenBudgetEstimate,
)
from .sanitizer import extract_token_window, scrub_sensitive_refs

# Compact shared system instruction (sent ONCE per batch of 25 items, not per row!)
COMPACT_SYSTEM_PROMPT = (
    "Patent translation QA triage. Evaluate ONLY flagged tokens (t) between source snippet (s) and target snippet (g). "
    "Technical ALL-CAPS acronyms may use valid localized acronyms (e.g. DNA->ADN, NMR->RMN = fp), but must NOT be translated into ordinary words or unrelated acronyms (e.g. AID->HILFE, NAL->Tageseinheit, GDR->DDR = err). "
    "Output JSON array: [{\"i\":id,\"j\":\"err\"|\"fp\"|\"rev\",\"f\":0-100,\"a\":\"fix\"|\"keep\"|\"check\",\"r\":\"<=12 words\",\"p\":[\"old\",\"new\"]}]. "
    "err=real error, fp=valid localization/false positive, rev=uncertain. "
    "Include minimal target find/replace pair p ONLY when j='err'; omit p otherwise."
)

# Short category codes to minimize per-item wire tokens
CAT_SHORT = {
    "all_caps": "caps",
    "abbreviations": "abbr",
    "camel_case": "camel",
    "numeric": "num",
    "alphanum": "alnum",
    "num_symbol": "nsym",
    "symbol": "sym",
}

BATCH_SIZE = 25


def _estimate_tokens(text: str) -> int:
    # Conservative ~3.8 chars/token approximation for mixed English/European/JSON text
    return max(1, int(len(text) / 3.8))


def build_pass2_plan(
    issues: List[QAIssue],
    job_type: JobType,
) -> Tuple[List[Pass2BatchPreview], TokenBudgetEstimate, Dict[int, List[str]]]:
    """
    Build a scrubbed, deduplicated, context-windowed, batched Pass 2 payload plan.
    - Hard-blocks DCT jobs (returns empty plan).
    - Strips fileName, seg_id, and client/patent references.
    - Deduplicates repeated identical hits so the company account never pays twice for the same issue.
    Returns (batches, token_budget, batch_item_id -> [issue_ids]).
    """
    if job_type != JobType.PCT:
        return (
            [],
            TokenBudgetEstimate(
                raw_eligible_issues=0,
                unique_items_after_dedup=0,
                dedup_saved_items=0,
                batch_count=0,
                naive_estimated_tokens=0,
                optimized_estimated_tokens=0,
                token_savings_pct=0.0,
            ),
            {},
        )

    eligible = [i for i in issues if i.ai_eligible]
    if not eligible:
        return (
            [],
            TokenBudgetEstimate(
                raw_eligible_issues=0,
                unique_items_after_dedup=0,
                dedup_saved_items=0,
                batch_count=0,
                naive_estimated_tokens=0,
                optimized_estimated_tokens=0,
                token_savings_pct=0.0,
            ),
            {},
        )

    # Estimate naive VBA-style cost (1 call per row, 260-token repeated prompt + full src/tgt)
    naive_tokens = 0
    for iss in eligible:
        naive_tokens += 260 + _estimate_tokens(iss.source[:1600] + iss.target[:1600] + iss.rule_hit) + 90

    # Deduplicate + scrub + extract tight windows
    dedup_map: Dict[Tuple[str, str, str, str], Dict[str, Any]] = {}
    item_to_issue_ids: Dict[int, List[str]] = {}
    unique_items: List[Dict[str, Any]] = []
    redactions_seen: Dict[int, List[str]] = {}

    for iss in eligible:
        tokens = [t.strip() for t in iss.rule_hit.split("|") if t.strip()]
        protected = set(tokens)

        s_win = extract_token_window(iss.source, tokens)
        t_win = extract_token_window(iss.target, tokens)

        s_clean, r_src = scrub_sensitive_refs(s_win, protected)
        t_clean, r_tgt = scrub_sensitive_refs(t_win, protected)

        c_short = CAT_SHORT.get(iss.category, iss.category[:5])
        key = (c_short, iss.rule_hit, s_clean, t_clean)

        if key in dedup_map:
            item_id = dedup_map[key]["i"]
            item_to_issue_ids[item_id].append(iss.id)
        else:
            item_id = len(unique_items) + 1
            wire_item = {
                "i": item_id,
                "c": c_short,
                "t": iss.rule_hit,
                "s": s_clean,
                "g": t_clean,
            }
            dedup_map[key] = wire_item
            unique_items.append(wire_item)
            item_to_issue_ids[item_id] = [iss.id]
            redactions_seen[item_id] = sorted(set(r_src + r_tgt))

    # Group into compact batches
    batches: List[Pass2BatchPreview] = []
    optimized_tokens = 0
    sys_tokens = _estimate_tokens(COMPACT_SYSTEM_PROMPT)

    for b_idx in range(0, len(unique_items), BATCH_SIZE):
        chunk = unique_items[b_idx : b_idx + BATCH_SIZE]
        wire_json = json.dumps(chunk, ensure_ascii=False, separators=(",", ":"))
        est_in = sys_tokens + _estimate_tokens(wire_json)
        est_out = len(chunk) * 28  # ~28 tokens per compact JSON verdict
        optimized_tokens += est_in + est_out

        batch_redactions = sorted({
            r for item in chunk for r in redactions_seen.get(item["i"], [])
        })
        batches.append(
            Pass2BatchPreview(
                batch_number=(b_idx // BATCH_SIZE) + 1,
                item_count=len(chunk),
                estimated_input_tokens=est_in,
                estimated_output_tokens=est_out,
                redactions_applied=[
                    "fileName & file paths",
                    "segment IDs (replaced with ephemeral 1..N)",
                    "document/TM metadata & unflagged segments",
                    *batch_redactions,
                ],
                system_prompt=COMPACT_SYSTEM_PROMPT,
                wire_payload=chunk,
            )
        )

    savings_pct = round((1.0 - (optimized_tokens / naive_tokens)) * 100, 1) if naive_tokens > 0 else 0.0

    budget = TokenBudgetEstimate(
        raw_eligible_issues=len(eligible),
        unique_items_after_dedup=len(unique_items),
        dedup_saved_items=len(eligible) - len(unique_items),
        batch_count=len(batches),
        naive_estimated_tokens=naive_tokens,
        optimized_estimated_tokens=optimized_tokens,
        token_savings_pct=max(0.0, savings_pct),
    )

    return batches, budget, item_to_issue_ids


def _apply_local_patch(full_target: str, patch: Any) -> Optional[str]:
    """
    Safely apply a minimal [old, new] find/replace patch returned by Pass 2 AI
    onto the full original Trados Enterprise target segment locally.
    """
    if not isinstance(patch, list) or len(patch) != 2:
        return None
    old_str, new_str = str(patch[0] or ""), str(patch[1] or "")
    if not old_str or old_str == new_str:
        return None
    if old_str not in full_target:
        return None
    return full_target.replace(old_str, new_str, 1)


def is_enterprise_ai_configured() -> bool:
    return (
        os.getenv("QA_AI_ENABLED", "false").strip().lower() == "true"
        and bool(os.getenv("QA_AI_API_KEY", "").strip())
    )


def _call_gemini_native(api_key: str, model: str, system_prompt: str, user_json: str) -> str:
    """Call Google Gemini Generative Language API (:generateContent) with structured JSON output."""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    body = {
        "system_instruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_json}]}],
        "generationConfig": {
            "temperature": 0.0,
            "responseMimeType": "application/json",
        },
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        raw_json = json.loads(resp.read().decode("utf-8"))
    return raw_json["candidates"][0]["content"]["parts"][0]["text"]


def _call_openai_compat(endpoint: str, api_key: str, model: str, system_prompt: str, user_json: str) -> str:
    """Call an OpenAI-compatible enterprise gateway endpoint."""
    req_body = json.dumps(
        {
            "model": model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_json},
            ],
        },
        ensure_ascii=False,
    ).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=req_body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        raw_json = json.loads(resp.read().decode("utf-8"))
    if "choices" in raw_json:
        return raw_json["choices"][0]["message"]["content"]
    if "candidates" in raw_json:
        return raw_json["candidates"][0]["content"]["parts"][0]["text"]
    raise ValueError("Unexpected AI response structure.")


def execute_pass2_review(
    result: AnalysisResponse,
    override_api_key: Optional[str] = None,
    override_model: Optional[str] = None,
    max_batches: Optional[int] = None,
) -> Pass2RunResult:
    """
    Execute (or dry-run) Pass 2 AI triage on an existing Pass 1 AnalysisResponse.
    - Hard-blocks DCT jobs at the backend layer.
    - Never persists or logs API keys.
    - Supports either env-configured enterprise gateway OR a temporary in-memory Gemini test key.
    """
    if result.governance.job_type != JobType.PCT:
        raise PermissionError("Pass 2 AI Review is strictly blocked for DCT jobs by governance policy.")

    batches, budget, item_to_issue_ids = build_pass2_plan(result.issues, result.governance.job_type)

    if not batches:
        return Pass2RunResult(
            run_id=result.run_id,
            mode="no_eligible_items",
            message="No Pass 2 eligible token hits to review.",
            token_budget=budget,
            batches=[],
            verdicts_applied=0,
        )

    api_key = (override_api_key or "").strip() or os.getenv("QA_AI_API_KEY", "").strip()
    env_enabled = is_enterprise_ai_configured()

    if not api_key or (not override_api_key and not env_enabled):
        return Pass2RunResult(
            run_id=result.run_id,
            mode="dry_run_no_credentials",
            message=(
                "Pass 2 pipeline is built and ready, but no API key is active yet. "
                "Paste a temporary test Gemini API key below (in-memory only, for synthetic/PCT testing) "
                "or configure QA_AI_ENABLED=true + QA_AI_API_KEY via environment variables. "
                f"Prepared {budget.batch_count} scrubbed, deduplicated batch(es) covering {budget.raw_eligible_issues} issue(s) "
                f"with {budget.token_savings_pct}% estimated token savings."
            ),
            token_budget=budget,
            batches=batches[:5],
            verdicts_applied=0,
        )

    endpoint = os.getenv("QA_AI_ENDPOINT", "").strip()
    model = (override_model or "").strip() or os.getenv("QA_AI_MODEL", "gemini-2.5-flash").strip()
    use_gemini_native = (not endpoint) or ("generativelanguage.googleapis.com" in endpoint)

    run_batches = batches[:max_batches] if (max_batches and max_batches > 0) else batches
    issue_by_id = {iss.id: iss for iss in result.issues}
    verdicts_applied = 0
    errors_encountered: List[str] = []

    for batch in run_batches:
        user_json = json.dumps(batch.wire_payload, ensure_ascii=False, separators=(",", ":"))
        try:
            if use_gemini_native:
                content = _call_gemini_native(api_key, model, batch.system_prompt, user_json)
            else:
                content = _call_openai_compat(endpoint, api_key, model, batch.system_prompt, user_json)
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")[:300]
            errors_encountered.append(f"Batch {batch.batch_number}: HTTP {exc.code} — {err_body}")
            continue
        except Exception as exc:
            errors_encountered.append(f"Batch {batch.batch_number}: {exc}")
            continue

        cleaned = content.strip()
        if cleaned.startswith("```"):
            lines = cleaned.splitlines()
            cleaned = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:]).strip()

        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            errors_encountered.append(f"Batch {batch.batch_number}: JSON parse error ({exc})")
            continue

        if isinstance(parsed, dict):
            parsed = parsed.get("items") or parsed.get("results") or [parsed]

        j_map = {"err": "true_issue", "true_issue": "true_issue", "fp": "false_positive", "false_positive": "false_positive", "rev": "needs_review", "needs_review": "needs_review"}
        a_map = {"fix": "revise", "revise": "revise", "keep": "keep", "check": "verify_with_glossary"}

        for v in parsed:
            if not isinstance(v, dict):
                continue
            item_id = int(v.get("i", 0))
            for iss_id in item_to_issue_ids.get(item_id, []):
                iss = issue_by_id.get(iss_id)
                if iss:
                    iss.ai_judgement = j_map.get(str(v.get("j", "")).lower(), "needs_review")
                    iss.ai_confidence = int(v.get("f", 50))
                    iss.ai_action = a_map.get(str(v.get("a", "")).lower(), "verify_with_glossary")
                    iss.ai_reason = str(v.get("r", ""))
                    if iss.ai_judgement == "true_issue":
                        patched = _apply_local_patch(iss.target, v.get("p"))
                        if patched:
                            iss.suggested_target = patched
                            iss.suggestion_source = "ai"
                    verdicts_applied += 1

    msg = f"Pass 2 AI ({model}) completed: {verdicts_applied} issue(s) triaged across {len(run_batches)}/{len(batches)} batch(es)."
    if errors_encountered:
        msg += " Warnings: " + " | ".join(errors_encountered[:2])

    return Pass2RunResult(
        run_id=result.run_id,
        mode="live" if verdicts_applied > 0 else "error",
        message=msg,
        token_budget=budget,
        batches=batches[:5],
        verdicts_applied=verdicts_applied,
        updated_issues=result.issues,
    )
