# RWS Protect — Translation Quality Assessment Toolkit

Local-first web application for reviewing **Trados Enterprise** `.sdlxliff` / `.xliff` patent translations with full European Unicode support, 22-language RTE abbreviation recognition, inline segment editing, tag-preserving XLIFF export, and **PCT / DCT AI Governance controls**.

📘 **Full Architecture & Governance Documentation:** See [docs/SOLUTION_DESIGN.md](docs/SOLUTION_DESIGN.md).

## Quick Start

### Option A — 1-Click Desktop App (Recommended for Team Testing)
Double-click **`Start_QA_Toolkit.cmd`**. It automatically checks/installs Python dependencies, starts the local server on a free port, and opens a dedicated desktop app window (closing the window shuts down the server cleanly).

### Option B — Command Line
```powershell
pip install -r requirements.txt
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000** in your browser. Click **⚡ Run Built-in Patent Demo (EN → DE)** to test immediately without uploading any file.

## Highlights
- **Trados Enterprise Native:** Parses `.sdlxliff` and XLIFF 1.2/2.0 in memory (`lxml`), with tag-preserving **Download Updated XLIFF** export.
- **European & Patent Precision:** Full Unicode `regex` engine, decimal/thousands & subscript normalization (`H₂O`↔`H2O`, `1,250.50`↔`1.250,50`), localized range words (`10–20`↔`10 bis 20`), patent/standard ID dot protection (`EP 24 171 806.3`, `G.720.1`), and 111 reviewed RTE equivalents across 22 languages.
- **Reviewer Workflow:** Full-screen auto-minimizing sidebar, linked Inconsistency groups with **Use for Group** Master selection, inline Target editing (`✏️ Edit` & `← To Target`), multi-category segment confirmation modal, `SEG` sorting, restorable **✓ Reviewed** archive, and RWS-branded `.xlsx` export.
- **PCT / DCT AI Governance:** DCT jobs are hard-blocked (`HTTP 403`). PCT jobs use scrubbed (`[PAT_REF]`, `[ORG]`, `[EMAIL]`, stripped `fileName`/`seg_id`), ±75-char windowed, deduplicated 25-item batches (~75–80% token savings) with safe local `["old","new"]` patch stitching.
