from __future__ import annotations

import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import quote

from fastapi import Body, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .env_loader import load_local_env
from .exporter import build_excel_report
from .keystore import clear_api_key, get_api_key, get_api_key_source, set_api_key
from .locale_rules import resolve_rule_profile
from .models import AnalysisResponse, FileSummary, JobType, Pass2RunResult, Segment, TermEntry
from .pass2_service import APP_VERSION, USAGE_LOG_PATH, execute_pass2_review, execute_pass2_stream, is_enterprise_ai_configured, record_usage_log
from .qa_engine import CATEGORY_META, run_qa_analysis
from .sample_data import SAMPLE_SDLXLIFF_NAME, SAMPLE_SDLXLIFF_XML
from .xliff_parser import parse_termlist_bytes, parse_xliff_bytes_detailed
from .xliff_updater import build_updated_xliff_package

# Load local gitignored .env (if present) so EnTech dev key stays loaded automatically
load_local_env()

BASE_DIR = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"

app = FastAPI(
    title="RWS Protect — Patent Translation QA Toolkit (Pass 1 Local)",
    version=APP_VERSION,
    description="Local-first Trados Enterprise SDLXLIFF/XLIFF Quality Assessment Toolkit with PCT/DCT AI Governance Controls.",
)


def content_disposition(name: str) -> str:
    """Build an RFC 6266 Content-Disposition header safe for non-ASCII filenames (Polish, Czech, CJK, etc.)."""
    clean = name.replace("\r", "").replace("\n", "")
    ascii_name = clean.encode("ascii", "replace").decode("ascii").replace("?", "_").replace('"', "")
    if not ascii_name:
        ascii_name = "download"
    return f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(clean, safe="")}'

# In-memory cache of recent runs & original XLIFF bytes (cleared on restart; zero files written to disk)
_RUN_CACHE: Dict[str, AnalysisResponse] = {}
_RUN_FILES: Dict[str, Dict[str, bytes]] = {}
_MAX_CACHED_RUNS = 20

app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.middleware("http")
async def _no_cache_ui_assets(request: Request, call_next):
    """Prevent Edge's persistent desktop profile from ever serving stale HTML/JS/CSS after an upgrade."""
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
    return response


def _cache_run(result: AnalysisResponse, raw_files: Dict[str, bytes]) -> None:
    if len(_RUN_CACHE) >= _MAX_CACHED_RUNS:
        oldest_key = next(iter(_RUN_CACHE))
        _RUN_CACHE.pop(oldest_key, None)
        _RUN_FILES.pop(oldest_key, None)
    _RUN_CACHE[result.run_id] = result
    _RUN_FILES[result.run_id] = raw_files


class StagedEdit(BaseModel):
    file_name: str
    seg_id: str
    old_target: str
    new_target: str


class ExportXliffRequest(BaseModel):
    edits: List[StagedEdit]


class Pass2RunRequest(BaseModel):
    api_key: Optional[str] = None
    model: Optional[str] = None
    max_batches: Optional[int] = None


class ListModelsRequest(BaseModel):
    api_key: Optional[str] = None


class SaveApiKeyRequest(BaseModel):
    api_key: str


@app.get("/")
def serve_index() -> FileResponse:
    return FileResponse(
        str(FRONTEND_DIR / "index.html"),
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
    )


@app.get("/api/categories")
def get_categories(request: Request):
    sso_user = (request.headers.get("X-MS-CLIENT-PRINCIPAL-NAME") or "").strip().lower()
    return {
        "categories": [
            {
                "key": k,
                "label": v["label"],
                "sheet_name": v["sheet_name"],
                "description": v["description"],
                "pass2_capable": v["pass2_capable"],
            }
            for k, v in CATEGORY_META.items()
        ],
        "statuses": [
            "NotTranslated",
            "Draft",
            "Translated",
            "RejectedTranslation",
            "ApprovedTranslation",
            "RejectedSignOff",
            "ApprovedSignOff",
        ],
        "ai_configured": is_enterprise_ai_configured(),
        "ai_key_source": get_api_key_source(),
        "default_model": os.getenv("QA_AI_MODEL", "gemini-4-hydrogen").strip(),
        "sso_user": sso_user,
        "app_version": APP_VERSION,
    }


