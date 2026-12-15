from __future__ import annotations

import concurrent.futures
import csv
import datetime
import json
import logging
import os
from pathlib import Path
import threading
import time
import urllib.request
import urllib.error
from typing import Any, Dict, Iterator, List, Optional, Tuple

logger = logging.getLogger("qa_toolkit.pass2")

APP_VERSION = "0.2.2"


def _resolve_usage_log_path() -> Path:
    """Store usage_log.csv in %LOCALAPPDATA%\\ProtectQAToolkit on Windows so read-only install folders never break logging."""
    env_override = os.getenv("QA_USAGE_LOG_PATH", "").strip()
    if env_override:
        return Path(env_override)
    local_app_data = os.getenv("LOCALAPPDATA", "").strip()
    if local_app_data:
        return Path(local_app_data) / "ProtectQAToolkit" / "usage_log.csv"
    return Path(__file__).resolve().parent.parent / "usage_log.csv"


USAGE_LOG_PATH = _resolve_usage_log_path()
_USAGE_LOG_LOCK = threading.Lock()
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _safe_csv_cell(val: Any) -> Any:
    if isinstance(val, str) and val and val[0] in _CSV_FORMULA_PREFIXES:
        return "'" + val
    return val

from .keystore import get_api_key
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
    Refuses ambiguous patches where old_str appears more than once so a fix
    never lands in the wrong position.
    """
    if not isinstance(patch, list) or len(patch) != 2:
        return None
    old_str, new_str = str(patch[0] or ""), str(patch[1] or "")
    if not old_str or old_str == new_str:
        return None
    if full_target.count(old_str) != 1:
        return None
    return full_target.replace(old_str, new_str, 1)


def is_enterprise_ai_configured() -> bool:
    if os.getenv("QA_AI_ENABLED", "").strip().lower() == "false":
        return False
    return bool(get_api_key())


USAGE_LOG_HEADERS = [
    "timestamp_utc",
    "app_version",
    "user_email",
    "job_ref",
    "run_id",
    "stage",
    "job_type",
    "model",
    "source_word_count",
    "segments_checked",
    "pass2_eligible_issues",
    "unique_items_sent",
    "batches_run",
    "actual_input_tokens",
    "actual_output_tokens",
    "actual_total_tokens",
    "tokens_per_1k_words",
    "naive_vba_est_tokens",
    "actual_token_savings_pct",
]


def _ensure_usage_log_header() -> None:
    USAGE_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not USAGE_LOG_PATH.exists():
        with USAGE_LOG_PATH.open("w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(USAGE_LOG_HEADERS)
        return
    # If an older schema exists, rotate it cleanly with a timestamp so prior logs are never deleted
    try:
        lines = USAGE_LOG_PATH.read_text(encoding="utf-8").splitlines()
        first_line = lines[0] if lines else ""
        expected_header = ",".join(USAGE_LOG_HEADERS)
        if first_line.strip() != expected_header:
            ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d_%H%M%S")
            backup = USAGE_LOG_PATH.with_name(f"usage_log_legacy_{ts}.csv")
            USAGE_LOG_PATH.rename(backup)
            with USAGE_LOG_PATH.open("w", newline="", encoding="utf-8") as f:
                csv.writer(f).writerow(USAGE_LOG_HEADERS)
    except Exception as exc:
        logger.warning("Failed to verify/rotate usage log header at %s: %s", USAGE_LOG_PATH, exc)


def record_usage_log(
    user_email: str,
    job_ref: str,
    run_id: str,
    stage: str,
    job_type: str,
    model: str,
    source_word_count: int,
    segments_checked: int,
    eligible_issues: int,
    unique_items: int,
    batches_run: int,
    prompt_tokens: int,
    output_tokens: int,
    total_tokens: int,
    naive_est_tokens: int,
) -> None:
    """Append metadata-only user/job/token telemetry (ZERO client text or filenames) to usage_log.csv for EnTech."""
    savings_pct = round((1.0 - (total_tokens / naive_est_tokens)) * 100, 1) if naive_est_tokens > 0 and total_tokens > 0 else 0.0
    tok_per_1k = round((total_tokens / source_word_count) * 1000, 1) if source_word_count > 0 and total_tokens > 0 else 0.0
    row = [
        datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        APP_VERSION,
        _safe_csv_cell(user_email or "anonymous"),
        _safe_csv_cell(job_ref or ""),
        run_id,
        stage,
        job_type,
        model,
        source_word_count,
        segments_checked,
        eligible_issues,
        unique_items,
        batches_run,
        prompt_tokens,
        output_tokens,
        total_tokens,
        tok_per_1k,
        naive_est_tokens,
        savings_pct,
    ]
    with _USAGE_LOG_LOCK:
        try:
            _ensure_usage_log_header()
            with USAGE_LOG_PATH.open("a", newline="", encoding="utf-8") as f:
                csv.writer(f).writerow(row)
        except Exception as exc:
            logger.error("Failed to write usage telemetry row to %s: %s", USAGE_LOG_PATH, exc)


def _call_gemini_native(api_key: str, model: str, system_prompt: str, user_json: str) -> Tuple[str, Dict[str, int]]:
    """
    Call Google Gemini Generative Language API (:generateContent) with thinking disabled
    (thinkingBudget=0) for fast, low-cost structured QA triage. Sends the API key in the
    x-goog-api-key header (never in the URL). Falls back gracefully if a specific model
    rejects thinkingBudget=0.
    """
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    def _post(gen_cfg: Dict[str, Any]) -> Dict[str, Any]:
        body = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_json}]}],
            "generationConfig": gen_cfg,
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json; charset=utf-8",
                "x-goog-api-key": api_key,
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=120) as resp:
            return json.loads(resp.read().decode("utf-8"))

    base_cfg: Dict[str, Any] = {
        "temperature": 0.0,
        "responseMimeType": "application/json",
    }
    try:
        raw_json = _post({**base_cfg, "thinkingConfig": {"thinkingBudget": 0}})
    except urllib.error.HTTPError as exc:
        if exc.code == 400:
            # Some preview models use thinkingLevel="MINIMAL" or reject thinkingBudget=0
            try:
                raw_json = _post({**base_cfg, "thinkingConfig": {"thinkingLevel": "MINIMAL"}})
            except urllib.error.HTTPError:
                raw_json = _post(base_cfg)
        else:
            raise

    text = raw_json["candidates"][0]["content"]["parts"][0]["text"]
    um = raw_json.get("usageMetadata") or {}
    in_tok = int(um.get("promptTokenCount") or 0)
    out_tok = int(um.get("candidatesTokenCount") or 0) + int(um.get("thoughtsTokenCount") or 0)
    tot_tok = int(um.get("totalTokenCount") or (in_tok + out_tok))
    return text, {"input": in_tok, "output": out_tok, "total": tot_tok}


def _call_openai_compat(endpoint: str, api_key: str, model: str, system_prompt: str, user_json: str) -> Tuple[str, Dict[str, int]]:
    """Call an OpenAI-compatible enterprise gateway endpoint and return (text, usage_dict)."""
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
    usage = raw_json.get("usage") or {}
    in_tok = int(usage.get("prompt_tokens") or 0)
    out_tok = int(usage.get("completion_tokens") or 0)
    tot_tok = int(usage.get("total_tokens") or (in_tok + out_tok))
    if "choices" in raw_json:
        return raw_json["choices"][0]["message"]["content"], {"input": in_tok, "output": out_tok, "total": tot_tok}
    if "candidates" in raw_json:
        return raw_json["candidates"][0]["content"]["parts"][0]["text"], {"input": in_tok, "output": out_tok, "total": tot_tok}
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

    api_key = (override_api_key or "").strip() or get_api_key()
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
    model = (override_model or "").strip() or os.getenv("QA_AI_MODEL", "gemini-4-hydrogen").strip()
    use_gemini_native = (not endpoint) or ("generativelanguage.googleapis.com" in endpoint)

    run_batches = batches[:max_batches] if (max_batches and max_batches > 0) else batches
    issue_by_id = {iss.id: iss for iss in result.issues}
    verdicts_applied = 0
    errors_encountered: List[str] = []

    def _run_one_batch(batch: Pass2BatchPreview) -> Tuple[int, Optional[str], Dict[str, int], Optional[str]]:
        user_json = json.dumps(batch.wire_payload, ensure_ascii=False, separators=(",", ":"))
        last_err = None
        for attempt in range(3):
            try:
                if use_gemini_native:
                    content, usage = _call_gemini_native(api_key, model, batch.system_prompt, user_json)
                else:
                    content, usage = _call_openai_compat(endpoint, api_key, model, batch.system_prompt, user_json)
                return batch.batch_number, content, usage, None
            except urllib.error.HTTPError as exc:
                err_body = exc.read().decode("utf-8", errors="replace")[:300]
                last_err = f"Batch {batch.batch_number}: HTTP {exc.code} — {err_body}"
                if exc.code in (429, 500, 503) and attempt < 2:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                return batch.batch_number, None, {}, last_err
            except Exception as exc:
                last_err = f"Batch {batch.batch_number}: {exc}"
                if attempt < 2:
                    time.sleep(1.0 * (attempt + 1))
                    continue
                return batch.batch_number, None, {}, last_err
        return batch.batch_number, None, {}, last_err

    # Execute up to 4 batches concurrently for fast 2-pass turnaround while respecting rate limits
    max_workers = min(4, max(1, len(run_batches)))
    raw_results: List[Tuple[int, Optional[str], Dict[str, int], Optional[str]]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = [pool.submit(_run_one_batch, b) for b in run_batches]
        for fut in concurrent.futures.as_completed(futures):
            raw_results.append(fut.result())

    raw_results.sort(key=lambda x: x[0])

    j_map = {"err": "true_issue", "true_issue": "true_issue", "fp": "false_positive", "false_positive": "false_positive", "rev": "needs_review", "needs_review": "needs_review"}
    a_map = {"fix": "revise", "revise": "revise", "keep": "keep", "check": "verify_with_glossary"}
    actual_in = actual_out = actual_tot = 0

    for b_num, content, usage, err_msg in raw_results:
        actual_in += usage.get("input", 0)
        actual_out += usage.get("output", 0)
        actual_tot += usage.get("total", 0)
        if err_msg or not content:
            if err_msg:
                errors_encountered.append(err_msg)
            continue

        cleaned = content.strip()
        if cleaned.startswith("```"):
            lines = cleaned.splitlines()
            cleaned = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:]).strip()

        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            errors_encountered.append(f"Batch {b_num}: JSON parse error ({exc})")
            continue

        if isinstance(parsed, dict):
            parsed = parsed.get("items") or parsed.get("results") or [parsed]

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
                    elif iss.ai_judgement == "false_positive":
                        iss.suggested_target = None
                        iss.suggestion_source = None
                    verdicts_applied += 1

    if actual_tot > 0:
        record_usage_log(
            result.governance.user_email, result.governance.job_ref,
            result.run_id, "pass2_ai", result.governance.job_type.value, model,
            result.governance.source_word_count,
            result.governance.segments_checked, budget.raw_eligible_issues,
            sum(b.item_count for b in run_batches), len(run_batches),
            actual_in, actual_out, actual_tot, budget.naive_estimated_tokens,
        )

    msg = f"Pass 2 AI ({model}) completed: {verdicts_applied} issue(s) triaged across {len(run_batches)}/{len(batches)} batch(es) · Actual tokens: {actual_tot:,} ({actual_in:,} in / {actual_out:,} out)."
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


def execute_pass2_stream(
    result: AnalysisResponse,
    override_api_key: Optional[str] = None,
    override_model: Optional[str] = None,
    max_batches: Optional[int] = None,
) -> Iterator[str]:
    """
    Streaming NDJSON version of Pass 2 AI review so the browser displays a real-time
    batch-by-batch progress bar as concurrent batches finish.
    """
    if result.governance.job_type != JobType.PCT:
        raise PermissionError("Pass 2 AI Review is strictly blocked for DCT jobs by governance policy.")

    batches, budget, item_to_issue_ids = build_pass2_plan(result.issues, result.governance.job_type)
    if not batches:
        yield json.dumps({"type": "done", "mode": "no_eligible_items", "message": "No Pass 2 eligible token hits to review.", "verdicts_applied": 0, "updated_issues": [i.model_dump() for i in result.issues]}) + "\n"
        return

    api_key = (override_api_key or "").strip() or get_api_key()
    env_enabled = is_enterprise_ai_configured()
    if not api_key or (not override_api_key and not env_enabled):
        yield json.dumps({
            "type": "done",
            "mode": "dry_run_no_credentials",
            "message": f"Dry-run ready: {budget.batch_count} scrubbed batch(es), {budget.token_savings_pct}% token savings.",
            "verdicts_applied": 0,
            "updated_issues": [i.model_dump() for i in result.issues],
        }) + "\n"
        return

    endpoint = os.getenv("QA_AI_ENDPOINT", "").strip()
    model = (override_model or "").strip() or os.getenv("QA_AI_MODEL", "gemini-4-hydrogen").strip()
    use_gemini_native = (not endpoint) or ("generativelanguage.googleapis.com" in endpoint)

    run_batches = batches[:max_batches] if (max_batches and max_batches > 0) else batches
    total_b = len(run_batches)
    issue_by_id = {iss.id: iss for iss in result.issues}
    verdicts_applied = 0
    errors_encountered: List[str] = []

    yield json.dumps({
        "type": "start",
        "model": model,
        "total_batches": total_b,
        "total_items": sum(b.item_count for b in run_batches),
    }) + "\n"

    def _run_one(batch: Pass2BatchPreview) -> Tuple[int, Optional[str], Dict[str, int], Optional[str]]:
        user_json = json.dumps(batch.wire_payload, ensure_ascii=False, separators=(",", ":"))
        last_err = None
        for attempt in range(3):
            try:
                if use_gemini_native:
                    content, usage = _call_gemini_native(api_key, model, batch.system_prompt, user_json)
                else:
                    content, usage = _call_openai_compat(endpoint, api_key, model, batch.system_prompt, user_json)
                return batch.batch_number, content, usage, None
            except urllib.error.HTTPError as exc:
                err_body = exc.read().decode("utf-8", errors="replace")[:300]
                last_err = f"Batch {batch.batch_number}: HTTP {exc.code} — {err_body}"
                if exc.code in (429, 500, 503) and attempt < 2:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                return batch.batch_number, None, {}, last_err
            except Exception as exc:
                last_err = f"Batch {batch.batch_number}: {exc}"
                if attempt < 2:
                    time.sleep(1.0 * (attempt + 1))
                    continue
                return batch.batch_number, None, {}, last_err
        return batch.batch_number, None, {}, last_err

    j_map = {"err": "true_issue", "true_issue": "true_issue", "fp": "false_positive", "false_positive": "false_positive", "rev": "needs_review", "needs_review": "needs_review"}
    a_map = {"fix": "revise", "revise": "revise", "keep": "keep", "check": "verify_with_glossary"}

    completed = 0
    actual_in = actual_out = actual_tot = 0
    max_workers = min(4, max(1, total_b))
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = [pool.submit(_run_one, b) for b in run_batches]
        for fut in concurrent.futures.as_completed(futures):
            completed += 1
            b_num, content, usage, err_msg = fut.result()
            actual_in += usage.get("input", 0)
            actual_out += usage.get("output", 0)
            actual_tot += usage.get("total", 0)
            if err_msg or not content:
                if err_msg:
                    errors_encountered.append(err_msg)
            else:
                cleaned = content.strip()
                if cleaned.startswith("```"):
                    lines = cleaned.splitlines()
                    cleaned = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:]).strip()
                try:
                    parsed = json.loads(cleaned)
                    if isinstance(parsed, dict):
                        parsed = parsed.get("items") or parsed.get("results") or [parsed]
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
                                elif iss.ai_judgement == "false_positive":
                                    iss.suggested_target = None
                                    iss.suggestion_source = None
                                verdicts_applied += 1
                except json.JSONDecodeError as exc:
                    errors_encountered.append(f"Batch {b_num}: JSON parse error ({exc})")

            true_cnt = sum(1 for i in result.issues if i.ai_judgement == "true_issue")
            fp_cnt = sum(1 for i in result.issues if i.ai_judgement == "false_positive")
            yield json.dumps({
                "type": "progress",
                "completed_batches": completed,
                "total_batches": total_b,
                "pct": round((completed / total_b) * 100),
                "verdicts_applied": verdicts_applied,
                "true_issues": true_cnt,
                "false_positives": fp_cnt,
                "actual_input_tokens": actual_in,
                "actual_output_tokens": actual_out,
                "actual_total_tokens": actual_tot,
            }) + "\n"

    if actual_tot > 0:
        record_usage_log(
            result.governance.user_email, result.governance.job_ref,
            result.run_id, "pass2_ai", result.governance.job_type.value, model,
            result.governance.source_word_count,
            result.governance.segments_checked, budget.raw_eligible_issues,
            sum(b.item_count for b in run_batches), total_b,
            actual_in, actual_out, actual_tot, budget.naive_estimated_tokens,
        )

    msg = f"Pass 2 AI ({model}) completed: {verdicts_applied} issue(s) triaged across {total_b}/{len(batches)} batch(es) · Actual tokens: {actual_tot:,} ({actual_in:,} in / {actual_out:,} out)."
    if errors_encountered:
        msg += " Warnings: " + " | ".join(errors_encountered[:2])

    yield json.dumps({
        "type": "done",
        "mode": "live" if verdicts_applied > 0 else "error",
        "message": msg,
        "verdicts_applied": verdicts_applied,
        "actual_input_tokens": actual_in,
        "actual_output_tokens": actual_out,
        "actual_total_tokens": actual_tot,
        "updated_issues": [i.model_dump() for i in result.issues],
    }, ensure_ascii=False) + "\n"
