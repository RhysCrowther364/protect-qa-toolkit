from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Dict, List, Optional

from fastapi import Body, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .exporter import build_excel_report
from .models import AnalysisResponse, FileSummary, JobType, Pass2RunResult, Segment, TermEntry
from .pass2_service import execute_pass2_review
from .qa_engine import CATEGORY_META, run_qa_analysis
from .sample_data import SAMPLE_SDLXLIFF_NAME, SAMPLE_SDLXLIFF_XML
from .xliff_parser import parse_termlist_bytes, parse_xliff_bytes
from .xliff_updater import build_updated_xliff_package

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"

app = FastAPI(
    title="RWS Protect — Patent Translation QA Toolkit (Pass 1 Local)",
    version="0.1.0",
    description="Local-first Trados Enterprise SDLXLIFF/XLIFF Quality Assessment Toolkit with PCT/DCT AI Governance Controls.",
)

# In-memory cache of recent runs & original XLIFF bytes (cleared on restart; zero files written to disk)
_RUN_CACHE: Dict[str, AnalysisResponse] = {}
_RUN_FILES: Dict[str, Dict[str, bytes]] = {}
_MAX_CACHED_RUNS = 20

app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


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


@app.get("/")
def serve_index() -> FileResponse:
    return FileResponse(str(FRONTEND_DIR / "index.html"))


@app.get("/api/categories")
def get_categories():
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
    }


@app.post("/api/analyze", response_model=AnalysisResponse)
async def analyze_xliff(
    files: List[UploadFile] = File(...),
    termlist: Optional[UploadFile] = File(None),
    job_type: JobType = Form(JobType.PCT),
    categories: str = Form("[]"),
    statuses: str = Form("[]"),
    skip_locked: bool = Form(False),
    min_caps_len: int = Form(2),
    custom_src: str = Form(""),
    custom_tgt: str = Form(""),
    custom_regex: bool = Form(False),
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
        raw_file_map[fname] = raw
        try:
            segs, s_lang, t_lang = parse_xliff_bytes(fname, raw)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Failed to parse '{fname}': {exc}")

        all_segments.extend(segs)
        file_summaries.append(
            FileSummary(
                file_name=fname,
                source_lang=s_lang or "Unknown",
                target_lang=t_lang or "Unknown",
                total_segments=len(segs),
                checked_segments=len(segs),
            )
        )

    if not all_segments:
        raise HTTPException(status_code=400, detail="No translatable segments found in uploaded XLIFF/SDLXLIFF file(s).")

    terms: List[TermEntry] = []
    if termlist is not None:
        t_raw = await termlist.read()
        if t_raw:
            terms = parse_termlist_bytes(termlist.filename or "termlist.xlsx", t_raw)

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

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    run_id = uuid.uuid4().hex[:12]

    result = AnalysisResponse(
        run_id=run_id,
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
    job_type: JobType = Form(JobType.PCT),
    categories: str = Form("[]"),
    skip_locked: bool = Form(False),
    min_caps_len: int = Form(2),
):
    """Run QA on the built-in EN->DE Patent SDLXLIFF demo sample (zero external files needed)."""
    t0 = time.perf_counter()
    selected_categories: List[str] = json.loads(categories) if categories else list(CATEGORY_META.keys())
    selected_categories = [c for c in selected_categories if c not in ("term_verify", "custom")]

    segs, s_lang, t_lang = parse_xliff_bytes(SAMPLE_SDLXLIFF_NAME, SAMPLE_SDLXLIFF_XML)
    issues, cat_summaries, governance, checked_count = run_qa_analysis(
        segments=segs,
        categories=selected_categories,
        job_type=job_type,
        skip_locked=skip_locked,
        min_caps_len=min_caps_len,
    )

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    run_id = uuid.uuid4().hex[:12]
    result = AnalysisResponse(
        run_id=run_id,
        elapsed_ms=elapsed_ms,
        files=[
            FileSummary(
                file_name=SAMPLE_SDLXLIFF_NAME,
                source_lang=s_lang,
                target_lang=t_lang,
                total_segments=len(segs),
                checked_segments=checked_count,
            )
        ],
        governance=governance,
        categories=cat_summaries,
        issues=issues,
    )
    _cache_run(result, {SAMPLE_SDLXLIFF_NAME: SAMPLE_SDLXLIFF_XML})
    return result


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


@app.post("/api/export-xliff/{run_id}")
def export_updated_xliff(run_id: str, req: ExportXliffRequest = Body(...)) -> Response:
    """
    Apply staged reviewer fixes to the in-memory original .sdlxliff / .xliff file(s)
    without corrupting XML or inline tags, and stream back the updated file for Trados Enterprise.
    """
    orig_files = _RUN_FILES.get(run_id)
    if not orig_files:
        raise HTTPException(status_code=404, detail="Original XLIFF session expired. Please re-run analysis.")
    if not req.edits:
        raise HTTPException(status_code=400, detail="No changes staged to apply.")

    edits_by_file: Dict[str, Dict[str, tuple[str, str]]] = {}
    for ed in req.edits:
        edits_by_file.setdefault(ed.file_name, {})[ed.seg_id] = (ed.old_target, ed.new_target)

    content, media_type, out_name, applied_count, skipped = build_updated_xliff_package(orig_files, edits_by_file)
    if applied_count == 0:
        raise HTTPException(
            status_code=400,
            detail="No edits could be safely applied (segments may contain complex inline tags that require manual edit in Trados Enterprise).",
        )

    headers = {
        "Content-Disposition": f'attachment; filename="{out_name}"',
        "X-Applied-Count": str(applied_count),
        "X-Skipped-Segments": ",".join(skipped),
    }
    return Response(content=content, media_type=media_type, headers=headers)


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
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