def _resolve_user_email(request: Request, form_email: str) -> str:
    """Prefer verified Azure Entra ID header when hosted; fall back to validated @rws.com pilot login."""
    sso = (request.headers.get("X-MS-CLIENT-PRINCIPAL-NAME") or "").strip()
    if sso:
        return sso.lower()
    return (form_email or "").strip().lower()


@app.post("/api/analyze", response_model=AnalysisResponse)
async def analyze_xliff(
    request: Request,
    files: List[UploadFile] = File(...),
    termlist: Optional[UploadFile] = File(None),
    job_type: JobType = Form(JobType.PCT),
    user_email: str = Form(""),
    job_ref: str = Form(""),
    categories: str = Form("[]"),
    statuses: str = Form("[]"),
    skip_locked: bool = Form(False),
    min_caps_len: int = Form(2),
    custom_src: str = Form(""),
    custom_tgt: str = Form(""),
    custom_regex: bool = Form(False),
    fallback_source_lang: str = Form(""),
    fallback_target_lang: str = Form(""),
):
    t0 = time.perf_counter()

    try:
        selected_categories: List[str] = json.loads(categories) if categories else []
        selected_statuses: List[str] = json.loads(statuses) if statuses else []
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid JSON parameters: {exc}")

    all_segments: List[Segment] = []
    file_summaries: List[FileSummary] = []
    raw_file_map: Dict[str, bytes] = {}

    for f in files:
        raw = await f.read()
        if not raw:
            continue
        fname = f.filename or "uploaded.sdlxliff"
        if fname in raw_file_map:
            raise HTTPException(
                status_code=400,
                detail=f"Two uploaded files are named '{fname}'. Rename one or upload them separately.",
            )
        raw_file_map[fname] = raw
        try:
            segs, s_lang, t_lang, parse_warning, structural_skipped = parse_xliff_bytes_detailed(fname, raw)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Failed to parse '{fname}': {exc}")

        eff_s_lang = s_lang or (fallback_source_lang or "").strip()
        eff_t_lang = t_lang or (fallback_target_lang or "").strip()
        if eff_s_lang or eff_t_lang:
            for sg in segs:
                if not sg.source_lang and eff_s_lang:
                    sg.source_lang = eff_s_lang
                if not sg.target_lang and eff_t_lang:
                    sg.target_lang = eff_t_lang
        _, profile_label = resolve_rule_profile(eff_s_lang, eff_t_lang)

        all_segments.extend(segs)
        file_summaries.append(
            FileSummary(
                file_name=fname,
                source_lang=eff_s_lang or "Unknown",
                target_lang=eff_t_lang or "Unknown",
                rule_profile=profile_label,
                total_segments=len(segs),
                checked_segments=len(segs),
                structural_units_skipped=structural_skipped,
                parse_warning=parse_warning,
            )
        )

    if not all_segments:
        raise HTTPException(status_code=400, detail="No translatable segments found in uploaded XLIFF/SDLXLIFF file(s).")

    terms: List[TermEntry] = []
    if termlist is not None:
        t_raw = await termlist.read()
        if t_raw:
            primary_sl = file_summaries[0].source_lang if file_summaries else ""
            primary_tl = file_summaries[0].target_lang if file_summaries else ""
            terms = parse_termlist_bytes(
                termlist.filename or "termlist.xlsx",
                t_raw,
                source_lang=primary_sl,
                target_lang=primary_tl,
            )

    try:
        issues, cat_summaries, governance, checked_count = run_qa_analysis(
            segments=all_segments,
            categories=selected_categories,
            job_type=job_type,
            statuses=selected_statuses or None,
            skip_locked=skip_locked,
            min_caps_len=min_caps_len,
            terms=terms,
            custom_src=custom_src,
            custom_tgt=custom_tgt,
            custom_regex=custom_regex,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    run_id = uuid.uuid4().hex[:12]
    resolved_user = _resolve_user_email(request, user_email)
    governance.user_email = resolved_user
    governance.job_ref = (job_ref or "").strip()

    # Log Pass 1 local run (0 tokens) so EnTech sees total PCT vs DCT adoption & word counts per user
    record_usage_log(
        resolved_user, governance.job_ref, run_id, "pass1_local",
        job_type.value, "local_only", governance.source_word_count,
        checked_count, governance.ai_eligible_issues, 0, 0, 0, 0, 0, 0,
    )

    result = AnalysisResponse(
        run_id=run_id,
        app_version=APP_VERSION,
        elapsed_ms=elapsed_ms,
        files=file_summaries,
        governance=governance,
        categories=cat_summaries,
        issues=issues,
    )
    _cache_run(result, raw_file_map)
    return result


@app.post("/api/demo", response_model=AnalysisResponse)
async def run_demo_sample(
    request: Request,
    job_type: JobType = Form(JobType.PCT),
    user_email: str = Form(""),
    job_ref: str = Form("DEMO"),
    categories: str = Form("[]"),
    skip_locked: bool = Form(False),
    min_caps_len: int = Form(2),
):
    """Run QA on the built-in EN->DE Patent SDLXLIFF demo sample (zero external files needed)."""
    t0 = time.perf_counter()
    try:
        selected_categories: List[str] = json.loads(categories) if categories else list(CATEGORY_META.keys())
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid categories JSON: {exc}")
    selected_categories = [c for c in selected_categories if c not in ("term_verify", "custom")]

    segs, s_lang, t_lang, parse_warning, structural_skipped = parse_xliff_bytes_detailed(
        SAMPLE_SDLXLIFF_NAME, SAMPLE_SDLXLIFF_XML
    )
    issues, cat_summaries, governance, checked_count = run_qa_analysis(
        segments=segs,
        categories=selected_categories,
        job_type=job_type,
        skip_locked=skip_locked,
        min_caps_len=min_caps_len,
    )

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    run_id = uuid.uuid4().hex[:12]
    governance.user_email = _resolve_user_email(request, user_email)
    governance.job_ref = (job_ref or "DEMO").strip()
    _, demo_profile = resolve_rule_profile(s_lang, t_lang)
    result = AnalysisResponse(
        run_id=run_id,
        app_version=APP_VERSION,
        elapsed_ms=elapsed_ms,
        files=[
            FileSummary(
                file_name=SAMPLE_SDLXLIFF_NAME,
                source_lang=s_lang,
                target_lang=t_lang,
                rule_profile=demo_profile,
                total_segments=len(segs),
                checked_segments=checked_count,
                structural_units_skipped=structural_skipped,
                parse_warning=parse_warning,
            )
        ],
        governance=governance,
        categories=cat_summaries,
        issues=issues,
    )
    _cache_run(result, {SAMPLE_SDLXLIFF_NAME: SAMPLE_SDLXLIFF_XML})
    return result


def _fetch_gemini_models(key: str) -> List[Dict[str, str]]:
    """Query Gemini /v1beta/models using x-goog-api-key header to validate a key and list models."""
    import urllib.request
    import urllib.error

    url = "https://generativelanguage.googleapis.com/v1beta/models?pageSize=100"
    try:
        http_req = urllib.request.Request(url, headers={"x-goog-api-key": key})
        with urllib.request.urlopen(http_req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:250]
        raise HTTPException(status_code=exc.code, detail=f"Gemini API error: {body}")
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to query Gemini models: {exc}")

    models: List[Dict[str, str]] = []
    for m in data.get("models", []):
        methods = m.get("supportedGenerationMethods") or []
        if "generateContent" not in methods:
            continue
        raw_name = m.get("name") or ""
        model_id = raw_name.replace("models/", "", 1)
        if "gemini" not in model_id.lower():
            continue
        models.append({
            "id": model_id,
            "display_name": m.get("displayName") or model_id,
        })

    models.sort(key=lambda x: x["id"], reverse=True)
    return models


@app.get("/api/settings/api-key")
def get_api_key_status():
    """Return whether a Gemini API key is configured (never returns the key itself)."""
    source = get_api_key_source()
    return {
        "configured": is_enterprise_ai_configured(),
        "source": source,
    }


@app.post("/api/settings/api-key")
def save_api_key(req: SaveApiKeyRequest):
    """Validate the pilot Gemini API key against Gemini and save it in Windows Credential Manager."""
    key = (req.api_key or "").strip()
    if not key:
        raise HTTPException(status_code=400, detail="Please enter a Gemini API key.")
    models = _fetch_gemini_models(key)
    try:
        set_api_key(key)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Could not save key to Credential Manager: {exc}")
    return {
        "configured": True,
        "source": get_api_key_source(),
        "models": models,
    }


@app.delete("/api/settings/api-key")
def delete_api_key():
    """Remove the saved Gemini API key from Windows Credential Manager."""
    try:
        clear_api_key()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Could not remove key from Credential Manager: {exc}")
    return {
        "configured": is_enterprise_ai_configured(),
        "source": get_api_key_source(),
    }


@app.post("/api/models")
def list_available_models(req: Optional[ListModelsRequest] = Body(default=None)):
    """
    Query Gemini's /v1beta/models endpoint using the provided key or the saved Credential Manager / .env key
    so the UI dynamically lists all generateContent-capable models without exposing the key.
    """
    key = ((req.api_key if req else None) or "").strip() or get_api_key()
    if not key:
        raise HTTPException(status_code=400, detail="API key is required to fetch models.")
    return {"models": _fetch_gemini_models(key)}


@app.post("/api/pass2/{run_id}", response_model=Pass2RunResult)
def run_pass2(run_id: str, req: Optional[Pass2RunRequest] = Body(default=None)) -> Pass2RunResult:
    """
    Execute (or dry-run) scrubbed, batched Pass 2 Enterprise AI triage on a completed Pass 1 run.
    Returns 403 Forbidden for DCT jobs (hard backend governance enforcement).
    """
    result = _RUN_CACHE.get(run_id)
    if not result:
        raise HTTPException(status_code=404, detail="QA run not found or expired. Please re-run Pass 1.")
    try:
        return execute_pass2_review(
            result,
            override_api_key=req.api_key if req else None,
            override_model=req.model if req else None,
            max_batches=req.max_batches if req else None,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.post("/api/pass2-stream/{run_id}")
def run_pass2_stream(run_id: str, req: Optional[Pass2RunRequest] = Body(default=None)):
    """
    Stream real-time Pass 2 batch progress (NDJSON) for the UI progress bar.
    Returns 403 Forbidden for DCT jobs (hard backend governance enforcement).
    """
    result = _RUN_CACHE.get(run_id)
    if not result:
        raise HTTPException(status_code=404, detail="QA run not found or expired. Please re-run Pass 1.")
    if result.governance.job_type != JobType.PCT:
        raise HTTPException(status_code=403, detail="Pass 2 AI Review is strictly blocked for DCT jobs by governance policy.")

    gen = execute_pass2_stream(
        result,
        override_api_key=req.api_key if req else None,
        override_model=req.model if req else None,
        max_batches=req.max_batches if req else None,
    )
    return StreamingResponse(gen, media_type="application/x-ndjson")


@app.post("/api/export-xliff/{run_id}")
def export_updated_xliff(run_id: str, req: Optional[ExportXliffRequest] = Body(default=None)) -> Response:
    """
    Generate a completed '<name>_QA.sdlxliff' (never overwriting the original) with all staged
    reviewer fixes applied safely without corrupting XML or inline tags.
    """
    orig_files = _RUN_FILES.get(run_id)
    if not orig_files:
        raise HTTPException(status_code=404, detail="Original XLIFF session expired. Please re-run analysis.")

    edits_by_file: Dict[str, Dict[str, tuple[str, str]]] = {}
    for ed in (req.edits if req else []):
        edits_by_file.setdefault(ed.file_name, {})[ed.seg_id] = (ed.old_target, ed.new_target)

    try:
        content, media_type, out_name, applied_count, skipped = build_updated_xliff_package(orig_files, edits_by_file)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    headers = {
        "Content-Disposition": content_disposition(out_name),
        "X-Applied-Count": str(applied_count),
        "X-Skipped-Segments": quote(",".join(skipped), safe=""),
    }
    return Response(content=content, media_type=media_type, headers=headers)


@app.get("/api/usage-log")
def download_usage_log() -> Response:
    """Download metadata-only token usage CSV (zero client text) for EnTech cost validation."""
    if not USAGE_LOG_PATH.exists():
        raise HTTPException(status_code=404, detail="No Pass 2 runs logged yet.")
    return Response(
        content=USAGE_LOG_PATH.read_bytes(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="Protect_QA_Token_Usage_Log.csv"'},
    )


@app.get("/api/export/{run_id}")
def export_report(run_id: str) -> Response:
    result = _RUN_CACHE.get(run_id)
    if not result:
        raise HTTPException(status_code=404, detail="QA run not found or expired. Please re-run the analysis.")

    xlsx_bytes = build_excel_report(result)
    base_name = result.files[0].file_name.rsplit(".", 1)[0] if result.files else "QA"
    filename = f"{base_name}_{result.governance.job_type.value}_QAReport.xlsx"

    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": content_disposition(filename)},
    )
